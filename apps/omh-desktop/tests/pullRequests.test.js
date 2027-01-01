import assert from "node:assert/strict"
import test from "node:test"
import { collectPullRequests, parseRichEntity, prIconName, renderPrCard } from "../ui/pullRequests.js"
import { markdown, stripModelTokens, transcript } from "../ui/render.js"
import { chatLink } from "../ui/links.js"
import { diffLineStats, reviewRow } from "../ui/fileReview.js"
import { overview } from "../ui/views.js"
import { conversation } from "../ui/state.js"

test("stripModelTokens removes OpenAI PUA citation tokens, preserves entity display names, and keeps code fences raw", () => {
  assert.equal(
    stripModelTokens("작업실에 같은 곡이 있는지 먼저 확인하겠습니다. \ue200cite\ue202turn700821search8\ue201"),
    "작업실에 같은 곡이 있는지 먼저 확인하겠습니다.",
  )
  assert.equal(
    stripModelTokens("결과 \ue200cite\ue202turn0search1\ue202turn0news2\ue201 확인"),
    "결과 확인",
  )
  assert.equal(
    stripModelTokens('\ue200entity\ue202["music","Dark Sanctuary","Toby Fox"]\ue201의 곡'),
    "Dark Sanctuary의 곡",
  )
  // Incomplete streaming citation tail never flickers raw PUA boxes.
  assert.equal(
    stripModelTokens("확인 중입니다. \ue200cite\ue202turn7008"),
    "확인 중입니다.",
  )
  const md = markdown("확인하겠습니다. \ue200cite\ue202turn700821search8\ue201\n```txt\n\ue200cite\ue202raw\ue201\n```")
  assert.doesNotMatch(md, /turn700821search8/)
  assert.match(md, /raw/)
})

test("collectPullRequests tracks observed GitHub PR metadata and renders purple Merged icons and hover cards", () => {
  const c = conversation({ session_id: "pr-demo", cwd: "/repo" })
  c.messages.push(
    {
      role: "tool",
      name: "terminal",
      finished: true,
      args: JSON.stringify({ command: 'gh pr create --base main --head fix/desktop-phase1-parity-polish --title "fix(desktop): complete Phase 1.5"' }),
      result: { stdout: "https://github.com/rlaope/oh-my-hermes/pull/4443\n" },
    },
    {
      role: "tool",
      name: "terminal",
      finished: true,
      args: JSON.stringify({ command: "gh pr view 4443 --json number,title,state,author,headRefName,baseRefName,body" }),
      result: {
        stdout: JSON.stringify({
          number: 4443,
          url: "https://github.com/rlaope/oh-my-hermes/pull/4443",
          title: "fix(desktop): complete Phase 1.5 OS parity, share redaction, and turn telemetry",
          state: "MERGED",
          headRefName: "fix/desktop-phase1-parity-polish",
          baseRefName: "main",
          author: { login: "sionic-khope" },
          body: "Completes Phase 1.5 OS parity and telemetry.",
        }),
      },
    },
    {
      role: "assistant",
      text: "Merged [#4443](https://github.com/rlaope/oh-my-hermes/pull/4443) and opened https://github.com/rlaope/oh-my-hermes/pull/4450",
    },
  )

  const prs = collectPullRequests(c)
  assert.equal(prs.length, 2)
  const merged = prs.find(p => p.number === 4443)
  const unmerged = prs.find(p => p.number === 4450)
  assert.equal(merged.state, "merged")
  assert.equal(merged.headBranch, "fix/desktop-phase1-parity-polish")
  assert.equal(merged.baseBranch, "main")
  assert.equal(merged.author, "@sionic-khope")
  assert.equal(prIconName(merged.state), "prMerged")
  assert.equal(unmerged.state, "open")

  // Hover card escapes HTML and shows Merged badge, branch, author, and summary.
  const card = renderPrCard({ ...merged, summary: "<script>x</script> summary" })
  assert.match(card, /rlaope\/oh-my-hermes#4443/)
  assert.match(card, /prStatePill merged">Merged/)
  assert.match(card, /fix\/desktop-phase1-parity-polish → main/)
  assert.match(card, /@sionic-khope/)
  assert.doesNotMatch(card, /<script>/)

  // Chat transcript renders merged PR link with purple prMerged state + hover key.
  const html = transcript(c)
  assert.match(html, /data-pr-key="rlaope\/oh-my-hermes#4443"/)
  assert.match(html, /data-pr-state="merged"/)
  assert.match(html, /prGlyph merged/)

  // Overview renders Pull Requests section with count pill and PR rows.
  const ov = overview({ c, workbenchTab: "overview", workbenchWidth: 340, preview: {} })
  assert.match(ov, /Pull Requests<\/span><small class="tag">2<\/small>/)
  assert.match(ov, /ovPrRow[^>]+data-pr-key="rlaope\/oh-my-hermes#4443"/)
})

test("parseRichEntity and chatLink support commits, issues, releases, GitLab MRs, Linear, Jira, and file citations", () => {
  const commit = parseRichEntity(new URL("https://github.com/rlaope/oh-my-hermes/commit/08f814bd7abcdef"))
  assert.equal(commit.kind, "commit")
  assert.equal(commit.shortLabel, "08f814b")

  const rel = parseRichEntity(new URL("https://github.com/rlaope/oh-my-hermes/releases/tag/v0.1.27"))
  assert.equal(rel.kind, "release")
  assert.equal(rel.shortLabel, "v0.1.27")

  const mr = parseRichEntity(new URL("https://gitlab.com/org/proj/-/merge_requests/19"))
  assert.equal(mr.kind, "mr")
  assert.equal(mr.shortLabel, "!19")

  const lin = parseRichEntity(new URL("https://linear.app/acme/issue/ENG-42/fix-bug"))
  assert.equal(lin.kind, "linear")
  assert.equal(lin.shortLabel, "ENG-42")

  const jira = parseRichEntity(new URL("https://acme.atlassian.net/browse/PROJ-99"))
  assert.equal(jira.kind, "jira")
  assert.equal(jira.shortLabel, "PROJ-99")

  assert.match(chatLink("https://linear.app/acme/issue/ENG-42/fix-bug", ""), /data-entity-kind="linear"/)

  // Local workspace file citation link opens Workbench Files on the cited line; outside cwd stays plain text.
  const chat = conversation({ info: { cwd: "/repo" } })
  const inside = markdown("See [render.js](file:///repo/apps/ui/render.js#L42)", "", [], chat)
  assert.match(inside, /data-action="wbOpenCite" data-path="apps\/ui\/render\.js" data-line="42"/)
  const outside = markdown("See [passwd](file:///etc/passwd#L1)", "", [], chat)
  assert.doesNotMatch(outside, /wbOpenCite/)
})

test("markdown renders GFM table alignment classes and GitHub Alert callouts cleanly", () => {
  const md = [
    "| Name | Count | Delta |",
    "| :--- | :---: | ---: |",
    "| Alpha | 10 | +5 |",
    "",
    "> [!IMPORTANT]",
    "> Keep changes scoped to `apps/omh-desktop/`.",
  ].join("\n")
  const html = markdown(md)
  assert.match(html, /<th class="align-left">Name<\/th>/)
  assert.match(html, /<th class="align-center">Count<\/th>/)
  assert.match(html, /<th class="align-right">Delta<\/th>/)
  assert.match(html, /<td class="align-center">10<\/td>/)
  assert.match(html, /<td class="align-right">\+5<\/td>/)
  assert.match(html, /mdAlert important/)
  assert.match(html, /Important/)
})

test("diffLineStats and reviewRow render expandable changed-files card with per-file +N -M counts", () => {
  const c = conversation({ cwd: "/repo" })
  c.messages.push({
    role: "tool",
    name: "edit_file",
    finished: true,
    args: JSON.stringify({ path: "apps/omh-desktop/ui/art.js" }),
    text: JSON.stringify({
      ok: true,
      files_modified: ["/repo/apps/omh-desktop/ui/art.js"],
      diff: "--- a/art.js\n+++ b/art.js\n@@ -1 +1,3 @@\n-old\n+new1\n+new2\n+new3\n",
    }),
  })
  const stats = diffLineStats(c)
  assert.equal(stats.files, 1)
  assert.equal(stats.added, 3)
  assert.equal(stats.removed, 1)
  assert.equal(stats.perFile[0].badge, "JS")

  const card = reviewRow(c)
  assert.match(card, /details class="reviewrow reviewCard"/)
  assert.match(card, /\+3<\/span> <span class="diffMinus">-1/)
  assert.match(card, /fileLangBadge js">JS/)
  assert.match(card, /reviewFileName">art\.js/)

  const ov = overview({ c, workbenchTab: "overview", workbenchWidth: 340, preview: {} })
  assert.match(ov, /ovDelta.*\+3.*-1/)
})
