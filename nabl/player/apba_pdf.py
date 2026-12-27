"""Extract the annual 900-card APBA base-set list from its printed table."""

import re
from dataclasses import dataclass
from io import BytesIO

from pypdf import PdfReader, PdfWriter
from pypdf.errors import PyPdfError

# The APBA document lists National League teams first, then American League
# teams. City-only headings are ambiguous without that league context.
NATIONAL_LEAGUE = {
    "ARIZONA": "Arizona",
    "ATLANTA": "Atlanta",
    "CHICAGO": "ChiCubs",
    "CINCINNATI": "Cincinnati",
    "COLORADO": "Colorado",
    "LOS ANGELES": "LosAngeles",
    "MIAMI": "Miami",
    "MILWAUKEE": "Milwaukee",
    "NEW YORK": "NYMets",
    "PHILADELPHIA": "Philadelphia",
    "PITTSBURGH": "Pittsburgh",
    "ST. LOUIS": "StLouis",
    "SAN DIEGO": "SanDiego",
    "SAN FRANCISCO": "SanFrancisco",
    "WASHINGTON": "Washington",
}
AMERICAN_LEAGUE = {
    "BALTIMORE": "Baltimore",
    "BOSTON": "Boston",
    "CHICAGO": "ChiSox",
    "CLEVELAND": "Cleveland",
    "DETROIT": "Detroit",
    "HOUSTON": "Houston",
    "KANSAS CITY": "KansasCity",
    "LOS ANGELES": "LAAngels",
    "MINNESOTA": "Minnesota",
    "NEW YORK": "NYYankees",
    "ATHLETICS": "Athletics",
    "SEATTLE": "Seattle",
    "TAMPA BAY": "TampaBay",
    "TEXAS": "Texas",
    "TORONTO": "Toronto",
}
TITLE = re.compile(
    r"APBA Pro Baseball (\d{4}) Season Carded Player List for 900-card Base Set"
    r"(?:\s+Revised\s+(\d{1,2}/\d{1,2}/\d{4}))?"
)


@dataclass(frozen=True)
class CardList:
    year: int
    revision: str | None
    observations: list[tuple[int, str, str]]


def extract_card_list(content):
    """Validate the complete document and return numbered team/name observations.

    Fail closed on a changed layout, missing page or ambiguous team grouping;
    the extracted names retain the spelling and punctuation printed by APBA.
    """
    try:
        reader = PdfReader(BytesIO(content))
        if reader.is_encrypted or len(reader.pages) != 5:
            raise ValueError("Expected an unencrypted five-page APBA base-set PDF.")
        writer = PdfWriter(clone_from=reader)
        pages = []
        for page in writer.pages:
            page.transfer_rotation_to_content()
            pages.append(page.extract_text(extraction_mode="layout"))
    except (PyPdfError, OSError, RecursionError) as error:
        raise ValueError("Unable to read the APBA PDF.") from error
    return parse_card_table(pages)


def parse_card_table(pages):
    """Parse layout-preserving page text and validate the published table shape."""
    if len(pages) != 5:
        raise ValueError("Expected five APBA card-list pages.")
    observations = []
    seen_teams = set()
    document_title = None
    for page_number, page in enumerate(pages, 1):
        lines = [line.strip() for line in page.splitlines() if line.strip()]
        if len(lines) != 33 or lines[-1] != f"Page {page_number} of 5":
            raise ValueError(
                f"Page {page_number}: unexpected table layout or page numbering."
            )
        title = TITLE.fullmatch(lines[0])
        if title is None or (document_title and title.groups() != document_title):
            raise ValueError(f"Page {page_number}: inconsistent APBA card-list title.")
        document_title = title.groups()
        headers = re.split(r" {2,}", lines[1])
        if len(headers) != 6:
            raise ValueError(f"Page {page_number}: expected six team columns.")
        teams = []
        for column, header in enumerate(headers):
            league = (
                NATIONAL_LEAGUE
                if (page_number - 1) * 6 + column < 15
                else AMERICAN_LEAGUE
            )
            team = league.get(header)
            if team is None or team in seen_teams:
                raise ValueError(
                    f"Page {page_number}: unexpected or repeated team {header}."
                )
            seen_teams.add(team)
            teams.append(team)
        for row_number, line in enumerate(lines[2:-1], 1):
            names = re.split(r" {2,}", line)
            if len(names) != 6 or any(not name or len(name) > 64 for name in names):
                raise ValueError(
                    f"Page {page_number}, player row {row_number}: expected six names."
                )
            for team, name in zip(teams, names, strict=True):
                observations.append((len(observations) + 1, team, name))
    return CardList(int(document_title[0]), document_title[1], observations)
