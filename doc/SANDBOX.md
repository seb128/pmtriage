# Running pmtriage in a sandbox

## Why

pmtriage feeds an LLM agent text that **anyone can influence**: autopkgtest
logs, build logs, Launchpad bug descriptions. That agent runs under
`opencode run --auto`, which auto-approves every tool call, and its skills
legitimately need `curl`, `lpcli`, `zcat` — and, for `debug-build`, source
unpacking, `quilt` and a package build.

The tool-less pattern used by ubuntu-sponsoring-frontdesk's
`sponsoring-reviewer` agent therefore **does not port**: that agent is a pure
text reviewer and can be given no tools at all, so its VM is defence in depth.
pmtriage's agent is *meant* to act, so containment is the **load-bearing**
safeguard, not a backstop. See `design_journal.md` #2.

Conclusion: pmtriage should be run inside a disposable VM, not on the
workstation.

## What the VM needs

A multipass (or equivalent) Ubuntu VM with:

```sh
sudo apt install -y python3 python3-yaml python3-pytest git curl xz-utils
```

- **`ruff`** for `make lint` — `pipx install ruff` or `snap install ruff`.
- **`opencode`** (`snap install opencode`) or the GitHub Copilot CLI; the
  backend is selected by `orchestrator.build_cmd()`.
- **`lpcli`** on `PATH` (the agent's own Launchpad query tool, anonymous —
  reads only). Typically `~/.cargo/bin`, so
  `export PATH="$HOME/.cargo/bin:$PATH"`.
- **`launchpadlib`** (`python3-launchpadlib`) only if you intend to run
  `./pmtriage execute`, which performs the approved Launchpad writes. Triage
  itself never writes.
- For `debug-build` only: `devscripts`, `dpkg-dev`, `quilt`, `ubuntu-dev-tools`.

No project install step: `./pmtriage` runs from the checkout and
`scripts/pmtriage_lib/` is imported by path.

## Getting the code in

The repository is the handoff medium. Everything needed to resume a session
is committed — `CONTEXT.md` (current state), `doc/design_journal.md` (why),
`corpus/` (frozen real cases). `reports/` and `data/` are gitignored and
regenerate in seconds.

Copilot CLI sessions are **not** portable into the VM: they live in the host's
local session store (`~/.copilot/session-store.db`) and are not synced to the
cloud store. Mounting `~/.copilot` into the VM would defeat the isolation the
VM exists to provide. Resume from the committed docs instead.

## First run in a fresh VM

```sh
git clone <this repo> ~/hacking/pmtriage && cd ~/hacking/pmtriage
make all                        # expect: ruff clean + 338 tests passing
./pmtriage corpus               # expect: 21 fixtures listed
./pmtriage <package> -v
```

`make all` passing against the committed corpus means the deterministic half
of the pipeline is behaving identically to the host — that is the check worth
running before trusting any triage output from a new environment.

## After syncing new commits

`facts.yaml` is only rewritten when its **content** changes, and prep prints
`facts unchanged ... (mtime preserved)` when it does not. That message is
easy to misread as "prep ran correctly": it also appears when the VM is
running older code that produces the same facts it produced before. After
pulling a change that affects fact-gathering, confirm the new code is actually
in use rather than assuming `-f` was enough:

```sh
git log --oneline -1
grep -c "== autopkgtest summary ==" reports/<pkg>/facts.yaml   # extractor c7fbbd6
```

## Safeguards still missing

Tracked in `design_journal.md` #2; none of these are implemented yet, and the
sandbox is currently the *only* layer:

- A restricted `pmtriage-triage` agent for the `investigate-*` skills: read,
  plus bash narrowed to `curl`/`zcat`/`lpcli`; `edit`/`write` denied.
- Tripwires: agent-not-found must fail **closed**; an unexpected `tool_use`
  from a restricted agent discards the reply.
- A run timeout (frontdesk uses 300s) on both `subprocess.run` call sites.
- Per-package and per-run call budgets.
- Caps on untrusted log text placed in prompts — *partly done*: log excerpts
  are now bounded to 12KB by `atp_fetch` (c7fbbd6), but Launchpad bug text is
  still uncapped.
- `--format json` for durable token/cost accounting.
- A `debug-build` gate: it should refuse to run unless it can detect that it
  is sandboxed.

Note that `opencode` **exits 0 when its backend fails**, and the error payload
it prints is valid YAML, so `_extract_yaml` records it as a triage verdict.
Fail-closed parsing is part of the same seam.
