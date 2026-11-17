# pmtriage

Ubuntu packages uploaded to the development release wait in -proposed until
proposed-migration lets them through. Many get stuck: a failed build, a
binary left behind, a dependency that is not in Ubuntu, a new MIR
requirement. Finding them means reading the excuses, then investigating
each package on Launchpad, checking whether a bug already exists and filing
one if not. That is slow, repetitive and easy to do inconsistently, and the
knowledge of how to handle each case lives in people's heads.

pmtriage runs unattended over everything in -proposed and files
`update-excuse` bugs for the blockages that rules can identify. A policy
table decides, case by case, what it may write to Launchpad; everything
else is reported. The design, and every decision behind it, is in the
[map](.scratch/pmtriage-next/map.md).

## Status

A report-only alpha is being built, slice by slice, following the
[build plan](.scratch/pmtriage-next/build-plan.md); each slice's *Status*
line says how far it has got.

## Running it

pmtriage runs in the Workshop container defined in `.workshop/dev.yaml`,
not on the host:

```
workshop launch dev
workshop run dev pmtriage --help
workshop run dev check
```

[AGENTS.md](AGENTS.md) has the rest of the development commands.

## Where to read

| Question | Read |
|---|---|
| What is the system, and what is decided? | the [map](.scratch/pmtriage-next/map.md) and the tickets it links |
| What is being built, in what order? | the [build plan](.scratch/pmtriage-next/build-plan.md) |
| What does a term mean? | [GLOSSARY.md](GLOSSARY.md) |
| What did real runs get wrong? | [doc/design_journal.md](doc/design_journal.md) |
| How do I work on the code? | [AGENTS.md](AGENTS.md) |

`scripts/`, `skills/`, `corpus/` and the tests outside `tests/next/` are
the previous agent pipeline, kept only as a source to copy from until
slice 16 of the build plan deletes them.
