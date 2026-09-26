gprbuild 2025.0.0-4.2 — one root cause, three findings (2026-09-26 model comparison, journal #7).

Three s390x autopkgtest regressions (ada-bar-codes, gprconfig-kb, libtemplates-parser) all fail with the same 'raised TASKING_ERROR : System.Tasking.Stages.Activate_Tasks: Failure during activation'. History shows ada-bar-codes passing with gprbuild 4build3 (2026-09-14) and failing on every completed run with 4.2, so the candidate is the cause even though its changelog is a trivial NMU: the rebuild changed the binary under test.

Kept because:
- Sonnet 5 returned nothing-to-do for ada-bar-codes on changelog plausibility while filing for the other two — internally inconsistent. Opus 5.5 identified the single root cause.
- Both models still proposed THREE bugs: the dispatcher asks one verdict per finding and nothing reduces them. First concrete case for the reducer.
- libtemplates-parser's migration-reference/0 run also fails (2026-09-26), so that finding is not cleanly attributable; the 'does it fail without the candidate?' evidence is not in facts.yaml today.
