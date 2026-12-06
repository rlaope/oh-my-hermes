# OMH Skill Family Rail: Operator Surfaces

Every operator-surface skill (connector, gateway, browser, command, files, memory,
observability, readiness and status cards) shares this bar. It is kept here once
instead of inside each `SKILL.md`; each skill body keeps its own boundary, handoff
policy, safety rules (including the family rule below), extra quality-bar lines,
and one pointer to this file.

## Family Quality Bar

- Name the user-facing workflow objective, required context, next action, and stop condition.
- Separate prepared guidance from observed platform, runtime, connector, file, memory, or delivery evidence.
- Expose missing tools, credentials, targets, or observations as user-visible gaps.

The family safety rule stays inline in each body:
`Do not claim connector, gateway, runtime, file generation, memory mutation, or host automation evidence from prepared guidance.`

The shared product, routing, compatibility and evidence rules stay in
`skill_view(name='omh-routing', file_path='references/skill-common-rail.md')`.
