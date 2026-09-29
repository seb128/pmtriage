---
name: debug-build
description: >
  Given a failing Ubuntu source package build (FTBFS), diagnose the root cause,
  search Ubuntu/Debian/upstream for existing reports and pending fixes.
  Invoke this for every reportable FTBFS — not just unknown diagnoses — so the
  bug body is always enriched with upstream/Debian references and any available fix.
  Note: Patch generation through the LLM is currently DISABLED.
---

# Skill: debug-build

## Purpose

For a Ubuntu package stuck in proposed-migration with a **reportable FTBFS**,
always run the full investigation pipeline:

1. **Diagnose** — establish *exactly* what failed and why (deepen the matcher's
   result or classify from scratch when `unknown`).
2. **Investigate** — check Ubuntu LP, Debian BTS, and the upstream project for
   an existing bug report and/or a committed/pending fix.
3. **Attempt fix** — [DISABLED] Patch generation is currently disabled. Do not attempt to build the package or generate a debdiff.

Steps 2 and 3 run for **every** reportable FTBFS regardless of whether the
matcher already identified the failure type. Even a well-diagnosed
`compiler-error` may already be fixed in Debian unstable or upstream HEAD —
that context belongs in the bug body and may change the recommended action
entirely (file a merge request instead of a standalone FTBFS bug).

The skill is deliberately self-contained: it operates in its own clean context
window and returns a short, structured verdict to the calling orchestrator.

---

## Inputs (provided by the calling orchestrator)

The calling context must supply:

```yaml
package:           <source package name, e.g. "bubblewrap">
candidate-version: <failing version, e.g. "0.11.2-2">
series:            <Ubuntu devel series, e.g. "stonking">
buildlog-urls:     {ppc64el: "https://…"}   # regressing arches only
diagnosis:                                   # from builds.yaml classification.diagnosis
  label:      <string or "unknown">
  confidence: <float>
  evidence:   <string or null>
regressions: [ppc64el, …]
```

If `buildlog-urls` is empty (no-build-logs case), stop immediately — this is
an infra problem handled by `op: retry-build`, not a code failure.

---

## Process

### Step 1 — Diagnose the failure

**If `diagnosis.label` is already known** (confidence ≥ 0.6): use it as the
starting point. Fetch just the tail of the build log to confirm the specific
error line(s) and understand the precise root cause:

```bash
curl -sL "<buildlog-url>" | zcat | tail -300
```

**If `diagnosis.label` is `unknown`** (or confidence < 0.6): fetch and analyse
the build log as above. Look for the *root* failure, not apt cascade noise:
- Search backwards from `dpkg-buildpackage: error` or `E: Build failure`
- Identify the earliest error: compiler error, test failure, missing symbol,
  configure failure, `dpkg-gensymbols` mismatch, etc.

In both cases, produce a **one-line plain-English root-cause description** —
e.g. *"GCC -Werror=format-overflow rejects a potentially-null %s argument on
ppc64el (bubblewrap.c:1117)"*. This goes into the bug body.

Confirm whether the failure is **arch-specific** or **all-arch**.

---

### Step 2 — Search Ubuntu Launchpad for an existing report

```bash
lpcli bug search --target ubuntu --package <package> --keyword "ftbfs"
lpcli bug search --target ubuntu --package <package> --keyword "fails to build"
```

Also search without keywords to catch bugs that describe the same root cause
without using "ftbfs":

```bash
lpcli bug search --target ubuntu --package <package> --status "New,Confirmed,Triaged,In Progress"
```

If a report exists that covers the **same root cause** in the **same or newer
series**, record its bug ID — the orchestrator will use it for `op: skip`. Do
not return false positives (a bug for an unrelated version or a closed/won't-fix
report is not a match).

---

### Step 3 — Check Debian for an existing report or newer version

#### 3a — Debian BTS

Prep has already listed the open bugs filed against the **source** package
in `facts.yaml` `debian-bugs.open` (number, url, title, severity, tags). Read
that first: FTBFS and autopkgtest reports are filed against `src:<package>`,
which a binary query misses entirely (`querybts -b cfortran` did not show
#1114078, the exact FTBFS). Match titles against the root cause from Step 1
— the error message, the failing file, "FTBFS", `ftbfs` tag, severity
`serious`.

If `debian-bugs` is absent or `lookup-ok: false`, query it yourself **by
source**: `querybts -s <package>`, or
`https://bugs.debian.org/cgi-bin/pkgreport.cgi?src=<package>`. Never `-b`.

A matching Debian bug belongs in the Ubuntu bug body as a full URL
(`https://bugs.debian.org/<n>`), and in the verdict.

#### 3b — Debian version

```bash
rmadison -s unstable,experimental <package>
```

If Debian `unstable` (or `experimental`) has a **newer version** than the
Ubuntu candidate:

1. Fetch the Debian changelog to check if the root cause is mentioned:
   ```bash
   curl -sL "https://packages.debian.org/changelogs/pool/main/<p>/<package>/<package>_<debian-ver>/changelog" \
     | head -60
   ```
   (For `lib*` packages, `<p>` is `lib` + first char after `lib`, e.g.
   `libportal` → `libp`. For others it is the first character of the package
   name.)

2. If the changelog mentions the fix, record: `fix-found: debian-newer-version`,
   version, and the relevant changelog entry. The orchestrator will propose a
   merge/sync.

---

### Step 4 — Check upstream for a pending fix

#### 4a — Find the upstream URL

Fetch `debian/watch` and `debian/copyright` directly from the Launchpad source
mirror — no need to download the full source:

```bash
curl -sL "https://git.launchpad.net/ubuntu/+source/<package>/plain/debian/watch?h=debian/sid"
curl -sL "https://git.launchpad.net/ubuntu/+source/<package>/plain/debian/copyright?h=debian/sid"
```

- **`debian/watch`**: the `url` or `opts` line usually reveals the upstream
  tarball host (GitHub releases, PyPI, GNOME ftp, etc.).
- **`debian/copyright`** (DEP-5 format): the `Source:` field at the top of the
  file is the canonical upstream URL (typically a GitHub/GitLab project page).

If neither file is informative, use a web search for `"<package>" site:github.com`
or `site:gitlab.com` to locate the upstream repository.

#### 4b — Search upstream for reports and commits

**GitHub / GitLab:**

```bash
# Recent commits — look for the error keyword or "fix build":
curl -sL "https://api.github.com/repos/<owner>/<repo>/commits?per_page=20" \
  | python3 -c "import sys,json; [print(c['sha'][:8], c['commit']['message'].splitlines()[0]) for c in json.load(sys.stdin)]"

# Open issues/PRs (may contain a fix or discussion):
curl -sL "https://api.github.com/repos/<owner>/<repo>/issues?state=open&per_page=30"
```

If a relevant commit or PR is found, record: `fix-found: upstream-commit` /
`fix-found: upstream-pr`, **full URL** (not just a short hash), and a one-line description.

Look for commits or open PRs/issues that:
- Fix the same compiler/test/API error you identified in Step 1, **or**
- Upgrade the code to be compatible with the dependency version present in the
  Ubuntu devel series.

If a fix commit exists, record: `fix-found: upstream-commit`, **full URL**, and a
one-line description. Always use the complete URL so bug readers can navigate
directly (e.g. `https://github.com/owner/repo/commit/abc123fullhash`).

---

### Step 5 — Attempt a patch (DISABLED)

**NOTE: Do NOT attempt to build the package locally or produce a patch.** 
This codepath is disabled because building packages takes too long and requires a sandboxed container.

If Steps 2–4 found **no existing report and no upstream fix**, simply return `unable-to-patch` with your root-cause diagnosis.

<!--
THE FOLLOWING IS THE DISABLED PATCH GENERATION PIPELINE (KEPT FOR REFERENCE)

### Step 5 — Attempt a patch (best-effort)

Only attempt this when:
- Steps 2–4 found **no existing report and no upstream fix**, **and**
- The root cause is a **well-understood, local change** (deprecated API,
  renamed symbol, removed header, version-gated `#ifdef`, simple build-system
  tweak). Do **not** attempt if the failure requires deep algorithmic
  understanding.

#### 5a — Pull the source

```bash
pull-lp-source <package> <series>
cd <package>-<version>
```

#### 5b — Create the patch via quilt

Use `quilt new` so the patch file gets proper context and can be verified:

```bash
QUILT_PATCHES=debian/patches quilt push -a          # apply existing patches
QUILT_PATCHES=debian/patches quilt new fix-<short-description>.patch
QUILT_PATCHES=debian/patches quilt add <file-to-edit>
# ... make the minimal edit to <file-to-edit> ...
QUILT_PATCHES=debian/patches EDITOR=true quilt refresh   # generate the diff
```

Add a DEP-3 header to the patch file (prepend before the `Index:` line).
Use `TODO` as the LP bug-number placeholder — the executor substitutes the
real number automatically when attaching:

```
Description: <one-line summary>
 <longer description if needed>
Author: <name> <email>
Forwarded: not-needed   # or upstream URL if being sent upstream
Bug-Ubuntu: https://bugs.launchpad.net/ubuntu/+source/<pkg>/+bug/TODO
```

Add `fix-<short-description>.patch` to `debian/patches/series`.

#### 5c — Bump the changelog and update Maintainer

Use `TODO` as the LP bug-number placeholder here too:

```bash
DEBEMAIL="<email>" DEBFULLNAME="<name>" \
  dch -i --distribution <series> "<summary> (LP: #TODO)"
update-maintainer   # sets Ubuntu Developers as Maintainer for the Ubuntu delta
```

The executor replaces every occurrence of `TODO` in the debdiff with the real
LP bug number before attaching it, and writes the result back to disk.

#### 5d — Build the source package

```bash
debuild -S -nc -us -uc
```

`-nc` skips `debian/rules clean` (preserves quilt state). `-us -uc` skips
signing. If this fails with a `dpkg-source` error about vendor changes, check
that `update-maintainer` was run.

#### 5e — Generate the debdiff

```bash
cd ..   # parent dir containing both .dsc files
debdiff <pkg>_<old-version>.dsc <pkg>_<new-version>.dsc > <pkg>_<new-version>.debdiff
```

`debdiff` exits 1 when there are differences (normal). Keep the `.debdiff`
file — it will be attached to the LP bug as a patch attachment by the executor.
-->

---

## Output

Write your structured verdict to **`reports/<pkg>/debug_build.yaml`** (the path
is provided in the invocation prompt). One of:

```yaml
verdict: existing-ubuntu-bug
bug-id: <LP bug number>
reason: "LP#<id> already covers this FTBFS"
```

```yaml
verdict: fix-in-debian
debian-version: <ver>
changelog-entry: "<relevant line(s)>"
action: "Merge/sync from Debian <version> to pick up the fix"
```

```yaml
verdict: fix-upstream
upstream-url: <full commit or PR URL, e.g. https://github.com/owner/repo/commit/abc123…>
description: "<one-line description of the fix>"
action: "Cherry-pick <commit> into the Ubuntu packaging"
```

```yaml
verdict: patch-proposed
debdiff-path: <absolute path to .debdiff file produced by Step 5e>
new-version: <e.g. 0.11.2-2ubuntu1>
patch-model: <your model name, e.g. claude-opus-4.8>
tested: false   # or true if a local build was run
confidence: <low|medium|high>
notes: "<anything the reviewer should know>"
```

```yaml
verdict: unable-to-patch
root-cause: "<one-line description>"
reason: "<why automated fix is not feasible>"
action: "File a bug with the diagnosis; human investigation needed"
```

---

## Scope and limitations

- This skill performs **read-only** investigation and **propose-only** patching.
  It never uploads to Launchpad, never pushes commits.
- Patch generation is best-effort. If the failure is in a large algorithmic
  change, an API migration across many files, or requires domain expertise
  (kernel, crypto, …), declare `unable-to-patch` and explain why.
- When in doubt between two verdicts, choose the more conservative one and
  explain in `notes`.
