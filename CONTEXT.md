# pmtriage — Session Handoff / Context

> **Superseded** by the pmtriage-next design: see [the map](.scratch/pmtriage-next/map.md). This file describes the old propose-only orchestrator.

Living handoff so a future session (or person) can resume quickly. The authoritative
design lives in `plan.md` (engineering view) and `PRD.md` (user-story/decision view);
this file is the **current-state snapshot + next steps**.

_Last updated: 2026-09-26 (fail-closed parsing; models pinned; Sonnet/Opus comparison)._

---

## What pmtriage is

An agentic CLI that helps an Ubuntu packaging team triage packages stuck in
**proposed-migration**. Deterministic Python gathers "base facts" from the
proposed-migration excuses data + Launchpad; a Python Dispatcher determines the required tasks
and invokes an LLM agent with specific Agent Skills. It writes a human-readable `report.md` plus
a structured, replayable `action.yaml`. Nothing is written to Launchpad without a
human gate.

## Status: stabilised after Phase 11 ✅

`make all` green: ruff clean + **407 pytest tests**.

## Read this first if you are resuming

Work is now moving **into the multipass sandbox** (`doc/SANDBOX.md`). Copilot
CLI sessions do not travel with you — they live in the host's local session
store and are not synced — so this file plus `doc/design_journal.md` and
`corpus/` are the handoff. `doc/SANDBOX.md` has a ready-made prompt for
re-establishing context in a cold session, and `README.md` is the front door
if you want the shape of the system before the state of it.

The journal entries carry the reasoning; read them before changing
direction:

- **#1** — why one agent call is worth a *finding*, not an entry (grouping by
  trigger source; 288 → 34 calls). Also records two figures I got wrong and a
  proposal that was killed after investigation.
- **#2** — the agent-safeguard gap against ubuntu-sponsoring-frontdesk, and
  why frontdesk's tool-less pattern does **not** port.
- **#3** — the first real run after the findings work produced a *confident
  and wrong* verdict, because of the evidence it was given rather than the
  model. This is the most important one.
- **#4** — surviving model churn: shrink the judgement surface, and why
  `action.yaml` doubles as the model-portability interface.
- **#5** — the bot had no memory of its own behaviour. Why the problem was
  *retention* rather than analysis, why the run history records counts and
  enums but never prose, and why the known `_extract_yaml` fail-open is now
  measured rather than fixed.
- **#6** — the second `adwaita-icon-theme` "malformed YAML" was the parser
  taking the wrong fence, not the model or an outage; why that overrode #5's
  measure-first ordering, and what fail-closed now means concretely.
- **#7** — Sonnet 5 vs Opus 5.5 on 10 real packages, and how the reference
  verdict and the first baseline were both wrong on a flaky test. The model
  gap shrank on rescoring; the lesson is about incomplete history.
- **#8** — the same-error check: comparing failure signatures with a run
  without the candidate, and the two ways the first version was wrong.
- **#9** — one cause, one finding: merging consumers that fail the same way
  before the agent is called, and flagging duplicate bug targets after.
- **#10** — run timeout, cost accounting from the session DB, and the
  multi-reason reducer; what each first live run showed.
- **#11** — Debian already decided: `debian-status` + `reverse-depends`
  facts and the `investigate-debian-removal` case (emoslib), and three
  "silently looks safe" defects found building it.

### Where we actually got to (2026-09-23)

`adwaita-icon-theme` was triaged twice, and neither run has yet produced a
trustworthy verdict:

1. **First run** (76s, one call): `op: nothing-to-do`, well-argued, **wrong**.
   The gtk+3.0 run had two failing tests and the agent analysed only the
   `FLAKY` one, never mentioning `installed-tests FAIL` — a SIGABRT in
   `gtk+/treeview.test`. Cause: the log excerpt was a blind 100-line tail that
   captured the summary block naming both failures but the detail of neither.
   Fixed in `c7fbbd6` (see #3); the excerpt now parses the log structurally.
2. **Second run** (112s): `op: unknown` — "malformed YAML or no YAML block".
   **Resolved 2026-09-26: a parser bug, not the model and not an outage.**
   The run *did* use the new extractor (`facts.yaml` carries the summary
   marker and predates the action). The agent analysed `treeview.test`
   correctly and ended with a valid ```` ```yaml ```` verdict
   (`nothing-to-do`, chronic s390x flake in gtk+3.0). `_extract_yaml` took the
   *first* fence — a bare one quoting the log line — parsed it as a string and
   fabricated `op: unknown`. Fixed by fail-closed `extract_action` (journal #6).

**Both runs were judged by Gemini 2.5, not by the session's chat model.**
`PMTRIAGE_MODEL` was unset, so opencode chose. **Models are now pinned by
default** (`config.DEFAULT_MODEL` and `DEFAULT_PATCH_MODEL` both `claude-opus-5.5`
after the 10-package comparison in journal #7; still independent tiers)
and every agent call records the model actually used (`opencode-default` if
opted out with `PMTRIAGE_MODEL=""`).

**Re-run 2026-09-26 on the frozen facts** (the package has since migrated):
Sonnet 5 and Opus 5.5 both returned `nothing-to-do` and both named the
SIGABRT. Opus found the decisive evidence — a 2026-09-23 16:06 retry with
51.0-1 in its triggers *passed*, after the facts snapshot — while Sonnet
argued from plausibility. The reference verdict is now `nothing-to-do`,
agreed, confirmed by outcome (`1b70240`).

### Known issues (next up)

- **Op vocabulary is not validated at parse time.** `extract_action` requires
  a non-empty string `op` but accepts any value; an invented op is caught
  only later, by `validate_action` at execute time. Deliberately left open —
  decide once the `parse`/op histograms show whether it happens.
- **Nothing checks the agent against its own evidence.** In the
  `adwaita-icon-theme` case a named failure went unexamined and nothing
  flagged it. A cheap structural check — every non-passing test in the summary
  must be accounted for in the report, or the verdict is `inconclusive` —
  would have caught it. See journal #3.
- **No reducer.** The dispatcher emits N independent actions per package with
  nothing combining them, so the AGENTS.md multi-reason rule ("never skip
  while another blocker stands") is structurally unenforceable.
- **`latest_result` coverage.** Many regression entries have no
  `latest_result`, so the cheapest deterministic filter isn't reaching all of
  the working set. Note that `unknown` is deliberately **not** treated as
  resolved — the history fetch failed, which is not the same as the test
  passing.
- ~~**`no-binaries` is unrouted.**~~ Fixed 2026-09-26: it is the
  all-arches form of `missingbuild` (`config.BUILD_REASONS`), so it now
  gathers build records and dispatches the build skills (mokomaze).
- **No agent safeguards.** The agent runs under `opencode run --auto`, which
  auto-approves every tool, with no timeout, no call budget, no restricted
  agent definition and no cap on Launchpad bug text placed in prompts. Log
  excerpts *are* now capped (12KB, `c7fbbd6`). Since pmtriage's skills
  genuinely need tools, containment matters more here than in frontdesk, not
  less — so running inside the VM is currently the only layer. See
  `doc/SANDBOX.md` and journal #2.
- **`retry-autopkgtest` — an open question, deliberately not answered.**
  `actions.WRITE_OPS` has no such op, which looked like an obvious gap when
  `adwaita-icon-theme` appeared to be a flaky test. With the real failure
  being a SIGABRT it is no longer clear a retry is even right. Decide this
  from several real cases, not from one that had been misdiagnosed.

### Stabilisation pass (2026-09-21/22)

Phase 11 landed unvalidated and left the tree red. Fixed:

- **Build artifacts untracked.** A commit had accidentally included 140 files of an
  unpacked `pkgbinarymangler-158` source tree plus its tarballs; history was rewritten
  to drop them (never pushed, so this was safe) and `.gitignore` extended to cover the
  sources `debug-build` unpacks into the project root. 8808 untracked files → 0;
  `.git` 3.4M → 824K.
- **`agy` backend dropped.** opencode is now the only orchestrator (`opencode run --auto`).
- **Dead cache invalidation fixed.** `outputs_up_to_date()` still globbed the removed
  `playbook/` dir, so editing a `SKILL.md` or `AGENTS.md` no longer re-triaged a package.
  Now driven by `config.knowledge_files()`.
- **Lint config pinned.** No ruff config existed anywhere; adopted the
  ubuntu-sponsoring-frontdesk house rule set and fixed the 62 findings it surfaced.
- **Tests repaired.** `test_actions.py` used the pre-Phase-11 `load_action()` API;
  `test_orchestrator.py` tested the removed opencode-JSON token accounting and the agy
  backend. 151 passing/12 failing → 185 passing.

### Design journal

`doc/design_journal.md` records *why* the current design is what it is, including
reasoning that turned out to be wrong. Entry #1 covers the findings/grouping work and
the fixture corpus; #2 records the agent-safeguard gap against frontdesk; #3 records the
first wrong verdict and why the evidence, not the model, caused it.

### Resolved since

- **Per-regression fan-out — fixed.** Autopkgtest regressions are now grouped into
  findings by trigger source (`findings.py`), with architecture as payload rather than
  identity. Non-`REGRESSION` and already-superseded entries are filtered deterministically.
  Across the working set this went from 288 agent calls to 34. When filtering leaves
  nothing, the dispatcher emits `op: nothing-to-do` itself rather than falling through to
  a misleading "no recognizable issues found".
- **Durability — addressed differently than planned.** `reports/` stays gitignored: it is
  a live working set, regenerated in seconds, and measurably perishable (35 of 47
  packages had migrated within three months; 6 more had moved to a new candidate version).
  What is durable instead is `corpus/` — see below.

## Fixture corpus (`corpus/`)

Committed, curated, and replayed by the tests. Each fixture is one real package at one
candidate version: frozen `facts.yaml` (+ `builds.yaml`), plus `expected.yaml` recording
the deterministic dispatch result, plus `NOTES.md` saying why it is kept.

```
./pmtriage corpus                      # list fixtures (+ which have a reference verdict)
./pmtriage corpus --promote <pkg>      # freeze the current report as a fixture
./pmtriage corpus --bless              # re-record golden files after an intended change
make bless                             # same

# Record what YOU concluded the package needed, independently of the model:
./pmtriage corpus --verdict <fixture> --op <op> --disagreed \
    --judged-model <model> --note "why the model was wrong"
```

Each fixture may carry a hand-written `verdict.yaml` alongside the generated
`expected.yaml`. They answer different questions: `expected.yaml` pins what the
*dispatcher* decides and is regenerated by `--bless`; `verdict.yaml` pins what a
*human* decided and is never generated or blessed. Only the second survives a change
of model, which is what makes it the reference for a verdict-eval run (journal #4).

**`agreed: false` is the valuable case.** A fixture where a model got it wrong, with
the reason recorded, is worth more than one where it agreed. Capture disagreements as
you work the live queue — that is where the reference set comes from, and losing them
is the mistake this project already made once.

21 fixtures cover all 18 distinct dispatch shapes (reasons × sub-verdict × routed skills),
plus three kept deliberately for their diagnostic value (`rich` grouping, `glib2.0`
fan-out, `acl` mixed verdict). Several are adversarial on purpose: `cracklib2` (56
entries, every one still RUNNING), `adwaita-icon-theme` (facts at 51.0-1 beside a
`builds.yaml` still describing 50.0-2), `bubblewrap` (37 entries, none a genuine
regression).

The value is reviewability: a dispatcher change shows up as a diff in `expected.yaml`
across every shape at once, before it is committed. Verified by injecting a regression
(treating `latest_result: unknown` as resolved) — three fixtures failed immediately.

## Earlier status: Phase 9 + optimisations — COMPLETE ✅

`make all` green: ruff + **185 pytest tests**.

### Phase 9 delivered

#### Full excuses support — any package can now be triaged
- `pmtriage package <name>` now uses the **full** proposed-migration excuses file
  (`https://people.canonical.com/~ubuntu-archive/proposed-migration/update_excuses.yaml`,
  xz-compressed despite the `.yaml` extension) rather than the by-team YAML.
- This means **any package stuck in proposed** can be triaged, not just team packages.
- `pmtriage team <name>` uses the **team-mapping JSON**
  (`https://static-reports.ubuntu.com/package-team-mapping.json`, `{team: [packages]}`)
  to get the package list, then intersects with the full excuses to find what's actually
  in proposed.
- The by-team YAML (`update_excuses_by_team.yaml`) is **completely dropped** — no longer
  fetched, parsed, or referenced.

#### Data sources (new)
| File | URL | Cache TTL | Purpose |
|------|-----|-----------|---------|
| `data/update_excuses_full.yaml` | full excuses URL (xz) | 6 h | all package data |
| `data/package-team-mapping.json` | team mapping URL | 24 h | team → package list |

#### Key implementation details
- Full excuses file is xz-compressed on the server; `fetch.ensure_fresh_full()` downloads
  and decompresses via `lzma` stdlib to `data/update_excuses_full.yaml`.
- `excuses.load_full_excuses()` uses plain `yaml.CSafeLoader` (no Python tags in full file).
- `excuses.find_package_in_full(data, pkg)` searches `data['sources']` list by `source` field.
- `excuses.entry_dictitems(entry)` is now trivial — full entries ARE the payload (returns entry).
- `excuses.load_team_mapping()` + `excuses.packages_for_team()` replace the old by-team parsing.
- `cmd_team` fetches both files then filters: `[p for p in team_packages if find_package_in_full(...)]`.

### 2026-06-24 session 1
- **Conclusion always shown** — `_print_conclusion()` prints action summary after every triage (fresh or cached).
- **Devel series hardcoded** — `config.DEVEL_SERIES = "stonking"`; removed 3s LP round-trip per run. Update manually each cycle.
- **Two-stage caching** — `facts_up_to_date` (facts vs excuses mtime) + `outputs_up_to_date` (report vs facts+playbook mtime). Write-if-different in `write_facts` preserves facts.yaml mtime when content unchanged.
- **`unsatisfiable-dep` playbook case** — new case + `unsatisfiable-binaries` extracted into facts.yaml.
- **Tag typo fixed** — `update-excuses` → `update-excuse` everywhere.
- **Ctrl-C handled cleanly** — no confusing chained exception dump.

### 2026-06-24 session 2
- **Autopkgtest enrichment (`atp_fetch.py`)** — deterministic prep now pre-fetches history
  results and log excerpts (in parallel, 8 workers) for each REGRESSION entry and embeds
  them in `facts.yaml` as `latest_result` + `failure_excerpt`. Eliminates the background-task
  issue in the agent's non-interactive mode that caused it to exit before writing files.
- **`playbook/autopkgtest.md` updated** — Steps 2b (history check) and 4 (log fetch) now
  say "use pre-fetched data from facts.yaml — do not make network calls."
- **`notes:` field in action.yaml** — orchestrator now populates a `notes:` list with
  lightweight follow-up tasks (tag a bug, request a rebuild, etc.) for **all** op types
  including `skip` and `nothing-to-do`. Shown in terminal output without `-v`.
- **Gate prompt** — for `file-bug` and `retry-build` ops, the CLI pauses and asks
  `Approve this action? [y/N]` before recording approval. Skipped when stdin is not a
  TTY (pipes/scripts). Reports print before the prompt.
- **`rules.md` + `AGENTS.md` updated** — new rule requiring `notes:` in action.yaml;
  action schema updated to document the `notes` field.
- 11 new tests for `atp_fetch.py` → 134 total.

### 2026-06-27 session (Phase 10d)
- **Graceful Orchestrator Error Handling** — Un-nested the `_triage_one` call out of the `except KeyError` block in `cmd_triage` to prevent confusing chained exceptions when `packages_for_team` fails to find a team. Updated `_triage_one` to explicitly catch `OrchestratorError` and gracefully print the message (e.g. `exit 1` due to quota limits) rather than bubbling up a stack trace.
- **`autopkgtest` Playbook Target Format Fix** — Corrected `playbook/autopkgtest.md` so that the generated target string follows the required LP API format (`ubuntu/+source/<package>`) instead of the invalid `<package> (Ubuntu)`.
- **Test Suite Updates** — Updated an outdated launchpadlib mock test (`test_file_bug_attachment_failure_still_returns_url`) that expected `file_bug` to return despite an attachment failure. The code was previously updated to raise `AttachmentPending`, and the test now correctly asserts on this exception. Total tests passing: 163.

### 2026-06-27 late-night session (Architecture Refactor Planning)
- **Playbooks to Skills**: Migrated all `playbook/*.md` files into standard Agent Skills (e.g., `skills/investigate-autopkgtest/SKILL.md`).
- **Global Rules**: `playbook/rules.md` was absorbed into `AGENTS.md`.
- **Python Dispatcher (Phase 11)**: `orchestrator.py` was refactored from generating a monolithic prompt to acting as a Skill Dispatcher. It now parses `facts.yaml` natively and invokes specific skills for *each* independent work item.
- **Batch Generation / Sequential Review**: The orchestrator batch-generates an array of actions (`actions: []` in `action.yaml`). The CLI human gate loops over them for sequential review and execution.
- **Future-proofing**: Validated that this unblocks future async state-machine tasks (like PPA uploads) strictly in Python, without requiring heavy frameworks like LangGraph.

### 2026-06-25 session
- **`arch-restriction-nbs` new case** — dep-wait on `architecture-is-*` virtual packages
  (e.g. `architecture-is-64-bit`) is now recognised as an intentional arch exclusion, not
  a transient dep-wait. New `sub-verdict: arch-restriction-nbs` in `builds.py`, new
  `playbook/arch-restriction-nbs.md`, `playbook/ftbfs.md` and `AGENTS.md` updated.
  Validated with aethersdr (armhf depwait on `architecture-is-64-bit` → `op: file-bug`
  against ubuntu-archive with `nbs` tag).
- 5 new tests → 139 total.

### Earlier phases validated (all committed)
- Phase 8 (LP writer + debug-build + debdiff): bubblewrap → bug filed + debdiff attached;
  pcsc-lite → retried i386/ppc64el.
- Phase 4 (NBS): cracklib2 → `op: file-bug` (ubuntu-archive).
- Phase 5 (retry-build): pcsc-lite → `op: retry-build`.
- Phase 6 (MIR): manpages → move-to-universe; fonts-font-awesome → MIR bug.
- Phase 7 (dependency-wait-deps): libportal → `dependency-wait-deps`.
- Phase 2 (FTBFS): acl→skip, bubblewrap→file-bug (with debdiff), libchewing→nothing-to-do.
- Phase 3 (autopkgtest): libpsl → `nothing-to-do` (transient LXD fluke).

## How to run

```sh
cd pmtriage
export PATH="$HOME/.cargo/bin:$PATH"   # only needed so the agent can reach lpcli
./pmtriage <name>            # triage a package or team (auto-detected)
./pmtriage execute <name>    # replay reports/<name>/action.yaml (y/N gate)
./pmtriage execute <name> --yes  # skip prompt
./pmtriage <name> -v         # -v/--verbose: progress to stderr
./pmtriage <name> -f         # -f/--force: re-run even if up to date
./pmtriage <name> --refresh  # force re-download of excuses cache
./pmtriage corpus            # list the committed fixture corpus
./pmtriage corpus --promote <pkg>   # freeze a report as a fixture
./pmtriage corpus --bless    # re-record golden files (review the diff!)
./pmtriage corpus --verdict <pkg> --op <op>   # record a human reference verdict
./pmtriage metrics           # what the bot has done, and what it cost
./pmtriage metrics --snapshot        # record what is stuck in proposed right now
./pmtriage metrics --export <dir>    # lift the history out of a disposable VM
make all                     # ruff + pytest
```

**Metrics live in `~/.cache/pmtriage/metrics/` (`PMTRIAGE_METRICS_DIR` to
override), not in VCS, and are *not regenerable*.** `runs.jsonl` is appended
once per triage run and once per human gate; `population.jsonl` holds
archive-wide snapshots. Wiping a sandbox VM loses the history permanently, so
`--export` before recreating one — it is idempotent, so exports from
successive VMs accumulate rather than clobber. Only counts, enums and
identifiers are recorded; never log excerpts or agent prose. See journal #5.

`<name>` is auto-detected: if it matches a team in the package-team mapping,
all of that team's packages currently in proposed are triaged; otherwise it is
treated as a source package name.

LP auth: first `./pmtriage execute` on a write op opens a browser for OAuth.
Creds cached at `~/.cache/pmtriage/credentials`.

Backend: `opencode` only (`opencode run --auto`). The `agy` backend and the
`PMTRIAGE_ORCHESTRATOR` switch were dropped once model quota stopped being a
constraint. Models are pinned by default and swappable via `--model` / `PMTRIAGE_MODEL`
and `--patch-model` / `PMTRIAGE_PATCH_MODEL` (independent; see `config.py`).

## Key design decisions (already settled — don't relitigate)

- **Full excuses file** is the single source of truth for all package data. By-team YAML
  is gone. Team membership comes from the team-mapping JSON.
- **launchpadlib for the deterministic scripts** (reads + approved writes via `pmtriage execute`).
  `lpcli` is the **LLM agent's tool only** for its own LP queries during a run.
- **`action.yaml` is structured/op-based** (`op: skip` / `nothing-to-do` / `file-bug` /
  `retry-build`), not free text — `execute` can replay deterministically.
- **debug-build triggers for ALL reportable FTBFS** — even known failures may have
  upstream/Debian fixes. Local patch generation is currently **DISABLED** pending a sandboxed build environment.
- **Full upstream URLs in bug bodies** — never short hashes.
- **Never let prose carry a decision.** `op` and its typed fields are the
  contract; bodies and reports are for humans. This keeps actions mechanically
  comparable, which is what makes a model swap measurable rather than a leap of
  faith (journal #4).

## Layout / where things live

- `pmtriage` — main CLI (`package` / `team` / `execute`).
- `scripts/pmtriage_lib/` — `config`, `excuses`, `launchpad` (reads + writes),
  `facts`, `builds`, `buildlog`, `fetch`, `prep`, `atp_fetch`, `actions`, `orchestrator`, `status`.
- `skills/` — Extensible Agent Skills containing `SKILL.md` for specific tasks (`investigate-autopkgtest`, `investigate-ftbfs`, `report-mir`, etc.).
- `AGENTS.md` — Agent's global rules and standing instructions.
- `reports/<pkg>/` — `facts.yaml`, `builds.yaml`, `report.md`, `action.yaml`. Gitignored:
  this is the live working set, cheap to regenerate and perishable.
- `corpus/<pkg>_<version>/` — committed fixtures: frozen `facts.yaml`/`builds.yaml`,
  golden `expected.yaml`, and `NOTES.md`. Promoted deliberately, never as a side effect
  of a run. `make clean` does not touch it.
- `data/` — `update_excuses_full.yaml`, `package-team-mapping.json` (gitignored).
- `tests/` — fixture-driven; launchpadlib + executor stubbed (no real LP calls).

## Next steps — resume here

State as of 2026-09-26: parser fail-closed (#6), models pinned to Opus 5.5
after a 10-package Sonnet/Opus comparison (#7 — read its second postscript:
the headline scoring was overturned), 23 fixtures with 3 reference verdicts,
two of them disagreements (`gprbuild`, `rust-libadwaita`).

**In priority order:**

1. ~~**Baseline-history fact.**~~ Done: each regression carries
   `history-summary` with `baseline: never- / sometimes- /
   always-fails-without-candidate / no-baseline`, judged over a 20-run
   window (#7, both postscripts). A newest-run baseline misled both a model
   and the reviewer on a flaky test; the gprbuild reference was wrong and is
   now `nothing-to-do`. **Same-error check done** (#8): when the baseline
   fails, prep compares failure signatures with the newest failing run
   without the candidate → `same-failure-without-candidate`
   (`same-` / `partly-same-` / `different-failure` / `not-compared`).
   Candidate for later: let `same-failure` decide `nothing-to-do` in Python
   once fixtures confirm it.
2. ~~**Reducer across findings.**~~ Done (#9): findings whose logs share a
   failure line merge into one agent call before dispatch (gprbuild 3 → 1),
   and `file-bug` proposals sharing a target are flagged at the gate. The
   multi-reason rule is now enforced by `reduce.py` (#10): `action.yaml`
   carries a package-level `summary` (combined op, per-reason ops,
   `unaddressed` reasons, `complete`).
3. ~~**Run timeout.**~~ Done (#10): 600s triage / 1800s debug-build, whole
   process group killed, `parse: timeout` placeholder. Rest of journal #2's
   list still open: restricted agent, tripwires, budgets, untrusted-text
   caps, debug-build gate.
4. ~~**Token accounting.**~~ Done (#10): per-call `cost`/`tokens` read from
   opencode's session DB via a unique `--title`, sub-agents included.
   `./pmtriage metrics` now shows real numbers. debug-build calls are not
   yet accounted.
5. **Evidence-accountability check** — every non-passing test in the facts
   must appear in the report, or the verdict is `inconclusive` (#3).
6. **Verdict-eval harness + per-action provenance.** Now worth building:
   the method in #7 (same frozen facts, both models, ops diffed, cost from
   the session DB) is the prototype, and there are references to diff
   against. Grow the references by working the live queue.

Keep running `./pmtriage metrics --snapshot` occasionally, and
`./pmtriage metrics --export <dir>` **before recreating the VM**.

**Older backlog (unchanged):**
1. **`unsatisfiable-dep`** — skill added; validate with libheif re-triage.
2. **`failed-to-upload`** — `sub-verdict: failed-to-upload`; no live example yet.
3. **Dropped architecture** — ✅ done (`arch-restriction-nbs`).
4. **`pmtriage team` batching/parallelism.**
5. **Sandboxed build environment** — for re-enabling AI-driven FTBFS patch generation.

## Notes / gotchas

- Full excuses file is xz-compressed on the server (despite `.yaml` extension); always
  decompress with `lzma` before parsing.
- The full file has `{generated-date, sources: [{source, excuses, policy_info, ...}]}`
  with no `data.dictitems` wrapper — entries ARE the payload.
- `entry_dictitems()` is now trivial (identity); kept for API consistency with `facts.py`.
- `debdiff` exits 1 when there are differences (normal — pipe to file or ignore exit code).
- `EDITOR=true quilt refresh` avoids opening a text editor non-interactively.
- `update-maintainer` must be run before `debuild -S`; otherwise `dpkg-source` rejects source.
- Upstream URL lives in `debian/copyright` DEP-5 `Source:` field, not `debian/control` `Vcs-Git`.
- `lpcli` at `~/.cargo/bin` is anonymous — fine for reads; LP writes use launchpadlib auth.
- bubblewrap workdir at `/tmp/pmtriage-debdiff/` left intact for PPA test upload.
- The agent's non-interactive mode can exit before spawned background tasks (curl)
  complete → always pre-fetch data in the deterministic step.
- `policy_info["update-excuse"]` is a dict like `{"verdict": "PASS", "123456": {...}}`;
  iterate with `isdigit()` guard to skip the non-numeric `"verdict"` key.
- `age.current-age` (float) and `generated-at` change every run → excluded from
  write-if-different comparison via `prep._VOLATILE_FACTS`.
- `DEVEL_SERIES = "stonking"` in `config.py` — update manually at cycle start (~every 6 months).
- `facts unchanged ... (mtime preserved)` means the *content* matched, which also happens
  when the checkout predates a change to fact-gathering. It is not proof that `-f` picked
  up new code — verify the commit (`doc/SANDBOX.md`).
- `opencode` exits **0** when its backend fails, and prints an error payload that is valid
  YAML. `extract_action` classifies it as `parse: backend-error` and records no verdict.
- `op: agent-output-invalid` in `action.yaml` means *no verdict*; the raw reply is in
  `report.md`. It is never executable and never cached — just re-run.
