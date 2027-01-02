"""A test run leaves no new throwaway home in the system temp directory."""

from __future__ import annotations

import importlib.util
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import time
import unittest
import zipfile

from _test_temp_root import make_test_tempdir

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from tools.test_sharding.plan import Plan, write_plan  # noqa: E402

# A stand-in suite: it makes a home the way careless tests do, then ends one way.
_SUITE = """
import os, signal, tempfile, time, unittest
{bootstrap}

class Probe(unittest.TestCase):
    def test_probe(self):
        home = tempfile.mkdtemp(prefix="omh-leak-probe-")
        os.mkdir(os.path.join(home, ".hermes"))
        locked = os.path.join(home, ".hermes", "locked")
        os.mkdir(locked)
        open(os.path.join(locked, "kept"), "w").close()
        os.chmod(locked, 0)  # a test that stops before unlocking it
        if os.name != "nt":
            os.symlink(os.environ["PROBE_OUTSIDE"], os.path.join(home, "outside"))
        with open(os.environ["PROBE_READY"], "w") as ready:
            ready.write(f"{{os.getpid()}} {{os.environ.get('HERMES_DISABLE_LAZY_INSTALLS', '-')}}")
        {ending}
"""
_ENDINGS = {
    "pass": "pass",
    "fail": "self.fail('expected')",
    "interrupt": "time.sleep(60)",
    "kill": "time.sleep(60)",
}
# A test still at work when its runner goes away: it puts its home back whenever it is removed.
_REWRITE = """for _ in range(6000):
            os.makedirs(os.path.join(home, "again"), exist_ok=True)
            time.sleep(0.01)"""
# Every way this repository's tests are loaded.
_BOOTSTRAPS = (
    "import _local_package",
    "import _run_temp",
    "import _test_temp_root",
    "import tests",
)
_UNRELATED = "unrelated-keep-me"


def _leftovers(system_temp: Path) -> list[str]:
    """Anything the run left in the stand-in system temp."""
    return sorted(
        entry.relative_to(system_temp).as_posix()
        for entry in system_temp.rglob("*")
        if _UNRELATED not in entry.relative_to(system_temp).parts[:1]
    )


def _clean_env(system_temp: Path, **extra: str) -> dict[str, str]:
    inherited = ("OMH_TEST_RUN_TMP", "HERMES_DISABLE_LAZY_INSTALLS")
    env = {key: value for key, value in os.environ.items() if key not in inherited}
    env.update(
        TMPDIR=str(system_temp),
        TEMP=str(system_temp),
        TMP=str(system_temp),
        PYTHONDONTWRITEBYTECODE="1",
        PYTHONPATH=os.pathsep.join(str(REPO_ROOT / part) for part in ("src", "tests", ".")),
    )
    env.update(extra)
    return env


def _wait_until_gone(pid: int) -> bool:
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        time.sleep(0.05)
    return False


def _run_case(cmd: list[str], *, cwd: Path, system_temp: Path, ready: Path, ending: str, env: dict[str, str], label: str) -> None:
    unrelated = system_temp / _UNRELATED
    unrelated.mkdir(exist_ok=True)
    marker = unrelated / "marker"
    marker.write_text("untouched", encoding="utf-8")
    outside = unrelated / "read-only"
    outside.mkdir(exist_ok=True)
    outside.chmod(0o500)
    env["PROBE_OUTSIDE"] = str(outside)

    log = ready.parent / "log"
    with log.open("wb") as output:
        run = subprocess.Popen(cmd, cwd=cwd, env=env, stdout=output, stderr=output)
        try:
            deadline = time.monotonic() + 60
            while not (ready.exists() and ready.read_text()) and run.poll() is None and time.monotonic() < deadline:
                time.sleep(0.05)
            assert ready.exists(), log.read_text(errors="replace")
            if ending == "interrupt":
                run.send_signal(signal.SIGINT)
            elif ending == "kill":
                run.kill()
            run.wait(timeout=60)
        finally:
            if run.poll() is None:
                run.kill()
                run.wait()
    pid, no_lazy_installs = ready.read_text().split()
    if os.name != "nt":  # Windows has no signal 0 to ask with
        assert _wait_until_gone(int(pid)), f"{label}, {ending}: the test outlived its runner"
    deadline = time.monotonic() + 30  # a killed run is cleaned up by its watcher
    while _leftovers(system_temp) and time.monotonic() < deadline:
        time.sleep(0.05)
    assert _leftovers(system_temp) == [], f"{label}, {ending}: {_leftovers(system_temp)[:20]}"
    assert marker.read_text(encoding="utf-8") == "untouched", f"{label}, {ending}: unrelated folder modified"
    assert os.name == "nt" or outside.stat().st_mode & 0o777 == 0o500, f"{label}, {ending}: followed a link"
    assert no_lazy_installs == "1", f"{label}, {ending}: Hermes lazy installs were enabled"
    assert (run.returncode == 0) == (ending == "pass"), log.read_text(errors="replace")


def _run(bootstrap: str, ending: str) -> None:
    holder = make_test_tempdir(prefix="leak-")
    with holder as name:
        root = Path(name)
        system_temp = root / "T"
        system_temp.mkdir()
        (root / "test_probe.py").write_text(
            _SUITE.format(bootstrap=bootstrap, ending=_ENDINGS[ending]), encoding="utf-8"
        )
        ready = root / "ready"
        env = _clean_env(system_temp, PROBE_READY=str(ready))
        _run_case(
            [sys.executable, "-m", "unittest", "test_probe"],
            cwd=root,
            system_temp=system_temp,
            ready=ready,
            ending=ending,
            env=env,
            label=bootstrap,
        )


def _run_pytest_conftest(ending: str) -> None:
    """A pytest run loads tests/conftest.py even when a test file imports no bootstrap."""
    holder = make_test_tempdir(prefix="leak-pytest-")
    with holder as name:
        root = Path(name)
        system_temp = root / "T"
        system_temp.mkdir()
        suite_dir = root / "suite"
        suite_dir.mkdir()
        (suite_dir / "conftest.py").write_text(
            (REPO_ROOT / "tests" / "conftest.py").read_text(encoding="utf-8"), encoding="utf-8"
        )
        (suite_dir / "test_plain.py").write_text(
            _SUITE.format(bootstrap="", ending=_ENDINGS[ending]), encoding="utf-8"
        )
        ready = root / "ready"
        env = _clean_env(system_temp, PROBE_READY=str(ready))
        _run_case(
            [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", str(suite_dir / "test_plain.py")],
            cwd=REPO_ROOT,
            system_temp=system_temp,
            ready=ready,
            ending=ending,
            env=env,
            label="pytest:conftest",
        )


def test_test_run_leaves_no_temp_home() -> None:
    for bootstrap in _BOOTSTRAPS:
        for ending in _ENDINGS:
            if os.name == "nt" and ending == "interrupt":
                continue  # Windows cannot send SIGINT to one child
            _run(bootstrap, ending)


# The CI sharded unittest lane installs OMH but does not require pytest.
@unittest.skipUnless(importlib.util.find_spec("pytest"), "pytest is not installed")
def test_pytest_leaves_no_temp_home() -> None:
    for ending in _ENDINGS:
        if os.name == "nt" and ending == "interrupt":
            continue
        _run_pytest_conftest(ending)


def _sharding_command(root: Path, *options: str) -> list[str]:
    """`tools/test_sharding/run.py` over a one-test plan."""
    ids = ["test_probe.Probe.test_probe"]
    quarantine = "--quarantine" in options
    plan = Plan(shards=((),) if quarantine else (tuple(ids),), quarantine=tuple(ids) if quarantine else ())
    write_plan(plan, root / "plan.json")
    return [
        sys.executable, str(REPO_ROOT / "tools" / "test_sharding" / "run.py"), "--plan", str(root / "plan.json"),
        "--lane", "leak", "--start-dir", str(root), "--out", str(root / "result.json"), *options,
    ]


def _hermes_command(root: Path) -> list[str]:
    """`tools/run_hermes_tests.py` with a stand-in Hermes checkout and OMH wheel."""
    hermes = root / "hermes"
    (hermes / "gateway").mkdir(parents=True)
    (hermes / "gateway" / "__init__.py").touch()
    with zipfile.ZipFile(root / "omh.whl", "w") as wheel:
        wheel.writestr("omh/__init__.py", "")
    # The runner passes no caller variable on, so the probe carries its own.
    probe = root / "test_probe.py"
    values = {"PROBE_READY": str(root / "ready"), "PROBE_OUTSIDE": str(root / "T" / _UNRELATED / "read-only")}
    probe.write_text(f"import os\nos.environ.update({values!r})\n" + probe.read_text(encoding="utf-8"), encoding="utf-8")
    return [
        sys.executable, str(REPO_ROOT / "tools" / "run_hermes_tests.py"), "--hermes-root", str(hermes),
        "--hermes-python", sys.executable, "--omh-wheel", str(root / "omh.whl"), "--tests", str(root), "test_probe",
    ]


_RUNNERS = {
    "run.py serial": lambda root: _sharding_command(root, "--shard", "0"),
    "run.py workers": lambda root: _sharding_command(root, "--shard", "0", "--workers", "2"),
    "run.py quarantine": lambda root: _sharding_command(root, "--quarantine"),
    "run_hermes_tests.py": _hermes_command,
}


def test_suite_runners_leave_no_temp_home() -> None:
    """The repository's own runners clean up for a suite that loads no bootstrap itself."""
    for label, command in _RUNNERS.items():
        for ending in _ENDINGS:
            if os.name == "nt" and ending == "interrupt":
                continue  # Windows cannot send SIGINT to one child
            with make_test_tempdir(prefix="leak-runner-") as name:
                root = Path(name).resolve()
                system_temp = root / "T"
                system_temp.mkdir()
                action = _REWRITE if ending in ("interrupt", "kill") else _ENDINGS[ending]
                (root / "test_probe.py").write_text(_SUITE.format(bootstrap="", ending=action), encoding="utf-8")
                ready = root / "ready"
                _run_case(
                    command(root),
                    cwd=root,
                    system_temp=system_temp,
                    ready=ready,
                    ending=ending,
                    env=_clean_env(system_temp, PROBE_READY=str(ready)),
                    label=label,
                )


def test_killed_owner_does_not_leave_temp_home_open_in_a_forked_child() -> None:
    if not hasattr(os, "fork"):
        raise unittest.SkipTest("requires fork")
    with make_test_tempdir(prefix="leak-fork-") as name:
        root = Path(name)
        system_temp = root / "T"
        system_temp.mkdir()
        ready = root / "ready"
        code = """
import os, pathlib, tempfile, time, _run_temp
pathlib.Path(tempfile.mkdtemp(), '.hermes').mkdir()
if os.fork() == 0:
    deadline = time.monotonic() + 90
    pathlib.Path(os.environ['CHILD_READY']).touch()
    while not pathlib.Path(os.environ['CHILD_STOP']).exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    os._exit(0)
while not pathlib.Path(os.environ['CHILD_READY']).exists():
    time.sleep(0.05)
pathlib.Path(os.environ['PROBE_READY']).write_text(f"{os.getpid()} {os.environ['HERMES_DISABLE_LAZY_INSTALLS']}")
time.sleep(60)
"""
        child_stop = root / "stop"
        try:
            _run_case(
                [sys.executable, "-c", code], cwd=root, system_temp=system_temp, ready=ready, ending="kill",
                env=_clean_env(system_temp, CHILD_READY=str(root / "forked"), CHILD_STOP=str(child_stop), PROBE_READY=str(ready)),
                label="forked child",
            )
        finally:
            child_stop.touch()


def test_owner_env_reuse_and_invalid_owner_fallback() -> None:
    """A valid parent owner is reused; a missing or outside owner falls back to a fresh run dir."""
    holder = make_test_tempdir(prefix="owner-")
    with holder as name:
        root = Path(name)
        system_temp = root / "T"
        system_temp.mkdir()
        parent_run = system_temp / "parent-run"
        parent_run.mkdir()
        nested_tmp = parent_run / "sub"
        nested_tmp.mkdir()
        sentinel = parent_run / "keep"
        sentinel.write_text("parent", encoding="utf-8")

        # Valid inherited owner (including nested dir): child reuses it and leaves it intact.
        env = _clean_env(nested_tmp, OMH_TEST_RUN_TMP=str(parent_run))
        proc = subprocess.run(
            [sys.executable, "-c", "import os, tempfile, _run_temp; print(tempfile.gettempdir()); print(os.environ['HERMES_DISABLE_LAZY_INSTALLS'])"],
            cwd=root,
            env=env,
            capture_output=True,
            text=True,
            timeout=30,
            check=True,
        )
        out_dir, lazy = proc.stdout.strip().splitlines()
        assert Path(out_dir).resolve() == nested_tmp.resolve()
        assert lazy == "1"
        assert sentinel.read_text(encoding="utf-8") == "parent"

        # Invalid owner (nonexistent or outside TMPDIR): ignored, fresh run dir created & removed.
        for bad_owner in (str(root / "does-not-exist"), str(parent_run)):
            fresh_temp = root / f"fresh-{abs(hash(bad_owner))}"
            fresh_temp.mkdir()
            env = _clean_env(fresh_temp, OMH_TEST_RUN_TMP=bad_owner)
            proc = subprocess.run(
                [sys.executable, "-c", "import os, tempfile, _run_temp; d = tempfile.mkdtemp(prefix='leak-'); os.mkdir(os.path.join(d, '.hermes')); print(tempfile.gettempdir())"],
                cwd=root,
                env=env,
                capture_output=True,
                text=True,
                timeout=30,
                check=True,
            )
            created = Path(proc.stdout.strip())
            assert created.resolve().is_relative_to(fresh_temp.resolve())
            assert _leftovers(fresh_temp) == []


_LOADS_BOOTSTRAP = re.compile(
    r"^\s*(?:import (?:_local_package|_run_temp|_test_temp_root|tests)\b|from (?:_local_package|_run_temp|_test_temp_root|tests(?:\.\w+)?) import)",
    re.M,
)


def test_every_module_that_makes_a_bare_temp_dir_loads_the_bootstrap() -> None:
    """A module run alone must still put its `mkdtemp` inside the run's directory."""
    missing = [
        path.name
        for path in sorted((REPO_ROOT / "tests").glob("test_*.py"))
        if "mkdtemp(" in (text := path.read_text(encoding="utf-8")) and not _LOADS_BOOTSTRAP.search(text)
    ]
    assert not missing, f"add `import _run_temp` to: {missing}"


class TempHomeLeakTests(unittest.TestCase):
    __test__ = False  # pytest collects the functions above; unittest runs this

    def test_test_run_leaves_no_temp_home(self) -> None:
        test_test_run_leaves_no_temp_home()

    def test_suite_runners_leave_no_temp_home(self) -> None:
        test_suite_runners_leave_no_temp_home()

    def test_killed_owner_does_not_leave_temp_home_open_in_a_forked_child(self) -> None:
        test_killed_owner_does_not_leave_temp_home_open_in_a_forked_child()

    def test_owner_env_reuse_and_invalid_owner_fallback(self) -> None:
        test_owner_env_reuse_and_invalid_owner_fallback()

    def test_every_module_that_makes_a_bare_temp_dir_loads_the_bootstrap(self) -> None:
        test_every_module_that_makes_a_bare_temp_dir_loads_the_bootstrap()


if __name__ == "__main__":
    unittest.main()
