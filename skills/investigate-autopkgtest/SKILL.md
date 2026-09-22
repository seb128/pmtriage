---
name: investigate-autopkgtest
description: Triage playbook for autopkgtest
signature: reasons contains "autopkgtest"
---

# Autopkgtest regression

## Signature

`reasons` includes `"autopkgtest"`. The `autopkgtest.counts` and
`autopkgtest.regressions` sections of `facts.yaml` describe which
reverse-dependency tests failed when this candidate was co-installed in the
test environment.

## Key concepts

| Result | Meaning | Blocks migration? |
|---|---|---|
| `REGRESSION` | Was passing before, now fails. The only truly blocking result. | **Yes** |
| `ALWAYSFAIL` | Was already failing before this candidate arrived. Britney ignores it. | No |
| `OLD_PASS` | Passed with an older version of the trigger, not the current one. Comparison data. | No |
| `PASS` / `NEUTRAL` | Fine. | No |
| `RUNNING` / `RUNNING_ALWAYSFAIL` | Test still in progress. | Wait |

The `trigger` field in each `regressions` entry is `<testpkg>/<version>` — the
**package whose tests were run** (not necessarily the candidate itself). A
trigger of `<testpkg>/unknown` means a background run with no specific version.

## Facts to gather

1. `autopkgtest.counts` — totals per result type.
2. `autopkgtest.regressions` — non-PASS entries; focus on `result: REGRESSION`.
3. `linked-bugs` — a covering linked bug short-circuits everything (→ `skip`).

## Decision logic

### Step 0: Linked bug?

Apply the rules in `AGENTS.md` linked-bug check first. If a covering linked bug
exists → `op: skip`.

### Step 1: Any genuine REGRESSION?

Look at `autopkgtest.counts`. If there is no `REGRESSION` key (or count is 0):
- All non-PASS results are `ALWAYSFAIL`, `OLD_PASS`, or `RUNNING`.
- Britney does not block on these; the package may be stuck for a transient
  reason or waiting for a pending test run.
- → `op: nothing-to-do` (state that all failures are pre-existing or pending,
  not regressions introduced by this candidate).

### Step 2: Identify the REGRESSION entries

From `autopkgtest.regressions`, collect entries with `result: REGRESSION`.
For each note:
- `trigger` — which package's tests are failing (e.g. `curl/8.18.0-1ubuntu2`).
- `arch` — which architecture(s).
- `log` — the log URL (gzip-compressed).

### Step 2b: Check the test history for more recent results

Each regression entry in `facts.yaml` already has a `latest_result` field
populated by the deterministic prep step (the prep tool fetched the history
page before the orchestrator ran). Do **not** re-fetch the history URL.

| `latest_result` | Meaning |
|---|---|
| `pass` or `neutral` | The regression has been resolved by a more recent run; no action needed → `op: nothing-to-do` (note: "resolved by subsequent run"). |
| `running` | A retry is already in progress; wait → `op: nothing-to-do` (note: "retry in progress, check again later"). |
| `fail` or `unknown` | Regression still current; continue to Step 3. |

### Step 3: Self-regression vs consumer regression

- **Self-regression** — `trigger` starts with `<package>/`: the candidate's
  own autopkgtest regressed. Clearest signal.
- **Consumer regression** — `trigger` is a different package: the candidate
  is breaking a consumer's tests. May require fixes in either the candidate
  or the consumer.

Both are genuine regressions that need investigation.

### Step 4: Analyse the log

Each regression entry with `latest_result: fail` or `latest_result: unknown`
already has a `failure_excerpt` field in `facts.yaml` containing the last
~100 lines of the test log (pre-fetched by the deterministic prep step). Do
**not** re-fetch the log URL — read `failure_excerpt` directly. Determine:
- What specific test failed and what was the error message?
- Is this a real behavioral change introduced by the new version (API removed,
  output format changed, file moved, library behavior changed)?
- Or is it a pre-existing test fragility (network access, timing, environment
  assumption) that is unrelated to this candidate?
- Does the error match what changed between `current-version` and
  `candidate-version` (e.g. a PSL format change breaking a consumer's test)?

### Step 5: Dedupe search and propose action

Before filing, search for an existing bug:

```
lpcli search <package> "autopkgtest" "<testpkg>"
```

Then:

- **Real behavioral regression** → `op: file-bug` (see template below). Tags:
  `<devel-series> update-excuse autopkgtest`.
- **Pre-existing fragility / not caused by this candidate** →
  `op: nothing-to-do` (explain the evidence).
- **Still unclear after reading the log** → `op: unknown` + describe what you
  found and what further investigation is needed.

## Action templates

### file-bug (genuine autopkgtest regression)

```yaml
op: file-bug
target: ubuntu/+source/<package>
title: "<package>: autopkgtest regression in <testpkg> on <arch>"
body: |
  <package> <candidate-version> is stuck in Ubuntu <devel-series>
  proposed-migration because its migration causes the autopkgtest for
  <testpkg> <testpkg-version> to fail on <arch>.

  Test log: <log-url>

  Failure summary:
  <paste the key failing test output — a few lines is enough>

  This regression needs to be resolved before <package> can migrate to
  <devel-series>.
tags:
  - <devel-series>
  - update-excuse
  - autopkgtest
```

### nothing-to-do (no genuine REGRESSION)

```yaml
op: nothing-to-do
reason: >
  All non-PASS autopkgtest results are ALWAYSFAIL (pre-existing failures
  unrelated to this candidate) or OLD_PASS / RUNNING. No genuine REGRESSION
  results; this candidate is not introducing new test failures.
```
