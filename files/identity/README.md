# Chadwick and Retrosheet source snapshots

The APBA card preview uses Baseball-Reference major-league IDs as the NABL
external identity anchor. Chadwick provides the stable person UUID, provider
crosswalk and name variants. Retrosheet supplies dated regular-season club and
position appearances. The tracked `sources.json` pins the releases, checksums
and expected season coverage established during the source audit.

Place these original ZIP files in this directory. They are ignored by Git.

- `register.zip` — [Chadwick register, December 2, 2026 commit](https://codeload.github.com/chadwickbureau/register/zip/836c6e8ad3904d175a6efa858eccc54a59bb8b53).
- `2022csvs.zip` — [Retrosheet 2022](https://www.retrosheet.org/downloads/2022/2022csvs.zip).
- `2025csvs.zip` — [Retrosheet 2025](https://www.retrosheet.org/downloads/2025/2025csvs.zip).
- `2026csvs.zip` — [Retrosheet 2026](https://www.retrosheet.org/downloads/2026/2026csvs.zip).

Retrosheet archives are from the December 11, 2026 release. Verify the ZIP
checksums against the manifest when provisioning another machine. If a source
has since been revised, review its provenance, schema and season coverage
before changing the manifest. The loader verifies hashes and coverage on every
preview. Missing or incompatible pinned files yield a preview error. For other
historical seasons, the existing Lahman snapshot remains available. Requests
after the latest complete season remain review-only.

The preview requires a unique person/Retrosheet/BBRef crosswalk, a matching
name and the last actual regular-season club. Contradictory team evidence,
same-day multiple final clubs, conflicting NABL identities or tied positions
for potential new players require review. MLBAM and FanGraphs IDs are shown
when unique in the register. Career years come from the register; the position
rule uses unique games in the latest observed MLB season, including P and DH.
The original APBA text and the external source version are displayed during
review. The manifest also records five documented, pending 2026 APBA name
variants. These show suggested BBRef identities and evidence links while remaining
review-only until a commissioner explicitly approves the alias. Existing NABL
IDs, names and stored cards are preserved. The separate
metadata screen continues to use Lahman pending a multi-year appearance and
position-rule review.

The information used here was obtained free of charge from and is copyrighted
by Retrosheet. Interested parties may contact Retrosheet at "www.retrosheet.org".

Chadwick Baseball Bureau Persons Register, public extract, available under the
[Open Data Commons Attribution License](https://opendatacommons.org/licenses/by/1-0/).
