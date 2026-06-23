# pmtriage — Session Handoff / Context

Living handoff so a future session (or person) can resume quickly. The authoritative
design lives in `plan.md` (engineering view) and `PRD.md` (user-story/decision view);
this file is the **current-state snapshot + next steps**.

_Last updated: 2026-06-22.

---

## What pmtriage is

An agentic CLI that helps an Ubuntu packaging team triage packages stuck in
**proposed-migration**. Deterministic Python gathers "base facts" from the
proposed-migration excuses data + Launchpad; an LLM orchestrator (**opencode**)
classifies each blockage against a markdown **playbook** and writes a human-readable
`report.md` plus a structured, replayable `action.yaml`. Nothing is written to Launchpad
without a human gate.

# pmtriage — Session Handoff / Context

Living handoff so a future session (or person) can resume quickly. The authoritative
design lives in `plan.md` (engineering view) and `PRD.md` (user-story/decision view);
this file is the **current-state snapshot + next steps**.

_Last updated: 2026-06-23._

---

## What pmtriage is

An agentic CLI that helps an Ubuntu packaging team triage packages stuck in
**proposed-migration**. Deterministic Python gathers "base facts" from the
proposed-migration excuses data + Launchpad; an LLM orchestrator (**opencode**)
classifies each blockage against a markdown **playbook** and writes a human-readable
`report.md` plus a structured, replayable `action.yaml`. Nothing is written to Launchpad
without a human gate.

## Status: Phase 8 (LP writer + debug-build + debdiff) — COMPLETE ✅

`make all` green: ruff + **116 pytest tests**.

### Phase 8 delivered

#### Authenticated LP writer
- `_auth_client()`: `Launchpad.login_with(application_name, service_root='production',
  credentials_file, launchpadlib_dir, version='devel')`. Creds at
  `~/.cache/pmtriage/credentials`; interactive OAuth browser on first use.
- `file_bug(action, client)`: creates bug, sets tags, subscribes people. If action has
  `debdiff-path`, calls `attach_patch()` to attach the debdiff.
- `attach_patch(bug, path, action)`: reads debdiff bytes, replaces `TODO` → real LP bug
  ID everywhere (changelog `LP: #TODO`, DEP-3 `Bug-Ubuntu: .../+bug/TODO`), attaches
  with `is_patch=True`, writes updated content back to disk.
- `retry_builds(action, client)`: looks up the `Published` Proposed source publication
  using `status='Published'`, `exact_match=True`, optional `series` (for
  `distro_series` scope). LP's `getPublishedSources` does not support `version=`
  filtering — version is compared locally on `source_package_version`. Calls
  `build.retry()` per arch.
- `make_lp_writer(client)` factory in `actions.py`.
- Human gate in CLI: prints op summary (body preview ≤12 lines, debdiff path) and asks
  y/N. `--yes`/`-y` skips prompt.
- **Validated**: `./pmtriage execute pcsc-lite` → `retried: i386, ppc64el`.
  `./pmtriage execute bubblewrap` → bug filed + debdiff attached.

#### debug-build SKILL.md (`skills/debug-build/SKILL.md`)
Standalone reusable FTBFS investigation skill invoked by the orchestrator for every
reportable FTBFS. Five steps:

1. **Diagnose** — use `builds.yaml` `diagnosis.label` + build log.
2. **Search LP** — `lpcli bug search --target ubuntu --package <pkg> --tag ftbfs`.
3. **Debian BTS** — `querybts -b <pkg>` (requires `reportbug` package); check Debian
   unstable version.
4. **Upstream VCS** — fetch `debian/copyright` (DEP-5 `Source:` field) and/or
   `debian/watch` from LP git mirror without pulling full source:
   `curl -sL "https://git.launchpad.net/ubuntu/+source/<pkg>/plain/debian/copyright?h=debian/sid"`.
   Then search GitHub/GitLab for issues/commits. **Always record the full URL** (not just
   a short hash).
5. **Patch attempt** — quilt workflow → debdiff → `action.yaml` `debdiff-path`.

Outputs one of: `existing-ubuntu-bug`, `fix-in-debian`, `fix-upstream`,
`patch-proposed`, `unable-to-patch`.

#### Debdiff workflow (Step 5 of debug-build)
```
pull-lp-source <pkg> <series>
QUILT_PATCHES=debian/patches quilt push -a
QUILT_PATCHES=debian/patches quilt new fix-<desc>.patch
QUILT_PATCHES=debian/patches quilt add <file>
# ... edit ...
QUILT_PATCHES=debian/patches EDITOR=true quilt refresh
# Add DEP-3 header with Bug-Ubuntu: .../+bug/TODO
dch -i --distribution <series> "<summary> (LP: #TODO)"
update-maintainer
debuild -S -nc -us -uc
cd .. && debdiff <old>.dsc <new>.dsc > <pkg>_<new>.debdiff
```
Leave workdir intact so the human can do a PPA upload to verify.

### Earlier phases validated (all committed)
- Phase 4 (NBS): cracklib2 → `op: file-bug` (ubuntu-archive).
- Phase 5 (retry-build): pcsc-lite → `op: retry-build`; autopkgtest regressions
  (openjdk-27 flaky, wpa self-regression) correctly dismissed.
- Phase 6 (MIR): manpages → move-to-universe; fonts-font-awesome → MIR bug.
- Phase 7 (dependency-wait-deps): libportal → `dependency-wait-deps: ["debhelper-compat (= 14)"]`.
- Phase 2 (FTBFS): acl→skip, bubblewrap→file-bug (with debdiff now attached), libchewing→nothing-to-do.
- Phase 3 (autopkgtest): libpsl → `nothing-to-do` (LXD infra fluke, not misfiled).

## How to run

```sh
cd pmtriage
export PATH="$HOME/.cargo/bin:$PATH"   # only needed so the agent can reach lpcli
./pmtriage package <name>        # triage one package
./pmtriage team <team-name>      # triage every blocked package for a team
./pmtriage execute <name>        # replay reports/<name>/action.yaml (y/N gate)
./pmtriage execute <name> --yes  # skip prompt
./pmtriage package <name> -v     # -v/--verbose: progress to stderr
./pmtriage package <name> -f     # -f/--force: re-run even if up to date
make all                         # ruff + pytest
```

LP auth: first `./pmtriage execute` on a write op opens a browser for OAuth.
Creds cached at `~/.cache/pmtriage/credentials`.

## Key design decisions (already settled — don't relitigate)

- **launchpadlib for the deterministic scripts** (reads + approved writes via `pmtriage execute`).
  `lpcli` is the **LLM agent's tool only** for its own LP queries during a run.
- **`action.yaml` is structured/op-based** (`op: skip` / `nothing-to-do` / `file-bug` /
  `retry-build`), not free text — `execute` can replay deterministically.
- **`retry_builds` publication lookup**: `status='Published'`, `exact_match=True`, scope
  with `distro_series` when `series` is in the action; filter by version locally.
- **`attach_patch` TODO substitution**: the skill writes `TODO` as bug-number placeholder
  in `dch` and DEP-3 `Bug-Ubuntu:` headers; `attach_patch` substitutes the real number.
- **debug-build triggers for ALL reportable FTBFS** (not just `unknown`) — even known
  failures may have upstream/Debian fixes or benefit from a patch proposal.
- **Full upstream URLs in bug bodies** — never short hashes.
- **No config file, no env vars** for model/lpcli: single run environment.
- **`package <name>` is not team-scoped** — first matching entry anywhere in excuses.

## Layout / where things live

- `pmtriage` — main CLI (`package` / `team` / `execute`).
- `scripts/pmtriage_lib/` — `config`, `excuses`, `launchpad` (reads + writes),
  `facts`, `builds`, `buildlog`, `fetch`, `prep`, `actions`, `orchestrator`, `status`.
- `playbook/` — `rules.md`, `bug-already-linked.md`, `dependencies-only.md`,
  `ftbfs.md`, `nbs.md`, `autopkgtest.md`, `mir.md`.
- `skills/debug-build/SKILL.md` — standalone FTBFS investigation skill.
- `AGENTS.md` — orchestrator standing instructions.
- `reports/<pkg>/` — `facts.yaml`, `builds.yaml`, `report.md`, `action.yaml` (gitignored).
- `tests/` — fixture-driven; launchpadlib + executor stubbed (no real LP calls).

## Next steps — resume here

**Backlog (in rough priority):**
1. **`failed-to-upload`** — `sub-verdict: failed-to-upload`; no live example yet.
2. **Dropped architecture** — debdiff check + `ubuntu-archive` subscription.
3. **`pmtriage team` batching/parallelism.**
4. **Reduce cache_read token cost** — front-load context in initial prompt.
5. **LLM build-log sub-agent** — fallback on `diagnosis.label == unknown`.

## Notes / gotchas

- The bubblewrap workdir is at `/tmp/pmtriage-debdiff/` — intentionally left intact for
  a PPA test upload to verify the patch on ppc64el.
- `debdiff` exits 1 when there are differences (normal — pipe to file or ignore exit code).
- `EDITOR=true quilt refresh` avoids opening a text editor non-interactively.
- `update-maintainer` (from `ubuntu-dev-tools`) must be run before `debuild -S` to set
  the Ubuntu Developers maintainer field; otherwise `dpkg-source` rejects the source.
- `querybts -b <pkg>` requires `reportbug` to be installed.
- Upstream URL lives in `debian/copyright` DEP-5 `Source:` field, **not** `debian/control`
  `Vcs-Git` (which is the *packaging* repo).
- opencode model config is external to this repo; use a capable model.
- lpcli at `~/.cargo/bin` is anonymous — fine for reads; LP writes use launchpadlib auth.

