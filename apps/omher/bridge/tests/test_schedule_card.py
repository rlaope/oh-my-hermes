"""One card for several scheduled jobs (Hermes v1.1.0): an allow names the jobs to keep, and only those are saved."""
from __future__ import annotations

from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))

from test_bridge import BridgeCase, Env, GatewayRPCError, MAIN_RUNTIME  # noqa: E402

JOBS = [{"index": 1, "name": "Pack", "summary": '"Pack" (once, Fri Dec 26 08:00 KST): remind me to pack'},
        {"index": 2, "name": "Water", "summary": '"Water" (every day at 9am): water the plants'},
        {"index": 3, "name": "Rent", "summary": '"Rent" (monthly): pay the rent'}]
CARD = {"prompt_id": "s1", "kind": "approval", "approval_kind": "schedule", "execution_generation": 5,
        "command": '<cronjob_manage> (schedule "Pack")', "description": "Schedule these 3 jobs:",
        "choices": ["once", "deny", "session", "always"], "jobs": JOBS}


class AuthorityRefusal(Exception):
    pass


# Verbatim from Hermes v1.1.0, gateway/session_pending_controls.py (docstring dropped).
def _include(prompt, response):
    if not isinstance(response, dict) or 'include' not in response:
        if prompt.get('jobs') and isinstance(response, dict) and response.get('choice') != 'deny':
            raise AuthorityRefusal('invalid_params')
        return None
    include, indices = response['include'], {job['index'] for job in prompt.get('jobs') or ()}
    if (not indices or set(response) != {'choice', 'include'} or not isinstance(include, list) or not include
            or any(type(i) is not int or i not in indices for i in include)):
        raise AuthorityRefusal('invalid_params')
    return sorted(set(include))


def gateway(prompt):
    """Hermes' own answer to `approval.respond`: the exact parameters it takes, then `_include`."""
    def respond(params):
        base = {"session_id", "execution_generation", "prompt_id", "choice"}
        if set(params) not in (base, base | {"include"}) or params["choice"] not in prompt["choices"]:
            raise GatewayRPCError("invalid_params")
        try:
            _include(prompt, {k: params[k] for k in ("choice", "include") if k in params})
        except AuthorityRefusal as e:
            raise GatewayRPCError(str(e)) from None
        return {"status": "resolved", "prompt_id": params["prompt_id"]}
    return respond


class ScheduleCard(BridgeCase):
    async def ask(self, env, card):
        s = await self.open(env)
        await s.req("chat.open", bot="kami")
        env.clients["kami"].push("approval.request", card)
        await s.until(lambda ev: any(e["event"] == "approval.request" for e in ev))
        return s, next(e for e in s.events if e["event"] == "approval.request"), env.clients["kami"]

    async def answer(self, s, **params):
        return await s.req("approval.respond", bot="kami", request_id="s1", **params)

    async def test_the_card_carries_every_job_and_no_grant_for_later_ones(self):
        async with Env() as env:
            _, card, _ = await self.ask(env, CARD)
            self.assertEqual(card["jobs"], JOBS)
            self.assertEqual(card["choices"], ["once", "deny"])
            self.assertNotIn("deny_only", card)

    async def test_an_allow_names_exactly_the_ticked_jobs(self):
        async with Env(answers={"approval.respond": gateway(CARD)}) as env:
            s, _, c = await self.ask(env, CARD)
            self.assertTrue((await self.answer(s, choice="once", include=[3, 1]))["ok"])
            self.assertEqual(c.find("approval.respond"), [
                {"session_id": MAIN_RUNTIME, "prompt_id": "s1", "execution_generation": 5, "choice": "once", "include": [1, 3]}])

    async def test_an_allow_that_does_not_name_listed_jobs_never_reaches_hermes_and_deny_still_works(self):
        async with Env(answers={"approval.respond": gateway(CARD)}) as env:
            s, _, c = await self.ask(env, CARD)
            for params, code in (({"choice": "once"}, "jobs_required"),
                                 ({"choice": "once", "include": [1, 4]}, "jobs_required"),
                                 ({"choice": "once", "include": []}, "bad_request"),
                                 ({"choice": "once", "include": [True]}, "bad_request"),
                                 ({"choice": "once", "include": "123"}, "bad_request"),
                                 ({"choice": "session", "include": [1]}, "bad_request"),
                                 ({"choice": "always", "include": [1, 2, 3]}, "bad_request")):
                with self.subTest(params=params):
                    self.assertEqual((await self.answer(s, **params))["error"]["code"], code)
            self.assertEqual(c.find("approval.respond"), [])
            self.assertTrue((await self.answer(s, choice="deny", include=[1]))["ok"])
            self.assertEqual([p for p in c.find("approval.respond")], [
                {"session_id": MAIN_RUNTIME, "prompt_id": "s1", "execution_generation": 5, "choice": "deny"}])

    async def test_a_card_whose_jobs_cannot_be_read_offers_deny_alone(self):
        for jobs in ("three jobs", [JOBS[0], {"index": 2, "name": "Water"}], [JOBS[0], JOBS[0]],
                     [{**JOBS[0], "index": "1"}], [{**JOBS[0], "summary": " "}]):
            card = {**CARD, "jobs": jobs}
            with self.subTest(jobs=jobs):
                async with Env(answers={"approval.respond": gateway(card) if isinstance(jobs, list) and "summary" in jobs[-1]
                                        else {"status": "resolved", "prompt_id": "s1"}}) as env:
                    s, shown, c = await self.ask(env, card)
                    self.assertTrue(shown["deny_only"])
                    self.assertNotIn("jobs", shown)
                    self.assertEqual(shown["choices"], ["deny"])
                    for params in ({"choice": "once"}, {"choice": "once", "include": [1]}):
                        self.assertFalse((await self.answer(s, **params))["ok"])
                    self.assertEqual(c.find("approval.respond"), [])
                    self.assertTrue((await self.answer(s, choice="deny"))["ok"])

    async def test_a_card_without_jobs_is_answered_as_before_and_takes_no_job_list(self):
        card = {k: v for k, v in CARD.items() if k not in ("jobs", "approval_kind")}
        async with Env(answers={"approval.respond": gateway(card)}) as env:
            s, shown, c = await self.ask(env, card)
            self.assertFalse({"jobs", "deny_only"} & set(shown))
            self.assertEqual(shown["choices"], card["choices"])
            self.assertEqual((await self.answer(s, choice="once", include=[1]))["error"]["code"], "bad_request")
            self.assertTrue((await self.answer(s, choice="session"))["ok"])
            self.assertEqual(c.find("approval.respond"), [
                {"session_id": MAIN_RUNTIME, "prompt_id": "s1", "execution_generation": 5, "choice": "session"}])

    async def test_a_refused_answer_says_so_and_the_card_still_takes_deny(self):
        def refuse(params):
            if params["choice"] == "deny":
                return {"status": "resolved", "prompt_id": "s1"}
            raise GatewayRPCError("invalid_params")
        async with Env(answers={"approval.respond": refuse}) as env:
            s, _, _ = await self.ask(env, CARD)
            error = (await self.answer(s, choice="once", include=[1]))["error"]
            self.assertEqual(error["code"], "approval_refused")
            self.assertIn("still waits", error["message"])
            self.assertFalse(any(e["event"] == "prompt.expired" for e in s.events))
            self.assertTrue((await self.answer(s, choice="deny"))["ok"])

    async def test_a_card_still_waiting_after_a_reopen_lists_its_jobs_again(self):
        snap = {"session_id": MAIN_RUNTIME, "running": True, "execution_generation": 5, "messages": [], "prompts": [CARD]}
        async with Env(answers={"session.resume": snap, "approval.respond": gateway(CARD)}) as env:
            s = await self.open(env)
            await s.req("chat.open", bot="kami")
            await s.until(lambda ev: any(e["event"] == "approval.request" for e in ev))
            self.assertEqual(next(e for e in s.events if e["event"] == "approval.request")["jobs"], JOBS)
            self.assertEqual((await self.answer(s, choice="once"))["error"]["code"], "jobs_required")
            self.assertTrue((await self.answer(s, choice="once", include=[2]))["ok"])
            self.assertEqual(env.clients["kami"].find("approval.respond")[-1]["include"], [2])

    async def test_a_list_changed_under_the_same_id_is_sent_again_and_the_answer_is_checked_against_it(self):
        async with Env(answers={"approval.respond": gateway(CARD)}) as env:
            s, _, c = await self.ask(env, CARD)
            c.push("approval.request", {**CARD, "jobs": JOBS[:2]})
            await s.until(lambda ev: sum(e["event"] == "approval.request" for e in ev) == 2)
            self.assertEqual([e for e in s.events if e["event"] == "approval.request"][1]["jobs"], JOBS[:2])
            self.assertEqual((await self.answer(s, choice="once", include=[3]))["error"]["code"], "jobs_required")
