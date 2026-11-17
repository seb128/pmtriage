# Replace the docs for the new system

Type: task
Stage: 1
Status: resolved
Blocked by: the alpha build plan existing (made outside this map, once
the stage-1 tickets are closed); unblocked 2026-11-12

## Question

Write the replacements for `PRD.md`, `plan.md` and `AGENTS.md` for the
new system: what each one holds, what moves to `GLOSSARY.md` or
`doc/design_journal.md`, what is deleted, and whether `CONTEXT.md`
survives. They follow the map and the alpha build plan rather than
restating them.

## Comments

- 2026-11-11, graduated from the map's Migration of the docs fog
  (Sebastien). The stopgap is
  [Point the docs at the map](11-point-the-docs-at-the-map.md).

## Answer

Resolved 2026-11-17 with Sebastien.

| Doc | Outcome |
|---|---|
| `PRD.md`, `plan.md` | Deleted, no replacement: the [map](../map.md) is the PRD, the [build plan](../build-plan.md) the plan. The problem statement moved into `README.md` |
| `CONTEXT.md` | Deleted, nothing moved: a handoff for the old pipeline; the build plan's *Status* lines are the new one. Its still-true data gotchas live in the code slices 1 and 3 copy |
| `doc/SANDBOX.md` | Deleted: the multipass VM for the opencode agent, replaced by Workshop; its lessons are already in journal #2, #3 and #6 |
| `README.md` | Rewritten, short, for a human: problem, what pmtriage is now, status (the build plan), running it in Workshop, where to read, one paragraph on the old tree. Grows with Deployment (likely a charm, as frontdesk) |
| `AGENTS.md` | Rewritten with the writing-for-agents skill: pointers to the map, build plan, glossary and journal; guardrails (no Launchpad write credential, no AI attribution in commits), moved here from build plan §1; the old tree as copy source; the Workshop commands |
| `doc/design_journal.md` | Kept unchanged as history; header rewritten; #13 marks the redesign; alpha lessons go on from #14 |
| `GLOSSARY.md` | *Case* and *Policy table* corrected; *Write kind*, *Would-file*, *Lookup failed*, *Own bug* added |

**Location**: the design stays in `.scratch/pmtriage-next/` while the
map is open; moving it is in the map's fog.

**Slice 16** deletes the old-tree paragraph of `README.md` and the "Old
tree" section of `AGENTS.md` (its entry in the build plan says so).
Nothing else written here refers to the old tree.
