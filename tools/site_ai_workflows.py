"""Editorial examples for the AI guides. Skill IDs resolve against the public catalog."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Question:
    anchor: str
    label: str
    title: str
    answer: str
    prompt: str
    skills: tuple[str, ...]
    guide: tuple[str, str]


@dataclass(frozen=True)
class Workflow:
    slug: str
    title: str
    description: str
    introduction: str
    questions: tuple[Question, ...]


AGENTS = Workflow(
    "ai-agents",
    "Multi-agent workflows in Hermes Agent",
    "Use OMH to choose Gemini or GPT by task, coordinate parallel agents, manage context and memory, and compare coding agents on the same bug fix.",
    "Open the OMH Native TUI with `omh` after setup. Suppose you need to fix a checkout bug. "
    "One agent can reproduce it while another reads the payment tests. The patch needs both findings, "
    "and the review needs the patch. Here is how to give Hermes that job and check the result.",
    (
        Question(
            "model-routing", "Gemini and GPT",
            "Can I use Gemini and GPT for different tasks in Hermes Agent?",
            "Yes, when both models are available through your configured providers. Oh My Hermes (OMH) "
            "lets you order model choices by task category. Signing in to ChatGPT or the Gemini app alone "
            "doesn’t establish which models Hermes can use. Confirm the active models first, then review "
            "which one leads each category and which alternatives remain. Hermes manages provider access. "
            "Check the run record to see which model actually handled a step.",
            "I have Gemini and GPT available. Show the proposed model chains for quick lookups and deep "
            "code review. Flag any missing options and wait for me to approve changes.",
            ("omh-model-setup", "omh-provider-profile-posture"),
            ("/docs/model-routing/#categories", "Current model chains and reasoning settings"),
        ),
        Question(
            "parallel-agents", "Agents, DAG or Persistent",
            "When should I use Agents, DAG or Persistent?",
            "Use Agents to direct independent workers yourself. Use a directed acyclic graph (DAG) "
            "when a step must wait for earlier results. For the checkout bug, the two investigations "
            "can start together. Give one owner the patch so two workers never edit the same code. "
            "Choose Persistent when you need one objective to survive multiple attempts and a fresh check.",
            "/dag Reproduce the duplicate charge in a local fixture and inspect retry tests in parallel. "
            "Use both findings to prepare one fix, then have a separate reviewer check the regression test.",
            ("omh-agent-board", "omh-plan", "omh-verification-gate"),
            ("/docs/dag-ulw/", "How Hermes runs dependent steps"),
        ),
        Question(
            "context-engineering", "Context and memory",
            "How do I manage context and memory across coding sessions?",
            "Keep the failing test, exact reproduction command, code revision and open decision in the "
            "working summary. Leave long logs in files and link to them. OMH can prepare a durable memory "
            "candidate for a reviewed decision, such as which service owns retry handling. Recheck the "
            "current code and test result when work resumes.",
            "Plan a context budget for this fix. Keep a pointer to the failing trace, propose a summary "
            "checkpoint and show me which decision deserves project memory before saving it.",
            ("omh-context-budget-review", "omh-memory-new", "omh-decision-recall"),
            ("/docs/memory/", "Reviewing and recalling project memory"),
        ),
        Question(
            "agent-evals", "Coding agent evaluation",
            "How do I compare AI coding agents such as Codex, Claude Code and Hermes?",
            "Give each coding owner the same starting revision, fixture, allowed tools, time limit and "
            "acceptance tests in separate workspaces. Score the outcome and the steps taken separately. "
            "A patch can pass a test while skipping a required review. Record missing time or cost data "
            "as unknown. A comparison plan alone cannot establish a winner.",
            "Design a paired agent evaluation for the checkout bug. Require one charge after a retry "
            "and two charges for two distinct orders. List the evidence needed from each run.",
            ("omh-agent-evaluation", "omh-executor-runtime-readiness", "omh-code-review"),
            ("/docs/executor-handoff/", "Choosing a coding owner and collecting evidence"),
        ),
        Question(
            "agent-observability", "Debugging and costs",
            "Why is my AI agent repeating tools and spending more tokens?",
            "Find the first repeated call in the trace. Compare its inputs and result with the previous "
            "call. An unchanged test failure calls for a different next step, while a missing file calls "
            "for checking the workspace. Compare tool timings with the session usage Hermes recorded. "
            "Only the provider’s records can settle what you were billed.",
            "Inspect this checkout trace without retrying. Find the first loop, separate tool wait time "
            "from model usage and suggest one recovery step. Mark gaps in the trace.",
            ("omh-agent-debug", "omh-agent-ops-review", "omh-run-efficiency"),
            ("/faq/#model-usage", "Why extra models can appear in usage reports"),
        ),
        Question(
            "false-success", "False positives in CI",
            "Why did a coding agent report success when checkout still fails?",
            "Check which revision and test the agent ran. Reproduce the duplicate charge on the original "
            "revision and run the same test on the patch. If both runs pass, trace the simulated timeout "
            "through the payment adapter. A fallback that returns an empty result could hide the failure "
            "from both the test and the agent.",
            "Compare these two CI logs with the retry test. Show where it checks the number of charges, "
            "identify any skipped assertions and propose a test that fails on the original revision.",
            ("omh-app-debugging", "omh-failure-signal-audit", "omh-build-failure-triage"),
            ("/faq/#check-results", "Checking the evidence behind a result"),
        ),
        Question(
            "rollout", "Review and rollout",
            "How do I review and roll out a fix written by an AI agent?",
            "Ask the reviewer to check the exact commit that passed CI. In the pull request, identify "
            "the retry cases tested and any live payment behavior still untested. Plan a limited rollout "
            "with a named owner. Watch duplicate charges alongside failed orders so a drop in successful "
            "payments cannot masquerade as a fix.",
            "Draft the checkout PR from these test results. Propose a rollout with a stop rule for "
            "duplicate charges and a rollback owner. Leave deployment for a separate approval.",
            ("omh-commit-pr-authoring", "omh-production-audit", "omh-deploy-and-monitor"),
            ("/use-cases/coding/", "From coding handoff to verification"),
        ),
        Question(
            "skill-updates", "Keeping skills current",
            "How do I check whether my Hermes Agent skills are up to date?",
            "Compare your installed OMH version and profile with the published release for your channel. "
            "A skill change on the main branch can precede a release. Run `omh update` to refresh managed "
            "skills, finish active work and reopen the terminal. Run `omh doctor` in the same profile, "
            "then try the original task to confirm the behavior you need.",
            "Check whether the latest released code review instructions are available in this profile. "
            "Show the source revision and local evidence, and tell me what still needs a restart.",
            ("omh-docs", "omh-doctor", "omh-skill-health"),
            ("/faq/#update-stale", "Why a running session can keep older behavior"),
        ),
    ),
)

APPS = Workflow(
    "llm-apps",
    "Building and evaluating RAG apps with Hermes Agent",
    "Plan a retrieval-augmented generation (RAG) feature with OMH skills for source grounding, structured outputs, prompt evaluation, MCP tools and skill compatibility.",
    "Ask Hermes to prepare a build handoff for a support assistant that answers from a returns policy. "
    "Oh My Hermes (OMH) helps define what the app must retrieve, what it may say and how to test a "
    "change. The selected coding owner implements the feature. Keep the examples below as acceptance cases.",
    (
        Question(
            "retrieval", "Retrieval and citations",
            "How do I diagnose a wrong answer in a RAG pipeline?",
            "For retrieval-augmented generation (RAG), test whether the right passage reached the model "
            "before grading the answer. If a returns assistant quotes an expired policy, record the document "
            "version and passage ID. A missing current passage points to retrieval. A current passage paired "
            "with an old deadline points to generation or citation handling.",
            "Prepare a RAG test set with a current policy, an expired copy and a question neither answers. "
            "Require the exact passage for supported answers and an explicit unknown for the last case.",
            ("omh-llm-app-dev", "omh-long-document-reading"),
            ("/use-cases/research/", "Checking claims against source material"),
        ),
        Question(
            "structured-outputs", "Structured outputs",
            "How can I keep LLM responses usable by application code?",
            "Define the response schema before writing the prompt. For a returns workflow, require a "
            "decision, a list of passage IDs and a reason. Validate each response and check that cited "
            "IDs came from the retrieved set. Treat a response cut off at its token limit separately "
            "from a complete response with an invalid field.",
            "Draft a JSON schema for eligible, ineligible and unknown returns. Give me a validator test "
            "for an invented citation and a separate test for truncated output.",
            ("omh-llm-app-dev", "omh-backend"),
            ("/docs/executor-handoff/", "Passing a schema and acceptance tests to the coding owner"),
        ),
        Question(
            "prompt-evals", "Prompt and model evals",
            "Will a new prompt or model improve my LLM app?",
            "Version the prompt and pin the exact model ID. Run the baseline and candidate on the same "
            "held-out questions with the same retrieved passages. Change one variable at a time. Compare "
            "schema validity, correct decisions, citations and appropriate abstentions separately. A faster "
            "answer with a fabricated deadline still fails the policy check.",
            "Prepare an evaluation for a prompt change. Include an exception to the returns policy. "
            "Show regressions case by case and leave latency and cost blank until measured.",
            ("omh-llm-app-dev", "omh-verification-gate"),
            ("/use-cases/ai-agents/#agent-evals", "How evaluating a coding agent differs"),
        ),
        Question(
            "mcp-and-skills", "MCP and Agent Skills",
            "Do I need an MCP server, an Agent Skill or both?",
            "An Agent Skill gives the agent instructions for a repeatable task. A Model Context Protocol "
            "(MCP) server can expose tools and data to the host. A skill can describe how to check a return "
            "against an uploaded policy. Looking up a live order also needs an authorized data source. "
            "Check the minimum read access needed and keep issuing a refund as a separate decision.",
            "Inventory the tools for a read-only order lookup. Explain which steps can use the supplied "
            "policy, which need a connector and where a human must approve an action.",
            ("omh-toolbelt-readiness", "omh-external-connector-readiness", "omh-spend-gate"),
            ("/docs/skill-router/", "How Hermes selects a skill"),
        ),
        Question(
            "skill-compatibility", "Skill compatibility",
            "Will the same SKILL.md load in Hermes, Claude Code and Codex?",
            "It depends on the install path and each host’s discovery rules. Skill authors can run "
            "`omh skill-eval ./my-skills/returns` for an offline check. Include the intended installation "
            "root if the folder is outside the host’s normal location. Fix skipped skills before degraded "
            "ones, then try the policy question on each host to check actual behavior.",
            "Check my returns skill for Hermes, Claude Code and Codex. Report which hosts may skip it, "
            "where its description may be cut off and what still needs a live test.",
            ("omh-skill-eval", "omh-skill-health"),
            ("/docs/skills/", "Browse skill instructions and example requests"),
        ),
        Question(
            "multimodal-inputs", "Receipts and screenshots",
            "How should a multimodal support assistant handle an unreadable receipt?",
            "Keep the original image and the extracted fields distinct. If the purchase date is blurry, "
            "mark it unknown and ask for the missing detail before applying the return window. Check "
            "what information may leave the team before sharing a screenshot with a model provider. "
            "Verify any redaction on the actual file that would be sent.",
            "Review this sample receipt for a return. List readable fields, flag uncertain digits and "
            "draft a follow-up question. Keep the image local and do not send a reply.",
            ("omh-media-input", "omh-data-share-review", "omh-support-operations"),
            ("/faq/#safe-report", "Choosing what to share in a report"),
        ),
        Question(
            "accessible-citations", "Accessible citations",
            "How do I test an AI answer with long citations on mobile?",
            "Render the reply with a long translated policy title and several source links. Check that "
            "the return deadline and its exception stay together when the text wraps. Follow each link "
            "by keyboard and check the destination. A screenshot can show clipping, while a screen reader "
            "test can tell you whether two links sound identical.",
            "Prepare a mobile review of this answer in English and Korean. Verify the translated exception, "
            "capture the narrow layout and list keyboard and screen reader checks that still need a run.",
            ("omh-localization-review", "omh-visual-qa", "omh-accessibility-audit"),
            ("/docs/design-orchestration/#evidence-title", "Evidence for a rendered design"),
        ),
    ),
)

LOCAL = Workflow(
    "local-llms",
    "Local LLMs, fine-tuning and inference with Hermes Agent",
    "Use OMH to check Ollama or vLLM, choose between RAG and LoRA, test quantization, benchmark inference latency and assess new model releases.",
    "Suppose your team wants to run a support classifier on one GPU. Start with a small, repeatable "
    "test on the unchanged model. The Oh My Hermes (OMH) skills below help you separate problems with "
    "model access, answer quality, memory use and serving speed before you spend time training.",
    (
        Question(
            "local-setup", "Ollama and vLLM",
            "How do I connect Hermes Agent to a local LLM?",
            "Start your inference server, such as Ollama, llama.cpp, LM Studio or vLLM. "
            "Run `omh local-setup` to check local endpoints and preview settings without writing them. "
            "Confirm the model and context size before applying a preset. Test a short request in Hermes. "
            "For work that must stay on the machine, also check external tools and cloud fallbacks.",
            "Review my local model setup for support classification. Show the local-only and hybrid "
            "options, identify any external tools and wait before applying a change.",
            ("omh-model-setup", "omh-toolbelt-readiness"),
            ("/docs/local-models/#setup", "Local runtime checks and presets"),
        ),
        Question(
            "fine-tuning", "RAG, prompts or LoRA",
            "Should I change the prompt, use RAG or fine-tune with LoRA?",
            "Try clearer label definitions first. Use retrieval when the answer depends on changing "
            "facts, such as a new return window. Consider a low-rank adaptation (LoRA) fine-tune if "
            "the model still confuses stable categories despite good examples. Compare with the untuned "
            "baseline on tickets that were kept out of training.",
            "Separate support errors caused by missing policy facts from wrong labels. Design a "
            "prompt baseline and a held-out test before recommending any training.",
            ("omh-model-finetuning", "omh-llm-app-dev", "omh-data-analysis"),
            ("/use-cases/llm-apps/#retrieval", "Testing retrieval first"),
        ),
        Question(
            "quantization", "Quantization",
            "How do I tell whether a smaller model still works?",
            "Choose a quantization format your serving engine and hardware support. Reserve memory for "
            "the context and concurrent requests as well as weights. Calibrate with representative inputs "
            "and test separately on held-out tickets. Inspect rare escalations even if average accuracy "
            "looks unchanged.",
            "Plan a quantization trial for a single 16 GB GPU. Compare memory use and missed escalations "
            "against the original classifier. Define a rollback rule before testing.",
            ("omh-model-compression", "omh-inference-serving"),
            ("/docs/local-models/#recipes", "Hardware and memory examples"),
        ),
        Question(
            "inference", "Serving benchmarks",
            "Which inference measurements matter for a local LLM?",
            "Time to first token (TTFT) tells you how long a user waits for a response to start. "
            "Time per output token (TPOT) describes the stream after that. For a short classifier, "
            "measure complete requests that meet the latency target per second, also called goodput. "
            "Keep prompt lengths, concurrency and hardware fixed when comparing configurations.",
            "Prepare a serving benchmark with and without prefix caching. Include repeated policy "
            "text and unique tickets. Record failures alongside latency and goodput.",
            ("omh-inference-serving", "omh-repro-audit"),
            ("/docs/local-models/#measured", "What OMH measured on open-weight models"),
        ),
        Question(
            "model-releases", "New model releases",
            "How can I track AI model releases and decide when to switch?",
            "Start with release notes and model cards. Record which provider, model ID, context limit "
            "and tool support changed, then check the intended runtime. Keep a dated source for each "
            "claim. Replay the baseline tasks on any candidate before proposing a change to the model "
            "chain. A release announcement alone tells you nothing about your classifier’s error rate.",
            "Plan a weekly review of model releases for our support workflow. Separate vendor claims "
            "from reproduced results and draft a checklist for testing the most relevant change.",
            ("omh-research-department", "omh-source-finder", "omh-model-optimization"),
            ("/docs/model-routing/#missing", "How OMH handles unavailable models"),
        ),
        Question(
            "research-updates", "Checking AI research",
            "How do I verify AI news about a faster open-weight model?",
            "Trace the headline to the paper, model card and current runtime documentation. Record "
            "publication and retrieval dates separately. Compare the paper’s hardware, batch size, "
            "precision and output length with your workload. If the paper reports throughput on many "
            "GPUs, leave the latency of a single ticket on your GPU open until you measure it.",
            "Check this speed claim against the latest paper revision and the serving engine’s release "
            "notes. Cite the benchmark table and identify what I need to reproduce on one GPU.",
            ("omh-web-research", "omh-paper-learning", "omh-repro-audit"),
            ("/docs/local-models/#boundary", "Interpreting results from a specific benchmark"),
        ),
        Question(
            "model-decision-report", "Weekly model report",
            "How do I turn weekly AI updates into a model adoption decision?",
            "Start the report with what changed since the previous review. For each candidate, pair the "
            "dated announcement with a result on your own tickets or mark the test pending. Recommend "
            "keeping the current model, testing a candidate or rolling it out. Include the evaluation "
            "files and check that the report links to the exact runs behind its recommendation.",
            "Draft a one-page model decision for this week using the supplied release notes and test "
            "results. List missing comparisons, check the attachments and leave the report unpublished.",
            ("omh-decide", "omh-report-package", "omh-deliverable-package"),
            ("/use-cases/company-ops/", "Decision briefs and operating reviews"),
        ),
    ),
)

WORKFLOWS = (AGENTS, APPS, LOCAL)
