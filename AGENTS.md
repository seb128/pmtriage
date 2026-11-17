# AGENTS.md

pmtriage triages Ubuntu packages stuck in proposed-migration and files
`update-excuse` bugs for the blockages rules can identify.

## Where things are decided

- **Design**: the wayfinder map,
  [.scratch/pmtriage-next/map.md](.scratch/pmtriage-next/map.md), is the
  source of truth. Read it before discussing or changing the design; each
  decision lives in a ticket it links, and its Notes say how tickets are
  worked.
- **Building**: [the build plan](.scratch/pmtriage-next/build-plan.md)
  orders the alpha into slices; its section 1 says how a slice session runs.
- **Terms**: [GLOSSARY.md](GLOSSARY.md). Use its words in code, docs and
  tickets; update it when a term settles or shifts.
- **Lessons from real runs**: [doc/design_journal.md](doc/design_journal.md).
  When running the tool shows something wrong or surprising, add a dated
  entry.

## Guardrails

- Launchpad writes happen only when Sebastien runs the tool. A session
  never creates, reads or uses a Launchpad write credential; anonymous
  reads are fine, and tests use fakes.
- Commit messages end with their body: no `Co-Authored-By` or other AI
  attribution line.

## Old tree

`scripts/`, `skills/`, `corpus/` and the tests outside `tests/next/` are
the previous agent pipeline: a source to copy from, left unchanged until
slice 16 of the build plan deletes them.

## Development environment

Code for the new system is run and tested in the Workshop container defined
in `.workshop/dev.yaml` (Ubuntu 26.04, Pydantic 2, distro packages only),
not on the host. The project is mounted at `/project` inside it, so edit
files on the host and run commands through Workshop:

```
workshop launch dev                 # once; `workshop refresh dev` after changing .workshop/
workshop run dev check              # ruff, mypy and the unit suite (`make all`)
workshop exec dev -- python3 -m pytest tests/ -k <name>
workshop shell dev                  # interactive shell
```

A new dependency is an apt package added to
`.workshop/pmtriage-dev/hooks/setup-base` (and to `check-health`), never a
pip install. The Launchpad token is created by hand inside the container
and kept in `~/.cache/pmtriage`, which survives a refresh.
