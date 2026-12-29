# Lahman source snapshots

The identity services use the SABR Lahman 1871–2025 release, published January 2,
2026, with CSV byte-order marks revised February 18. Source:
https://sabr.org/lahman-database/. The six unchanged CSVs were downloaded from
https://github.com/b-0303/lahman-2025-data (public mirror) on December 26, 2026.

Download the official comma-delimited archive and extract People, Batting,
Pitching, Fielding, Appearances and Teams into this directory's `2025/` folder.
The downloaded snapshot is ignored because it is a large external source.
Verify the mirror snapshot with `sha256sum -c files/lahman/2025.sha256` from
the repository root. Consult the source documentation and licensing terms.
Existing legacy lowercase extracts are retained for scripts that still use them.

The source covers completed seasons through 2025. The APBA preview uses
[Chadwick and Retrosheet](../identity/README.md) for the pinned 2022, 2025 and
2026 seasons; Lahman supports other historical seasons and the metadata preview. Appearances lists clubs, and the ordered batting,
pitching and fielding stints must agree with that club set and each other.
Current position proposals use individual-position games in the most recent
MLB season, including designated hitter and pitcher; ties require review.
