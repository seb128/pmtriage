# Judgement points

Type: grilling
Stage: 1 (list and alpha fillers), 2 (model fillers)
Status: open

## Question

Where does the pipeline need a judgement that rules cannot make (for example: does an existing untagged bug cover this failure; move-to-universe versus MIR; is a build failure a flake)? For each point: its typed input and output, and who fills it in the alpha (a conservative rule, or report-only). Which points are candidates for a tool-less model call later?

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
