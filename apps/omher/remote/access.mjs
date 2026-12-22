// Checks the Cloudflare Access token on a request: the signed JWT Access adds as `Cf-Access-Jwt-Assertion`
// to every request it let through. A request that did not come through Access (another local user of the
// server, a process that found the port) has none, or one that does not verify.
import crypto from "node:crypto";

const SKEW_S = 60;
const CERTS_TTL_MS = 60 * 60 * 1000;
const MAX_TOKEN_LENGTH = 16 * 1024;
const MAX_JWKS_BYTES = 256 * 1024;
const TEAM_HOST = /^[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+$/;
// A token naming a key the team does not have makes the keys be fetched again, but not sooner than this
// after the last fetch: anything that reaches this port could otherwise make it fetch once per request.
export const CERTS_RETRY_MS = 30 * 1000;
// A fetch that failed is tried again by the next request, but not sooner than this after the failure, so an
// outage of the certs endpoint is not met with one fetch per request.
export const CERTS_FAILED_RETRY_MS = 1000;

const b64url = (s) => Buffer.from(s.replace(/-/g, "+").replace(/_/g, "/"), "base64");
export const isPlainObject = (v) => Boolean(v) && typeof v === "object" && !Array.isArray(v);

export async function readBoundedJson(res, maxBytes, label = "response") {
  if (!res.body) {
    const text = await res.text();
    if (Buffer.byteLength(text) > maxBytes) throw new Error(`${label}: response too large`);
    return JSON.parse(text);
  }
  const reader = res.body.getReader();
  const chunks = [];
  let total = 0;
  try {
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      total += value.byteLength;
      if (total > maxBytes) {
        await reader.cancel().catch(() => {});
        throw new Error(`${label}: response too large`);
      }
      chunks.push(Buffer.from(value.buffer, value.byteOffset, value.byteLength));
    }
  } finally {
    reader.releaseLock();
  }
  return JSON.parse(Buffer.concat(chunks, total).toString("utf8"));
}

/**
 * A verifier for one Access application: `team` is the team domain (`<name>.cloudflareaccess.com`),
 * `aud` the application's audience tag. `fetchCerts()` returns the team's JWKS (`{ keys: [...] }`); by
 * default it is fetched from the team's certs endpoint, and kept for an hour or until a token names a
 * key it does not have (then fetched again at most once every CERTS_RETRY_MS).
 */
export function createAccessVerifier({ team, aud, fetchCerts, now = () => Date.now() }) {
  if (typeof team !== "string" || typeof aud !== "string" || !TEAM_HOST.test(team) || !aud) {
    throw new Error("omher access: team and aud are required");
  }
  const issuer = `https://${team}`;
  const load = fetchCerts ?? (async () => {
    const r = await fetch(`${issuer}/cdn-cgi/access/certs`, {
      signal: AbortSignal.timeout(10_000),
      redirect: "error",
      headers: { Accept: "application/json" },
    });
    if (!r.ok) throw new Error(`certs: HTTP ${r.status}`);
    return readBoundedJson(r, MAX_JWKS_BYTES, "certs");
  });
  let keys = new Map();
  let loadedAt = -Infinity; // the last fetch that succeeded
  let triedAt = -Infinity; // the last fetch begun
  let failedAt = -Infinity; // the last fetch that failed
  let failure = null; // and its error
  let loading = null;
  // With no keys loaded yet, or keys an hour old, every request may fetch (after a failure, once
  // CERTS_FAILED_RETRY_MS has passed); only a key id the loaded keys lack waits CERTS_RETRY_MS.
  const due = (stale) => now() - failedAt >= CERTS_FAILED_RETRY_MS && (stale || now() - triedAt >= CERTS_RETRY_MS);
  async function keyFor(kid) {
    const stale = now() - loadedAt > CERTS_TTL_MS;
    if ((stale || !keys.has(kid)) && (loading || due(stale))) {
      if (!loading) {
        triedAt = now();
        loading = load().then((jwks) => {
          if (!isPlainObject(jwks) || !Array.isArray(jwks.keys)) throw new Error("certs: invalid JWKS");
          const next = new Map();
          for (const k of jwks.keys) {
            if (!isPlainObject(k) || k.kty !== "RSA" || typeof k.kid !== "string" || !k.kid) continue;
            if (k.use !== undefined && k.use !== "sig") continue;
            if (k.alg !== undefined && k.alg !== "RS256") continue;
            try { next.set(k.kid, crypto.createPublicKey({ key: k, format: "jwk" })); } catch { /* skip broken JWK */ }
          }
          keys = next;
          loadedAt = now();
        }, (e) => { failedAt = now(); failure = e; throw e; }).finally(() => { loading = null; });
      }
      await loading;
    }
    // Keys older than CERTS_TTL_MS never verify a token, whichever path led here (a failed fetch, or the
    // backoff after one): the request is refused as the failed fetch was.
    if (now() - loadedAt > CERTS_TTL_MS) throw failure ?? new Error("certs: keys expired");
    return keys.get(kid);
  }

  /** The verified claims of `token`, or throws saying why it is refused. */
  async function verify(token) {
    if (typeof token !== "string" || !token) throw new Error("no Access token");
    if (token.length > MAX_TOKEN_LENGTH) throw new Error("malformed token");
    const parts = token.split(".");
    if (parts.length !== 3) throw new Error("malformed token");
    let header, claims;
    try {
      header = JSON.parse(b64url(parts[0]).toString());
      claims = JSON.parse(b64url(parts[1]).toString());
    } catch { throw new Error("malformed token"); }
    if (!isPlainObject(header) || !isPlainObject(claims)) throw new Error("malformed token");
    if (header.alg !== "RS256") throw new Error("unexpected algorithm");
    if (typeof header.kid !== "string" || !header.kid || header.kid.length > 256) throw new Error("malformed token");
    const key = await keyFor(header.kid);
    if (!key) throw new Error("unknown signing key");
    const signed = Buffer.from(parts[0] + "." + parts[1]);
    if (!crypto.verify("RSA-SHA256", signed, key, b64url(parts[2]))) throw new Error("bad signature");
    const auds = Array.isArray(claims.aud) ? claims.aud : [claims.aud];
    if (!auds.includes(aud)) throw new Error("wrong audience");
    if (claims.iss !== issuer) throw new Error("wrong issuer");
    const t = now() / 1000;
    if (typeof claims.exp !== "number" || !Number.isFinite(claims.exp) || claims.exp + SKEW_S < t) throw new Error("expired");
    if (claims.nbf !== undefined && (typeof claims.nbf !== "number" || !Number.isFinite(claims.nbf) || claims.nbf - SKEW_S > t)) throw new Error("not yet valid");
    return claims;
  }

  return { verify };
}
