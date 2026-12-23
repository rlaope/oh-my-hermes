"""Real clone installers and catalog projection parity; no host execution claims."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from _cli_harness import run_cli

ROOT = Path(__file__).resolve().parents[1]
# A whole-pack install.sh/install.ps1 forks or copies per file; Windows runners
# take close to a minute for the full pack, so allow three.
INSTALL_SCRIPT_TIMEOUT = 180
HOSTS = ("cursor", "claude", "codex", "opencode", "openclaw", "pi", "antigravity")
ADAPTER_FILES = ("install.sh", "install.ps1", "manifest.json")
# One host per pack root. The other five are cursor's scripts with another name,
# which test_installers_differ_only_in_host_name_and_pack_paths holds them to.
ROOT_HOSTS = ("cursor", "claude")
POWERSHELL = shutil.which("pwsh") or shutil.which("powershell")
# What PowerShell itself writes into the home it is given: on Linux as seen with 7.7.1,
# on Windows from Microsoft's documentation and, for the CLR log of 5.1, sandbox reports.
SHELL_OWN = (
    ".cache/powershell/", ".dotnet/corefx/",
    "AppData/Local/Microsoft/PowerShell/", "AppData/Local/Microsoft/Windows/PowerShell/",
    "AppData/Local/Microsoft/Windows/Caches/", "AppData/Local/Microsoft/CLR_v4.0/UsageLogs/",
)
# Three committed skills: bodies, references, and support data the installers
# must not overwrite. `ulw-work/SKILL.md` is not the last row, so dropping or
# moving it leaves the inventory valid JSON.
SMALL_PACK = (
    "omh-ask/SKILL.md", "omh-show-reel/SKILL.md", "omh-show-reel/references/brief-and-locales.md",
    "omh-show-reel/toolkit/README.md", "omh-show-reel/toolkit/scripts/timeline.py",
    "ulw-work/SKILL.md", "ulw-work/references/details.md",
)


def tree(root):
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*") if p.is_file()}


FOREIGN = "my-skill/SKILL.md"
# Source tampering both installers must refuse before any write. The layout
# cases are JSON a reader of the copied receipt accepts, so a row the installer
# skipped or invented would change which files that receipt claims to own.
TAMPERING = (
    "modified", "missing", "extra", "inventory_missing", "inventory_row_dropped",
    "row_six_space", "row_no_space", "row_top_level_four_space", "row_outside_files",
    "row_parent_escape", "row_dot_alias", "row_extra", "row_duplicate", "row_case_variant",
)


def pack_dir(host):
    """The committed pack `host`'s installers copy (Claude Code has its own copy)."""
    return json.loads((ROOT / f".{host}/manifest.json").read_bytes())["source"]


def small_pack():
    return {path: (ROOT / "agent-skills" / path).read_bytes().decode("utf-8") for path in SMALL_PACK}


def cli_pack_is_small():
    """The CLI generates the small pack instead of the 400-file catalog."""
    return patch("omh.install.agent_skills_projection.agent_skill_files", side_effect=small_pack)


def small_checkout(clone):
    """A checkout with every host's committed installers and a small pack.

    The installers copy whatever the inventory beside them lists. They start
    several programs per file, about half a minute for the whole catalog in Git
    Bash, so only test_*install_equality copies all of it. A loop that stops early
    passes on seven files; test_*whole_pack_is_checked_to_its_last_rows is for that.
    """
    from omh.install.agent_skills_projection import MANIFEST_NAME, agent_skills_manifest
    portable = small_pack()
    # One line more in Claude's copy: installing the other pack must show.
    claude = {**portable, "omh-ask/SKILL.md": portable["omh-ask/SKILL.md"] + "Claude copy.\n"}
    for pack, files in (("agent-skills", portable), (pack_dir("claude"), claude)):
        receipt = json.dumps(agent_skills_manifest(files), indent=2, sort_keys=True) + "\n"
        for relative, content in {**files, MANIFEST_NAME: receipt}.items():
            path = clone / pack / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content.encode("utf-8"))
    for host in HOSTS:
        (clone / f".{host}").mkdir(exist_ok=True)
        for name in ADAPTER_FILES:
            shutil.copyfile(ROOT / f".{host}" / name, clone / f".{host}" / name)


class InstallerNeedsItsOwnHome(subprocess.Popen):
    """Refuses to start an installer that would see the home of whoever runs the tests."""

    RUNNER = {name: os.environ.get(name) for name in ("HOME", "USERPROFILE")}

    def __init__(self, args, *rest, env=None, **options):
        words = [args] if isinstance(args, (str, os.PathLike)) else args
        # `git check-attr` names the installers and starts none.
        if words[0] != "git" and any(str(word).endswith(("install.sh", "install.ps1")) for word in words):
            for name, runner in self.RUNNER.items():
                if not (env or {}).get(name) or env[name] == runner:
                    raise AssertionError(f"give this installer its own {name}: {args}")
        super().__init__(args, *rest, env=env, **options)


def install(shell, checkout, host, cwd, *, user=False, env=None):
    if env is None:  # never the home of whoever runs the tests
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as home:
            return install(shell, checkout, host, cwd, user=user, env={**os.environ, "HOME": home, "USERPROFILE": home})
    if shell == "sh":
        command = ["sh", str(checkout / f".{host}/install.sh"), *(["--user"] if user else [])]
    else:
        command = [shell, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                   "-File", str(checkout / f".{host}/install.ps1"), *(["-User"] if user else [])]
    return subprocess.run(command, cwd=cwd, env=env, capture_output=True, text=True, timeout=INSTALL_SCRIPT_TIMEOUT)


def tamper(case, clone, mutation, pack="agent-skills", subject="omh-ask"):
    """`subject` is the skill whose row is aliased or repeated in another case."""
    path = clone / pack / "ulw-work/SKILL.md"
    inventory = clone / pack / ".omh-agent-skills-manifest.json"
    text = inventory.read_text(encoding="utf-8")
    lines = text.splitlines(keepends=True)
    first = next(index for index, line in enumerate(lines) if line.startswith('    "'))
    digest = "a" * 64

    def row(name):
        return next(line for line in lines if line.startswith(f'    "{name}": '))

    if mutation == "modified":
        path.write_bytes(path.read_bytes() + b"tampered")
        return
    if mutation == "missing":
        path.unlink()
        return
    if mutation == "extra":
        (path.parent / "extra.txt").write_bytes(b"extra")
        return
    if mutation == "inventory_missing":
        inventory.unlink()
        return
    if mutation == "inventory_row_dropped":
        text = text.replace(row("ulw-work/SKILL.md"), "")
    elif mutation == "row_six_space":
        text = text.replace(lines[first], lines[first] + f'      "{FOREIGN}": "{digest}",\n')
    elif mutation == "row_no_space":
        text = text.replace(lines[first], lines[first] + f'    "{FOREIGN}":"{digest}",\n')
    elif mutation == "row_top_level_four_space":
        moved = row("ulw-work/SKILL.md")
        text = text.replace(moved, "").replace('  "files": {\n', moved + '  "files": {\n')
    elif mutation == "row_outside_files":
        text = text.replace('  "schema_version"', f'  "{FOREIGN}": "{digest}",\n  "schema_version"')
    elif mutation == "row_parent_escape":
        readme = (clone / pack).parent / "README.md"
        readme.write_bytes(b"outside the pack\n")
        target = row("omh-ask/SKILL.md")
        (clone / pack / "omh-ask/SKILL.md").unlink()
        text = text.replace(target, f'    "../README.md": "{hashlib.sha256(readme.read_bytes()).hexdigest()}",\n')
    elif mutation == "row_dot_alias":
        text = text.replace(f'    "{subject}/SKILL.md": ', f'    "{subject}/./SKILL.md": ')
    elif mutation == "row_extra":
        text = text.replace(lines[first], lines[first] + f'    "{FOREIGN}": "{digest}",\n')
    elif mutation == "row_duplicate":
        text = text.replace(lines[first], lines[first] * 2)
    elif mutation == "row_case_variant":
        variant = row(f"{subject}/SKILL.md")
        text = text.replace(variant, variant.replace(subject, subject.upper()) + variant)
    case.assertNotEqual(text, inventory.read_text(encoding="utf-8"), mutation)
    if mutation.startswith("row_"):
        json.loads(text)  # Still JSON: the receipt would be read, not rejected.
    inventory.write_bytes(text.encode("utf-8"))


class HostAdapterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        holder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(holder.cleanup)
        # Read-only for every test; one that changes the source copies it first.
        cls.checkout = Path(holder.name).resolve() / "checkout"
        small_checkout(cls.checkout)
        cls.enterClassContext(patch("subprocess.Popen", InstallerNeedsItsOwnHome))

    def test_an_installer_without_its_own_home_does_not_start(self):
        with tempfile.TemporaryDirectory() as tmp:
            own = {**os.environ, "HOME": tmp, "USERPROFILE": tmp}
            for name, runner in InstallerNeedsItsOwnHome.RUNNER.items():
                for env in (None, {**own, name: ""}, {**own, name: runner or ""}):
                    with self.subTest(name=name, env=env and env[name]), self.assertRaisesRegex(AssertionError, "its own"):
                        subprocess.run(["sh", str(self.checkout / ".cursor/install.sh")], cwd=tmp, env=env)
            self.assertEqual(list(Path(tmp).iterdir()), [])

    def test_installers_differ_only_in_host_name_and_pack_paths(self):
        for name in ("install.sh", "install.ps1"):
            scripts = {host: (ROOT / f".{host}" / name).read_text(encoding="utf-8").splitlines() for host in HOSTS}
            for host in HOSTS:
                with self.subTest(host=host, name=name):
                    self.assertEqual(len(scripts[host]), len(scripts["cursor"]))
                    changed = [(theirs, ours) for theirs, ours in zip(scripts["cursor"], scripts[host]) if theirs != ours]
                    if host == "claude":
                        for theirs, ours in changed:
                            self.assertRegex(ours, r"Installed claude|\.(claude|agents)/skills|agent-skills")
                    else:
                        self.assertEqual([(theirs.replace("cursor", host)) for theirs, _ in changed], [ours for _, ours in changed])
                        self.assertLessEqual(len(changed), 1)

    @unittest.skipUnless(shutil.which("sh"), "POSIX shell unavailable")
    def test_destination_types_are_preflighted_before_any_write(self):
        self._destination_type_conflicts("sh")

    @unittest.skipUnless(POWERSHELL, "PowerShell unavailable")
    def test_powershell_destination_types_are_preflighted_before_any_write(self):
        self._destination_type_conflicts(POWERSHELL)

    def _destination_type_conflicts(self, shell):
        for host in ROOT_HOSTS:
            for conflict in ("ancestor", "root", "nested_parent", "leaf", "receipt"):
                with self.subTest(host=host, conflict=conflict), tempfile.TemporaryDirectory() as tmp:
                    root = Path(tmp).resolve()
                    target = root / (".claude/skills" if host == "claude" else ".agents/skills")
                    if conflict in ("ancestor", "root"):
                        block = target.parent if conflict == "ancestor" else target
                        block.parent.mkdir(parents=True, exist_ok=True)
                        block.write_bytes(b"USER PARENT FILE")
                    else:
                        for relative in ("omh-ask/SKILL.md", "omh-show-reel/SKILL.md", ".omh-agent-skills-manifest.json"):
                            path = target / relative
                            path.parent.mkdir(parents=True, exist_ok=True)
                            path.write_bytes(b"ORIGINAL MUST SURVIVE REFUSAL")
                        relative = {"nested_parent": "omh-show-reel/toolkit/scripts", "leaf": "omh-show-reel/toolkit/scripts/timeline.py", "receipt": ".omh-agent-skills-manifest.json"}[conflict]
                        block = target / relative
                        block.parent.mkdir(parents=True, exist_ok=True)
                        if conflict == "nested_parent":
                            block.write_bytes(b"USER PARENT FILE")
                        else:
                            if block.exists():
                                block.unlink()
                            block.mkdir()
                    (root / "foreign.txt").write_bytes(b"FOREIGN")
                    def snapshot():
                        return {p.relative_to(root).as_posix(): None if p.is_dir() else p.read_bytes() for p in root.rglob("*")}
                    before = snapshot()
                    result = install(shell, self.checkout, host, root)
                    self.assertNotEqual(result.returncode, 0, result.stdout)
                    self.assertEqual(snapshot(), before, result.stderr)

    @unittest.skipUnless(shutil.which("sh"), "POSIX shell unavailable")
    def test_whole_pack_is_checked_to_its_last_rows(self):
        self._whole_pack_refusals("sh")

    @unittest.skipUnless(POWERSHELL, "PowerShell unavailable")
    def test_powershell_whole_pack_is_checked_to_its_last_rows(self):
        self._whole_pack_refusals(POWERSHELL)

    def _whole_pack_refusals(self, shell):
        """Every check, on the committed 412 rows, with the fault among the last ones."""
        with tempfile.TemporaryDirectory() as tmp:
            clone, repo = Path(tmp).resolve() / "clone", Path(tmp).resolve() / "project"
            for folder in ("agent-skills", ".cursor"):
                shutil.copytree(ROOT / folder, clone / folder)
            inventory, skill = clone / "agent-skills/.omh-agent-skills-manifest.json", clone / "agent-skills/ulw-work/SKILL.md"
            last = list(json.loads(inventory.read_bytes())["files"])[-1]
            self.assertTrue(last.startswith("ulw-work/"), last)
            original = {path: path.read_bytes() for path in (inventory, skill)}
            for mutation, message in (("modified", "Skill digest mismatch"), ("extra", "Source file inventory mismatch"),
                                      ("row_dot_alias", "Unsafe source inventory path"),
                                      ("row_case_variant", "Duplicate or case-variant")):
                with self.subTest(mutation=mutation):
                    repo.mkdir()
                    tamper(self, clone, mutation, subject="ulw-work")
                    result = install(shell, clone, "cursor", repo)
                    for path, content in original.items():
                        path.write_bytes(content)
                    (skill.parent / "extra.txt").unlink(missing_ok=True)
                    self.assertNotEqual(result.returncode, 0, result.stdout)
                    if shell == "sh":  # PowerShell wraps its messages at the console's width.
                        self.assertIn(message, result.stderr)
                    self.assertEqual(list(repo.iterdir()), [])
                shutil.rmtree(repo)
            # A folder where the last file belongs must be found before the first write.
            (repo / ".agents/skills" / last).mkdir(parents=True)
            result = install(shell, clone, "cursor", repo)
            self.assertNotEqual(result.returncode, 0, result.stdout)
            self.assertEqual(tree(repo), {}, result.stderr)

    def test_powershell_producer_checks_parent_types_before_copying(self):
        from omh.install.agent_skills_projection import agent_skill_files
        from omh.skills.host_adapter_render import host_adapter_files

        generated = host_adapter_files(agent_skill_files())
        for host in HOSTS:
            text = generated[f".{host}/install.ps1"]
            with self.subTest(host=host):
                self.assertIn("function Assert-DirectoryParents", text)
                self.assertIn("-PathType Container", text)
                self.assertLess(text.index("Assert-DirectoryParents $path $base"), text.index("[IO.Directory]::CreateDirectory"))
                self.assertEqual((ROOT / f".{host}/install.ps1").read_text(), text)

    def test_committed_adapter_byte_gate(self):
        from contextlib import chdir
        with chdir(ROOT):
            code, output, error = run_cli(["docs", "agent-skills", "--check"])
        self.assertEqual(code, 0, error + output)
        self.assertEqual(json.loads(output).get("adapter_file_count"), 21)
        for host in HOSTS:
            for name in ("install.sh", "install.ps1", "manifest.json"):
                self.assertTrue((ROOT / f".{host}" / name).is_file())

    @unittest.skipUnless(shutil.which("sh"), "POSIX shell unavailable")
    def test_install_equality(self):
        self._install_equality("sh")

    @unittest.skipUnless(POWERSHELL, "PowerShell unavailable")
    def test_powershell_install_equality(self):
        self._install_equality(POWERSHELL)

    def _install_equality(self, shell):
        """The whole committed catalog into each pack root and scope; the CLI reads the result as its own."""
        from contextlib import chdir
        from omh.install.agent_skills_projection import MANIFEST_NAME, agent_skill_files, agent_skills_manifest
        from omh.skills.host_adapters import host_pack_files
        cases = [("cursor", False), ("cursor", True), ("claude", True)]
        if shell != "sh":  # test_agent_skills_claude_index runs Claude's install.sh in a project.
            cases.append(("claude", False))
        for host, user in cases:
            expected = tree(ROOT / pack_dir(host))
            skills = {p.split("/")[0] for p in expected if p != MANIFEST_NAME}
            files = host_pack_files(host, agent_skill_files())
            self.assertEqual(expected[MANIFEST_NAME],
                             (json.dumps(agent_skills_manifest(files), indent=2, sort_keys=True) + "\n").encode())
            with self.subTest(host=host, user=user), tempfile.TemporaryDirectory(prefix="omh adapter ") as tmp:
                home, repo, env = self._home_and_project(tmp)
                target = (home if user else repo) / (".claude/skills" if host == "claude" else ".agents/skills")
                result = install(shell, ROOT, host, repo, user=user, env=env)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(tree(target), expected)
                self.assertEqual(set(result.stdout.splitlines()[1:]), skills)
                with chdir(repo), patch.dict(os.environ, {"HOME": str(home), "USERPROFILE": str(home)}):
                    code, output, error = run_cli(["install", "--target", "agents", "--host", host,
                                                   "--scope", "user" if user else "repo", "--status", "--json"])
                self.assertEqual(code, 0, error + output)
                status = json.loads(output)
                self.assertEqual(status["projection"], "fresh")
                self.assertEqual(status["drift"], "clean")
                self.assertEqual(status["target_dirs"], [str(target)])
                self.assertEqual(tree(target), expected)

    @unittest.skipUnless(shutil.which("sh"), "POSIX shell unavailable")
    def test_every_host_and_scope_installs_its_own_pack(self):
        self._every_host_and_scope("sh")

    @unittest.skipUnless(POWERSHELL, "PowerShell unavailable")
    def test_powershell_every_host_and_scope_installs_its_own_pack(self):
        self._every_host_and_scope(POWERSHELL)

    def _every_host_and_scope(self, shell):
        for host in HOSTS:
            expected = tree(self.checkout / pack_dir(host))
            for user in (False, True):
                with self.subTest(host=host, user=user), tempfile.TemporaryDirectory(prefix="omh adapter ") as tmp:
                    home, repo, env = self._home_and_project(tmp)
                    pack = f"{'home' if user else 'project'}/.{'claude' if host == 'claude' else 'agents'}/skills"
                    own = () if shell == "sh" else tuple(f"home/{path}" for path in SHELL_OWN)
                    # A second run over its own files must succeed, support data included.
                    for _ in range(2 if (host, user) in (("cursor", False), ("claude", True)) else 1):
                        result = install(shell, self.checkout, host, repo, user=user, env=env)
                        self.assertEqual(result.returncode, 0, result.stderr)
                        self.assertEqual(tree(home.parent / pack), expected)
                        self.assertEqual(result.stdout.splitlines()[1:], ["omh-ask", "omh-show-reel", "ulw-work"])
                    self.assertEqual([path for path in tree(home.parent) if not path.startswith((f"{pack}/", *own))], [])

    def _home_and_project(self, tmp):
        home, repo = Path(tmp).resolve() / "home", Path(tmp).resolve() / "project"
        home.mkdir()
        repo.mkdir()
        return home, repo, {**os.environ, "HOME": str(home), "USERPROFILE": str(home)}

    def test_legacy_absolute_receipt_refreshes_to_portable_receipt(self):
        from omh.install.agent_skills_projection import MANIFEST_NAME, agent_skills_status, install_agent_skills
        with cli_pack_is_small(), tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp).resolve() / ".agents/skills"
            install_agent_skills(target)
            receipt = target / MANIFEST_NAME
            expected = receipt.read_bytes()
            manifest = json.loads(expected)
            self.assertEqual(manifest["target_dirs"], ["."])
            manifest["target_dirs"] = [str(target)]
            receipt.write_text(json.dumps(manifest), encoding="utf-8")
            status = agent_skills_status(target)
            self.assertEqual(status["projection"], "stale")
            self.assertEqual(status["drift"], "clean")
            self.assertEqual(install_agent_skills(target)["projection"], "fresh")
            self.assertEqual(receipt.read_bytes(), expected)

    def test_inventory_digest_and_cli_lockstep(self):
        from contextlib import chdir
        from contextlib import nullcontext
        from omh.install.agent_skills_projection import MANIFEST_NAME, agent_skills_manifest
        from omh.skills.host_adapters import HOST_ADAPTERS, checksum_inventory, source_digest
        self.assertEqual(tuple(adapter.host for adapter in HOST_ADAPTERS), HOSTS)
        for host in HOSTS:
            expected = tree(ROOT / pack_dir(host))
            receipt = expected.pop(MANIFEST_NAME)
            hashes = {path: hashlib.sha256(content).hexdigest() for path, content in expected.items()}
            # The committed inventory lists exactly the pack's bytes, and its digest
            # keeps the pre-inventory definition so stored discovery receipts compare.
            self.assertEqual(json.loads(receipt)["files"], hashes)
            self.assertEqual(source_digest(hashes), hashlib.sha256(checksum_inventory(hashes).encode()).hexdigest())
            manifest = json.loads((ROOT / f".{host}/manifest.json").read_bytes())
            # Nothing per-host moves when a skill body changes.
            self.assertEqual(manifest["inventory"], MANIFEST_NAME)
            self.assertFalse({"files", "source_digest", "digest_format"} & manifest.keys())
            for name in ("install.sh", "install.ps1", "manifest.json"):
                self.assertIsNone(re.search(rb"[0-9a-f]{64}", (ROOT / f".{host}" / name).read_bytes()), name)
            self.assertEqual(manifest["transform"], "copy-only")
            self.assertEqual(manifest["source"], "agent-skills" if host != "claude" else ".claude/agent-skills")
            self.assertEqual(manifest["evidence"], "docs/AGENT-SKILLS.md#host-support-matrix")
            for scope in ("repo", "user"):
                with self.subTest(host=host, scope=scope), tempfile.TemporaryDirectory() as tmp:
                    root = Path(tmp).resolve()
                    home, repo = root / "home", root / "project"
                    home.mkdir()
                    repo.mkdir()
                    with chdir(repo), patch.dict(os.environ, {"HOME": str(home), "USERPROFILE": str(home)}):
                        command = ["install", "--target", "agents", "--host", host, "--json"]
                        if scope == "user":
                            command += ["--scope", scope]
                        target = (home if scope == "user" else repo) / manifest["targets"][scope]
                        for flag in ("--status", "--dry-run"):
                            code, output, error = run_cli(command + [flag])
                            self.assertEqual(code, 0, error)
                            payload = json.loads(output)
                            self.assertEqual(payload["projection"], "missing")
                            self.assertEqual(payload["target_dirs"], [str(target)])
                            self.assertEqual(payload["host_adapter"], manifest)
                            self.assertFalse(target.exists())
                        # The whole catalog once per pack; the small one for the other hosts and scopes.
                        whole = (host, scope) in (("cursor", "repo"), ("claude", "user"))
                        files, listed = expected, manifest
                        if not whole:
                            files = {path: content.encode() for path, content in small_pack().items()}
                            listed = {**manifest, "skills": ["omh-ask", "omh-show-reel", "ulw-work"]}
                            small_receipt = json.dumps(agent_skills_manifest(small_pack()), indent=2, sort_keys=True) + "\n"
                        with nullcontext() if whole else cli_pack_is_small():
                            for _ in range(2):
                                code, output, error = run_cli(command)
                                self.assertEqual(code, 0, error)
                                payload = json.loads(output)
                                self.assertEqual(payload["target_dirs"], [str(target)])
                                self.assertEqual(payload["host_adapter"], listed)
                                self.assertEqual(payload["projection"], "fresh")
                                installed = tree(target)
                                self.assertEqual(installed.pop(MANIFEST_NAME), receipt if whole else small_receipt.encode())
                                self.assertEqual(installed, files)
                        self.assertFalse((home / ".hermes").exists())
                        self.assertFalse((home / ".omh").exists())
        self.assertNotEqual(run_cli(["install", "--host", "cursor"])[0], 0)
        with self.assertRaises(SystemExit) as rejected:
            run_cli(["install", "--target", "agents", "--host", "unknown"])
        self.assertEqual(rejected.exception.code, 2)

    def test_gate_catches_every_adapter_missing_stale_and_crlf_preserves_claude(self):
        with cli_pack_is_small(), tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            custom = root / ".claude/skills/triage-sweep/SKILL.md"
            custom.parent.mkdir(parents=True)
            custom.write_bytes(b"custom skill\n")
            command = ["docs", "agent-skills", "--output", str(root / "agent-skills")]
            self.assertEqual(run_cli(command)[0], 0)
            self.assertEqual(custom.read_bytes(), b"custom skill\n")
            self.assertEqual(run_cli(command + ["--check"])[0], 0)
            for host in HOSTS:
                for name in ("install.sh", "install.ps1", "manifest.json"):
                    relative = f".{host}/{name}"
                    path = root / relative
                    original = path.read_bytes()
                    with self.subTest(path=relative):
                        for content in (None, b"stale", original.replace(b"\n", b"\r\n")):
                            if content is None:
                                path.unlink()
                            else:
                                path.write_bytes(content)
                            code, output, error = run_cli(command + ["--check"])
                            self.assertEqual(code, 1, error)
                            key = "adapter_missing" if content is None else "adapter_stale"
                            self.assertEqual(json.loads(output)[key], [relative])
                        path.write_bytes(original)
            inventory = root / "agent-skills/.omh-agent-skills-manifest.json"
            original = inventory.read_bytes()
            for content in (None, original.replace(b"\n", b"\r\n")):
                with self.subTest(path="inventory", content=content is None):
                    if content is None:
                        inventory.unlink()
                    else:
                        inventory.write_bytes(content)
                    code, output, error = run_cli(command + ["--check"])
                    self.assertEqual(code, 1, error)
                    key = "missing" if content is None else "stale"
                    self.assertEqual(json.loads(output)[key], [inventory.name])
            self.assertEqual(run_cli(command)[0], 0)
            self.assertEqual(run_cli(command + ["--check"])[0], 0)
            self.assertEqual(custom.read_bytes(), b"custom skill\n")

    def test_git_attributes_pin_all_generated_bytes(self):
        paths = [f".{host}/{name}" for host in HOSTS for name in ("install.sh", "install.ps1", "manifest.json")]
        paths.append("agent-skills/.omh-agent-skills-manifest.json")
        result = subprocess.run(["git", "-c", "core.autocrlf=true", "check-attr", "eol", "--", *paths],
                                cwd=ROOT, text=True, capture_output=True, check=True, timeout=10)
        self.assertEqual(result.stdout.splitlines(), [f"{path}: eol: lf" for path in paths])

    @unittest.skipUnless(shutil.which("sh"), "POSIX shell unavailable")
    def test_source_tampering_fails_before_writes(self):
        self._tampering_fails_before_writes("sh")

    @unittest.skipUnless(POWERSHELL, "PowerShell unavailable")
    def test_powershell_source_tampering_fails_before_writes(self):
        self._tampering_fails_before_writes(POWERSHELL)

    def _tampering_fails_before_writes(self, shell):
        for host in ROOT_HOSTS:
            for mutation in TAMPERING:
                with self.subTest(host=host, mutation=mutation), tempfile.TemporaryDirectory() as tmp:
                    clone, repo = self._own_checkout(tmp, host)
                    tamper(self, clone, mutation, pack_dir(host))
                    result = install(shell, clone, host, repo)
                    self.assertNotEqual(result.returncode, 0, result.stdout)
                    self.assertTrue(result.stderr)
                    self.assertEqual(list(repo.iterdir()), [])

    def _own_checkout(self, tmp, host):
        clone, repo = Path(tmp).resolve() / "clone", Path(tmp).resolve() / "project"
        repo.mkdir()
        # Both packs, so an installer that reads the untampered one succeeds and fails the test.
        shutil.copytree(self.checkout / "agent-skills", clone / "agent-skills")
        shutil.copytree(self.checkout / f".{host}", clone / f".{host}")
        return clone, repo

    @unittest.skipUnless(shutil.which("sh"), "POSIX shell unavailable")
    def test_shell_refuses_unsafe_and_case_variant_rows_by_name(self):
        # install.ps1 names these refusals. The shell installer must too, rather
        # than leave them to the tree comparison, which a case-sensitive source
        # holding both spellings passes.
        cases = {"row_dot_alias": "Unsafe source inventory path: omh-ask/./SKILL.md",
                 "row_parent_escape": "Unsafe source inventory path: ../README.md",
                 "row_case_variant": "Duplicate or case-variant source inventory path"}
        for mutation, message in cases.items():
            with self.subTest(mutation=mutation), tempfile.TemporaryDirectory() as tmp:
                clone, repo = self._own_checkout(tmp, "cursor")
                tamper(self, clone, mutation)
                result = install("sh", clone, "cursor", repo)
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertIn(message, result.stderr)
                self.assertEqual(list(repo.iterdir()), [])
        with tempfile.TemporaryDirectory() as tmp:
            clone, repo = self._own_checkout(tmp, "cursor")
            source = clone / "agent-skills"
            (source / "OMH-ASK").mkdir(exist_ok=True)
            if (source / "OMH-ASK").samefile(source / "omh-ask"):
                return  # A case-insensitive source cannot hold both spellings.
            shutil.copyfile(source / "omh-ask/SKILL.md", source / "OMH-ASK/SKILL.md")
            inventory = source / ".omh-agent-skills-manifest.json"
            payload = json.loads(inventory.read_bytes())
            payload["files"]["OMH-ASK/SKILL.md"] = payload["files"]["omh-ask/SKILL.md"]
            inventory.write_bytes((json.dumps(payload, indent=2, sort_keys=True) + "\n").encode())
            result = install("sh", clone, "cursor", repo)
            self.assertNotEqual(result.returncode, 0, result.stdout)
            self.assertIn("Duplicate or case-variant source inventory path", result.stderr)
            self.assertEqual(list(repo.iterdir()), [])

    def test_powershell_strict_mode_is_pinned_like_the_root_installer(self):
        from omh.install.agent_skills_projection import agent_skill_files
        from omh.skills.host_adapter_render import host_adapter_files

        generated = host_adapter_files(agent_skill_files())
        self.assertIn("Set-StrictMode -Version 3.0\n", (ROOT / "install.ps1").read_text(encoding="utf-8"))
        for host in HOSTS:
            with self.subTest(host=host):
                text = generated[f".{host}/install.ps1"]
                self.assertIn("Set-StrictMode -Version 3.0\n", text)
                self.assertNotIn("-Version Latest", text)

    @unittest.skipUnless(shutil.which("sh"), "POSIX shell unavailable")
    def test_shell_warns_when_the_other_pack_root_holds_the_pack(self):
        self._sibling_pack_warning("sh")

    @unittest.skipUnless(POWERSHELL, "PowerShell unavailable")
    def test_powershell_warns_when_the_other_pack_root_holds_the_pack(self):
        self._sibling_pack_warning(POWERSHELL)

    def _sibling_pack_warning(self, shell):
        for first, second in (("claude", "cursor"), ("opencode", "claude")):
            with self.subTest(first=first, second=second), tempfile.TemporaryDirectory() as tmp:
                repo = Path(tmp).resolve()
                results = [install(shell, self.checkout, host, repo) for host in (first, second)]
                for result in results:
                    self.assertEqual(result.returncode, 0, result.stderr)
                self.assertNotIn("Warning", results[0].stderr)
                # Git Bash prints /c/..., PowerShell C:\...; assert the root's
                # last two components in either separator, not the prefix.
                other = r"\.claude[\\/]skills" if first == "claude" else r"\.agents[\\/]skills"
                self.assertIn("Warning: ", results[1].stderr)
                self.assertRegex(results[1].stderr, rf"[\\/]{other} also holds OMH Agent Skills")
                self.assertIn("docs/AGENT-SKILLS.md#duplicate-copies", results[1].stderr)
                # The skill list on stdout stays parseable: each names its own pack's skills.
                for host, result in zip((first, second), results):
                    listed = {p.name for p in (self.checkout / pack_dir(host)).iterdir() if p.is_dir()}
                    self.assertEqual(set(result.stdout.splitlines()[1:]), listed)

    def test_cli_warns_when_both_pack_roots_hold_the_pack(self):
        from contextlib import chdir
        with cli_pack_is_small(), tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            home, repo, other = root / "home", root / "project", root / "other"
            for path in (home, repo, other):
                path.mkdir()
            subprocess.run(["git", "init", "-q", str(repo)], check=True, timeout=30)
            with patch.dict(os.environ, {"HOME": str(home), "USERPROFILE": str(home)}):
                with chdir(repo):
                    code, output, error = run_cli(["install", "--target", "agents", "--scope", "repo", "--json"])
                self.assertEqual(code, 0, error)
                warnings = json.loads(output)["warnings"]
                self.assertEqual(len(warnings), 1)
                self.assertIn(str(repo / ".claude/skills"), warnings[0])
                self.assertIn("--host", warnings[0])
                with chdir(other):
                    code, output, error = run_cli(["install", "--target", "agents", "--host", "cursor", "--json"])
                    self.assertEqual(code, 0, error)
                    self.assertEqual(json.loads(output)["warnings"], [])
                    code, output, error = run_cli(["install", "--target", "agents", "--host", "claude", "--json"])
                    self.assertEqual(code, 0, error)
                    self.assertEqual(len(json.loads(output)["warnings"]), 1)
                    code, output, error = run_cli(["install", "--target", "agents", "--host", "cursor",
                                                   "--status"], output_json=False)
                    self.assertEqual(code, 0, error)
                    self.assertIn("Warning: OMH Agent Skills are installed in both", output)

    @unittest.skipUnless(shutil.which("sh"), "POSIX shell unavailable")
    def test_edited_toolkit_recovery_is_move_aside_not_rerun(self):
        from contextlib import chdir
        relative = "omh-show-reel/toolkit/scripts/timeline.py"
        with cli_pack_is_small(), tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            home, repo = root / "home", root / "project"
            home.mkdir()
            repo.mkdir()
            support = repo / ".agents/skills" / relative
            with chdir(repo), patch.dict(os.environ, {"HOME": str(home), "USERPROFILE": str(home)}):
                command = ["install", "--target", "agents", "--host", "cursor", "--json"]
                self.assertEqual(run_cli(command)[0], 0)
                support.write_text("edited support", encoding="utf-8", newline="\n")
                code, output, error = run_cli(command + ["--status"])
                self.assertEqual(code, 0, error)
                status = json.loads(output)
                self.assertEqual(status["locally_modified"], [relative])
                self.assertIn("move the toolkit ones aside", status["next_action"])
                self.assertNotIn("to replace them", status["next_action"])
                self.assertNotEqual(run_cli(command)[0], 0)
                result = install("sh", self.checkout, "cursor", repo)
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertIn(f"Foreign/edited support preserved: {relative} (move it aside, then rerun)",
                              result.stderr)
                self.assertEqual(support.read_text(encoding="utf-8"), "edited support")
                # The documented recovery: move the edited file aside, then rerun.
                support.rename(root / "timeline.py.bak")
                result = install("sh", self.checkout, "cursor", repo)
                self.assertEqual(result.returncode, 0, result.stderr)
                code, output, error = run_cli(command + ["--status"])
                self.assertEqual(json.loads(output)["projection"], "fresh", error)

    @unittest.skipUnless(os.name != "nt" and shutil.which("sh"), "POSIX symlink/hash fallback test")
    def test_no_python_or_git_hash_fallback_and_preservation(self):
        expected = tree(self.checkout / ".claude/agent-skills")
        for hasher in ("sha256sum", "shasum"):
            if not shutil.which(hasher):
                continue  # Only the installed platform checksum utilities can be exercised.
            with self.subTest(hasher=hasher), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp).resolve()
                binaries, repo = root / "bin", root / "project"
                binaries.mkdir()
                repo.mkdir()
                for name in (hasher, "dirname", "find", "sort", "mkdir", "cp", "sed", "awk"):
                    (binaries / name).symlink_to(shutil.which(name))
                custom = repo / ".claude/skills/triage-sweep/SKILL.md"
                custom.parent.mkdir(parents=True)
                custom.write_bytes(b"custom")
                env = {**os.environ, "PATH": str(binaries), "HOME": str(root / "home"), "USERPROFILE": str(root / "home")}
                for _ in range(2):  # The rerun hashes the support files that are already there.
                    result = subprocess.run([shutil.which("sh"), str(self.checkout / ".claude/install.sh")], cwd=repo,
                                            env=env, capture_output=True, text=True, timeout=INSTALL_SCRIPT_TIMEOUT)
                    self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(custom.read_bytes(), b"custom")
                installed = tree(custom.parents[1])
                installed.pop("triage-sweep/SKILL.md")
                self.assertEqual(installed, expected)

    @unittest.skipUnless(os.name != "nt" and shutil.which("sh"), "POSIX symlink test")
    def test_symlink_destinations_and_invalid_flags_fail_before_writes(self):
        for relative in (".agents", ".agents/skills/ulw-work", ".agents/skills/ulw-work/SKILL.md",
                         ".agents/skills/.omh-agent-skills-manifest.json"):
            with self.subTest(path=relative), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp).resolve()
                repo, outside = root / "project", root / "outside"
                repo.mkdir()
                outside.mkdir()
                link = repo / relative
                link.parent.mkdir(parents=True, exist_ok=True)
                link.symlink_to(outside)
                result = install("sh", self.checkout, "cursor", repo)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(list(outside.iterdir()), [])
                self.assertEqual(list(repo.rglob("SKILL.md")), [link] if relative.endswith("SKILL.md") else [])
        with tempfile.TemporaryDirectory() as tmp:
            # Its own HOME: a script that takes the flag for --user must not reach the person's.
            result = subprocess.run(["sh", str(self.checkout / ".cursor/install.sh"), "--invalid"], cwd=tmp,
                                    env={**os.environ, "HOME": tmp, "USERPROFILE": tmp},
                                    capture_output=True, text=True, timeout=INSTALL_SCRIPT_TIMEOUT)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(list(Path(tmp).iterdir()), [])


if __name__ == "__main__":
    unittest.main()
