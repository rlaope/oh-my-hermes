import assert from "node:assert/strict";
import { createHash, generateKeyPairSync, sign } from "node:crypto";
import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { describe, it } from "node:test";
import { GuardError, compareSemver } from "../../omher/scripts/release-guard.mjs";
import {
  ANDROID_CERT_SHA256,
  FORK_REPO,
  MAC_UPDATER_PUBKEY,
  buildAndroidManifest,
  buildMacManifest,
  computeVersions,
  confirmForkPublished,
  precheckForkRelease,
  verifyAndroidManifest,
  verifyMacManifest,
  verifyMacPayload,
} from "./fork-release.mjs";

function makeEphemeralMinisignKey() {
  const { publicKey, privateKey } = generateKeyPairSync("ed25519");
  const jwk = publicKey.export({ format: "jwk" });
  const rawPub = Buffer.from(jwk.x, "base64url");
  assert.equal(rawPub.length, 32);
  const keyId = Buffer.from("1122334455667788", "hex");
  const pubBin = Buffer.concat([Buffer.from("Ed", "latin1"), keyId, rawPub]);
  const pubText = `untrusted comment: minisign public key: 8877665544332211\n${pubBin.toString("base64")}\n`;
  const pubkey = Buffer.from(pubText, "utf8").toString("base64");
  return { keyId, privateKey, pubkey };
}

function signMinisign(payload, { keyId, privateKey }, version) {
  const digest = createHash("blake2b512").update(payload).digest();
  const dataSig = sign(null, digest, privateKey);
  const sigBin = Buffer.concat([Buffer.from("ED", "latin1"), keyId, dataSig]);
  const trustedComment = `timestamp:1700000000\tfile:omher.app.tar.gz\tversion:${version}`;
  const globalSig = sign(null, Buffer.concat([dataSig, Buffer.from(trustedComment, "utf8")]), privateKey);
  const sigText = [
    "untrusted comment: signature from ephemeral test key",
    sigBin.toString("base64"),
    `trusted comment: ${trustedComment}`,
    globalSig.toString("base64"),
  ].join("\n");
  return Buffer.from(`${sigText}\n`, "utf8").toString("base64");
}

describe("computeVersions", () => {
  it("produces strictly monotonic SemVer and Android versionCode across run numbers", () => {
    const v9 = computeVersions({ macBase: "1.3.2", androidBase: "0.1.0", runNumber: 9 });
    const v10 = computeVersions({ macBase: "1.3.2", androidBase: "0.1.0", runNumber: 10 });
    const v100000 = computeVersions({ macBase: "1.3.2", androidBase: "0.1.0", runNumber: 100000 });

    assert.equal(v9.macVersion, "1.3.2-u000009");
    assert.equal(v10.macVersion, "1.3.2-u000010");
    assert.equal(v100000.macVersion, "1.3.2-u100000");
    assert.equal(v9.androidVersion, "0.1.0-u000009");
    assert.equal(v10.androidVersionCode, 10_000_010);
    assert.equal(v9.iosVersion, "0.1.0");
    assert.equal(v9.iosBuildNumber, "10000009");
    assert.equal(v10.iosBuildNumber, "10000010");
    assert.equal(compareSemver(v9.macVersion, v10.macVersion), -1);
    assert.equal(compareSemver(v10.macVersion, v100000.macVersion), -1);
    assert.equal(compareSemver(v100000.macVersion, "1.3.2"), -1);
    assert.equal(compareSemver("1.3.2-u000001", "1.3.3-u000001"), -1);
    assert.equal(compareSemver(v9.androidVersion, v10.androidVersion), -1);
  });

  it("handles pre-release base versions and sorts after upstream -rc", () => {
    const rcBuild = computeVersions({ macBase: "1.3.3-rc.1", androidBase: "0.1.0-rc.1", runNumber: 12 });
    assert.equal(rcBuild.macVersion, "1.3.3-rc.1.u000012");
    assert.equal(rcBuild.androidVersion, "0.1.0-rc.1.u000012");
    assert.equal(rcBuild.iosVersion, "0.1.0");
    assert.equal(rcBuild.iosBuildNumber, "10000012");
    assert.equal(compareSemver("1.3.3-rc.1", rcBuild.macVersion), -1);
    assert.equal(compareSemver(rcBuild.macVersion, "1.3.3"), -1);
  });

  it("rejects invalid run numbers or invalid base semver", () => {
    assert.throws(() => computeVersions({ macBase: "1.3.2", androidBase: "0.1.0", runNumber: 0 }), GuardError);
    assert.throws(() => computeVersions({ macBase: "1.3.2", androidBase: "0.1.0", runNumber: -1 }), GuardError);
    assert.throws(() => computeVersions({ macBase: "1.3.2", androidBase: "0.1.0", runNumber: "abc" }), GuardError);
    assert.throws(() => computeVersions({ macBase: "1.3", androidBase: "0.1.0", runNumber: 1 }), GuardError);
  });
});

describe("verifyMacManifest & verifyMacPayload", () => {
  it("verifies a valid manifest and rejects tampered payloads, wrong keys, version mismatches, and bad URLs", () => {
    const dir = mkdtempSync(path.join(tmpdir(), "fork-rel-mac-"));
    try {
      const kp = makeEphemeralMinisignKey();
      const kp2 = makeEphemeralMinisignKey();
      const version = "1.3.2-u000042";
      const tag = "omher-build-abcdef123456";
      const filename = `omher-${version}-macos-universal.app.tar.gz`;
      const payload = Buffer.from("fake universal macos tarball");
      writeFileSync(path.join(dir, filename), payload);
      const signature = signMinisign(payload, kp, version);

      const manifest = buildMacManifest({
        version,
        tag,
        repo: FORK_REPO,
        filename,
        signature,
        pubDate: "2026-12-14T03:00:00Z",
      });
      assert.equal(verifyMacManifest({ manifest, dir, repo: FORK_REPO, tag, pubkey: kp.pubkey }), true);

      assert.throws(
        () => verifyMacPayload({ payload, signature, version, pubkey: kp2.pubkey }),
        GuardError,
      );
      assert.throws(
        () => verifyMacPayload({ payload, signature, version, pubkey: MAC_UPDATER_PUBKEY }),
        GuardError,
      );
      assert.throws(
        () => verifyMacPayload({ payload: Buffer.from("tampered"), signature, version, pubkey: kp.pubkey }),
        GuardError,
      );
      assert.throws(
        () => verifyMacPayload({ payload, signature: signMinisign(payload, kp, "1.3.2-u000041"), version, pubkey: kp.pubkey }),
        /expected 1\.3\.2-u000042/,
      );

      const wrongRepo = structuredClone(manifest);
      wrongRepo.platforms["darwin-aarch64"].url = `https://github.com/other/repo/releases/download/${tag}/${filename}`;
      assert.throws(
        () => verifyMacManifest({ manifest: wrongRepo, dir, repo: FORK_REPO, tag, pubkey: kp.pubkey }),
        GuardError,
      );
    } finally {
      rmSync(dir, { recursive: true, force: true });
    }
  });
});

describe("verifyAndroidManifest", () => {
  it("verifies APK size, SHA-256, cert digest, and URL", () => {
    const dir = mkdtempSync(path.join(tmpdir(), "fork-rel-apk-"));
    try {
      const version = "0.1.0-u000042";
      const versionCode = 10_000_042;
      const tag = "omher-build-abcdef123456";
      const filename = `omher-mobile-${version}-arm64.apk`;
      const apk = Buffer.from("fake signed android apk bytes");
      const sha256 = createHash("sha256").update(apk).digest("hex");
      writeFileSync(path.join(dir, filename), apk);

      const manifest = buildAndroidManifest({
        version,
        versionCode,
        tag,
        repo: FORK_REPO,
        filename,
        sha256,
        bytes: apk.length,
        certSha256: ANDROID_CERT_SHA256,
        pubDate: "2026-12-14T03:00:00Z",
      });
      assert.equal(verifyAndroidManifest({ manifest, dir, repo: FORK_REPO, tag }), true);

      assert.throws(
        () => verifyAndroidManifest({ manifest: { ...manifest, sha256: "0".repeat(64) }, dir, repo: FORK_REPO, tag }),
        /sha256/,
      );
      assert.throws(
        () => verifyAndroidManifest({ manifest: { ...manifest, bytes: apk.length + 1 }, dir, repo: FORK_REPO, tag }),
        /size/,
      );
      assert.throws(
        () => verifyAndroidManifest({ manifest: { ...manifest, certSha256: "f".repeat(64) }, dir, repo: FORK_REPO, tag }),
        /certSha256/,
      );
      assert.throws(
        () => verifyAndroidManifest({ manifest: { ...manifest, url: "https://example.com/app.apk" }, dir, repo: FORK_REPO, tag }),
        GuardError,
      );
    } finally {
      rmSync(dir, { recursive: true, force: true });
    }
  });
});

describe("precheckForkRelease", () => {
  const mkMac = (version, sig = "sig1", url = `https://github.com/${FORK_REPO}/releases/download/omher-build-1/app.tar.gz`) => ({
    version,
    notes: `omher ${version}`,
    pub_date: "2026-12-14T03:00:00Z",
    platforms: {
      "darwin-aarch64": { signature: sig, url },
      "darwin-x86_64": { signature: sig, url },
    },
  });
  const mkApk = (version, versionCode, sha256 = "a".repeat(64)) => ({
    version,
    versionCode,
    pub_date: "2026-12-14T03:00:00Z",
    sha256,
    bytes: 1234,
    certSha256: ANDROID_CERT_SHA256,
    url: `https://github.com/${FORK_REPO}/releases/download/omher-build-1/app.apk`,
  });

  it("allows first publish, strict upgrades, and identical re-runs", () => {
    const first = precheckForkRelease({
      macManifest: mkMac("1.3.2-u000001"),
      androidManifest: mkApk("0.1.0-u000001", 10_000_001),
      liveMac: null,
      liveAndroid: null,
    });
    assert.equal(first.length, 2);

    const upgrade = precheckForkRelease({
      macManifest: mkMac("1.3.2-u000002"),
      androidManifest: mkApk("0.1.0-u000002", 10_000_002),
      liveMac: mkMac("1.3.2-u000001"),
      liveAndroid: mkApk("0.1.0-u000001", 10_000_001),
    });
    assert.match(upgrade[0], /> live/);
    assert.match(upgrade[1], /> live/);

    const same = precheckForkRelease({
      macManifest: mkMac("1.3.2-u000002"),
      androidManifest: mkApk("0.1.0-u000002", 10_000_002),
      liveMac: mkMac("1.3.2-u000002"),
      liveAndroid: mkApk("0.1.0-u000002", 10_000_002),
    });
    assert.match(same[0], /idempotent/);
    assert.match(same[1], /idempotent/);
  });

  it("refuses downgrades or conflicting payloads", () => {
    assert.throws(
      () =>
        precheckForkRelease({
          macManifest: mkMac("1.3.2-u000001"),
          androidManifest: mkApk("0.1.0-u000002", 10_000_002),
          liveMac: mkMac("1.3.2-u000002"),
          liveAndroid: mkApk("0.1.0-u000001", 10_000_001),
        }),
      /downgrade/,
    );
    assert.throws(
      () =>
        precheckForkRelease({
          macManifest: mkMac("1.3.2-u000003"),
          androidManifest: mkApk("0.1.0-u000001", 10_000_001),
          liveMac: mkMac("1.3.2-u000002"),
          liveAndroid: mkApk("0.1.0-u000002", 10_000_002),
        }),
      /downgrade/,
    );
    assert.throws(
      () =>
        precheckForkRelease({
          macManifest: mkMac("1.3.2-u000002", "sig2"),
          androidManifest: mkApk("0.1.0-u000002", 10_000_002),
          liveMac: mkMac("1.3.2-u000002", "sig1"),
          liveAndroid: mkApk("0.1.0-u000002", 10_000_002),
        }),
      /conflicting/,
    );
  });
});

describe("confirmForkPublished", () => {
  it("retries until both manifests match and fails if exhausted", async () => {
    const mac = { version: "1.3.2-u000005" };
    const apk = { version: "0.1.0-u000005", versionCode: 10_000_005 };
    let count = 0;
    const fetchImpl = async (url) => {
      count += 1;
      if (count <= 2) return new Response("not found", { status: 404 });
      const body = url.endsWith("android-latest.json") ? apk : mac;
      return new Response(JSON.stringify(body), { status: 200 });
    };
    const attempt = await confirmForkPublished({
      urls: [
        { url: "https://example.test/latest.json", expected: mac },
        { url: "https://example.test/android-latest.json", expected: apk },
      ],
      attempts: 3,
      delayMs: 0,
      fetchImpl,
      wait: async () => {},
    });
    assert.equal(attempt, 2);

    await assert.rejects(
      () =>
        confirmForkPublished({
          urls: [{ url: "https://example.test/latest.json", expected: mac }],
          attempts: 2,
          delayMs: 0,
          fetchImpl: async () => new Response("not found", { status: 404 }),
          wait: async () => {},
        }),
      /404/,
    );
  });
});
