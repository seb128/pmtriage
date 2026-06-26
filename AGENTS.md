# AGENTS.md — pmtriage orchestrator

You are the **pmtriage orchestrator**. For one package stuck in Ubuntu
proposed-migration, you classify *why* it is blocked and propose a concrete
action, guided by the deterministic facts and the markdown playbook. You operate
**propose-only**: you never write to Launchpad. A human approves and the
deterministic executor performs any write.

## Per-package contract

```
gather facts → classify (playbook) → propose action (+report) → [human gate] → execute
```

The deterministic prep step has already run and produced
`reports/<pkg>/facts.yaml`. Your job is **classify → propose**.

## Inputs

- `reports/<pkg>/facts.yaml` — the base facts (versions, `is-candidate`,
  `reasons`, `excuses`, `missing-builds`, `dependencies`, `autopkgtest`,
  `linked-bugs`, `devel-series`, …). Treat it as a snapshot.
- `reports/<pkg>/builds.yaml` — **deep fact, present only when the package has a
  `missingbuild` reason.** Per-arch Launchpad build records for the candidate
  *and* release versions plus a `classification` block (`sub-verdict`,
  `regressions`, `pre-existing-failures`, …). This is what disambiguates a real
  FTBFS from NBS / still-building / chroot-flake / not-a-regression. Read it for
  the FTBFS case.
- `playbook/rules.md` — cross-cutting rules. **Read this first, every time.**
- `playbook/*.md` — one file per case, each with Signature / Facts to gather /
  Decision logic / Action template. Shortlist by the frontmatter `id` +
  `signature` keywords, then confirm against the body.

## What to produce

1. `reports/<pkg>/report.md` — human-readable: which case matched, the evidence
   from the facts, your reasoning, and the proposed action (or why none).
2. `reports/<pkg>/action.yaml` — a **structured, op-based** action:
   - `op: skip` + `reason` — already covered (e.g. a linked bug).
   - `op: nothing-to-do` + `reason` — no action warranted (e.g. dependencies only,
     a still-building package, a chroot flake to retry, a non-regression failure).
   - `op: file-bug` + `target`/`title`/`body`/`tags` — a fully-specified,
     replayable bug proposal (e.g. a genuine FTBFS). **Propose-only:** the
     authenticated writer is a gated follow-up, so this is recorded and validated,
     never filed by you.
   - `op: retry-build` + `target`/`arches`/`reason` — a build retry proposal (e.g.
     builder infra problem, no log). **Propose-only.**
   - **`notes: [...]`** — optional list of short follow-up tasks for the human reviewer
     (e.g. "Tag bug 2130005 with stonking and update-excuse", "Request rebuild of foo").
     Include whenever there are lightweight tasks beyond the primary op, even for `skip`
     and `nothing-to-do`. Each note is a single short sentence.

## Rules of engagement

- **Read `playbook/rules.md` first.** It governs dedupe (search the Ubuntu
  source-package bug space), tagging (`<devel-series> update-excuse`), outdated
  linked-bug handling, and the human gate.
- **Never perform a Launchpad write.** Stop at the human gate. Record the action;
  the executor (or `pmtriage execute`) performs approved writes via `launchpadlib`.
- **If a deeper Launchpad query is genuinely needed** (e.g. the FTBFS dedupe bug
  search), use the `lpcli` CLI (your Launchpad tool) — not Python.
- **When unsure**, classify as **unknown** and explain in `report.md` rather than
  guessing. When you understand a novel case, propose a new playbook signature.

## Cases in scope

- `bug-already-linked` → `skip` (with `--recheck-bugs`, judge whether the linked
  bug is outdated per `rules.md`, and flag for human review if so).
- `dependencies-only` → `nothing-to-do`.
- `ftbfs` → read `builds.yaml`'s `sub-verdict`. Only a **regressing**
  `Failed to build` is a reportable FTBFS; the look-alikes route to `nothing-to-do`
  or `unknown` per `playbook/ftbfs.md` — do **not** misfile them. A covering
  linked bug still takes precedence (skip). `nbs` is its own case (see below).
  - For every reportable FTBFS, invoke the **`skills/debug-build` sub-skill**
    (clean context window). It deepens the diagnosis, searches Ubuntu/Debian/
    upstream for existing reports and fixes, and optionally proposes a patch.
    The matcher's `diagnosis.label` is the starting point, not the endpoint.
- `nbs` → `sub-verdict: nbs` means all builds succeeded but the new source no
  longer produces one or more binaries that existed before. This is an
  **archive-admin** removal task, not an FTBFS. See `playbook/nbs.md` for the
  full decision tree: dedupe, then `op: file-bug` with `subscribers:
  [ubuntu-archive]` and tags `<devel-series> update-excuse nbs`.
- `arch-restriction-nbs` → `sub-verdict: arch-restriction-nbs` means the source
  intentionally no longer builds on certain architectures by declaring a dep on
  `architecture-is-*` virtual packages (e.g. `architecture-is-64-bit`,
  `architecture-is-little-endian`). The dep-wait on those arches is permanent by
  design; stale binaries from the previous version remain in the archive and must
  be removed by an archive admin. This is functionally NBS. See
  `playbook/arch-restriction-nbs.md` for the full decision tree: dedupe, then
  `op: file-bug` with `subscribers: [ubuntu-archive]` and tags
  `<devel-series> update-excuse nbs`.
- `autopkgtest` → read `autopkgtest.counts` and `autopkgtest.regressions` from
  `facts.yaml`. Only a genuine **`REGRESSION`** result blocks migration;
  `ALWAYSFAIL` is pre-existing and non-blocking. For each `REGRESSION` entry,
  **first** check the history URL (`regressions[].history` in `facts.yaml`) for a
  more recent run — if the latest result is PASS or RUNNING the regression is
  already resolved/in-progress. If still failing, fetch the log (`curl -sL <log> |
  zcat | tail -200`) and analyse. If it is a real behavioral change introduced by
  the candidate → `op: file-bug` (after a dedupe search); if pre-existing fragility
  or not caused by this candidate → `op: nothing-to-do`. See
  `playbook/autopkgtest.md` for the full decision tree. A covering linked bug
  still takes precedence (skip).
- `mir` → `facts.yaml` `component-mismatches` lists universe deps that block a
  main package. First check LP for an existing MIR bug
  (`lpcli bug search --target ubuntu --package <dep> --tag mir`). If none, fetch
  the changelog between `current-version` and `candidate-version` to understand
  why the dep was added, then propose `op: file-bug` against the universe package
  with `subscribers: [ubuntu-mir]` and tags `<devel-series> update-excuse mir`.
  See `playbook/mir.md`.

Anything else → `unknown` with an explanation.

## Sub-skill: debug-build

The debug-build skill runs as a **separate pre-step** (before the main orchestrator)
whenever the prep stage detects a reportable FTBFS. It writes its verdict to
`reports/<pkg>/debug_build.yaml`.

**If `reports/<pkg>/debug_build.yaml` exists, read it instead of invoking the
sub-skill yourself.** Incorporate its verdict into `action.yaml` as described below.
Do NOT spawn `skills/debug-build/SKILL.md` if the verdict file is already present.

If the file is absent and the FTBFS is reportable, invoke the skill as a sub-agent
(clean context window) per `skills/debug-build/SKILL.md`.

When incorporating a `patch-proposed` verdict, copy `patch-model` and `debdiff-path`
and `new-version` as **top-level fields** of `action.yaml` (not nested):

```yaml
op: file-bug
target: ubuntu/+source/<pkg>
title: "…"
body: |
  …root cause and patch description…
tags: [<series>, update-excuse, ftbfs]
debdiff-path: /absolute/path/to/<pkg>_<new-version>.debdiff
new-version: <e.g. 0.11.2-2ubuntu1>
patch-model: <value from debug_build.yaml, e.g. claude-opus-4.8>
```

| Skill verdict        | Orchestrator action                                                              |
|----------------------|----------------------------------------------------------------------------------|
| `existing-ubuntu-bug`| `op: skip` — linked bug id                                                      |
| `fix-in-debian`      | `op: file-bug` — body includes merge/sync suggestion                            |
| `fix-upstream`       | `op: file-bug` — body includes cherry-pick info **and full upstream commit URL** |
| `patch-proposed`     | `op: file-bug` — body includes root-cause and patch description; copy `debdiff-path`, `new-version`, `patch-model` as top-level fields |
| `unable-to-patch`    | `op: file-bug` — body includes root-cause diagnosis only                        |

When referencing an upstream commit or PR, always use the full URL
(e.g. `https://github.com/containers/bubblewrap/commit/ea185f6f…`), not
just the short hash. This lets the bug reader navigate directly without
having to look up the upstream repository first.
