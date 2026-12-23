# Visual A/B: finished films and screens

`benchmarks/visual-ab/v1` asks one question:

> Does the same agent, given the same plain request, make a better film or
> screen with the new visual skills than with the current ones, and than with
> none?

`benchmarks/skill-lift/v1` grades the text of an answer. This lane compares the
finished file. It shares the JSON and digest helpers of `live-model-tools/v1`
and the rate shape of `src/quality/reported_rate.py`.

No result is committed here. A number from this lane is a result only together
with the `report.json` it came from.

## Arms, tasks, models

| | |
| --- | --- |
| Arms | `none`: no skill. `current`: the visual skills at a git ref (`f50c68e74` unless told otherwise). `new`: the same skills from another ref or path |
| Tasks | Four films (an idea, a real product with supplied captures, a remake of a supplied clip, a Korean vertical short) and four screens (landing page, data-heavy screen, Korean mobile screen, a small edit) |
| Models | One strong, one cheaper, both given as flags |
| Runs | 3 arms x 8 tasks x 2 models = 48, which is 16 per arm |

An arm is copied from committed generated files under `agent-skills/` and
checked against the pack's own digest list. Uncommitted or hand-edited packs
are refused. Only the skills named in `manifest.json` are installed. An arm may
lack one of them only when the pack's own list lacks it too, as with a retired
skill; `plan` prints those names per arm under `absent`. A skill that the pack
lists but does not hold, or one of `required_skills`, stops the plan.

The requests in `tasks.json` are what a person would type. They name no skill,
no checker and no grading. Inputs are this repository's own published captures
(pinned by sha256), short notes, and files written by the scripts in
`fixtures/`; there is no third-party media.

## What the agent under test can see

A real run gets:

- a scratch home with only the login and the shared browser cache in it, so no
  installed skill, memory, setting or connected server is loaded;
- an environment built from nothing. No variable of yours is passed on except
  the account name, so no provider key reaches the agent;
- a macOS sandbox (`sandbox-exec`) that denies reading your home, this
  repository, the plan, the arms and every other run, and denies writing
  outside the run, with one exception: the login of its own CLI. For Claude
  Code that is the whole folder `~/Library/Keychains`, for Codex the file
  `~/.codex/auth.json`;
- a random directory name. The arm is written only in `plan.json`.

`isolation` proves this for each arm without using a token: Claude Code prints
its start record before it is refused a model that does not exist, and Codex
prints the prompt it would send. The same check runs again inside every run,
and a breach stops the lane.

The exception exists because a refreshed login has to be saved. It means that an
agent could also damage or delete those files. The keychain folder was not
narrowed further, because a refresh inside a narrower rule could not be tested
without touching the real login.

What stays open: the agent has the internet, as it would for a person, and
nothing limits what it sends. It can read the login its own CLI uses, the
system and installed programs (`/System`, `/usr`, `/bin`, `/Library`,
`/Applications`, `/etc`, most of `/private/var`, `/opt/homebrew`), and it can
connect to services that listen on this machine. It can list running programs
with their arguments, which name the run's root but no arm. The clipboard,
`/Users`, `/Volumes`, shared temporary folders, logs and Homebrew service data
are closed to it.
The `none` arm still has the skills that come built into the CLI, as do the
other two. Codex runs with its own sandbox off, because it cannot start inside
this one, and with image generation, apps, plugins, memory and browser control
turned off.

A real run needs macOS. Linux can run the fake executor only, and Windows cannot run either.

## Cost

Only the logged-in `claude` and `codex` subscriptions are used. The lane
refuses to start when a variable such as `ANTHROPIC_API_KEY` or
`OPENAI_API_KEY` would make the CLI bill per use, and when a Codex model is
used while `~/.codex/auth.json` is not a ChatGPT login or holds an API key. A
Claude session, the judge's too, that reports an API key is stopped or thrown
away. The lane calls no media service.

Every run has a time and a token limit. The limits stop a runaway run. They
were chosen, not measured. When a run reaches a limit, whatever it left behind
is still judged. When the subscription's own limit is reached, the lane stops,
throws that attempt away and does it again on the next `run`; the attempt stays
in the record. A lost connection or a provider fault is handled the same way,
also when the time limit passes while it lasts. A fault or limit that the CLI
gets over by itself changes nothing. After five attempts that ended in a
provider fault, a run is set aside as `blocked` and the lane goes on with the
others. A blocked run is never a loss; it keeps the decision `incomplete` until
`run --retry-blocked` gets it done. A request that grew too long for the model
is the agent's own doing and is judged as it stands.

## Running it

```sh
python3 benchmarks/visual-ab/v1/bench.py validate

python3 benchmarks/visual-ab/v1/bench.py plan --root /private/tmp/vw1 \
  --new "$PWD" --strong claude:MODEL --cheap codex:MODEL \
  --browser "$HEADLESS_SHELL" --node-modules "$NODE_MODULES" \
  --checker-python "uv run --offline --with playwright python"
python3 benchmarks/visual-ab/v1/bench.py isolation --root /private/tmp/vw1
python3 benchmarks/visual-ab/v1/bench.py run --root /private/tmp/vw1
python3 benchmarks/visual-ab/v1/bench.py collect --root /private/tmp/vw1
python3 benchmarks/visual-ab/v1/bench.py judge --root /private/tmp/vw1 --judge claude:MODEL
python3 benchmarks/visual-ab/v1/bench.py owner-page --root /private/tmp/vw1
python3 benchmarks/visual-ab/v1/bench.py import-choices --root /private/tmp/vw1 film-choices.json
python3 benchmarks/visual-ab/v1/bench.py mark --root /private/tmp/vw1
python3 benchmarks/visual-ab/v1/bench.py mark --root /private/tmp/vw1 1f0c9a3e=real 7bd2e410=fine
python3 benchmarks/visual-ab/v1/bench.py report --root /private/tmp/vw1
```

`plan` fixes everything: arms, inputs, a copy of the checkers, tool versions,
order. It calls no model. Every other command can be repeated and only does
what is missing. `run` works through one run at a time unless `--concurrency`
says otherwise. Exit code 3 means it stopped before the end and can go on.

`--root` must have a plain name outside your home, because the agent sees it as
its working path.

`--browser` must be a `chrome-headless-shell`, which Playwright keeps in a
folder named `chromium_headless_shell-*`. Full Chromium lays a 390 px page out
at 500 px, so `plan` refuses any browser that does not give a page the size it
was asked for. The phone picture is a 390 px wide window, not an emulated
phone; `phone_check.py` emulates one.

`--checker-python` is the command that starts a Python with Playwright, which
the page checkers need. It may be several words. The one above installs nothing:
`uv` takes Playwright from its cache, or fails. The checkers use the `--browser`
given to `plan`. A real plan is refused when the command cannot import
Playwright.

## Checks

`checkers.json` is the list. Each entry names a script of this repository, its
arguments, and rules that turn its JSON into findings. A new checker is a new
entry. A checker that did not run, or whose report lacks a field, counts as not
measured and never as clean.

A checker's finding is `critical` only when it is a measured fact, which today
is a film that is black from start to end. Overflow, clipped text and the like
come from heuristics that can be wrong, so they are `suspect`. A suspect decides
nothing by itself, in any arm. It has to be confirmed or dismissed:

- `judge` shows the model each suspect on a screen, twice. Two equal answers
  settle it. Two different ones, or "cannot tell", leave it to the owner.
- `mark` without a REF lists what is still open, with the crop, or the film and
  the time to look at. `mark REF=real` confirms and `mark REF=fine` dismisses.
  Suspects in films always wait for the owner, whose word also goes before the
  judge's.

The list mixes all arms in random order. It and the pictures in `suspects/`
carry random names and no run id, arm or model. `report` lists the open suspects
the same way. Until the last one is marked it says only how many were confirmed
over all arms, and a confirmed one does not yet count, because either would tell
whose work the rest is. An overflow that several checkers measured in one result
is one suspect.

The checkers are scripts of the new skills, and an agent in the `new` arm can
run them on its own work before it hands it over. Fewer findings there do not
show better work. The report lists them per run and does not add them up per arm.

The lane itself checks what only the request can tell: the shape, length and
sound of a film (a sound track that peaks below -50 dB counts as missing), and how many lines a small edit changed. A page that stays one
colour, a film that cannot be decoded and an unchanged input are losses.

## Judging

- Each pair is shown twice with the sides swapped. Two different answers are a
  tie.
- Before anyone looks, films are copied without metadata and files get random
  names. A skill's name in a film's metadata or a page's hidden text is
  recorded. When the text of a page visibly names one, the pair is a tie,
  because nobody can judge it blind. A name drawn into a film or an image is not
  detected; note it on the owner's page if you see one.
- A run without a usable result loses, with its reason. When both sides have
  none, it is a tie. Nothing is dropped.
- A new result whose pair needed no choice is still looked at for critical
  defects: `judge` asks about such a screen alone, and `owner-page` shows such a
  film alone.
- Where the person supplied the facts, a judge also counts a stated fact that
  nobody supplied. Elsewhere only a contradiction counts.
- A model judges screens, and gives a provisional opinion on films from stills.
- The owner decides films. `owner-page` builds a local page that plays two films
  side by side and saves the choices to a file. The page holds no arm name, run
  id or key; the key stays in the run directory. `report` shows provisional
  results, so make the choices before reading it.

## Decision rule

`report` applies the rule from `manifest.json` as written: the new skills win at
least 12 of the 16 pairs against the current ones, and none of their 16 results
has a critical defect. A critical defect is an unusable result, a wrong shape,
missing sound, a black film, a confirmed suspect, or a defect that both judge
passes saw or the owner marked. A tie is not a win. The outcome is `incomplete`
while a choice, a run or a check is missing, while a suspect in any arm is
neither confirmed nor dismissed, or while a usable new result has not been
looked at (by the model for screens, by the owner for films). One critical
defect makes it `not_met` at once, because nothing still missing can take it
back. Only a confirmed suspect waits until all suspects are marked.

With one result per arm, task and model, a difference on one task is not an
effect. `--repeats` adds more; the rule reads the first repeat only, so it
cannot be reached by adding runs.

`report.md` also shows each run's findings, tokens, time, exit reasons, how many
runs opened a skill at all, and how alike one arm's results for different
requests are.

## Tests

```sh
PYTHONPATH=tests uv run python -m unittest tests/test_visual_ab_benchmark.py
```

They use a fake executor and call no model. One test runs the real page checkers
and is skipped without Playwright; add `--offline --with playwright` to `uv run`
to include it.
