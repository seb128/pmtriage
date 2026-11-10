# pmtriage

Triage of packages stuck in Ubuntu proposed-migration: identify why each is blocked and report it.

## Language

**Case**:
A kind of blockage that pmtriage recognises, such as NBS or a regressing FTBFS.
_Avoid_: Skill, playbook entry

**Dropped architecture**:
A case where the new source deliberately no longer builds on an architecture that still carries binaries from the previous version.
_Avoid_: Arch-restriction NBS

**Leftover binary**:
A case where -proposed still holds a binary from an earlier upload that the newest upload no longer builds, blocking migration until an archive admin deletes it.
_Avoid_: Cruft, plain NBS

**NBS**:
A binary in the release pocket that its source no longer builds; cleared by archive admins after migration and never a pmtriage case.

**Judgement point**:
A place in the pipeline where the facts alone do not determine the answer.

**Typed step**:
A judgement point with a fixed, validated input and output, so that a rule, a human or a model can fill it interchangeably.
_Avoid_: Phase, agent call

**Policy table**:
The per-case configuration saying whether pmtriage files automatically, for which scope, or only reports.
_Avoid_: Human gate, approval flow

**Report-only**:
A case outcome that appears in the run summary with nothing written to Launchpad.
_Avoid_: Flag, propose-only

**Dry-run**:
A policy mode in which a case does everything except the Launchpad write and records what it would have filed.

**Filing condition**:
The exact observed problem a bug was filed for, recorded so a later run can check whether it still holds.

**Investigation layer**:
An optional downstream service that analyses a filed bug's root cause or proposes a fix; not part of the core pipeline.
