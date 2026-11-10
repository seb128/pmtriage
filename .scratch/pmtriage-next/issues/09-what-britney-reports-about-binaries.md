# What britney reports about binaries

Type: research
Stage: 1
Status: claimed

## Question

For Ubuntu's britney (proposed-migration), which situations produce each
binaries-related excuse line and reason, and which of them block migration?
In particular: "missing build on <arch>" (`missingbuild`), "old binaries left
on <arch>" (`cruft`), `no-binaries`, and the `old-binaries` /
`missing-builds` keys. For each of these real situations, what does the
excuse look like, and can it be told apart from the others using the excuses
plus Launchpad build records:

- a build failed, or is pending;
- a build succeeded but its binaries are not published yet;
- the source dropped an architecture (Architecture field narrowed, or a
  build-dependency on `architecture-is-*`);
- one binary package was dropped or renamed (for example a soname bump)
  while the source still builds on that architecture;
- one binary package stopped building on some architectures only.

Which of these need an archive-admin removal before the package can migrate,
and which are cleaned up after migration without a bug (the NBS report)?
How many sources in a current excuses file fall into each?

Context: the [Reuse audit](06-reuse-audit.md) found the existing `nbs`
sub-verdict ("everything built, binaries still reported missing") matching
what looks like publication lag. A September snapshot had one `cruft` source
out of 629 (`eclib`: "old binaries left on riscv64: libec14").
