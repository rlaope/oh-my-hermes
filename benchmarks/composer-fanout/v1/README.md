# Claude fanout composition replay

For benchmark operators working on #1836. Both arms ask Claude to compose an
OMH fanout split for the same work. The only prompt difference is the exact
text from `composition_calibration_for_model(model)` in `shipped`. The
`empty` arm leaves that slot blank. No worker receives a prompt.

From the checkout root with OMH installed in the virtual environment, run
the synthetic controls or inspect the paired export.

```sh
bench=benchmarks/composer-fanout/v1/bench.py
model=claude-opus-5-5
.venv/bin/python -B "$bench" demo --model "$model"
.venv/bin/python -B "$bench" export --model "$model"
.venv/bin/python -B "$bench" export --model "$model" | .venv/bin/python -B "$bench" replay --model "$model"
```

All commands write UTF-8 JSON to stdout. Replay reads UTF-8 JSON from stdin
regardless of the terminal encoding or `PYTHONIOENCODING`. Save both
`prompts.json` and `answers.json` as UTF-8.

The demo uses a matching split, duplicate unit IDs, a split for the wrong
task and an absent answer, in that order. These are synthetic parser checks.
The last command checks the unanswered export. Every row should be missing.

## Replay operator outputs

1. Set `model` to the exact Claude composer ID and save the export with
   `.venv/bin/python -B "$bench" export --model "$model" > prompts.json`.
2. For each row, use only its decoded `prompt` as input in a fresh context.
   Keep the model and settings fixed across arms. Collection is external.
   Keep all rows and fields intact. Add `answer` to each row as a JSON
   **string** containing the complete raw reply, including any fences or
   prose. Use a JSON encoder and save the array as `answers.json`. Leave
   unavailable replies absent or null.
3. Run `.venv/bin/python -B "$bench" replay --model "$model" < answers.json`.
   Replay regenerates the export and rejects changed, extra, missing or
   repeated rows. Row order is free. SHA-256 covers the UTF-8 prompt.
   It detects drift but cannot authenticate who produced an answer.

Compare statuses by task across arms. A successful replay means the batch
was readable. Each row has its own verdict.

- `missing` means the answer was absent, null or blank.
- `invalid` means the raw reply failed the requested JSON array format or
  OMH fanout validation. Each unit must contain only `unit_id`, `file_scope`
  and `depends_on`. Lists must contain distinct nonblank strings.
- `scope` means a structurally valid split missed the exact ID-to-file
  mapping or added a dependency. Each importer owns its source and test.
  Each UI control owns its implementation and spec.
- `pass` requires all independent units and their exact scopes in any order.

The scorer uses the CLI fanout reader on in-memory stdin, unit normalization,
validation, overlap detection, merge ordering and the spawn-plan gate. It
does no dispatch, file inspection of proposed paths or command execution.
This small corpus measures split structure and scope only. It provides no
evidence of implementation quality, worker success or live model performance.
