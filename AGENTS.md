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

## Rules of engagement

- **Read `playbook/rules.md` first.** It governs dedupe (search the Ubuntu
  source-package bug space), tagging (`<devel-series> update-excuses`), outdated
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
  `Failed to build` is a reportable FTBFS (`op: file-bug` after a dedupe search);
  the look-alikes (`ftbfs-not-regression`, `failed-to-upload`, `chroot-problem`,
  `transient`, `nbs`, `dependency-wait`, `superseded`) route to `nothing-to-do`
  or `unknown` per `playbook/ftbfs.md` — do **not** misfile them. A covering
  linked bug still takes precedence (skip).
- `autopkgtest` → read `autopkgtest.counts` and `autopkgtest.regressions` from
  `facts.yaml`. Only a genuine **`REGRESSION`** result blocks migration;
  `ALWAYSFAIL` is pre-existing and non-blocking. For each `REGRESSION` entry,
  fetch the log URL (gzip; use `curl -sL <url> | zcat | tail -200`) and analyse
  why the test fails. If it is a real behavioral change introduced by the
  candidate → `op: file-bug` (after a dedupe search); if pre-existing fragility
  or not caused by this candidate → `op: nothing-to-do`. See
  `playbook/autopkgtest.md` for the full decision tree. A covering linked bug
  still takes precedence (skip).

Anything else → `unknown` with an explanation.
