"""How the archive answers a question, one step at a time: convert, store,
retrieve, answer.

Everything it knows comes from heritage_sources.json: passages copied word for
word from official and published pages. Read this file top-to-bottom and you'll
understand how Retrieval-Augmented Generation works here.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlparse

import streamlit as st

import chromadb
from chromadb.utils.embedding_functions import DefaultEmbeddingFunction
from dotenv import load_dotenv
from groq import APIConnectionError, APIError, Groq, RateLimitError
from pypdf import PdfReader

HERE = Path(__file__).parent

# Load environment variables from the .env file beside this one, wherever the
# site is started from.
load_dotenv(HERE / ".env")

CHROMA_PATH = str(HERE / "chroma_db")
# Tried in order. Groq gives each model its own allowance, so when the first is
# used up the second answers straight away. Qwen goes first because it keeps closer
# to the sources. (gpt-oss-20b got facts wrong here.)
CHAT_MODELS = [
    ("qwen/qwen3.8-27b", {"reasoning_effort": "none"}),
    ("openai/gpt-oss-120b", {"reasoning_effort": "low"}),
]
SOURCES_FILE = Path(__file__).parent / "heritage_sources.json"

# When the stored passages can't answer, the web search only accepts pages from
# these publishers: government and UNESCO sites, museums, and UAE newspapers.
TRUSTED_SITES = [
    "dubaiculture.gov.ae",
    "mediaoffice.ae",
    "dm.gov.ae",
    "whc.unesco.org",
    "wam.ae",
    "jumeirahmosque.ae",
    "thenationalnews.com",
    "gulfnews.com",
]

# How many characters of passages go with each question. Groq limits how much text
# a key can send per minute, so more here means fewer questions answered.
MAX_CONTEXT = 4500

# Words the model replies with when an answer needs no sources or can't be given.
NO_ANSWER_MARKER = "NO_ANSWER"
CHAT_MARKER = "CHAT:"

# Global lazy Groq client
_groq_client = None


def get_groq_client() -> Groq:
    """Lazy initialize Groq client so importing rag.py doesn't crash if the key isn't loaded."""
    global _groq_client
    if _groq_client is None:
        try:
            api_key = st.secrets["GROQ_API_KEY"]
        except Exception:
            api_key = os.environ.get("GROQ_API_KEY", "")
        if not api_key:
            raise ValueError(
                "GROQ_API_KEY environment variable is missing. "
                "Ensure your .env file contains GROQ_API_KEY=your_key."
            )
        # No silent retries: waiting out a limit inside the client can take a minute.
        _groq_client = Groq(api_key=api_key, max_retries=0, timeout=20)
    return _groq_client


# Chroma's default local embedding model converts text into meaning-based numbers.
_embedding_model = DefaultEmbeddingFunction()

# ChromaDB lives on disk so the stored passages survive restarts.
_client = chromadb.PersistentClient(path=CHROMA_PATH)


# --- Step 1: CONVERT - turn text into a list of numbers (an "embedding") ---

def embed_text(text: str) -> list[float]:
    """Use Chroma's local embedding model to turn text into meaning-based numbers.

    Two similar-meaning sentences become two similar lists of numbers.
    That's the whole trick.
    """
    return [float(x) for x in _embedding_model([text])[0]]


# Loading the model takes a second or two, so do it before anyone asks anything.
_background = ThreadPoolExecutor(max_workers=4)
_background.submit(embed_text, "warm up")


# --- Step 2: STORE - put every passage + its embedding into ChromaDB ---

def _library() -> dict:
    return json.loads(SOURCES_FILE.read_text(encoding="utf-8"))


def _fingerprint(contents) -> str:
    return hashlib.sha256(json.dumps(contents).encode()).hexdigest()[:16]


@st.cache_resource(show_spinner=False)
def _index(sources: dict):
    """Return the collection, building it if the passages changed.

    The collection's name carries a fingerprint of the passages, so editing
    heritage_sources.json is all it takes to refresh what the archive knows.
    """
    name = "sources_" + _fingerprint(sources)
    passages = [(key, text) for key, s in sources.items() for text in s["passages"]]

    collection = _client.get_or_create_collection(name=name)
    if collection.count() < len(passages):
        collection.upsert(
            ids=[str(i) for i in range(len(passages))],
            documents=[text for _, text in passages],
            # The page title is embedded too, so "it was built in..." still
            # matches a question that names the building.
            embeddings=[embed_text(f"{sources[k]['title']}. {t}") for k, t in passages],
            metadatas=[{"source": key} for key, _ in passages],
        )
        for old in _client.list_collections():
            if old.name.startswith("sources_") and old.name != name:
                _client.delete_collection(old.name)
    return collection


# --- Step 3: RETRIEVE - given a question, find the most relevant passages ---

def _stems(text: str) -> set[str]:
    """The longer words, cut to five letters so "towers" also matches "tower"."""
    return {word[:5] for word in re.findall(r"[^\W\d_]{4,}", text.lower())}


def _match_words(question: str, sources: dict) -> list[tuple[str, int]]:
    """Return the (source, passage number) of the 3 passages sharing the rarest words.

    Embeddings catch the meaning but can miss the one word that matters, such as
    "narrow" in "why were the lanes in old Dubai so narrow?".
    """
    passages = [
        (key, at, _stems(text))
        for key, source in sources.items()
        for at, text in enumerate(source["passages"])
    ]
    weight = {}
    for stem in _stems(question):
        found_in = sum(stem in stems for _, _, stems in passages)
        if 0 < found_in <= 15:  # a word in lots of passages says nothing
            weight[stem] = 1 / found_in
    scored = [(sum(weight.get(s, 0) for s in stems), key, at) for key, at, stems in passages]
    return [(key, at) for score, key, at in sorted(scored, reverse=True)[:3] if score]


def retrieve(question: str, site_id: str = None, previous: str = "") -> list[dict]:
    """Return the sources that best match, each with its matching passages.

    `previous` is the visitor's last question and the start of its answer, so a
    follow-up such as "who built it?" is searched with what "it" refers to.
    """
    sources = _library()["sources"]
    collection = _index(sources)

    searches = [(question, 5, None)]
    if previous:
        searches.append((f"{previous} {question}", 3, None))
    about_site = [key for key, s in sources.items() if site_id in s["sites"]]
    if about_site:
        searches.append((question, 4, {"source": {"$in": about_site}}))

    matches = []
    for text, k, where in searches:
        results = collection.query(
            query_embeddings=[embed_text(text)], n_results=k, where=where
        )
        for document, metadata in zip(results["documents"][0], results["metadatas"][0]):
            at = sources[metadata["source"]]["passages"].index(document)
            matches.append((metadata["source"], at))
    matches += _match_words(question, sources)
    # A page often names its subject in one paragraph and explains it in the next,
    # so if there's room, add the passages either side of each match.
    matches += [(key, at + step) for key, at in matches for step in (-1, 1)]

    found, length = {}, 0
    for key, at in matches:
        passages = sources[key]["passages"]
        if not 0 <= at < len(passages) or at in found.get(key, ()):
            continue
        length += len(passages[at])
        if length > MAX_CONTEXT:
            break
        found.setdefault(key, set()).add(at)

    return [
        {
            "label": f"{sources[key]['publisher']}: {sources[key]['title']}",
            "url": sources[key]["url"],
            "text": "\n".join(
                text for i, text in enumerate(sources[key]["passages"]) if i in wanted
            ),
        }
        for key, wanted in found.items()
    ]


def search_trusted_web(question: str) -> list[dict]:
    """Search the web, keeping only pages from the trusted publishers."""
    try:
        from ddgs import DDGS

        only = " OR ".join(f"site:{site}" for site in TRUSTED_SITES)
        # Some of the engines it asks are slow, and a visitor is waiting.
        search = _background.submit(
            DDGS(timeout=4).text, f"{question} Dubai ({only})", max_results=12
        )
        results = search.result(timeout=4)
    except Exception:  # no results, too slow, rate limited or offline
        return []

    hits = []
    for result in results:
        url = result.get("href") or ""
        host = urlparse(url).hostname or ""
        if any(host == site or host.endswith("." + site) for site in TRUSTED_SITES):
            # Search titles can arrive with other results' titles run together.
            title = result["title"].split(" - ")[0].split(" | ")[0][:90]
            hits.append(
                {"label": f"{host.removeprefix('www.')}: {title}", "url": url, "text": result["body"]}
            )
    return hits[:5]


# --- Step 4: ANSWER - combine passages + question, send to Groq ---

SYSTEM_PROMPT = """You are the guide to Athar, a digital archive of Dubai's heritage. Talk with visitors like a warm, knowledgeable museum guide standing beside them.

Style:
- Answer the question in your first sentence, then tell the story around it: who, when, why, how it worked. Usually two short paragraphs, 90 to 150 words.
- Use contractions, "you", and plain words: "kept the rooms cool", not "provided passive cooling". Mix short and long sentences, and let each one follow from the last. Never write "showcases", "reflects", "serves as" or "is a testament to".
- No lists, headings, greetings or filler. If the visitor wants a drive or a route, plan it yourself: name the stops in order, with one interesting thing about each. Don't mention "sources" or "passages".
- Follow the conversation: "it" is whatever you were both just discussing.

Truth:
- Say only what the numbered sources say. Add nothing from your own knowledge or imagination: no atmosphere, directions, distances, causes or neighbours that a source doesn't state. What a source says about one place is only true of that place.
- End every sentence with the number of the source it came from, like this: It went up in 1902, when the old tower stopped being lived in [1]. Use [1][3] for two.
- If sources disagree, say so. Comparing dates is fine.
- If they touch the subject without fully answering, share what they do say, and mention in a few words what "the archive" doesn't cover. Reply with only NO_ANSWER if the subject isn't in them at all.
- If the visitor is only saying hello or thanks, reply in one sentence starting with CHAT:. Never use CHAT: when they've asked for something."""

# Questions that need to know where everything is and what's open or costs money.
ROUTE_WORDS = re.compile(
    r"\b(walk|drive|route|park|plan|day|visit|itinerary|tour|near|closest|open|closed|hours|where|which"
    r"|free|price|cost|ticket|fee|entry|enter)", re.I
)

NOT_FOUND_REPLY = (
    "I couldn't find that in the archive or on the official sites I check, so I'd "
    "rather not guess. Try asking me about one of the ten sites on the map, how wind "
    "towers worked, building with coral stone, or the pearl trade."
)


def _generate(messages: list[dict]) -> str:
    """Return the model's reply, moving to the next model if one is unavailable."""
    global _groq_client
    for attempt in range(3):
        waits = []
        for model, options in CHAT_MODELS:
            try:
                completion = get_groq_client().chat.completions.create(
                    model=model, messages=messages, temperature=0.3, max_tokens=450, **options
                )
            except APIError as error:
                last_error = error
                if isinstance(error, APIConnectionError):
                    # A connection left open by a long-running server can go stale;
                    # start a fresh one for the next try.
                    _groq_client = None
                if isinstance(error, RateLimitError):
                    waits.append(float(error.response.headers.get("retry-after", 60)))
                continue
            reply = (completion.choices[0].message.content or "").strip()
            if reply:
                return reply
        # Every model is busy. The limit per minute clears within seconds, so wait
        # for it; the limit per day takes far longer, so give up on that one.
        if waits and min(waits) <= 20:
            time.sleep(min(waits) + 0.5)
        else:
            break
    raise last_error


# Where one sentence ends and the next begins, stepping over "Mr. Matar", "H.H. Sheikh"
# and the mosque's motto, "Open Doors. Open Minds."
SENTENCE_BREAK = re.compile(
    r"(?<!\bDoors\.)(?<!\bMr\.)(?<!\bDr\.)(?<!\bH\.[HE]\.)(?:(?<=[.!?])|(?<=[.!?][\"”’]))\s+(?=[A-Z\"“‘])"
)
# Saying what isn't known, or that a place is shut, doesn't need a source number.
NEEDS_NO_SOURCE = re.compile(
    r"(n't|not|no)\b.*\b(say|mention|cover|know|find|give|record|detail)|closed|renovation|Drives tab", re.I
)


def _drop_unsupported(answer: str, hits: list[dict], places: str) -> str:
    """Remove sentences with no source, or with a number their sources don't give."""
    paragraphs = []
    for paragraph in re.split(r"\n\s*\n", answer):
        kept = []
        for sentence in SENTENCE_BREAK.split(paragraph.strip()):
            cited = [hits[int(n) - 1] for n in re.findall(r"\[(\d+)\]", sentence)]
            evidence = places + " ".join(f"{h['label']} {h['text']}" for h in cited)
            numbers = re.findall(r"\d{2,}", re.sub(r"\[\d+\]", "", sentence).replace(",", ""))
            if (cited or NEEDS_NO_SOURCE.search(sentence)) and all(
                n in evidence.replace(",", "") for n in numbers
            ):
                kept.append(sentence)
        if kept:
            paragraphs.append(" ".join(kept))
    return "\n\n".join(paragraphs)


def _keep_cited(answer: str, hits: list[dict]) -> tuple[str, list[dict]]:
    """Renumber the citations in reading order and return only the sources cited."""
    # The model sometimes writes 【1】 or [1, 2] instead of [1][2].
    answer = re.sub(r"【\s*(\d+)[^】]*】", r"[\1]", answer)
    answer = re.sub(
        r"\[(\d+(?:\s*,\s*\d+)+)\]",
        lambda m: "".join(f"[{n}]" for n in re.findall(r"\d+", m.group(1))),
        answer,
    )
    order = []

    def renumber(match):
        n = int(match.group(1))
        if not 1 <= n <= len(hits):
            return ""
        if n not in order:
            order.append(n)
        return f"[{order.index(n) + 1}]"

    answer = re.sub(r"\[(\d+)\]", renumber, answer)
    # "...in 1787 . [1]" reads better as "...in 1787 [1]."
    answer = re.sub(r"\s*([.,،])\s*((?:\[\d+\])+)\.?", r" \2\1", answer)
    return answer, [hits[n - 1] for n in order]


def _with_opening_hours(hits: list[dict], library: dict) -> list[dict]:
    """Add each site's opening hours, under the page they were published on."""
    by_url = {hit["url"]: dict(hit) for hit in hits}
    for site_id, site in library["sites"].items():
        for fact in site["facts"]:
            if fact["label"] in ("Visiting", "Tickets"):
                source = library["sources"][fact["source"]]
                hit = by_url.setdefault(
                    source["url"],
                    {
                        "label": f"{source['publisher']}: {source['title']}",
                        "url": source["url"],
                        "text": "",
                    },
                )
                hit["text"] += f"\n{fact['label']}, {site_id.replace('-', ' ')}: {fact['text']}"
    return list(by_url.values())


def _answer_from(hits: list[dict], question: str, history: list[dict], site_id: str = None):
    """Return (answer, sources), or None if these sources can't answer."""
    library = _library()
    places = ""
    if ROUTE_WORDS.search(question):
        hits = _with_opening_hours(hits, library)
        places = (
            "Where each site is (no source number needed). Bur Dubai and Deira are on opposite "
            "banks of the creek; Jumeirah is a drive away. Leave closed sites out of a drive, and "
            "say so:\n"
            + "\n".join(
                f"- {site_id.replace('-', ' ')}: {site['district']}"
                for site_id, site in library["sites"].items()
            )
            + "\nReady-made drives, with car parks, on this site's Drives tab, worth mentioning if one fits:\n"
            + "\n".join(
                f"- {drive['title']}: {', then '.join(stop['name'] for stop in drive['stops'])}"
                for drive in library["drives"]
            )
            + "\n\n"
        )
    numbered = "\n\n".join(
        f"[{i}] {hit['label']}\n{hit['text']}" for i, hit in enumerate(hits, 1)
    )
    looking_at = (
        f"The visitor is on the page about {site_id.replace('-', ' ')}, so \"this\" and \"it\" "
        "mean that place.\n"
        if site_id
        else ""
    )
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        *history,
        {
            "role": "user",
            "content": (
                f"Sources:\n{numbered}\n\n{places}{looking_at}Visitor's question: {question}\n\n"
                "Remember: contractions, plain words, and a source number on every sentence. If the "
                "sources mention the subject but don't settle the question, share what they do say "
                "about it and what they leave out, and don't reply NO_ANSWER. If asked for a drive or a walk, "
                "give the stops now."
            ),
        },
    ]
    reply = _generate(messages)
    if NO_ANSWER_MARKER in reply:
        return None
    if reply.startswith(CHAT_MARKER):
        return reply.removeprefix(CHAT_MARKER).strip(), []
    answer, cited = _keep_cited(reply, hits)
    answer, cited = _keep_cited(_drop_unsupported(answer, cited, places), cited)
    # Information without a source is never shown.
    return (answer, [{"label": h["label"], "url": h["url"]} for h in cited]) if cited else None


class _NotInArchive(Exception):
    """Raised instead of returned, because only returned answers are remembered."""


@st.cache_data(show_spinner=False, persist="disk", max_entries=500)
def _first_answer(question: str, site_id: str | None, fingerprint: str):
    """Answer an opening question from the archive, remembering it for next time.

    `fingerprint` is only there so that editing the passages or this file clears
    the memory.
    """
    result = _answer_from(retrieve(question, site_id), question, [], site_id)
    if result is None:
        raise _NotInArchive
    return result


def answer_with_sources(
    question: str,
    site_id: str = None,
    history: list[dict] = None,
) -> tuple[str, list[dict]]:
    """Answer from the stored passages, then from trusted sites on the web.

    Returns (answer, sources). Numbers like [1] in the answer point at positions
    in `sources`. An answer with no sources is small talk or "not found".
    """
    # Citation numbers belong to the turn they were written in, so drop old ones.
    recent = [
        {"role": m["role"], "content": re.sub(r"\[\d+\]", "", m["content"])[:700]}
        for m in (history or [])[-4:]
    ]
    if recent:
        previous = " ".join(m["content"][:200] for m in recent[-2:])
        result = _answer_from(retrieve(question, site_id, previous), question, recent, site_id)
    else:
        version = _fingerprint([_library()["sources"], Path(__file__).read_text(encoding="utf-8")])
        try:
            result = _first_answer(question.strip(), site_id, version)
        except _NotInArchive:
            result = None
    if result is None:
        web_hits = search_trusted_web(question)
        result = _answer_from(web_hits, question, recent, site_id) if web_hits else None
    return result or (NOT_FOUND_REPLY, [])


# --- Helpers for the UI ---

def read_pdf(file) -> str:
    reader = PdfReader(file)
    pages = []

    for page in reader.pages:
        text = page.extract_text() or ""
        pages.append(text)

    return "\n\n".join(pages)


def read_txt(file) -> str:
    raw = file.read()

    if isinstance(raw, bytes):
        return raw.decode(
            "utf-8",
            errors="ignore",
        )

    return raw


def extract_text_from_upload(uploaded_file) -> str:
    """Dispatch on extension and return the raw text of a .pdf or .txt upload."""
    name = uploaded_file.name.lower()

    if name.endswith(".pdf"):
        return read_pdf(uploaded_file)

    if name.endswith(".txt"):
        return read_txt(uploaded_file)

    raise ValueError(
        f"Unsupported file type: {uploaded_file.name}"
    )


MAX_FILE_MB = 2
MAX_FILES = 5


def file_too_big(uploaded_file) -> bool:
    size_mb = uploaded_file.size / (1024 * 1024)
    return size_mb > MAX_FILE_MB