r"""Opt-in OMH Swarm smoke test. Never run by test discovery.

Run with the Python used by Hermes, from apps/omher, naming three distinct
profiles whose gateways already run on this computer:

    python bridge/tests/live_swarm.py --allow-real-home --loopback \
        --lead "$LEAD" --worker "$WORKER" --reviewer "$REVIEWER"

Loopback exercises two real bridges and PeerLink on one host. It does not
test SSH or a second computer. To test an existing desktop SSH connection,
use the coroutine from a trusted in-process desktop QA harness:

    await run_live(bridge, lead=lead, remote="peer:profile",
                   reviewer=reviewer, allow_live=True)

The test submits a synthetic arithmetic goal to real bots. It consumes model
quota. Use test profiles without unrelated automations. The run lives in a
temporary directory. Only threads created here are archived, including on
failure. No bot output, profile names, tokens or run IDs are printed.
"""
from __future__ import annotations

import argparse
import asyncio
from contextlib import AsyncExitStack
from pathlib import Path
import re
import secrets
import sys
from tempfile import TemporaryDirectory
import time
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import omher_bridge as ob  # noqa: E402
from omher_swarm import Swarm  # noqa: E402


GOAL = (
    "Do mental arithmetic only. No tools, files, or external actions. "
    "Plan exactly two independent parallel tasks, one per worker including the lead. "
    "A computes 137 times 41. B computes 129 times 43. Include arithmetic evidence "
    "for each result. The reviewer independently checks each product. "
    "The final report must give both products and their sum as decimal integers."
)


class LiveFailure(Exception):
    """Only fixed test diagnostics may be printed."""


class Recorder(ob.SwarmTransport):
    """Observe real thread creation so even rejected attempts can be cleaned up."""

    def __init__(self, bridge):
        super().__init__(bridge)
        self.created = set()
        self.label = f"QA-{secrets.token_hex(5)}"

    async def create(self, bot, title, key):
        thread = await super().create(bot, f"{self.label} {title}", key)
        self.created.add((bot, thread))
        return thread

    async def archive(self):
        async def remove(bot, thread):
            # A stalled gateway may recover while other threads are closing.
            # Retry only this run's exact id, never search a user's thread list.
            for attempt in range(2):
                try:
                    answer = await asyncio.wait_for(self._call(bot, "thread.remove", thread=thread), 60)
                    return answer.get("archived") is True
                except (ConnectionError, asyncio.TimeoutError):
                    if attempt:
                        raise
                    await asyncio.sleep(2)

        results = await asyncio.gather(
            *(remove(*pair) for pair in self.created), return_exceptions=True,
        )
        count = sum(result is True for result in results)
        print(f"Archived {count}/{len(results)} test threads.")
        if count != len(results):
            raise LiveFailure(f"Archival incomplete. Check the selected bots for threads marked {self.label}.")


def verify(run, team, overlap):
    tickets = run["tickets"]
    work = [t for t in tickets if t["role"] == "work"]
    if (len(tickets) != 5 or len(work) != 2 or {t["bot"] for t in work} != set(team[:2])
            or any(t["depends"] for t in work) or not overlap):
        raise LiveFailure("Did not observe two concurrent local and peer work tickets.")
    review, final = tickets[-2:]
    if (any(t["status"] != "done" or not t.get("thread") for t in tickets)
            or review["role"] != "review" or review["bot"] != team[-1] or not review.get("result")
            or set(review["depends"]) != {t["id"] for t in work}
            or final["role"] != "synthesis" or final["depends"] != [review["id"]]):
        raise LiveFailure("Review or synthesis evidence missing.")
    a, b = 137 * 41, 129 * 43
    numbers = set(re.findall(r"\b\d+\b", run.get("result", "").replace(",", "")))
    if not {str(a), str(b), str(a + b)} <= numbers:
        raise LiveFailure("Final answer lacks the expected products or sum.")
    print(f"Verified local and peer work, independent review and synthesis ({a} + {b} = {a + b}).")


async def exercise(coordinator, team):
    start = time.monotonic()
    request = dict(action="start", text=GOAL, bots=team, key=uuid.uuid4().hex)
    run = (await coordinator.request(request))["run"]
    if (await coordinator.request(request))["run"]["id"] != run["id"]:
        raise LiveFailure("Repeated start did not reuse the same run.")
    overlap = False
    previous = None
    while True:
        run = (await coordinator.request(dict(action="get", run=run["id"])))["run"]
        state = run["status"]
        if state != previous:
            print(f"{time.monotonic() - start:.1f}s  {state}", flush=True)
            previous = state
        busy = {t["bot"] for t in run["tickets"]
                if t["role"] == "work" and t["status"] == "running" and t.get("thread")}
        overlap |= busy == set(team[:2])
        if state == "done":
            verify(run, team, overlap)
            return
        if state in {"blocked", "cancelled"} or run.get("paused"):
            raise LiveFailure("The run stopped before verified synthesis.")
        await asyncio.sleep(0.5)


async def run_live(bridge, *, lead, remote, reviewer, allow_live=False):
    """Exercise existing desktop connections using a disposable private coordinator."""
    if allow_live is not True or not bridge.local_desktop or bridge.read_only:
        raise LiveFailure("An explicitly opted-in writable desktop bridge is required.")
    if lead == reviewer or ":" in lead or ":" in reviewer or remote.count(":") != 1:
        raise LiveFailure("Choose two distinct local bots and one peer:bot.")
    listed = (await bridge.op_bots_list({}))["bots"]
    team = [lead, remote, reviewer]
    if not set(team) <= {row["name"] for row in listed if row["status"] == "online"}:
        raise LiveFailure("Open each selected bot on the desktop before testing.")
    transport = Recorder(bridge)
    print(f"Test thread marker: {transport.label}", flush=True)
    with TemporaryDirectory(prefix="omher-swarm-live-") as home:
        coordinator = Swarm(Path(home), transport, hold=ob._hold_file_lock, release=ob._release_file_lock)
        try:
            await asyncio.wait_for(exercise(coordinator, team), 300)
        finally:
            try:
                await coordinator.close()
            finally:
                await transport.archive()


async def loopback(args):
    if not args.allow_real_home or not args.loopback:
        raise LiveFailure("Explicit --allow-real-home and --loopback required.")
    names = (args.lead, args.worker, args.reviewer)
    if len(set(names)) != 3 or any(":" in name for name in names):
        raise LiveFailure("Use three distinct local profiles for loopback.")
    ob.ensure_hermes_on_path(ob.DEFAULT_HERMES_ROOT)
    ob.activate_hermes_dependencies(ob.DEFAULT_HERMES_ROOT)
    async with AsyncExitStack() as stack:
        root = Path(stack.enter_context(TemporaryDirectory(prefix="omher-swarm-loopback-")))
        local = ob.Bridge(token=secrets.token_hex(16), omher_home=root / "local")
        peer = ob.Bridge(token=secrets.token_hex(16), omher_home=root / "peer")
        stack.push_async_callback(peer.close)
        stack.push_async_callback(local.close)
        local.local_desktop = True
        await peer.start(watch=False)
        for bot, bridge in ((args.lead, local), (args.worker, peer), (args.reviewer, local)):
            endpoint = await bridge._default_probe(bridge._bot(bot)["path"])
            if endpoint is None:
                raise LiveFailure("The selected profile needs a running Hermes gateway.")
            await bridge._conn(bot, endpoint)
        await local.op_peers_attach({
            "peer": "loopback", "label": "Loopback", "host": "localhost",
            "url": f"ws://127.0.0.1:{peer.port}/?token={peer.token}",
        })
        await run_live(local, lead=args.lead, remote=f"loopback:{args.worker}",
                       reviewer=args.reviewer, allow_live=args.allow_real_home)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--allow-real-home", required=True, action="store_true")
    parser.add_argument("--loopback", required=True, action="store_true")
    for role in ("lead", "worker", "reviewer"):
        parser.add_argument("--" + role, required=True)
    args = parser.parse_args()
    try:
        asyncio.run(loopback(args))
    except LiveFailure as exc:
        raise SystemExit(str(exc)) from None
    except Exception as exc:
        raise SystemExit(f"Live test failed ({type(exc).__name__}). Check Hermes and peer availability.") from None


if __name__ == "__main__":
    main()
