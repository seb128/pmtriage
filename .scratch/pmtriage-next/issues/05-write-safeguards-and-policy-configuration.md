# Write safeguards and policy configuration

Type: grilling
Stage: 1
Status: open

## Question

With no human in front of each write, what stops a classifier bug from filing wrong bugs across the archive? Covers: per-run write caps, dry-run and promotion of a case to automatic, how a team opts in to FTBFS / test-failure reports, where the policy table lives (file in the repo, charm config), and which component holds the write token.

## Comments

- 2026-11-11, from [Dedupe and bug lifecycle](04-dedupe-and-bug-lifecycle.md):
  to decide here, how dry-run interacts with the own-bug key (source,
  case, blockage start): whether a dry-run "would file" is recorded once
  per key rather than every run, and what happens to it when the case
  switches to automatic. Closing, Invalid-on-deletion and update comments
  are writes too and fall under the policy table.
