# Alpha annotation and review tooling

Type: grilling
Stage: 1
Status: resolved

## Question

What tooling does the alpha give a human to review interpretation answers
and decisions, and to read the record back? Covers: how answers are
sampled from a run (random, per point, per case; matched and unmatched),
how a review is recorded as an annotation (a review file written by one
command and validated by another, or an interactive prompt), how
`--interactive` answers and offline reviews share one annotation path, and
the read-only report a promotion to `automatic` quotes (per case and write
kind: interactive yes/no counts, recent `wrong` reasons, cap-exceeded and
stopped runs, new versus still-pending would-files over time). Also: what
the first accuracy figure for the regex heuristic is computed over.

## Comments

- 2026-11-11, graduated from the map's Evaluation set fog (stage-1 part).
  Inputs: the annotations table and record levels in
  [Decision record and state store](03-decision-record-and-state-store.md)
  (append-only, typed correct answer, source, who, when, note; its
  Handed on sketches a sample command writing a TOML/JSON review file and
  an annotate command validating it); interactive runs and the promotion
  report in
  [Write safeguards and policy configuration](05-write-safeguards-and-policy-configuration.md);
  the two alpha interpretation points in
  [Interpretation points](02-judgement-points.md). Stage-2 evaluation
  (who annotates at scale, replay) stays in the fog.
- 2026-11-11, decided: **the alpha has an offline review path beside
  interactive runs**, scoped to what interactive runs cannot see:
  `covered` and `not-matched` case evaluations (a wrong `covers` or a
  missed match files nothing, so no `[y/N]` ever shows it) and
  failure-extraction answers judged on their own (excerpt and label), since
  a yes to a correct filing with a wrong excerpt records `right`. Rejected:
  interactive only (measures precision, never misses); offline as the main
  path (interactive runs are where bring-up review time goes).
- 2026-11-11, decided (on Sebastien's challenge): **an interactive `n`
  asks what was wrong**, one key then an optional free-text reason:
  `[c]ase doesn't apply`, `[b]ug already covers it` (asks for the bug
  number, stored as the correct coverage answer), `[e]xcerpt`, `[l]abel`,
  `[o]ther`. The choice decides which record the `wrong` annotation lands
  on: case evaluation, bug-coverage answer, or failure-extraction answer.
  A proposal with any wrong part is answered `n`, never filed: Sebastien
  fixes the case in a coding session and reruns. Rejected: a third
  answer "file it, but the extraction is wrong" (files a bug that
  misleads its reader); free text only (cannot be counted per point).
- 2026-11-11, decided: **offline review is a terminal prompt**,
  `pmtriage review`: sampled items one at a time with their evidence, the
  same `y/n` keys and what-was-wrong flow as an interactive run, plus
  `s`kip, `q`uit and `v` (whole failing stage in `$PAGER`). Each answer is
  validated and written at once, through the same annotation writer as
  interactive runs. A correct excerpt is entered as a line range of the
  shown log and stored verbatim from it; a correct covering bug as a
  number or none. Rejected: a review file written by `sample` and
  validated by `annotate` (two commands and an editor step make the
  review less likely to happen; errors arrive after the fact). A file
  import feeding the same writer stays possible later.
- 2026-11-11, decided: **`review` samples from three buckets**, each a
  failure interactive runs cannot show: `covered` case evaluations (does
  that bug cover this blockage), failure-extraction answers (excerpt and
  label), and blocked packages with nothing matched (not migrating, no
  case matched, not report-only), judged per package: a `n` asks which
  case should have matched. Inputs whose hash already has an annotation
  are not offered again. Default draw is a few per bucket (about 5 each);
  `--bucket` and `--count` focus it. Rejected: a plain random sample (about
  30k case evaluations per run, nearly all trivially right `not-matched`;
  `covered`, the riskiest, would almost never come up).
- 2026-11-11, decided: **an interactive `y` annotates every answer the
  proposal was built from**: `right` on the case evaluation, the
  failure-extraction answer and each `does-not-cover` that let it
  through, all `human-reviewed`, since any wrong part is answered `n`.
  Without this the extraction figure would be built from `n`s and review
  only. Accepted cost: a quick `y` checks an excerpt less closely than an
  offline review; sources are not weighted differently in the alpha.
- 2026-11-11, decided: **the accuracy figure is per interpretation point
  and answerer version, as raw counts**: right, wrong, unsure, and how many
  of that version's answers are annotated. Unsure is counted apart, never
  as wrong; the latest annotation per answer wins; no percentages. Each
  regex fix is a new version and starts its own count. Re-scoring old
  annotations against a new version is stage-2 differential replay.
- 2026-11-11, decided: **one read-only `pmtriage report` command with two
  views**: `accuracy` (per point and answerer version) and `promotion`:
  per (case, write kind), one line per run (date, pipeline commit,
  interactive or unattended, y/n counts, cap-exceeded, stopped, would-file
  new/pending), then the last 5 `wrong` annotations with key and reason.
  Last 10 runs by default (`--runs N`); reads the store in WAL mode, so it
  works during a run. Per run, not a total, so the rows after a fix stand
  apart from the ones before; the promotion commit quotes them.
- 2026-11-11, decided: **`review` is measurement only**: it never writes
  to Launchpad and an annotation never overrides a pipeline decision (a
  second configuration channel beside the policy table; breaks "an
  annotation never changes the answer it is about"). A wrong `covered` or
  a missed blockage is fixed the usual way: the rule in a coding session,
  or a bug filed by hand. So it is not lost, `review` ends by listing the
  unreported blockages it just recorded. An annotation's `who` is the
  local user name; no account system in the alpha.

## Answer

Resolved 2026-11-11 with Sebastien. Detail is in the Comments above.

| Topic | Decision |
|---|---|
| Offline review | needed beside interactive runs, for what they cannot show: `covered`, missed matches, extraction judged on its own |
| Interactive `n` | one key for what was wrong (`c` case, `b` covering bug + number, `e` excerpt, `l` label, `o` other), optional reason; annotation lands on that record; a wrong part is never filed |
| Interactive `y` | `right` on the case evaluation and every answer the proposal was built from |
| Recording | `pmtriage review`: a terminal prompt with the interactive keys and the same annotation writer; correct excerpt as a line range, stored verbatim |
| Sampling | three buckets (`covered`, failure extraction, blocked package with nothing matched), about 5 each by default; already-annotated inputs skipped |
| Accuracy figure | per point and answerer version; right / wrong / unsure / annotated-of-total counts; latest annotation wins; no percentages |
| Promotion report | `pmtriage report promotion`: per (case, write kind), one line per run over the last 10, then the last 5 `wrong` reasons; `pmtriage report accuracy` beside it; read-only, works during a run |
| Feedback | review is measurement only; ends with a list of unreported blockages to handle by hand |

**Handed on**: re-scoring annotations against a new answerer version
stays with stage-2 replay (Evaluation set fog); a review-file import for
bulk or agent-assisted review is possible later through the same writer.
`GLOSSARY.md` gains *Review*. No ADR.
