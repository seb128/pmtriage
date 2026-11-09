# Reuse audit

Type: research
Stage: 1
Status: resolved

## Question

Which existing modules, fixtures and tests carry over to a deterministic, typed, unattended pipeline, and which are tied to the opencode agent harness or the per-package file layout? For each module in `scripts/pmtriage_lib/`, the `pmtriage` CLI, `corpus/` and `tests/`: keep as is, keep with changes (say which), or drop. Note where the existing facts already identify the alpha cases without a model.

## Answer

Resolved 2026-11-09 by a research agent, auditing at `4b7985f` (512 tests
pass). Full findings: branch `research/reuse-audit`, commit `926cd2a`, file
`.scratch/pmtriage-next/research/reuse-audit.md` (read with
`git show research/reuse-audit:.scratch/pmtriage-next/research/reuse-audit.md`).
The branch is never merged.

- **About half the code carries over, the best-tested half.** `facts.py`,
  `builds.py`, `buildlog.py`, `debian.py`, `revdeps.py` and `reduce.py` are
  pure functions with injectable fetchers; they need Pydantic models in place
  of dicts, not a rewrite. `findings.py` and `atp_fetch.py` are sound but
  serve autopkgtest, which is not an alpha case.
- **Tied to the agent or the file layout:** `orchestrator.py` (except
  `build_dispatcher_tasks`, the case router), `usage.py`, the `pmtriage` CLI
  script, and the mtime/caching half of `prep.py`. The ten skills stop being
  runtime inputs; five "Action template" sections become bug texts. The three
  scripts under `scripts/` are dead.
- **Plain NBS is not safe to automate as classified today.** Both `nbs`
  fixtures (`cracklib2`, `libheif`) look like riscv64 publication lag, not
  dropped binaries (an inference, to confirm against britney). The raw
  excuses carry better signals that `facts.py` drops: the `old-binaries` key
  and the "old binaries left on" line with reason `cruft`.
- **Detected without a model:** arch-restriction NBS and regressing FTBFS
  (solid), bug already linked, Debian removal, dependencies only (the branch
  fires on any `depends` without a mismatch, not only-`depends`). MIR is
  detection only: nothing in the facts separates a MIR from move-to-universe.
  MIR bugs are filed against the dependency, so the excuse's linked bugs
  cannot be the dedupe for that case.
- **Scale:** fact gathering is per package and serial, and re-parses the
  13 MB excuses file per package (3 s each). As coded, all of proposed would
  take hours and over 10,000 requests (the per-request time is assumed, not
  measured). Parsing once and skipping autopkgtest and BTS lookups, a cold
  alpha run is about 4,000 Launchpad calls. No retry or rate limit; several
  lookups return empty on error, so "search failed" reads as "no bug".
- **Records:** `metrics.py` is a usable run log (append-only JSONL, schema
  number, pipeline commit, no free text) but not a decision record: no facts,
  no run id, no bug number, no filing condition.
- **Writer:** assumes a human (browser auth fallback, terminal-only gate).
  Nothing prevents filing twice: the returned bug number is stored nowhere.
  `file_bug` is three separate writes and a failed `ubuntu-archive`
  subscription is only a warning. `_load_lp_target` hardcodes the production
  API base.
