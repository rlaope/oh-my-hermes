"""Blind pairs: who is compared, the provisional model judge, and the owner's page.

No judge ever sees an arm name. Each pair is shown twice with the sides swapped,
and two different answers count as a tie. The key that maps a side back to a run
stays in `judging/`, outside the owner's page and outside a model judge's reach.
"""

from __future__ import annotations

import json
from pathlib import Path
import random
import re
import secrets
import shutil
import subprocess
from collections.abc import Callable
from typing import Any

from . import collect, executors, suspects
from .base import BenchError, Root, digest, load_object, write_once
from .tasks import facts_text

PASSES = (1, 2)
SIDES = ("left", "right")
OWNER_FLAGS = ("black_or_frozen", "cut_text", "missing_sound", "wrong_shape", "wrong_fact")
#: What a model may call a critical defect, by kind, with the only meaning it may have.
MODEL_CRITICAL = {
    "film": {"blank_or_black": "a still with nothing in it", "cut_text": "words cut off by an edge or covered by something",
             "wrong_shape": "landscape where upright was asked for, or the reverse"},
    "screen": {"blank_or_black": "a capture with nothing in it", "cut_text": "words cut off by an edge or covered by something"},
}
PAGE_TEMPLATE = Path(__file__).with_name("owner_page.html")
JUDGE_SECONDS = 600


def pairs(plan: dict[str, Any]) -> list[dict[str, Any]]:
    """Every comparison of every task, model and repeat, whether or not it was run yet."""
    slots = {(slot["task"], slot["tier"], slot["repeat"], slot["arm"]): slot["id"] for slot in plan["slots"]}
    kinds = {task["id"]: task["kind"] for task in plan["tasks"]}
    made = []
    for first, second in plan["comparisons"]:
        for task, tier, repeat, arm in sorted(slots):
            if arm == first:
                made.append({"id": digest([plan["seed"], first, second, task, tier, repeat])[:12], "comparison": [first, second], "task": task,
                             "kind": kinds[task], "tier": tier, "repeat": repeat, "first": slots[task, tier, repeat, first], "second": slots[task, tier, repeat, second]})
    return made


def settled(root: Root, pair: dict[str, Any]) -> dict[str, Any] | None:
    """The outcome nobody has to judge, or None. Waiting pairs raise nothing and settle nothing."""
    results = [root.result(pair[side]) for side in ("first", "second")]
    if any((root.record(pair[side]) or {}).get("exit_reason") == "blocked" for side in ("first", "second")):
        return {"winner": None, "state": "blocked", "reason": "a run is blocked by provider faults"}
    if None in results:
        return {"winner": None, "state": "waiting", "reason": "not collected yet"}
    usable = [result["usable"] for result in results]
    if not all(usable):
        reasons = [result["loss_reason"] for result in results if not result["usable"]]
        winner = "tie" if not any(usable) else "first" if usable[0] else "second"
        return {"winner": winner, "state": "settled", "reason": "; ".join(reasons)}
    if any(result["leaks"]["visible"] for result in results):
        return {"winner": "tie", "state": "settled", "reason": "the work itself names a skill, so nobody can judge it blind"}
    if len({result["artifact"].get("tree_digest") or result["artifact"]["sha256"] for result in results}) == 1:
        return {"winner": "tie", "state": "settled", "reason": "identical work"}
    return None


def sides(plan: dict[str, Any], pair: dict[str, Any], turn: int) -> dict[str, str]:
    """Which run is on which side: random for pass 1, swapped for pass 2."""
    order = [pair["first"], pair["second"]]
    if random.Random(f"{plan['seed']}|sides|{pair['id']}").random() < .5:
        order.reverse()
    if turn == 2:
        order.reverse()
    return dict(zip(SIDES, order))


def alone(root: Root, plan: dict[str, Any], kind: str, comparisons: list[list[str]]) -> list[dict[str, Any]]:
    """Pairs of the decision settled without a judge whose new result no other pair shows. Someone still has to look at it for critical defects."""
    mine = [pair for pair in pairs(plan) if pair["kind"] == kind and pair["repeat"] == 0 and pair["comparison"] in comparisons]
    shown = {pair[side] for pair in mine if (settled(root, pair) or {"state": "open"})["state"] != "settled" for side in ("first", "second")}
    return [pair for pair in mine if pair["comparison"] == plan["decision"]["comparison"] and pair["first"] not in shown and root.result(pair["first"])["usable"]]


def verdict(plan: dict[str, Any], pair: dict[str, Any], choices: dict[int, str], turns: tuple[int, ...] = PASSES) -> dict[str, Any]:
    """Two passes to one answer. A missing pass is pending; a disagreement is a tie."""
    if any(turn not in choices for turn in turns):
        return {"winner": None, "state": "pending", "reason": f"{len(choices)} of {len(turns)} passes"}
    picked = []
    for turn in turns:
        choice = choices[turn]
        picked.append("tie" if choice == "tie" else "first" if sides(plan, pair, turn)[choice] == pair["first"] else "second")
    if len(set(picked)) > 1:
        return {"winner": "tie", "state": "judged", "reason": "the two passes disagree"}
    return {"winner": picked[0], "state": "judged", "reason": "both passes agree" if len(turns) > 1 else "one pass"}


# --- model judge --------------------------------------------------------------------

def judge_prompt(task: dict[str, Any], pictures: list[str]) -> str:
    what = "films, shown as sheets of eight stills each, read left to right and top to bottom" if task["kind"] == "film" else "screens, each captured on a desktop, on a phone and as a long page"
    single = any(name.startswith("work-") for name in pictures)
    extra = ""
    if any(name.startswith("before") for name in pictures):
        extra = "The before picture shows the page as it was." + ("" if single else " The better one makes the requested change and nothing else.") + "\n"
    if any(name.startswith("reference") for name in pictures):
        extra = "The reference picture shows the clip to be remade." + ("" if single else " The better one is closer to it, apart from the requested change.") + "\n"
    part = '{"defects": [], "factual_errors": []}'
    return (
        (f"One person was given this request. Look at their {what}." if single else f"Two people were given the same request. Compare their {what}.") + f"\n\nThe request:\n{task['request']}\n\n"
        f"What is true about the subject:\n{facts_text(task)}\n\n"
        f"The pictures in this folder: {', '.join(pictures)}. Open every one of them.\n{extra}\n"
        + ("List what is wrong with the work. " if single else "Decide which one the person who asked would rather have. Look at whether it does what was asked, whether it reads well, and how well it is made. "
        "Say tie only when you truly have no preference. ") + "You cannot judge sound or movement from pictures; do not guess about them.\n\n"
        "Answer with one JSON object and nothing else:\n"
        + (f'{{"work": {part}}}\n' if single else f'{{"choice": "left" | "right" | "tie", "reason": "<one sentence>", "left": {part}, "right": {part}}}\n') +
        "defects holds only these words, and only for exactly this: "
        + "; ".join(f"{word} ({meaning})" for word, meaning in MODEL_CRITICAL[task["kind"]].items())
        + ". Leave it empty otherwise. "
        "factual_errors holds a short quote of each statement on screen that contradicts what is true"
        + (", or that states a fact about the subject that nobody supplied." if task["facts_supplied"] else
           ". A true statement that is missing from the list above is not an error.")
    )


def read_answer(text: str, kind: str, names: tuple[str, ...] = SIDES) -> dict[str, Any]:
    answer = _json_in(text)
    good = (names != SIDES or answer.get("choice") in (*SIDES, "tie"))
    for side in names:
        part = answer.get(side) if good else None
        good = isinstance(part, dict) and all(isinstance(part.get(key), list) for key in ("defects", "factual_errors"))
    if not good:
        raise BenchError(f"the judge did not answer in the asked form: {text[:200]!r}")
    return {**({"choice": answer["choice"]} if names == SIDES else {}), "reason": str(answer.get("reason", ""))[:500],
            **{side: {"defects": [str(item) for item in answer[side]["defects"] if item in MODEL_CRITICAL[kind]],
                      "factual_errors": [str(item)[:200] for item in answer[side]["factual_errors"]]} for side in names}}


def _lay_out(root: Root, plan: dict[str, Any], pair: dict[str, Any], placed: dict[str, str], target: Path) -> list[str]:
    """Copy the pictures of one question under names that say only left and right, or work for a result shown alone."""
    target.mkdir(parents=True)
    names = []
    wanted = ("sheet",) if pair["kind"] == "film" else tuple(collect.SCREENS)
    for side, slot in placed.items():
        pictures = root.result(slot)["pictures"]
        for name in wanted:
            place = f"{side}-{name}.png"
            shutil.copyfile(root.collected / slot / pictures[name], target / place)
            names.append(place)
    task = next(item for item in plan["tasks"] if item["id"] == pair["task"])
    given = _supplied_picture(root, plan, task)
    if given:
        shutil.copyfile(given, target / given.name)
        names.append(given.name)
    return names


def _supplied_picture(root: Root, plan: dict[str, Any], task: dict[str, Any]) -> Path | None:
    """The reference clip as a sheet, or the page before the edit."""
    tools = executors.Tools(**plan["tools"])
    held = root.judging / "supplied" / task["id"]
    if task.get("reference_input"):
        if not (held / "reference.png").is_file():
            held.mkdir(parents=True, exist_ok=True)
            source = root.fixtures / task["id"] / task["reference_input"]
            seconds = float(subprocess.run([tools.ffprobe, "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(source)], capture_output=True, text=True, check=True).stdout)
            collect.picture_film(source, held, seconds, tools)
            (held / "sheet.png").replace(held / "reference.png")
        return held / "reference.png"
    if task.get("before_input"):
        if not (held / "before.png").is_file():
            held.mkdir(parents=True, exist_ok=True)
            collect.picture_screen(root.fixtures / task["id"] / task["before_input"], held, tools)
            (held / "desktop.png").replace(held / "before.png")
        return held / "before.png"
    return None


def judge_with_model(root: Root, model: executors.Model, *, limit: int | None = None, fake_rule: str = "steady") -> dict[str, Any]:
    """Ask one model about every open pair, every new screen no pair shows and every suspect on a screen, twice each. An existing answer is never asked again."""
    plan = root.plan()
    if model.family == "fake" and plan["live"]:
        raise BenchError("a fake judge cannot judge a real run")
    if model.family != "fake":
        executors.refuse_billing(families={model.family})
        executors.confinement()
    store = root.judging / "model"
    store.mkdir(parents=True, exist_ok=True)
    tools = executors.Tools(**plan["tools"])
    asked = skipped = 0
    states = [(pair, settled(root, pair)) for pair in pairs(plan)]
    waiting = [pair["id"] for pair, state in states if state and state["state"] in ("waiting", "blocked")]
    questions: list[tuple[str, Callable[[int], dict[str, Any]]]] = []

    def about(name: str, pair: dict[str, Any], place: Callable[[int], dict[str, str]]) -> None:
        questions.append((name, lambda turn: {"pair": pair["id"], "sides": place(turn), **_ask(root, plan, pair, place(turn), model, tools, fake_rule)}))

    for pair, state in states:
        if state is None:
            about(pair["id"], pair, lambda turn, pair=pair: sides(plan, pair, turn))
    for pair in alone(root, plan, "screen", plan["comparisons"]):
        about(f"alone-{pair['first']}", pair, lambda _, pair=pair: {"work": pair["first"]})
    for row in suspects.found(root, plan):
        if row["task"]["kind"] == "screen" and row["by"] != "owner":  # films are the owner's: a still cannot show whether a black stretch belongs there
            questions.append((f"suspect-{row['ref']}", lambda _, row=row: _ask_suspect(root, row, model, tools)))
    for name, ask in questions:
        for turn in PASSES:
            place = store / f"{name}-{turn}.json"
            if place.is_file():
                if load_object(place)["model"] != model.to_payload():
                    raise BenchError(f"{place.name} was judged by another model; one judge must see everything")
                skipped += 1
                continue
            if limit is not None and asked >= limit:
                continue
            write_once(place, {"schema_version": "omh_visual_ab_judgement/v1", "pass": turn, "model": model.to_payload(), **ask(turn)})
            asked += 1
    return {"asked": asked, "already_answered": skipped, "waiting_for_collect": len(waiting)}


def _ask(root: Root, plan: dict[str, Any], pair: dict[str, Any], placed: dict[str, str], model: executors.Model, tools: executors.Tools, fake_rule: str) -> dict[str, Any]:
    task = next(item for item in plan["tasks"] if item["id"] == pair["task"])

    def lay(folder: Path) -> tuple[list[str], str]:
        names = _lay_out(root, plan, pair, placed, folder)
        return names, judge_prompt(task, names)

    # steady: always the same work. left: always the same side, which the swap must turn into a tie.
    wins = "left" if fake_rule == "left" else max(placed, key=lambda side: placed[side])
    fake = {"choice": wins, "reason": "fake", **{side: {"defects": [], "factual_errors": []} for side in placed}}
    text, tokens = _put(root, model, tools, lay, fake)
    return {**read_answer(text, pair["kind"], tuple(placed)), "tokens": tokens}


def _ask_suspect(root: Root, row: dict[str, Any], model: executors.Model, tools: executors.Tools) -> dict[str, Any]:
    def lay(folder: Path) -> tuple[list[str], str]:
        folder.mkdir()
        shutil.copyfile(suspects.evidence(root, row), folder / "place.png")
        return ["place.png"], (
            f"One person was given this request:\n{row['task']['request']}\n\nA script measured the screen they made and suspects this defect: "
            f"{suspects.WORDS.get(row['code'], row['code'])}, at {suspects.where(row)}. Scripts like this are often wrong.\n\n"
            "Open place.png, which shows that place. Is the defect real, so that a person using the screen would lose something they need to read or reach?\n\n"
            'Answer with one JSON object and nothing else:\n{"real": true | false | null, "reason": "<one sentence>"}\nnull means that the picture does not show the place, or that you cannot tell.')

    text, tokens = _put(root, model, tools, lay, {"real": False, "reason": "fake"})
    return {**read_mark(text), "suspect": row["ref"], "tokens": tokens}


def _json_in(text: str) -> dict[str, Any]:
    match = re.search(r"\{.*\}", text, re.S)
    try:
        answer = json.loads(match[0]) if match else {}
    except (ValueError, RecursionError):
        answer = {}
    return answer if isinstance(answer, dict) else {}


def read_mark(text: str) -> dict[str, Any]:
    answer = _json_in(text)
    if not isinstance(answer.get("real", ""), (bool, type(None))):
        raise BenchError(f"the judge did not answer in the asked form: {text[:200]!r}")
    return {"real": answer["real"], "reason": str(answer.get("reason", ""))[:500]}


def _put(root: Root, model: executors.Model, tools: executors.Tools, lay: Callable[[Path], tuple[list[str], str]], fake: dict[str, Any]) -> tuple[str, dict[str, int] | None]:
    """Put one question to the judge in a folder of its own that holds only the pictures `lay` puts there."""
    run = root.path / "judge-runs" / secrets.token_hex(6)
    run.mkdir(parents=True)
    try:
        names, prompt = lay(run / "given")
        if model.family == "fake":
            return json.dumps(fake), None
        executors.prepare_run(run, model.family, tools, None, run / "given")
        breaches = executors.codex_look(run, tools, []) if model.family == "codex" else []
        if breaches:
            raise BenchError(f"the judge is not isolated, so it was not asked: {'; '.join(breaches)}")
        command = executors.confined(executors.agent_command(model, claude_tools="Read", images=tuple(names)), run, model.family, tools)
        try:
            done = subprocess.run(command, input=prompt, capture_output=True, text=True, check=False, cwd=run / "project",
                                  env=executors.child_environment(run, model.family, tools), timeout=JUDGE_SECONDS)
        except subprocess.TimeoutExpired as exc:
            raise BenchError(f"the judge took longer than {JUDGE_SECONDS} s; run the same command again") from exc
        stream = executors.Stream(model.family)
        for line in done.stdout.splitlines():
            stream.feed(line)
        if stream.stop or not stream.finished:
            raise BenchError(f"the judge stopped ({stream.stop or done.stderr.strip()[-200:]}); run the same command again to go on")
        breaches = executors.claude_breaches(stream.start, []) if model.family == "claude" else []
        if breaches:
            raise BenchError(f"the judge was not isolated, so its answer is thrown away: {'; '.join(breaches)}")
        return stream.answer, stream.tokens()
    finally:
        shutil.rmtree(run, ignore_errors=True)


def model_judgements(root: Root, name: str) -> dict[int, dict[str, Any]]:
    """Answers by pass: for a pair's id, or for `alone-` and a run's id."""
    found = {}
    for turn in PASSES:
        path = root.judging / "model" / f"{name}-{turn}.json"
        if path.is_file():
            found[turn] = load_object(path)
    return found


# --- the owner's page -------------------------------------------------------------------

def build_owner_page(root: Root, comparisons: list[list[str]] | None = None, rounds: int = 2) -> dict[str, Any]:
    """A folder that plays the films two by two. Nothing in it tells which run is which."""
    plan = root.plan()
    key_file = root.judging / "owner-key.json"
    if key_file.exists():
        raise BenchError(f"the owner's page already exists at {root.owner_page / 'index.html'}; building it again would orphan saved choices")
    if rounds not in (1, 2):
        raise BenchError("--rounds is 1 or 2")
    wanted = comparisons or [plan["decision"]["comparison"]]
    films = [pair for pair in pairs(plan) if pair["kind"] == "film" and pair["comparison"] in wanted]
    states = {pair["id"]: settled(root, pair) for pair in films}
    if any(state and state["state"] in ("waiting", "blocked") for state in states.values()):
        raise BenchError("some films are not collected yet; finish `run` (with --retry-blocked for a blocked one) and `collect` first so the page holds every pair")
    shown = [pair for pair in films if states[pair["id"]] is None]
    shutil.rmtree(root.owner_page, ignore_errors=True)
    media = root.owner_page / "media"
    media.mkdir(parents=True)
    order = random.Random(f"{plan['seed']}|owner")
    cards, key = [], []
    for turn in range(1, rounds + 1):
        batch = list(shown)
        order.shuffle(batch)
        for pair in batch:
            task = next(item for item in plan["tasks"] if item["id"] == pair["task"])
            card: dict[str, Any] = {"card": secrets.token_hex(6), "request": task["request"]}
            for side, slot in sides(plan, pair, turn).items():
                card[side] = _add_film(root.collected / slot / "blind.mp4", media)
            if task.get("reference_input"):
                card["reference"] = _add_film(root.fixtures / task["id"] / task["reference_input"], media)
            cards.append(card)
            key.append({"card": card["card"], "pair": pair["id"], "pass": turn, **sides(plan, pair, turn)})
    singles = alone(root, plan, "film", wanted)
    order.shuffle(singles)
    for pair in singles:
        task = next(item for item in plan["tasks"] if item["id"] == pair["task"])
        cards.append({"card": secrets.token_hex(6), "request": task["request"], "left": _add_film(root.collected / pair["first"] / "blind.mp4", media)})
        key.append({"card": cards[-1]["card"], "pair": pair["id"], "pass": 0, "left": pair["first"]})
    page_id = secrets.token_hex(8)
    data = json.dumps({"page": page_id, "cards": cards}, ensure_ascii=False).replace("<", "\\u003c")
    (root.owner_page / "index.html").write_text(PAGE_TEMPLATE.read_text(encoding="utf-8").replace("__PAGE_DATA__", data), encoding="utf-8")
    root.judging.mkdir(exist_ok=True)
    write_once(key_file, {"schema_version": "omh_visual_ab_owner_key/v1", "page": page_id, "rounds": rounds, "cards": key})
    return {"page": str(root.owner_page / "index.html"), "cards": len(cards), "pairs_shown": len(shown), "shown_alone": len(singles),
            "pairs_settled_without_viewing": len(films) - len(shown)}


def _add_film(source: Path, media: Path) -> str:
    name = f"{secrets.token_hex(8)}.mp4"
    shutil.copyfile(source, media / name)
    return f"media/{name}"


def import_choices(root: Root, saved: Path) -> dict[str, Any]:
    """Take the file the page saved. A choice that is already recorded can be repeated, not changed."""
    key = load_object(root.judging / "owner-key.json")
    given = load_object(saved)
    if given.get("schema_version") != "omh_visual_ab_owner_choices/v1" or given.get("page") != key["page"]:
        raise BenchError("this file was not saved by this run's page")
    cards = {row["card"]: row for row in key["cards"]}
    rows = given.get("choices")
    if not isinstance(rows, list):
        raise BenchError("the file holds no choices")
    taken: dict[str, Any] = {}
    for row in rows:
        card = row.get("card") if isinstance(row, dict) else None
        if card not in cards or row.get("choice") not in ((*SIDES, "tie") if "right" in cards[card] else ("seen",)):
            raise BenchError(f"unknown card or choice: {row!r}")
        if card in taken:
            raise BenchError(f"card {card} is judged twice in this file")
        flags = {side: sorted(set((row.get("problems") or {}).get(side, ()))) for side in SIDES}
        if any(flag not in OWNER_FLAGS for values in flags.values() for flag in values):
            raise BenchError(f"unknown problem on card {card}")
        taken[card] = {"choice": row["choice"], "problems": flags, "watched": row.get("watched"), "note": str(row.get("note", ""))[:1000]}
    place = root.judging / "owner-choices.json"
    before = load_object(place)["choices"] if place.is_file() else {}
    changed = [card for card, row in before.items() if card in taken and (taken[card]["choice"], taken[card]["problems"]) != (row["choice"], row["problems"])]
    if changed:
        raise BenchError(f"{len(changed)} choice(s) differ from the ones already recorded; to replace them, remove {place} first")
    merged = {**before, **{card: row for card, row in taken.items() if card not in before}}
    write_once(place, {"schema_version": "omh_visual_ab_owner_record/v1", "page": key["page"], "choices": merged})
    unwatched = sum(min((row["watched"] or {}).get(side, 0) for side in SIDES if side in cards[card]) < .9 for card, row in merged.items())
    return {"recorded": len(merged), "of": len(cards), "new": len(merged) - len(before), "chosen_before_watching_to_the_end": unwatched}


def owner_choices(root: Root) -> tuple[dict[str, dict[int, dict[str, Any]]], int]:
    """Choices by pair and pass, and how many passes the page asked for (0 without a page). Pass 0 is a film shown alone."""
    key_file = root.judging / "owner-key.json"
    if not key_file.is_file():
        return {}, 0
    key = load_object(key_file)
    place = root.judging / "owner-choices.json"
    recorded = load_object(place)["choices"] if place.is_file() else {}
    found: dict[str, dict[int, dict[str, Any]]] = {row["pair"]: {} for row in key["cards"]}
    for row in key["cards"]:
        if row["card"] in recorded:
            found[row["pair"]][row["pass"]] = {**recorded[row["card"]], "sides": {side: row[side] for side in SIDES if side in row}}
    return found, key["rounds"]
