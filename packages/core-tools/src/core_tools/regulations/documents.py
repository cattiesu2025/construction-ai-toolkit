"""Documents that may be loaded into the regulation corpus, with licence and attribution.

`redistributable` decides where `import-regulations parse` writes the clauses:
  yes  data/regulations/<doc_id>.csv  (committed with attribution)
  no   data/raw/<doc_id>.csv          (git-ignored: built and used locally only)

WHS Regulations 2011 (Cth): Federal Register of Legislation content is CC BY 4.0;
split into clauses it is changed content, attributed "Based on content from ...".
It is the model regulation the states' WHS regulations mirror (NSW, Qld, WA, SA,
Tas, ACT, NT); Victoria has its own OHS regulations.

NCC 2022 Volume One: the publication's own licence notice is CC BY-ND 4.0 (no
derivatives may be shared), and the PDF download requires a request to the
ABCB, so it is listed for local use only.
"""
from __future__ import annotations

from datetime import date

WHS_DOWNLOADED = date(2026, 12, 14)

DOCUMENTS: dict[str, dict[str, str]] = {
    "WHSR2011": {
        "doc_id": "WHSR2011",
        "title": "Work Health and Safety Regulations 2011 (Cth)",
        "short_name": "WHS Regs 2011",
        "source": "WHS",
        "edition": "Compilation No. 29, in force from 1 December 2026 (F2026C01261)",
        "jurisdiction": "AU-Cth",
        "licence": "CC BY 4.0",
        "attribution": (f"Based on content from the Federal Register of Legislation at "
                        f"{WHS_DOWNLOADED:%-d %B %Y}. For the latest information on Australian "
                        "Government law please go to https://www.legislation.gov.au"),
        "source_url": "https://www.legislation.gov.au/F2011L02664/latest/text",
    },
    "NCC2022-V1": {
        "doc_id": "NCC2022-V1",
        "title": "National Construction Code 2022 Volume One - Building Code of Australia "
                 "(Class 2 to 9 buildings)",
        "short_name": "NCC 2022 Vol One",
        "source": "NCC",
        "edition": "NCC 2022",
        "jurisdiction": "AU",
        "licence": "CC BY-ND 4.0",
        "attribution": ("© Commonwealth of Australia and the States and Territories of Australia 2022, "
                        "published by the Australian Building Codes Board, CC BY-ND 4.0."),
        "source_url": "https://ncc.abcb.gov.au/",
    },
}

# Not stored in the database table (no column): where parsed clauses may live.
REDISTRIBUTABLE: dict[str, bool] = {"WHSR2011": True, "NCC2022-V1": False}

# Chapters / schedules of each legislation document that are in scope for building sites.
# WHS Regs: out of scope are Ch 9 major hazard facilities, Ch 10 mines, Ch 12 transitional,
# and the fee / chemical classification / MHF schedules.
INCLUDE: dict[str, set[str]] = {
    "WHSR2011": {"1", "2", "3", "4", "5", "6", "7", "8", "8A", "11", "S3", "S4", "S10", "S14"},
}

SOURCES = frozenset(d["source"] for d in DOCUMENTS.values())


def doc_ids_for_source(source: str | None) -> list[str] | None:
    """Document ids for a source filter ('WHS', 'NCC'); None = every document."""
    if source is None:
        return None
    wanted = source.strip().upper()
    if wanted not in SOURCES:
        raise ValueError(f"unknown source {source!r}; expected one of {sorted(SOURCES)}")
    return [d for d, meta in DOCUMENTS.items() if meta["source"] == wanted]
