# Alpha annotation and review tooling

Type: grilling
Stage: 1
Status: claimed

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
