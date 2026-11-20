# Interpretation points

Type: grilling
Stage: 1 (list and alpha fillers), 2 (model fillers)
Status: resolved

## Question

Where does the pipeline need an interpretation that facts cannot settle (for example: does an existing untagged bug cover this failure; move-to-universe versus MIR; is a build failure a flake)? For each point: its typed input and output, and who fills it in the alpha (a conservative rule, or report-only). Which points are candidates for a tool-less model call later?

## Comments

- 2026-11-10, Sebastien: extracting the error from a build log is where a
  model would likely improve quality most. Candidate first model-filled
  step. Data point: of 73 stored FTBFS records the regex matcher labelled 68
  (30 testsuite-failure, 20 compiler-error, 7 unmet-build-dependency, 5
  dpkg-gensymbols-mismatch, 4 configure-error, 2 dh-missing-files) and left 5
  unlabelled; how often the label and quoted line are right is not measured.
- From charting: "does an existing bug cover this problem" is a judgement
  point, filled in the alpha by a conservative rule or report-only.
- From the [Case catalogue](01-case-catalogue.md): no case as decided needs
  a judgement to file. Judgement was moved to the bug's reader (MIR versus
  move-to-universe) or to report-only (Debian removal, autopkgtest).
- 2026-11-10, decided: "judgement" is replaced by **interpretation**
  (`GLOSSARY.md`). A fact is read from an authoritative source; an
  interpretation is drawn from reading evidence and can be wrong with
  correct code. Test: when the answer is wrong, is it a code bug or a
  misreading? A rule filling an interpretation point is a **heuristic**, and
  its accuracy must be measured.
- 2026-11-10, decided: the list includes steps that only change what a
  filed bug says (for example which log line is quoted), not only steps that
  decide whether to file.
- 2026-11-10, decided: "builder fault" from a `Chroot problem` state or a
  missing build log is a fact (both come from Launchpad), not an
  interpretation point. The interpretation point is **builder failure
  inside a "Failed to build"** (disk full, killed by timeout, network fetch
  failure): alpha heuristic is a short list of known builder-failure log
  lines; a match sends the package to the run summary instead of filing.
- 2026-11-10, decided: every interpretation point's output carries an
  explicit **unsure** value with a fixed fallback written per point.
  Failure extraction unsure: file without label or quoted line, log links
  only. Builder failure unsure: treat as a real failure and file.
  Existing-bug coverage unsure: decided in
  [Dedupe and bug lifecycle](04-dedupe-and-bug-lifecycle.md). The run summary
  counts unsure answers per point.
- 2026-11-10, decided: a `Fail-Stage: install-deps` line in the sbuild log
  is a **fact**: the package goes to the waiting-on-dependencies handling,
  not an FTBFS bug. To verify at implementation: on a sample of Launchpad
  logs, `Fail-Stage` is always present and `install-deps` matches the
  dependency-failure cases. "Why did this build fail" stays an
  interpretation point only inside the `build` stage (builder versus
  package).
- 2026-11-10, Sebastien, later round: identify which package makes the
  build-dependencies uninstallable and file a bug against it, also
  affecting the package whose build failed, as a cross-reference. Picking
  the culprit from apt's resolver output is an interpretation point (the
  package apt names is not always the cause). Added to the map's fog.
- 2026-11-10, decided: "typed step" is dropped; the fixed input and output
  are part of the definition of an interpretation point (`GLOSSARY.md`).
- 2026-11-10, decided: **failure extraction** answers either *found* (one
  or more log lines quoted verbatim, plus a label from a fixed list:
  `testsuite-failure`, `compiler-error`, `dpkg-gensymbols-mismatch`,
  `configure-error`, `dh-missing-files`, `other`) or *unsure*. Alpha
  implementation: the regex heuristic; no match is unsure.
- 2026-11-10, decided: **unsure has two sources**: the implementation
  declines, or the answer fails the point's checks. Models rarely decline,
  so the checks carry the weight. Failure extraction checks: every excerpt
  line is in the log verbatim; the excerpt sits inside the failing sbuild
  stage. A real line in the right stage that is not the root cause is
  caught only by evaluation (stage 2).
- 2026-11-10, decided: the builder-failure point merges into **failure
  extraction**, whose label list gains `builder-failure`. Outcome by label:
  `builder-failure` files nothing and lists the package in the run summary;
  any other label files the FTBFS bug with excerpt and label; unsure files
  it with log links only. Cost accepted: a wrong `builder-failure` drops a
  real FTBFS, visible in the run summary.
- 2026-11-11, decided: **bug coverage** ("does an existing bug already
  report the problem we are about to file?") is answered one candidate bug
  at a time. Input: the problem (case, package, version, architectures; for
  FTBFS the label and excerpt) and one bug (title, description, tags,
  status, tasks with series). Answer: `covers`, `does-not-cover`, `unsure`.
  No check on the answer is possible, so unsure comes only from the
  implementation. Finding the candidate bugs is fact-gathering before it;
  the alpha rule and what unsure leads to belong to
  [Dedupe and bug lifecycle](04-dedupe-and-bug-lifecycle.md). Example: a
  bug tagged `ftbfs` against an older version with another failure does not
  cover, which a tag-only rule gets wrong.
- 2026-11-11, decided: the alpha has exactly **two** interpretation points,
  failure extraction and bug coverage. Every other input in the catalogue
  (dependency waits, Architecture fields, publications, `cruft`, excuse MIR
  lines, Provides, upload and sponsor records) is a fact. The
  uninstallable-build-dependency culprit stays in the fog.
- 2026-11-11, decided: **model candidates and tool boundary**. Failure
  extraction is the first point a model answers, bug coverage the second.
  A model may use read-only tools over its own input (grep, read a line
  range of this one log) but never tools that fetch new data; missing
  evidence is fixed in fact-gathering (journal #3). Whether failure
  extraction starts tool-less on a pre-cut failing stage or with grep over
  the full log is decided in stage 2 on the eval set.

- 2026-11-20, verified at slice 10 (read-only probe, anonymous
  downloads): **`Fail-Stage` is present and `install-deps` matches the
  dependency failures.** Slice 9's full run (excuses of 2026-11-20) had
  1,225 failed architectures with a log over 584 sources; one log was
  read for each of 80 sources picked at random (one download timed out).
  Of the 79 read: 41 `Fail-Stage: build`, 36 `Fail-Stage: install-deps`,
  2 with no `Fail-Stage` line. All 36 `install-deps` logs carry apt's
  unmet-dependency text, and none of the 41 `build` logs does. The two
  without the line (`libsub-prototype-perl` 0.03-2build6 amd64,
  `libgeo-ip-perl` 1.51-4build6 amd64v3) were builds retried since the
  run: the log at the URL was the new one, ending `Status: successful`.
  The rule therefore files only on `Fail-Stage: build`; any other stage,
  or none, stays unclassified in the run summary. Nothing contradicts the
  ticket.

## Answer

Resolved 2026-11-11 with Sebastien. Detail is in the Comments above.

- **Vocabulary** (`GLOSSARY.md`): fact versus interpretation; an
  interpretation point has a fixed input and output, answered
  interchangeably by a heuristic, a model or a human.
- **Unsure**: every point can answer unsure, with a fixed fallback per
  point; unsure comes from the implementation declining or from the answer
  failing the point's checks.
- **The alpha has two interpretation points**:

| Point | Input | Answer | Checks | Alpha implementation | Unsure leads to |
|---|---|---|---|---|---|
| Failure extraction | failing `build` stage of a "Failed to build" log, with package, version, arch | verbatim excerpt + label (`testsuite-failure`, `compiler-error`, `dpkg-gensymbols-mismatch`, `configure-error`, `dh-missing-files`, `builder-failure`, `other`) | lines verbatim in the log; inside the failing stage | regex heuristic | FTBFS bug with log links only |
| Bug coverage | the problem + one candidate bug | `covers` / `does-not-cover` / `unsure` | none possible | decided in [Dedupe and bug lifecycle](04-dedupe-and-bug-lifecycle.md) | decided there |

- `builder-failure` files nothing and lists the package in the run summary.
- **Facts, not points**: `Chroot problem`, no build log,
  `Fail-Stage: install-deps` (routes to waiting-on-dependencies handling).
  To verify at implementation: `Fail-Stage` is reliably present.
- **Stage 2**: failure extraction is the first point a model answers, bug
  coverage the second. Tools may only read the point's own input, never
  fetch new data; pre-cut versus grep is decided on the eval set.
