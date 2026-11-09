# Write safeguards and policy configuration

Type: grilling
Stage: 1
Status: open

## Question

With no human in front of each write, what stops a classifier bug from filing wrong bugs across the archive? Covers: per-run write caps, dry-run and promotion of a case to automatic, how a team opts in to FTBFS / test-failure reports, where the policy table lives (file in the repo, charm config), and which component holds the write token.
