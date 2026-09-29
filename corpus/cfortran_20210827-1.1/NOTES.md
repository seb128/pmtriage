cfortran 20210827-1.1 — the Debian FTBFS report that was missed (2026-09-26).

GCC 15 / C23 FTBFS: cfortran.h declares Fortran routines with empty () and calls them with arguments. The debug-build agent searched the Debian BTS with 'querybts -b cfortran', a *binary* query, and reported 'no Debian BTS report exists' — while #1114078 (serious, ftbfs: the exact error) and #1119857 (autopkgtest, same cause) are filed against src:cfortran. The bug was filed on Launchpad as LP: #2168914 without the Debian reference.

Fix: prep records debian-bugs (open bugs of src:<pkg> from pkgreport.cgi) and the skills read it; any manual query must be by source.
