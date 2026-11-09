# Reuse audit: what carries over to pmtriage-next

Ticket: [06-reuse-audit](../issues/06-reuse-audit.md). Audited at commit `4b7985f`.
Sources are the code itself, the test suite (`python3 -m pytest tests/ -q`: 512 passed, 13 s),
the committed `corpus/`, and two local, read-only data files: the cached excuses snapshot
of 2026-09-30 (629 sources) and the run history in `~/.cache/pmtriage/metrics/runs.jsonl`
(65 runs). Nothing was fetched from the network, and no Launchpad or model call was made.

Three kinds of statement appear below and are marked: **measured** (run against the local
snapshot), **read** (from the code), and **inferred** (my reading, to be confirmed).

## Summary

1. **About half the code carries over, and it is the half with the most tests.** The parsers
   and classifiers (`facts.py`, `builds.py`, `buildlog.py`, `debian.py`, `revdeps.py`,
   `findings.py`, the parsing half of `atp_fetch.py`) are pure functions over data with
   injectable fetchers. They need Pydantic models in place of dicts, not a rewrite.
2. **What is tied to the agent or the file layout is concentrated in four places**:
   `orchestrator.py`, `usage.py`, the `pmtriage` CLI script, and the mtime/caching half of
   `prep.py`. These are dropped or rewritten. All ten `skills/*/SKILL.md` stop being
   runtime inputs; three of them become the bug-body templates.
3. **Two of the seven alpha cases are already decided without a model** (arch-restriction
   NBS detection, and the FTBFS regression check). Three more are detected but still call
   the agent to restate a conclusion the facts hold (dependencies only, bug already linked,
   Debian removal). MIR is detected but its real decision (MIR versus move-to-universe)
   has no facts behind it yet.
4. **The plain NBS rule is not safe to automate as written.** Both NBS fixtures in the
   corpus look like publication lag on riscv64, not dropped binaries. This is the most
   important finding for the alpha; see answer 1.
5. **No dedupe exists in code**, and a filed bug's number is never stored. Re-running
   `pmtriage execute -y` files the same bug again. Dedupe today is an instruction to the
   agent.
6. **Fact gathering is per package and serial.** The largest single cost is avoidable: the
   13 MB excuses file is re-parsed for every package (3 s each, measured). Fixing that and
   skipping the autopkgtest enrichment puts a full run within reach; see answer 2.
7. **`metrics.py` is a usable run log, not a decision record.** It has no facts, no filing
   condition, no bug number, and its `sub-verdict` field has never been written.

## Module verdicts

Verdict key: **keep** = as is apart from types; **change** = keep with the stated changes;
**drop** = not part of the alpha (some return in stage 2).

### `scripts/pmtriage_lib/`

| Module | Verdict | Reason |
|---|---|---|
| `excuses.py` | change | Loader and team mapping are fine. Replace `find_package_in_full` (linear scan, called per package) with one pass over `sources`. `entry_dictitems` is a no-op left from an older format. |
| `fetch.py` | change | Download and xz handling carry over. Freshness is by file mtime (`is_fresh`); the new run should record the excuses `generated-date` instead. `urlopen` has no timeout (lines 27, 58). |
| `facts.py` | change | The core seam. `build_facts`, `_component_mismatches`, `_unsatisfiable_binaries`, `_linked_bugs`, `_autopkgtest_summary` are pure and well tested. Becomes the Pydantic facts model. It drops excuses keys the alpha needs: `old-binaries`, `component`, `hints`, `detailed-info`. `_strip_html` is defined twice. |
| `builds.py` | change | `get_builds` and `classify_builds` are the best asset for the alpha: ten sub-verdicts, regression check, injectable client. `BuildRecord` is already a dataclass. The `nbs` branch (line 207) needs a stricter rule; see answer 1. |
| `buildlog.py` | change | Signature matcher and `trim` carry over for the FTBFS "unmet build-dependency" gate. `fetch_log` has no timeout and reads the whole log into memory (line 88). |
| `debian.py` | keep | Pure parsers with an injected fetcher, tri-state on failure (`status: unknown`, never guessed). Only the per-package call pattern needs thought at scale. |
| `revdeps.py` | keep | Parses `reverse-depends` with `lookup-ok` / `clean` guards that came from real mistakes (journal #11). Shells out, so the host needs `ubuntu-dev-tools`. |
| `findings.py` | drop for alpha | Groups autopkgtest regressions into findings. Pure and good, but autopkgtest is not an alpha case. Returns in stage 2. |
| `atp_fetch.py` | drop for alpha | Same. The parsing half (`parse_history`, `summarise_history`, `failure_signature`) is reusable later; the fetching half is the heaviest network user in the code. |
| `prep.py` | change (split) | Keep: the FTBFS gating in `write_builds` (lines 388–425: no build log means infra, unmet build-dep is not reportable, judged per arch), `_rmadison_removal_pockets`, `add_debian_facts`. Drop: `facts_up_to_date`, `outputs_up_to_date`, `_strip_volatile`, `is_reportable_ftbfs`, and all YAML writing; these are the per-package file layout. `_lpcli_bug_search` scrapes a CLI table and should become a `launchpadlib` search. |
| `orchestrator.py` | drop, salvage one function | `build_dispatcher_tasks` (line 361) is the existing case router and the starting point for the new one. Everything else is the opencode harness: `_run_agent`, `build_cmd`, `extract_action`, `parse_agent_output`, `run_orchestrator`, `run_debug_build`. |
| `reduce.py` | change | `summarise` and `apply_removal_precedence` encode two rules the new design still needs (never report a package as covered while another reason is unaddressed; a removal sets other proposals aside). Re-key from skill names to cases. |
| `actions.py` | change | The op vocabulary and `REQUIRED_FIELDS` become Pydantic models, which removes `validate_action`. `INVALID_OP` exists only for unparsed agent replies. `subscribe` and `attach-patch` are declared write ops with no writer wired. |
| `launchpad.py` | change | Keep `file_bug` (core of the writer), `bug_show`, `_extract_series_tasks`, the anonymous client. Change the authenticated client and add search; see answer 4. Drop for alpha: debdiff attachment, `retry_builds`. `devel_series()` exists and is never called. |
| `metrics.py` | change | `append` / `read` / `export` and `population_stats` carry over as the run log and the denominator. Not a decision record; see answer 3. |
| `corpus.py` | change | Fixture layout (`<pkg>_<version>/`), `promote`, `bless` and the `verdict.yaml` idea carry over. `dispatch_snapshot` pins skill names and prompt prose; it should pin case and typed output instead. |
| `usage.py` | drop | Reads opencode's SQLite session store. Nothing to reuse without opencode. |
| `config.py` | change | Keep URLs and `BUILD_REASONS`. Drop model names, agent timeouts, `knowledge_files`, and the `reports/<pkg>/` path helpers. `DEVEL_SERIES = "stonking"` is hardcoded (line 42) although `AGENTS.md` says it is queried live. |
| `status.py` | keep or replace | A 30-line stderr logger. Harmless; `logging` would do the same. |

### Everything else

| Item | Verdict | Reason |
|---|---|---|
| `pmtriage` (CLI, 788 lines) | drop, rewrite | Built around one package, three mtime-gated stages, and `input()` prompts. The `metrics` and `corpus` subcommands can be ported; `_action_summary` is a reasonable dry-run renderer. |
| `scripts/build_facts.py`, `fetch_excuses.py`, `list_team_packages.py` | drop | Already dead: they reference `config.EXCUSES_PATH`, `fetch.fetch`, `excuses.load_excuses`, none of which exist. |
| `corpus/` (25 fixtures) | keep inputs, regenerate goldens | `facts.yaml` and `builds.yaml` are real snapshots covering every sub-verdict the alpha needs. `expected.yaml` records skills and agent-call counts and must be regenerated. Fixtures lack the raw excuses entry, so fields the facts builder dropped cannot be recovered from them. Only 4 of 25 have a human `verdict.yaml`. |
| `tests/fixtures/` | keep | Captured madison, tracker, BTS, `reverse-depends` and autopkgtest history pages. `excuses_sample.yaml` is the old by-team format. |
| `skills/investigate-nbs`, `-arch-restriction-nbs`, `-ftbfs`, `report-mir`, `-debian-removal` | change into templates and rules | The "Action template" sections are the bug texts. The decision logic becomes code. |
| `skills/investigate-bug-already-linked`, `-dependencies-only`, `-unsatisfiable-dep` | drop, becomes rules | Each is a few lines of decision logic over fields that already exist. |
| `skills/investigate-autopkgtest`, `debug-build` | drop for alpha | Stage 2 and the investigation layer. |

### Tests

Counts are test functions (387); parametrisation brings the suite to 512.

| Tests | Count | Verdict |
|---|---|---|
| `test_facts`, `test_builds`, `test_buildlog`, `test_debian`, `test_revdeps`, `test_reduce` | 115 | keep; adjust for typed inputs |
| `test_findings`, `test_atp_fetch` | 67 | keep for stage 2 |
| `test_launchpad`, `test_actions` | 43 | keep the `file_bug`, series-task and validation tests; drop debdiff and retry tests for alpha |
| `test_metrics`, `test_metrics_report` | 47 | keep the storage tests; the report tests follow the new summary format |
| `test_corpus`, `test_corpus_lib` | 32 | keep the mechanism; goldens change |
| `test_prep` | 9 | keep (FTBFS gating, removal pockets) |
| `test_orchestrator` | 56 | keep about 20 routing tests (lines 174–352, 655–690); drop the rest (opencode command, reply parsing, timeouts, session usage) |
| `test_cli`, `test_usage` | 18 | drop |

`tests/conftest.py` redirects the metrics directory for every test; keep that habit for the
new state store.

## 1. Do the facts identify each alpha case without a model?

| Case | Field | Set by | Decided in code today? | Judgement still left to the agent |
|---|---|---|---|---|
| Arch-restriction NBS | `builds.yaml` `classification.sub-verdict: arch-restriction-nbs` | `builds.classify_builds` (line 204), `_is_arch_restriction_dep` | Yes, and solidly: Launchpad's own `dependencies` string on a `Dependency wait` build, all tokens `architecture-is-*`. Title, pockets, changelog entry and reverse-depends are also pre-computed (`prep.write_builds`, lines 427–468). | Reading the pre-fetched bug list for a duplicate. Extracting binary names from the excuse text. Filling the template. |
| NBS | `sub-verdict: nbs` | `classify_builds` line 207: missing arches, at least one success, nothing building | **Not reliably.** See below. | Dedupe search with `lpcli`. Extracting binary names. No reverse-depends is gathered for this case. |
| Regressing FTBFS | `sub-verdict: ftbfs`, `regressions`, `reportable-ftbfs` | `classify_builds` (regression check against release builds), then `prep.write_builds` gating | Yes. Three look-alikes are already excluded in code: pre-existing failure, no build log, unmet build-dependency (per arch). | Dedupe search. Everything in `debug-build`, which the alpha does not need. |
| MIR / component mismatch | `component-mismatches` | `facts._component_mismatches`, regex on "X/arch in main cannot depend on Y in universe" | Detection yes. Decision no. | MIR dedupe (`--tag mir` on the dependency). Is the binary new? Does anything in main need it? Move-to-universe versus MIR. Why the dependency was added. None of these has a fact. |
| Bug already linked | `linked-bugs` | `facts._linked_bugs` from `policy_info.update-excuse` | Detection yes. The dispatcher still calls the agent to say "skip". With `--recheck-bugs`, `targets-devel-series` is computed (`_recheck_evidence`) but the verdict is left to the agent. | Whether the linked bug covers the current blocker. |
| Dependencies only | `reasons`, `dependencies.blocked-by` | `facts.build_facts`; routed at `orchestrator.py` branch 6 | Detection yes, but the branch fires on any package with `depends` and no mismatch, not on "only `depends`". The agent is called to confirm. | Nothing real. |
| Debian removal | `debian-status.status`, `reverse-depends` | `debian.debian_status`, `prep.add_debian_facts` | Detection yes. Removal precedence is in code (`reduce.apply_removal_precedence`). | Dedupe search. For `removed-from-testing`: whether Debian's reasons apply to Ubuntu. The journal says this mapping "needs real cases before it can be trusted" (#11). |

**The NBS rule.** Both corpus fixtures with `sub-verdict: nbs` (`cracklib2_2.9.6-5.3`,
`libheif_1.23.3-1`) show the same shape (read): riscv64 is `Successfully built` on
Launchpad a few hours before the snapshot, the package is "0 days old", and the excuse
lists *every* binary of the source as missing on riscv64 only. A source that dropped a
binary would not lose all its binaries on one architecture. My reading (inferred) is that
the build finished after britney's run or the binaries were not yet published. Filing these
automatically would send archive admins removal requests for binaries that are about to
appear.

Two things in the raw excuses would give a real rule, and `facts.py` drops both (measured
on the 2026-09-30 snapshot):

- The `old-binaries` key (`{old-version: [binary, ...]}`), present on all 278
  `missingbuild` sources. It holds the binary names as data, so no model and no regex over
  the excuse text is needed.
- The line "old binaries left on *arch*: ..." with reason `cruft` (1 source, `eclib`). This
  is britney saying the architecture has new binaries and some old ones remain, which is
  the NBS situation. `cruft` is not routed anywhere today (`ROUTED_REASONS`,
  `orchestrator.py` line 30).

A candidate rule for [the case catalogue](../issues/01-case-catalogue.md) to confirm against
britney's source: NBS when an architecture has a successful build of the candidate and the
binary is not among that build's outputs; or when the missing architecture has no build
record at all for the candidate (the source stopped building there). A successful build
newer than the excuses `generated-date` is transient, not NBS.

Other points that affect the alpha:

- **MIR tasks are per (binary, dependency) pair**, so two binaries needing the same
  universe package produce two proposals. On the snapshot the three mismatches are all
  distinct, so this has not bitten yet.
- **MIR bugs are filed against the dependency**, not the blocked package, so britney will
  not show them as a linked bug on the blocked package. Linked-bug detection cannot be the
  dedupe for this case.
- **`rc-bugs` are treated as linked bugs** (`facts._linked_bugs`). Those are Debian bug
  numbers. The lists were empty in the snapshot, so this is latent.
- **`block` is unrouted** and appeared on 64 of 629 sources (freeze hints). The alpha should
  decide whether a blocked package is worth a bug at all.
- **Volume** (measured, 629 sources): `missingbuild` 278, `no-binaries` 92, linked bugs 71,
  `depends` 60 (20 with `depends` as the only reason, 37 with unsatisfiable binaries),
  component mismatch 3, `cruft` 1. 408 sources have more than one reason.

## 2. Network cost of fact gathering

Per package, as coded (read; `prep.write_facts` unless stated):

| Trigger | Calls |
|---|---|
| Always | Re-parse the whole excuses YAML (line 259). 1 madison request (`debian.debian_status`). |
| Source exists in Debian | 1 BTS `pkgreport.cgi?src=` page (`debian.debian_bugs`). |
| Not in testing | 1 tracker page, plus up to 2 news pages. |
| Removed from Debian or testing | 2 `reverse-depends` subprocesses, 60 s timeout each. |
| `missingbuild` or `no-binaries` | Launchpad, anonymous: distribution, archive, series, `getPublishedSources` and `getBuilds` for the candidate, then the same again unscoped for the release version. At least 9 round trips; more when the old version is published in several series. |
| Sub-verdict `ftbfs` | 1 full build log per regressing architecture, no timeout. |
| Sub-verdict `arch-restriction-nbs` | 2 `reverse-depends`, 1 `lpcli bug search`, 2 `rmadison`, 1 `curl` to changelogs.ubuntu.com. |
| Any autopkgtest `REGRESSION` | Per (trigger, arch) entry: 1 history page, 1 log, sometimes 1 baseline log. 8 threads within a package. |
| `--recheck-bugs` | 2 Launchpad calls per linked bug. Off by default. |

Once per run: the excuses download (xz) and the team mapping.

**Cost over all of proposed.** Measured on the 629-source snapshot; the ticket's 1,300 is
roughly double. Request times are estimates, not measurements.

| Item | 629 sources | About 1,300 |
|---|---|---|
| Excuses re-parse, 3.0 s each (measured) | 31 min of CPU | 1 to 2 h |
| Madison | 629 | 1,300 |
| BTS pages | up to 629 | up to 1,300 |
| Launchpad build queries (370 sources, 59%) | 3,300 to 4,400 | 7,000 to 9,000 |
| Autopkgtest pages and logs (852 entries on 159 sources; 747 distinct history pages, 786 distinct logs) | 1,500 to 2,400 | 3,000 to 5,000 |

At a guessed half second per request, serial, the current code would take three to four
hours for 1,300 sources. Building facts for all 629 entries from one parsed file took
0.1 s (measured).

**What would not scale:**

1. **Re-parsing the excuses per package** (`prep.py` line 259, with a linear scan in
   `excuses.find_package_in_full`). Parse once.
2. **Autopkgtest enrichment runs whenever a regression exists** (line 278), whether or not
   any case uses it. `curl` alone has 74 regression entries. The alpha has no autopkgtest
   case and should skip it entirely.
3. **No reuse across runs.** Skipping work depends on file mtimes in `reports/<pkg>/`.
   Build records only change when the candidate version or its build states change, so a
   state store keyed on (package, candidate version) would make most runs after the first
   cheap.
4. **Serial, no retry, no back-off, no rate limit.** A failed build query is logged only
   under `-v` and swallowed (line 316), leaving a stale `builds.yaml`; the journal records
   this mis-routing a package (#1, "Incidental findings").
5. **Failures look like answers in places.** `_lpcli_bug_search`, `_rmadison` and
   `_changelog_entry` return empty on any error. For an unattended filer, "search failed"
   must not read as "no existing bug". `debian.py` and `revdeps.py` already get this right.
6. **Per-package madison and BTS requests** against Debian services. Debian status is only
   needed for the removal case; a bulk source (the journal mentions `Sources.xz` indexes,
   #11) or a query only for packages already failing some other way would cut this.
7. **Subprocess tools** (`lpcli`, `rmadison`, `curl`, `reverse-depends`) add host
   dependencies and, for `lpcli`, a second Launchpad credential.
8. **Two `urlopen` calls without a timeout** (`buildlog.py` line 88, `fetch.py` lines 27
   and 58). One hung connection stops an unattended run.

For the alpha alone (no autopkgtest, no BTS, parse once, reuse the distribution and archive
objects) a cold run is about 5 Launchpad calls for each source with a build reason: roughly
4,000 calls at 1,300 sources, and a small fraction of that on later runs.

## 3. What already works as a decision record or run history

**`metrics.py`: a run log.** Two append-only JSONL files under `~/.cache/pmtriage/metrics/`
(outside the repository, not regenerable; `export` merges copies).

- `runs.jsonl`, one line per package run: `schema`, `ts`, `package`, `candidate-version`,
  `devel-series`, `pipeline-commit`, `reasons`, `sub-verdict`, `duration-s`, `outcome`,
  `counts`, `package-op`, `unaddressed`, and `tasks[]` with `skill`, `op`,
  `resolved-without-agent`, `parse`, `verdict-source`, `model`, `exit-code`, `duration-s`,
  `tokens`, `cost`, `sessions`.
- A second record kind, `kind: gate`, written by `pmtriage execute`: `decisions[]` of
  `{op, decision}`.
- `population.jsonl`, one line per archive snapshot: counts of sources, reasons, multi-reason
  and unroutable sources.

What it gets right and should be kept: append-only; a schema number; the pipeline commit on
every record; a deliberate rule that no untrusted free text is stored; a write failure never
costs a result; tests cannot touch the real file.

What it lacks as a decision record:

- No facts or input hash, so a decision cannot be replayed or explained from the record.
- No bug number, no link between a decision and what was filed, no filing condition.
- No run identifier; records are per package and cannot be grouped into one run over
  proposed.
- `sub-verdict` is a parameter of `record_run` that the CLI never passes
  (`pmtriage` `_record_run`). All 65 local records have it null (measured).
- No gate record exists locally (measured), and the local file holds no
  `population.jsonl`. The gate path has not been exercised on this machine.
- JSONL cannot answer "is there an open bug we filed for this package?" without a scan.

**`corpus.py`: an evaluation set in embryo.** One directory per package and candidate
version holding frozen inputs (`facts.yaml`, `builds.yaml`), a generated golden
(`expected.yaml`) and an optional hand-written `verdict.yaml` (`op`, `target`, `tags`,
`agreed`, `judged-model`, `date`, `note`). `compare_verdict` checks only `op`, `target` and
`tags`, on purpose. The split between "what the code decided" and "what a human says was
right" is the part to carry into the new record. The journal deferred a fuller decision
record (#1) because nobody would read it; unattended filing changes that argument.

**`usage.py`:** token and cost totals read from opencode's database. Not a record; drop.

**`action.yaml`** is the closest thing to a per-decision record (op, target, title, body,
tags, and a package `summary` from `reduce.summarise`), but it is overwritten on every run
and never updated after a write.

## 4. The Launchpad writer

**Assumes an interactive human:**

- `launchpad._auth_client` (line 56) uses `Launchpad.login_with`. Without a valid
  credentials file it starts the browser authorisation flow and waits. A bot needs
  credentials supplied as configuration and a client that fails instead of prompting.
- The approval gate: `pmtriage` `_gate_prompt` (line 113) returns False when stdin is not a
  terminal, so nothing is written from a timer today. `cmd_execute` (line 376) prompts with
  `input()` unless `--yes` is given. `--yes` is the only non-interactive path, and it has
  no policy, no scope and no dry-run.
- Errors go to a person at a terminal. `LaunchpadError` and `AttachmentPendingError` are
  not caught by `actions.execute_action` or the CLI, so a Launchpad failure is a traceback.
- The debdiff path edits local files (`_substitute_todo`) and labels attachments
  "generated by GitHub Copilot". Investigation-layer material; out of the alpha.

**Would misbehave unattended:**

- `file_bug` (line 154) is three separate writes: create, set tags, subscribe. A failed
  subscription is only a Python warning (line 184). For NBS and removal bugs the
  `ubuntu-archive` subscription is the point of the bug.
- `file_bug` returns the web link and nothing stores it. `action.yaml` is not marked as
  executed and the metrics gate record holds only `{op, decision}`.
- `_load_lp_target` builds URLs from a hardcoded production base (line 23) even when
  `PMTRIAGE_LP_SERVICE` points at staging. A staging run would try to load production URLs.
- `actions.py` accepts any `target` and any `subscribers`. There is no allow-list, no cap
  on bugs per run, and no check that tags include `update-excuse`.

**Checks against filing the same bug twice:** none in the writer. What exists around it:

| Mechanism | Where | Limit |
|---|---|---|
| Linked bug on the excuse leads to `skip` | `facts._linked_bugs`, then the agent | Works only after britney's next run sees the tag, and only for bugs on the blocked package (not MIR bugs). |
| Dedupe search | Skill text; the agent runs `lpcli bug search` | A model judgement. Not in code. |
| Pre-fetched bug list | `prep._lpcli_bug_search`, arch-restriction NBS only | Returns id and title to the agent; empty on any error. |
| Same target twice in one run | `orchestrator.flag_duplicate_bugs` (line 682) | Adds a note for the reviewer; does not merge or block. |
| Result cache | `prep.outputs_up_to_date` | Stops the agent re-running. Does not stop `execute` re-filing. |

So running `pmtriage execute -y <pkg>` twice files two bugs (read). The new writer needs
its own record of filed bugs, keyed on case, package and filing condition, checked before
every write, plus a Launchpad search for bugs filed by others. That is the subject of
[dedupe and bug lifecycle](../issues/04-dedupe-and-bug-lifecycle.md) and
[the decision record](../issues/03-decision-record-and-state-store.md).
