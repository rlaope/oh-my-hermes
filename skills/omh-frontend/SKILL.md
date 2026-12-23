---
name: "omh-frontend"
description: "[omh] Building or polishing a web or terminal UI: prepare design-system-driven web and terminal (TUI) UI creation, redesign, polish, accessibility, performance, and visual QA handoffs. Use when the user says: frontend, front-end, front end, frontend skill, in the frontend, on the frontend, to the frontend, web ui."
license: MIT
author: "oh-my-hermes maintainers"
metadata:
  hermes:
    tags: [workflow, oh-my-hermes, materials]
    category: materials
    phase: frontend-design
    role: operator
    quality_tier: frontend-design-gated
    related_skills: [omh-visual-qa, omh-decision-prototype, omh-materials-package, omh-deliverable-package, omh-image-cards, claude-design, popular-web-designs]
    fallback_for_tools: [skill_view]
---

# Frontend

Required: target app, page, route, or component, audience and primary user task, existing design system or missing-system gap, style references or quality bar, initial generation mode or redesign mode, DESIGN.md or design-system source of truth when available, framework/stack when known, routes, states, breakpoints, and locale/CJK risks, browser-support target (default: Baseline Widely available, in every core browser for 30+ months), accessibility and performance constraints, observed browser evidence for completion claims. Output: frontend_design_brief/v1, frontend_initial_generation_contract/v1 when greenfield, design_system_contract/v1, design_reference_selection/v1, reference_packet/v1 when supplied, frontend_route_state_matrix/v1, frontend_component_state_inventory/v1, frontend_implementation_handoff/v1, accessibility_performance_expectations/v1, visual_qa_required/v1, observed_browser_evidence/v1 when observed.

Choose layout by task and test a real state change across the wrap breakpoint. Optional studies: `references/design-study.md`. For interaction checks use `references/interaction-engineering.md`.

**Do Not Use When:** The user wants a standalone one-off HTML artifact or a page styled after a well-known public design system with no repo design-system contract or visual-QA handoff; load Hermes' bundled `claude-design` or `popular-web-designs` skill instead of this one.

## Why This Exists

`frontend` gives OMH a first-class web UI creation and polishing workflow so Hermes can prepare high-quality layout, design-system, accessibility, performance, and visual-QA handoffs without becoming the hidden coding or browser runtime.

Contract: `references/full-contract.md` (examples, sibling boundaries, full artifact details).

## Workflow Lane

- Current lane: **Materials and visual summaries** - web, accessibility, visual QA, files, and packages.
- If intent belongs to another lane, hand back to `omh-routing` or name the adjacent workflow.
- Shared product, routing, compatibility, and evidence rules: `skill_view(name='omh-routing', file_path='references/skill-common-rail.md')`.

## When to Use

Use when Hermes should shape or improve a web/frontend or terminal (TUI) surface before implementation: layout, design system, responsive states, accessibility, performance, motion, and anti-generic visual quality.

    Strong routing signals: `frontend`, `front-end`, `front end`, `frontend skill`, `in the frontend`, `on the frontend`, `to the frontend`, `web ui`, `ui ux`, `ui/ux`, `landing page`, `web app layout`, `responsive layout`, `responsive design`, `design system`, `component polish`, `layout polish`, `visual polish`, `styling`, `animation`, `motion design`, `smooth scroll`, `smooth scrolling`, `scroll animation`, `scroll animations`, `parallax scroll`, `parallax hero`, `parallax effect`, `chart styling`, `chart theming`, `chart colors`, `dashboard charts`, `style the charts`, `theme the charts`, `tooltip`, `footer design`, `better footer`, `site footer`, `website footer`, `neobrutalism`, `neobrutalism style`, `neobrutalist`, `neo brutalism`, `neo-brutalism`, `logo marquee`, `marquee animation`, `scrolling marquee`, `split text animation`, `split-text animation`, `shadcn`, `component registry`, `three.js scene`, `threejs scene`, `webgl scene`, `voxel scene`, `voxel art scene`, `accessibility`, `wcag`, `lighthouse`, `core web vitals`, `make it beautiful`, `make it premium`, `make it less ai`, `make this page beautiful`, `make this page look better`, `polish this page`, `polish this UI`, `match this screenshot exactly`, `ai-looking ui`, `ai slop ui`, `slop ui`, `looks like ai slop`, `look like ai slop`, `feels like ai slop`, `screams ai slop`, `generic ui`, `broken layout`, `layout broken`, `frontend qa`, `frontend layout`, `tui design`, `terminal ui design`, `tui layout`, `figma frame`, `figma to code`, `figma design to code`, `implement this figma`, `build this figma`, `design-orchestration`, `design orchestration`, `design ownership`, `handle this product design`, `take on the design`, `beautiful website`, `frontend publishing`, `frontend pro max`, `premium design`, `high quality design`, `award winning`, `award-winning`, `award winning website`, `award-winning website`, `award winning design`, `make it award winning`, `フロントエンド`, `ランディングページ`, `レスポンシブ対応`, `デザインシステム`, `画面のUI実装`, `スムーススクロール`, `スクロールアニメーション`, `パララックス`, `チャートのスタイル`, `チャートスタイル`, `フッターデザイン`, `ネオブルータリズム`, `ロゴマーキー`, `デザインを任せる`, `デザイン全体を任せ`, `プロダクトデザインを任せ`, `프론트엔드`, `웹 ui`, `웹 화면`, `랜딩페이지`, `레이아웃`, `레이아웃 깨짐`, `깨짐`, `디자인 자연스럽게`, `자연스러운 디자인`, `화려하게`, `고급스럽게`, `부드러운 스크롤`, `스크롤 부드럽게`, `스크롤 애니메이션`, `패럴랙스`, `ai 티`, `ai틱`, `ai 틱`, `반응형`, `차트 스타일`, `차트 스타일링`, `차트 테마`, `푸터 디자인`, `네오브루탈리즘`, `로고 마키`, `마키 애니메이션`, `스플릿 텍스트`, `이 페이지 예쁘게 만들어줘`, `디자인 맡겨`, `디자인 전체 맡겨`, `웹사이트 디자인`, `프론트엔드 퍼블리싱`, `고퀄`, `더 뛰어나게`, `сделай лендинг`, `одностраничный лендинг`, `свёрстай страницу`, `сделай веб страницу`, `веб интерфейс`, `анимация на сайте`, `сделай сайт`, `анимацию при скролле`, `сделать веб страницу`, `лендинга`, `на лендинге`, `вёрстку сайта`, `сверстать страницу`, `сделай лэндинг`, `премиальный дизайн сайта`, `полировка дизайна`, `前端`, `落地页`, `响应式布局`, `设计系统`, `平滑滚动`, `滚动动画`, `视差滚动`, `图表样式`, `页脚设计`, `新粗野主义`, `跑马灯`, `设计交给你`, `整体设计交给你`, `产品设计交给你`, `bangun antarmuka UI frontend`, `bantu bikin landing page`, `rapikan tampilan frontend`, `buat halaman yang responsif`, `implementasikan desain UI`, `rancang antarmuka terminal`, `tambahkan animasi scroll`, `desain ulang tampilan dashboard`, `tangani desain produk ini secara menyeluruh`, `koordinasikan seluruh proses desain`, `bantu urus desain produk dari awal`, `siapkan arahan desain untuk tim eksekusi`, `susun handoff desain produk`, `tolong poles desain sampai siap dipublikasikan`, `tingkatkan kualitas desain sebelum publikasi`, `rapikan konten dan tata letak agar layak terbit`, `xây dựng giao diện frontend`, `giúp tạo landing page`, `cải thiện giao diện frontend`, `tạo trang có bố cục responsive`, `thực hiện thiết kế UI`, `thiết kế giao diện terminal`, `thêm hiệu ứng scroll`, `thiết kế lại giao diện dashboard`, `xử lý thiết kế sản phẩm này toàn diện`, `phối hợp toàn bộ quy trình thiết kế`, `giúp phụ trách thiết kế sản phẩm từ đầu`, `chuẩn bị chỉ đạo thiết kế cho đội thực thi`, `lập bàn giao thiết kế sản phẩm`, `nâng cao chất lượng thiết kế trước khi xuất bản`, `hãy tinh chỉnh thiết kế cho sẵn sàng xuất bản`, `chỉnh sửa nội dung và bố cục cho đạt mức xuất bản`

## Catalog Metadata

Category: `materials`
Phase: `frontend-design`
Hermes role: `operator`
Quality tier: `frontend-design-gated`
Reasoning demand: `standard`

Quality bar:

- Name the product goal, audience, target surfaces, routes, states, and visual quality bar.
- Aim for clear hierarchy, legible detail and a distinctive response to the brief. Judge the result against the audience's task. Load `references/taste-foundations.md` for copy and critique. A familiar pattern can be the best solution.
- Start from the content, brand and existing system. When a design feels generic, locate the problem in the reading path, hierarchy or action. Test the smallest useful change before replacing tokens. Check actual CJK text with fallback fonts.
- For a terminal UI, load `references/tui-craft.md`. Test focus, selection, keyboard use and fallback rendering at supported sizes. Start with 80x24 and 120x40 when unspecified. Keep default widgets that serve the task.
- When the direction is still open, show two to four options that differ in layout or concept as rendered images; an option described only in words is not yet an option. Choose for the user only when nobody can answer (scheduled, batch) or they handed the choice over.
- Use references and domain fit to avoid generic AI-looking frontend output; when the user supplies a visual reference, load `references/reference-token-extraction.md` and extract tokens into the contract instead of eyeballing.
- Design to code: when the reference is a Figma frame (a figma.com link with a node id), read it through Figma's MCP server, on Hermes the `figma` catalog entry (tools `mcp__figma__*`; when they are not in your tool list, say so and stop, naming `hermes mcp install figma`), and follow the Figma frame section of `references/reference-token-extraction.md`; the frame becomes DESIGN.md tokens and a frontend handoff to the coding owner the person chose, never a pixel copy.
- Prepare a concrete design-system contract before implementation handoff: load `references/design-system-contract.md` and write DESIGN.md before the first component — no component code before the contract exists. A new DESIGN.md is Google's DESIGN.md format (YAML token front matter, its sections in its order) plus OMH's own sections; a file in OMH's earlier numbered layout stays valid and is converted only when the user asks. When Hermes' bundled `design-md` skill is available, author, lint, diff, or export a file in the format through it, never a file in the earlier layout; lint is evidence only from a run that executed, otherwise `not_observed`.
- Query the local design reference data before fixing tokens: `omh design data --kind palette|font|ux --context <product context>` returns curated palettes, font stacks with CJK notes, and UX guidelines offline. Those rows inform DESIGN.md; the contract, not the query, still gates the code.
- Scroll-driven motion is a decision with a bill: load `references/scroll-motion-libraries.md`, take the native path (CSS `scroll-behavior`, scroll-driven animations, `IntersectionObserver`, scroll-snap) unless one interpolated scroll position feeds several consumers, and when a library is chosen (Lenis is the reviewed record) name its reduced-motion branch, anchors, nested scroll, teardown, and INP budget in the contract.
- Copied component source is the project's to fix: before adopting from a shadcn-style registry, load `references/component-registry-adoption.md` (license, dependencies, reduced motion, ARIA, keyboard/touch, token mapping, effect budget). Apply chart roles through the target renderer and load `references/chart-styling.md`.
- For a 3D or canvas scene, load `references/rendered-scene-craft.md`. Check the first frame against the promised view and inspect any later reveal at the intended time. Choose light, framing and materials for the scene. A clean console is not a finished scene.
- For first-time UI creation, name the initial generation branch, reference direction, reusable primitives, state coverage, and required visual QA path.
- Cover responsive layout, empty/loading/error states, hover/focus/active states, CJK text, accessibility, and performance expectations.
- For a new page or a redesign, load `references/editorial-layout.md` before choosing the layout.
- For a surface people use on a phone, load `references/mobile-density-gate.md`; measure with `toolkit/scripts/phone_check.py` (setup in `toolkit/README.md`: `skill_view(name='omh-frontend', file_path='toolkit/README.md')`) when a browser is available, otherwise the measurement is `not_observed`.
- When the surface reads or writes remote data, load the `omh-frontend-refactor` skill's `omh-frontend-refactor/references/state-discipline.md` (sections 1 and 4-6) before writing the component: server state lives in a query cache, each mutation names the query keys it invalidates, and an optimistic write ships with its rollback.
- When the surface has a form, a text composer, or a dialog, load `references/forms-and-input.md` before writing it: labelled controls, errors shown after the user commits a value, server field errors mapped onto their fields, one submit in flight, an Enter-to-send that waits for IME composition, and focus returned when a dialog closes.
- Check the browser-support target before using a newer platform feature: a feature newer than the target (by default, anything only Baseline Newly available) needs feature detection plus a fallback, or a deliberate target change; suggest recording the target in the repository's agent instruction file (`omh-agent-instructions` owns that file).
- State performance as a budget, not an adjective: load `references/web-vitals-budgets.md`, name one metric with its published bar (LCP, INP, CLS), the device and network class it is judged on, the route and load shape, and the baseline captured under that same profile - before the change. A budget chosen after seeing the result describes what happened instead of gating it.
- Attribute before optimizing: name the LCP element and its dominant phase, the interaction that produced the worst INP and where the time went, or the node that shifted and what moved above it. A list of optimizations with no attribution is folklore, and a change that improved a different element than the one attributed did not fix the metric.
- Keep field and lab apart: a p75 claim needs field data, a lab audit is a diagnostic sample on one device profile, and a lab pass is never a statement about real users.
- Build in a loop: after a change that affects what renders, run `toolkit/scripts/page_check.py URL --out NEW_DIR` (phone to desktop, light and dark, reduced motion on one sheet), open the sheet yourself, fix the worst finding and run it again. Zero findings means no measured defect, not a good page; `only_partly_checked` means raise `--screens`.
- An existing product without a design document is not a reason to stop: run `toolkit/scripts/page_extract.py` on two or more of its pages, draft DESIGN.md from the tokens and components in use, and ask only about the conflicts it shows. With a reference image, `toolkit/scripts/page_compare.py` locates the regions that differ.
- A data screen is judged on its extremes: replay long names, an empty list, very large counts and failed requests with `page_check.py --replay` (`toolkit/examples/replay-map.json`). When the screen needs a picture, make it now through `omh-image-cards/references/image-loop.md` instead of leaving a placeholder.
- While building, look at each change that affects what renders as a coherent unit. Capture the affected state before moving to another problem. For a 3D scene check the default camera and declared presets (`references/screenshot-loop.md`, section `During implementation`).
- Use `references/screenshot-loop.md` on the running UI at target widths and risky breakpoints. Start with 1440/768/375px if unspecified. Compare against the supplied target or DESIGN.md. Triage Blocker/High/Medium/Nit with captures. Track approved differences separately. Recapture fixes and report outstanding defects at the budget limit.
- Judge each capture against the reference at the size and density people will see it (the real viewport, the real icon size such as a 24 px toolbar slot), not only a large render; exercise an interactive result with the actions it supports before calling it done.
- Prefer native UI controls, stable dimensions, and realistic content over decorative cards, blobs, and placeholder-heavy screens.
- When the handoff asks for component or interaction tests, load `skill_view(name='omh-verification-gate', file_path='references/test-authoring.md')` and name the seam each test drives: assert through what a user perceives (role, accessible name, visible text) across the frontend_component_state_inventory/v1 states, never class names or component-internal state, and fake only at the boundaries the shared page lists (network, clock, randomness).
- Keep implementation, browser verification, accessibility/performance checks, visual QA, and deployment as observed-only evidence.

Handoff policy:

Keep product framing, reference selection, design-system contract, viewport/state matrix, and implementation brief in Hermes. Record code changes, browser screenshots, Lighthouse/Core Web Vitals, accessibility scans, and visual QA only from executor or wrapper observed evidence.

Safety rules:

- Do not claim implementation, browser verification, deployment, Lighthouse, accessibility pass, or visual QA from a prepared frontend brief.
- Reject generic AI-looking UI: one-note palettes, weak hierarchy, cramped cards, ungrounded gradients, decorative filler, and placeholder-heavy copy.
- Require a design-system contract before broad visual changes.
- For greenfield UI, require an initial generation contract before implementation handoff so the first generated screen has tokens, references, primitives, states, and QA expectations.
- Require fresh rendered evidence after the last UI edit before PASS.
- Do not hand off a smooth-scroll integration without its reduced-motion branch, keyboard/anchor/nested-scroll behavior, and teardown named; a `respectReducedMotion` option covers the library own scroll, never the animations the project wrote.
- Do not hand off a copied registry component or text effect without its license read at the source and its reduced-motion branch; decorative duplicates and split characters are `aria-hidden`, and a marquee gets a pause reachable by keyboard and touch.
- Do not report a Core Web Vitals number without the device class, route, and load shape it was measured under; a figure from a different profile than the baseline is not a comparison.
- For Korean/CJK text, clipped glyphs, awkward line breaks, orphan particles, tiny copy, and overflow block visual QA.
- Do not call external design, image, browser, LLM, or network services from OMH core.

## Completion Checklist

- The target page/component, audience, primary task, references, and quality bar are named.
- Greenfield work includes frontend_initial_generation_contract/v1 before implementation handoff.
- The design_system_contract/v1 covers typography, spacing, palette, components, layout, motion, and responsive rules.
- The frontend_route_state_matrix/v1 covers pages, 375/768/1280-style breakpoints, empty/loading/error, interaction, and CJK/locale risks, plus submitting, submit-failed, optimistic-pending, stale/refetching, and conflict rows for remote writes.
- The frontend_component_state_inventory/v1 covers reusable primitives and their default/hover/focus/active/disabled/loading/empty/error states.
- The handoff names the executor/runtime owner and keeps code, browser, Lighthouse, accessibility, deployment, and visual QA evidence observed-only.
- The next action is prepare_frontend_handoff, route to `omh-visual-qa`, or report the missing evidence blocker.

## Recovery Notes

- If the target surface is unclear, prepare the brief with a route/component gap instead of inventing pages.
- If no visual reference exists, set a domain-fit quality bar and request references only when the decision changes layout or brand direction.

## Runtime Evidence

Preferred harness for this skill: `frontend`.

```sh
omh runtime record --skill frontend --harness frontend --status started
```

Record observed delegation results; otherwise return `not_available` or `not_observed`.
Prepared OMH routing is not execution, review, CI, merge-readiness, or merge evidence.
- Treat wrapper memory/context summaries as advisory local context, not proof of opaque Hermes memory reads or changes.
Preserve workflow intent and stop conditions; verify before claiming completion.
Reply in the user's or channel's language across replies and progress updates (English tools never switch it; SOUL.md is fallback only); its SOUL.md persona owns tone, speech level, and sentence endings, and OMH shapes structure and content only. When the requested output is delivered, put any open points inside the result and end with no question or offer; only when the person asked to choose or decide and that choice is still theirs, end with one specific question about it, not a list, a generic offer, or a footer; the shared rail's Reply Language And Host Voice and Turn Ending sections hold the full rule.

Use Hermes-native subagent/delegation features when available: native subagents -> Hermes delegation when available, otherwise sequential lanes.
