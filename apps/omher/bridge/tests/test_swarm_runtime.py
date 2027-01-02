"""OMH Swarm coordinator tests. No network, live bots or user state."""
import asyncio
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import omher_bridge as bridge  # noqa: E402
import omher_swarm as swarm  # noqa: E402


def row(tid, bot=None, deps=()):
    return dict(id=tid, title="Work " + tid, description="Check " + tid, bot=bot, depends=list(deps))


class PromptTests(unittest.TestCase):
    def test_titles_describe_actions_and_new_guidance_wins_within_scope(self):
        run = dict(goal="Original", bots=["a", "b"], tickets=[], messages=[
            dict(text="Team update"), dict(text="Private edit", ticket="A")])
        plan = swarm._prompt(run, dict(role="plan", id="plan"))
        self.assertIn("short action titles", plan)
        work = swarm._prompt(run, dict(row("B"), role="work"))
        self.assertIn("latest change to the goal supersedes", work)
        self.assertIn("Team update", work)
        self.assertNotIn("Private edit", work)


class Threads:
    """Script only the thread transport. Readback is bound to the exact submitted text."""

    def __init__(self):
        self.plan = [row("A"), row("B"), row("C", deps=["A"])]
        self.reviews = []
        self.sent = {}
        self.calls = []
        self.keys = set()
        self.steered = []
        self.interrupted = []
        self.hold = set()
        self.offline = set()
        self.uncertain = set()
        self.host = "original"
        self.transient = 0
        self.hold_ack = set()

    def bind(self, bots, previous):
        bindings = {b: self.host for b in bots}
        if previous is not None and previous != bindings:
            raise ValueError("Machine changed")
        return bindings

    def availability(self, bot):
        return bot not in self.offline

    async def create(self, bot, title, key):
        assert key not in self.keys and len(key) == 64
        self.keys.add(key)
        return f"turn-{len(self.keys)}"

    async def send(self, bot, thread, text):
        assert thread not in self.sent
        data = json.loads(text.splitlines()[-1])
        tid = data.get("ticket") or text.splitlines()[0].split()[-1]
        self.calls.append((tid, bot, data))
        self.sent[thread] = (tid, bot, text)
        if tid in self.hold_ack:
            await asyncio.Future()
        if tid in self.uncertain:
            raise ConnectionError

    async def read(self, bot, thread, expected):
        tid, owner, text = self.sent[thread]
        assert (bot, expected) == (owner, text)
        if self.transient:
            self.transient -= 1
            raise ConnectionError
        if tid in self.hold:
            return None
        if tid == "plan":
            return json.dumps({"tasks": self.plan})
        if tid == "review":
            if self.reviews:
                return self.reviews.pop(0)
            return json.dumps({"verdict": "pass", "evidence": "Compared all three values to the fixture."})
        if tid == "synthesis":
            return "Verified report."
        return json.dumps(dict(status="done", result="output " + tid, evidence="Checked fixture " + tid))

    async def steer(self, bot, thread, text):
        self.steered.append((bot, thread, text))

    async def interrupt(self, bot, thread):
        self.interrupted.append((bot, thread))


class SwarmTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        self.threads = Threads()
        self.start = dict(action="start", key="first", text="Check fixtures", bots=["lead", "lab:bot", "qa"])
        polling = patch.object(swarm, "POLL_SECONDS", 0.005)
        polling.start()
        self.addCleanup(polling.stop)
        self.app = self.open()

    def open(self):
        app = swarm.Swarm(self.home, self.threads, hold=bridge._hold_file_lock, release=bridge._release_file_lock)
        self.addAsyncCleanup(app.close)
        return app

    async def begin(self):
        run = (await self.app.request(self.start))["run"]
        self.rid = run["id"]
        return run

    async def ask(self, action="get", **kwargs):
        return (await self.app.request(dict(action=action, run=self.rid, **kwargs)))["run"]

    async def until(self, condition):
        for _ in range(500):
            run = await self.ask()
            if condition(run):
                return run
            await asyncio.sleep(.01)
        self.fail(str(run))

    async def settled(self):
        return await self.until(lambda r: r["status"] in ("done", "blocked") and self.rid not in self.app.jobs)

    def ids(self):
        return [tid for tid, bot, data in self.threads.calls]

    async def test_parallel_workers_dependency_gate_independent_reviewer_and_idempotency(self):
        self.threads.hold.add("B")
        self.threads.transient = 1
        initial = await self.begin()
        self.assertEqual(initial["status"], "planning")
        self.assertEqual((await self.begin())["id"], self.rid)
        with self.assertRaisesRegex(ValueError, "different goal"):
            await self.app.request(dict(self.start, text="Another goal"))
        # C depends only on A and must not wait for B.
        run = await self.until(lambda _: "C" in self.ids())
        self.assertNotIn("review", self.ids())
        self.assertEqual(run["status"], "working")
        calls = {t: (b, data) for t, b, data in self.threads.calls}
        self.assertEqual((calls["A"][0], calls["B"][0]), ("lead", "lab:bot"))
        self.assertEqual([i["id"] for i in calls["C"][1]["inputs"]], ["A"])
        self.threads.hold.clear()
        run = await self.settled()
        self.assertEqual(run["status"], "done")
        self.assertEqual(run["result"], "Verified report.")
        self.assertEqual(self.ids()[-2:], ["review", "synthesis"])
        self.assertEqual(self.threads.calls[-2][1], "qa")
        self.assertEqual(self.threads.calls[-1][1], "lead")
        self.assertEqual(len(self.threads.calls[-1][2]["inputs"]), 4)
        self.assertNotIn("_bindings", run)
        self.assertNotIn("_expected", json.dumps(run))
        self.assertEqual((await self.begin())["result"], run["result"])
        self.assertEqual(self.ids().count("plan"), 1)

    async def test_synthesis_receives_format_request_and_reviewed_evidence(self):
        self.start["text"] = "검토 결과를 JSON으로만 답해 주세요."
        await self.begin()
        run = await self.settled()
        self.assertEqual(run["status"], "done")
        tid, _, data = self.threads.calls[-1]
        self.assertEqual(tid, "synthesis")
        self.assertEqual(data["goal"], self.start["text"])
        by_id = {item["id"]: item["result"] for item in data["inputs"]}
        self.assertEqual(by_id["review"], "Compared all three values to the fixture.")
        self.assertIn("Evidence: Checked fixture A", by_id["A"])

    async def test_only_running_ticket_details_publish_the_current_attempt_start(self):
        self.threads.hold.add("A")
        await self.begin()
        run = await self.until(lambda r: "A" in self.ids() and any(
            t["id"] == "B" and t["status"] == "done" for t in r["tickets"]))
        active = [t for t in run["tickets"] if "started" in t]
        self.assertEqual([t["id"] for t in active], ["A"])
        started = active[0]["started"]
        self.assertGreater(started, 0)
        self.assertLessEqual(started, swarm.time.time())
        self.assertFalse(any(key.startswith("_") for t in run["tickets"] for key in t))
        self.assertNotIn("_bindings", run)
        listing = (await self.app.request({"action": "list"}))["runs"][0]
        self.assertTrue(listing["activity"])
        self.assertTrue(all(set(t) == {"id", "title", "role", "bot", "status"} for t in listing["activity"]))
        await self.app.close()
        self.app = self.open()
        paused = await self.ask()
        self.assertTrue(paused["paused"])
        self.assertFalse(any("started" in t for t in paused["tickets"]))
        resumed = await self.ask("resume")
        self.assertEqual([t["started"] for t in resumed["tickets"] if "started" in t], [started])
        cancelled = await self.ask("cancel")
        self.assertFalse(any("started" in t for t in cancelled["tickets"]))

    async def test_attempt_clock_ignores_missing_or_invalid_private_timestamp(self):
        self.threads.hold.add("plan")
        await self.begin()
        await self.until(lambda _: self.ids() == ["plan"])
        stored = self.app.jobs[self.rid][0]
        for value in (None, "old", False, -1, float("inf"), float("nan")):
            ticket = dict(stored["tickets"][0], started=123)
            if value is None:
                ticket.pop("_started")
            else:
                ticket["_started"] = value
            public = self.app._public(dict(stored, tickets=[ticket]))["tickets"][0]
            self.assertNotIn("started", public)
            self.assertNotIn("_started", public)
            self.assertNotIn("_expected", public)

    def test_guard_advisory_preserved_without_accepting_other_trailing_text(self):
        note = "\n\n[OMH false-denial notice] Tool terminal was bound this turn; no live attempt ran."
        verdict = json.dumps(dict(verdict="pass", evidence="Checked both file subtotals with read_file."))
        review = swarm._ticket("review", "review", "Verify", "qa", ["A", "B"])
        for suffix in ["\n\nActually failed.", "\n\n[OMH receipt notice] No direct evidence.", note + " Extra"]:
            with self.assertRaises(ValueError):
                swarm._accept({}, review, verdict + suffix, {})
        with self.assertRaises(ValueError):
            swarm._accept({}, review, '{"verdict":"pass","evidence":"verified"}' + note, {})
        swarm._accept({}, review, verdict + note, {})
        self.assertEqual(review["status"], "done")
        self.assertTrue(review["result"].endswith(note))

    async def test_reject_invalid_dags_without_dispatching_workers(self):
        for n, plan in enumerate((
            [row("A", deps=["B"])], [row("A", deps=["B"]), row("B", deps=["A"])],
            [row("A", "qa")], [row("A"), row("A")], [row("final")], [row("A", "unselected:bot")],
            [], [row(str(i)) for i in range(9)],
        )):
            self.start["key"] = f"bad{n}"
            self.threads.plan = plan
            await self.begin()
            self.assertEqual((await self.settled())["status"], "blocked")
        self.assertEqual(self.ids(), ["plan"] * 8)

    async def test_ticket_guidance_follows_result_into_dependents_review_and_report(self):
        self.threads.hold.add("A")
        await self.begin()
        await self.until(lambda _: "A" in self.ids())
        await self.ask("message", ticket="A", text="Use revised fixture")
        self.threads.hold.clear()
        self.assertEqual((await self.settled())["status"], "done")
        calls = {tid: data for tid, _, data in self.threads.calls}
        for tid in ("C", "review", "synthesis"):
            inputs = {item["id"]: item["guidance"] for item in calls[tid]["inputs"]}
            self.assertEqual(inputs["A"], ["Use revised fixture"])
            self.assertFalse(inputs.get("B"))
        self.assertFalse(calls["B"]["guidance"])

    async def test_message_is_scoped_and_cancel_keeps_completed_work(self):
        self.threads.hold.update(("A", "B"))
        await self.begin()
        await self.until(lambda _: "A" in self.ids() and "B" in self.ids())
        sent = await self.ask("message", ticket="B", text="B only")
        self.assertEqual(sent["messages"], [dict(text="B only", ticket="B", delivery="sent",
                                                completed=[], targets=["B"])])
        saved = await self.ask("message", ticket="C", text="C only")
        self.assertEqual(saved["messages"][-1], dict(text="C only", ticket="C", delivery="saved", completed=[]))
        self.assertEqual([(s[0], s[2]) for s in self.threads.steered], [("lab:bot", "B only")])
        self.threads.hold.remove("A")
        await self.until(lambda _: "C" in self.ids())
        self.assertEqual(self.threads.calls[-1][2]["guidance"], ["C only"])
        await self.until(lambda r: any(t["id"] == "C" and t["status"] == "done" for t in r["tickets"]))
        run = await self.ask("cancel")
        self.assertEqual(run["status"], "cancelled")
        self.assertEqual([host for host, _ in self.threads.interrupted], ["lab:bot"])
        self.assertEqual([t["id"] for t in run["tickets"] if t["status"] == "done"], ["plan", "A", "C"])
        with self.assertRaises(ValueError):
            await self.ask("resume")

    async def test_partial_steer_failure_is_recorded_once_and_reaches_later_steps(self):
        self.threads.hold.update(("A", "B"))
        await self.begin()
        await self.until(lambda _: "A" in self.ids() and "B" in self.ids())
        path = self.home / "swarm" / (self.rid + ".json")
        seen = []

        async def partial(bot, thread, text):
            seen.append((bot, text))
            if bot == "lab:bot":
                raise ConnectionError

        with patch.object(self.threads, "steer", partial):
            result = await self.ask("message", text="Check the margin")
        expected = [dict(text="Check the margin", delivery="unconfirmed", completed=[], targets=["A", "B"])]
        self.assertEqual(result["messages"], expected)
        self.assertEqual(json.loads(path.read_text())["messages"], expected)
        self.assertCountEqual(seen, [("lead", "Check the margin"), ("lab:bot", "Check the margin")])
        await self.app.close()
        self.app = self.open()
        self.threads.hold.clear()
        await self.ask("resume")
        self.assertEqual((await self.settled())["messages"], expected)
        self.assertFalse(self.threads.steered)
        calls = {tid: data for tid, _, data in self.threads.calls}
        for tid in ("C", "review", "synthesis"):
            self.assertEqual(calls[tid]["guidance"], ["Check the margin"])

    async def test_message_before_thread_creation_joins_original_prompt(self):
        ready = asyncio.Event()
        proceed = asyncio.Event()
        create = self.threads.create

        async def slow_create(*args):
            ready.set()
            await proceed.wait()
            return await create(*args)

        with patch.object(self.threads, "create", slow_create):
            await self.begin()
            await asyncio.wait_for(ready.wait(), 2)
            run = await self.ask("message", text="Use metric units")
            self.assertEqual(run["messages"][0]["delivery"], "saved")
            proceed.set()
        self.assertEqual((await self.settled())["status"], "done")
        self.assertFalse(self.threads.steered)
        self.assertTrue(all(data["guidance"] == ["Use metric units"] for _, _, data in self.threads.calls))

    async def test_steer_waits_for_submission_and_records_work_done_before_message(self):
        self.threads.hold.add("review")
        ready = asyncio.Event()
        ack = asyncio.Event()
        send = self.threads.send

        async def delayed_ack(*args):
            await send(*args)
            if self.ids()[-1] == "review":
                ready.set()
                await ack.wait()

        with patch.object(self.threads, "send", delayed_ack):
            await self.begin()
            await asyncio.wait_for(ready.wait(), 3)
            request = asyncio.create_task(self.ask("message", text="Show the delta"))
            await self.until(lambda r: r["messages"])
            self.assertEqual(self.threads.steered, [])
            ack.set()
            run = await asyncio.wait_for(request, 2)
        self.assertEqual(run["messages"], [dict(text="Show the delta", completed=["A", "B", "C"],
                                               targets=["review"], delivery="sent")])
        self.assertEqual([s[0] for s in self.threads.steered], ["qa"])
        self.threads.hold.clear()
        self.assertEqual((await self.settled())["messages"], run["messages"])
        self.assertEqual(self.threads.calls[-1][2]["guidance"], ["Show the delta"])

    async def test_last_ticket_cannot_release_ownership_during_steer(self):
        self.threads.hold.add("synthesis")
        await self.begin()
        await self.until(lambda _: "synthesis" in self.ids())
        ready = asyncio.Event()
        ack = asyncio.Event()

        async def slow_steer(*args):
            ready.set()
            await ack.wait()

        with patch.object(self.threads, "steer", slow_steer):
            request = asyncio.create_task(self.ask("message", ticket="final", text="Summarize"))
            await asyncio.wait_for(ready.wait(), 2)
            self.threads.hold.clear()
            await self.until(lambda r: r["status"] == "done")
            with self.assertRaisesRegex(ValueError, "another omher"):
                await self.open().request(dict(action="resume", run=self.rid))
            ack.set()
            run = await asyncio.wait_for(request, 2)
        self.assertEqual(run["messages"][-1]["delivery"], "sent")
        self.assertEqual((await self.settled())["messages"], run["messages"])

    async def test_failed_message_write_never_steers_and_failed_receipt_stays_uncertain(self):
        self.threads.hold.add("plan")
        await self.begin()
        await self.until(lambda _: "plan" in self.ids())
        with patch.object(swarm, "_save", side_effect=OSError):
            with self.assertRaises(OSError):
                await self.ask("message", text="Not durable")
        self.assertFalse((await self.ask())["messages"])
        self.assertFalse(self.threads.steered)
        save = swarm._save

        def fail_receipt(root, run):
            if run["messages"][-1]["delivery"] == "sent":
                raise OSError
            save(root, run)

        with patch.object(swarm, "_save", fail_receipt):
            run = await self.ask("message", text="Durable")
        self.assertEqual(run["messages"][-1]["delivery"], "unconfirmed")
        self.assertEqual([s[2] for s in self.threads.steered], ["Durable"])
        self.threads.hold.clear()
        self.assertEqual((await self.settled())["messages"], run["messages"])
        self.assertEqual(self.threads.calls[-1][2]["guidance"], ["Durable"])

    async def test_rejection_invalidates_descendants_and_keeps_prior_threads(self):
        self.threads.reviews = [json.dumps(dict(verdict="fail", evidence="Fixture A mismatch", reject=["A"]))]
        await self.begin()
        run = await self.settled()
        tickets = {t["id"]: t for t in run["tickets"]}
        self.assertEqual(run["status"], "blocked")
        self.assertNotIn("synthesis", self.ids())
        self.assertEqual(tickets["A"]["status"], "blocked")
        self.assertEqual(tickets["C"]["status"], "pending")
        for tid in ("A", "C", "review"):
            self.assertNotIn("result", tickets[tid])
            self.assertIn("thread", tickets[tid]["history"][0])
        self.assertEqual(tickets["review"]["history"][0]["error"], "Fixture A mismatch")
        with self.assertRaises(ValueError):
            await self.ask("retry", ticket="A", assignee="qa")
        await self.ask("message", ticket="A", text="Repair the mismatch")
        await self.ask("retry", ticket="A", assignee="lab:bot")
        result = await self.settled()
        self.assertEqual(result["status"], "done")
        self.assertEqual(self.ids().count("B"), 1)
        for tid in ("A", "C", "review"):
            self.assertEqual(self.ids().count(tid), 2)
        retry = [c for c in self.threads.calls if c[0] == "A"][-1]
        self.assertEqual(retry[1], "lab:bot")
        self.assertEqual(retry[2]["guidance"], ["Repair the mismatch"])
        self.assertEqual(retry[2]["previous_attempt"], "Fixture A mismatch")

    async def test_one_retry_reruns_every_ticket_a_review_rejected(self):
        self.threads.reviews = [json.dumps(dict(verdict="fail", evidence="Both miss the unit", reject=["A", "B"]))]
        await self.begin()
        run = await self.settled()
        self.assertEqual([t["id"] for t in run["tickets"] if t["status"] == "blocked"], ["A", "B"])
        with self.assertRaises(ValueError):
            await self.ask("retry", assignee="lead")
        await self.ask("message", ticket="B", text="Use boxes")
        await self.ask("retry")
        self.assertEqual((await self.settled())["status"], "done")
        for tid in ("A", "B"):
            self.assertEqual(self.ids().count(tid), 2)
            last = [c for c in self.threads.calls if c[0] == tid][-1]
            self.assertEqual(last[2]["previous_attempt"], "Both miss the unit")
            self.assertEqual(last[2]["guidance"], ["Use boxes"] if tid == "B" else [])

    async def test_unconfirmed_delivery_is_never_replayed_and_review_cannot_pass_without_evidence(self):
        self.threads.uncertain.add("B")
        self.threads.reviews = ['{"verdict":"pass","evidence":"all passed"}', "pass",
                                '{"verdict":"pass","evidence":"some unrelated check","reject":["A"]}']
        await self.begin()
        self.assertEqual((await self.settled())["status"], "blocked")
        self.assertEqual(self.ids().count("B"), 1)
        self.assertNotIn("review", self.ids())
        self.threads.uncertain.clear()
        for tid in ("B", "review", "review"):
            await self.ask("retry", ticket=tid)
            self.assertEqual((await self.settled())["status"], "blocked")
            self.assertNotIn("synthesis", self.ids())
        await self.ask("retry", ticket="review")
        self.assertEqual((await self.settled())["status"], "done")
        self.assertEqual(self.ids().count("B"), 2)

    async def test_capacity_avoids_hot_host_and_keeps_work_parallel(self):
        observed = []

        async def capacity(workers):
            observed.append(workers)
            return {"lead": 3, "lab:bot": 1, "third:bot": 0, "stranger": 0}

        self.threads.capacity = capacity
        self.start["bots"] = ["lead", "lab:bot", "third:bot", "qa"]
        await self.begin()
        run = await self.settled()
        self.assertEqual(run["status"], "done")
        self.assertEqual(observed, [self.start["bots"][:-1]])
        owners = {t["id"]: t["bot"] for t in run["tickets"]}
        self.assertEqual((owners["A"], owners["B"]), ("third:bot", "lab:bot"))
        self.assertEqual((owners["review"], owners["final"]), ("qa", "lead"))

    async def test_unavailable_capacity_probe_does_not_block_or_replan(self):
        async def unavailable(workers):
            raise ConnectionError

        self.threads.capacity = unavailable
        await self.begin()
        self.assertEqual((await self.settled())["status"], "done")
        self.assertEqual(self.ids().count("plan"), 1)

    async def test_required_host_cannot_be_overridden_by_pressure_or_failover(self):
        self.threads.plan = [row("A", "lab:bot"), row("B", "lab:bot")]
        async def hot(workers):
            return {"lead": 0, "lab:bot": 3}
        self.threads.capacity = hot
        self.threads.offline.add("lab:bot")
        await self.begin()
        run = await self.settled()
        self.assertEqual(run["status"], "blocked")
        self.assertEqual(self.ids(), ["plan"])
        self.assertEqual([t["bot"] for t in run["tickets"] if t["role"] == "work"], ["lab:bot"] * 2)
        summary = (await self.app.request({"action": "list"}))["runs"][0]
        self.assertEqual([t["id"] for t in summary["activity"]], ["A", "B"])
        self.assertNotIn("thread", summary["activity"][0])
        await self.ask("retry", ticket="A", assignee="lead")
        self.assertEqual((await self.settled())["status"], "blocked")
        self.assertEqual(self.threads.calls[-1][:2], ("A", "lead"))
        self.threads.offline.clear()
        await self.ask("retry", ticket="B")
        self.assertEqual((await self.settled())["status"], "done")
        self.assertEqual(self.threads.calls[-3][:2], ("B", "lab:bot"))

    async def test_only_unclaimed_work_fails_over(self):
        self.threads.offline.add("lab:bot")
        await self.begin()
        run = await self.settled()
        self.assertEqual(run["status"], "done")
        self.assertEqual([t["bot"] for t in run["tickets"] if t["id"] == "B"], ["lead"])
        self.assertEqual(self.ids().count("B"), 1)

    async def test_exclusive_owner_recovery_rechecks_peer_and_reads_existing_thread(self):
        self.threads.hold.add("A")
        await self.begin()
        await self.until(lambda _: "A" in self.ids() and "B" in self.ids())
        other = self.open()
        with self.assertRaisesRegex(ValueError, "another omher"):
            await other.request(dict(action="resume", run=self.rid))
        await self.app.close()
        self.app = other
        self.assertTrue((await self.ask())["paused"])
        self.assertTrue((await self.app.request({"action": "list"}))["runs"][0]["paused"])
        self.threads.host = "elsewhere"
        with self.assertRaisesRegex(ValueError, "Machine changed"):
            await self.ask("resume")
        self.threads.host = "original"
        self.threads.hold.clear()
        await self.ask("resume")
        self.assertEqual((await self.settled())["status"], "done")
        self.assertEqual(self.ids().count("A"), 1)
        self.assertEqual(self.ids().count("B"), 1)
        self.assertFalse(self.threads.interrupted)

    async def test_bridge_exits_after_send_before_acknowledgement(self):
        self.threads.hold_ack.add("plan")
        await self.begin()
        await self.until(lambda _: self.ids() == ["plan"])
        await self.app.close()
        self.app = self.open()
        self.threads.hold_ack.clear()
        self.assertTrue((await self.ask())["paused"])
        await self.ask("resume")
        self.assertEqual((await self.settled())["status"], "done")
        self.assertEqual(self.ids().count("plan"), 1)

    async def test_corrupt_review_dependencies_refused_before_resume(self):
        self.threads.hold.add("A")
        await self.begin()
        await self.until(lambda _: "A" in self.ids())
        await self.app.close()
        self.app = self.open()
        path = self.home / "swarm" / (self.rid + ".json")
        run = json.loads(path.read_text())
        run["tickets"][-1]["depends"] = []
        path.write_text(json.dumps(run))
        with self.assertRaisesRegex(ValueError, "verification gate"):
            await self.ask("resume")
        self.assertNotIn("synthesis", self.ids())

    async def test_cancel_at_poll_completion_never_enters_another_poll(self):
        polls = []

        async def raced_read(*args):
            polls.append(args)
            if len(polls) == 1:
                asyncio.get_running_loop().call_soon(reader.cancel)
            return "unexpected second poll" if len(polls) > 1 else None

        with patch.object(self.threads, "read", raced_read):
            reader = asyncio.create_task(self.app._read(dict(bot="lead", thread="thread",
                                                             _expected="goal", _started=swarm.time.time())))
            with self.assertRaises(asyncio.CancelledError):
                await reader
        self.assertEqual(len(polls), 1)

    async def test_cancel_failure_is_visible_and_never_claims_completion(self):
        self.threads.hold.add("plan")
        await self.begin()
        await self.until(lambda _: self.ids() == ["plan"])
        with patch.object(self.threads, "interrupt", side_effect=ConnectionError):
            await self.ask("cancel")
        run = await self.ask()
        self.assertEqual(run["status"], "cancelled")
        self.assertIn("Could not confirm interruption", run["error"])
        self.assertNotIn("result", run)

    async def test_validation_and_storage(self):
        for kwargs in ({"bots": ["a"]}, {"bots": ["a", "a"]}, {"bots": ["a", "bad bot"]},
                       {"text": "foo" * 3000}, {"key": "../bad"}):
            with self.assertRaises(ValueError):
                await self.app.request(dict(self.start, **kwargs))
        with self.assertRaises(ValueError):
            await self.app.request({"action": "get", "run": "../bad"})
        self.assertEqual(await self.app.request({"action": "list"}), {"runs": []})
        await self.begin()
        await self.settled()
        if sys.platform != "win32":
            record = self.home / "swarm" / (self.rid + ".json")
            self.assertEqual(record.stat().st_mode & 0o777, 0o600)
            record.unlink()
            record.symlink_to(Path(__file__))
            with self.assertRaises((ValueError, OSError)):
                await self.ask()
