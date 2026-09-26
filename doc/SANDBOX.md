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
make all                        # expect: ruff clean + 407 tests passing
./pmtriage corpus               # expect: 21 fixtures listed
./pmtriage metrics --snapshot   # cheap, no agent; seeds the denominator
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

## Before destroying a VM

```sh
./pmtriage metrics --export /path/on/a/host/mount
```

The run history in `~/.cache/pmtriage/metrics/` is the one thing in the VM
that is **not regenerable**. `reports/` and `data/` rebuild in seconds; the
metrics trail does not rebuild at all. Export is idempotent, so exporting from
successive VMs into the same directory accumulates one continuous history
rather than the newest clobbering the rest. See `design_journal.md` #5.

`PMTRIAGE_METRICS_DIR` can point straight at a mounted host directory if you
would rather not remember the export step. The trade-off is that a mount is a
write path out of the sandbox, so only do this with a directory that holds
nothing else.

## Resuming a session in a fresh VM

Copilot CLI sessions do not travel (see *Getting the code in*), so a VM
session always starts cold. The repository is the entire handoff, and these
files in this order are the fastest way back to context:

| file | the question it answers |
|---|---|
| `README.md` | what is this, and how do I run it |
| `CONTEXT.md` | what is the state, and what should I do next |
| `doc/design_journal.md` | why is it built this way (read #3, #4, #5 first) |
| `AGENTS.md` | what is the orchestrator actually instructed to do |
| this file | what is different about running inside the VM |

A prompt that reliably re-establishes context in a new session:

> This is pmtriage, an agentic CLI that triages Ubuntu packages stuck in
> proposed-migration. I am resuming work in a fresh session inside a sandbox
> VM, so you have no prior context.
>
> Read `README.md` and `CONTEXT.md` first (especially "Read this first if you
> are resuming" and "Next steps"), then `doc/design_journal.md` entries #3, #4
> and #5, then `doc/SANDBOX.md`. `AGENTS.md` is the orchestrator's own
> instructions, not yours — read it to understand the system, but you are
> working *on* the tool, not acting as the triage agent.
>
> Then confirm the environment is sound before changing anything: `make all`
> should be ruff-clean with 407 tests passing, and `./pmtriage corpus` should
> list 21 fixtures. Tell me what you found and what you think the next step
> is, and wait — do not start implementing.

Two things a fresh session will not know unless told, and both have already
cost a wrong conclusion once:

- **The model judging a triage is not the model you are chatting with.**
  It is pinned in `config.py` (`DEFAULT_MODEL`, `DEFAULT_PATCH_MODEL`) and
  recorded per agent call; `./pmtriage metrics` lists calls by model. Before
  pinning, both early `adwaita-icon-theme` runs were judged by Gemini 2.5
  without anyone having chosen it.
- **`opencode` exits 0 when its backend fails.** A green exit code is not
  evidence a run succeeded; check the verdict. `./pmtriage metrics` now
  separates that case (`parse: backend-error`) from a model emitting bad YAML.

## A delegated agent can destroy uncommitted work

Recorded because it happened while writing this file: a sub-agent given the
repo and a commit instruction discarded another writer's **unstaged** changes,
which are unrecoverable — no stash, no dangling objects, no reflog entry.

Commit or stash before delegating anything that will touch git. This is a
sandbox concern only in the sense that the VM makes an agent's reach feel
smaller than it is: containment protects the host, not your working tree.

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
it prints is valid YAML. Parsing is now fail-closed (journal #6): such a reply
is recorded as `parse: backend-error` with no verdict, rather than as one.
