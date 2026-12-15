# Local and Open-Weight Models with OMH

OMH makes Hermes Agent work reliably with local inference servers (Ollama,
`llama.cpp`, LM Studio, vLLM, SGLang, MLX/oMLX) and low-cost open-weight model
endpoints without patching Hermes core.

This guide summarizes the runtime protections OMH enables automatically on local
sessions, the serving flags each open-weight family requires, and the measured
results behind our tier recommendations.

## What OMH Changes Automatically on Local Sessions

When your active Hermes session targets a local provider (`ollama`, `llamacpp`,
`lmstudio`, `vllm`, `sglang`, `mlx`), a loopback/LAN/Tailscale `base_url`, or a
local model spelling (`name:tag`, `-gguf`, `-mlx`, `-q4_K_M`, etc.), OMH
activates its local posture automatically (override with `OMH_LOCAL_PROFILE=on|off`
or `plugins.entries.omh.settings.local_profile`):

1. **Lean tool surface (`local-lean`):** exposes 5 core OMH tools (`omh_todo`,
   `omh_status`, `omh_memory`, `omh_recommend`, `omh_delegate_route`) instead of
   the full eager schema list, protecting small context windows and KV prefill
   latency.
2. **Wire-safety and tool-call repair middleware (`local_middleware.py`):**
   - Strips unsupported `reasoning_effort` on non-thinking models (e.g., Gemma
     2/3, Codestral, Devstral, Qwen3-Coder, Nemotron-3-Nano) while keeping
     reasoning enabled on thinking local models (Qwen4-35B-A3B, Gemma 4,
     gpt-oss, Nemotron-3-Super, DeepSeek V4.1, GLM 5.3, MiniMax M3.1).
   - Clamps out-of-ladder efforts (e.g., `gpt-oss` `xhigh -> high`,
     `nemotron-3-super` `high -> medium`).
   - Recovers leaked text tool calls outside `<think>` / `<|thought|>` spans:
     `<tool_call>`, Gemma 4 `<|tool_call>call:name{...}<tool_call|>`, Qwen XML
     `<function=name><parameter=k>v</parameter></function>`, `<invoke>`, fenced
     JSON, and Harmony/gpt-oss bare JSON `{"calls": [...]}` wrappers.
   - Normalizes common open-weight argument aliases (`file_path`/`directory` ->
     `path`, `old_str`/`oldText` -> `old_string`, `new_str`/`newText` ->
     `new_string`, `query` -> `pattern`, `cmd` -> `command`), unwraps stray
     markdown quotes on paths, and defaults empty `search_files(target="files",
     pattern="")` to `"*"`.
3. **Single-slot KV protection:** defers background memory flush LLM calls and
   caps concurrent local delegation slots so single-GPU servers do not thrash
   their KV cache.
4. **Semantic LSP refactoring (`omh-lsp`):** enables Pyright / language-server
   symbol rename and reference lookup, which produced the largest measured lift
   on weaker local coders (`qwen3-coder-30b`: 1/3 -> 3/3) and cut cost/latency
   by 41% on `gemma-4-26b-a4b-it`.

## Quick Setup (Operator / Local Presets)

Pick one of two operating modes:

- **100% Local (`local-only`, $0 API cost):**

```bash
omh model-chains preset local-only --local-model qwen4:35b-a3b
```

- **Architect / Editor Split (`hybrid-saver`, frontier planner + local worker):**
  Keeps heavy architecture/review lanes on a cloud frontier model while routing
  scoped implementation, search, and quick lanes to your local model.

```bash
omh model-chains preset hybrid-saver --local-model qwen4:35b-a3b --cloud-model claude-opus-5-5
```

Enable semantic LSP tools in your Hermes profile `config.yaml`:

```yaml
plugins:
  entries:
    omh:
      settings:
        lsp_tools: true
```

## Measured Local Model Tiers (2026-12-14, Nous Portal)

Claim boundary: numbers below were measured on 2026-12-14 against Nous Portal
endpoints using OMH's pinned `benchmarks/live-model-tools/v1` (348 runs) and
`benchmarks/product-ab/v1` (30 runs, 5 `linked_issue` PRs). Quantized local
GGUF/MLX builds may differ slightly from hosted BF16/FP8 weights.

### Tier 1 — 24–32 GB Consumer Local (MacBook / Single GPU)

| Model | Active / Total | Measured Result | Recommended OMH Role |
| --- | --- | --- | --- |
| `qwen4-35b-a3b` | 3B / 35B MoE | 17/18 (94.4%) baseline / 13/18 (72.2%) prior override -> **18/18 (100%)** with updated calibration (−14% tokens); 9/9 at `low` (−24% wall clock) | Primary local daily driver (`low` for routine edits, `high` for complex work) |
| `gemma-4-31b-it` | 31B Dense | 8/12 baseline -> **12/12 (100%)** with `gemma4` profile + calibration (−26% tokens, −27% cost); fastest completion on `product-ab` | Primary dense local model when 24–32 GB VRAM is available |
| `gemma-4-26b-a4b-it` | 4B / 26B MoE | 7/12 baseline -> **12/12 (100%)** with `gemma4` profile + calibration (−26% cost); `omh-lsp` cut `lsp-ab` cost −41% and wall clock −41% | Fast MoE local alternative with `omh-lsp` enabled |
| `gpt-oss-20b` | 3.6B / 21B MoE | 3/6 baseline -> **10/12 (83%)** with `local_middleware` + calibration (−57% tokens, −68% wall clock); `omh-lsp` 1/3 -> 2/2 | Lightweight Harmony option (requires OMH local middleware + calibration) |
| `nemotron-3-nano-30b-a3b` | 3B / 30B MoE | 6/9 baseline, 25.8s median wall clock | Fast non-effort local search/edit lane |

### Tier 2 — 64–128 GB Workstation (Mac Studio / Dual GPU)

| Model | Active / Total | Measured Result | Recommended OMH Role |
| --- | --- | --- | --- |
| `nemotron-3-super-120b-a12b` | 12B / 120B MoE | 7/9 baseline at `effort=medium` (caps at `medium`, never send `high`) | Fast workstation coding lane |
| `gpt-oss-120b` | 5.1B / 117B MoE | 4/6 baseline -> **11/12 (92%)** with calibration + middleware (median tokens −29%: 150K -> 106K) | Harmony workstation lane |

### Tier 3 — Open-Weight Server / Low-Cost Fanout Subagents

| Model | Active / Total | Measured Result | Recommended OMH Role |
| --- | --- | --- | --- |
| `minimax-m3.1-flash` | 23B / 428B MoE | 9/9 (100%) baseline, 18.8–24.5s median (fastest); `omh` passed `PR-912` on `product-ab` | Fastest high-accuracy open-weight fanout worker |
| `deepseek-v4.1-flash` | MoE | 8/9 baseline | Low-cost general coding lane |
| `xiaomi/mimo-v2.6-flash` | 15B / 309B MoE | 8/9 baseline, 63.5K median tokens | Low-token open-weight worker |
| `glm-5.3-flash` | 18B / 320B MoE | 8/12 (66.7%) baseline -> **11/12 (91.7%)** with updated calibration (`invalid_final_json` 3 -> 0, 49.7K median tokens) | Ultra-lean token budget lane |

## Verified Serving Recipes (vLLM / llama.cpp / Ollama)

| Family / Model | Min Ctx | vLLM Tool / Reasoning Parser | Effort Ladder | Key Sampling Rule |
| --- | --- | --- | --- | --- |
| `qwen4-35b-a3b` | 32K+ | `qwen4` / `qwen4` | `off`, `low`, `high`, `xhigh` | Never use greedy `temp=0` in thinking mode (`temp=0.6, top_p=0.95, top_k=20`) |
| `gemma-4-26b/31b-it` | 32K+ | `gemma4` / `gemma4` | `low`, `medium`, `high` | Keep thinking enabled (`gemma4` profile); stripping it broke `E-SCALE` (2/2 -> 0/2) |
| `gpt-oss-20b/120b` | 32K+ | `openai` / `openai_gptoss` | `low`, `medium`, `high` | Keep `local_middleware=on` to unpack leaked `{"calls": [...]}` and enforce sync tests |
| `nemotron-3-super` | 32K+ | `hermes` / `deepseek_r1` | `none`, `low`, `medium` | Clamp `high` -> `medium` |
| `nemotron-3-nano` | 32K+ | `hermes` / `deepseek_r1` | omit (`supports_reasoning_effort=False`) | `temp=0.6, top_p=0.95` |
| `minimax-m3.1-flash` | 32K+ | `minimax_m2` / `deepseek_r1` | `low`..`max` | Interleaved thinking (`temp=1.0, top_p=0.95`) |
| `glm-5.3-flash` | 32K+ | `glm45` / `glm45` | `low`, `high`, `max` | Preserve thinking (`clear_thinking: false`) |

For full per-family calibration text and benchmark methodology, see
[Per-model calibration map](../MODEL_OPTI.md).
