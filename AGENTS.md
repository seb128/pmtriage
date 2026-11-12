# AGENTS.md

pmtriage is being redesigned. The design source of truth is the wayfinder
map, [.scratch/pmtriage-next/map.md](.scratch/pmtriage-next/map.md): read it
before discussing or changing the design. Each decision lives in its ticket
under `.scratch/pmtriage-next/issues/`, linked from the map. Domain terms are
in [GLOSSARY.md](GLOSSARY.md).

`PRD.md`, `plan.md` and `CONTEXT.md` describe the old propose-only pipeline
and are context material only. Their replacement is the ticket
[Replace the docs for the new system](.scratch/pmtriage-next/issues/12-replace-the-docs-for-the-new-system.md).

Running or changing the old pipeline (`scripts/`, `skills/`): its
orchestrator rules are in [skills/orchestrator.md](skills/orchestrator.md).

## Development environment

Code for the new system is run and tested in the Workshop container defined
in `.workshop/dev.yaml` (Ubuntu 26.04, Pydantic 2, distro packages only),
not on the host. The project is mounted at `/project` inside it, so edit
files on the host and run commands through Workshop:

```
workshop launch dev                 # once; `workshop refresh dev` after changing .workshop/
workshop run dev check              # ruff + the unit suite (`make all`)
workshop exec dev -- python3 -m pytest tests/ -k <name>
workshop shell dev                  # interactive shell
```

A new dependency is an apt package added to
`.workshop/pmtriage-dev/hooks/setup-base` (and to `check-health`), never a
pip install. The Launchpad token is created by hand inside the container
and kept in `~/.cache/pmtriage`, which survives a refresh.
