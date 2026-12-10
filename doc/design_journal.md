# pmtriage: Design Journal

What real runs taught, including reasoning that turned out to be wrong,
newest entries appended at the end. Entries #1–#12 are about the previous
agent pipeline; the file paths they name are code that slice 16 of the
build plan deletes. The current design is the
[map](../.scratch/pmtriage-next/map.md).

---

## #1 — Findings, not entries: what one agent call is worth

**Date:** 2026-09-22/23
**Status:** implemented (`4c49063`, `8c80689`, `2f7ac12`)

### Context

pmtriage was set aside for several months while the same ideas were worked
out in a simpler domain (ubuntu-sponsoring-frontdesk). Returning to it, the
tree was red — 12 failing tests, 62 ruff findings, 8808 untracked files —
and the Phase-11 dispatcher had landed in a commit labelled "docs" without
its own validation. Stabilising that came first; this entry covers what
followed.

### The structural difference from frontdesk

Both projects have the same skeleton: deterministic Python gathers facts, an
LLM is consulted, an action is proposed behind a human gate. They differ in
**who holds the decision**.

In frontdesk, Python owns facts, policy, verdict and writes; the LLM answers
narrow qualitative questions and cannot reach the outside world. In pmtriage,
the LLM owned essentially the whole decision and markdown was the executable
control plane.

That difference is not purely a mistake. Sponsoring is a **checklist** domain
where the right answer is derivable from rules; proposed-migration is a
**diagnosis** domain where it often is not. So the target is not "port
frontdesk" but: deterministic classification, deterministic action shape, and
a constrained LLM for the diagnosis that genuinely needs judgement.

### The decision: architecture is payload, not identity

`facts.yaml` records an autopkgtest regression once per `(trigger, arch)`
pair, and the dispatcher turned each pair into its own agent invocation.
But one broken reverse-dependency appears once per architecture it was
tested on. `rich` had 7 entries that were really 2 stories: `cmd2` failing on
6 architectures with a single root cause, plus `python-meshio` on 1.

Grouping is therefore by **trigger source**, with the architecture set
carried as payload of the finding. "cmd2's tests fail on 6 architectures" is
one bug report, not six.

Two filters also moved out of the agent and into Python, where they are cheap
and reproducible: entries that are not genuine `REGRESSION`, and entries
already superseded by a later passing run.

Across the working set: **288 agent calls → 34**.

### Two numbers that were wrong, and why

Both errors came from the same root cause, and it is worth recording because
the fix for it became the main deliverable.

1. **"393 agent invocations across the corpus."** Computed over every report
   on disk, including eight generated before `facts.py` filtered on `result`.
   Of 342 listed entries only 74 were genuine regressions.

2. **"cracklib2 costs 57 calls for one story."** Used as the headline example.
   cracklib2's 56 entries are *all* `RUNNING`/`RUNNING-ALWAYSFAIL` — **zero**
   genuine regressions. The correct verdict is "tests still running, wait", at
   zero cost.

Both were *working-set* metrics computed over *historical* data. The reports
directory silently mixed a live queue with stale artifacts, and nothing in the
tooling distinguished them.

### Corollary: a third proposal that the data killed

The first proposed finding key was `(trigger, arch, error-signature)`.
Clustering the corpus on it gave 74 → 72: useless, because each regression is
already a unique `(trigger, arch)` pair. Dropping `arch` is what actually
works (74 → 34). The proposal survived until it was measured.

A related idea — feeding past human corrections back into the prompt as
few-shot examples — was rejected rather than deferred. It does not scale past
a handful, applies unpredictably, and biases diagnosis in ways that cannot be
audited.

### What replaced the throwaway verification

Each of these conclusions was reached by writing a scratch script and reading
a table. That is how both wrong numbers survived as long as they did.

`corpus/<pkg>_<version>/` now freezes real snapshots together with the
dispatch result they produce, so a behaviour change arrives as a reviewable
diff across every shape at once. The grouping change would have shown up as
`rich` going from seven tasks to two, *before* the commit.

Fixtures are curated for **shape coverage** — 21 covering all 18 distinct
combinations of blocking reasons, build sub-verdict and routed skills — and
several are adversarial on purpose. They are real rather than invented because
production data holds shapes nobody would think to write by hand.

Verified by injecting a regression (treating `latest_result: unknown` as
resolved): three fixtures failed immediately.

### Tri-state, again

`latest_result: unknown` means *the history fetch failed*, not *the test
passed*. Treating absence of evidence as evidence of a pass would silently
discard real regressions. This is frontdesk's `inconclusive` rule reappearing
in different material, and it is now pinned by tests.

The same issue is unresolved on the FTBFS side: 14% of per-arch build entries
extract no evidence at all, and generic wrapper errors (`dh_auto_build: error:
... make returned exit code 2`) carry no root-cause signal while still looking
like distinguishing values. `bpfcc` splits into three apparent stories when it
is really one clang API change. Evidence-based identity is therefore weaker
than trigger-based identity, and that gap is known rather than fixed.

### Deferred: the decision record

A structured record of "was the tool right about this package?" was designed
and then **deferred**, because the evidence for it was weak:

- zero cross-package trigger recurrence in the corpus, so deterministic
  suppression of known-flaky findings has nothing to learn from yet;
- the 104 known-bad `ALWAYSFAIL` pairs are already labelled by the archive;
- the agent would never read the records — only a human, once, to answer
  "is the agreement rate high enough to file bugs unattended?"

That question is real but distant. Adding a `human:` block to a fixture later
costs nothing; maintaining a labelling ceremony that never pays off does. The
corpus is keyed by package+version so the option stays open.

### Reports are perishable

Refreshing the working set found that **35 of 47 packages had already
migrated**, and 6 more had moved to a new candidate version — in roughly three
months. `fonts-font-awesome` had changed blocker entirely, from 54 autopkgtest
entries to a component mismatch.

So `reports/` stays gitignored and disposable, and `corpus/` is the durable
thing. This inverts the earlier framing that `make clean` was dangerous: the
working set is *meant* to be cheap to lose. What was missing was anywhere safe
to put the snapshots worth keeping.

### Incidental findings

- **Stale `builds.yaml` could mis-route.** `adwaita-icon-theme` had facts at
  51.0-1 beside builds still describing 50.0-2. `sub-verdict` selects the
  skill, so the pair is now version-checked before being trusted.
- **`no-binaries` is unrouted.** `python-serialx` carries that blocking reason
  and no dispatcher branch handles it. Pinned as a fixture.
- **`playbook/` was an empty leftover** from the skills migration.

### Open

- `_extract_yaml` fails open: a reply without a parseable YAML block becomes
  `op: unknown` recorded as a real action (19 of 45 historical ops). The typed
  contract to replace it is the next piece of work.
- No reducer: the dispatcher emits N independent actions per package with
  nothing combining them, so the multi-reason rule in `AGENTS.md` ("never skip
  while another blocker stands") is structurally unenforceable.
- **No runtime safeguards on the agent** — see #2.

---

## #2 — Agent safeguards: the gap against frontdesk

**Date:** 2026-09-23
**Status:** open — not yet implemented

### Context

frontdesk hardened its LLM seam deliberately (its issues #99, #100). pmtriage
has none of it, and a comparison was overdue before starting real runs.

| Safeguard | frontdesk | pmtriage |
|---|---|---|
| **Runs inside a sandbox** | **multipass VM** | **no — directly on the host** |
| Dedicated restricted agent | `sponsoring-reviewer`, all tools disabled | none — default agent |
| Permission gate | deny-all as second layer | **`--auto` auto-approves everything** |
| Tool-use tripwire | any `tool_use` event → discard reply | none |
| Misconfig detection | agent-not-found → discard reply | none |
| Call timeout | 300s | **none** |
| Per-item call budget | 6 | none |
| Per-run call budget | 100 | none |
| Untrusted text caps | 20k bug text / 30k MP diff | none on the agent path |
| Token/cost accounting | durable, per call | none (lost when `--format json` was dropped) |

frontdesk's hardening is **layered**, and the outermost layer is the one that
matters most: the bot runs in a multipass VM, so even a total failure of the
agent config is contained. The tool-less agent, the permission deny-list and
the `tool_use` tripwire are successively tighter rings inside that.

### Why pmtriage is not simply "frontdesk minus hardening"

frontdesk's central move — a **tool-less** agent — is not available here.
pmtriage's skills legitimately need tools: they read report files, run `lpcli`
for dedupe searches, and `curl | zcat` build and autopkgtest logs.

So the exposure is strictly larger:

- the agent runs with **full tool access** (`--auto` auto-approves bash, read,
  write and edit);
- it is pointed at **untrusted text** — build logs and autopkgtest output
  contain arbitrary strings from upstream sources, and Launchpad bug text can
  be written by anyone;
- `debug-build` goes further, fetching sources and building packages, and is
  invoked automatically as a pre-step for any reportable FTBFS.

A prompt-injection payload in a build log is therefore reaching an agent that
can execute shell commands, with no timeout and no budget — **and, unlike
frontdesk, directly on the developer's workstation rather than inside a
disposable VM.**

### Direction (not yet agreed)

The tool-less pattern does not port, which makes the **sandbox** the load-bearing
safeguard here rather than a backstop. frontdesk can treat the VM as defence in
depth because the agent inside it can do nothing anyway; pmtriage's agent is
*meant* to fetch, read and build, so containment is the only layer that holds
when a log turns hostile.

Beyond that the rest of frontdesk's rings port more or less directly: a
dedicated `pmtriage-triage` agent restricted to the tools the skills actually
use (read, plus bash narrowed to `curl`/`zcat`/`lpcli`), a run timeout,
per-package and per-run call budgets, caps on log excerpts placed in prompts,
and restoration of `--format json` for durable cost accounting.

Note that `debug-build` is the hardest case: it fetches sources and runs a
package build, which is both the most dangerous operation and the one least
compatible with a narrow tool allow-list. It may deserve its own agent, or to
be the piece that is only ever run inside the sandbox.

The `_extract_yaml` fail-open (#1, Open) belongs to the same seam and should
probably be fixed in the same pass: a reply that cannot be parsed, or that
came from a misconfigured agent, must fail **closed**.

---

## #3 — The first real run was wrong, and the prompt was why

**Date:** 2026-09-23
**Status:** implemented (log extraction); the wider lesson is open

### What happened

The first package triaged after the findings work was `adwaita-icon-theme`.
It ran cleanly: 76s, one agent call, `op: nothing-to-do`. The report was
well-structured and cited specifics — the sole regression was
`gtk+3.0`'s `1065494-futureproofing` test, explicitly marked `FLAKY` by the
runner, exercising `dpkg-repack` behaviour that an icon theme cannot plausibly
influence. Reasonable, and reviewable-looking.

It was also wrong. The run had **two** failing tests:

```
installed-tests           FAIL  non-zero exit status 2
1065494-futureproofing    FLAKY non-zero exit status 1
```

`installed-tests` failed on `gtk+/treeview.test (Child process killed by
signal 6)` — a SIGABRT. The agent never mentioned it.

### Why

`_fetch_log_excerpt` returned the last 100 lines of the log. In a 4112-line
autopkgtest log the trailing summary block *names* every test, but the detail
for the failure sat at line 3572, roughly 540 lines outside the window. The
agent received two test names, detail for neither, and one of them helpfully
labelled `FLAKY`. It reasoned about the one it could reason about.

This is a deterministic-layer failure, not a model failure. The evidence
needed to reach the right answer was never put in front of the agent, and
nothing in the pipeline noticed that a named failure had gone unexamined.

### What changed

`extract_log_excerpt` now parses the log structurally: the summary block
yields every outcome, and each non-passing test contributes the region around
the failure markers inside its own section. Runs that die before any test
executes (testbed timeouts, unsatisfiable build-deps, `badpkg`) have no
summary at all, and are now reported via their terminating error — anchored on
the *last* match, since long runs log recoverable errors early.

Measured across ten real logs the excerpt is both smaller and more
informative: `pcsc-lite` 604KB → 1.2KB, `libheif` 796KB → 12KB (capped),
`adwaita-icon-theme` 6107 → 2482 chars *while gaining* the failure it had been
missing. Line, per-test and total character caps bound the worst case; the
summary block is emitted first so truncation can never hide a failure's
existence.

### The lesson worth keeping

Three things are worth carrying forward, none of which are about this bug.

**Confident prose is the failure mode.** The wrong report did not look wrong.
It was specific, structured and plausible, and would have passed review in a
batch of thirty. Reviewability is not a property of the output's *style*; it
depends on the reviewer being able to check the evidence, which in turn
depends on the evidence being present.

**Extraction quality outranks prompt quality.** No instruction to "consider all
failures" would have helped, because the detail was absent from the input.
Effort spent on deterministic evidence-gathering has better returns than effort
spent on prompt wording.

**Don't extend the action vocabulary from a single example.** On the flaky
reading, `retry-autopkgtest` looked like an obviously missing op. With the real
failure being a SIGABRT it is no longer clear a retry is right at all. The
missing-op question stands on its own merits and should be decided from several
real cases, not from one that had been misdiagnosed.

### Open

The pipeline still cannot tell when an agent has ignored part of its evidence.
Here a named failure went unexamined and nothing flagged it. A cheap structural
check — every non-passing test in the summary must be mentioned in the report,
or the verdict is `inconclusive` — would have caught this, and is a better use
of the deferred "confidence" idea from #1 than anything proposed there.

### Postscript: which model was judging

Both runs were produced by **Gemini 2.5**, not by the model in the session
where they were being reviewed. `PMTRIAGE_MODEL` is unset, so pmtriage passes
no `--model` and opencode falls back to its own configured default — a detail
nobody was tracking while comparing the two runs.

This does not change the diagnosis above: the detail of the `installed-tests`
failure was absent from the prompt, so no model could have reached the right
answer, and better prompting would not have helped either. But it does open a
second-order question the fix alone cannot answer — whether a stronger model,
handed the same two test names and detail for neither, would have said "I
cannot tell" instead of confidently analysing the one it could reason about.
That is a question about calibration rather than evidence, and it is now
testable: pin the model, hold the facts fixed, and compare.

It also supplies a third candidate explanation for the `op: unknown` second
run, alongside "ran the old extractor" and "backend outage": a model that
simply did not emit a clean fenced YAML block. Worth separating before
treating the fail-open parser as the cause.

The general lesson is smaller than the bug but more annoying: an unpinned
model default is an untracked variable sitting underneath every comparison,
and it stayed invisible precisely because it was never printed.

---

## #4 — Surviving model churn: shrink the judgement surface

**Date:** 2026-09-23
**Status:** direction agreed; verdict-eval harness and provenance not yet built

### Context

Discovering that both `adwaita-icon-theme` runs had been judged by Gemini 2.5
(#3 postscript) prompted the broader question: if the system's behaviour
depends on a model, what happens as models change — new versions, different
vendors, eventually local open-weight models?

This matters more for pmtriage than for a one-off tool, because the goal is a
service that files Launchpad bugs. A service whose verdicts drift when a model
is swapped is not one a team can rely on, and "the model said so" is not an
answer to "why did you file this?".

### The question is two questions

**Format consistency** — does the agent emit parseable output? — should never
have been model-dependent. The `op: unknown` run looks like a model problem
but is a missing contract: fail-closed parsing, a retry on malformed output,
or constrained decoding. Left unfixed it will recur on every future model, so
it is not really about models at all.

**Judgement consistency** — does the agent reach the same verdict? — is
irreducibly model-dependent. It cannot be engineered away. The only available
move is to shrink the surface it applies to.

### The strategy is already in motion

The findings work (#1) cut autopkgtest agent calls from 288 to 34. That was
framed as a cost reduction, but it is equally a *model-dependence* reduction:
every regression now filtered deterministically is a decision no model makes,
and therefore a decision that cannot change when the model does. `cracklib2`
went from 56 agent calls to a Python verdict — its triage is now permanently
model-independent.

This suggests the metric actually worth tracking: **the fraction of verdicts
decided by Python rather than by a model.** Drive that up and model churn
stops being existential and becomes a quality question about a shrinking
remainder.

### `action.yaml` is the portability interface

`corpus/` already freezes deterministic dispatch in `expected.yaml`. It does
not freeze verdicts. Adding that turns "can we switch models?" from a leap of
faith into a measurement: run the fixtures through model X, compare `op` /
`target` / `tags` against a human-blessed reference, report the diff.

That is only possible because actions are op-based. `op: file-bug, target:
ubuntu/+source/foo` is mechanically comparable; a paragraph of reasoning is
not. The structured-action decision, made early for replayability, turns out
to double as the model-portability interface.

Hence a rule worth holding explicitly: **never let prose carry a decision.**
The moment a verdict depends on wording, model migration becomes unmeasurable.
Bodies and reports are for humans; `op` and its fields are the contract.

### Consequences

- **Provenance on every action**, not just patches. Today only `patch-model`
  is recorded, and only for `patch-proposed`. Without model, timestamp and
  pipeline version on every action, a behaviour change cannot be attributed to
  a model swap. This is also what makes a filed bug accountable.
- **Tiered models.** Classifying well-extracted facts is a far easier task
  than reading a build failure and producing a working patch. Those two will
  reach open-weight viability on very different timelines, so `PMTRIAGE_MODEL`
  and `PMTRIAGE_PATCH_MODEL` being separately configurable is already correct,
  and they should be separately *evaluated* too.
- **Extraction quality is what makes weak models viable.** The #3 excerpt work
  cut 6107 chars to 2482 while adding the missing failure. That is not only
  cheaper — it is the difference between fitting a small-context local model
  and not. Every improvement to the deterministic layer widens the set of
  models capable of the job, so #3's lesson and the open-weight ambition point
  the same way.

### The honest limit

Not all of this goes local. `debug-build` — diagnose a build failure, locate
the upstream fix, produce a working patch — sits near the frontier. The
realistic end state is hybrid: cheap or local models for the high-volume
classification being steadily shrunk, frontier models for the rare hard cases.
Another argument for keeping the two paths separately configured.

### Next

Build the verdict-eval harness. It is cheap now that the corpus exists, and it
is what makes every future model question answerable by measurement instead of
argument. It needs a human-blessed reference verdict per fixture — which does
not exist yet, and which the live queue will produce as a by-product of
working through real packages.

---

## #5 — Start keeping the receipts

*Context: the bot had no memory of its own behaviour.*

### The problem was retention, not analysis

The questions worth asking — what does the bot actually catch, what does it
miss, what does a verdict cost, where do humans disagree with it — all sound
like analysis problems. They are not. `action.yaml` is overwritten on every
run and `reports/` is gitignored and disposable, so **every run destroyed the
previous one's record**. Nothing accumulated. The analysis was never hard; the
data simply did not exist.

That reframing decided the shape of the work. The change is not a dashboard or
a scoring model. It is: start writing things down, in a form that is still
useful in six months.

### Two populations, and only one of them is expensive

- **Numerator** — what the bot ran on and concluded. Needs a run log, and only
  grows as packages are actually triaged.
- **Denominator** — what is genuinely stuck in proposed. Computable from the
  excuses cache in seconds, with no agent and no run at all.

"What is the bot missing" is the gap between them, and the denominator half is
nearly free. Measured immediately, without writing a line of the run log:

| measure | value |
|---|---|
| sources in proposed | 1278 |
| `autopkgtest` / `missingbuild` / `depends` | 662 / 314 / 260 |
| `no-binaries` | 120 — but **0** have it as their only reason |
| unroutable (no reason the dispatcher handles) | 7 |
| **>1 blocking reason** | **438 (34%)** |

The last row is the one that matters. AGENTS.md has a multi-reason rule; there
is no reducer, so that rule is unenforceable on a third of the archive. That
was a suspicion before and is now a number — which is exactly the point of
the exercise.

The `no-binaries` row is a smaller lesson in the same direction: 120 sources
carry it, but not one carries it *alone*. Building a `no-binaries` skill would
have been work aimed at an empty set. Measuring the denominator first is cheap
insurance against that.

### What is recorded, and what is deliberately not

Two append-only JSONL files in `~/.cache/pmtriage/metrics/` — the shape
frontdesk already proved with its 721-entry `audit.jsonl`: durable, greppable,
no schema migration, survives a crash mid-write.

**No untrusted free text is ever recorded.** No log excerpts, no bug bodies,
no agent prose — only counts, enums and identifiers. Three reasons, and the
third is the real one: it keeps the file small, it keeps it safe to share, and
it means **a hostile autopkgtest log cannot write into the metrics trail**.
That last property is the same instinct as journal #4's rule that prose must
never carry a decision, applied to storage rather than to control flow.

Two fields carry more weight than their size suggests:

- **`parse`** (`ok` / `no-yaml` / `backend-error` / `no-op-field`) measures the
  `_extract_yaml` fail-open directly. Today `op: unknown` conflates a model
  that emitted bad YAML with an `opencode` backend outage — and since opencode
  *exits 0* and prints a JSON error payload, which YAML parses happily, an
  outage is currently recorded as though it were a verdict. This separates the
  two without changing the behaviour.
- **`counts.deterministic` / `counts.tasks`** is journal #4's metric made
  concrete: the fraction of verdicts decided by Python rather than by a model.
  The single number that says whether model churn is becoming *less* of a risk
  over time.

### Measure the known bug before fixing it

`_extract_yaml`'s fail-open is backlog item 1 and it is tempting to fix it in
the same change. Deliberately not done. `classify_parse` is a pure
**observation** bolted alongside it, perturbing nothing.

The ordering is the argument. Fixing it first would make the pipeline
fail-closed and we would never learn how often it was firing, or which of the
three causes dominated — bad YAML, backend outage, or malformed reply. A month
of `parse` counts turns "we should probably fix that" into "this fired 40
times and 38 were outages", which is a different fix. Measurement is cheap and
reversible; a behaviour change is neither.

### The durability caveat, accepted with eyes open

Unlike `reports/`, this data is **not regenerable**. Wipe the sandbox VM and it
is gone for good. That is a real cost of choosing the cache over VCS, and the
right answer was not to put append-only run logs in git. `--export` is the
mitigation and it is load-bearing, not decorative: it is idempotent, so
successive exports from successive VMs accumulate into a single trail instead
of the newest clobbering the rest. Run it before recreating a VM.

A related trap surfaced immediately and is worth recording: the first test run
wrote **18 fixture records into the real cache**, because a few tests did not
pass an explicit directory. Append-only and non-regenerable means that
contamination is permanent. The fix is an autouse `conftest.py` fixture that
redirects `PMTRIAGE_METRICS_DIR` for the entire suite — making it *impossible*
rather than merely discouraged. Any store with those two properties needs that
guard on day one.

### Still blocked: token accounting

The one genuinely unfinished piece. It needs `opencode --format json`, but
stdout then carries NDJSON events instead of plain text, and the verdict YAML
is currently scraped from plain stdout. Which event carries the assistant text
is **unknown** — the backend errored on every probe from the host.

`parse_agent_output` is therefore written dual-mode: sniff the first non-empty
line, treat the stream as NDJSON only if it parses as JSON *with a `type`
key*, otherwise fall back to today's text path. The fallback is permanent, not
transitional. Token counts are worth having; they are not worth a verdict. It
is also, incidentally, what makes swapping the backend possible later — the
same argument journal #4 made about `action.yaml` being the accidental
model-portability interface.

Note the subtlety in the sniff: a backend *error* payload is valid JSON but has
no `type`, so it must fall through to the text path — otherwise
`classify_parse` never sees it and an outage becomes invisible exactly when it
matters.

### Deliberately out of scope

- **No feedback loop.** Gate decisions are recorded; nothing consumes them.
  Building on them before there is data would be guessing, and guessing is
  what this whole change exists to stop.
- **No dashboards, no timeseries database.** JSONL and a summary command. If
  it outgrows that, the data is already in a shape a real tool can ingest.

### Next

Let it accumulate. The six questions the schema was designed to answer are
answerable now, but every one of them currently reads zero. The token probe is
the only piece needing the sandbox; everything else just needs runs.

---

## #6 — The "malformed YAML" was a correct verdict, discarded

**Date:** 2026-09-26
**Status:** implemented (fail-closed `extract_action`)

### What happened

The second `adwaita-icon-theme` run was recorded as `op: unknown`, "Agent
produced malformed YAML or no YAML block". Three explanations were on the
table (#3 postscript): the old log extractor, a backend outage, or a model
that did not emit a clean block. It was none of them.

- `facts.yaml` carries `== autopkgtest summary ==` and predates the action by
  four minutes, so the new extractor was in use.
- The saved reply analysed `gtk+/treeview.test` (SIGABRT, s390x), checked the
  gtk+3.0 history (the same failure under many unrelated triggers; the
  previous adwaita version passed) and ended in a well-formed
  ```` ```yaml ```` block: `op: nothing-to-do` with `reason` and `notes`.
- `_extract_yaml` matched ```` ```(?:yaml)?\n ```` — the **first** fence of
  any kind. That was a bare fence quoting the log line. It parsed as a YAML
  string, not a mapping, so the fallback fabricated `op: unknown`.

### Why it overrode "measure before fixing"

#5 deliberately deferred the fail-open fix so the `parse` histogram could say
whether bad YAML or outages dominated. That argument holds for choosing
*between policies* for genuinely bad replies. It does not apply to a
deterministic selection bug: no amount of data changes the answer, and it
gets worse precisely as #3's extraction improves — richer excerpts give the
agent more log lines worth quoting in fences, ahead of its verdict.

It would also have poisoned the measurement: the fabricated verdict counted
as `no-yaml`, so the histogram would have blamed models for a parser bug.

### What changed

- `extract_action` picks the **last** `yaml`/`yml` fence holding a mapping
  with a non-empty string `op`; else the last bare fence that does; else the
  whole reply. Records `verdict-source` (`yaml-block`/`bare-block`/
  `whole-text`) alongside `parse`.
- It never fabricates. An unparseable reply yields no verdict and the most
  informative failure seen: `backend-error` > `no-op-field` > `no-yaml`.
- What is recorded in its place is `op: agent-output-invalid` with `parse`.
  It is outside every executable op set, so `validate_action` and `execute`
  refuse it; `outputs_up_to_date` treats an `action.yaml` carrying one as
  stale, so it is retried rather than served from cache; the CLI prints
  `NO VERDICT` and exits 1. A backend error payload is no longer copied into
  the action as though its keys were fields.
- `op: unknown` now always means the agent's own classification.

Replaying the saved adwaita reply through the new parser yields
`nothing-to-do` from the final `yaml` block. The run's verdict was lost, not
wrong.

### Open

- **Op vocabulary** is not checked at parse time; an invented op surfaces only
  at `validate_action`. Left until the histograms show it happening.
- **Retry on malformed output** is still the policy #5 wanted data for. That
  question is now clean to measure, because parser bugs no longer
  masquerade as model failures.
- Whether the recovered `nothing-to-do` is *right* for a SIGABRT recurring
  across unrelated triggers is a triage question for a pinned-model re-run,
  and the recorded `inconclusive` reference verdict should be revisited
  against it.

---

## #7 — Sonnet 5 vs Opus 5.5 on ten real packages

**Date:** 2026-09-26
**Status:** decided (triage default → Opus 5.5); **scoring corrected** — see
the second postscript before quoting any number below

### Why

Pinning the model (after #3's postscript) forced a choice, and one case
(adwaita) was not evidence. Ten packages older than 10 days — so not tests
still running — were picked across seven dispatch shapes. Reportable FTBFS
cases were excluded: without `debug_build.yaml` the triage agent starts the
debug-build sub-agent itself, which would conflate the two tiers. Facts were
prepared once per package and both models run on identical inputs, with the
order alternated per package.

### Results (14 agent calls per model)

| | Sonnet 5 | Opus 5.5 |
|---|---|---|
| parse `ok` | 14/14 | 14/14 |
| same op as the other model | 11/14 | 11/14 |
| harmful errors (misfile, or real regression missed) | 2 | 0 |
| cost (opencode list-price estimate) | $2.51 | $1.84 |
| output tokens / cache reads | 77.8k / 5.58M | 32.0k / 1.41M |
| turns / tool calls | 128 / 125 | 61 / 49 |
| total wall time | 1350s | 522s |

The per-token price favours Sonnet and it was cheaper on six of the ten, all
short cases. It lost on totals because it investigates longer: every extra
tool call re-reads the whole context, so cost grows faster than linearly with
the investigation. gprbuild alone: $1.13 vs $0.37.

The disagreements, checked against the autopkgtest history:

- **gprbuild** — three s390x consumers, one `TASKING_ERROR`. ada-bar-codes
  passed with 4build3 and fails on every 4.2 run. Sonnet said
  `nothing-to-do` from the "trivial NMU" changelog (a rebuild still changes
  the binary under test) while filing for the other two. Opus named the
  shared root cause.
- **rust-libadwaita** — logs cut off mid-build. The *old* version also fails
  under the `rust-glib/0.22.9-1` trigger; it is the transition. Sonnet filed
  against rust-libadwaita (misfile); Opus said `unknown` (safe miss).
- **sonic-pi** — linked transition bug with a sonic-pi task. Opus `skip` per
  the playbook default; Sonnet overrode the default with `unknown` (harmless).

### The bigger finding is not about models

In both harmful cases the deciding evidence was on the history page:
**does it fail without the candidate?** — the old version under the same
trigger, and `migration-reference/0`. Neither model looked reliably. Put in
`facts.yaml`, that turns both verdicts into Python decisions and makes them
model-independent (#4), which is worth more than the model choice. It also
replaces the idea of refreshing `latest_result` before dispatch: that turned
out to address only the ≤6h cache window, since live facts are rebuilt when
the excuses refresh.

Also surfaced:

- **No reducer**: both models proposed three `gprbuild` bugs for one cause.
- **No timeout**: one Sonnet call ran 303s; nothing would have stopped 3000s.
- **Token accounting**: opencode's `session` table holds per-session cost
  and tokens. `opencode export` truncates at ~196KB (why the Gemini sessions
  were unreadable), and `opencode … --format json` writes to stderr, only
  when piped. The DB is the reliable source.

### Caveats, stated plainly

- n=10. The direction was consistent — Sonnet reasoned from plausibility,
  Opus checked — but it is not a benchmark.
- **The judge was the same model as one contestant**: the disagreements were
  adjudicated by the session assistant (claude-opus-5.5) and accepted by the
  maintainer. The history rows are cited so the calls can be re-checked
  without trusting the judge.
- Cost is opencode's list-price estimate. Copilot bills premium requests with
  per-model multipliers, where Opus-class is typically higher; the real ratio
  needs checking against the plan.
- The 11 agreeing calls were not independently verified.
- These runs bypassed the CLI and are not in `./pmtriage metrics`.

### Decision

`DEFAULT_MODEL` → `claude-opus-5.5` (patch tier unchanged, still separate).
Revisit when the verdict-eval harness can replay the reference fixtures
through a cheaper model — `gprbuild` and `rust-libadwaita` are exactly the
cases such a model must get right.

### Postscript: the skill told it not to look

`investigate-autopkgtest/SKILL.md` said, of `latest_result`: "Do **not**
re-fetch the history URL." So Sonnet not checking the baseline was
*compliance*, and Opus found the deciding evidence by *ignoring* an
instruction. Part of the Sonnet/Opus gap measured above was therefore
created by our own playbook, not by the models — which weakens the model
conclusion somewhat and strengthens the extraction one.

Fixed the right way round: `atp_fetch` now summarises the history page it
already downloads into `history-summary` (`baseline:
passes-/fails-without-candidate` / `no-baseline`, plus pass/fail counts and
the latest decisive run for with-candidate, without-candidate and
migration-reference runs — counts, enums, versions and dates only). The skill
now makes that its Step 3 and asks the agent to cite it. Checked on the saved
pages and live: ada-bar-codes and gprconfig-kb come out
`passes-without-candidate`; libtemplates-parser and rust-libadwaita
`fails-without-candidate` — the manual verdicts, now from Python.

The model comparison should be re-run on those two fixtures with the new
facts before treating Sonnet as ruled out.

### Second postscript: the reference was wrong, and so was the baseline

The re-run with `history-summary` (live facts, same day) split on
ada-bar-codes: Sonnet `file-bug`, Opus `nothing-to-do`. Opus had read the
whole history page and found the identical `TASKING_ERROR` *without* the
candidate — ada-bar-codes on 08-15, 08-16 and 09-01, gprconfig-kb on 09-13,
all with the old gprbuild, passes in between. Checked in the logs: same
error. All three gprbuild findings are one intermittent s390x Ada tasking
failure that predates the candidate. **The recorded reference (`file-bug`)
was wrong**; it is now `nothing-to-do`.

Two things made the same mistake, and it is worth naming because it is
subtle: both the reviewer (this session) and the first `baseline` looked at
the **newest** runs without the candidate. For a flaky test the newest run is
a coin toss — 09-14 happened to pass — so "passed before, fails now" was an
artefact of where the window started. `baseline` is now judged over the whole
window (`never-` / `sometimes-` / `always-fails-without-candidate`,
`no-baseline`); only `never-fails` points at the candidate. All three saved
pages come out `sometimes`, which is the truth.

That overturns the headline of this entry. Rescored against the corrected
reference:

| run | Sonnet 5 harmful | Opus 5.5 harmful |
|---|---|---|
| first (no summary) | 3 — gprconfig-kb, libtemplates-parser, rust-libadwaita (its ada-bar-codes `nothing-to-do` was right, for the wrong reason) | **3** — all three gprbuild bugs, scored as correct above |
| re-run (newest-run summary) | 2 — ada-bar-codes, gprconfig-kb | 1 — gprconfig-kb |

So "Opus: 0 harmful errors" was false. The remaining case for Opus as the
default is narrower: it checks evidence beyond what it is given more often
(which found the truth here), and it was cheaper on the first run's totals
though not on the re-run ($1.64 vs $1.50). The default stays, but on weaker
grounds than stated, and the reason to prefer it is exactly the behaviour
that better facts make less necessary.

What this actually shows is not about models. Every error in this entry,
human and machine, came from judging on incomplete history, and the one
thing that surfaced it was **two models disagreeing on the same facts**.
That is the argument for the verdict-eval harness, and against trusting a
single judge — including the reviewer — on a single read.

---

## #8 — Same failure without the candidate?

**Date:** 2026-09-26
**Status:** implemented (evidence only; no deterministic verdict yet)

`baseline: sometimes-fails-without-candidate` says a test also fails without
the candidate, not that it fails *the same way*. The second question is what
settled gprbuild by hand (#7), and it was left to the agent to go and look.

Now, when the baseline fails, prep downloads the newest failing log without
the candidate and compares **failure signatures**: per blocking failed test
(`FAIL`/`BAD`; `FLAKY` excluded), its normalised failure-marker lines —
timestamps, numbers and hex addresses masked, too-short and generic lines
(`Traceback (most recent call last):`, `FAILED (failures=N)`) dropped, the
section tail as fallback. A run that died before any test is signed by its
terminating error. Result, per regression: `same-failure`,
`partly-same-failure`, `different-failure` or `not-compared`, plus the
compared run's date and version. One extra log fetch, only when the baseline
fails; an enum and identifiers recorded, never log text.

Two things the first version got wrong, both caught by spot-checking live
data rather than by the tests:

- **The failure markers missed the case that motivated it.** Ada's `raised
  TASKING_ERROR` does not match `\bERROR\b` — the underscore is a word
  character. The excerpt had been getting it via its section-tail fallback all
  along. Signatures use a wider marker set (Ada `raised X`, Rust `panicked
  at`, `…Error:` / `…Exception:`).
- **"Some test matches" hid a new failure.** dhcpcd/netplan on amd64v3: `ovs`
  fails the same way in both runs, but the candidate run *also* fails `wifi`.
  That is journal #3's trap — a known failure masking a new one — so the
  comparison is per failing test and reports `partly-same-failure`.

Live results on 2026-09-26: all three gprbuild findings `same-failure`
(matching the corrected reference); flatpak-builder `same-failure`, verified
— the old 1.4.11 fails with the identical `invalid cross-device link`
errors; dhcpcd amd64 `different-failure`, correctly — the candidate run died
on a testbed failure while the baseline failed a test; rust-libadwaita and
rocminfo `not-compared`, honestly — truncated or uninstallable runs have no
failure to sign.

Deliberately not done: letting `same-failure` decide `nothing-to-do` in
Python. It would move a whole class of verdicts out of model judgement
(#4), but one comparison against one baseline run is thin, and the
signature heuristics are a day old. Promote it once corpus fixtures show it
holding. The signature is also the missing "same root cause" test for the
reducer.

---

## #9 — One cause, one finding

**Date:** 2026-09-26
**Status:** implemented

Findings were grouped by trigger source, which folds one tested package's
architectures together (#1) but gives one finding per *consumer*. gprbuild
broke three consumers with one `TASKING_ERROR`, so it cost three agent calls
and — in the first comparison run — three `file-bug` proposals for one
cause, even though Opus's own report said they belonged in one bug.

Two layers, in this order:

1. **Before the calls.** Prep records a `failure-fingerprint` per
   regression: 12-hex hashes of the signature's distinctive lines (#8), with
   test names dropped — gprbuild's consumers run differently named tests
   (`link-with-shared`, `gnatgcc-not-gcc`) and gprconfig-kb has an extra
   error line; what they share is the failing line itself. Findings sharing
   any hash merge (transitively) into one finding naming every source, with
   an instruction to propose one action and at most one bug. Findings without
   a fingerprint never merge: no evidence of a shared cause is not a shared
   cause. Hashes rather than text keep the facts free of log content (#5).
2. **After the calls.** `file-bug` proposals sharing a target get a note so
   the duplication is visible at the gate. Deliberately not an automatic
   merge: combining two bug bodies could swallow a genuinely separate issue.

Merging before is preferred because it makes the calls agree by
construction: in the re-run, three separate calls on gprbuild's findings
came back `nothing-to-do`, `file-bug`, `nothing-to-do`. One call cannot
disagree with itself, and it is cheaper.

Live: gprbuild 3 calls → 1 (all three share the TASKING_ERROR hash);
dhcpcd and flatpak-builder unchanged. The gprbuild fixture was refreshed with
today's facts so the corpus pins the merge; its reference verdict stands.

Risk accepted: over-merging on a line that is distinctive enough to pass the
filters but common across unrelated failures. The instruction asks the agent
to say so if the logs show the merged findings are unrelated — worth
watching for in the corpus.

Still open from the old "reducer" item: the AGENTS.md multi-reason rule. All
per-reason actions are kept and shown, so a `skip` cannot silently hide a
sibling blocker in the output, but nothing *checks* it either.

---

## #10 — Timeout, receipts, and the multi-reason rule

**Date:** 2026-09-26
**Status:** implemented

Three backlog items, each small, each verified live.

**Run timeout.** 600s per triage call, 1800s for debug-build
(`PMTRIAGE_AGENT_TIMEOUT`, `PMTRIAGE_PATCH_TIMEOUT`). Not frontdesk's 300s:
legitimate calls in #7 reached 271s. The agent runs in its own session and
the whole process group is killed — `subprocess.run(timeout=)` kills only the
direct child, and opencode's tools and sub-agents would outlive it (tested
with a grandchild that must not survive). A timed-out call records the #6
placeholder with `parse: timeout`, and the package's other findings still
run.

**Cost accounting.** Blocked since #5 on `--format json`, which changes the
stdout the verdict is parsed from. Sidestepped: each call gets a unique
`--title`, and afterwards its session plus any sub-agent sessions (via
`parent_id`) are summed from opencode's SQLite store, read-only and
best-effort. First live run: blender, $0.145, 87k tokens, in `./pmtriage
metrics`. The NDJSON path stays as the preferred source if a stream ever
carries usage.

**The multi-reason rule.** `reduce.summarise` maps every blocking reason to
the actions that addressed it and writes a package-level `summary` into
`action.yaml`: combined `op` (write > needs-human > nothing-to-do > skip,
so a linked bug's `skip` cannot stand while another reason wants a bug),
`by-reason`, `unaddressed`, `complete`. Per-task actions are unchanged
beside it. Unaddressed reasons mark a quiet verdict `complete: false` rather
than escalating it, since some reasons (`no-binaries`) are consequences of
others.

The first live run found a real case: dogtail2, stuck 12 days, whose only
examined reason came back `nothing-to-do` — while `no-binaries`, which no
branch handles, was the actual blocker. Before, that printed as a clean
`nothing-to-do`. Now it prints `no-binaries=NOT TRIAGED` and a warning.
#5 found 120 sources carrying `no-binaries`, never alone; this is what that
looks like from inside one package, and an argument for finally routing it.

---

## #11 — Debian already decided

**Date:** 2026-09-26
**Status:** implemented

The first manual example, emoslib, came back as a well-diagnosed CMake 4
FTBFS bug. It was the wrong action: Debian had removed emoslib from unstable
eight months earlier (`ROM; Obsolete`), and nothing in Ubuntu depends on it.
The right proposal was a removal request. Nothing in the facts said Debian
had dropped it, so no model could have known — #3 again, from a new angle.

What changed:

- **`debian-status` fact.** One madison request per package gives the suites
  carrying the source; only when it is not in testing is tracker.debian.org
  read for the testing-removal hint and bugs and the ftp-master removal
  reason. Statuses: `removed-from-debian`, `removed-from-testing`,
  `unstable-only`, `in-testing`, `experimental-only`, `ubuntu-only`,
  `unknown`. Adapted from the maintainer's local `list_not_in_testing.py`,
  not imported — per-package madison rather than whole `Sources.xz`
  indexes, since prep looks at one package at a time.
- **`reverse-depends` fact** for removal candidates, raw output kept because
  the bug must quote it verbatim.
- **`investigate-debian-removal` skill**, dispatched first. Removed from
  Debian → removal bug for `ubuntu-archive` (like NBS). Removed from testing
  but still in unstable → weaker; propose deleting the candidate from the
  release pocket, the Ubuntu analogue of Debian's testing removal, which the
  maintainer expects to hold "but we will need to see in practice".
- **Removal precedence** in the reducer: when a removal is proposed, the
  package's other `file-bug`/`retry-build` proposals become `skip`, original
  op kept as `proposed-op`, so the gate does not ask to approve work the
  removal makes moot.

Three defects found on the way, all of the "silently looks safe" kind:

- `revdeps.py` queried the bare source name. The service looks that up as a
  *binary*, answers "Unknown package" for a source with no same-named binary,
  and that parsed as "no reverse dependencies" — so the existing
  arch-restriction removal case could call such a package safe to remove.
  Now `src:<pkg>`, with `lookup-ok` and `clean` requiring a real answer.
- `reverse-depends` writes "Package not published in specified release" to
  **stderr**, which was dropped. m2crypto, mokomaze and aj-snapshot all turned
  out to be only in `-proposed`; that is now `not-in-release`, and the text
  reaches the bug.
- `reportable-ftbfs` followed the single highest-confidence diagnosis, so
  emoslib's arm64 unmet dep (0.9) hid amd64's real CMake error (0.8) and
  debug-build never ran. Now judged per arch.

Replay on emoslib (facts rebuilt from the saved pages — the maintainer
removed the live package from `-proposed` the same afternoon): the removal
skill proposed exactly the right bug, both reverse-depends outputs quoted,
the metapackage Recommends mentioned; the FTBFS skill independently noted
that the removal outranks it. The gate prompt was also unclear about which
action it was asking about; it now numbers actions and names what yes does.

Open: bug status of the Debian removal bugs (`python3-debianbts`) is left
out for now; the `removed-from-testing` → release-pocket deletion mapping
needs real cases before it can be trusted.

---

## #12 — Asked the wrong question of the Debian BTS

**Date:** 2026-09-26

cfortran's FTBFS bug (LP: #2168914) said "no Debian BTS report exists".
Debian had two: #1114078, `serious`/`ftbfs`, with the exact error line, and
#1119857 for the matching autopkgtest failure. The debug-build skill
instructed `querybts -b <package>` — a **binary** query. FTBFS and
autopkgtest reports are filed against `src:<package>`, so the query could
never have found them, and the agent correctly reported what it was shown.

Same shape as #11's `reverse-depends` bug: a lookup keyed on the wrong kind
of name, whose empty answer reads as "nothing there". Both times the fix is
the same — make it a deterministic fact queried the right way (`debian-bugs`
from `pkgreport.cgi?src=`, number/url/title/severity/tags, clipped), and tell
the skill that any manual query goes by source.

The Launchpad bug has already been filed; it should get the two Debian URLs
added by hand.

---

## #13 — Starting again from blank paper

**Date:** 2026-11-17

The agent pipeline of #1–#12 is being replaced. From 2026-11-09 the system
was redesigned from blank paper in the wayfinder
[map](../.scratch/pmtriage-next/map.md), with the old docs and code as
context material and this journal weighed most. The decisions live in the
map and its tickets and are not repeated here; the old `PRD.md`, `plan.md`,
`CONTEXT.md` and `doc/SANDBOX.md` were deleted and remain in git history.

One entry is cited by number in the design:
[Interpretation points](../.scratch/pmtriage-next/issues/02-judgement-points.md)
limits model tools to the point's own input because, as #3 showed, missing
evidence is fixed in fact-gathering, not in the prompt. Others cover the
same ground without being cited: #11 and #12 (a lookup whose empty answer
reads as "nothing there") match the one lookup-failure rule of
[Dedupe and bug lifecycle](../.scratch/pmtriage-next/issues/04-dedupe-and-bug-lifecycle.md),
and #6 (a parser that fabricated a verdict) matches the rule that an
answer failing its checks is unsure.

Entries from #14 on record what runs of the new system teach.

---

## #14 — First dry run of the new system (leftover binary)

**Date:** 2026-11-17

Slice 1 of the [build plan](../.scratch/pmtriage-next/build-plan.md):
`pmtriage run --dry-run` over the live excuses (generated 19:11 UTC, 3807
sources) took 39 seconds, made 5 anonymous Launchpad reads and 0 writes.

- **The excuses moved.** `people.canonical.com/~ubuntu-archive/proposed-migration/`
  now answers 302 to `ubuntu-archive-team.ubuntu.com/proposed-migration/`.
  urllib follows the redirect, but the new code uses the new URL directly.
- **Five `cruft` sources, not two**: `bear`, `brial`, `eclib`,
  `ifcopenshell`, `secsipidx`. All five were confirmed by Launchpad (no
  publication of the leftover binary from the new version) and became
  would-files. The development series is now `tenacious`; the leftover
  `libec14` is still published in `stonking`-proposed too, so the read
  filters publications to the devel series.
- **The excuse understates the architectures**, as ticket 09 predicted:
  `eclib`'s excuse names riscv64 only, Launchpad has `libec14` on six
  architectures. `ifcopenshell` shows the reverse shape: its riscv64 line is
  a "missing build" of the 0.9 binaries, not the leftover
  `libifcopenshell0.8.1`, which Launchpad lists on the five other
  architectures only.

---

## #15 — Blockage start meets a series opening

**Date:** 2026-11-18

Slice 3 of the [build plan](../.scratch/pmtriage-next/build-plan.md):
`pmtriage run --dry-run` now reads, for each match, the -proposed source
publications, the candidate bugs and the measure-only sources. Over the
live excuses (3,265 sources, 5 `cruft` matches) no lookup failed, no
candidate bug and no measure-only hit was found, and the five stayed
would-files.

- **A series opening resets the publication dates.** `brial` and `eclib`
  both got the blockage start 2026-10-15 14:40:17.721693, to the
  microsecond: their first -proposed uploads in `tenacious` are the copies
  Launchpad made when the series opened, not the uploads. For any package
  stuck in -proposed across a series opening, the blockage start is the
  opening. It is still a stable key (the own-bug key needs no more), but
  coverage rule 1 ("created before the blockage start") then treats a bug
  filed in the previous series against the same stuck upload as older than
  the blockage; it only reaches `does-not-cover` if the bug also has no
  devel-series task and does not name the candidate version. Watch for it
  in the unsure and covered counts; following the copy back to the
  previous series is the fix if it matters. *Fixed the same day after
  review*: both reviews showed rule 1 then answers `does-not-cover` for a
  case-tagged bug filed before the opening, so the blockage start is now
  read from -proposed publications in every series (see below).
- **"Deleted" in -proposed is mostly not a deletion.** A version that
  migrates, and every publication left in an old series, ends as Deleted
  too; only the dates tell the stretches apart. Each publication is active
  from `date_created` to `date_superseded`, which Launchpad sets on
  superseded and deleted rows alike. Read that way, eclib has been blocked
  since 20250627-1 reached resolute-proposed on 2025-10-27, through two
  series openings whose copies overlap the originals by days.
- **Would-files counted as new once.** Earlier runs recorded no blockage
  start, so the first run of slice 3 showed every would-file as *new*; the
  next showed them *still pending*, as expected.

---

## #16 — The writer, before its first write

**Date:** 2026-11-19

Slice 5 of the [build plan](../.scratch/pmtriage-next/build-plan.md):
the `file` write behind an intent row, tested against a fake Launchpad
only. `pmtriage run --dry-run` over the live excuses (2,851 sources)
behaved as after slice 4: 5 leftover-binary would-files, all still
pending, 0 writes, and no credential was looked for.

- **A bug task has no id.** The own-bug record was to hold "bug number
  and task id"; Launchpad's API gives a task only its link
  (`…/devel/hplip/+bug/2000000`: target and bug). The record keeps that
  link.
- **The ordering choices that keep crashes cheap.** The authenticated
  client is created, and the filing target read, before the intent is
  committed: a missing credential or a failed read leaves nothing
  pending. Only the create and what follows it are inside the intent.
- **`--excuses` with a missing file is a traceback**, found while
  checking the dry run with `--credentials /nonexistent` (a host path
  given to the container). Not this slice's code; put on the backlog.

---

## #17 — First real filings, and a crash on purpose

**Date:** 2026-11-19

Slice 7's gate, run by Sebastien with a test user's production token:
`--interactive --crash-after-create --package eclib`, a `y`, then two
interactive runs. Five leftover-binary bugs, all complete (four tags,
`ubuntu-archive` subscribed): eclib
[LP: #2175102](https://bugs.launchpad.net/bugs/2175102) through the crash
and recovery, ifcopenshell #2175105, bear #2175107, secsipidx #2175108
and brial #2175109 filed normally. The third run offered nothing: all
five `covered`, reason `own-bug`.

- **Recovery worked as designed.** After the crash the bug existed with
  its tags (set by the create) but without the subscription, and the
  intent was pending with no number. The next run's search found exactly
  that bug, showed what was left, and finished it on a `y`.
- **Recovery's match rests on two clocks.** A bug is adopted only if
  Launchpad dated it at or after the intent, and the intent is dated by
  the VM's clock. Here the bug was 53 ms later. A VM clock ahead of
  Launchpad's by more than the create's round trip would make recovery
  find no match and leave the key blocked: safe, but a manual fix each
  time. Allowing a small margin, or dating the intent by Launchpad's
  answer, would remove that dependency; not changed yet.
- **The run said nothing about the bug it had just filed.** Neither the
  prompt nor the summary showed the new bug's number; the bugs had to be
  looked up on Launchpad. Fixed the same evening (f685efa).
- **"0 Launchpad writes" after recovery's subscription.** The run's
  write count counts filed cases only, so a run whose only write was
  recovery's reports none.
- **Five candidates, zero existing bugs.** No candidate search found
  anything for any of the five; the only hit was a measure-only recent
  bug on brial, unrelated. The coverage point has not yet met a real
  covering bug.
- **The bugs stay open on purpose** when the leftover binaries are
  removed (by Sebastien or another archive admin): they are then slice
  17's first real cases for pmtriage closing its own bugs.
- **After the cleanup, a run on stale excuses (run 28).** Sebastien
  removed the five leftover binaries, closed eclib, bear and brial as Fix
  Released, and closed then reopened ifcopenshell and secsipidx with a
  comment. On the 18:07 excuses, which still listed the binaries, all
  five were `report-only (not-confirmed)`: the rule's publication check
  saw the binaries gone, the first time that guard against stale excuses
  fired on real data. The read-back listed the three closed bugs as
  closed by a human and the two reopened ones not at all. Because the
  rule stops first, the `human-closed` outcome itself was not reached; it
  is still tested on fakes only.

## #18 — Build facts over all of -proposed

**Date:** 2026-11-20

Slice 8's done-when run (run 30): a dry run over the excuses of
2026-11-19 18:07, 2,824 sources. Build records were read for the 931
with a build reason; 927 have missing builds and got a group.

- **Cost: 3,927 Launchpad HTTP requests in 1,535 s** (about 26
  minutes, 0.39 s per request, serial, no failed read). Counted at
  launchpadlib's transport, so the leftover-binary and own-bug reads are
  in it too; the few requests made while connecting are not (code
  review). Bearable for a daily run; slices 9 and 10 add `.dsc` and
  build-log reads on top, so tech stack flag 4's caching is not needed
  yet but will be measured again there.
- **The groups:** pending or running 153, unpublished or in NEW 58,
  builder fault 7, already failing in release **0**, not yet classified
  709. Of the 709, 558 have at least one `failed` architecture (left to
  FTBFS, slice 10), and dependency waits are the next largest share
  (347 architectures).
- **"Already failing in release" never appears, and that is britney,
  not a bug.** The release records read held 37 failed builds, every
  one on an architecture britney did not list as missing. Ticket 09's
  row 13: an architecture where the release version failed carries no
  old binaries, so britney prints no "missing build" line for it, and
  the candidate's failure there does not block. A failure on a missing
  architecture therefore almost always means the release version built
  there: a regression. For slice 10 this means the regression check is
  nearly always true on the architectures that block, and the
  already-failing architectures worth mentioning as context are the
  ones *outside* `missing-builds`, which this slice does not classify.
- **Mass rebuilds show up as one shape.** A run of Perl modules
  (`…build4`, `…build7`) all read "failed" on five architectures with
  amd64v3 and riscv64 still pending: one cause, many sources. Slice 10
  will want to see them as one problem before filing one bug each.
- **The builder faults are all one family:** seven `node-*` sources
  failing on amd64 with no build log.
- **cracklib2 and libheif are no longer in -proposed**, so the first
  done-when command shows them as "not in proposed"; the corpus
  fixtures carry the check instead (both `built`, never a match).

## #19 — Dropped architecture on live data

**Date:** 2026-11-20

Slice 9's done-when run (run 32): a dry run over the excuses of
2026-11-20 06:02, 3,115 sources.

- **Cost: 4,765 Launchpad HTTP requests in 1,706 s** (about 28
  minutes; slice 8 measured 3,927 in 1,535 s over 2,824 sources). The
  `.dsc` reads, binary publications and reverse-depends calls of this
  case are a small share: they happen only for the few sources with a
  dependency wait on `architecture-is-*` or a missing architecture
  without a build record. The rest of the growth is more sources at the
  start of the cycle.
- **Seven matches, both variants live.** Virtual: `webkit2gtk`,
  `xiphos`, `liferea` (s390x, `architecture-is-little-endian`).
  Narrowed: `qrtr`, `mx-bootrepair`, `ubuntucinnamon-meta`, `unrardll`,
  the four found by the probe on run 30. Four would-file. The other
  three are report-only `unsure-coverage`, each because of a linked
  "Please remove … from <arch>" bug a human already filed. Those bugs
  do cover the problem, but they lack the case tag, so the heuristic
  says unsure rather than covers. That is the cautious answer, and the
  kind of answer `review` (slice 15) is for.
- **The first keyword choice was noise.** "architecture" and "remove"
  as measure-only phrases listed about 45 unrelated bugs for liferea
  alone. The case now searches `NBS` only.
- **A source can build-depend on itself.** liferea's build
  reverse-dependencies list liferea (for `liferea-data`), which the
  first version reported as a hard dependency to clear before removal.
  The note now leaves out the source and its own binaries, which go
  together; the output stays verbatim in the body.
- **A dropped architecture can sit beside a full FTBFS.** liferea fails
  to build on every other architecture. The dropped-architecture bug is
  still right (ticket 01: whatever the other architectures' state), but
  it alone will not unblock the package. FTBFS (slice 10) files the
  rest.
- **Leftover binary: all five matches are now not-confirmed.** The
  three own bugs closed Fix Released by a human (eclib, bear, brial),
  plus ifcopenshell and secsipidx, had their binaries deleted from
  -proposed, yet britney's excuses six hours later still carried
  `cruft` for them. The Launchpad confirmation is what kept a second
  bug from being proposed: the excuse lags behind archive-admin
  removals.

## #20 — FTBFS on live data

**Date:** 2026-11-20

Slice 10's done-when run (run 33): a dry run over the excuses of
2026-11-20 06:02, 3,115 sources, at commit 4d2a1ef.

- **Cost: 5,121 Launchpad HTTP requests in 2,473 s** (about 41
  minutes, against 28 for run 32). The difference is mostly the build
  logs: every `failed` architecture's log is now downloaded (1,143
  stored), outside launchpadlib, so not in the request count. The run
  prints nothing between the excuses download and the summary; at
  this length Sebastien asked whether there is a progress counter.
  There is none.
- **309 FTBFS matches, 4 in scope.** Every match outside
  `debcrafters-packages` is `out-of-scope`: 296 are in no team at all
  (the mapping lists 5,400 packages, mostly main), 6 `ubuntu-openstack`,
  2 `foundations-bugs`, 1 `kubuntu-bugs`. The four would-files
  (`autopkgtest`, `c2esp`, `libraw`, `dput-ng`) are all past the 24h
  wait; none was `waiting`, so that path is checked on fixtures only.
  Hand check of the scope: `autopkgtest` is in `debcrafters-packages`
  and `canonical-ubuntu-qa`, would-file; `unattended-upgrades` is only
  in `foundations-bugs`, out-of-scope; `mdanalysis` is in no team,
  out-of-scope. No match was only in `unsubscribed` (it holds 2
  packages); the fixture covers that.
- **Assignment shapes.** Most out-of-scope matches would be assigned
  to `jbicha`, the uploader of a run of no-change rebuilds
  (`mdanalysis` 2.10.0-4build1, `prody` …build1, `pygrib` …build2).
  `unattended-upgrades` shows a sponsored upload (assign `zgrigoryan`,
  subscribe `juliank`). A no-change rebuild that fails is assigned to
  whoever ran the rebuild; that seems right for a rebuild they chose
  to upload, but it is worth Sebastien's look before scopes widen.
- **249 sources are "build-dependencies not installable"**, a group
  this slice added. Many perl rebuilds (`libdatetime-perl`
  …build1 and others) fail at `install-deps` everywhere except
  riscv64, still pending, so they land in "not yet classified" (a
  mix of states), as slice 8's grouping says. That group (482) also
  holds every FTBFS match: a matched source still gets a build group,
  unlike a cruft-only one. Folding matched FTBFS sources out of
  "not yet classified" would make that group mean what it says.

## #21 — Slice 10's review: what run 33 said wrongly

**Date:** 2026-11-20

Two outside reviews of slice 10 (6441ead..ff7d5bd) found the FTBFS bug
text claiming more than the facts held, and the writer able to skip an
assignment. Fixed before any real FTBFS filing exists.

- **"Already failing with the release version" could never fire as
  meant.** #18 had said why: where the release version failed, there
  are no old binaries, so britney lists no missing build there, and
  slice 10 read the release builds of the missing architectures only.
  A package failing everywhere, riscv64 included where the release
  version failed too, got a title naming every architecture but
  riscv64, and no context line. The release builds are now read on
  every architecture where the candidate failed with a log; only the
  missing ones can still be matched. **Impact on run 33:** its titles
  and context lines may be wrong; its matches are not, since they rest
  on the architectures britney lists.
- **"Built with X" was said wherever the release version was not
  recorded as failing**, a missing record or a dependency wait
  included. The body now says what Launchpad records per architecture.
- **A corrupt gzip log crashed the run** (`zlib.error` is not an
  `OSError`); it is now a failed `build-log` read.
- **An assignee who is also a subscriber** made recovery take the
  planned subscription for the refusal fallback and skip the
  assignment. The fallback now has its own step, `assign-fallback`.
- **Targeted dry run after the fixes** (runs 34 and 35, excuses of
  2026-11-20 16:02): the four in-scope proposals of run 33
  (`autopkgtest`, `c2esp`, `libraw`, `dput-ng`) render unchanged in
  substance: every regressing architecture had a successful release
  build, none has a release failure outside `missing-builds`. The new
  wording and context are covered by fixtures only. `c2esp`'s riscv64
  log timed out three times in run 34 (a `build-log` lookup failure, as
  designed) and read fine in run 35. The four-package runs took 575 s
  and 301 s, most of it the reads of pmtriage's own bugs and the logs.

## #22 — The failure-extraction heuristic on stored logs

**Date:** 2026-11-21

Slice 11, before its live run: a read-only probe of the heuristic over
the 692 logs with `Fail-Stage: build` that runs up to 33 left in the
store (the build logs of every `failed` architecture since slice 10).

- **The `Build` stage was found in all 692**: sbuild's stage headers
  are regular enough to cut on.
- **As copied, the heuristic could never answer unsure.** The generic
  `compiler-error` signature (`error:`) matched the wrapper lines every
  failed build has, `dpkg-buildpackage: error: …` and
  `dh_auto_build: error: make … returned exit code 2`, so about 100 of
  its 278 answers quoted a line that says a step failed, not why. With
  the wrappers skipped, 105 answers are declined (log links only) and
  `compiler-error` keeps 173. A heuristic that never declines makes
  "unsure" unobservable, and its accuracy figure meaningless.
- **Labels after the fix**: 320 `testsuite-failure`, 173
  `compiler-error`, 105 declined, 63 `configure-error`, 16
  `dpkg-gensymbols-mismatch`, 8 `dh-missing-files`, 7
  `builder-failure` (all `E: Build killed with signal TERM after 150
  minutes of inactivity`). Whether the labels and lines are right is
  not measured: that is what the interactive `e`, `l` and `y` answers
  and `pmtriage review` are for.
- **Network failures are not builder failures on Launchpad.** One
  stored log has "Could not resolve host" inside a test suite that
  probes a made-up host; Launchpad builds have no network, so such a
  line is the package's. The builder-failure list keeps the timeout and
  a full disk only.
- `configure-error` still quotes `dh_auto_configure: error: …` for
  CMake builds (its pattern `configure: error:` matches the wrapper):
  the label is right, the line is the wrapper. Left for a later
  heuristic version.

## #23 — Failure extraction on live data

**Date:** 2026-11-21

Slice 11's done-when run (run 37): a dry run over the excuses of
2026-11-21 04:53, 3,097 sources, at commit e537425.

- **Cost: 5,249 Launchpad HTTP requests in 2,051 s** (34 minutes,
  against 41 for run 33): the extraction adds nothing measurable.
- **288 FTBFS matches**: 4 would-file, all "still pending" from run 33
  (`autopkgtest`, `c2esp`, `libraw`, `dput-ng`), 282 `out-of-scope`, 2
  `builder-failure`. **650 extraction answers, 94 unsure, all
  declined**; no check failed, as expected of a heuristic that quotes
  the stage it reads. Labels: 285 `testsuite-failure`, 174
  `compiler-error`, 66 `configure-error`, 16
  `dpkg-gensymbols-mismatch`, 8 `dh-missing-files`, 7
  `builder-failure`.
- **The `testsuite-failure` line is often debhelper's echo of the
  command**, `   dh_auto_test -a`: 147 of its 285 answers, two of the
  four would-files (`libraw` armhf, `dput-ng`). The signature matches
  `dh_auto_test` anywhere, and the echo is the first line of the window
  that holds it. The label is right; the excerpt says nothing a reader
  can use. `c2esp` (the `cups_lut_t` compiler error on every
  architecture) and `autopkgtest` (the failing assertion) quote the
  real failure.
- **A package's own test hang reads as a builder failure.**
  `ucspi-unix` 1.0-8 was killed for 150 minutes of inactivity on all
  six architectures; its log shows the hang inside
  `override_dh_auto_test`. The same timeout on every architecture is
  the package's, not the builder's: the accepted cost of ticket 02 ("a
  wrong `builder-failure` drops a real FTBFS, visible in the run
  summary"), seen on its first run. `maxima` (ppc64el only) is the
  shape a builder failure should have.
- `libraw` i386's `dpkg-gensymbols-mismatch` quotes "some new symbols
  appeared", a warning; whether that is what failed the build was not
  checked.

Both heuristic weaknesses are for a later answerer version
(`HEURISTIC_VERSION` bump): to be judged against the interactive and
review annotations rather than fixed blind.

## #24 — The first interactive FTBFS run

**Date:** 2026-11-21

Run 38: `--interactive` on the four in-scope FTBFS sources of run 37,
at commit 7e77588 (slice 11 with its review fixes). `dput-ng` had built
meanwhile and was no match. Of the other three, one was filed and two
declined; ten annotations were recorded, as designed.

- **`c2esp` 27-12 filed, LP: #2175474**: the `cups_lut_t` compiler
  error on all seven architectures, right everywhere. `y` recorded
  `right` on the case evaluation and on each of the seven extraction
  answers. This was the first real FTBFS filing, and `ftbfs` stands as
  its tag.
- **Assigning someone else is refused** (HTTP 401: only project
  owners, bug supervisors, drivers and release managers can assign
  others). The fallback subscribed `~seb128`. The account that owns the
  write token needs `ubuntu-bugcontrol`; until then every FTBFS bug
  subscribes its uploader. The refusal printed Launchpad's whole HTTP
  error, headers included, where one line would do.
- **`autopkgtest` 6.2, `wrong` excerpt.** The label was right, but the
  line quoted was the assertion alone: about 6 KB of the test's captured
  output on one line, unreadable in a bug. Sebastien would have quoted
  the `FAIL: test_build_parallel` block and its traceback. The heuristic
  quotes one line, never a block.
- **`libraw` 0.22.3-1exp1, `wrong` label on armhf.** The build failed
  in `dh_makeshlibs`: "dpkg-gensymbols: error: some symbols or patterns
  disappeared" (32-bit size-type mangling changed). armhf was labelled
  `testsuite-failure` because its 150-line window reached back to
  debhelper's `   dh_auto_test -a` echo, and that label is tried first.
  i386's window starts two lines after the echo, so it got the right
  label, but quoted the warning one line above the error, the first
  `dpkg-gensymbols:` match in log order. The same weakness gave a
  different wrong answer on each log. An `n` records one part on one
  architecture, so i386's wrong excerpt is not annotated; it is for
  `pmtriage review`.
- **What the next heuristic version should change**, from #23 and
  this run: never take a debhelper command echo as evidence; within a
  signature, prefer an `error:` line to a `warning:` line; quote a
  block (a test's `FAIL:` header and traceback) rather than one line;
  cap a quoted line's length; and end the window at the step that
  failed (`dh_makeshlibs: error: failing due to earlier errors`), not
  at a fixed 150 lines.

## #25 — Missing from Ubuntu on live data

**Date:** 2026-11-21

Run 39: `--dry-run` over all of proposed at commit 863be75 (slice 12),
excuses of 2026-11-21. 61 `missing-from-ubuntu` matches: 3 would-file
in `debcrafters-packages`, 58 `out-of-scope`, none under the 3-day
wait. 92 sources were waiting on another package in -proposed, none
"dependencies in the release pocket". 5,303 Launchpad requests in
4,366 s.

- **The excuses never name the unmet dependency.** Britney's runtime
  line is `<binary>/<arch> has unsatisfiable dependency` (70 in these
  excuses), nothing more. The rule reads the binary's own Pre-Depends
  and Depends from the -proposed `Packages` index and resolves each,
  so the bug quotes the excuse line beside the relation it found.
- **All three would-files are i386-only**: `jpeg-xl` needs
  `libgoogle-perftools-dev`, `sqlite3` `tcl9.1-dev`, `harfbuzz`
  `libglew-dev` and `libglfw3-dev`. Checked by hand: each is in the
  release pocket on amd64 and in no i386 index. The rule is right that
  nothing on i386 meets them, but i386 is a partial architecture in
  Ubuntu: the remedy is probably building the dependency for i386 (an
  archive-side list) or dropping i386 from the package, not a bug
  assigned to the uploader. To decide: whether a dependency present on
  another architecture is "missing from Ubuntu" at all, and what i386
  in particular files.
- **The `gradle` loop resolves as designed.** `gradle`, `bnd`,
  `gradle-debian-helper` and a dozen Java packages each wait on another
  that is in -proposed but not yet built anywhere, so in no `Packages`
  index; the -proposed `Sources` index's `Binary:` field puts them in
  "waiting on another package in -proposed".
- **Another architecture-restriction virtual.** `r-cran-diffobj` waits
  on `r-pkg-team-core-architecture` on armhf and s390x: Debian's R team
  uses it as `architecture-is-*` is used. It is reported missing; it
  probably belongs with dropped architecture.
- **The keyword search matches words, not phrases.** `not in Ubuntu`
  listed 22 unrelated sqlite3 bugs as measure-only, as "architecture"
  did for dropped architecture (slice 9). The keywords are now
  `unsatisfiable` only.
- **The run took twice as long as run 37** (2,051 s) for about the
  same number of requests. The archive reads are at most eight
  architectures of about 15 MB and 10 s each; the rest is not
  explained by this run's output. The `--verbose` progress item in the
  backlog would show where the time goes.

## #26 — Slice 12's review fixes on live data

**Date:** 2026-11-22

Run 40: `--dry-run` over all of proposed at commit b3adcdf (slice 12's
review fixes), excuses of 2026-11-22; 3,113 packages. 62
`missing-from-ubuntu` matches, the same three i386-only would-files as
run 39 (#25), 59 out-of-scope, no `not-confirmed`, no "dependencies in
the release pocket". No failed lookup.

- **`migrate-after` is not a wait.** Reading britney's `dependencies`
  (as the review asked) grew "waiting on another package in -proposed"
  from 92 to 1,365. 908 of them carried `migrate-after` alone, nearly
  all with `autopkgtest` as their only reason (`migrate-after: perl`,
  the perl transition): an order, while the autopkgtests are what block
  them. `blocked-by` is the wait: 336 sources, against 338 whose only
  reason is `depends`, as the old dependencies-only skill had it. Only
  `blocked-by` is read now (`migrate-after` stays a stored fact). A
  replay of run 40's stored rows (third review round, Kimi) puts the
  group at 422: 943 sources leave it, `webkit2gtk` among them (its only
  build wait is `architecture-is-little-endian`, dropped
  architecture's). A first estimate of 457 had assumed every source
  with build facts stayed.
- **The run took 4 h 39 min** (15:04 to 19:43 UTC), against 72 min for
  run 39. It ran at its usual pace (about 0.45 packages a second) for
  its last 1,850 packages; the first 1,231 took 3 h 16 min, waiting on
  Launchpad (one connection open, 0.5 % CPU), while single anonymous
  requests from the host answered in under 0.4 s. Not explained. The
  request count was lost: the host-side `timeout` of the session ended
  the `workshop run` client after 2 hours, and the run, which carried
  on, printed into a closed pipe; the summary was read back with
  `pmtriage summary --run 40`. The `--verbose` progress item in the
  backlog would show where the time goes.

## #27 — The ticket 13 narrowing on live data

**Date:** 2026-11-23

Run 43: `--dry-run` over all of proposed at commit 21ed7fc (slice 12's
narrowing follow-up and its review fixes), excuses of 2026-11-23 12:07;
2,706 packages. 3,487 Launchpad requests in 2,042 s (34 min), no failed
lookup. Missing from Ubuntu: 0 would-file (3 in run 40), 45 out-of-scope
(59), 18 "dependency not built on the architecture", 566 waiting on
another package in -proposed (422; other excuses, not comparable).

- **Nothing that is built somewhere is missing from Ubuntu any more.**
  Run 40's three would-files (`jpeg-xl`, `sqlite3`, `harfbuzz`) and the
  two out-of-scope sources of the same shape (`expect`, `libplacebo`) are
  all "not built on i386". `tcl9.1` and `rust-dolby-vision` have no
  i386 build record (checked on Launchpad); the sources of
  `libgoogle-perftools-dev`, `libglew-dev` and `libglfw3-dev` were not
  checked beyond #25.
- **The "waiting" group was hiding an allowlist case.** Run 40 had `mypy`
  waiting on `python3-ast-serialize` in -proposed. `python-ast-serialize`
  0.13.1-1build1 built on every architecture but i386, where it has no
  build record: it never builds there. Ticket 13's amendment point 6 (an
  i386 build record, not `Architecture: any`) moved it to "not built on
  i386". Six i386 sources in all, the input of slice 13a.
- **On full architectures the shape is a restriction, not a failed
  build.** 12 of the 18 are on full architectures. Checked one by one:
  seven blocked packages need something deliberately not built there
  (no build record:
  `giac` on ppc64el and s390x, `coq-bignums` and `coq-math-classes` on
  armhf, `dh-r` on armhf, `linux`'s `linux-bpf-dev` on riscv64,
  `kylin-ai-subsystem-plugin` on armhf; or built without that binary:
  `pyqt6`'s `python3-pyqt6.qtpdf` on ppc64el, `qemu`'s
  `qemu-system-common` on armhf); two failed to build (`python-ocp` for
  `cadquery`, `libgbwtgraph` for `vg`, built on riscv64 only); one is in
  dependency wait (`libosmo-netif` on armhf); two are Rust virtual
  packages, not followed. The first reading of the run, "mostly failed
  builds" from two samples, was wrong. The usual remedy is the blocked
  package dropping the architecture: close to dropped architecture's
  family, which ticket 13 leaves report-only (amendment point 8).
- **Loading every architecture costs little.** Eight architectures'
  indexes add a minute or two; the run took 34 minutes, as run 37 did
  (run 39: 72 min). Run 40's 4 h 39 min (#26) stays unexplained.

## #28 — New MIR requirement on live data

**Date:** 2026-11-24

Run 44: `--dry-run --package` over the nine sources of the 2026-11-23
12:07 excuses with a "cannot depend on ... in universe" line, at commit
165ca9e (slice 13 before its commit as f173e5a). All nine matched
`mir-requirement`: 7 would-file, 2 would-update (paramiko on LP: #2138736,
`[MIR] python-invoke`; libgweather on LP: #2174989), no failed lookup.
Run 45, the same nine at f173e5a plus bb960bc: 5 would-file, 2
report-only `own-mir-bug`, 2 would-update. Run 46: python3-defaults
alone, to read its body after 9ac5c6e.

- **A dry run did not dedupe on the dependency.** Run 44 had two
  `[MIR] python3.15` (mod-wsgi, python3-defaults) and two
  `[MIR] libparams-someutil-perl` (libdata-optlist-perl,
  libsub-exporter-perl) would-files, where a live run files one bug per
  dependency: the second package finds the first's pending intent in the
  store. A dry run returned would-file before writing any intent, so the
  summary read to decide whether a row goes automatic overstated its
  filings and hid the dedupe the slice built. The writer now keeps a dry
  run's would-files in memory and the dependency check reads them
  (bb960bc); nothing reaches the store, so recovery never sees them.
- **The first package in the excuses carries the bug.** python3.15's bug
  is filed from mod-wsgi, the bigger blocker python3-defaults reports
  `own-mir-bug`, and its six binaries to promote reach no bug until
  slice 13a joins it (`update-own`). As decided; worth watching when
  13a lands.
- **The excuse quote was one line per architecture.** python3-defaults'
  body quoted 48 lines for six binaries on eight architectures. It now
  lists one line per (binary in main, universe binary) with its
  architectures, as the comment on an existing MIR bug already did
  (9ac5c6e); run 46 shows six lines.
- **`[MIR] python3.15` and `[MIR] dotnet11` are right.** A new version of
  a source in main needs a MIR: the MIR re-review page ("Renamed or
  reorganized sources") ended the old fast-path promotion, and the MIR
  team now applies it (Sebastien). It qualifies for a fast approval when
  the request names the predecessor in main and its original MIR bug
  (LP: #2166864, `[MIR] golang-1.27`, approved and promoted the day it
  was filed). No code change; build plan backlog, "the lighter MIR
  routes", with fonts.
- **Fonts have a lighter route.** sphinx-rtd-theme's
  `[MIR] fonts-roboto-slab` is valid, but the MIR fonts exception page
  makes the bug optional and asks only for a spot check and a team
  subscriber, so the body's "a Main Inclusion Review" and the Incomplete
  task overstate what is needed. Same backlog item.
- **Measure-only sources: one noise hit, one real way out.** The keyword
  search listed LP: #1982108 (a python3.10 SRU) for python3-defaults:
  noise. For amavisd-new it listed LP: #2175041, "demote amavisd-new from
  main to universe", filed since the blockage start: the third way out
  the body names, in progress. Measure-only, so the would-file stands; a
  case for reading the recent-bugs hits before filing in interactive
  mode.

**Two review rounds** (Gemini and Kimi, `since e3d8085`, then
`since c0dcc7f`). Live runs 47 (413ac9e) and 48 (2189536) on the same
nine: outcomes as run 45; run 48 makes 136 Launchpad requests, not 152,
the held packages making no candidate search.

- **Fixed, first round**: recovery overwrote an assignee set since a
  crash (87f56b8; the fake sent only changed fields, launchpadlib sends
  any field set); a MIR bug a human closed held other packages (e2ba881,
  reversed in the second round); main in either pocket, no component is
  no MIR (8ab1c7e); the dedupe out of `run.py` into the writer,
  `Condition.shared_key()` (6af4100); the update path asks `key_hold`
  and the shared hold (a150eb0); the MIR task rechecked before an update
  (3e452c2) and by recovery, with the package's task (f271cbb); the
  summary's counts and candidate line (413ac9e).
- **Fixed, second round**: a task status set only on a `New` task, so
  recovery never reopens a person's close (cf05642); e2ba881 could file
  a duplicate MIR bug when only the first package's task was closed and
  the search missed the bug (a rename is enough): held again, flagged
  `own-mir-bug-closed` (4d7029c); any unconfirmed dependency holds the
  package (e1fd1d7); the shared hold before any search and in the writer
  (d696430); `UpdateOtherProposal` v2 (77393f8); a bug's tasks in its
  retried read (2189536); no candidate line for an own-record hold
  (fcd37b1).
- **Left, noted (0)**: the case searches for MIR bugs before `precheck`,
  so the package pmtriage filed for shows `covered (mir-bug)`, not
  `covered (own-bug)`: a label, no wrong write. A binary built by two
  sources on different architectures fails safe as `not-confirmed`.
  Recovery reads the bug even when no step is left. Two near-identical
  `_task` formatters (`interactive`, `summary`); `team_mapping` on every
  case's `evaluate`, as `read_log` before it.
- **Rejected (-1)**: no team-mapping lookup on the case row (counted once
  on the run, by design); a stop-file check between an intent's steps
  (ticket 05 amended: an intent is one write); series-only tasks on a MIR
  bug (Launchpad keeps a distribution task under every series task, so a
  bug cannot have a series task alone).
- **Known gap**: the store records the status of the blocked package's
  task only. A person closing the MIR's own task while the first
  package's stays open is seen only through the search, until slice 13a's
  per-task observations.

**Third review round** (`since 413ac9e`). Two P1s, both in the review
fixes: the v1 upgrade dropped an `open_task` run 47 had already stored
under v1 (ac82413; bump a payload version in the commit that changes its
shape), and interactive recovery checked for closed tasks before its
prompt, not after, so a MIR closed while the prompt waited still got the
comment (Kimi, reproduced). Each round had found a check made in one
path and missing from its sibling, so the fix was structural (Sebastien's
call): one sequence for an update, first attempt and recovery alike,
`_read_for_update`: any prompt first, answered from the record, then one
retried read of the bug and its tasks and every check, then the writes
(f176057). Also: an unconfirmed dependency decides before `source-in-main`
and `several-dependency-sources` (a70f66b); one `own_record_hold`
(`key_hold` then `shared_hold`) asked the same on every path, so
`own-mir-bug-closed` shows whether or not the search finds the bug, and
`update_other` holds by the package's own bug itself through the
blockage start on `Update` (89a3363).

Run 49 (89a3363, 20:21): libdata-optlist-perl, libsub-exporter-perl and
sphinx-rtd-theme are `unsure-coverage`, each on a bug filed since run 48
(15:42) by someone else: LP: #2175788, #2175789, #2175791, "<source>
<version>: component mismatch", tagged `update-excuse` but not
`mir-requirement`. Coverage did what it should: an untagged bug filed
since the blockage start is unsure, and holds the filing. Not a
regression; libsub-exporter-perl is no longer `own-mir-bug` because
libdata-optlist-perl no longer proposes a filing.

**Fourth review round** (`since 2189536`, the targeted check of the
update path; Kimi and Gemini). One P1 from both, in f176057 itself: the
single sequence moved the stop-file check before the read, so a stop file
created during the read let update recovery write (Kimi, reproduced);
one check now runs right before the writes (e428290). The same pattern in
the last path that did not have it yet: filing recovery read the bug
before its prompt and never checked the package's task, so after a crash
past `createBug` a person's close was followed by the MIR team's
subscription, the assignment and an open task on the dependency. Filing
recovery now runs the update's sequence: find the bug, ask from the
record, read and check, the stop file last, then write; a closed task is
recorded as the key's own bug, `finished (task-closed)` (21fc628). Every
write path now has that order. Also: `_decide` asks `own_record_hold`
itself, and a hold keeps its own bug, so a pending or dry-run filing of
another package no longer reports the human's MIR bug as pmtriage's
(595c62c); a closed MIR bug is checked before `covered` (d94ed3a);
`shared_hold` counts the package's own bugs too, since one from an
earlier blockage start is not `key_hold`'s and, missed by the search,
let a second MIR bug be filed for the same dependency (e7cd9e3).

Rated 0, not fixed: a precheck hold on an update names the bug it would
edit where the pipeline's precheck names none (the pipeline's runs before
any proposal; the bug helps the reader); and the first package's own MIR
bug, its task closed by a person, is `task-closed` while the search finds
it and `human-closed` once renamed. Same outcome, report-only with no
write; making the label agree means asking `key_hold` before every rule,
and slice 13a revisits own MIR bugs.

**Fifth review round** (`since 64c7b49`, the check of round 4's fixes;
Kimi and Gemini). Both confirm every write path now asks, reads and
checks, checks the stop file, then writes. Kimi found a P1 the writer
tests could not see: the `recovery` table allowed a reason on `blocked`
rows only, so a recovery finished because a person closed a task
(`task-closed`, `bug-closed`, possible since round 2 for updates) marked
its intent done and then aborted the whole run with an `IntegrityError`
(reproduced through `run_pipeline`). Migration 0014 lets a finished or
adopted recovery give a reason; pipeline tests now cover a person's close
in both recoveries (a4e07b6). Lesson: a new reason on a stored outcome
needs a test through the store, not only the writer. Gemini's two
notes, taken: filing recovery with no task on the package (moved by a
person) is `blocked (no-own-task)` before any write, where it used to
subscribe then fail; and it connects only once the search or the read
needs it (d24716c).

## #29 — Allowlist needed on live data

**Date:** 2026-11-25

Run 52: `--dry-run` over all of proposed at 40f1864 (slice 13b before its
last fix), excuses of 2026-11-24 16:45; 2,608 packages in 65 min.
Allowlist needed: 4 would-file, 1 would-update, no report-only reason.
Run 53: `--dry-run --package` on the six sources of ticket 13 and design
journal #27 at 289b61f. Run 54, a full run at 289b61f, was cut off when
the Workshop connection dropped.

- **The shared bug works on live data.** sqlite3 would-file "tcl9.1 is
  not built on i386, needed by sqlite3"; expect joins it (would-update,
  `update-own` on this run's would-file). harfbuzz gives two proposals,
  glew and glfw3. libplacebo: rust-dolby-vision, closure 236.
- **mypy was missed** in run 52: python3-ast-serialize, in -proposed and
  built everywhere but i386, counted as met on i386 because the case did
  not ask for an i386 build record (missing from Ubuntu did, so mypy fell
  between the two). Fixed in 289b61f with a shared `built_here`; run 53
  shows mypy on python-ast-serialize, closure 691.
- **Closures of Rust-built sources are large.** 691 for
  python-ast-serialize (python-maturin and rust-* crates), 236 for
  rust-dolby-vision; tcl9.1, glew and glfw3 need nothing more. As ticket
  13 defines it (`<!nocheck>` build-dependencies kept, recursively): the
  figure the human choosing a remedy is meant to see.
- **jpeg-xl is no longer a case**: 0.13.0-1ubuntu3 built on i386.
- **The `i386` keyword search was noise**: it listed old install failures
  of sqlite3 and harfbuzz; the measure-only search keeps `allowlist`
  only (289b61f).

---

## #30 — The excuses lag the archive

**Date:** 2026-11-26

During the first `pmtriage review` (slice 15), on run 58's `covered`
libraw 0.22.3-1exp1 (FTBFS on armhf and i386, covered by LP: #2175787):
the coverage answer was right, but a Debian sync fixing the failure had
reached -proposed and built about five hours earlier. proposed-migration
had not run since, so the excuses still named the old version.

- **The answer was right on its evidence**, and review judges a stored
  run against what it saw: `y`.
- **Without the bug, the run would have proposed one** for a problem the
  archive had already fixed. Every rule reads the version the excuses
  name; nothing compares it with -proposed's current publication, and
  the wait counts from the candidate's upload, not from the excuses'
  generation. `--interactive` catches it at `[y/N]`; an automatic `file`
  would not.
- Left to a grill item in the build plan's backlog ("a newer upload in
  -proposed than the excuses name"), to settle before `ftbfs` is
  promoted.


---

## #31 — A removal request that is not the only blocker

**Date:** 2026-11-27

During the first interactive run with filing (run 60), on
`dropped-architecture`'s would-file for pg-background 2.0.5-1: armhf
waits on `architecture-is-64-bit`, and the 2.0.3-1 binary
`postgresql-18-pg-background` is still published there. The candidate
also fails to build on all six 64-bit architectures (compiler errors, a
regression), which `ftbfs` matched and reported as out of scope
(assigned to jbicha).

- **The request is right on its own**: armhf can never build again, so
  the removal is needed whatever happens to the compiler error. `y`.
- **The body overstates**: "Please remove these NBS binaries so that
  proposed-migration can advance the package" reads as the removal
  being enough. It is not; the "other architectures: Failed to build"
  list shows it, but nothing says so.
- **Addressing the build failure in this bug would be wrong**: another
  owner and another fix. The body should only say the removal is one
  blocker and name the other.
- **The same shape, from inside one case**: dotnet10's `[MIR] dotnet11`
  prompt in the same run. The MIR is needed and the bug asks for it
  (`y`), but the excuse also names dotnet10's own `dotnet-host-10.0`
  and, on ppc64el, `dotnet-runtime-10.0` in universe: promotions, which
  the case keeps report-only (`source-in-main`) and the body leaves
  out.
- Left to a backlog item in the build plan ("a bug that is not the
  only blocker").

---

## #32 — The first review of a full run

**Date:** 2026-11-27

`pmtriage review` of run 63, the day's interactive run: 8 items, after
the run's 13 writes.

- **Failure extraction was right once in five.** yuview's `1483 FAILED
  TESTS` (every pixel format failing on big-endian s390x) was the right
  line. apache-arrow and plpgsql-check got `compiler-error` for lines
  that only say `ERROR:` or `Error:`, the catch-all signature matching
  any case; geoalchemy2's excerpt was make's echo of the test target,
  as libraw's was in run 38; xilinx-runtime declined because parallel
  make had built on for 434 lines past the real compiler error. All
  three are one heuristic's faults: backlog "Failure extraction
  alpha-2".
- **A new package that is not one.** dxvk matched nothing: no old
  version in the excuse, built on three architectures, so `ftbfs` let it
  go as a new package that migrates without the others. britney waits
  for binaries still in the release `(from 2.7.1-2)`. The excuse's own
  lines say what the excuse header does not: backlog "`ftbfs`: a new
  package with old binaries in the release".
- **A blockage no case is for.** baloo-widgets5, new, 308 days in
  -proposed, its builds "Failed to upload" everywhere: recorded with no
  case. Rare; a case only if it keeps turning up.

---

## #33 — The first close check

**Date:** 2026-11-28

Run 64, a dry run with slice 17's close check over the 17 own bugs filed
in runs 26 to 63 (24 tasks).

- **Two bugs nobody closed.** ifcopenshell and secsipidx migrated on
  2026-11-20 and their leftover-binary bugs were still open eight days
  later: britney does not close `update-excuse` bugs, and the archive
  admin who removed the binaries did not either. Both are listed
  `would close (dry-run) Fix Released` with the migration as evidence.
- **Three a person closed first.** eclib, bear and brial were set Fix
  Released by hand, and libplacebo's allowlist bug Invalid on both
  tasks: the read-back lists them as human closes and the close check
  leaves them alone, as it should.
- **No evidence, still blocked: 15 tasks.** Every other own bug's
  package was blocked by the same case again; none had the condition
  gone without evidence. The MIR tasks on dotnet11 and python3.15 are
  never checked (the MIR team's).
- The run took 24 minutes (3,580 Launchpad requests), the close check's
  publication reads included: closing adds about three reads per open
  task.

Run 66 (2026-11-30, after the three review rounds, at 2d8d400), on a
slow Launchpad day (53 minutes for 1,599 packages): the same close
check as run 64. ifcopenshell and secsipidx `would close (dry-run) Fix
Released` on their migration, 15 tasks still hold, the 5 tasks people
closed left alone, the 2 MIR tasks not checked; no close lookup failed.

## #34 — The first update-comment check

2026-12-01. Run 69, a dry run with slice 18's update comments (at
07d0b5f), 1,392 packages in 39 minutes (2,520 Launchpad requests).

- **No condition changed.** All 10 open own bugs whose package was held
  by its own-bug record this run (c2esp's FTBFS, five dropped
  architecture, four allowlist needed) had the same version and
  architecture set as when filed: nothing to comment on, so the summary
  has no "Update comments" section. The done-when's "would comment"
  line is shown only by the tests so far.
- **MIR bugs never get one.** dotnet10's and mod-wsgi's MIR bugs come
  back `covered (mir-bug)`: a covered result carries no condition, so
  the update-comment check has nothing to compare with the filed
  condition. A new version of a package on a MIR bug says nothing.
- The three leftover-binary bugs people closed (eclib, bear, brial) were
  not matched again by their case: no "human said fixed, still failing".

## #35 — The first interactive run with other blockers

2026-12-03/04. Run 71, interactive (at afe522e), excuses of 2026-12-03
21:09: 3,540 packages (2,125 not in run 70, mostly new autosyncs) in
1 h 43 min, prompts included; 18 prompts (17 yes, 1 no: libgweather,
journal #31's case again), 17 filed, 1 would-update, 22 writes.

- **Nothing said it could stop.** Long silences between prompts, and
  no word on whether Ctrl-C was safe, kept Sebastien at it until 1:30.
  It was safe (outcomes and answers are stored as each case is decided,
  a write in progress is an intent that recovery finishes), but `run`
  prints a traceback on Ctrl-C and leaves the run unfinished, where
  `review` says its answers are recorded. The progress counter
  (`--verbose`, backlog since run 33) would have shortened the wait.
- **No facts are ever the same twice.** Of the 1,415 packages in both
  runs 70 and 71, none had the same facts hash, nor did any package of
  run 71 match any earlier run: `current_age` is in the facts and grows
  every run. For 882 of the 1,415 it is the only difference. Reusing
  work on unchanged facts, as the old pmtriage did, cannot start from
  this hash as it is. Next most changed: build records (406), reasons
  (308), the missing-build lines (307), the version (288).
- The run's Launchpad request count is printed, not stored, so where
  the 1 h 43 min went cannot be read back.

## #36 — The first runs that could stop, and the progress counter

2026-12-05. Two interactive runs at 94427b5 (Ctrl-C and `--verbose`,
journal #35), excuses of 2026-12-05 07:00. Run 72 stopped by Ctrl-C
after 38 packages; run 73 finished: 3,232 packages in 59.5 min, prompts
included, 4,540 Launchpad requests; 5 prompts, all yes: 3 filed
(rsyslog, snowball, nfs-ganesha), 1 update (libgweather), 1 close
(pg-uuidv7).

- **Stopping works.** The Ctrl-C notice came once, before the first
  prompt. Run 72's row has `interrupted_at` and no `finished_at`, 38
  packages counted; its summary says "interrupted at" and names the
  package it was in (`interrupted during: rsyslog`), which is not
  placed.
- **The estimate counts the person's time.** The time left came out
  about twice the real figure: 412 min at 100 packages for some 41 left
  in the loop, 63 at 1,000 for 26, 26 at 2,000 for 12. The average per
  package includes the minutes spent reading and answering prompts
  (start to 100: 13 min with rsyslog's prompt and a cold start; 500 to
  600: 6, snowball; 1,500 to 1,600: 10, nfs-ganesha), while the machine
  went through 600 packages in 2 min between them: about 27 of the
  loop's 54 min were prompts. Which prompts are still to come cannot be
  known, so the estimate can only be of the machine's time.
- **Silence after the last line.** "3200/3232, about 1 min left" was
  followed by 5½ min with nothing printed: the close check, the update
  comments and the pg-uuidv7 close prompt come after the package loop.
- **An expired token shows at the first yes.** In run 72 the write
  token had expired; it showed as a 401 on reading the filing target,
  after brltty's proposal was read and answered `y` (`lookup-failed`,
  `write-target`, nothing written). Every later yes would have failed
  the same way. The writer never opens a browser by design; renewing
  is by hand in the container. A run could use the token once before
  its first prompt and stop with "token expired" instead. In run 73
  brltty was not proposed: its riscv64 build was pending again.
- **A removal that named the wrong bug.** pg-uuidv7's NBS binary on
  armhf was removed with the comment `NBS (lp: #2189885)`, an unrelated
  golang CVE bug, for #2189895, so the bug stayed New. The close check
  reads the publications, not removal comments, and proposed the close.
- Assigning others is still refused (401, journal #24's case), for
  bruce-cable, ubuntu-openstack and desktop-packages; each fallback
  subscribed them.

## #37 — The first `--newest` run

2026-12-08. Run 74, a dry run at b36829c with `--newest 20`, excuses of
2026-12-08 17:29: 20 packages in 2 min, 87 Launchpad requests in 130 s
(a full run is about 60 min). 0 writes, no failed lookup.

- **The selection is right.** Read again from the same excuses, the 20
  are the 20 youngest entries with `current-age` over 3, in that order;
  `age-requirement` is 0 or absent on all 4,065 entries, and 4 have no
  `current-age`. 1,547 entries (38 %) were 3 days old or less, against
  532 of 3,112 on 2026-11-20.
- **The youngest late entries are one batch.** The excuses list entries
  by age, so the late ones start at entry 1,547 and come in large ties:
  15 of the 20 share one `current-age` (3.0826, one britney batch), and
  the cut at 20 fell inside a group of 8 at 3.8116, taken in file order.
  Just past 3 days, most still wait on autopkgtests: 9 recognised (7 of
  them tests waiting or running), 10 report-only (7 autopkgtest
  regressions, 3 Debian removals), one case outcome (qemu-hwe's FTBFS,
  out of scope), nothing would-file. A quick check that the tool runs,
  not a sample of the cases: a spread over the late entries (every
  k-th) would reach more of them.
- **The read-back stays run-wide.** The own-bug read-back read all 38
  own bugs, and the summary lists the 27 a person closed, none of them
  on the 20 packages; the close check and the update comments looked
  at none, as a partial run should. The list is the same as a full
  run's, so it is noise in a quick run rather than wrong.

## #38 — Failure extraction `alpha-2` on stored logs

2026-12-09. Journal #22's probe again, read-only: each of the 1,498
distinct failure-extraction inputs in the store, from runs 36 to 74,
answered by `alpha-1` and by `alpha-2` from the same logs. Figures
as of the review fixes of alpha-2 (empty stage, `dh_python3`, the test
step known from its failure line, PHP's `Fatal error:`).

- **Labels**: `testsuite-failure` 652 → 387, `compiler-error` 431 →
  415, `other` 0 → 132, `configure-error` 117 → 113,
  `dpkg-gensymbols-mismatch` 24 → 25, `dh-missing-files` 32 → 23,
  `builder-failure` 17 → 17, declined 225 → 386.
- **The declines are the echoes and wrappers.** Of the 213
  `testsuite-failure` answers now declined, nearly all quoted
  `   dh_auto_test …`, `   debian/rules override_dh_auto_test`, or
  `dh_auto_test: error: … returned exit code`: the label was a guess
  from the step, the excerpt said nothing. The rest found no signature
  in the failing step (a pybuild run whose failing interpreter's output
  sits more than 150 lines above, a test runner with no known summary
  line). Declining shows them as log links only, as #22 wanted.
- **`other` is the catch-all, as #32 asked**: 104 former
  `compiler-error` answers, mostly cargo's `failed to select a version`,
  pg_buildext's `debian/control needs updating`, and pyproject errors.
- **`dh-missing-files` lost nine `dh_missing: warning:` lines** from
  steps before the one that failed (theme-d, rdkit): they did not fail
  the build.
- **The reviewed logs**: autopkgtest quotes its `FAIL:` block,
  rust-rust-apt its `---- records::fields stdout ----` block, libraw the
  `dpkg-gensymbols: error:` line on both architectures, koko the missing
  REQUIRED package and the `CMake Error`, apache-arrow its two lines,
  geoalchemy2 the `OperationalError`, xilinx-runtime the compiler error
  434 lines up. Their trimmed logs are test fixtures.
- **Parallel make prints the error after make's own line too**:
  bsdgames-nonfree's first `make[1]: *** … main.o` comes before any
  `error:` (`-j8`); its compiler error comes 176 lines later. The
  window runs from 150 lines above make's first failure down to the
  conclusion.

## #39 — A run stopped by a slow Launchpad

2026-12-09. Run 75, interactive at 462142b (alpha-2's first run), excuses
of 2026-12-09: stopped by Ctrl-C after 231 of 4,012 packages, 6
extraction answers stored (1 found, 5 declined): too few to judge
alpha-2, which waits for the next full run.

- **Silent for 28 minutes, then `about 1091 min left`.** Not setup: the
  progress clock starts after it, and it was quick. Launchpad was slow:
  build logs reached the store about one a minute, each download 1-2
  minutes with retries, until 502s and read timeouts gave up after 3
  attempts. The 124 packages after the 100th, needing no log, took 3.5
  minutes. The estimate was right; nothing said why, so the run looked
  hung, as in #35. Backlog "Say when Launchpad is slow" (7d31e3a).
- The failed downloads were recorded as failed lookups and proposed
  nothing, as designed.
- To compare alpha-2 on the next full run: rerun journal #38's probe
  (scripts in the git-ignored `scratch/alpha2/`, `probe.py` and
  `diff.py`, run in Workshop) and review the run's extraction bucket.

## #40 — A build log of 2 GB, and the first slow notices

2026-12-10. Run 76, interactive at 80765aa, excuses of 2026-12-10 07:35:
killed by the kernel for memory after 57 of 3,917 packages, no prompt
yet. The run row has neither `finished_at` nor `interrupted_at`: a
SIGKILL leaves no time to write either.

- **The slow notice works.** Launchpad was slow again: "Launchpad slow"
  twice and "back to speed" twice in 18 minutes, the first before the
  first progress line, which came at 7 minutes (21 packages) by time
  rather than at package 100.
- **One line of 2 GB.** The 58th package, qlogo 1.02-2, failed on
  ppc64el with a 2 MB gzip log that uncompresses to 2,147,716,092 bytes:
  3,630 lines, one of them 2,147,418,178 bytes (`> ?` and spaces, a test
  waiting at a prompt until sbuild's limit). The rest is a normal log,
  its footer intact (`Fail-Stage: build`). `buildlog.text` held the
  whole log and its copies: 4.3 GB when the kernel killed it. Two `awk`
  probes of the line were killed the same way.
- **Fixed in** the commit after this entry: the log is uncompressed a
  megabyte at a time and each line keeps its first 64 KB, with a note of
  the bytes left out; a log over 256 MB once cut is refused as corrupt,
  not retried. qlogo's log reads as 363 KB in 31 MB of memory, stage
  `build`, extraction `found` `testsuite-failure` (`==== FAILED TESTS:`).
  The stored log stays as downloaded.
