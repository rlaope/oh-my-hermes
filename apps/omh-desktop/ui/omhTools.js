// Native OMH tools UI: read-only Doctor health check, Local Model scanner,
// explicit opt-in Proofread bar, and offline Skill-eval badges.
import { btn, esc, ic, icon, spin } from "./art.js"

export function doctorSection(s) {
  const doc = s.doctor
  const loading = !!doc?.loading
  let body = '<p class="dim">Run read-only OMH health checks for this profile without modifying any files.</p>'
  if (loading) {
    body = '<div class="waiting">' + spin + "Running OMH doctor…</div>"
  } else if (doc?.error) {
    body = '<p class="updateError" role="alert">' + esc(doc.error) + "</p>"
  } else if (doc?.data) {
    const { ok, counts = {}, checks = [] } = doc.data
    const summary = ok
      ? '<span class="omhPill ok">' + icon("verified") + "Healthy · " + (counts.ok || 0) + " passed</span>"
      : '<span class="omhPill warn">' + icon("shield") + (counts.error || 0) + " errors · " +
        (counts.warning || 0) + " warnings · " + (counts.ok || 0) + " passed</span>"
    const flagged = checks.filter(c => c.severity !== "ok")
    const shown = flagged.length ? flagged : checks.slice(0, 8)
    body = '<div class="row omhSummaryRow">' + summary +
      '<small class="dim">' + checks.length + " checks (read-only)</small></div>" +
      '<ul class="omhCheckList">' +
      shown.slice(0, 14).map(item =>
        '<li class="doctorRow sev-' + esc(item.severity) + '">' +
        '<div class="row">' +
        icon(item.severity === "ok" ? "verified" : item.severity === "error" ? "x" : "shield") +
        '<b>' + esc(item.name) + '</b><span class="end omhSev">' + esc(item.severity) + "</span></div>" +
        '<p>' + esc(item.message) + "</p>" +
        (item.next_action ? '<small class="dim">Next: ' + esc(item.next_action) + "</small>" : "") +
        "</li>"
      ).join("") + "</ul>"
  }
  return '<section class="omhCard"><h3>OMH Doctor</h3>' +
    '<div class="row diagnosticsActions">' +
    btn("runDoctor", (loading ? spin : icon("shield")) + (doc?.data ? "Re-run OMH doctor" : "Run OMH doctor"),
      "soft", "Run read-only omh doctor checks", loading || s.offline || !s.connected) +
    "</div>" + body + "</section>"
}

export function localModelsSection(s) {
  const lm = s.localModels
  const loading = !!lm?.loading
  let body = '<p class="dim">Probe Ollama, llama.cpp, LM Studio, and vLLM/MLX on loopback (127.0.0.1) without editing configuration.</p>'
  if (loading) {
    body = '<div class="waiting">' + spin + "Scanning local runtimes…</div>"
  } else if (lm?.error) {
    body = '<p class="updateError" role="alert">' + esc(lm.error) + "</p>"
  } else if (lm?.data) {
    const { engines = [], models = [], plan = {} } = lm.data
    const engineRow = '<div class="row omhEngineRow">' +
      engines.map(e =>
        '<span class="localEnginePill ' + (e.status === "ok" ? "online" : "offline") + '" title="' + esc(e.endpoint) + '">' +
        esc(e.label) + (e.status === "ok" ? " · " + e.model_count : " · off") + "</span>"
      ).join("") + "</div>"
    const modelRows = models.length
      ? '<ul class="omhCheckList">' + models.slice(0, 12).map(m => {
          const meta = [
            m.engine_label,
            m.params_b ? m.params_b + "B" + (m.active_params_b ? " (A" + m.active_params_b + "B)" : "") : "",
            m.num_ctx ? "ctx " + m.num_ctx.toLocaleString("en-US") : "",
            m.recommended_ctx ? "rec " + m.recommended_ctx.toLocaleString("en-US") : "",
          ].filter(Boolean).join(" · ")
          return '<li class="doctorRow"><div class="row">' + icon("box") +
            '<b class="clip">' + esc(m.model) + '</b><small class="dim end">' + esc(meta) + "</small></div>" +
            (m.notes ? '<small class="dim">' + esc(m.notes) + "</small>" : "") + "</li>"
        }).join("") + "</ul>"
      : '<p class="dim">No local models found on default loopback ports.</p>'
    const cmdRow = plan.apply_command
      ? '<div class="row omhCmdRow"><code class="clip space">' + esc(plan.apply_command) + "</code>" +
        btn("copyLocalCmd", icon("copy") + "Copy", "soft", "Copy recommended omh local-setup command") + "</div>"
      : ""
    const warns = (plan.warnings || []).map(w => '<p class="amber">' + esc(w) + "</p>").join("")
    body = engineRow + modelRows + warns + cmdRow
  }
  return '<section class="omhCard omhLocalCard"><div class="row">' +
    '<h3 class="space">Local runtimes</h3>' +
    btn("scanLocalModels", (loading ? spin : icon("refresh")) + (lm?.data ? "Rescan" : "Scan local models"),
      "soft", "Discover Ollama, llama.cpp, LM Studio, and vLLM/MLX on localhost", loading || s.offline || !s.connected) +
    "</div>" + body + "</section>"
}

export function proofreadBar(s) {
  const pr = s.proofread
  if (!pr || pr.sessionKey !== (s.c?.id || "draft")) return ""
  if (pr.loading) {
    return '<div class="proofreadBar row" role="status">' + spin +
      '<span class="space">Proofreading draft locally…</span>' +
      ic("proofreadDismiss", "x", "Close proofread") + "</div>"
  }
  if (pr.error) {
    return '<div class="proofreadBar error row" role="alert">' + icon("shield") +
      '<span class="space clip">' + esc(pr.error) + "</span>" +
      ic("proofreadDismiss", "x", "Dismiss") + "</div>"
  }
  const issues = pr.issues || []
  if (!issues.length) {
    return '<div class="proofreadBar ok row" role="status">' + icon("verified") +
      '<span class="space">' + esc(pr.message || "Proofread: no suggestions found.") + "</span>" +
      ic("proofreadDismiss", "x", "Dismiss") + "</div>"
  }
  return '<div class="proofreadBar" role="region" aria-label="Proofread suggestions">' +
    '<div class="row proofreadHead">' + icon("pencil") +
    '<span class="space"><b>Proofread</b> · ' + issues.length + (issues.length === 1 ? " suggestion" : " suggestions") + "</span>" +
    ic("proofreadDismiss", "x", "Dismiss proofread suggestions") + "</div>" +
    '<div class="proofreadList">' +
    issues.slice(0, 6).map((item, idx) =>
      '<div class="proofreadItem row"><span class="space"><code class="prOrig">' + esc(item.original) +
      '</code> <small class="dim">' + esc(item.message) + "</small></span>" +
      (item.replacements || []).slice(0, 3).map((rep, rIdx) =>
        btn("proofreadApply:" + idx + ":" + rIdx, esc(rep || "(delete)"), "soft proofreadFix",
          "Replace with " + (rep || "empty"))
      ).join("") + "</div>"
    ).join("") + "</div></div>"
}

export function skillBadge(skillName, skillEval) {
  const clean = String(skillName || "").replace(/^\/+/, "")
  const row = skillEval?.data?.skills?.find(item => item.name === clean)
  if (!row) return ""
  const cls = row.status === "loads" ? "ok" : row.status === "not_loaded" ? "err" : "warn"
  const label = row.status === "loads" ? "OK" : row.status === "not_loaded" ? "Blocked" : row.status === "degraded" ? "Degraded" : "?"
  return '<small class="skillFitBadge ' + cls + '" title="' + esc(row.summary || row.status) + '">' + esc(label) + "</small>"
}
