# pmtriage — Session Handoff / Context

Living handoff so a future session (or person) can resume quickly. The authoritative
design lives in `plan.md` (engineering view) and `PRD.md` (user-story/decision view);
this file is the **current-state snapshot + next steps**.

_Last updated: 2026-06-24._

---

## What pmtriage is

An agentic CLI that helps an Ubuntu packaging team triage packages stuck in
**proposed-migration**. Deterministic Python gathers "base facts" from the
proposed-migration excuses data + Launchpad; an LLM orchestrator classifies each
blockage against a markdown **playbook** and writes a human-readable `report.md` plus
a structured, replayable `action.yaml`. Nothing is written to Launchpad without a
human gate.

## Status: Phase 9 (full excuses + team-mapping) — COMPLETE ✅

`make all` green: ruff + **121 pytest tests**.

### Phase 9 delivered

#### Full excuses support — any package can now be triaged
- `pmtriage package <name>` now uses the **full** proposed-migration excuses file
  (`https://people.canonical.com/~ubuntu-archive/proposed-migration/update_excuses.yaml`,
  xz-compressed despite the `.yaml` extension) rather than the by-team YAML.
- This means **any package stuck in proposed** can be triaged, not just team packages.
- `pmtriage team <name>` uses the **team-mapping JSON**
  (`https://static-reports.ubuntu.com/package-team-mapping.json`, `{team: [packages]}`)
  to get the package list, then intersects with the full excuses to find what's actually
  in proposed.
- The by-team YAML (`update_excuses_by_team.yaml`) is **completely dropped** — no longer
  fetched, parsed, or referenced.

#### Data sources (new)
| File | URL | Cache TTL | Purpose |
|------|-----|-----------|---------|
| `data/update_excuses_full.yaml` | full excuses URL (xz) | 6 h | all package data |
| `data/package-team-mapping.json` | team mapping URL | 24 h | team → package list |

#### Key implementation details
- Full excuses file is xz-compressed on the server; `fetch.ensure_fresh_full()` downloads
  and decompresses via `lzma` stdlib to `data/update_excuses_full.yaml`.
- `excuses.load_full_excuses()` uses plain `yaml.CSafeLoader` (no Python tags in full file).
- `excuses.find_package_in_full(data, pkg)` searches `data['sources']` list by `source` field.
- `excuses.entry_dictitems(entry)` is now trivial — full entries ARE the payload (returns entry).
- `excuses.load_team_mapping()` + `excuses.packages_for_team()` replace the old by-team parsing.
- `cmd_team` fetches both files then filters: `[p for p in team_packages if find_package_in_full(...)]`.

### Earlier phases validated (all committed)
- Phase 8 (LP writer + debug-build + debdiff): bubblewrap → bug filed + debdiff attached;
  pcsc-lite → retried i386/ppc64el.
- Phase 4 (NBS): cracklib2 → `op: file-bug` (ubuntu-archive).
- Phase 5 (retry-build): pcsc-lite → `op: retry-build`.
- Phase 6 (MIR): manpages → move-to-universe; fonts-font-awesome → MIR bug.
- Phase 7 (dependency-wait-deps): libportal → `dependency-wait-deps`.
- Phase 2 (FTBFS): acl→skip, bubblewrap→file-bug (with debdiff), libchewing→nothing-to-do.
- Phase 3 (autopkgtest): libpsl → `nothing-to-do` (transient LXD fluke).

## How to run

```sh
cd pmtriage
export PATH="$HOME/.cargo/bin:$PATH"   # only needed so the agent can reach lpcli
./pmtriage package <name>        # triage any package stuck in proposed
./pmtriage team <team-name>      # triage every blocked package for a team
./pmtriage execute <name>        # replay reports/<name>/action.yaml (y/N gate)
./pmtriage execute <name> --yes  # skip prompt
./pmtriage package <name> -v     # -v/--verbose: progress to stderr
./pmtriage package <name> -f     # -f/--force: re-run even if up to date
./pmtriage package <name> --refresh  # force re-download of excuses cache
make all                         # ruff + pytest
```

LP auth: first `./pmtriage execute` on a write op opens a browser for OAuth.
Creds cached at `~/.cache/pmtriage/credentials`.

Backend: defaults to `opencode`; set `PMTRIAGE_ORCHESTRATOR=agy` to use Antigravity CLI.

## Key design decisions (already settled — don't relitigate)

- **Full excuses file** is the single source of truth for all package data. By-team YAML
  is gone. Team membership comes from the team-mapping JSON.
- **launchpadlib for the deterministic scripts** (reads + approved writes via `pmtriage execute`).
  `lpcli` is the **LLM agent's tool only** for its own LP queries during a run.
- **`action.yaml` is structured/op-based** (`op: skip` / `nothing-to-do` / `file-bug` /
  `retry-build`), not free text — `execute` can replay deterministically.
- **`attach_patch` TODO substitution**: the skill writes `TODO` as bug-number placeholder
  in `dch` and DEP-3 `Bug-Ubuntu:` headers; `attach_patch` substitutes the real number.
- **debug-build triggers for ALL reportable FTBFS** — even known failures may have
  upstream/Debian fixes or benefit from a patch proposal.
- **Full upstream URLs in bug bodies** — never short hashes.
- **`patch` tag** is added automatically when a debdiff is attached.

## Layout / where things live

- `pmtriage` — main CLI (`package` / `team` / `execute`).
- `scripts/pmtriage_lib/` — `config`, `excuses`, `launchpad` (reads + writes),
  `facts`, `builds`, `buildlog`, `fetch`, `prep`, `actions`, `orchestrator`, `status`.
- `playbook/` — `rules.md`, `bug-already-linked.md`, `dependencies-only.md`,
  `ftbfs.md`, `nbs.md`, `autopkgtest.md`, `mir.md`.
- `skills/debug-build/SKILL.md` — standalone FTBFS investigation skill.
- `AGENTS.md` — orchestrator standing instructions.
- `reports/<pkg>/` — `facts.yaml`, `builds.yaml`, `report.md`, `action.yaml` (gitignored).
- `data/` — `update_excuses_full.yaml`, `package-team-mapping.json` (gitignored).
- `tests/` — fixture-driven; launchpadlib + executor stubbed (no real LP calls).

## Next steps — resume here

**Backlog (in rough priority):**
1. **`failed-to-upload`** — `sub-verdict: failed-to-upload`; no live example yet.
2. **Dropped architecture** — debdiff check + `ubuntu-archive` subscription.
3. **`pmtriage team` batching/parallelism.**
4. **Reduce cache_read token cost** — front-load context in initial prompt.
5. **LLM build-log sub-agent** — fallback on `diagnosis.label == unknown`.

## Notes / gotchas

- Full excuses file is xz-compressed on the server (despite `.yaml` extension); always
  decompress with `lzma` before parsing.
- The full file has `{generated-date, sources: [{source, excuses, policy_info, ...}]}`
  with no `data.dictitems` wrapper — entries ARE the payload.
- `entry_dictitems()` is now trivial (identity); kept for API consistency with `facts.py`.
- `debdiff` exits 1 when there are differences (normal — pipe to file or ignore exit code).
- `EDITOR=true quilt refresh` avoids opening a text editor non-interactively.
- `update-maintainer` must be run before `debuild -S`; otherwise `dpkg-source` rejects source.
- Upstream URL lives in `debian/copyright` DEP-5 `Source:` field, not `debian/control` `Vcs-Git`.
- `lpcli` at `~/.cargo/bin` is anonymous — fine for reads; LP writes use launchpadlib auth.
- bubblewrap workdir at `/tmp/pmtriage-debdiff/` left intact for PPA test upload.
