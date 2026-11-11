# Point the docs at the map

Type: task
Stage: 1
Status: resolved

## Question

AFK stopgap until [Replace the docs for the new system](12-replace-the-docs-for-the-new-system.md)
lands. `AGENTS.md`, and any other instructions loaded into every agent
session, stop describing the old propose-only orchestrator and point at
this map as the design source of truth. Keep `AGENTS.md` short: link to
the map and tickets, restate no decisions. `PRD.md`, `plan.md` and
`CONTEXT.md` get a one-line "superseded" banner. The old pipeline must
keep working.

## Comments

- 2026-11-11, graduated from the map's Migration of the docs fog
  (Sebastien): today's `AGENTS.md` tells every session it is the
  propose-only orchestrator, which contradicts the map's settled write
  control.

## Answer

Done 2026-11-11 (AFK).

- `AGENTS.md` is now a short pointer: the map is the design source of
  truth, decisions live in its tickets, `GLOSSARY.md` holds the terms,
  and the old docs are context material until
  [Replace the docs for the new system](12-replace-the-docs-for-the-new-system.md).
  No decisions are restated.
- The old orchestrator rules moved unchanged (title line aside) to
  `skills/orchestrator.md`. The old pipeline loaded `AGENTS.md` as its
  prompt and as a cache-freshness input, so `config.AGENTS_PATH`, the
  orchestrator prompt, two `SKILL.md` cross-references, a docstring and
  `README.md` now name that file. Tests pass (512) and ruff is clean.
- `PRD.md`, `plan.md` and `CONTEXT.md` carry a one-line "Superseded"
  banner linking the map.
- No other always-loaded instructions exist in the repo (no `CLAUDE.md`,
  no `.claude/` rules). The `AGENTS.md` copies under `.claude/worktrees/`
  are stale agent worktrees and were left alone.

For the replacement ticket: `config.AGENTS_PATH` keeps its old name, and
the old pipeline's opencode run still loads the new `AGENTS.md` natively
(harmless, it points at `skills/orchestrator.md`).
