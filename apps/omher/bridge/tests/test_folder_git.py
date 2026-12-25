"""BOUNDARY rule 62 (and rule 10's reads): a TERMINALS folder's git state. The porcelain v2 parser on fixtures, the
stamp of HEAD, index and the branch's ref (no program run), and the one `git status` read against real repositories:
it answers for the folder asked whatever git variables omher inherited, it is cut at its cap, and it writes nothing
(no `index.lock`, every file of the repository byte-identical after)."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))

import omher_bridge as ob  # noqa: E402
from symlink_support import CAN_SYMLINK, NO_SYMLINK  # noqa: E402

# The fixture repositories do not depend on the runner's own git config: no global or system file, a fixed user, a
# fixed first branch, and no line-end conversion (a Windows runner's checkout may set `core.autocrlf`).
ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t",
       "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}

OID = "3e3f4c19e6bc9a5995f99b1a3689779ab98ad112"


def z(*records: str) -> str:
    """Porcelain v2 `-z` output: every record ends in a NUL."""
    return "".join(r + "\0" for r in records)


class ParseStatusV2(unittest.TestCase):
    def test_a_branch_with_an_upstream_and_every_kind_of_entry(self):
        out = z(f"# branch.oid {OID}", "# branch.head main", "# branch.upstream origin/main", "# branch.ab +2 -1",
                "1 .M N... 100644 100644 100644 aaa bbb src/a.ts",
                "2 R. N... 100644 100644 100644 aaa bbb R100 new name.ts", "old name.ts",
                "u UU N... 100644 100644 100644 100644 aaa bbb ccc conflict.ts",
                "? new folder/")
        self.assertEqual(ob.parse_status_v2(out), {"branch": "main", "commit": "3e3f4c1", "upstream": "origin/main",
                                                   "ahead": 2, "behind": 1, "changed": 4, "more": False})

    def test_detached_head(self):
        out = z(f"# branch.oid {OID}", "# branch.head (detached)")
        self.assertEqual(ob.parse_status_v2(out), {"branch": None, "commit": "3e3f4c1", "upstream": None,
                                                   "ahead": None, "behind": None, "changed": 0, "more": False})

    def test_no_upstream_and_an_upstream_that_is_gone(self):
        state = ob.parse_status_v2(z(f"# branch.oid {OID}", "# branch.head feat/x", "1 .M N... 1 1 1 a b f"))
        self.assertEqual((state["upstream"], state["ahead"], state["behind"], state["changed"]), (None, None, None, 1))
        # an upstream whose branch was deleted: named, but no counts
        gone = ob.parse_status_v2(z(f"# branch.oid {OID}", "# branch.head feat/x", "# branch.upstream origin/feat/x"))
        self.assertEqual((gone["upstream"], gone["ahead"], gone["behind"]), ("origin/feat/x", None, None))

    def test_initial_commit(self):
        state = ob.parse_status_v2(z("# branch.oid (initial)", "# branch.head main", "? a.txt", "? b.txt"))
        self.assertEqual(state, {"branch": "main", "commit": None, "upstream": None, "ahead": None, "behind": None,
                                 "changed": 2, "more": False})

    def test_non_ascii_names_and_a_name_with_spaces(self):
        state = ob.parse_status_v2(z(f"# branch.oid {OID}", "# branch.head 기능/한글-브랜치",
                                     "# branch.upstream origin/기능/한글-브랜치", "# branch.ab +0 -0",
                                     "1 .M N... 1 1 1 a b 문서 파일.md"))
        self.assertEqual((state["branch"], state["upstream"], state["changed"]),
                         ("기능/한글-브랜치", "origin/기능/한글-브랜치", 1))
        # git refuses a space in a branch name, but the header is read to its end whatever it holds
        self.assertEqual(ob.parse_status_v2(z("# branch.oid (initial)", "# branch.head a b"))["branch"], "a b")
        # nothing unprintable is kept, and a name is at most TERM_GIT_NAME_MAX long
        odd = ob.parse_status_v2(z("# branch.oid (initial)", "# branch.head a\x1b[31mb‮" + "x" * 400))
        self.assertEqual(odd["branch"], ("a[31mb" + "x" * 400)[:ob.TERM_GIT_NAME_MAX])

    def test_cut_output_counts_only_whole_records_and_says_more(self):
        whole = z(f"# branch.oid {OID}", "# branch.head main", "1 .M N... 1 1 1 a b one", "1 .M N... 1 1 1 a b two")
        cut = whole[:-6]  # the second entry unfinished, no NUL at the end
        self.assertEqual(ob.parse_status_v2(cut)["changed"], 1)
        self.assertTrue(ob.parse_status_v2(cut)["more"])
        # a rename cut between its two paths still counts once
        ren = z(f"# branch.oid {OID}", "# branch.head main") + "2 R. N... 1 1 1 a b R100 new\0ol"
        self.assertEqual((ob.parse_status_v2(ren)["changed"], ob.parse_status_v2(ren)["more"]), (1, True))
        # cut before the branch header: nothing to show
        self.assertIsNone(ob.parse_status_v2(f"# branch.oid {OID}\0# branch.he"))
        self.assertIsNone(ob.parse_status_v2(""))

    def test_no_file_name_leaves_the_parser(self):
        state = ob.parse_status_v2(z(f"# branch.oid {OID}", "# branch.head main", "? secret-plan.txt"))
        self.assertNotIn("secret", repr(state))
        self.assertEqual(set(state), {"branch", "commit", "upstream", "ahead", "behind", "changed", "more"})


def git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", "-c", "core.autocrlf=false", *args], cwd=cwd, check=True, capture_output=True,
                          text=True, env={**os.environ, **ENV}).stdout


def make_repo(root: Path, name: str = "repo") -> Path:
    repo = root / name
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    git(repo, "config", "core.autocrlf", "false")
    (repo / "a.txt").write_text("one\n", encoding="utf-8")
    git(repo, "add", "a.txt")
    git(repo, "commit", "-q", "-m", "first")
    return repo


def snapshot(root: Path) -> dict[str, bytes]:
    """Every file under `root` (the work tree and its git folder) by its bytes."""
    return {str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


@unittest.skipUnless(shutil.which("git"), "git not installed")
class Stamp(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        # omher's own reads inherit the environment: keep the runner's git config out of them too
        quiet = mock.patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"})
        quiet.start()
        self.addCleanup(quiet.stop)

    def tearDown(self):
        self.tmp.cleanup()

    def bump(self, path: Path) -> None:
        """Move a file's time on, as a later write would (a coarse clock may not tick between two writes)."""
        t = time.time() + 5
        os.utime(path, (t, t))

    def test_a_folder_outside_a_repository_and_a_bad_path_have_none(self):
        self.assertIsNone(ob.folder_git_stamp(str(self.root)))
        self.assertIsNone(ob.folder_git_stamp("relative/dir"))
        self.assertIsNone(ob.folder_git_stamp(str(self.root / "missing")))

    def test_it_changes_with_head_index_and_the_branch_ref_only(self):
        repo = make_repo(self.root)
        (repo / "sub").mkdir()
        first = ob.folder_git_stamp(str(repo))
        self.assertIsNotNone(first)
        self.assertEqual(ob.folder_git_stamp(str(repo / "sub")), first)  # a folder inside: the same repository
        # a work-tree edit is not a change git made
        (repo / "a.txt").write_text("two\n", encoding="utf-8")
        self.assertEqual(ob.folder_git_stamp(str(repo)), first)
        for name in ("index", "refs/heads/main", "HEAD"):
            before = ob.folder_git_stamp(str(repo))
            self.bump(repo / ".git" / name)
            self.assertNotEqual(ob.folder_git_stamp(str(repo)), before, name)
        # another branch's ref is not looked at
        git(repo, "branch", "other")
        before = ob.folder_git_stamp(str(repo))
        self.bump(repo / ".git" / "refs" / "heads" / "other")
        self.assertEqual(ob.folder_git_stamp(str(repo)), before)

    def test_a_packed_branch_falls_back_to_packed_refs(self):
        repo = make_repo(self.root)
        git(repo, "pack-refs", "--all")
        self.assertFalse((repo / ".git" / "refs" / "heads" / "main").exists())
        before = ob.folder_git_stamp(str(repo))
        self.bump(repo / ".git" / "packed-refs")
        self.assertNotEqual(ob.folder_git_stamp(str(repo)), before)

    def test_a_linked_worktree_follows_its_git_file_and_commondir(self):
        repo = make_repo(self.root)
        linked = self.root / "linked"
        git(repo, "worktree", "add", "-q", "-b", "side", str(linked))
        self.assertTrue((linked / ".git").is_file())
        own = ob.folder_git_stamp(str(linked))
        self.assertIsNotNone(own)
        self.assertNotEqual(own, ob.folder_git_stamp(str(repo)))
        # its branch's ref is in the main repository's git folder (commondir)
        before = ob.folder_git_stamp(str(linked))
        self.bump(repo / ".git" / "refs" / "heads" / "side")
        self.assertNotEqual(ob.folder_git_stamp(str(linked)), before)
        # and the main repository's own branch is not its business
        before = ob.folder_git_stamp(str(linked))
        self.bump(repo / ".git" / "refs" / "heads" / "main")
        self.assertEqual(ob.folder_git_stamp(str(linked)), before)

    def test_a_ref_outside_the_git_folder_is_never_looked_at(self):
        repo = make_repo(self.root)
        (repo / ".git" / "HEAD").write_text("ref: refs/../../../outside\n", encoding="utf-8")
        seen = []
        real = ob._term_git_times
        with mock.patch.object(ob, "_term_git_times", lambda p: (seen.append(p), real(p))[1]):
            self.assertIsNotNone(ob.folder_git_stamp(str(repo)))
        self.assertEqual(sorted(p.name for p in seen), ["HEAD", "index"])

    @unittest.skipUnless(hasattr(os, "mkfifo"), "no FIFOs here")
    def test_a_fifo_in_place_of_head_is_not_waited_on(self):
        repo = make_repo(self.root)
        (repo / ".git" / "HEAD").unlink()
        os.mkfifo(repo / ".git" / "HEAD")
        t = time.monotonic()
        self.assertIsNone(ob.folder_git_stamp(str(repo)))
        self.assertLess(time.monotonic() - t, 2)

    @unittest.skipUnless(CAN_SYMLINK, NO_SYMLINK)
    def test_a_link_in_place_of_a_small_file_is_not_followed(self):
        """HEAD (or a worktree's `.git` file) swapped for a link to a real one reads as nothing: the open does not
        follow a link (O_NOFOLLOW where the system has it, else a link is refused before the open)."""
        repo = make_repo(self.root)
        real = self.root / "elsewhere-HEAD"
        real.write_bytes((repo / ".git" / "HEAD").read_bytes())
        (repo / ".git" / "HEAD").unlink()
        os.symlink(real, repo / ".git" / "HEAD")
        self.assertIsNone(ob.folder_git_stamp(str(repo)))
        self.assertIsNone(ob._term_git_small(repo / ".git" / "HEAD"))
        self.assertIsNotNone(ob._term_git_small(real))
        # a linked worktree whose `.git` file is a link
        main = make_repo(self.root, "main")
        linked = self.root / "linked"
        git(main, "worktree", "add", "-q", "-b", "side", str(linked))
        dot = self.root / "dot-file"
        dot.write_bytes((linked / ".git").read_bytes())
        (linked / ".git").unlink()
        os.symlink(dot, linked / ".git")
        self.assertIsNone(ob.folder_git_stamp(str(linked)))

    def test_it_runs_no_program(self):
        repo = make_repo(self.root)
        with mock.patch.object(ob.subprocess, "run", side_effect=AssertionError("ran")), \
                mock.patch.object(ob.subprocess, "Popen", side_effect=AssertionError("ran")):
            self.assertIsNotNone(ob.folder_git_stamp(str(repo)))


@unittest.skipUnless(shutil.which("git"), "git not installed")
class Read(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        # omher's own reads inherit the environment: keep the runner's git config out of them too
        quiet = mock.patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"})
        quiet.start()
        self.addCleanup(quiet.stop)

    def tearDown(self):
        self.tmp.cleanup()

    def test_branch_changes_and_ahead_behind_of_a_real_repository(self):
        upstream = make_repo(self.root, "up")
        clone = self.root / "clone"
        git(self.root, "clone", "-q", str(upstream), str(clone))
        git(clone, "config", "core.autocrlf", "false")
        (clone / "b.txt").write_text("b\n", encoding="utf-8")
        git(clone, "add", "b.txt")
        git(clone, "commit", "-q", "-m", "mine")
        (upstream / "c.txt").write_text("c\n", encoding="utf-8")
        git(upstream, "add", "c.txt")
        git(upstream, "commit", "-q", "-m", "theirs")
        git(clone, "fetch", "-q")
        (clone / "a.txt").write_text("changed\n", encoding="utf-8")
        (clone / "untracked dir").mkdir()
        for n in range(3):
            (clone / "untracked dir" / f"{n}.txt").write_text("x\n", encoding="utf-8")
        state = ob.read_folder_git(str(clone))
        self.assertEqual(state, {"branch": "main", "commit": state["commit"], "upstream": "origin/main", "ahead": 1,
                                 "behind": 1, "changed": 2, "more": False})  # the untracked folder once
        self.assertRegex(state["commit"], r"^[0-9a-f]{7}$")
        git(clone, "checkout", "-q", "--detach")
        self.assertEqual(ob.read_folder_git(str(clone))["branch"], None)
        self.assertIsNone(ob.read_folder_git(str(self.root)))  # not a repository
        self.assertIsNone(ob.read_folder_git("relative"))

    def test_the_read_writes_nothing(self):
        """A stale index (a file's time moved since it was staged) makes a plain `git status` refresh and rewrite the
        index under `index.lock`. omher's read leaves every byte of the repository as it was, and no lock appears."""
        repo = make_repo(self.root)
        for n in range(20):
            (repo / f"f{n}.txt").write_text(f"{n}\n", encoding="utf-8")
        git(repo, "add", ".")
        git(repo, "commit", "-q", "-m", "more")
        t = time.time() + 10
        for n in range(20):
            os.utime(repo / f"f{n}.txt", (t, t))
        before = snapshot(repo)
        locks = []
        real_popen = subprocess.Popen

        def watch(argv, **kw):
            proc = real_popen(argv, **kw)
            # while git runs, look for its lock as often as we can
            end = time.monotonic() + 2
            while proc.poll() is None and time.monotonic() < end:
                if (repo / ".git" / "index.lock").exists():
                    locks.append(True)
            return proc

        with mock.patch.object(ob.subprocess, "Popen", watch):
            state = ob.read_folder_git(str(repo))
        self.assertEqual(state["changed"], 0)
        self.assertEqual(locks, [])
        self.assertFalse((repo / ".git" / "index.lock").exists())
        after = snapshot(repo)
        self.assertEqual(sorted(after), sorted(before))
        self.assertEqual([k for k in before if before[k] != after[k]], [])
        # the check would see a write: a plain `git status` rewrites the stale index
        git(repo, "status", "--porcelain")
        self.assertNotEqual(snapshot(repo)[os.path.join(".git", "index")], before[os.path.join(".git", "index")])

    def test_an_inherited_git_dir_does_not_redirect_the_read(self):
        asked = make_repo(self.root, "asked")
        other = make_repo(self.root, "other")
        git(other, "checkout", "-q", "-b", "elsewhere")
        (other / "x.txt").write_text("x\n", encoding="utf-8")
        planted = {"GIT_DIR": str(other / ".git"), "GIT_WORK_TREE": str(other),
                   "GIT_INDEX_FILE": str(other / ".git" / "index"), "GIT_CONFIG_COUNT": "1",
                   "GIT_CONFIG_KEY_0": "core.worktree", "GIT_CONFIG_VALUE_0": str(other)}
        with mock.patch.dict(os.environ, planted):
            plain = subprocess.run(["git", "status", "--porcelain=v2", "--branch"], cwd=asked, capture_output=True,
                                   text=True)
            self.assertIn("# branch.head elsewhere", plain.stdout)  # the threat is real
            state = ob.read_folder_git(str(asked))
        self.assertEqual((state["branch"], state["changed"]), ("main", 0))

    def test_the_read_goes_through_the_hardened_path_with_its_cap_and_timeout(self):
        repo = make_repo(self.root)
        seen = {}
        real = ob._git

        def spy(args, cwd, timeout=ob.GIT_TIMEOUT, hardened=None, cap=None):
            if args[:1] == ["status"]:
                seen.update(args=args, timeout=timeout, cap=cap)
            return real(args, cwd, timeout, hardened, cap)

        with mock.patch.object(ob, "_git", spy):
            ob.read_folder_git(str(repo))
        self.assertEqual(seen, {"args": ob.TERM_GIT_STATUS, "timeout": ob.GIT_TIMEOUT, "cap": ob.TERM_GIT_CAP})

    def test_output_past_the_cap_is_cut_and_git_stopped(self):
        repo = make_repo(self.root)
        for n in range(200):
            (repo / f"untracked-{n:03}.txt").write_text("x\n", encoding="utf-8")
        hard = ob._hardened(repo, ob.GIT_TIMEOUT)
        full = ob._git(ob.TERM_GIT_STATUS, repo, ob.GIT_TIMEOUT, hard, cap=1 << 20)
        self.assertTrue(full.endswith("\0"))
        self.assertEqual(ob.parse_status_v2(full)["changed"], 200)
        cut = ob._git(ob.TERM_GIT_STATUS, repo, ob.GIT_TIMEOUT, hard, cap=1000)
        self.assertLessEqual(len(cut.encode()), 1000)
        self.assertFalse(cut.endswith("\0"))
        state = ob.parse_status_v2(cut)
        self.assertTrue(state["more"])
        self.assertLess(state["changed"], 200)
        self.assertGreater(state["changed"], 0)

    def test_a_read_past_its_time_is_stopped_and_shows_nothing(self):
        """A git that does not answer in time (a stand-in that sleeps) is killed and the read is None."""
        sleeper = [sys.executable, "-c", "import time; time.sleep(30)"]
        t = time.monotonic()
        self.assertIsNone(ob._git_capped(sleeper, self.root, dict(os.environ), 0.5, 1000, {}))
        self.assertLess(time.monotonic() - t, 5)


@unittest.skipUnless(shutil.which("git"), "git not installed")
class WorktreeRepoRoot(unittest.TestCase):
    """`repoRoot` of each Worktrees row (rule 116): the folder the window passes to the shell's worktree create and
    remove, which src-tauri/src/worktrees.rs takes only when git finds a work tree in it."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        quiet = mock.patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"})
        quiet.start()
        self.addCleanup(quiet.stop)

    def tearDown(self):
        self.tmp.cleanup()

    def link(self, repo: Path, name: str) -> Path:
        tree = self.root / name
        git(repo, "worktree", "add", "-q", "-b", name.replace("/", "-"), str(tree))
        return tree

    def bot(self, *cwds: Path) -> dict[Path, dict]:
        """The bot's rows by folder, its runs newest first in `cwds`."""
        runs = [{"cwd": str(c), "ts": 1000.0 - n} for n, c in enumerate(cwds)]
        rows = ob.read_worktrees(self.root / "prof", runs)
        self.assertEqual([Path(w["path"]).resolve() for w in rows], [c.resolve() for c in cwds])
        return {Path(w["path"]).resolve(): w for w in rows}

    def session(self, cwd: Path) -> dict[Path, dict]:
        rows = ob.read_folder_worktrees(str(cwd))
        self.assertEqual(Path(rows[0]["path"]).resolve(), cwd)  # the terminal's own tree is listed first
        return {Path(w["path"]).resolve(): w for w in rows}

    def assertRemovable(self, row: dict) -> None:
        """What worktrees.rs `remove` asks of `repoRoot` for a linked tree: a real folder with a work tree, of the same
        repository, that is not the tree itself."""
        root = Path(row["repoRoot"])
        self.assertEqual(root, root.resolve())
        self.assertNotEqual(root, Path(row["path"]).resolve())
        git(root, "rev-parse", "--show-toplevel")  # worktrees.rs refuses a folder where this fails (a bare one)
        listed = [Path(x[9:]).resolve() for x in git(root, "worktree", "list", "--porcelain").splitlines()
                  if x.startswith("worktree ")]
        self.assertIn(Path(row["path"]).resolve(), listed)

    def test_each_row_names_its_own_repositorys_main_tree_whatever_was_used_last(self):
        one, two = make_repo(self.root, "one"), make_repo(self.root, "two")
        one_wt, two_wt = self.link(one, "one-wt"), self.link(two, "two-wt")
        rows = self.bot(one_wt, two_wt, one)  # the newest is a linked tree; repository two's main tree is not listed
        self.assertEqual({p: Path(w["repoRoot"]) for p, w in rows.items()}, {one_wt: one, two_wt: two, one: one})
        # the window tells the main tree by comparing the two strings
        self.assertEqual(rows[one]["repoRoot"], rows[one]["path"])
        self.assertRemovable(rows[one_wt])
        self.assertRemovable(rows[two_wt])

    def test_a_terminal_in_a_linked_tree_names_the_main_tree(self):
        repo = make_repo(self.root)
        linked = self.link(repo, "linked")
        rows = self.session(linked)
        self.assertEqual({p: Path(w["repoRoot"]) for p, w in rows.items()}, {linked: repo, repo: repo})
        self.assertRemovable(rows[linked])

    @unittest.skipUnless(CAN_SYMLINK, NO_SYMLINK)
    def test_the_root_is_the_real_folder_not_the_link_the_bot_went_through(self):
        repo = make_repo(self.root)
        os.symlink(repo, self.root / "alias", target_is_directory=True)
        rows = ob.read_worktrees(self.root / "prof", [{"cwd": str(self.root / "alias"), "ts": 1.0}])
        self.assertEqual([Path(w["repoRoot"]) for w in rows], [repo])

    def test_a_bare_repository_names_another_linked_tree_never_the_bare_folder(self):
        """The bare folder heads `worktree list` but the shell refuses it, so a sibling stands in for the main tree."""
        source = make_repo(self.root)
        for bare in ("proj.git", "hidden/.git", "dotbare/.bare"):
            with self.subTest(bare=bare):
                store = self.root / bare
                store.parent.mkdir(exist_ok=True)
                git(self.root, "clone", "-q", "--bare", str(source), str(store))
                tag = bare.split("/")[0].split(".")[0]
                a = self.link(store, f"{tag}-a")
                # alone, there is no folder the shell could take for a removal: the row says nothing
                self.assertNotIn("repoRoot", self.bot(a)[a])
                b = self.link(store, f"{tag}-b")
                for rows in (self.bot(a, b), self.session(a)):
                    self.assertEqual(Path(rows[a]["repoRoot"]), b)
                    self.assertEqual(Path(rows[b]["repoRoot"]), a)
                    self.assertRemovable(rows[a])
                    self.assertRemovable(rows[b])
                # the bot used only one of them: the other is still found
                self.assertEqual(Path(self.bot(a)[a]["repoRoot"]), b)
                # a direct call with an empty listing or a bare head row leaves the head without repoRoot
                self.assertEqual(ob._with_repo_root([{"path": str(store)}], ""), [{"path": str(store)}])
                bare_rows = [{"path": str(store)}, {"path": str(a)}, {"path": str(b)}]
                ob._with_repo_root(bare_rows, f"worktree {store}\nbare\n\nworktree {a}\n\nworktree {b}\n")
                self.assertNotIn("repoRoot", bare_rows[0])
                self.assertEqual(Path(bare_rows[1]["repoRoot"]), b)

    def test_a_submodule_names_the_git_folder_the_shell_finds_its_checkout_from(self):
        source, top = make_repo(self.root), make_repo(self.root, "top")
        git(top, "-c", "protocol.file.allow=always", "submodule", "--quiet", "add", str(source), "sub")
        linked = self.link(top / "sub", "top/sub-wt")
        for rows in (self.bot(linked), self.session(linked)):
            self.assertRemovable(rows[linked])
            self.assertEqual(Path(git(Path(rows[linked]["repoRoot"]), "rev-parse", "--show-toplevel").strip()), top / "sub")

    def test_a_git_folder_kept_elsewhere_is_no_tree_so_another_linked_one_stands_in(self):
        main = self.root / "main"
        git(self.root, "init", "-q", "-b", "main", f"--separate-git-dir={self.root / 'store'}", str(main))
        git(main, "commit", "-q", "--allow-empty", "-m", "first")
        a = self.link(main, "a")
        self.assertNotIn("repoRoot", self.bot(a)[a])
        b = self.link(main, "b")
        for rows in (self.bot(a), self.session(a)):
            self.assertEqual(Path(rows[a]["repoRoot"]), b)
            self.assertRemovable(rows[a])

    def test_git_runs_only_in_the_folders_the_bot_used(self):
        """Rule 10: finding the root never takes git into the repository's own git folder or a main tree nobody asked
        about."""
        repo, top = make_repo(self.root), make_repo(self.root, "top")
        git(top, "-c", "protocol.file.allow=always", "submodule", "--quiet", "add", str(repo), "sub")
        git(self.root, "clone", "-q", "--bare", str(repo), str(self.root / "proj.git"))
        used = [self.link(repo, "plain"), self.link(top / "sub", "top/sub-wt"), self.link(self.root / "proj.git", "bare")]
        ran = []
        real = ob._git
        with mock.patch.object(ob, "_git", lambda args, cwd, *a, **k: (ran.append((args[0], Path(cwd))), real(args, cwd, *a, **k))[1]):
            self.bot(*used)
            self.assertEqual({c for _, c in ran}, set(used))
            for folder in used:
                ran.clear()
                ob.read_folder_worktrees(str(folder))
                self.assertEqual({c for op, c in ran if op in ("rev-parse", "worktree")}, {folder})


@unittest.skipUnless(shutil.which("git"), "git not installed")
class BridgeHoldsTheFloorAndThePool(unittest.TestCase):
    """The bridge itself, not only the page, keeps rule 62's bounds: no second read of a folder within
    TERM_GIT_FLOOR seconds of its last one, and at most TERM_GIT_POOL reads at once; either answers "not now"
    (`later`), which the page takes as no change."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        quiet = mock.patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"})
        quiet.start()
        self.addCleanup(quiet.stop)
        ob._TERM_GIT_LAST.clear()
        self.addCleanup(ob._TERM_GIT_LAST.clear)

    def tearDown(self):
        self.tmp.cleanup()

    def test_a_second_read_within_the_floor_is_not_run(self):
        repo = make_repo(self.root)
        self.assertEqual((ob.TERM_GIT_FLOOR, ob.TERM_GIT_POOL), (5.0, 4))
        t = [1000.0]
        runs = []
        real = ob.read_folder_git
        with mock.patch.object(ob.time, "monotonic", lambda: t[0]), \
                mock.patch.object(ob, "read_folder_git", lambda f: (runs.append(f), real(f))[1]):
            first = ob.term_git_read(str(repo))
            self.assertEqual(first["state"]["branch"], "main")
            t[0] += 4.9
            self.assertEqual(ob.term_git_read(str(repo)), {"state": None, "later": True})
            # the same folder however it is spelled
            self.assertEqual(ob.term_git_read(str(repo) + os.sep), {"state": None, "later": True})
            t[0] += 0.1
            self.assertEqual(ob.term_git_read(str(repo))["state"]["branch"], "main")
        self.assertEqual(len(runs), 2)

    def test_at_most_four_reads_at_once(self):
        repo = make_repo(self.root)
        taken = [ob._TERM_GIT_POOL.acquire(blocking=False) for _ in range(ob.TERM_GIT_POOL)]
        try:
            self.assertEqual(taken, [True] * 4)
            with mock.patch.object(ob, "read_folder_git", side_effect=AssertionError("ran")):
                self.assertEqual(ob.term_git_read(str(repo)), {"state": None, "later": True})
        finally:
            for _ in taken:
                ob._TERM_GIT_POOL.release()
        # a refusal for a full pool does not start the floor: the folder is read as soon as a slot is free
        self.assertEqual(ob.term_git_read(str(repo))["state"]["branch"], "main")


class OnlyThroughGit(unittest.TestCase):
    def test_the_capped_runner_is_reached_only_from_git(self):
        """_git_capped runs what _git built (its allow-list, hardening and scrubbed environment) and nothing else."""
        import ast
        tree = ast.parse((HERE.parent / "omher_bridge.py").read_text(encoding="utf-8"))
        callers = sorted({fn.name for fn in ast.walk(tree) if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef))
                          for n in ast.walk(fn) if isinstance(n, ast.Name) and n.id == "_git_capped"})
        self.assertEqual(callers, ["_git"])
        with self.assertRaises(ValueError):
            ob._git(["fetch"], ".", cap=100)


if __name__ == "__main__":
    unittest.main()
