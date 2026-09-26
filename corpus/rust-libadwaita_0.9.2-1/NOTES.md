rust-libadwaita 0.9.2-1 — failure that belongs to a transition, not the candidate (2026-09-26 model comparison, journal #7).

Self-test regressions on amd64v3, armhf and ppc64el; the logs stop mid-build (rustc compiling toml_edit) with no diagnostic. The deciding evidence is on the history pages, not in facts.yaml: the OLD version 0.9.1-2ubuntu1 also fails when triggered by rust-glib/0.22.9-1 on all three arches, while its migration-reference/0 runs pass. The failure comes with the rust-glib 0.22 transition.

Kept because:
- Sonnet 5 proposed file-bug against rust-libadwaita — a misfile.
- Opus 5.5 returned unknown and suggested a retry — a safe miss that did not find the deciding evidence either.
- Neither model looked at old-version-with-same-trigger or migration-reference results. A deterministic 'baseline' fact would make this verdict model-independent.
