# Write safeguards and policy configuration

Type: grilling
Stage: 1
Status: claimed

## Question

With no human in front of each write, what stops a classifier bug from filing wrong bugs across the archive? Covers: per-run write caps, dry-run and promotion of a case to automatic, how a team opts in to FTBFS / test-failure reports, where the policy table lives (file in the repo, charm config), and which component holds the write token.

## Comments

- 2026-11-11, from [Dedupe and bug lifecycle](04-dedupe-and-bug-lifecycle.md):
  to decide here, how dry-run interacts with the own-bug key (source,
  case, blockage start): whether a dry-run "would file" is recorded once
  per key rather than every run, and what happens to it when the case
  switches to automatic. Closing, Invalid-on-deletion and update comments
  are writes too and fall under the policy table.
- 2026-11-11, inputs from Sebastien's Pydantic lessons, reviewed with him:
  - **The writer takes a validated model object, never a dict.** The old
    writer accepted two shapes for the same field without complaint.
  - **Config format of the policy table.** PyYAML follows YAML 1.1:
    `mode: off` and an unquoted `no` load as `False`, `1.10` as `1.1`,
    before validation runs. The file that controls automatic filing must
    not be misread this way: decide the format (TOML, or YAML with a
    1.2-safe loader) and validate it into a class.
  - **A dry-run "would file" holds the full bug proposal as a typed,
    validated field.** The old `reduce.py` rewrote the op in place and
    left the set-aside bug flat and unvalidated.
