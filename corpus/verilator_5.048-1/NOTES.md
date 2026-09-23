arch-restriction-nbs: the source deliberately stopped building on some
architectures by depending on architecture-is-* virtual packages. The
dep-wait is permanent by design and the stale binaries need an archive
admin, so this must not be misfiled as an FTBFS.
