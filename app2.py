import base64
import datetime
import hashlib
import html
import json
import math
import random
import re
import shutil
import time
from pathlib import Path
from urllib.parse import urlencode
import streamlit as st

import accounts

# Interactive map support (folium + streamlit-folium)
try:
    import folium
    from streamlit_folium import st_folium

    _map_library_available = True
    _map_error = None
except ImportError as _exc:
    folium = None
    st_folium = None
    _map_library_available = False
    _map_error = str(_exc)

# ==============================================================================
# 1. INTEGRATION WITH YOUR LOCAL RAG PIPELINE (rag.py)
# ==============================================================================
try:
    from rag import answer_with_sources as _rag_answer
    from rag import get_groq_client as _get_groq_client

    _rag_import_error = None
    _vision_available = True
except ImportError as e:
    _rag_answer = None
    _get_groq_client = None
    _rag_import_error = str(e)
    _vision_available = False

# Groq vision model used for photo-based archive search (multimodal).
# Qwen 3.8 27B answers directly (no long thinking pass), keeping the free-tier
# output-token budget intact.
VISION_MODEL = "qwen/qwen3.8-27b"
MAX_PHOTO_BYTES = 15 * 1024 * 1024


def query_rag_safe(query: str, site_id: str = None, history: list = None):
    """Ask the archive, turning any failure into a message the visitor can use."""
    if _rag_answer is None:
        return (
            f"Archive pipeline not connected. Importing rag.py failed with: "
            f"{_rag_import_error}",
            [],
        )
    try:
        return _rag_answer(query, site_id=site_id, history=history)
    except Exception as e:
        print(f"Could not answer {query!r}: {type(e).__name__}: {e}")
        if type(e).__name__ == "RateLimitError":
            return (
                "I've answered as many questions as I can for now. The limit frees up "
                "gradually, so please try again in a little while.",
                [],
            )
        if type(e).__name__ in ("APIConnectionError", "APITimeoutError"):
            return "I couldn't reach the archive just now. Please ask again in a moment.", []
        return (
            "Something went wrong while I was answering that. Please ask again, "
            "and if it keeps happening, restart the site.",
            [],
        )


# ==============================================================================
# 1b. PHOTO SEARCH (vision) — identify which heritage site a photo shows
# ==============================================================================
VISION_PROMPT = """You are a heritage photo archivist for Dubai's Athar archive.
The archive holds records for these sites:
{site_list}

Look at the photo. Decide which ONE site from the list it most likely shows.
Reply with ONLY the exact site name verbatim — no punctuation, no explanation.
If the photo does not clearly match any site in the list, reply with exactly: none"""


def identify_site_from_image(file_bytes: bytes, mime: str = "image/jpeg"):
    """Return (site, error) where site is a matched SITES record or None."""
    if not _vision_available or _get_groq_client is None:
        return (
            None,
            "Photo search is unavailable because the RAG pipeline isn't connected.",
        )
    if len(file_bytes) > MAX_PHOTO_BYTES:
        return None, "That photo is too large — please upload one under 15 MB."

    try:
        site_list = "\n".join(f"- {s['name']}, {s['district']}" for s in SITES)
        client = _get_groq_client()
        completion = client.chat.completions.create(
            model=VISION_MODEL,
            max_tokens=60,
            messages=[
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": VISION_PROMPT.format(site_list=site_list)},
                        {
                            "type": "image_url",
                            "image_url": {
                                "url": f"data:{mime};base64,"
                                + base64.b64encode(file_bytes).decode("ascii")
                            },
                        },
                    ],
                }
            ],
        )
        reply = (completion.choices[0].message.content or "").strip().strip('".')
        reply_lower = reply.lower()
        for site in SITES:
            name_lower = site["name"].lower()
            if name_lower in reply_lower or reply_lower in name_lower:
                return site, None
        return None, None
    except Exception as e:
        return None, f"Sorry, I couldn't analyse that photo: {e}"


# ==============================================================================
# 2. LOCAL 10-BUILDING DATASET LOADER
# ==============================================================================
DATA_FILE = Path(__file__).parent / "dubai_buildings_full.json"

# Everything written about the sites is quoted from this file, which holds passages
# copied word for word from official and published pages, each with its link.
# heritage_archive_pipeline.py checks the quotations against those pages.
LIBRARY = json.loads(
    (Path(__file__).parent / "heritage_sources.json").read_text(encoding="utf-8")
)
SOURCES = LIBRARY["sources"]

# The tabs along the top, as {name in the address bar: label}.
TABS = {
    "map": "Map",
    "drives": "Drives",
    "gallery": "Gallery",
    "timeline": "Timeline",
    "glossary": "Glossary",
    "visit": "Visit",
    "ask": "Ask",
    "sources": "Sources",
}


def slugify(name):
    return "".join(c if c.isalnum() else "-" for c in name.lower()).strip("-")


@st.cache_data
def load_heritage_sites_from_json():
    """Loads dubai_buildings_full.json into the shape the views consume."""
    if not DATA_FILE.exists():
        st.error(f"Dataset not found at {DATA_FILE}.")
        return []

    with open(DATA_FILE, "r", encoding="utf-8") as f:
        raw_data = json.load(f)

    cleaned_sites = []
    for site in raw_data:
        name = site["site_name"]
        images = site.get("images") or []
        gallery = [
            {
                "image_url": img["image_url"],
                "title": img.get("title", ""),
                "file_page_url": img.get("file_page_url", ""),
                "artist": img.get("artist", "Wikimedia Commons"),
            }
            for img in images[:3]
            if img.get("image_url")
        ]

        cleaned_sites.append(
            {
                # district, arabicName, date, lede, facts, sections and position
                **LIBRARY["sites"][slugify(name)],
                "id": slugify(name),
                "no": f"{len(cleaned_sites) + 1:02d}",
                "name": name,
                "lat": site.get("lat"),
                "lon": site.get("lon"),
                "image": images[0]["image_url"] if images else None,
                "gallery": gallery,
            }
        )

    return cleaned_sites


SITES = load_heritage_sites_from_json()


def get_site_by_id(site_id):
    for s in SITES:
        if str(s["id"]) == str(site_id):
            return s
    return None


# ==============================================================================
# 3. PAGE CONFIG & STYLING
# ==============================================================================
st.set_page_config(
    page_title="Athar, Digital Archive of Dubai",
    page_icon="🕌",
    layout="wide",
)

st.markdown(
    """
<style>
    @import url('https://fonts.googleapis.com/css2?family=Amiri&family=IBM+Plex+Mono:wght@400;500&family=IBM+Plex+Sans:wght@400;500&family=Spectral:ital,wght@0,300;0,400;0,500;1,400&display=swap');

    /* ------------------------------------------------------------------
       PALETTE: lime plaster (page), coral stone (rules and fills),
       teak (accent), slate (survey stamps, echoing the map's water)
    ------------------------------------------------------------------ */
    :root {
        --plaster: #F4F0E8;
        --coral: #E7DFD1;
        --rule: #CDC2B0;
        --ink: #29241F;
        --ink-soft: #675D52;
        --teak: #74482A;
        --slate: #48565E;
        --serif: 'Spectral', Georgia, serif;
        --sans: 'IBM Plex Sans', 'Helvetica Neue', sans-serif;
        --mono: 'IBM Plex Mono', Menlo, monospace;
        --arabic: 'Amiri', 'Geeza Pro', serif;
        --pane: max(34rem, calc(100vh - 10rem));
    }
    .stApp { background: var(--plaster); color: var(--ink); }
    .stApp [data-testid="stMarkdownContainer"] { font-family: var(--serif); margin-bottom: 0; }
    .stApp [data-testid="stHeaderActionElements"] { display: none; }
    .stApp [data-testid="stMarkdownContainer"] h1,
    .stApp [data-testid="stMarkdownContainer"] h2,
    .stApp [data-testid="stMarkdownContainer"] h3 {
        font-family: var(--serif);
        font-weight: 400;
        letter-spacing: -0.01em;
        color: var(--ink);
        padding: 0;
        text-wrap: balance;
    }
    header, footer { visibility: hidden; }
    .stApp .block-container {
        padding: 1.75rem 4.5rem 3rem;
        max-width: 1680px;
    }
    .stApp a { color: var(--teak); text-underline-offset: 0.2em; text-decoration-thickness: 1px; }

    /* Buttons: hairline boxes; the two commit actions are solid teak */
    .stApp [data-testid="stButton"] button {
        background: transparent;
        color: var(--ink);
        border: 1px solid var(--rule);
        border-radius: 0;
        box-shadow: none;
        transition: border-color 0.15s ease, color 0.15s ease, background-color 0.15s ease;
    }
    .stApp [data-testid="stButton"] button [data-testid="stMarkdownContainer"] {
        font-family: var(--sans);
        font-size: 0.86rem;
    }
    .stApp [data-testid="stButton"] button:hover { color: var(--teak); border-color: var(--teak); }
    .stApp button:focus-visible, .stApp a:focus-visible {
        outline: 2px solid var(--slate) !important;
        outline-offset: 2px;
    }
    .st-key-landing_go [data-testid="stButton"] button,
    .stApp [class*="st-key-ask_send"] [data-testid="stButton"] button {
        background: var(--teak);
        border-color: var(--teak);
        color: #FBF8F2;
    }
    .st-key-landing_go [data-testid="stButton"] button:hover,
    .stApp [class*="st-key-ask_send"] [data-testid="stButton"] button:hover {
        background: var(--ink);
        border-color: var(--ink);
        color: #FBF8F2;
    }

    /* Submit buttons are the one main action of a form: solid teak */
    .stApp [data-testid="stFormSubmitButton"] button:not([kind^="tertiary"]) {
        border-radius: 0;
        background: var(--teak);
        border-color: var(--teak);
        color: #FBF8F2;
    }
    .stApp [data-testid="stFormSubmitButton"] button:not([kind^="tertiary"]):hover { background: var(--ink); border-color: var(--ink); color: #FBF8F2; }
    .stApp [data-testid="stFormSubmitButton"] button [data-testid="stMarkdownContainer"] { font-family: var(--sans); font-size: 0.9rem; }
    .stApp [data-testid="stAlert"] > div { border-radius: 0; }

    /* Text fields: a single ruled line */
    .stApp [data-testid="stTextInput"] [data-baseweb="input"],
    .stApp [data-testid="stTextInput"] [data-baseweb="base-input"],
    .stApp [data-testid="stTextInputRootElement"] {
        background: transparent;
        border-radius: 0;
        border-width: 0 0 1px;
        border-color: var(--ink-soft);
    }
    .stApp [data-testid="stTextInput"] [data-baseweb="base-input"] { border: none; }
    .stApp [data-testid="stTextInput"] input {
        background: transparent;
        color: var(--ink);
        font-family: var(--serif);
        font-size: 1.05rem;
        padding-left: 0;
    }
    .stApp [data-testid="stTextInput"] input::placeholder { color: var(--ink-soft); opacity: 1; }

    /* ------------------------------------------------------------------
       SURVEY STAMP: catalogue number, coordinates and date in ruled cells
    ------------------------------------------------------------------ */
    .stamp {
        display: inline-flex;
        flex-wrap: wrap;
        border: 1px solid var(--slate);
        font-family: var(--mono);
        font-size: 0.7rem;
        line-height: 1.3;
        color: var(--slate);
        font-variant-numeric: tabular-nums;
    }
    .stamp span { padding: 0.22rem 0.5rem; }
    .stamp span + span { border-left: 1px solid var(--slate); }
    .stamp .stamp-no { background: var(--slate); color: var(--plaster); }

    /* Plates (photographs) and their credit lines */
    .plate { margin: 0; }
    .plate img {
        display: block;
        width: 100%;
        aspect-ratio: 3 / 2;
        object-fit: cover;
        background: var(--coral);
        border: 1px solid var(--rule);
        border-radius: 0;
    }
    .plate figcaption {
        font-family: var(--sans);
        font-size: 0.76rem;
        line-height: 1.45;
        color: var(--ink-soft);
        margin-top: 0.5rem;
        overflow-wrap: anywhere;
    }
    .plate figcaption a { color: inherit; }

    /* ------------------------------------------------------------------
       TITLE PAGE
    ------------------------------------------------------------------ */
    .cover-arabic {
        font-family: var(--arabic);
        font-size: 2.6rem;
        line-height: 1.2;
        color: var(--teak);
    }
    .stApp .cover-title {
        font-size: clamp(4.5rem, 10vw, 9rem) !important;
        font-weight: 300 !important;
        line-height: 0.95;
        letter-spacing: -0.035em !important;
        margin: 0.4rem 0 1.6rem -0.04em;
    }
    .stApp .cover-line {
        font-size: 1.75rem;
        line-height: 1.3;
        font-style: italic;
        margin-bottom: 2.2rem;
    }
    .stApp .cover-note {
        font-family: var(--sans);
        font-size: 0.86rem;
        line-height: 1.6;
        color: var(--ink-soft);
        max-width: 27rem;
        border-top: 1px solid var(--rule);
        padding-top: 1rem;
        margin: 2.6rem 0 0;
    }
    .cover-plate img { aspect-ratio: auto; height: calc(100vh - 10rem); min-height: 24rem; }

    /* The cover: a photograph band with the title on a rounded card */
    .stApp .st-key-cover {
        position: relative;
        min-height: max(32rem, calc(100vh - 12rem));
        padding: clamp(1.2rem, 4vw, 3.5rem);
        border-radius: 32px;
        background-size: cover;
        background-position: center;
        background-color: var(--coral);
        justify-content: center;
        box-shadow: 0 30px 60px -30px rgba(41, 36, 31, 0.45);
    }
    .stApp .st-key-cover_card {
        max-width: 34rem;
        padding: 3.2rem 2.4rem 2rem;
        border-radius: 28px;
        background: url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='40' height='40' viewBox='0 0 40 40'%3E%3Cg fill='none' stroke='%2374482A' stroke-opacity='0.35'%3E%3Crect x='10' y='10' width='20' height='20'/%3E%3Crect x='10' y='10' width='20' height='20' transform='rotate(45 20 20)'/%3E%3C/g%3E%3C/svg%3E") repeat-x 0 0 / 34px 34px, rgba(244, 240, 232, 0.88);
        backdrop-filter: blur(10px);
        -webkit-backdrop-filter: blur(10px);
        border: 1px solid rgba(255, 255, 255, 0.6);
        box-shadow: 0 24px 50px -20px rgba(41, 36, 31, 0.5);
        animation: card-rise 0.6s ease-out;
    }
    @keyframes card-rise { from { opacity: 0; transform: translateY(18px); } }
    .stApp .st-key-cover_card .cover-title { font-size: clamp(4rem, 8vw, 7rem) !important; margin-bottom: 1rem; }
    .stApp .st-key-cover_card .cover-line { margin-bottom: 1.6rem; }
    .stApp .st-key-cover_card .cover-note { margin-top: 1.8rem; }
    .stApp .st-key-cover_card [data-testid="stButton"] button { border-radius: 999px; padding: 0.5rem 1.2rem; }
    .stApp .cover-credit {
        position: absolute;
        right: 1.4rem;
        bottom: 0.9rem;
        margin: 0;
        font-family: var(--sans);
        font-size: 0.72rem;
        color: #FBF8F2;
        text-shadow: 0 1px 3px rgba(0, 0, 0, 0.6);
    }
    .stApp .cover-credit a { color: #FBF8F2; }
    .stApp .st-key-why [data-testid="stColumn"] {
        background: var(--coral);
        border-radius: 24px;
        padding: 1.4rem 1.5rem 1.2rem;
    }

    /* ------------------------------------------------------------------
       MASTHEAD: wordmark, then the tabs
    ------------------------------------------------------------------ */
    .st-key-masthead { border-bottom: 1px solid var(--ink); padding-bottom: 0.7rem; }
    .stApp .st-key-masthead [data-testid="stButton"] button { border: none; padding: 0; min-height: 0; }
    .stApp .st-key-wordmark button [data-testid="stMarkdownContainer"] {
        font-family: var(--serif);
        font-size: 2.3rem;
        line-height: 1.1;
        letter-spacing: -0.01em;
    }
    .stApp .st-key-wordmark button p { font-size: inherit; }
    .stApp .st-key-wordmark button::after {
        content: "أثر";
        font-family: var(--arabic);
        font-size: 1.5rem;
        line-height: 1;
        color: var(--teak);
        margin-left: 1.1rem;
    }
    .stApp .st-key-tabs { gap: 0.2rem 1.5rem; }
    .stApp .st-key-tabs button { border-radius: 0; padding: 0.35rem 0 0.25rem !important; }
    .stApp .st-key-tabs button [data-testid="stMarkdownContainer"] { font-size: 0.92rem; }

    /* ------------------------------------------------------------------
       SPLIT SCREEN: map sheet on the left, dossiers on the right
    ------------------------------------------------------------------ */
    .st-key-map_sheet iframe {
        height: var(--pane) !important;
        border: 1px solid var(--rule);
        display: block;
    }
    .stApp .map-note {
        font-family: var(--sans);
        font-size: 0.78rem;
        line-height: 1.45;
        color: var(--ink-soft);
        margin: 0;
    }
    .stApp [class*="st-key-pane_"] {
        height: var(--pane) !important;
        max-height: none !important;
        overflow-y: auto;
        padding: 0 1rem 0 0;
        scrollbar-width: thin;
        scrollbar-color: var(--rule) transparent;
    }
    .stApp div:has(> [class*="st-key-pane_"]) { flex: 0 0 var(--pane) !important; height: var(--pane) !important; }

    /* Index entries: the site name is the button, stretched over the row */
    [class*="st-key-entry_"] {
        position: relative;
        border-bottom: 1px solid var(--rule);
        padding-bottom: 1.2rem;
    }
    [class*="st-key-entry_"] [data-testid="stColumn"] > div { gap: 0.45rem; }
    [class*="st-key-entry_"] .plate img { aspect-ratio: 1; }
    .stApp [class*="st-key-card_btn_"],
    .stApp [class*="st-key-card_btn_"] * { position: static; }
    .stApp [class*="st-key-card_btn_"] [data-testid="stButton"] button {
        border: none;
        padding: 0;
        min-height: 0;
        justify-content: flex-start;
        text-align: left;
    }
    .stApp [class*="st-key-card_btn_"] button [data-testid="stMarkdownContainer"],
    .stApp [class*="st-key-card_btn_"] button p {
        font-family: var(--serif);
        font-size: 1.4rem;
        line-height: 1.2;
        text-align: left;
    }
    .stApp [class*="st-key-card_btn_"] button::after {
        content: "";
        position: absolute;
        inset: 0;
        z-index: 2;
        cursor: pointer;
    }
    [class*="st-key-entry_"]:hover { border-bottom-color: var(--teak); }
    .entry-mark { color: var(--teak); }
    .entry-mark::before { content: " · "; color: var(--ink-soft); }
    .entry-place { font-family: var(--sans); font-size: 0.82rem; color: var(--ink-soft); }
    .stApp .entry-blurb { font-size: 0.98rem; line-height: 1.5; margin: 0.25rem 0 0.75rem; }

    /* ------------------------------------------------------------------
       SITE DOSSIER
    ------------------------------------------------------------------ */
    .stApp .dossier-title { font-size: 2.7rem !important; line-height: 1.08; margin: 0.9rem 0 0; }
    .dossier-arabic { font-family: var(--arabic); font-size: 1.65rem; line-height: 1.5; color: var(--teak); }
    .stApp .dossier-lede { font-size: 1.2rem; line-height: 1.5; font-style: italic; margin: 0.7rem 0 1.3rem; max-width: 38rem; }
    .stApp .dossier-h {
        font-size: 1.45rem !important;
        border-top: 1px solid var(--ink);
        padding-top: 0.8rem !important;
        margin: 1.4rem 0 0.7rem;
    }
    .stApp .dossier-text { font-size: 1.06rem; line-height: 1.68; max-width: 40rem; margin: 0; }

    .record { margin: 0.8rem 0 0; border-top: 1px solid var(--ink); }
    .record > div {
        display: grid;
        grid-template-columns: 8.5rem 1fr;
        gap: 1rem;
        padding: 0.55rem 0;
        border-bottom: 1px solid var(--rule);
        font-family: var(--sans);
        font-size: 0.87rem;
        line-height: 1.5;
    }
    .record dt { color: var(--ink-soft); font-weight: 400; }
    .record dd { margin: 0; }
    .record .coords { font-family: var(--mono); font-size: 0.8rem; color: var(--slate); }

    .stApp .st-key-full_dossier button { background: var(--teak); border-color: var(--teak); color: #FBF8F2; }
    .stApp .st-key-full_dossier button:hover { background: var(--ink); border-color: var(--ink); }

    /* A dossier's own page */
    .stApp [class*="st-key-dossier_"] .dossier-title { font-size: clamp(2.4rem, 4.6vw, 4.2rem) !important; font-weight: 300 !important; }
    .stApp [class*="st-key-dossier_"] .dossier-lede { font-size: 1.4rem; }
    .stApp [class*="st-key-dossier_"] .record { display: grid; grid-template-columns: repeat(auto-fit, minmax(11rem, 1fr)); gap: 0 2rem; margin-top: 1.6rem; }
    .stApp [class*="st-key-dossier_"] .record > div { display: block; border: none; padding: 0.8rem 0; }
    .stApp .st-key-site_to_map button { border: none; padding: 0; min-height: 0; }
    .hero-plate img { aspect-ratio: auto; height: min(68vh, 40rem); }
    .chapter { display: grid; grid-template-columns: 1fr 1fr; gap: 4.5rem; align-items: center; margin: 4.5rem 0 1rem; }
    .chapter.flip .plate { order: -1; }
    .chapter.plain { grid-template-columns: 1fr 2fr; align-items: start; }
    .chapter .plate img { aspect-ratio: auto; max-height: 36rem; }
    .stApp .chapter-title { font-size: 2rem !important; line-height: 1.15; margin: 0 0 1rem; padding: 0 !important; }
    .stApp .chapter-break { border-top: 1px solid var(--ink); padding-top: 1.4rem !important; margin: 4.5rem 0 0; }
    .st-key-next_dossier { border-top: 1px solid var(--ink); padding-top: 1rem; margin-top: 3rem; }
    .stApp .st-key-next_dossier button p { font-family: var(--serif); font-size: 2rem; }

    /* Quotations: the source's own words, then who said them */
    .stApp .passage { margin: 0 0 1.1rem; padding: 0; border: none; color: var(--ink); opacity: 1; }
    .quote-source { font-family: var(--sans); font-size: 0.76rem; font-style: normal; }
    [class*="st-key-ai_pills_"] button > div { justify-content: flex-start; width: 100%; }
    [class*="st-key-ai_pills_"] button p { text-align: left; }

    /* ------------------------------------------------------------------
       QUESTIONS: set as a ruled transcript instead of chat bubbles
    ------------------------------------------------------------------ */
    .user-bubble {
        font-size: 1.2rem;
        font-style: italic;
        line-height: 1.4;
        border-top: 1px solid var(--rule);
        padding-top: 0.9rem;
        overflow-wrap: anywhere;
    }
    .assistant-bubble {
        font-size: 1.04rem;
        line-height: 1.65;
        max-width: 44rem;
        padding-bottom: 0.6rem;
        overflow-wrap: anywhere;
    }
    .cite {
        font-family: var(--mono);
        font-size: 0.68em;
        vertical-align: super;
        line-height: 0;
        margin-left: 0.2em;
        text-decoration: none;
    }
    .source-list {
        font-family: var(--sans);
        font-size: 0.8rem;
        line-height: 1.5;
        color: var(--ink-soft);
        border-top: 1px solid var(--rule);
        margin-top: 0.9rem;
        padding-top: 0.5rem;
    }
    .stApp .source-list ol { margin: 0.2rem 0 0; padding-left: 1.3rem; }
    .stApp .source-list li { margin: 0; padding: 0; font-size: inherit; }
    .photo-bubble-img { width: 220px; max-width: 100%; aspect-ratio: 4 / 3; object-fit: cover; border: 1px solid var(--rule); }
    .match-card { display: flex; gap: 1rem; align-items: center; border: 1px solid var(--rule); padding: 0.8rem; }
    .match-card-img { width: 92px; height: 92px; flex-shrink: 0; object-fit: cover; }
    .match-card-kicker { font-family: var(--sans); font-size: 0.8rem; color: var(--ink-soft); }
    .match-card-name { font-size: 1.2rem; line-height: 1.25; }
    .match-card-blurb { font-size: 0.92rem; line-height: 1.45; }
    .field-label { font-family: var(--sans); font-size: 0.82rem; color: var(--ink-soft); }
    .stApp [data-testid="stFileUploader"] section {
        background: transparent;
        border: 1px dashed var(--rule);
        border-radius: 0;
    }
    .stApp [data-testid="stFileUploader"] button { border-radius: 0; background: transparent; border-color: var(--rule); }

    .stApp .archive-footer {
        border-top: 1px solid var(--rule);
        padding-top: 0.9rem;
        margin: 2.5rem 0 0;
        font-family: var(--sans);
        font-size: 0.8rem;
        color: var(--ink-soft);
    }

    /* ------------------------------------------------------------------
       OTHER PAGES
    ------------------------------------------------------------------ */
    .stApp .page-title { font-size: 2.7rem !important; line-height: 1.1; margin: 1rem 0 0; }
    .stApp .page-sub { font-size: 1.1rem; line-height: 1.55; color: var(--ink-soft); margin: 0.5rem 0 1.4rem; max-width: 42rem; }
    .stApp .group-title { font-size: 1.5rem !important; margin: 1.6rem 0 0.2rem; }

    /* Timeline and visit rows: the first rule is dark, the rest hairline */
    [class*="st-key-event_"], [class*="st-key-visit_"], [class*="st-key-mine_"] {
        border-top: 1px solid var(--rule);
        padding: 1.2rem 0 0.4rem;
    }
    .event-year { font-family: var(--mono); font-size: 1.5rem; line-height: 1.3; color: var(--slate); }
    .stApp .event-text { font-size: 1.15rem; line-height: 1.55; margin: 0; max-width: 42rem; }
    [class*="st-key-event_"] .plate img { max-width: 15rem; }
    .stApp [class*="st-key-open_"] button { border: none; padding: 0; min-height: 0; color: var(--teak); }
    .row-name { font-size: 1.3rem; line-height: 1.25; }
    .row-place { font-family: var(--sans); font-size: 0.82rem; color: var(--ink-soft); }
    .row-fact { font-family: var(--sans); font-size: 0.87rem; line-height: 1.55; }

    .glossary { display: grid; grid-template-columns: 1fr 1fr; gap: 0 4rem; margin: 0; }
    .glossary > div { border-top: 1px solid var(--rule); padding: 1.1rem 0 1.3rem; }
    .glossary dt { font-size: 1.5rem; line-height: 1.2; }
    .glossary dt span { font-family: var(--sans); font-size: 0.85rem; color: var(--ink-soft); margin-left: 0.7rem; }
    .glossary dd { margin: 0.4rem 0 0; font-size: 1.04rem; line-height: 1.6; }

    /* Drives and gallery */
    .stApp .drive-length { font-family: var(--mono); font-size: 0.78rem; line-height: 1.5; color: var(--slate); margin: 0.8rem 0 0.4rem; }
    .drive-progress { font-family: var(--mono); font-size: 0.8rem; color: var(--slate); }
    .stApp .drive-leg { font-family: var(--sans); font-size: 0.86rem; line-height: 1.5; color: var(--ink-soft); margin: 0.5rem 0 1.1rem; }
    .st-key-look_for { border: 1px solid var(--rule); padding: 1.2rem; margin: 0.4rem 0; }
    .st-key-look_for .plate img { aspect-ratio: 1; }
    .st-key-look_for .plate.found img { border: 3px solid var(--slate); }
    .st-key-drive_stop .ink { animation: stamped 0.35s ease-out; margin: 0.6rem 0; }
    @keyframes stamped { from { opacity: 0; transform: rotate(-12deg) scale(1.8); } }
    .stApp .st-key-drive_next button,
    .stApp [class*="st-key-start_"] button { background: var(--teak); border-color: var(--teak); color: #FBF8F2; }
    .stApp .st-key-drive_next button:hover,
    .stApp [class*="st-key-start_"] button:hover { background: var(--ink); border-color: var(--ink); color: #FBF8F2; }
    .stApp .gallery-break { border-top: 1px solid var(--ink); padding-top: 1.2rem !important; margin: 2.6rem 0 1rem; }
    .st-key-why { margin-top: 2.5rem; padding-top: 0.6rem; }
    .stApp .st-key-why .page-title { max-width: 46rem; margin-bottom: 1rem; }

    .sources-table { width: 100%; border-collapse: collapse; font-family: var(--sans); font-size: 0.9rem; line-height: 1.5; }
    .stApp .sources-table td, .stApp .sources-table th {
        border: none;
        border-top: 1px solid var(--rule);
        padding: 0.7rem 1.5rem 0.7rem 0;
        text-align: left;
        vertical-align: top;
        color: var(--ink);
    }
    .stApp .sources-table th { font-weight: 400; color: var(--ink-soft); border-top: none; }

    /* ------------------------------------------------------------------
       ACCOUNT: sign-in page, then the visitor's passport
    ------------------------------------------------------------------ */
    .sign-in-plate img { aspect-ratio: auto; height: calc(100vh - 13rem); min-height: 30rem; }
    .st-key-sign_in_panel { max-width: 25rem; margin: 0 auto; }
    .stApp .sign-in-title { font-size: 2.3rem !important; line-height: 1.15; margin: 0; }
    .stApp .sign-in-sub { font-size: 1.05rem; line-height: 1.5; color: var(--ink-soft); margin: 0.4rem 0 1rem; }
    .stApp [class*="st-key-provider_"] button { background: #FFFFFF; border-color: #8A8178; min-height: 2.9rem; }
    .stApp [class*="st-key-provider_"] button::before {
        content: "";
        width: 18px;
        height: 18px;
        margin-right: 0.7rem;
        background: center / contain no-repeat;
    }
    .stApp .st-key-provider_google button::before { background-image: url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 48 48'%3E%3Cpath fill='%23EA4335' d='M24 9.5c3.54 0 6.71 1.22 9.21 3.6l6.85-6.85C35.9 2.38 30.47 0 24 0 14.62 0 6.51 5.38 2.56 13.22l7.98 6.19C12.43 13.72 17.74 9.5 24 9.5z'/%3E%3Cpath fill='%234285F4' d='M46.98 24.55c0-1.57-.15-3.09-.38-4.55H24v9.02h12.94c-.58 2.96-2.26 5.48-4.78 7.18l7.73 6c4.51-4.18 7.09-10.36 7.09-17.65z'/%3E%3Cpath fill='%23FBBC05' d='M10.53 28.59c-.48-1.45-.76-2.99-.76-4.59s.27-3.14.76-4.59l-7.98-6.19C.92 16.46 0 20.12 0 24c0 3.88.92 7.54 2.56 10.78l7.97-6.19z'/%3E%3Cpath fill='%2334A853' d='M24 48c6.48 0 11.93-2.13 15.89-5.81l-7.73-6c-2.15 1.45-4.92 2.3-8.16 2.3-6.26 0-11.57-4.22-13.47-9.91l-7.98 6.19C6.51 42.62 14.62 48 24 48z'/%3E%3C/svg%3E"); }
    .sign-in-or {
        display: flex;
        align-items: center;
        gap: 1rem;
        font-family: var(--sans);
        font-size: 0.8rem;
        color: var(--ink-soft);
        margin: 0.4rem 0;
    }
    .sign-in-or::before, .sign-in-or::after { content: ""; flex: 1; border-top: 1px solid var(--rule); }
    .stApp .st-key-switch_mode button { border: none; color: var(--teak); }

    /* The open passport */
    .st-key-passport_top { margin-bottom: -0.4rem; }
    .pp-book {
        display: grid;
        grid-template-columns: minmax(13rem, 0.8fr) 2fr;
        margin: 0.6rem 0 1.8rem;
        border-radius: 18px;
        overflow: hidden;
        box-shadow: 0 30px 50px -28px rgba(41, 36, 31, 0.6), 0 2px 0 rgba(41, 36, 31, 0.08);
        animation: card-rise 0.6s ease-out;
    }
    .pp-cover {
        background: radial-gradient(circle at 30% 20%, #2F5D4C, #1B3A30 70%);
        color: #D9B66C;
        display: flex;
        flex-direction: column;
        align-items: center;
        justify-content: center;
        gap: 0.35rem;
        padding: 2.2rem 1.2rem;
        text-align: center;
        box-shadow: inset -14px 0 18px -12px rgba(0, 0, 0, 0.55);
    }
    .pp-emblem {
        width: 5.2rem;
        height: 5.2rem;
        margin-bottom: 0.6rem;
        background: url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 100 100'%3E%3Cg fill='none' stroke='%23D9B66C' stroke-width='2.5'%3E%3Crect x='22' y='22' width='56' height='56'/%3E%3Crect x='22' y='22' width='56' height='56' transform='rotate(45 50 50)'/%3E%3Ccircle cx='50' cy='50' r='15'/%3E%3Ccircle cx='50' cy='50' r='46'/%3E%3C/g%3E%3C/svg%3E") center / contain no-repeat;
    }
    .pp-ar { font-family: var(--arabic); font-size: 2.2rem; line-height: 1.1; }
    .pp-word { font-family: var(--serif); font-size: 1.6rem; letter-spacing: 0.35em; text-transform: uppercase; margin-right: -0.35em; }
    .pp-kind, .pp-city { font-family: var(--sans); font-size: 0.7rem; letter-spacing: 0.22em; text-transform: uppercase; }
    .pp-city { opacity: 0.75; }
    .pp-data {
        background:
            repeating-radial-gradient(circle at 85% 30%, transparent 0 9px, rgba(72, 86, 94, 0.07) 9px 10px),
            repeating-linear-gradient(115deg, transparent 0 14px, rgba(116, 72, 42, 0.05) 14px 15px),
            #FBF6EA;
        padding: 1.3rem 1.6rem 1.1rem;
        display: flex;
        flex-direction: column;
    }
    .pp-head {
        display: flex;
        justify-content: space-between;
        font-family: var(--sans);
        font-size: 0.72rem;
        letter-spacing: 0.2em;
        text-transform: uppercase;
        color: var(--slate);
        border-bottom: 1px solid var(--rule);
        padding-bottom: 0.5rem;
    }
    .pp-body { display: grid; grid-template-columns: 7rem 1fr; gap: 1.4rem; margin: 1rem 0; align-items: start; }
    .pp-photo {
        aspect-ratio: 4 / 5;
        border-radius: 10px;
        background: linear-gradient(160deg, var(--coral), #D6CAB4);
        border: 1px solid var(--rule);
        display: flex;
        align-items: center;
        justify-content: center;
        font-family: var(--serif);
        font-size: 2.4rem;
        color: var(--teak);
    }
    .pp-fields { display: grid; grid-template-columns: repeat(3, 1fr); gap: 0.7rem 1.2rem; margin: 0; }
    .pp-fields dt {
        font-family: var(--sans);
        font-size: 0.64rem;
        letter-spacing: 0.12em;
        text-transform: uppercase;
        color: var(--ink-soft);
        font-weight: 400;
    }
    .pp-fields dd { margin: 0.1rem 0 0; font-family: var(--mono); font-size: 0.95rem; color: var(--ink); text-transform: uppercase; }
    .pp-mrz {
        margin-top: auto;
        padding-top: 0.7rem;
        border-top: 1px dashed var(--rule);
        font-family: var(--mono);
        font-size: clamp(0.62rem, 1.15vw, 0.95rem);
        letter-spacing: 0.12em;
        line-height: 1.5;
        color: var(--ink);
        white-space: nowrap;
        overflow: hidden;
    }

    /* Its visa pages: one per site and drive, stamped once visited */
    .passport { display: grid; grid-template-columns: repeat(5, 1fr); gap: 1rem; margin: 0.4rem 0 1.4rem; }
    .page-stamp {
        position: relative;
        border-radius: 14px;
        background:
            repeating-linear-gradient(0deg, transparent 0 22px, rgba(72, 86, 94, 0.05) 22px 23px),
            #FBF6EA;
        border: 1px solid var(--rule);
        padding: 0.8rem;
        min-height: 12.5rem;
        display: flex;
        flex-direction: column;
        box-shadow: 0 10px 18px -14px rgba(41, 36, 31, 0.45);
    }
    .page-stamp .no { font-family: var(--mono); font-size: 0.72rem; color: var(--ink-soft); }
    .page-stamp .name { font-size: 1rem; line-height: 1.3; margin-top: 0.2rem; color: var(--ink-soft); }
    .page-stamp.been .name { color: var(--ink); }
    .visa {
        --ink-colour: var(--teak);
        margin: auto auto 0.2rem;
        display: flex;
        flex-direction: column;
        align-items: center;
        justify-content: center;
        text-align: center;
        color: var(--ink-colour);
        border: 2.5px solid var(--ink-colour);
        outline: 1px solid var(--ink-colour);
        outline-offset: 3px;
        font-family: var(--mono);
        text-transform: uppercase;
        transform: rotate(var(--tilt, -4deg));
        mix-blend-mode: multiply;
        opacity: 0.88;
        animation: stamped 0.35s ease-out;
    }
    .visa.round { width: 7.2rem; height: 7.2rem; border-radius: 50%; padding: 0.6rem; }
    .visa.oval { width: 8.2rem; height: 5.4rem; border-radius: 50%; padding: 0.4rem 0.8rem; }
    .visa.rect { width: 8rem; min-height: 5.2rem; border-radius: 6px; padding: 0.5rem; }
    .visa.ink1 { --ink-colour: var(--slate); }
    .visa.ink2 { --ink-colour: #9B2C2C; }
    .visa.ink3 { --ink-colour: #2F5D46; }
    .visa-top { font-size: 0.5rem; letter-spacing: 0.18em; }
    .visa-name { font-size: 0.66rem; line-height: 1.2; font-weight: 500; margin: 0.15rem 0; }
    .visa-ar { font-family: var(--arabic); font-size: 0.85rem; line-height: 1.1; text-transform: none; }
    .visa-date { font-size: 0.6rem; border-top: 1px solid var(--ink-colour); margin-top: 0.15rem; padding-top: 0.1rem; }
    .visa.empty {
        width: 6.5rem;
        height: 6.5rem;
        border-radius: 50%;
        border: 1.5px dashed var(--rule);
        outline: none;
        color: var(--ink-soft);
        font-size: 0.58rem;
        letter-spacing: 0.1em;
        transform: none;
        opacity: 0.8;
        animation: none;
        mix-blend-mode: normal;
    }
    .ink {
        border: 2px solid var(--teak);
        color: var(--teak);
        font-family: var(--mono);
        font-size: 0.72rem;
        line-height: 1.35;
        padding: 0.25rem 0.5rem;
        transform: rotate(-4deg);
        width: fit-content;
    }
    .page-stamp .ink { margin-top: auto; align-self: flex-start; }
    .stApp [class*="st-key-load_conv_"] button {
        border-width: 0 0 1px;
        padding-left: 0;
        justify-content: flex-start;
    }
    .stApp [class*="st-key-load_conv_"] button > div { justify-content: flex-start; text-align: left; }
    .stApp [class*="st-key-load_conv_"] button p { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
    .stApp [class*="st-key-del_conv_"] button { border-color: transparent; padding: 0; }
    .stApp [data-testid="stTextArea"] textarea { font-family: var(--serif); font-size: 1rem; background: transparent; }
    .stApp [data-testid="stTextAreaRootElement"], .stApp .stApp [data-testid="stDateInput"] div,
    .stApp [data-testid="stExpander"] details { border-radius: 0; }
    .stApp [data-testid="stTextAreaRootElement"] { border: 1px solid var(--rule); background: transparent; }
    .stApp [data-testid="stDateInput"] div { background: transparent; border: none; }
    .stApp [data-testid="stDateInput"] > div:last-child { border-bottom: 1px solid #8A8178; }

    @media (max-width: 900px) {
        :root { --pane: 82vh; }
        .stApp .block-container { padding: 1.5rem 1.25rem 2rem; }
        .stApp [data-testid="stHorizontalBlock"]:has(> div > div > .st-key-map_sheet),
        .stApp .st-key-split > [data-testid="stHorizontalBlock"],
        .stApp .st-key-split > div > [data-testid="stHorizontalBlock"],
        .stApp .st-key-cover > [data-testid="stHorizontalBlock"],
        .stApp .st-key-cover > div > [data-testid="stHorizontalBlock"] { flex-direction: column; }
        .stApp .st-key-split [data-testid="stColumn"]:has(.st-key-map_sheet, [class*="st-key-pane_"]),
        .stApp .st-key-cover [data-testid="stColumn"] { width: 100%; min-width: 100%; }
        .st-key-map_sheet iframe { height: 22rem !important; }
        .stApp [class*="st-key-entry_"] [data-testid="stHorizontalBlock"] { flex-wrap: nowrap; }
        .stApp [class*="st-key-entry_"] [data-testid="stColumn"] { min-width: 0; }
        .cover-plate img { height: auto; min-height: 0; aspect-ratio: 3 / 2; }
        .record > div { grid-template-columns: 6.5rem 1fr; }
        .chapter { grid-template-columns: 1fr; gap: 1.4rem; margin-top: 3rem; }
        .chapter.flip .plate { order: 0; }
        .hero-plate img { height: auto; }
        .stApp .st-key-tabs { justify-content: flex-start; gap: 0.2rem 1.1rem; }
        .passport { grid-template-columns: repeat(2, 1fr); }
        .pp-book { grid-template-columns: 1fr; }
        .pp-body { grid-template-columns: 5rem 1fr; }
        .pp-fields { grid-template-columns: repeat(2, 1fr); }
        .glossary { grid-template-columns: 1fr; }
        .sign-in-plate { display: none; }
    }
    @media (prefers-reduced-motion: reduce) { .stApp * { transition: none !important; } }
</style>
""",
    unsafe_allow_html=True,
)


# ==============================================================================
# 4. SESSION STATE
# ==============================================================================
if "chat_history" not in st.session_state:
    st.session_state.chat_history = []

if "site_chat" not in st.session_state:
    st.session_state.site_chat = {}

if "active_site_id" not in st.session_state:
    st.session_state.active_site_id = None

# Who is signed in: someone recognised by the cookie render_sign_in_cookie() left
# in their browser, or someone just back from Google.
if "user" not in st.session_state:
    st.session_state.sign_in_token = st.context.cookies.get("athar_sign_in")
    st.session_state.user = accounts.signed_in_user(st.session_state.sign_in_token)
    if not st.session_state.user and st.user.get("is_logged_in"):
        st.session_state.user = accounts.external_id(st.user["iss"], st.user["sub"])
        accounts.open_profile(st.session_state.user, st.user.get("name", ""))

# Which page is showing: "cover", "account", "site" (a full dossier) or one of TABS.
# It is kept in the address bar so a refresh stays put. Opening the site fresh shows the cover.
if "view" not in st.session_state:
    asked_for = st.query_params.get("page")
    if asked_for in ("cover", "account", *TABS):
        st.session_state.view = asked_for
    elif asked_for == "site" and get_site_by_id(st.query_params.get("site")):
        st.session_state.view = "site"
        st.session_state.active_site_id = st.query_params["site"]
    elif st.user.get("is_logged_in") and time.time() - st.user.get("iat", 0) < 60:
        st.session_state.view = "account"  # just back from signing in with Google
    else:
        st.session_state.view = "cover"


def go_to(view: str) -> None:
    st.session_state.view = view
    st.rerun()


def open_dossier(site_id: str) -> None:
    st.session_state.active_site_id = site_id
    go_to("site")


if "last_archive_question" not in st.session_state:
    st.session_state.last_archive_question = ""


# ==============================================================================
# 5. SAVED CONVERSATIONS AND SIGNING IN
# ==============================================================================
CONV_DIR = Path(__file__).parent / "conversations"


def _my_convs() -> Path:
    """The signed-in visitor's own folder of saved chats."""
    folder = CONV_DIR / st.session_state.user
    folder.mkdir(parents=True, exist_ok=True)
    return folder


UPLOAD_DIR = Path(__file__).parent / "uploads"
UPLOAD_DIR.mkdir(exist_ok=True)


def _file_mime(path: str) -> str:
    ext = Path(path).suffix.lower().lstrip(".")
    return {
        "png": "image/png",
        "webp": "image/webp",
        "gif": "image/gif",
        "jpg": "image/jpeg",
        "jpeg": "image/jpeg",
    }.get(ext, "image/jpeg")


def _save_photo(uploaded_file) -> str:
    ext = Path(uploaded_file.name).suffix or ".jpg"
    stem = datetime.datetime.now().strftime("%H%M%S_%f")
    dest = UPLOAD_DIR / f"photo_{stem}{ext}"
    dest.write_bytes(uploaded_file.getvalue())
    return str(dest)


def _run_photo_search(uploaded_file) -> None:
    """Identify an uploaded photo's archive site and log the exchange."""
    if uploaded_file is None:
        return
    file_bytes = uploaded_file.getvalue()
    save_path = _save_photo(uploaded_file)
    st.session_state.chat_history.append(
        {"role": "user", "content": "Search the archive by photo", "image_path": save_path}
    )
    with st.spinner("Reading your photo…"):
        site, err = identify_site_from_image(file_bytes, _file_mime(save_path))

    if site:
        ans, srcs = query_rag_safe(
            f"Tell me about {site['name']}, its history and architecture.",
            site_id=site["id"],
        )
        st.session_state.chat_history.append(
            {
                "role": "assistant",
                "content": (
                    f"That looks like **{site['name']}**.\n\n{ans}"
                ),
                "sources": srcs,
                "match_site_id": site["id"],
            }
        )
    elif err:
        st.session_state.chat_history.append(
            {"role": "assistant", "content": err, "sources": []}
        )
    else:
        st.session_state.chat_history.append(
            {
                "role": "assistant",
                "content": (
                    "That photo doesn't clearly match any record in the archive yet. "
                    "Try a shot of one of our heritage buildings — or ask about wind "
                    "towers, coral houses, pearling or our heritage sites."
                ),
                "sources": [],
            }
        )
    save_general_chat()
    st.rerun()


def _render_general_messages(messages: list[dict]) -> None:
    """Render general-archive chat bubbles, including photo messages and
    site-match cards."""
    for msg in messages:
        if msg["role"] == "user":
            st.markdown(
                f"<div class='user-bubble'>{html.escape(msg['content'])}</div>",
                unsafe_allow_html=True,
            )
            img_path = msg.get("image_path")
            if img_path and Path(img_path).exists():
                encoded = base64.b64encode(Path(img_path).read_bytes()).decode("ascii")
                mime = _file_mime(img_path)
                st.markdown(
                    f"<img class='photo-bubble-img' src='data:{mime};base64,{encoded}'>",
                    unsafe_allow_html=True,
                )
        else:
            st.markdown(
                f"<div class='assistant-bubble'>{_assistant_html(msg.get('content', ''), msg.get('sources'))}</div>",
                unsafe_allow_html=True,
            )
            match_id = msg.get("match_site_id")
            if match_id:
                site = get_site_by_id(match_id)
                if site:
                    name = html.escape(site["name"])
                    st.markdown(
                        f"<div class='match-card'>"
                        f"<img class='match-card-img' src='{html.escape(site['image'], quote=True)}' alt='{name}'>"
                        f"<div class='match-card-info'>"
                        f"<div class='match-card-kicker'>{html.escape(site['district'])}</div>"
                        f"<div class='match-card-name'>{name}</div>"
                        f"<div class='match-card-blurb'>{_quote_html(site['lede'])}</div>"
                        f"</div></div>",
                        unsafe_allow_html=True,
                    )
                    if st.button(
                        "Open dossier",
                        key=f"match_btn_{match_id}_{abs(hash(msg['content']))}",
                        width="stretch",
                    ):
                        open_dossier(site["id"])


def _chat_title(messages: list[dict]) -> str:
    """First user message, truncated, used as the saved-chat title."""
    for msg in messages:
        if msg["role"] == "user":
            text = msg["content"].strip()
            return (text[:35] + "…") if len(text) > 35 else text
    return "Untitled chat"


def _save_conv(stem: str, payload: dict) -> None:
    """Save a chat to the visitor's account. Guests' chats are not kept."""
    if not st.session_state.user:
        return
    (_my_convs() / f"{stem}.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2)
    )


def save_site_chat(site_id: str, site_name: str) -> str:
    """Write the current site chat to a file and return its stem."""
    messages = st.session_state.site_chat.get(site_id, [])
    stem = st.session_state.get("site_conv_stem", {}).get(
        site_id, f"{slugify(site_name)}_{datetime.datetime.now().strftime('%Y%m%d_%H%M%S')}"
    )
    st.session_state.site_conv_stem = st.session_state.setdefault(
        "site_conv_stem", {}
    )
    st.session_state.site_conv_stem[site_id] = stem
    _save_conv(
        stem,
        {
            "kind": "site",
            "site_id": site_id,
            "site_name": site_name,
            "messages": messages,
        },
    )
    return stem


def save_general_chat() -> str:
    """Write the general archive chat to a file and return its stem."""
    messages = st.session_state.chat_history
    stem = st.session_state.get(
        "general_conv_stem",
        f"archive_{datetime.datetime.now().strftime('%Y%m%d_%H%M%S')}",
    )
    st.session_state.general_conv_stem = stem
    _save_conv(
        stem,
        {
            "kind": "general",
            "site_name": "Archive",
            "messages": messages,
        },
    )
    return stem


def list_convs() -> list[Path]:
    return sorted(_my_convs().glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)


def load_conv(stem: str) -> dict:
    return json.loads((_my_convs() / f"{stem}.json").read_text())


def delete_conv(stem: str) -> None:
    (_my_convs() / f"{stem}.json").unlink(missing_ok=True)


def answer_general_question(question: str) -> None:
    """Ask the general archive curator and persist the exchange."""
    earlier = list(st.session_state.chat_history)
    st.session_state.chat_history.append({"role": "user", "content": question})
    with st.spinner("Looking through the sources…"):
        answer, sources = query_rag_safe(question, history=earlier)
        st.session_state.chat_history.append(
            {"role": "assistant", "content": answer, "sources": sources}
        )
    save_general_chat()
    st.rerun()


def _sign_in(username: str) -> None:
    st.session_state.user = username
    st.session_state.sign_in_token = accounts.start_sign_in(username)
    # Keep whatever they had already asked as a guest.
    if st.session_state.chat_history:
        save_general_chat()
    for site_id, messages in st.session_state.site_chat.items():
        if messages:
            save_site_chat(site_id, get_site_by_id(site_id)["name"])
    for drive_id, stop in st.session_state.pop("guest_finds", set()):
        accounts.save_find(username, drive_id, stop, True)
    # If they came here by pressing "Add to wishlist", finish that and go back.
    waiting = st.session_state.pop("waiting_mark", None)
    if waiting:
        mark_place(waiting[0], back_to="map", **waiting[1])
    st.rerun()


def sign_out() -> None:
    """End the sign-in and clear this visitor's chats from the screen."""
    accounts.end_sign_in(st.session_state.sign_in_token)
    st.session_state.clear()
    # None means "signed out", so the old cookie isn't looked up again.
    st.session_state.user = None
    st.session_state.sign_in_token = None
    if st.user.get("is_logged_in"):
        st.logout()  # sends the browser away and back, so nothing may run after it
        st.stop()
    go_to("cover")


def _google_is_set_up() -> bool:
    """Whether .streamlit/secrets.toml holds the keys for signing in with Google."""
    try:
        return bool(st.secrets["auth"]["google"]["client_id"])
    except Exception:  # no secrets file, or no Google section in it
        return False


def render_sign_in_cookie() -> None:
    """Leave (or clear) the cookie that keeps a visitor signed in after a refresh."""
    token = (st.session_state.user and st.session_state.sign_in_token) or ""
    age = accounts.STAY_SIGNED_IN_DAYS * 86400 if token else 0
    _embed_html(
        f"<script>parent.document.cookie = 'athar_sign_in={token}; path=/; "
        f"max-age={age}; SameSite=Strict' + (parent.location.protocol === 'https:' ? '; Secure' : '');"
        "</script>"
    )


def _embed_html(markup: str) -> None:
    # st.iframe replaces components.v1.html in newer Streamlit versions.
    (st.iframe if hasattr(st, "iframe") else st.components.v1.html)(markup, height=1)


def render_saved_conversations() -> None:
    """The signed-in visitor's saved chats, each with open and delete buttons."""
    saved = list_convs()
    if not saved:
        st.caption("No saved conversations yet. Ask a question to start one.")
    for conv_file in saved:
        try:
            payload = load_conv(conv_file.stem)
        except Exception:
            continue
        title = _chat_title(payload.get("messages", []))
        with st.container(key=f"conv_{conv_file.stem}", horizontal=True, vertical_alignment="center"):
            if st.button(
                f"{payload.get('site_name', 'Archive')} · {title}",
                key=f"load_conv_{conv_file.stem}",
                width="stretch",
            ):
                if payload.get("kind") == "site" and get_site_by_id(payload.get("site_id")):
                    sid = payload["site_id"]
                    st.session_state.site_chat[sid] = payload["messages"]
                    st.session_state.setdefault("site_conv_stem", {})[sid] = conv_file.stem
                    open_dossier(sid)
                st.session_state.chat_history = payload["messages"]
                st.session_state.general_conv_stem = conv_file.stem
                go_to("ask")
            if st.button("✕", key=f"del_conv_{conv_file.stem}", help="Delete this conversation"):
                delete_conv(conv_file.stem)
                st.rerun()


# ==============================================================================
# 5b. WISHLIST AND PLACES VISITED
# ==============================================================================
_UNMARKED = {"wished": False, "visited": None, "note": ""}


def my_places() -> dict:
    """The signed-in visitor's marks, as {site id: wished, visited and note}."""
    return accounts.get_places(st.session_state.user) if st.session_state.user else {}


def _day(date: datetime.date) -> str:
    return f"{date.day} {date:%b %Y}"


def mark_place(site_id: str, back_to: str = None, **changes) -> None:
    """Save a change to one site's marks. Guests are asked to sign in first."""
    if not st.session_state.user:
        st.session_state.waiting_mark = (site_id, changes)
        go_to("account")
    place = {**_UNMARKED, **my_places().get(site_id, {}), **changes}
    accounts.save_place(st.session_state.user, site_id, **place)
    go_to(back_to or st.session_state.view)


def render_mark_buttons(site_id: str, place: dict) -> None:
    """Wishlist and visited toggles for one site."""
    with st.container(key=f"marks_{site_id}", horizontal=True):
        if not place["visited"] and st.button(
            "On your wishlist" if place["wished"] else "Add to wishlist",
            key=f"wish_{site_id}",
            icon=":material/bookmark_added:" if place["wished"] else ":material/bookmark:",
            help="Remove it from your wishlist" if place["wished"] else None,
        ):
            mark_place(site_id, wished=not place["wished"])
        if st.button(
            f"Visited {_day(place['visited'])}" if place["visited"] else "Mark as visited",
            key=f"seen_{site_id}",
            icon=":material/check:" if place["visited"] else ":material/flag:",
            help="Remove this visit" if place["visited"] else None,
        ):
            if place["visited"]:
                mark_place(site_id, visited=None)
            mark_place(site_id, visited=datetime.date.today(), wished=False)


def _visiting(site) -> dict | None:
    """The quotation about a site's opening hours, if a source gives them."""
    return next((f for f in site["facts"] if f["label"] == "Visiting"), None)


def _is_closed(site) -> bool:
    fact = _visiting(site)
    return fact is not None and "renovation" in fact["text"].lower()


# ==============================================================================
# 5. SITE DOSSIER AND INDEX
# ==============================================================================
def _assistant_html(content, sources=None):
    """Assistant reply: escaped text with **bold**, its [1] numbers linked to the
    sources they cite, and the numbered source list underneath."""
    text = html.escape(content or "")
    text = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", text, flags=re.DOTALL)

    links = [
        (html.escape(s["label"]), html.escape(s["url"], quote=True))
        for s in sources or []
        if s.get("url")
    ]

    def cite(match):
        n = int(match.group(1))
        if not 1 <= n <= len(links):
            return match.group(0)
        label, url = links[n - 1]
        return (
            f"<a class='cite' href='{url}' title='{label}' target='_blank' "
            f"rel='noopener noreferrer'>{n}</a>"
        )

    text = re.sub(r"\s*\[(\d+)\]", cite, text)
    text = re.sub(r"\n\s*\n", "<br><br>", text)

    if links:
        items = "".join(
            f"<li><a href='{url}' target='_blank' rel='noopener noreferrer'>{label}</a></li>"
            for label, url in links
        )
        text = f"{text}<div class='source-list'>Sources<ol>{items}</ol></div>"
    return text


def _cite_html(source_key):
    """The publisher's name, linked to the page a quotation comes from."""
    source = SOURCES[source_key]
    return (
        f"<a class='quote-source' href='{html.escape(source['url'], quote=True)}' "
        f"title='{html.escape(source['title'], quote=True)}' target='_blank' "
        f"rel='noopener noreferrer'>{html.escape(source['publisher'])}</a>"
    )


def _quote_html(quote):
    """A phrase in quotation marks, word for word as the source has it, with
    its first letter capitalised."""
    text = quote["text"].rstrip(".")
    return f"“{html.escape(text[:1].upper() + text[1:])}”"


def _pill_ask(site, question, answer, sources=None):
    """Record a Q&A and persist it."""
    site_id = site["id"]
    chat = st.session_state.site_chat.setdefault(site_id, [])
    chat.append({"role": "user", "content": question})
    chat.append(
        {"role": "assistant", "content": answer, "sources": sources or []}
    )
    save_site_chat(site_id, site["name"])


def _dms(value, positive, negative):
    """Decimal degrees as a survey-style reading, e.g. 25°15′49″N."""
    total = round(abs(value) * 3600)
    return (
        f"{total // 3600}°{total % 3600 // 60:02d}′{total % 60:02d}″"
        f"{positive if value >= 0 else negative}"
    )


def _coords(site):
    return f"{_dms(site['lat'], 'N', 'S')} {_dms(site['lon'], 'E', 'W')}"


def _stamp_html(site):
    """Catalogue number, coordinates and date set as one ruled survey stamp."""
    date = f"<span>{html.escape(site['date'])}</span>" if site["date"] else ""
    return (
        f"<div class='stamp'><span class='stamp-no'>{site['no']}</span>"
        f"<span>{_coords(site)}</span>{date}</div>"
    )


def _plate_html(img, extra_class=""):
    """A photograph with its title, photographer and link to the source file."""
    title = html.escape(re.sub(r"\.\w{3,4}$", "", img["title"]) or "Untitled")
    # Commons credits arrive as HTML snippets; keep only their text.
    artist = html.escape(html.unescape(re.sub(r"<[^>]+>", "", img["artist"])).strip())
    if img["file_page_url"]:
        href = html.escape(img["file_page_url"], quote=True)
        title = f"<a href='{href}' target='_blank' rel='noopener noreferrer'>{title}</a>"
    return (
        f"<figure class='plate {extra_class}'>"
        f"<img src='{html.escape(img['image_url'], quote=True)}' alt=''>"
        f"<figcaption>{title}. Photograph: {artist}, Wikimedia Commons</figcaption></figure>"
    )


def _close_dossier():
    """Return to the index and remount the map at its opening position. The
    remount also clears the last clicked pin, so it can be clicked again."""
    st.session_state.active_site_id = None
    st.session_state._handled_pin = None
    st.session_state.map_rev = st.session_state.get("map_rev", 0) + 1


def _title_html(site) -> str:
    arabic = html.escape(site["arabicName"])
    return (
        f"{_stamp_html(site)}<h2 class='dossier-title'>{html.escape(site['name'])}</h2>"
        f"<div class='dossier-arabic' lang='ar'>{arabic}</div>"
        f"<p class='dossier-lede'>{_quote_html(site['lede'])} {_cite_html(site['lede']['source'])}</p>"
    )


def _record_html(site) -> str:
    """The catalogue record: key facts as quoted, and the surveyed position."""
    esc = html.escape
    position = site["position"]
    rows = "".join(
        f"<div><dt>{esc(fact['label'])}</dt>"
        f"<dd>{_quote_html(fact)} {_cite_html(fact['source'])}</dd></div>"
        for fact in site["facts"]
    )
    rows += (
        f"<div><dt>Coordinates</dt><dd><span class='coords'>{_coords(site)}</span> "
        f"<a class='quote-source' href='{esc(position['url'], quote=True)}' target='_blank' "
        f"rel='noopener noreferrer'>{esc(position['source'])}</a></dd></div>"
    )
    return f"<dl class='record'>{rows}</dl>"


def render_site_preview(site) -> None:
    """The short dossier beside the map."""
    if st.button("← All sites", key=f"back_{site['id']}"):
        _close_dossier()
        st.rerun()
    plate = _plate_html(site["gallery"][0]) if site["gallery"] else ""
    st.markdown(_title_html(site) + plate, unsafe_allow_html=True)
    if st.button("Open the full dossier", key="full_dossier", width="stretch"):
        open_dossier(site["id"])
    render_mark_buttons(site["id"], my_places().get(site["id"], _UNMARKED))
    st.markdown(_record_html(site), unsafe_allow_html=True)


def _photo_html(photo: dict, extra_class: str = "") -> str:
    """A photograph from the sources file, with its photographer, licence and year."""
    year = f", {photo['when']}" if photo["when"] else ""
    return (
        f"<figure class='plate {extra_class}'><img src='{html.escape(photo['image'], quote=True)}' alt='' loading='lazy'>"
        f"<figcaption>Photograph: <a href='{html.escape(photo['page'], quote=True)}' target='_blank' "
        f"rel='noopener noreferrer'>{html.escape(photo['artist'])}</a>, "
        f"{html.escape(photo['license'])}{year}</figcaption></figure>"
    )


def _render_section(section: dict, photo: dict | None, flip: bool) -> None:
    """One quoted section with a photograph beside it, on alternating sides."""
    title = f"<h3 class='chapter-title'>{html.escape(section['title'])}</h3>"
    quotes = "".join(
        f"<blockquote class='passage' cite='{html.escape(SOURCES[q['source']]['url'], quote=True)}'>"
        f"<p class='dossier-text'>{html.escape(q['text'])}</p>{_cite_html(q['source'])}</blockquote>"
        for q in section["quotes"]
    )
    if photo:
        inside = f"<div>{title}{quotes}</div>{_photo_html(photo)}"
    else:
        inside = f"{title}<div>{quotes}</div>"
    st.markdown(
        f"<section class='chapter{'' if photo else ' plain'}{' flip' if flip else ''}'>{inside}</section>",
        unsafe_allow_html=True,
    )


def _chapter_heading(title: str, sub: str) -> None:
    st.markdown(
        f"<h3 class='chapter-title chapter-break'>{title}</h3><p class='page-sub'>{sub}</p>",
        unsafe_allow_html=True,
    )


def render_site_page() -> None:
    """A site's full dossier: photographs to explore, how it was built, and its story."""
    site = get_site_by_id(st.session_state.active_site_id)
    closer = site["closer"]
    hero, *beside = site["photos"]
    # A changed key keeps the browser from carrying one dossier's scroll into the next.
    with st.container(key=f"dossier_{site['id']}"):
        words, picture = st.columns([1, 1.35], gap="large", vertical_alignment="center")
        with words:
            if st.button("← Back to the map", key="site_to_map"):
                go_to("map")
            st.markdown(_title_html(site), unsafe_allow_html=True)
            render_mark_buttons(site["id"], my_places().get(site["id"], _UNMARKED))
        with picture:
            st.markdown(_photo_html(hero, "hero-plate"), unsafe_allow_html=True)
        st.markdown(_record_html(site), unsafe_allow_html=True)

        overview, *chapters = [
            (section, beside[n] if n < len(beside) else None, n % 2 == 1)
            for n, section in enumerate(site["sections"])
        ]
        _render_section(*overview)

        _chapter_heading("Look closer", "Choose a number to fly in, then drag the photograph to look around.")
        _gallery_piece(
            "closer",
            {**closer, "name": site["name"], "spots": [_with_publisher(spot) for spot in closer["spots"]]},
            site["id"],
        )
        if chapters and chapters[0][0]["title"] == "Architecture and design":
            _render_section(*chapters.pop(0))
        if "cooling" in site:
            _chapter_heading(
                "How buildings like this stayed cool", "Choose a part of the drawing, and switch between day and night."
            )
            _gallery_piece("cooling", [_with_publisher(part) for part in site["cooling"]], site["id"])
        if site["materials"]:
            _chapter_heading("What it's made of", "Choose a material to see it close up and where it came from.")
            materials = [
                _with_publisher({**LIBRARY["materials"][use["id"]], **use}) for use in site["materials"]
            ]
            for material in materials:
                if material["origin"]:
                    material["origin"] = _with_publisher(material["origin"])
            _gallery_piece("materials", materials, site["id"])
        for chapter in chapters:
            _render_section(*chapter)
        shown = {photo["page"] for photo in (closer, *site["photos"])}
        photos = [
            photo for photo in LIBRARY["gallery"] if photo["site"] == site["id"] and photo["page"] not in shown
        ]
        if len(photos) > 1:
            _chapter_heading("More photographs", "Choose one to see it large.")
            _gallery_piece("wall", [_with_source(photo) for photo in photos], site["id"])
        render_site_chat(site)

        following = SITES[(SITES.index(site) + 1) % len(SITES)]
        with st.container(key="next_dossier"):
            st.markdown("<div class='drive-progress'>Next dossier</div>", unsafe_allow_html=True)
            _open_site_button(following, "next_dossier")
        _embed_html(
            "<script>parent.document.querySelector('[data-testid=\"stMain\"]').scrollTop = 0;"
            f"</script><!-- {site['id']} -->"
        )


@st.fragment
def render_site_chat(site) -> None:
    """Questions about one site, answered from its sources."""
    esc = html.escape
    site_id = site["id"]
    name = esc(site["name"])
    chat = st.session_state.site_chat.setdefault(site_id, [])
    st.markdown(
        f"<h3 class='dossier-h'>Ask about {name}</h3>",
        unsafe_allow_html=True,
    )

    suggestion_questions = [
        f"How was {site['name']} constructed?",
        f"What is the historical significance of {site['name']}?",
        f"What materials were used to build {site['name']}?",
    ]
    with st.container(key=f"ai_pills_{site_id}"):
        for i, sq in enumerate(suggestion_questions):
            if st.button(sq, key=f"sug_{site_id}_{i}", width="stretch"):
                with st.spinner("Looking through the sources…"):
                    ans, srcs = query_rag_safe(sq, site_id=site_id, history=chat)
                _pill_ask(site, sq, ans, srcs)

    for msg in chat:
        if msg["role"] == "user":
            st.markdown(
                f"<div class='user-bubble'>{esc(msg['content'])}</div>",
                unsafe_allow_html=True,
            )
        else:
            st.markdown(
                f"<div class='assistant-bubble'>{_assistant_html(msg.get('content', ''), msg.get('sources'))}</div>",
                unsafe_allow_html=True,
            )

    ask_col, send_col = st.columns([5, 1], vertical_alignment="bottom")
    with ask_col:
        site_q = st.text_input(
            "Ask a question",
            key=f"site_q_input_{site_id}",
            placeholder="e.g. Why was it built beside the creek?",
            label_visibility="collapsed",
        )
    with send_col:
        sent = st.button("Ask", key=f"ask_send_{site_id}", width="stretch")
    if sent and site_q.strip():
        with st.spinner("Looking through the sources…"):
            ans, srcs = query_rag_safe(site_q, site_id=site_id, history=chat)
        _pill_ask(site, site_q, ans, srcs)
        st.rerun(scope="fragment")


def render_site_index():
    """The catalogue list: one ruled entry per site."""
    places = my_places()
    for site in SITES:
        place = places.get(site["id"], _UNMARKED)
        mark = ""
        if place["visited"]:
            mark = f"<span class='entry-mark'>Visited {_day(place['visited'])}</span>"
        elif place["wished"]:
            mark = "<span class='entry-mark'>On your wishlist</span>"
        with st.container(key=f"entry_{site['id']}"):
            img_col, text_col = st.columns([1, 3], gap="medium")
            with img_col:
                if site["image"]:
                    st.markdown(
                        f"<div class='plate'><img src='{html.escape(site['image'], quote=True)}' alt=''></div>",
                        unsafe_allow_html=True,
                    )
            with text_col:
                if st.button(site["name"], key=f"card_btn_{site['id']}"):
                    st.session_state.active_site_id = site["id"]
                    st.rerun()
                st.markdown(
                    f"<div class='entry-place'>{html.escape(site['district'])}{mark}</div>"
                    f"<p class='entry-blurb'>{_quote_html(site['lede'])}</p>"
                    f"{_stamp_html(site)}",
                    unsafe_allow_html=True,
                )


# ==============================================================================
# 6. FIELD MAP
# ==============================================================================
# Grey-canvas tiles are recoloured by brightness: the darker greys (water) turn
# slate, the lighter ones (land, then roads) turn sand.
_MAP_INKS = [
    (0.0, (52, 61, 66)),
    (0.6, (96, 108, 114)),
    (0.80, (150, 163, 168)),
    (0.835, (176, 187, 189)),
    (0.88, (206, 199, 184)),
    (0.94, (232, 225, 212)),
    (1.0, (248, 245, 238)),
]


def _map_tint_filter():
    """The ramp above as an inline SVG filter."""

    def channel(c):
        values = []
        for step in range(51):
            x = step / 50
            for (a, low), (b, high) in zip(_MAP_INKS, _MAP_INKS[1:]):
                if x <= b:
                    values.append((low[c] + (high[c] - low[c]) * (x - a) / (b - a)) / 255)
                    break
        return " ".join(f"{v:.3f}" for v in values)

    funcs = "".join(
        f"<feFunc{name} type='table' tableValues='{channel(i)}'/>"
        for i, name in enumerate("RGB")
    )
    return (
        "<svg xmlns='http://www.w3.org/2000/svg' width='0' height='0'>"
        "<filter id='tint' color-interpolation-filters='sRGB'>"
        "<feColorMatrix type='saturate' values='0'/>"
        f"<feComponentTransfer>{funcs}</feComponentTransfer></filter></svg>"
    )


# Styles for inside the map's iframe, which the page stylesheet cannot reach.
MAP_CSS = f"""
<style>
    #map_div {{ height: 100vh !important; background: #E8E1D4; }}
    /* Per tile, not per pane: Safari skips filters on the zero-size pane. */
    .leaflet-tile {{ filter: url(#tint); }}
    .park {{ width: 18px; height: 18px; background: #FBF8F2; border: 1px solid #48565E; color: #48565E; font: 500 11px/16px 'IBM Plex Sans', sans-serif; text-align: center; }}
    .pin {{
        position: relative;
        width: 24px; height: 20px;
        box-sizing: border-box;
        border: 1px solid #29241F;
        background: #F4F0E8; color: #29241F;
        font: 500 11px/18px 'IBM Plex Mono', Menlo, monospace;
        text-align: center;
    }}
    .pin::after {{
        content: ""; position: absolute; left: 50%; top: 100%;
        height: 8px; border-left: 1px solid #29241F;
    }}
    /* Two sites stand next door to each other: set their labels either side of the stems. */
    .pin.left {{ left: -12px; }}  .pin.left::after {{ left: 100%; }}
    .pin.right {{ left: 12px; }}  .pin.right::after {{ left: -1px; }}
    .pin.seen {{ background: #48565E; border-color: #48565E; color: #FBF8F2; }}
    .pin:hover, .pin.active {{ background: #74482A; border-color: #74482A; color: #FBF8F2; }}
    .leaflet-container .leaflet-tooltip {{
        background: #F4F0E8; color: #29241F;
        border: 1px solid #29241F; border-radius: 0; box-shadow: none;
        font: 15px/1.3 Spectral, Georgia, serif; padding: 5px 9px;
    }}
    .leaflet-tooltip::before {{ display: none; }}
    .leaflet-container .leaflet-bar {{ border: 1px solid #29241F; border-radius: 0; box-shadow: none; }}
    .leaflet-container .leaflet-bar a {{
        background: #F4F0E8; color: #29241F; border-radius: 0 !important; border-color: #CDC2B0;
        font: 400 17px/30px 'IBM Plex Mono', Menlo, monospace; text-indent: 0;
    }}
    .leaflet-container .leaflet-control-scale-line {{
        background: transparent; border-color: #29241F; color: #29241F; text-shadow: none;
        font: 10px/1.3 'IBM Plex Mono', Menlo, monospace;
    }}
    .leaflet-container .leaflet-control-attribution {{ background: rgba(244, 240, 232, 0.85); color: #675D52; font-size: 10px; }}
    .leaflet-container .leaflet-control-attribution a {{ color: inherit; }}
</style>
<link href="https://fonts.googleapis.com/css2?family=IBM+Plex+Mono:wght@400;500&family=Spectral&display=swap" rel="stylesheet">
{_map_tint_filter()}
"""


# These two stand side by side, so their pins lean apart.
PIN_LEANS = {"heritage-house": " left", "al-ahmadiya-school": " right"}


def _base_map(centre: list, zoom: int):
    """An empty map in the site's muted style."""
    base = folium.Map(
        location=centre,
        zoom_start=zoom,
        control_scale=True,
        tiles=None,
        width="100%",
        height="100%",
    )
    for layer in ("Base", "Reference"):
        folium.TileLayer(
            tiles=(
                "https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/"
                f"World_Light_Gray_{layer}/MapServer/tile/{{z}}/{{y}}/{{x}}"
            ),
            attr="Tiles &copy; Esri, HERE, Garmin, OpenStreetMap contributors",
            name=layer,
            max_native_zoom=16,
        ).add_to(base)
    base.get_root().header.add_child(folium.Element(MAP_CSS))
    return base


def render_field_map(active_site):
    """Draw the map sheet; clicking a numbered pin opens that site's dossier."""
    creek_map = _base_map([25.2668, 55.2945], 15)
    places = my_places()
    site_markers = folium.FeatureGroup(name="Sites")
    for site in SITES:
        is_active = site is active_site
        css = PIN_LEANS.get(site["id"], "")
        if places.get(site["id"], _UNMARKED)["visited"]:
            css += " seen"
        folium.Marker(
            location=[site["lat"], site["lon"]],
            tooltip=folium.Tooltip(html.escape(site["name"]), direction="top", offset=(0, -26)),
            z_index_offset=1000 if is_active else 0,
            icon=folium.DivIcon(
                html=f"<div class='pin{css}{' active' if is_active else ''}'>{site['no']}</div>",
                icon_size=(24, 28),
                icon_anchor=(12, 28),
                class_name="",
            ),
        ).add_to(site_markers)

    clicked = st_folium(
        creek_map,
        key=f"field_map_{st.session_state.get('map_rev', 0)}",
        width="stretch",
        height=760,
        feature_group_to_add=site_markers,
        returned_objects=["last_object_clicked"],
        center=(active_site["lat"], active_site["lon"]) if active_site else None,
        zoom=16 if active_site else None,
    )

    marker_click = clicked.get("last_object_clicked")
    if marker_click:
        click_key = (marker_click["lat"], marker_click["lng"])
        if click_key != st.session_state.get("_handled_pin"):
            st.session_state._handled_pin = click_key
            closest_site = min(
                SITES,
                key=lambda s: (s["lat"] - click_key[0]) ** 2 + (s["lon"] - click_key[1]) ** 2,
            )
            st.session_state.active_site_id = closest_site["id"]
            st.rerun()


# ==============================================================================
# 7. PAGES
# ==============================================================================
def render_masthead() -> None:
    """The wordmark (back to the cover), the tabs, and the visitor's account."""
    view = st.session_state.view
    with st.container(key="masthead"):
        mark_col, tabs_col = st.columns([1, 3], vertical_alignment="bottom")
        with mark_col:
            if st.button("Athar", key="wordmark"):
                go_to("cover")
        with tabs_col, st.container(key="tabs", horizontal=True, horizontal_alignment="right"):
            for name, label in TABS.items():
                if st.button(label, key=f"tab_{name}"):
                    go_to(name)
            if st.button("Account" if st.session_state.user else "Sign in", key="tab_account"):
                go_to("account")
        st.markdown(
            f"<style>.stApp .st-key-tab_{view} button {{ color: var(--teak); "
            "box-shadow: 0 1px 0 var(--teak) !important; }</style>",
            unsafe_allow_html=True,
        )


def _page_intro(title: str, sub: str) -> None:
    st.markdown(
        f"<h1 class='page-title'>{html.escape(title)}</h1><p class='page-sub'>{html.escape(sub)}</p>",
        unsafe_allow_html=True,
    )


def _open_site_button(site, key: str) -> None:
    if st.button(f"{site['name']} →", key=f"open_{key}"):
        open_dossier(site["id"])


def render_cover() -> None:
    cover_site = get_site_by_id("sheikh-saeed-al-maktoum-house")
    hero = cover_site["photos"][0] if cover_site and cover_site["photos"] else None
    if hero:
        # The photograph fills the whole cover band, behind the title card.
        st.markdown(
            f"<style>.stApp .st-key-cover {{ background-image: linear-gradient(90deg, rgba(41,36,31,0.28), "
            f"rgba(41,36,31,0.02) 60%), url('{html.escape(hero['image'], quote=True)}'); }}</style>",
            unsafe_allow_html=True,
        )
    with st.container(key="cover"):
        with st.container(key="cover_card"):
            st.markdown(
                "<div class='cover-arabic' lang='ar'>أثر</div>"
                "<h1 class='cover-title'>Athar</h1>"
                "<p class='cover-line'>Every place leaves a trace.</p>",
                unsafe_allow_html=True,
            )
            with st.container(key="cover_actions", horizontal=True):
                if st.button("Open the field index", key="landing_go"):
                    go_to("map")
                if st.button("Surprise me", key="landing_surprise"):
                    open_dossier(random.choice(SITES)["id"])
            st.markdown(
                f"<p class='cover-note'>A digital archive of old Dubai: {len(SITES)} heritage sites, "
                "mapped and described in the words of UNESCO, Dubai Culture, Al Shindagha Museum "
                "and other published sources.</p>",
                unsafe_allow_html=True,
            )
        if hero:
            st.markdown(
                f"<p class='cover-credit'>{html.escape(cover_site['name'])}. Photograph: "
                f"<a href='{html.escape(hero['page'], quote=True)}' target='_blank' rel='noopener noreferrer'>"
                f"{html.escape(hero['artist'])}</a>, {html.escape(hero['license'])}</p>",
                unsafe_allow_html=True,
            )

    # Why the archive exists, argued in its sources' own words.
    with st.container(key="why"):
        st.markdown(
            "<h2 class='page-title'>Dubai is famous for what's new. This is what was here first.</h2>",
            unsafe_allow_html=True,
        )
        reasons = [
            (
                "It's still the heart of the city",
                {
                    "text": "Notwithstanding the impressive growth of Modern Dubai for tens of kilometres "
                    "along the seashore, the creek has remained the very \"heart\" of the city.",
                    "source": "unesco-khor-dubai",
                },
                "Open the map",
                "map",
            ),
            (
                "It was saved on purpose",
                {
                    "text": "Dubai Municipality launched a massive conservation programme under the "
                    "supervision of the capable and qualified Emirati architect Rashad Bukhash.",
                    "source": "national-bastakiya",
                },
                "See then and now",
                "gallery",
            ),
            (
                "It's a short drive away",
                {
                    "text": "Discover here coral-clad houses and wind-towers built with traditional materials "
                    "as you journey through meandering alleyways and interconnected courtyards.",
                    "source": "asm-district",
                },
                "Pick a drive",
                "drives",
            ),
        ]
        for (title, quote, label, view), column in zip(reasons, st.columns(3, gap="large")):
            with column:
                st.markdown(
                    f"<h3 class='group-title'>{title}</h3>"
                    f"<p class='event-text'>{_quote_html(quote)} {_cite_html(quote['source'])}</p>",
                    unsafe_allow_html=True,
                )
                if st.button(f"{label} →", key=f"open_why_{view}"):
                    go_to(view)
        st.markdown(
            "<p class='cover-note'>Every description on this site is quoted word for word "
            "from UNESCO, Dubai Culture, the city's museums or the UAE's newspapers, with a link so you can "
            "check it yourself.</p>",
            unsafe_allow_html=True,
        )


def render_map_page() -> None:
    active_site = get_site_by_id(st.session_state.active_site_id)
    with st.container(key="split"):
        map_col, dossier_col = st.columns([1.15, 1], gap="large")
        with map_col:
            with st.container(key="map_sheet"):
                if _map_library_available and SITES:
                    render_field_map(active_site)
                    st.markdown(
                        "<p class='map-note'>Select a numbered pin to open its dossier. Sites 08, 09 and 10 "
                        "lie further south-west, in Jumeirah.</p>",
                        unsafe_allow_html=True,
                    )
                else:
                    st.warning(
                        f"Interactive map library not installed in this Python environment ({_map_error}). "
                        "Run with: .venv/bin/python -m streamlit run app2.py"
                    )
        with dossier_col:
            pane = active_site["id"] if active_site else "index"
            with st.container(key=f"pane_{pane}", height=760, border=False):
                if active_site:
                    render_site_preview(active_site)
                else:
                    render_site_index()
                # The browser keeps the pane's scroll offset when its contents are
                # swapped, so start each newly opened dossier (or the index) at the top.
                _embed_html(
                    "<script>parent.document.querySelector('[class*=\"st-key-pane_\"]').scrollTop = 0;"
                    f"</script><!-- {pane} -->"
                )


# ------------------------------------------------------------------------------
# Drives
# ------------------------------------------------------------------------------
def my_finds() -> set:
    """The (drive id, stop number) pairs ticked off. Guests keep theirs until they leave."""
    if st.session_state.user:
        return accounts.get_finds(st.session_state.user)
    return st.session_state.setdefault("guest_finds", set())


def _toggle_find(drive_id: str, stop: int, found: bool) -> None:
    if st.session_state.user:
        accounts.save_find(st.session_state.user, drive_id, stop, found)
    elif found:
        my_finds().add((drive_id, stop))
    else:
        my_finds().discard((drive_id, stop))


def _stops_found(drive: dict, finds: set) -> int:
    return sum((drive["id"], n) in finds for n in range(len(drive["stops"])))


def _drive_length(drive: dict) -> str:
    """Such as "4 stops, 13.7 km, 19 min driving and a 4 min stroll"."""
    legs = [leg for stop in drive["stops"] for leg in stop["legs"]]
    driven = [leg for leg in legs if leg["by"] == "car"]
    strolled = sum(leg["minutes"] for leg in legs if leg["by"] == "foot")
    return (
        f"{len(drive['stops'])} stops, {sum(leg['metres'] for leg in driven) / 1000:.1f} km, "
        f"{sum(leg['minutes'] for leg in driven)} min driving without traffic"
        + (f" and {strolled} min on foot" if strolled else "")
    )


def render_drives_page() -> None:
    drive = next((d for d in LIBRARY["drives"] if d["id"] == st.session_state.get("drive")), None)
    if drive:
        render_drive(drive)
        return
    _page_intro(
        "Drives",
        "Three stories to follow by car, with somewhere to park. At each stop there's something to spot: "
        "tick off all of them and the drive is stamped in your passport.",
    )
    finds = my_finds()
    for drive, column in zip(LIBRARY["drives"], st.columns(3, gap="large")):
        done = _stops_found(drive, finds)
        with column, st.container(key=f"drive_card_{drive['id']}"):
            st.markdown(
                f"<div class='plate'><img src='{html.escape(drive['cover'], quote=True)}' alt=''></div>"
                f"<h2 class='group-title'>{html.escape(drive['title'])}</h2>"
                f"<p class='event-text'>{html.escape(drive['question'])}</p>"
                f"<p class='drive-length'>{_drive_length(drive)}</p>",
                unsafe_allow_html=True,
            )
            label = (
                "Drive it again" if done == len(drive["stops"])
                else f"Carry on, {done} of {len(drive['stops'])} found" if done
                else "Start this drive"
            )
            if st.button(label, key=f"start_{drive['id']}", width="stretch"):
                _go_to_stop(drive, 0 if done in (0, len(drive["stops"])) else done)


def _go_to_stop(drive: dict | None, stop: int = 0) -> None:
    st.session_state.drive = drive and drive["id"]
    st.session_state.drive_stop = stop
    st.rerun()


def render_drive(drive: dict) -> None:
    """One drive: its path on the map, and the current stop beside it."""
    finds = my_finds()
    n = st.session_state.get("drive_stop", 0)
    stop = drive["stops"][n]
    look = stop["look"]

    map_col, stop_col = st.columns([1.15, 1], gap="large")
    with map_col, st.container(key="map_sheet"):
        render_drive_map(drive, n, finds)
        st.markdown(
            "<p class='map-note'>Roads, car parks and times from OpenStreetMap, without traffic. "
            "Select a numbered pin to jump to that stop.</p>",
            unsafe_allow_html=True,
        )
    with stop_col, st.container(key="drive_stop"):
        if st.button("← All drives", key="drives_back"):
            _go_to_stop(None)
        st.markdown(
            f"<div class='drive-progress'>{html.escape(drive['title'])}, stop {n + 1} of {len(drive['stops'])}</div>"
            f"<h1 class='dossier-title'>{html.escape(stop['name'])}</h1>"
            f"<p class='drive-leg'>{_how_to_get_there(stop)}</p>"
            f"<p class='event-text'>{_quote_html(stop)} {_cite_html(stop['source'])}</p>"
            + (f"<p class='drive-leg'>{_whole_drive_link(drive)}</p>" if n == 0 else ""),
            unsafe_allow_html=True,
        )
        found = (drive["id"], n) in finds
        with st.container(key="look_for"):
            photo_col, clue_col = st.columns([1, 1.5], gap="medium", vertical_alignment="center")
            with photo_col:
                photo = look["photo"]
                st.markdown(
                    f"<figure class='plate{' found' if found else ''}'>"
                    f"<img src='{html.escape(photo['small'], quote=True)}' alt=''>"
                    f"<figcaption>Photograph: <a href='{html.escape(photo['page'], quote=True)}' "
                    f"target='_blank' rel='noopener noreferrer'>{html.escape(photo['artist'])}</a>, "
                    f"{html.escape(photo['license'])}</figcaption></figure>",
                    unsafe_allow_html=True,
                )
            with clue_col:
                st.markdown(
                    f"<div class='drive-progress'>Look for</div>"
                    f"<div class='row-name'>{html.escape(look['clue'])}</div>"
                    f"<p class='entry-blurb'>{_quote_html(look)} {_cite_html(look['source'])}</p>",
                    unsafe_allow_html=True,
                )
                if st.button(
                    "Found it" if found else "I found it",
                    key=f"found_{drive['id']}_{n}",
                    icon=":material/check:" if found else ":material/visibility:",
                    help="Untick this" if found else None,
                ):
                    _toggle_find(drive["id"], n, not found)
                    st.rerun()

        if _stops_found(drive, finds) == len(drive["stops"]):
            st.markdown(
                "<div class='ink'>Drive complete</div>"
                "<p class='entry-blurb'>You've found everything on this one. "
                + (
                    "It's stamped in your passport.</p>"
                    if st.session_state.user
                    else "Sign in and it'll be stamped in your passport.</p>"
                ),
                unsafe_allow_html=True,
            )
        with st.container(key="drive_moves", horizontal=True):
            if n and st.button("← Previous", key="drive_previous"):
                _go_to_stop(drive, n - 1)
            if n + 1 < len(drive["stops"]):
                if st.button(f"Next: {drive['stops'][n + 1]['name']} →", key="drive_next"):
                    _go_to_stop(drive, n + 1)
            elif st.button("Try another drive", key="drive_next"):
                _go_to_stop(None)
        _open_site_button({**get_site_by_id(stop["site"]), "name": "Open dossier"}, "drive_site")


def _maps_link(label: str, **route) -> str:
    """A link that opens a route in Google Maps, starting from wherever the visitor is."""
    url = "https://www.google.com/maps/dir/?" + urlencode({"api": 1, **route})
    return f"<a href='{html.escape(url, quote=True)}' target='_blank' rel='noopener noreferrer'>{label}</a>"


def _park_at(stop: dict) -> str:
    """Where to drive to for a stop: its car park, or the place itself."""
    spot = stop.get("parking", stop)
    return f"{spot['lat']},{spot['lon']}"


def _how_to_get_there(stop: dict) -> str:
    """How to arrive from the previous stop, where to park, and a link for the phone."""
    leg = stop["legs"][0] if stop["legs"] else None
    if leg and leg["by"] == "foot":
        walk = _maps_link("Show me the way", destination=f"{stop['lat']},{stop['lon']}", travelmode="walking")
        return f"Leave the car where it is: it's a {leg['minutes']} min stroll, {leg['metres']} m. {walk}"
    text = f"{leg['metres'] / 1000:.1f} km, {leg['minutes']} min by car. " if leg else "The drive starts here. "
    parking = stop.get("parking")
    if parking:
        text += "Park in the paid public car park" if parking["paid"] else "Park in the car park"
        text += f", {parking['metres']} m away on foot. " if parking["metres"] else " beside it. "
    return text + _maps_link("Drive there", destination=_park_at(stop), travelmode="driving")


def _whole_drive_link(drive: dict) -> str:
    """Every stop you drive to, in one Google Maps route."""
    parks = [_park_at(s) for s in drive["stops"] if not any(leg["by"] == "foot" for leg in s["legs"])]
    return _maps_link(
        "Open the whole drive in Google Maps",
        destination=parks[-1],
        waypoints="|".join(parks[:-1]),
        travelmode="driving",
    )


def _map_view(drive: dict, current: int) -> tuple[list, int]:
    """A centre and zoom that fit the way to the current stop (or all of the drive, at the start)."""
    stops = drive["stops"][current : current + 1] if current else drive["stops"]
    points = [point for stop in stops for leg in stop["legs"] for point in leg["path"]]
    points += [[stop["lat"], stop["lon"]] for stop in stops]
    lats, lons = [point[0] for point in points], [point[1] for point in points]
    widest = max(max(lats) - min(lats), max(lons) - min(lons))
    centre = [(max(lats) + min(lats)) / 2, (max(lons) + min(lons)) / 2]
    return centre, min(17, int(math.log2(360 * 1.6 / widest)))


def render_drive_map(drive: dict, current: int, finds: set) -> None:
    """The drive's roads and car parks, with its stops numbered. Ticked-off stops turn slate."""
    stops = drive["stops"]
    centre, zoom = _map_view(drive, current)
    drive_map = _base_map(centre, zoom)
    for stop in stops:
        for leg in stop["legs"]:
            driven = leg["by"] == "car"
            folium.PolyLine(
                leg["path"],
                color="#74482A" if driven else "#48565E",
                weight=4 if driven else 3,
                dash_array=None if driven else "2 8",
                interactive=False,
            ).add_to(drive_map)
        if "parking" in stop:
            folium.Marker(
                location=[stop["parking"]["lat"], stop["parking"]["lon"]],
                icon=folium.DivIcon(
                    html="<div class='park'>P</div>", icon_size=(18, 18), icon_anchor=(9, 9), class_name=""
                ),
                interactive=False,
            ).add_to(drive_map)
    pins = folium.FeatureGroup(name="Stops")
    for n, stop in enumerate(stops):
        css = PIN_LEANS.get(stop["site"], "")
        css += " active" if n == current else " seen" if (drive["id"], n) in finds else ""
        folium.Marker(
            location=[stop["lat"], stop["lon"]],
            tooltip=folium.Tooltip(html.escape(stop["name"]), direction="top", offset=(0, -26)),
            z_index_offset=1000 if n == current else 0,
            icon=folium.DivIcon(
                html=f"<div class='pin{css}'>{n + 1}</div>",
                icon_size=(24, 28),
                icon_anchor=(12, 28),
                class_name="",
            ),
        ).add_to(pins)
    clicked = st_folium(
        drive_map,
        key=f"drive_map_{drive['id']}",
        width="stretch",
        height=760,
        feature_group_to_add=pins,
        returned_objects=["last_object_clicked"],
        center=tuple(centre),
        zoom=zoom,
    ).get("last_object_clicked")
    if clicked:
        spot = (drive["id"], clicked["lat"], clicked["lng"])
        if spot != st.session_state.get("_handled_stop"):
            st.session_state._handled_stop = spot
            _go_to_stop(
                drive,
                min(
                    range(len(stops)),
                    key=lambda n: (stops[n]["lat"] - spot[1]) ** 2 + (stops[n]["lon"] - spot[2]) ** 2,
                ),
            )


# ------------------------------------------------------------------------------
# Gallery
# ------------------------------------------------------------------------------
def _gallery_pieces() -> dict:
    """Register the interactive pieces, each written in interactive/<name>.js.

    Registered on every run: a cached copy can outlive Streamlit's registry."""
    folder = Path(__file__).parent / "interactive"
    shared = (folder / "base.js").read_text(encoding="utf-8")
    style = (folder / "style.css").read_text(encoding="utf-8")
    return {
        name: st.components.v2.component(
            f"athar_{name}",
            html="<div class='root'></div>",
            css=style,
            js=shared + (folder / f"{name}.js").read_text(encoding="utf-8"),
        )
        for name in ("compare", "guess", "wall", "closer", "cooling", "materials")
    }


def _gallery_piece(name: str, data, site_id: str = "") -> None:
    """Show one interactive piece, and follow it if a visitor asks to open a place."""
    result = _gallery_pieces()[name](data=data, key=f"piece_{name}{site_id}", on_open_change=lambda: None)
    if result.open == "drives":
        go_to("drives")
    elif result.open:
        open_dossier(result.open)


def _with_publisher(item: dict) -> dict:
    """Add who a quotation comes from, for the interactive pieces."""
    source = SOURCES[item["source"]]
    return {**item, "publisher": source["publisher"], "url": source["url"]}


def _with_source(item: dict) -> dict:
    """Add what the interactive pieces print beside a photograph."""
    return {**_with_publisher(item), "name": get_site_by_id(item["site"])["name"]}


def render_gallery_page() -> None:
    _page_intro("Gallery", "Old Dubai, before and after the skyline. Drag the line to cross sixty years.")
    _gallery_piece("compare", [_with_source(pair) for pair in LIBRARY["then_now"]])
    photos = [_with_source(photo) for photo in LIBRARY["gallery"]]
    st.markdown("<h2 class='group-title gallery-break'>How well do you know it?</h2>", unsafe_allow_html=True)
    _gallery_piece(
        "guess",
        {
            "photos": [photo for photo in photos if "game" in photo],
            "places": [{"id": site["id"], "name": site["name"]} for site in SITES],
        },
    )
    st.markdown("<h2 class='group-title gallery-break'>The photo wall</h2>", unsafe_allow_html=True)
    _gallery_piece("wall", photos)


def render_timeline_page() -> None:
    _page_intro(
        "Timeline",
        "From this year back to 1587, in the words of the sources.",
    )
    # Each event gets a photograph of its site, a different one each time the site recurs.
    shown = {}
    for i, event in enumerate(reversed(LIBRARY["timeline"])):
        site = get_site_by_id(event["site"])
        photos = site["photos"] or [photo for photo in LIBRARY["gallery"] if photo["site"] == site["id"]]
        photo = photos[shown.get(site["id"], 0) % len(photos)] if photos else None
        shown[site["id"]] = shown.get(site["id"], 0) + 1
        with st.container(key=f"event_{i}"):
            year_col, text_col, plate_col = st.columns([1, 4, 1.6], gap="medium")
            with year_col:
                st.markdown(f"<div class='event-year'>{event['year']}</div>", unsafe_allow_html=True)
            with text_col:
                st.markdown(
                    f"<p class='event-text'>{_quote_html(event)} {_cite_html(event['source'])}</p>",
                    unsafe_allow_html=True,
                )
                _open_site_button(site, f"event_{i}")
            if photo:
                with plate_col:
                    st.markdown(_photo_html(photo, "event-plate"), unsafe_allow_html=True)


def render_glossary_page() -> None:
    _page_intro(
        "Glossary",
        "The words you'll meet in old Dubai, from the wind towers to the pearl trade.",
    )
    entries = "".join(
        f"<div><dt>{html.escape(e['term'])}<span>{html.escape(e['meaning'])}</span></dt>"
        f"<dd>{_quote_html(e)} {_cite_html(e['source'])}</dd></div>"
        for e in LIBRARY["glossary"]
    )
    st.markdown(f"<dl class='glossary'>{entries}</dl>", unsafe_allow_html=True)


def render_visit_page() -> None:
    _page_intro(
        "Plan a visit",
        f"Opening hours and tickets as published, last checked {LIBRARY['checked']}. "
        "Follow the source link to confirm before you travel.",
    )
    places = my_places()
    sites = SITES
    if any(p["wished"] for p in places.values()) and st.toggle("Show only my wishlist"):
        sites = [s for s in SITES if places.get(s["id"], _UNMARKED)["wished"]]

    for title, group in (
        ("Open to visitors", [s for s in sites if _visiting(s) and not _is_closed(s)]),
        ("Closed for renovation", [s for s in sites if _is_closed(s)]),
        ("No published hours", [s for s in sites if not _visiting(s)]),
    ):
        if not group:
            continue
        st.markdown(f"<h2 class='group-title'>{title}</h2>", unsafe_allow_html=True)
        for site in group:
            with st.container(key=f"visit_{site['id']}"):
                name_col, fact_col, mark_col = st.columns([1.3, 1.6, 1.4], gap="medium")
                with name_col:
                    st.markdown(
                        f"<div class='row-name'>{html.escape(site['name'])}</div>"
                        f"<div class='row-place'>{html.escape(site['district'])}</div>",
                        unsafe_allow_html=True,
                    )
                    _open_site_button({**site, "name": "Open dossier"}, f"visit_{site['id']}")
                with fact_col:
                    facts = "".join(
                        f"<div>{_quote_html(f)} {_cite_html(f['source'])}</div>"
                        for f in site["facts"]
                        if f["label"] in ("Visiting", "Tickets")
                    )
                    route = f"https://www.google.com/maps/dir/?api=1&destination={site['lat']},{site['lon']}"
                    st.markdown(
                        f"<div class='row-fact'>{facts}<a href='{html.escape(route, quote=True)}' "
                        "target='_blank' rel='noopener noreferrer'>Directions in Google Maps</a></div>",
                        unsafe_allow_html=True,
                    )
                with mark_col:
                    render_mark_buttons(site["id"], places.get(site["id"], _UNMARKED))


def render_ask_page() -> None:
    intro_col, talk_col = st.columns([1, 2], gap="large")
    with intro_col:
        _page_intro(
            "Ask the archive",
            "Wind towers, pearl diving, coral-stone walls: ask about old Dubai in general. "
            "Every answer names its sources.",
        )
        if st.session_state.chat_history:
            if st.button("New conversation", key="new_chat", help="Start a fresh chat with a new question"):
                save_general_chat()
                st.session_state.chat_history = []
                st.session_state.pop("general_conv_stem", None)
                st.session_state.last_archive_question = ""
                st.rerun()
        st.markdown("<h2 class='group-title'>Saved conversations</h2>", unsafe_allow_html=True)
        if st.session_state.user:
            render_saved_conversations()
        else:
            st.markdown(
                "<p class='map-note'>You're browsing as a guest. Sign in to keep your "
                "conversations and come back to them.</p>",
                unsafe_allow_html=True,
            )
            if st.button("Sign in", key="ask_sign_in"):
                go_to("account")

    with talk_col:
        _render_general_messages(st.session_state.chat_history)
        # A question sent here from another page, such as "Plan a route".
        waiting_question = st.session_state.pop("waiting_question", None)
        if waiting_question:
            answer_general_question(waiting_question)

        q_col, ask_col = st.columns([6, 1], vertical_alignment="bottom")
        with q_col:
            gen_q = st.text_input(
                "Enter your query:",
                placeholder="e.g. Why did Dubai's houses have wind towers?",
                label_visibility="collapsed",
            )
        with ask_col:
            consult = st.button("Ask", key="ask_send_general", width="stretch")
        if consult and gen_q.strip():
            answer_general_question(gen_q)

        chip_cols = st.columns(3)
        for chip_col, text, key in zip(
            chip_cols,
            [
                "What is a barjeel?",
                "Which site is the oldest?",
                "Plan me a heritage drive",
            ],
            ["chip_0", "chip_1", "chip_2"],
        ):
            with chip_col:
                if st.button(text, key=key, width="stretch"):
                    answer_general_question(text)

        st.markdown(
            "<div class='field-label' style='margin-top: 1rem;'>Or identify a building from a photograph</div>",
            unsafe_allow_html=True,
        )
        ph_col, id_col = st.columns([6, 1], vertical_alignment="center")
        with ph_col:
            photo_upload = st.file_uploader(
                "Search by photo",
                type=["jpg", "jpeg", "png", "webp"],
                key="photo_upload",
                label_visibility="collapsed",
            )
        with id_col:
            identify = st.button("Identify", key="photo_go", width="stretch")
        if identify and photo_upload is not None:
            _run_photo_search(photo_upload)


def render_sources_page() -> None:
    _page_intro(
        "Sources",
        "Every description on this site is quoted word for word from these pages, and the "
        f"archive's answers are drawn from them. Last checked {LIBRARY['checked']}.",
    )
    rows = ""
    for source in SOURCES.values():
        about = ", ".join(s["name"] for s in SITES if s["id"] in source["sites"]) or "The pearl trade"
        rows += (
            f"<tr><td>{html.escape(source['publisher'])}</td>"
            f"<td><a href='{html.escape(source['url'], quote=True)}' target='_blank' "
            f"rel='noopener noreferrer'>{html.escape(source['title'])}</a></td>"
            f"<td>{html.escape(about)}</td></tr>"
        )
    st.markdown(
        "<table class='sources-table'><tr><th>Publisher</th><th>Page</th><th>Used for</th></tr>"
        f"{rows}</table>"
        "<p class='page-sub' style='margin-top: 1.6rem;'>Photographs come from Wikimedia Commons and "
        "are credited beside each one. Map positions come from OpenStreetMap, Dubai Culture and UNESCO.</p>",
        unsafe_allow_html=True,
    )


# ------------------------------------------------------------------------------
# Account
# ------------------------------------------------------------------------------
def render_sign_in_page() -> None:
    creating = st.session_state.get("creating_account", False)
    plate_col, panel_col = st.columns([1.1, 1], gap="large", vertical_alignment="center")
    with plate_col:
        st.markdown(
            _plate_html(get_site_by_id("al-fahidi-historical-neighbourhood")["gallery"][1], "sign-in-plate"),
            unsafe_allow_html=True,
        )
    with panel_col, st.container(key="sign_in_panel"):
        waiting = st.session_state.get("waiting_mark")
        reason = (
            f"You'll be able to save {get_site_by_id(waiting[0])['name']} and come back to it."
            if waiting
            else "Keep your wishlist, the places you've visited and your conversations in one place."
        )
        st.markdown(
            f"<h1 class='sign-in-title'>{'Create your account' if creating else 'Sign in to Athar'}</h1>"
            f"<p class='sign-in-sub'>{html.escape(reason)}</p>",
            unsafe_allow_html=True,
        )

        if _google_is_set_up():
            if st.button("Continue with Google", key="provider_google", width="stretch"):
                st.login("google")
            st.markdown("<div class='sign-in-or'>or</div>", unsafe_allow_html=True)
        elif "//localhost" in (st.context.url or ""):
            # Only the person running the site on their own computer sees this.
            st.caption(
                "Google sign-in isn't switched on yet. "
                "The steps are in `.streamlit/secrets.example.toml`."
            )

        if creating:
            with st.form("create_form", border=False):
                name = st.text_input("Your name", key="create_display").strip()
                username = st.text_input("Username", key="create_name").strip().lower()
                password = st.text_input("Password", type="password", key="create_password")
                st.caption(
                    f"At least {accounts.MIN_PASSWORD} characters. Keep a note of it: "
                    "a forgotten password can't be recovered."
                )
                if st.form_submit_button("Create account", width="stretch"):
                    problem = accounts.create_account(username, password)
                    if problem is None:
                        accounts.open_profile(username, name)
                        _sign_in(username)
                    st.error(problem)
        else:
            with st.form("sign_in_form", border=False):
                username = st.text_input("Username", key="sign_in_name").strip().lower()
                password = st.text_input("Password", type="password", key="sign_in_password")
                if st.form_submit_button("Sign in", width="stretch"):
                    if accounts.check_password(username, password):
                        _sign_in(username)
                    st.error("That username and password don't match. Check both and try again.")

        if st.button(
            "Already have an account? Sign in" if creating else "New here? Create an account",
            key="switch_mode",
            width="stretch",
        ):
            st.session_state.creating_account = not creating
            st.rerun()


def render_account_page() -> None:
    profile = accounts.open_profile(st.session_state.user)
    places = my_places()
    wished = [s for s in SITES if places.get(s["id"], _UNMARKED)["wished"]]
    visited = sorted(
        (s for s in SITES if places.get(s["id"], _UNMARKED)["visited"]),
        key=lambda s: places[s["id"]]["visited"],
        reverse=True,
    )

    with st.container(key="passport_top", horizontal=True, horizontal_alignment="right"):
        if st.button("Sign out", key="sign_out"):
            sign_out()
    st.markdown(_passport_book_html(profile, visited, wished), unsafe_allow_html=True)

    passport, wishlist, journal, talks, settings = st.tabs(
        ["Passport", "Wishlist", "Places visited", "Conversations", "Settings"]
    )
    with passport:
        _render_passport(places, wished)
    with wishlist:
        _render_wishlist(wished, places)
    with journal:
        _render_journal(visited, places)
    with talks:
        render_saved_conversations()
    with settings:
        _render_settings(profile)


def _machine_line(text: str) -> str:
    """Text as a passport's machine-readable zone writes it: A to Z, 0 to 9 and <."""
    return re.sub(r"[^A-Z0-9<]", "<", text.upper())[:44].ljust(44, "<")


def _passport_book_html(profile: dict, visited: list, wished: list) -> str:
    """The open passport: its green cover on the left, the holder's details on the right."""
    esc = html.escape
    *given, surname = profile["name"].split() or ["Visitor"]
    number = "AT" + hashlib.sha256(st.session_state.user.encode()).hexdigest()[:7].upper()
    finds = my_finds()
    drives_done = sum(_stops_found(drive, finds) == len(drive["stops"]) for drive in LIBRARY["drives"])
    joined = profile["joined"]
    fields = [
        ("Type", "P"),
        ("Code", "ATH"),
        ("Passport no.", number),
        ("Surname", surname),
        ("Given names", " ".join(given) or "—"),
        ("Member since", f"{joined:%d %b %Y}"),
        ("Sites visited", f"{len(visited)} of {len(SITES)}"),
        ("On wishlist", str(len(wished))),
        ("Drives completed", f"{drives_done} of {len(LIBRARY['drives'])}"),
    ]
    rows = "".join(f"<div><dt>{esc(label)}</dt><dd>{esc(value)}</dd></div>" for label, value in fields)
    initials = "".join(word[0] for word in profile["name"].split()[:2]).upper() or "A"
    mrz = (
        esc(_machine_line(f"P<ATH{surname}<<{'<'.join(given)}"))
        + "<br>"
        + esc(_machine_line(f"{number}<{len(visited):02d}{drives_done:02d}<{joined:%y%m%d}<DUBAI"))
    )
    return (
        "<div class='pp-book'>"
        "<div class='pp-cover'><div class='pp-emblem'></div>"
        "<div class='pp-ar' lang='ar'>أثر</div><div class='pp-word'>Athar</div>"
        "<div class='pp-kind'>Heritage Passport</div><div class='pp-city'>Old Dubai</div></div>"
        "<div class='pp-data'><div class='pp-head'><span>Heritage Passport</span><span>Athar · Dubai</span></div>"
        f"<div class='pp-body'><div class='pp-photo'>{esc(initials)}</div><dl class='pp-fields'>{rows}</dl></div>"
        f"<div class='pp-mrz'>{mrz}</div></div>"
        "</div>"
    )


# Each visited site gets a differently shaped, coloured and tilted stamp.
_STAMP_SHAPES = ("round", "rect", "oval", "rect")
_STAMP_TILTS = (-8, 5, -3, 9, -11, 4, -6, 7, -2, 10)


def _render_passport(places: dict, wished: list) -> None:
    """One page per site and per drive, stamped once it has been visited or finished."""
    esc = html.escape
    pages = ""
    for n, site in enumerate(SITES):
        date = places.get(site["id"], _UNMARKED)["visited"]
        if date:
            stamp = (
                f"<div class='visa {_STAMP_SHAPES[n % 4]} ink{n % 4}' style='--tilt: {_STAMP_TILTS[n % 10]}deg'>"
                f"<span class='visa-top'>Athar · Dubai</span>"
                f"<span class='visa-name'>{esc(site['name'])}</span>"
                f"<span class='visa-ar' lang='ar'>{esc(site['arabicName'])}</span>"
                f"<span class='visa-date'>{_day(date)}</span></div>"
            )
        else:
            stamp = "<div class='visa empty'>Not yet<br>stamped</div>"
        pages += (
            f"<div class='page-stamp{' been' if date else ''}'><div class='no'>{site['no']}</div>"
            f"<div class='name'>{esc(site['name'])}</div>{stamp}</div>"
        )
    finds = my_finds()
    for drive in LIBRARY["drives"]:
        done, total = _stops_found(drive, finds), len(drive["stops"])
        stamp = (
            "<div class='visa oval ink2' style='--tilt: -7deg'><span class='visa-top'>Athar</span>"
            "<span class='visa-name'>Drive complete</span></div>"
            if done == total
            else f"<div class='visa empty'>{done} of {total}<br>stops found</div>"
        )
        pages += (
            f"<div class='page-stamp drive{' been' if done == total else ''}'><div class='no'>Drive</div>"
            f"<div class='name'>{esc(drive['title'])}</div>{stamp}</div>"
        )
    st.markdown(
        f"<h2 class='group-title'>Stamps</h2><div class='passport'>{pages}</div>", unsafe_allow_html=True
    )

    # Suggest somewhere open they haven't been, from their wishlist if possible.
    unseen = [s for s in SITES if not places.get(s["id"], _UNMARKED)["visited"]]
    suggestion = next((s for s in [*wished, *unseen] if not _is_closed(s)), None)
    if suggestion:
        st.markdown(
            f"<h2 class='group-title'>{'Next on your list' if suggestion in wished else 'Where to next'}</h2>"
            f"<p class='entry-blurb'>{_quote_html(suggestion['lede'])} "
            f"{_cite_html(suggestion['lede']['source'])}</p>",
            unsafe_allow_html=True,
        )
        _open_site_button(suggestion, "next_stop")


def _render_wishlist(wished: list, places: dict) -> None:
    if not wished:
        st.caption("Nothing here yet. Open a site and press “Add to wishlist”.")
        return
    if st.button("Plan a route through these", key="plan_route"):
        names = ", ".join(s["name"] for s in wished)
        st.session_state.waiting_question = f"Plan me a heritage day that visits {names}."
        go_to("ask")
    for site in wished:
        with st.container(key=f"mine_wish_{site['id']}"):
            name_col, fact_col, mark_col = st.columns([1.3, 1.6, 1.4], gap="medium")
            with name_col:
                _site_heading(site)
            with fact_col:
                hours = _visiting(site)
                if hours:
                    st.markdown(
                        f"<div class='row-fact'>{_quote_html(hours)} {_cite_html(hours['source'])}</div>",
                        unsafe_allow_html=True,
                    )
            with mark_col:
                render_mark_buttons(site["id"], places[site["id"]])


def _render_journal(visited: list, places: dict) -> None:
    if not visited:
        st.caption("No visits yet. Open a site and press “Mark as visited”.")
    for site in visited:
        place = places[site["id"]]
        with st.container(key=f"mine_seen_{site['id']}"):
            name_col, note_col = st.columns([1, 2], gap="medium")
            with name_col:
                _site_heading(site)
            with note_col, st.form(f"journal_{site['id']}", border=False):
                date = st.date_input(
                    "Date visited", value=place["visited"], max_value=datetime.date.today(), format="DD/MM/YYYY"
                )
                note = st.text_area(
                    "Your notes", value=place["note"], max_chars=2000, placeholder="What do you want to remember?"
                )
                save_col, remove_col = st.columns(2)
                if save_col.form_submit_button("Save", width="stretch"):
                    mark_place(site["id"], visited=date, note=note)
                if remove_col.form_submit_button("Remove visit", width="stretch", type="tertiary"):
                    mark_place(site["id"], visited=None, note="")


def _site_heading(site) -> None:
    st.markdown(
        f"<div class='row-name'>{html.escape(site['name'])}</div>"
        f"<div class='row-place'>{html.escape(site['district'])}</div>",
        unsafe_allow_html=True,
    )
    _open_site_button({**site, "name": "Open dossier"}, f"mine_{site['id']}")


def _render_settings(profile: dict) -> None:
    user = st.session_state.user
    name_col, password_col = st.columns(2, gap="large")
    with name_col:
        with st.form("rename_form", border=False):
            name = st.text_input("Your name", value=profile["name"], max_chars=60).strip()
            if st.form_submit_button("Save name") and name:
                accounts.rename(user, name)
                st.rerun()
    with password_col:
        if profile["has_password"]:
            with st.form("password_form", border=False, clear_on_submit=True):
                current = st.text_input("Current password", type="password")
                new = st.text_input("New password", type="password")
                if st.form_submit_button("Change password"):
                    problem = accounts.change_password(user, current, new)
                    if problem:
                        st.error(problem)
                    else:
                        st.success("Password changed.")
        else:
            st.caption("You sign in with Google, so there's no password to manage here.")

    with st.expander("Delete this account"):
        st.caption("This removes your profile, wishlist, visits, notes and saved conversations for good.")
        sure = st.checkbox("I understand this can't be undone")
        if st.button("Delete my account", disabled=not sure):
            shutil.rmtree(_my_convs())
            accounts.delete_account(user)
            sign_out()


# ==============================================================================
# 8. SHOW THE CURRENT PAGE
# ==============================================================================
address = {"page": st.session_state.view}
if st.session_state.view == "site":
    address["site"] = st.session_state.active_site_id
if st.query_params.to_dict() != address:
    st.query_params.from_dict(address)

if st.session_state.view == "cover":
    render_cover()
else:
    render_masthead()
    {
        "map": render_map_page,
        "site": render_site_page,
        "drives": render_drives_page,
        "gallery": render_gallery_page,
        "timeline": render_timeline_page,
        "glossary": render_glossary_page,
        "visit": render_visit_page,
        "ask": render_ask_page,
        "sources": render_sources_page,
        "account": render_account_page if st.session_state.user else render_sign_in_page,
    }[st.session_state.view]()
    st.markdown(
        "<p class='archive-footer'>Athar is an independent digital heritage archive. "
        f"Descriptions are quoted from the linked sources, last checked {LIBRARY['checked']}. "
        "Photographs are from Wikimedia Commons.</p>",
        unsafe_allow_html=True,
    )
render_sign_in_cookie()
