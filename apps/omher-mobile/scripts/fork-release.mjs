// Release manifest builder, cryptographic verifier, downgrade guard, and live-readback
// confirmation for winstar0070/oh-my-hermes fork auto-updates (macOS + Android) and iOS TestFlight metadata.
// Node built-ins only, reusing minisign/SemVer primitives from ../../omher/scripts/release-guard.mjs.

import { createHash } from "node:crypto";
import { appendFileSync, readFileSync, statSync, writeFileSync } from "node:fs";
import path from "node:path";
import { pathToFileURL } from "node:url";
import {
  GuardError,
  compareSemver,
  decodePublicKey,
  fetchPublished,
  parseSemver,
  sameManifest,
  samePayloads,
  verifySignature,
} from "../../omher/scripts/release-guard.mjs";

export const FORK_REPO = "winstar0070/oh-my-hermes";
export const POINTER_TAG = "omher-fork-latest";
export const MAC_UPDATER_PUBKEY =
  "dW50cnVzdGVkIGNvbW1lbnQ6IG1pbmlzaWduIHB1YmxpYyBrZXk6IDUxNDM1NDA2QzRGNjQxNEQKUldSTlFmYkVCbFJEVWRPZ1dUSGNGQVllN1Y4YlJFOWk0N1BzUHBNT05aSXdNQjQ3NFIzMk82VzYK";
export const ANDROID_CERT_SHA256 =
  "5779bed62b137a85be1bda5f947dada55108b0e8227bf4ddd0e9a0c5bd4357ef";

export const MAX_APK_BYTES = 300 * 1024 * 1024;
const MAC_PLATFORMS = ["darwin-aarch64", "darwin-x86_64"];
const RFC3339 = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$/;
const SHA256_HEX = /^[0-9a-f]{64}$/;
const FILENAME_SAFE = /^[A-Za-z0-9._-]+$/;

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

function assertSafeFilename(name, ext) {
  if (
    typeof name !== "string" ||
    !name ||
    !FILENAME_SAFE.test(name) ||
    name === "." ||
    name === ".." ||
    name.includes("..") ||
    !name.endsWith(ext)
  ) {
    throw new GuardError(`invalid release filename ${JSON.stringify(name)} (expected *${ext})`);
  }
}

function appendRunSuffix(base, runPad) {
  if (!parseSemver(base)) {
    throw new GuardError(`base version is not valid semver: ${JSON.stringify(base)}`);
  }
  const coreOnly = base.split("+", 1)[0];
  const sep = coreOnly.includes("-") ? "." : "-";
  const version = `${coreOnly}${sep}u${runPad}`;
  if (!parseSemver(version)) {
    throw new GuardError(`computed version is not valid semver: ${JSON.stringify(version)}`);
  }
  return version;
}

/**
 * Computes strictly monotonic macOS, Android, and iOS versions from base versions and GitHub run number.
 */
export function computeVersions({ macBase, androidBase, runNumber }) {
  const n = typeof runNumber === "string" && /^\d+$/.test(runNumber) ? Number(runNumber) : runNumber;
  if (!Number.isInteger(n) || n < 1 || n > 2_000_000_000) {
    throw new GuardError(`runNumber must be a positive integer within Android range: ${JSON.stringify(runNumber)}`);
  }
  const runPad = String(n).padStart(6, "0");
  const macVersion = appendRunSuffix(macBase, runPad);
  const androidVersion = appendRunSuffix(androidBase, runPad);
  const androidVersionCode = 10_000_000 + n;
  const parsedAndroid = parseSemver(androidBase);
  if (!parsedAndroid) {
    throw new GuardError(`androidBase is not valid semver: ${JSON.stringify(androidBase)}`);
  }
  const iosVersion = parsedAndroid.core.map(String).join(".");
  if (!/^\d+\.\d+\.\d+$/.test(iosVersion)) {
    throw new GuardError(`computed iosVersion is invalid: ${JSON.stringify(iosVersion)}`);
  }
  const iosBuildNumber = String(androidVersionCode);
  return { macVersion, androidVersion, androidVersionCode, iosVersion, iosBuildNumber };
}

/**
 * Builds the Tauri static updater manifest (`latest.json`) for universal macOS builds.
 */
export function buildMacManifest({
  version,
  tag,
  repo = FORK_REPO,
  filename,
  signature,
  pubDate = new Date().toISOString().replace(/\.\d{3}Z$/, "Z"),
}) {
  if (!parseSemver(version)) throw new GuardError(`invalid macOS version: ${JSON.stringify(version)}`);
  if (typeof tag !== "string" || !tag.startsWith("omher-build-")) {
    throw new GuardError(`invalid release tag: ${JSON.stringify(tag)}`);
  }
  assertSafeFilename(filename, ".app.tar.gz");
  if (typeof signature !== "string" || !signature.trim()) {
    throw new GuardError("macOS updater signature is empty");
  }
  if (!RFC3339.test(pubDate)) throw new GuardError(`invalid pubDate: ${JSON.stringify(pubDate)}`);
  const url = `https://github.com/${repo}/releases/download/${tag}/${filename}`;
  return {
    version,
    notes: `omher ${version}`,
    pub_date: pubDate,
    platforms: {
      "darwin-aarch64": { signature: signature.trim(), url },
      "darwin-x86_64": { signature: signature.trim(), url },
    },
  };
}

/**
 * Verifies a single macOS updater payload against its minisign signature and pinned public key,
 * enforcing that the signed version matches `version`.
 */
export function verifyMacPayload({ payload, signature, version, pubkey = MAC_UPDATER_PUBKEY }) {
  decodePublicKey(pubkey);
  const signedVersion = verifySignature(payload, signature, pubkey);
  if (signedVersion !== version) {
    throw new GuardError(
      `macOS updater payload was signed for version ${signedVersion ?? "(none)"}, expected ${version}`,
    );
  }
  return signedVersion;
}

/**
 * Validates `latest.json` shape, platform URLs, and every platform's minisign signature in `dir`.
 */
export function verifyMacManifest({
  manifest,
  dir,
  repo = FORK_REPO,
  tag,
  pubkey = MAC_UPDATER_PUBKEY,
}) {
  if (!manifest || typeof manifest !== "object" || Array.isArray(manifest)) {
    throw new GuardError("latest.json is not an object");
  }
  const { version, notes, pub_date: pubDate, platforms } = manifest;
  if (!parseSemver(version)) throw new GuardError(`latest.json version is not semver: ${JSON.stringify(version)}`);
  if (typeof notes !== "string" || !notes.trim()) throw new GuardError("latest.json has no notes");
  if (typeof pubDate !== "string" || !RFC3339.test(pubDate)) {
    throw new GuardError("latest.json pub_date is not an RFC 3339 timestamp");
  }
  if (!platforms || typeof platforms !== "object" || Array.isArray(platforms)) {
    throw new GuardError("latest.json has no platforms");
  }
  const want = [...MAC_PLATFORMS].sort();
  const got = Object.keys(platforms).sort();
  if (want.join() !== got.join()) {
    throw new GuardError(`latest.json platforms are ${got.join(", ")}; expected ${want.join(", ")}`);
  }
  if (typeof tag !== "string" || !tag.startsWith("omher-build-")) {
    throw new GuardError(`release tag must start with omher-build-: ${JSON.stringify(tag)}`);
  }
  const prefix = `https://github.com/${repo}/releases/download/${tag}/`;
  for (const target of want) {
    const entry = platforms[target];
    if (!entry || typeof entry.signature !== "string" || !entry.signature.trim()) {
      throw new GuardError(`latest.json ${target} has no signature`);
    }
    if (typeof entry.url !== "string" || !entry.url.startsWith(prefix)) {
      throw new GuardError(`latest.json ${target} url ${JSON.stringify(entry.url)} does not start with ${prefix}`);
    }
    const filename = entry.url.slice(prefix.length);
    assertSafeFilename(filename, ".app.tar.gz");
    const filePath = path.join(dir, filename);
    if (!statSync(filePath, { throwIfNoEntry: false })?.isFile()) {
      throw new GuardError(`missing macOS updater payload file: ${filePath}`);
    }
    const payload = readFileSync(filePath);
    try {
      verifyMacPayload({ payload, signature: entry.signature, version, pubkey });
    } catch (err) {
      throw err instanceof GuardError ? new GuardError(`${target} (${filename}): ${err.message}`) : err;
    }
  }
  return true;
}

/**
 * Builds the Android companion updater manifest (`android-latest.json`).
 */
export function buildAndroidManifest({
  version,
  versionCode,
  tag,
  repo = FORK_REPO,
  filename,
  sha256,
  bytes,
  certSha256 = ANDROID_CERT_SHA256,
  pubDate = new Date().toISOString().replace(/\.\d{3}Z$/, "Z"),
}) {
  if (!parseSemver(version)) throw new GuardError(`invalid Android version: ${JSON.stringify(version)}`);
  if (!Number.isInteger(versionCode) || versionCode < 1) {
    throw new GuardError(`invalid Android versionCode: ${JSON.stringify(versionCode)}`);
  }
  if (typeof tag !== "string" || !tag.startsWith("omher-build-")) {
    throw new GuardError(`invalid release tag: ${JSON.stringify(tag)}`);
  }
  assertSafeFilename(filename, ".apk");
  if (typeof sha256 !== "string" || !SHA256_HEX.test(sha256)) {
    throw new GuardError(`invalid sha256 digest: ${JSON.stringify(sha256)}`);
  }
  if (typeof certSha256 !== "string" || !SHA256_HEX.test(certSha256)) {
    throw new GuardError(`invalid certSha256 digest: ${JSON.stringify(certSha256)}`);
  }
  if (!Number.isInteger(bytes) || bytes < 1 || bytes > MAX_APK_BYTES) {
    throw new GuardError(`invalid APK byte size: ${JSON.stringify(bytes)}`);
  }
  if (!RFC3339.test(pubDate)) throw new GuardError(`invalid pubDate: ${JSON.stringify(pubDate)}`);
  return {
    version,
    versionCode,
    pub_date: pubDate,
    sha256,
    bytes,
    certSha256,
    url: `https://github.com/${repo}/releases/download/${tag}/${filename}`,
  };
}

/**
 * Validates `android-latest.json` against the APK file in `dir` and pinned signing certificate digest.
 */
export function verifyAndroidManifest({
  manifest,
  dir,
  repo = FORK_REPO,
  tag,
  certSha256 = ANDROID_CERT_SHA256,
}) {
  if (!manifest || typeof manifest !== "object" || Array.isArray(manifest)) {
    throw new GuardError("android-latest.json is not an object");
  }
  const { version, versionCode, pub_date: pubDate, sha256, bytes, certSha256: gotCert, url } = manifest;
  if (!parseSemver(version)) throw new GuardError(`android-latest.json version is not semver: ${JSON.stringify(version)}`);
  if (!Number.isInteger(versionCode) || versionCode < 1) {
    throw new GuardError(`android-latest.json versionCode is invalid: ${JSON.stringify(versionCode)}`);
  }
  if (typeof pubDate !== "string" || !RFC3339.test(pubDate)) {
    throw new GuardError("android-latest.json pub_date is not an RFC 3339 timestamp");
  }
  if (typeof sha256 !== "string" || !SHA256_HEX.test(sha256)) {
    throw new GuardError(`android-latest.json sha256 is invalid: ${JSON.stringify(sha256)}`);
  }
  if (gotCert !== certSha256) {
    throw new GuardError(`android-latest.json certSha256 ${JSON.stringify(gotCert)} does not match pinned ${certSha256}`);
  }
  if (!Number.isInteger(bytes) || bytes < 1 || bytes > MAX_APK_BYTES) {
    throw new GuardError(`android-latest.json bytes is out of bounds: ${JSON.stringify(bytes)}`);
  }
  if (typeof tag !== "string" || !tag.startsWith("omher-build-")) {
    throw new GuardError(`release tag must start with omher-build-: ${JSON.stringify(tag)}`);
  }
  const prefix = `https://github.com/${repo}/releases/download/${tag}/`;
  if (typeof url !== "string" || !url.startsWith(prefix)) {
    throw new GuardError(`android-latest.json url ${JSON.stringify(url)} does not start with ${prefix}`);
  }
  const filename = url.slice(prefix.length);
  assertSafeFilename(filename, ".apk");
  const filePath = path.join(dir, filename);
  if (!statSync(filePath, { throwIfNoEntry: false })?.isFile()) {
    throw new GuardError(`missing Android APK file: ${filePath}`);
  }
  const apkBytes = readFileSync(filePath);
  if (apkBytes.length !== bytes) {
    throw new GuardError(`Android APK size ${apkBytes.length} != manifest bytes ${bytes}`);
  }
  const actualSha = createHash("sha256").update(apkBytes).digest("hex");
  if (actualSha !== sha256) {
    throw new GuardError(`Android APK sha256 ${actualSha} != manifest sha256 ${sha256}`);
  }
  return true;
}

/**
 * Ensures publishing `macManifest` and `androidManifest` over `liveMac` / `liveAndroid` is strictly
 * monotonic or an identical re-run of the already-published payload.
 */
export function precheckForkRelease({ macManifest, androidManifest, liveMac, liveAndroid }) {
  const lines = [];
  if (liveMac === null) {
    lines.push(`macOS: no live latest.json yet, first publish of ${macManifest.version}`);
  } else {
    if (!parseSemver(liveMac?.version)) {
      throw new GuardError(`live latest.json has invalid version ${JSON.stringify(liveMac?.version)}`);
    }
    const cmp = compareSemver(macManifest.version, liveMac.version);
    if (cmp > 0) {
      lines.push(`macOS: ${macManifest.version} > live ${liveMac.version}`);
    } else if (cmp === 0 && samePayloads(macManifest, liveMac)) {
      lines.push(`macOS: ${macManifest.version} matches live payloads (idempotent re-run)`);
    } else {
      throw new GuardError(
        cmp < 0
          ? `refusing macOS downgrade: ${macManifest.version} < live ${liveMac.version}`
          : `refusing conflicting macOS rewrite for same version ${macManifest.version}`,
      );
    }
  }

  if (liveAndroid === null) {
    lines.push(`Android: no live android-latest.json yet, first publish of ${androidManifest.version} (${androidManifest.versionCode})`);
  } else {
    if (!Number.isInteger(liveAndroid?.versionCode) || liveAndroid.versionCode < 1) {
      throw new GuardError(`live android-latest.json has invalid versionCode ${JSON.stringify(liveAndroid?.versionCode)}`);
    }
    const cmpCode = androidManifest.versionCode - liveAndroid.versionCode;
    const sameAndroid =
      cmpCode === 0 &&
      androidManifest.version === liveAndroid.version &&
      androidManifest.sha256 === liveAndroid.sha256 &&
      androidManifest.bytes === liveAndroid.bytes &&
      androidManifest.certSha256 === liveAndroid.certSha256 &&
      androidManifest.url === liveAndroid.url;
    if (cmpCode > 0) {
      lines.push(`Android: versionCode ${androidManifest.versionCode} > live ${liveAndroid.versionCode}`);
    } else if (sameAndroid) {
      lines.push(`Android: versionCode ${androidManifest.versionCode} matches live payload (idempotent re-run)`);
    } else {
      throw new GuardError(
        cmpCode < 0
          ? `refusing Android downgrade: versionCode ${androidManifest.versionCode} < live ${liveAndroid.versionCode}`
          : `refusing conflicting Android rewrite for same versionCode ${androidManifest.versionCode}`,
      );
    }
  }
  return lines;
}

/**
 * Confirms every `{ url, expected }` manifest is readable publicly and matches `expected`.
 */
export async function confirmForkPublished({
  urls,
  attempts = 30,
  delayMs = 10_000,
  fetchImpl = fetch,
  wait = sleep,
  log = () => {},
}) {
  if (!Array.isArray(urls) || urls.length === 0) {
    throw new GuardError("confirmForkPublished requires at least one manifest URL");
  }
  let lastErrors = [];
  for (let i = 1; i <= attempts; i++) {
    const errors = [];
    for (const { url, expected } of urls) {
      try {
        const got = await fetchPublished(url, fetchImpl);
        if (!got) {
          errors.push(`${url} answered 404`);
        } else if (!sameManifest(got, expected)) {
          errors.push(`${url} serves ${JSON.stringify(got.version ?? got)} instead of ${JSON.stringify(expected.version)}`);
        }
      } catch (err) {
        if (!(err instanceof GuardError) && !(err instanceof TypeError)) throw err;
        errors.push(`${url}: ${err.message}`);
      }
    }
    if (errors.length === 0) return i;
    lastErrors = errors;
    log(`attempt ${i}/${attempts}: ${errors.join("; ")}`);
    if (i < attempts) await wait(delayMs);
  }
  throw new GuardError(`live manifest confirmation failed after ${attempts} attempts: ${lastErrors.join("; ")}`);
}

// ---- CLI ----

function parseArgs(argv) {
  const out = { _: [] };
  for (let i = 0; i < argv.length; i++) {
    const arg = argv[i];
    if (arg.startsWith("--")) {
      const key = arg.slice(2);
      const next = argv[i + 1];
      if (next === undefined || next.startsWith("--")) out[key] = "true";
      else {
        out[key] = next;
        i += 1;
      }
    } else {
      out._.push(arg);
    }
  }
  return out;
}

function need(opts, name) {
  const value = opts[name];
  if (typeof value !== "string" || !value) throw new GuardError(`--${name} is required`);
  return value;
}

const readJson = (file) => JSON.parse(readFileSync(file, "utf8"));

async function fetchWithRetry(url) {
  for (let attempt = 1; ; attempt++) {
    try {
      return await fetchPublished(url);
    } catch (err) {
      if (attempt >= 3 || !(err instanceof GuardError || err instanceof TypeError)) throw err;
      console.log(`reading ${url} failed (${err.message}), retrying`);
      await sleep(5_000);
    }
  }
}

async function main(argv) {
  const opts = parseArgs(argv);
  const [command] = opts._;

  if (command === "meta") {
    const macConf = readJson(need(opts, "mac-config"));
    const androidConf = readJson(need(opts, "android-config"));
    const runNumber = Number(need(opts, "run-number"));
    const sha = need(opts, "sha");
    if (!/^[0-9a-f]{12,64}$/i.test(sha)) {
      throw new GuardError(`invalid commit SHA: ${JSON.stringify(sha)}`);
    }
    const shortSha = sha.slice(0, 12).toLowerCase();
    const releaseTag = `omher-build-${shortSha}`;
    const versions = computeVersions({
      macBase: macConf.version,
      androidBase: androidConf.version,
      runNumber,
    });
    const out = { ...versions, shortSha, releaseTag };
    if (opts["github-output"]) {
      const lines = [
        `macos_version=${versions.macVersion}`,
        `android_version=${versions.androidVersion}`,
        `android_version_code=${versions.androidVersionCode}`,
        `ios_version=${versions.iosVersion}`,
        `ios_build_number=${versions.iosBuildNumber}`,
        `short_sha=${shortSha}`,
        `release_tag=${releaseTag}`,
      ];
      appendFileSync(opts["github-output"], `${lines.join("\n")}\n`, "utf8");
    }
    console.log(JSON.stringify(out, null, 2));
    return;
  }

  if (command === "verify-mac") {
    const file = need(opts, "file");
    const sigFile = need(opts, "sig");
    const version = need(opts, "version");
    const pubkey = opts.pubkey ?? MAC_UPDATER_PUBKEY;
    const payload = readFileSync(file);
    const signature = readFileSync(sigFile, "utf8").trim();
    const signed = verifyMacPayload({ payload, signature, version, pubkey });
    console.log(`${path.basename(file)} verifies against pinned key for ${signed}`);
    return;
  }

  if (command === "build-manifests") {
    const repo = opts.repo ?? FORK_REPO;
    const tag = need(opts, "tag");
    const macVersion = need(opts, "mac-version");
    const macFile = need(opts, "mac-file");
    const macSig = readFileSync(need(opts, "mac-sig"), "utf8").trim();
    const androidVersion = need(opts, "android-version");
    const androidVersionCode = Number(need(opts, "android-version-code"));
    const androidFile = need(opts, "android-file");
    const androidDir = need(opts, "dir");
    const outDir = opts["out-dir"] ?? androidDir;
    const pubDate = opts["pub-date"] ?? new Date().toISOString().replace(/\.\d{3}Z$/, "Z");

    const apkBytes = readFileSync(path.join(androidDir, androidFile));
    const apkSha = createHash("sha256").update(apkBytes).digest("hex");

    const macManifest = buildMacManifest({
      version: macVersion,
      tag,
      repo,
      filename: macFile,
      signature: macSig,
      pubDate,
    });
    const androidManifest = buildAndroidManifest({
      version: androidVersion,
      versionCode: androidVersionCode,
      tag,
      repo,
      filename: androidFile,
      sha256: apkSha,
      bytes: apkBytes.length,
      certSha256: opts["cert-sha256"] ?? ANDROID_CERT_SHA256,
      pubDate,
    });
    writeFileSync(path.join(outDir, "latest.json"), `${JSON.stringify(macManifest, null, 2)}\n`, "utf8");
    writeFileSync(path.join(outDir, "android-latest.json"), `${JSON.stringify(androidManifest, null, 2)}\n`, "utf8");
    console.log(`wrote latest.json (${macVersion}) and android-latest.json (${androidVersion}, code ${androidVersionCode})`);
    return;
  }

  if (command === "verify") {
    const dir = need(opts, "dir");
    const repo = opts.repo ?? FORK_REPO;
    const tag = need(opts, "tag");
    const macManifest = readJson(opts["mac-manifest"] ?? path.join(dir, "latest.json"));
    const androidManifest = readJson(opts["android-manifest"] ?? path.join(dir, "android-latest.json"));
    verifyMacManifest({
      manifest: macManifest,
      dir,
      repo,
      tag,
      pubkey: opts.pubkey ?? MAC_UPDATER_PUBKEY,
    });
    verifyAndroidManifest({
      manifest: androidManifest,
      dir,
      repo,
      tag,
      certSha256: opts["cert-sha256"] ?? ANDROID_CERT_SHA256,
    });
    console.log(`verified latest.json (${macManifest.version}) and android-latest.json (${androidManifest.version}, code ${androidManifest.versionCode})`);
    return;
  }

  if (command === "precheck") {
    const repo = opts.repo ?? FORK_REPO;
    const pointerTag = opts["pointer-tag"] ?? POINTER_TAG;
    const macManifest = readJson(need(opts, "mac-manifest"));
    const androidManifest = readJson(need(opts, "android-manifest"));
    const macUrl = `https://github.com/${repo}/releases/download/${pointerTag}/latest.json`;
    const androidUrl = `https://github.com/${repo}/releases/download/${pointerTag}/android-latest.json`;
    const [liveMac, liveAndroid] = await Promise.all([fetchWithRetry(macUrl), fetchWithRetry(androidUrl)]);
    const lines = precheckForkRelease({ macManifest, androidManifest, liveMac, liveAndroid });
    for (const line of lines) console.log(line);
    return;
  }

  if (command === "confirm") {
    const repo = opts.repo ?? FORK_REPO;
    const pointerTag = opts["pointer-tag"] ?? POINTER_TAG;
    const macManifest = readJson(need(opts, "mac-manifest"));
    const androidManifest = readJson(need(opts, "android-manifest"));
    const attempts = Number(opts.attempts ?? 30);
    const delayMs = Number(opts.delay ?? 10) * 1000;
    const n = await confirmForkPublished({
      urls: [
        {
          url: `https://github.com/${repo}/releases/download/${pointerTag}/latest.json`,
          expected: macManifest,
        },
        {
          url: `https://github.com/${repo}/releases/download/${pointerTag}/android-latest.json`,
          expected: androidManifest,
        },
      ],
      attempts,
      delayMs,
      log: console.log,
    });
    console.log(`confirmed live latest.json and android-latest.json on attempt ${n}`);
    return;
  }

  throw new GuardError(
    "usage: fork-release.mjs meta|verify-mac|build-manifests|verify|precheck|confirm ...",
  );
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  main(process.argv.slice(2)).catch((err) => {
    console.error(`fork-release: ${err instanceof GuardError ? err.message : err?.stack ?? err}`);
    process.exit(1);
  });
}
