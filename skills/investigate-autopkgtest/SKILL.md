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
   Each carries `latest_result`, `history-summary` (see Step 3) and, when
   still failing, `failure_excerpt`.
3. `linked-bugs` — a covering linked bug short-circuits everything (→ `skip`).

## Decision logic

### Step 0: Linked bug?

Apply the `skills/orchestrator.md` linked-bug check first. If a covering linked bug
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
  and is dropped. Entries with
  `latest_result: unknown` are *not* dropped — the history fetch simply failed,
  so you must still investigate them.
- **You are given one finding, not one entry.** Your instruction names a
  *trigger source* (e.g. `cmd2`), and lists every architecture it fails on.
  Treat those architectures as one story with one root cause unless the logs
  prove otherwise, and propose a **single** action covering all of them.
- **Sometimes one finding spans several tested packages.** When prep finds the
  same failure line in their logs (a shared `failure-fingerprint`), they are
  merged and your instruction names every source. One candidate breaking
  several consumers the same way is one bug, not one per consumer: if a bug is
  warranted, file **one** that lists them all.

So begin at the linked-bug check, then go straight to Step 2.

### Step 2: Self-regression vs consumer regression

- **Self-regression** — `trigger` starts with `<package>/`: the candidate's
  own autopkgtest regressed. Clearest signal.
- **Consumer regression** — `trigger` is a different package: the candidate
  is breaking a consumer's tests. May require fixes in either the candidate
  or the consumer.

Both are genuine regressions that need investigation.

### Step 3: Does it fail without the candidate?

This is the question the whole triage turns on, and it is answered
deterministically in each entry's `history-summary` — the last 20 runs of the
tested package on that architecture, split by whether the candidate was among
their triggers.

`baseline` is judged over every decisive run *without* the candidate in that
window (other triggers, older versions of the candidate, `migration-reference`
— the test with no candidate at all):

- `never-fails-without-candidate` — it only ever passes without the
  candidate. The one pattern consistent with the candidate causing the
  failure; check `with-candidate` to see whether it now fails consistently.
- `sometimes-fails-without-candidate` — it also fails without the candidate:
  an intermittent test, or a failure that depends on another trigger (often a
  transition the candidate is only part of). A candidate failure is **weak
  evidence** here; see `same-failure-without-candidate` below.
- `always-fails-without-candidate` — the baseline is broken; the candidate is
  almost certainly not the cause.
- `no-baseline` — nothing decisive without the candidate in the window. Rely
  on the log.

Do not judge from the newest run alone: a flaky test's newest run is a coin
toss. The counts are there so you can see *how often* it fails without the
candidate.

When the baseline also fails, prep has compared the candidate's log with the
newest failing run without it (`compared-run`: date, version) and recorded
`same-failure-without-candidate`:

- `same-failure` — every failing test fails the same way without the
  candidate. **Pre-existing, not a regression** → `op: nothing-to-do`
  unless the log shows something the comparison could not.
- `partly-same-failure` — some failures are pre-existing, others appear only
  with the candidate. Those extra failures are the finding; analyse them
  specifically (a known failure hiding a new one is how triage goes wrong).
- `different-failure` — the baseline fails differently. Look at whether the
  candidate run failed on the tests themselves or on infrastructure (e.g.
  `testbed failure`) — the latter is a retry, not a bug.
- `not-compared` — no usable signature in one of the logs (a truncated run,
  an uninstallable test). Compare by hand from the `history` URL if it
  matters to the verdict.

`with-candidate`, `without-candidate` and `migration-reference` each give
`pass`/`fail`/`other` counts and the `latest` decisive run (result, date,
version). A hint, not a verdict: runs that bundle several new packages blur
"without the candidate". **Cite the `baseline` and the runs behind it in your
report.** Fetch the `history` URL yourself only when
`same-failure-without-candidate` is `not-compared` and it matters, or when
`history-summary` is absent (the page could not be fetched or parsed).

### Step 4: Analyse the log

Each regression entry with `latest_result: fail` or `latest_result: unknown`
already has a `failure_excerpt` in `facts.yaml`: the log's test summary block
(every test and its outcome) followed by the failure detail from each
non-passing test's own section — or, for runs that died before any test
executed, the terminating error. Pre-fetched and capped by the deterministic
prep step; read it rather than re-fetching the log, and account for **every**
non-passing test in the summary, not just the first. Determine:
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
lpcli bug search --target ubuntu --package <package> --keyword "<testpkg>"
lpcli bug search --target ubuntu --package <testpkg> --keyword "<package>"
```

The second search covers a consumer regression reported against the consumer
rather than the candidate.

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
