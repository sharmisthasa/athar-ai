"""Check every quotation in heritage_sources.json against the page it came from.

heritage_sources.json is the only place the archive's text lives. Each source
holds passages copied word for word from a published page, and each site record
quotes from those passages. Run this after editing that file, or now and then to
see whether a publisher has changed a page:

    python heritage_archive_pipeline.py

Nothing is written; mismatches are printed for you to review.
"""

from __future__ import annotations

import json
import re
import sys
from html.parser import HTMLParser
from io import BytesIO
from pathlib import Path

import requests
from pypdf import PdfReader

SOURCES_FILE = Path(__file__).parent / "heritage_sources.json"
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; heritage-reader/1.0)"}


class _TextOnly(HTMLParser):
    """Collect a page's visible text, leaving out scripts and styles."""

    def __init__(self):
        super().__init__()
        self.parts = []
        self._skipping = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self._skipping += 1
        elif tag in ("p", "div", "li", "br", "h1", "h2", "h3", "h4", "td"):
            self.parts.append(" ")

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self._skipping = max(0, self._skipping - 1)

    def handle_data(self, data):
        if not self._skipping:
            self.parts.append(data)


def _squash(text: str) -> str:
    return re.sub(r"\s+", "", text)


def page_text(url: str) -> str:
    response = requests.get(url, headers=HEADERS, timeout=45)
    response.raise_for_status()
    if url.lower().endswith(".pdf"):
        return _squash("".join(p.extract_text() for p in PdfReader(BytesIO(response.content)).pages))
    parser = _TextOnly()
    parser.feed(response.text)
    return _squash("".join(parser.parts))


def main() -> int:
    library = json.loads(SOURCES_FILE.read_text(encoding="utf-8"))
    sources = library["sources"]
    problems = 0

    print("Records: every quotation must come from a stored passage")
    records = {
        **library["sites"],
        "timeline": {"quotes": library["timeline"]},
        "glossary": {"quotes": library["glossary"]},
        "gallery": {"quotes": library["gallery"] + library["then_now"]},
        "materials": {"quotes": [m["origin"] for m in library["materials"].values() if m["origin"]]},
        "drives": {
            "quotes": [
                quote
                for drive in library["drives"]
                for stop in drive["stops"]
                for quote in (stop, stop["look"])
            ]
        },
    }
    for site_id, site in records.items():
        quotes = site.get("quotes") or [
            site["lede"],
            *site["facts"],
            *[q for section in site["sections"] for q in section["quotes"]],
            *site["closer"]["spots"],
            *site["materials"],
            *site.get("cooling", []),
        ]
        for quote in quotes:
            if not any(quote["text"] in p for p in sources[quote["source"]]["passages"]):
                problems += 1
                print(f"  ! {site_id}: not in {quote['source']}: {quote['text'][:70]}")

    print("Sources: every passage must still be on its page")
    for key, source in sources.items():
        try:
            text = page_text(source["url"])
        except requests.RequestException as error:
            problems += 1
            print(f"  ? {key}: could not open the page ({type(error).__name__})")
            continue
        missing = [p for p in source["passages"] if _squash(p) not in text]
        problems += len(missing)
        print(f"  {key}: {len(source['passages']) - len(missing)} of {len(source['passages'])} found")
        for passage in missing:
            print(f"    ! {passage[:90]}")

    print("\nAll quotations match." if not problems else f"\n{problems} to review.")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
