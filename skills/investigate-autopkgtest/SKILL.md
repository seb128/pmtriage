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

### Step 1: What the dispatcher has already decided

Steps that used to be yours are now done deterministically in Python, before
you are invoked. You can rely on all of the following:

- **Only genuine `REGRESSION` entries reach you.** `ALWAYSFAIL`, `OLD_PASS`,
  `NEUTRAL` and `RUNNING` are filtered out. If a package has no genuine
  regression at all, the dispatcher emits `op: nothing-to-do` itself and never
  invokes you.
- **Superseded regressions are filtered out.** An entry whose `latest_result`
  is `pass`, `neutral` or `running` has already been answered by a later run
  and is dropped. Do **not** re-fetch the history URL. Entries with
  `latest_result: unknown` are *not* dropped — the history fetch simply failed,
  so you must still investigate them.
- **You are given one finding, not one entry.** Your instruction names a single
  *trigger source* (e.g. `cmd2`), and lists every architecture it fails on.
  Treat those architectures as one story with one root cause unless the logs
  prove otherwise, and propose a **single** action covering all of them.

So begin at the linked-bug check, then go straight to Step 2.

### Step 2: Self-regression vs consumer regression

- **Self-regression** — `trigger` starts with `<package>/`: the candidate's
  own autopkgtest regressed. Clearest signal.
- **Consumer regression** — `trigger` is a different package: the candidate
  is breaking a consumer's tests. May require fixes in either the candidate
  or the consumer.

Both are genuine regressions that need investigation.

### Step 3: Analyse the log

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

### Step 4: Dedupe search and propose action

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
