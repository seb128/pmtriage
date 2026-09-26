gprbuild 2025.0.0-4.2 — one intermittent failure, three findings (journal #7 and its postscripts).

Three s390x autopkgtest regressions (ada-bar-codes, gprconfig-kb, libtemplates-parser) all fail with the same `raised TASKING_ERROR : System.Tasking.Stages.Activate_Tasks: Failure during activation`.

The newest runs make it look like the candidate: ada-bar-codes and gprconfig-kb passed with gprbuild 4build3 on 2026-09-14 and have failed on every 4.2 run. The older history says otherwise: the identical TASKING_ERROR appears without the candidate (ada-bar-codes 2026-08-15, 08-16, 09-01; gprconfig-kb 09-13), and libtemplates-parser fails 11 of 12 runs without it. Reference verdict: nothing-to-do (pre-existing intermittent failure; retry).

Kept because it fooled everyone at least once:
- The first reviewer verdict (file-bug) read only the newest runs.
- The first `history-summary.baseline` did the same (newest decisive run) and told Sonnet 5 the baseline was clean. Now judged over the whole window: `sometimes-fails-without-candidate`.
- Opus 5.5 proposed three bugs without the summary; with it, it got two of three right by reading the full page itself.
- Both models propose one action per finding for a single root cause: the case for the reducer.

Facts refreshed 2026-09-26 (same candidate) so the fixture pins the deterministic answers: every regression carries `history-summary` with `baseline: sometimes-fails-without-candidate` and `same-failure-without-candidate: same-failure`, and all three share the `failure-fingerprint` line of the TASKING_ERROR — so the dispatcher now makes ONE agent call for the three consumers instead of three (journal #9). The facts the #7 comparison ran on predate all of this; the saved ada-bar-codes and libtemplates-parser pages in tests/fixtures/atp_history/ carry that evidence.
