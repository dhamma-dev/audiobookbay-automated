"""
Audiobookshelf match spike -- an eval CLI, safe to delete.

Pulls your Audiobookshelf library, scrapes a real Sktorrent.eu search, and
prints how well each SKT result matches something you already own -- so we can
judge precision/recall on YOUR data before committing to any UI.

Run it inside the running container so it reuses the app's Tor and .env:

    docker compose exec sktorrent-automated \
        python abs_match_spike.py "cradle" "land fit for heroes"

Offline logic check (no ABS or SKT needed):

    docker compose exec sktorrent-automated python abs_match_spike.py --selftest

Environment (add ABS_* to your .env):
    ABS_URL          e.g. https://audiobooks.example.com   (required for live runs)
    ABS_TOKEN        Audiobookshelf API token (Settings -> Users -> your user)
    ABS_LIBRARY_ID   optional; defaults to the first "book" library
    SKT_USERNAME     required for live runs (shared tracker account)
    SKT_PASSWORD     required for live runs (or SKT_UID + SKT_PASS cookies)
"""

import os
import sys
import requests

from skt import matching as abs_match
from skt.config import Config
from skt.scraper import Scraper

# .strip() guards against trailing spaces/newlines in .env values, which would
# otherwise produce an invalid URL like "http://host:8080 /api/libraries".
ABS_URL = (os.getenv("ABS_URL") or "").strip().rstrip("/")
ABS_TOKEN = (os.getenv("ABS_TOKEN") or "").strip()
ABS_LIBRARY_ID = (os.getenv("ABS_LIBRARY_ID") or "").strip()

TIER_MARK = {abs_match.STRONG: "✓ STRONG", abs_match.MAYBE: "~ maybe ", abs_match.NONE: "· none  "}


# --- Audiobookshelf ----------------------------------------------------------
def _abs_get(path, **params):
    r = requests.get(f"{ABS_URL}{path}", headers={"Authorization": f"Bearer {ABS_TOKEN}"},
                     params=params, timeout=30)
    r.raise_for_status()
    return r.json()


def pick_library():
    if ABS_LIBRARY_ID:
        return ABS_LIBRARY_ID, ABS_LIBRARY_ID
    libs = _abs_get("/api/libraries").get("libraries", [])
    for lib in libs:
        if lib.get("mediaType") == "book":
            return lib["id"], lib.get("name", lib["id"])
    if libs:
        return libs[0]["id"], libs[0].get("name", libs[0]["id"])
    raise SystemExit("No Audiobookshelf libraries found.")


def load_library(library_id):
    """Return a list of {title, author, series:[(name,seq)], asin, isbn}."""
    items, page, limit = [], 0, 500
    while True:
        data = _abs_get(f"/api/libraries/{library_id}/items", limit=limit, page=page)
        results = data.get("results", [])
        for it in results:
            md = (it.get("media") or {}).get("metadata") or {}
            authors = md.get("authors") or []
            author = md.get("authorName") or ", ".join(a.get("name", "") for a in authors)
            series = [(s.get("name"), s.get("sequence")) for s in (md.get("series") or [])]
            items.append({
                "title": md.get("title") or "",
                "author": author,
                "series": series,
                "asin": md.get("asin") or "",
                "isbn": md.get("isbn") or "",
                "language": md.get("language") or "",
            })
        if len(results) < limit or (data.get("total") and len(items) >= data["total"]):
            break
        page += 1
    return items


# --- Sktorrent.eu (uses the app's logged-in scraper) -------------------------
def _session():
    """Direct requests session; set USE_TOR=true + a local Tor to route."""
    s = requests.Session()
    if Config.from_env({}).use_tor:
        proxy = "socks5h://127.0.0.1:9050"
        s.proxies = {"http": proxy, "https": proxy}
        print("  (routing SKT through Tor on 127.0.0.1:9050)")
    else:
        print("  (scraping SKT DIRECTLY, your real IP is exposed)")
    return s


def search_skt(session, query, max_pages=2):
    config = Config.from_env({})
    scraper = Scraper(config, outbound=None)
    books = scraper.search(query, max_pages=max_pages, sess=session) or []
    results = []
    for book in books:
        raw = book["title"]
        title, author = abs_match.split_title_author(raw)
        results.append({"raw": raw, "title": title, "author": author,
                        "language": book.get("language", "")})
    return results


# --- Reporting ---------------------------------------------------------------
def run_query(session, library, query):
    print(f"\n=== '{query}' ===")
    hits = search_skt(session, query)
    if not hits:
        print("  no SKT results")
        return 0, 0, 0
    counts = {abs_match.STRONG: 0, abs_match.MAYBE: 0, abs_match.NONE: 0}
    for skt in hits:
        tier, score, item, reason = abs_match.best_match(skt, library)
        counts[tier] += 1
        label = TIER_MARK[tier]
        left = skt["raw"][:58].ljust(58)
        if item:
            right = f"-> {item['title']} / {item['author']}  [{score:.2f}; {reason}]"
        else:
            right = f"[{reason}]"
        print(f"  {label}  {left}  {right}")
    print(f"  -- {counts[abs_match.STRONG]} strong, {counts[abs_match.MAYBE]} maybe, "
          f"{counts[abs_match.NONE]} none of {len(hits)}")
    return counts[abs_match.STRONG], counts[abs_match.MAYBE], counts[abs_match.NONE]


# --- Offline self-test (demonstrates the matcher without ABS/SKT) ------------
def selftest():
    def item(title, author, series=None, language="English"):
        return {"title": title, "author": author, "series": series or [],
                "asin": "", "isbn": "", "language": language}

    library = [
        item("The Steel Remains", "Richard K. Morgan", [("A Land Fit for Heroes", "1")]),
        item("Unsouled", "Will Wight", [("Cradle", "1")]),
        item("The Gathering Storm", "Robert Jordan", [("The Wheel of Time", "12")]),
        item("The Sandman", "Neil Gaiman, Dirk Maggs"),
        item("He Who Fights with Monsters 10", "Travis Deverell Shirtaloon",
             [("He Who Fights with Monsters", "10")]),
        item("No Man's Land", "Richard K. Morgan"),
    ]
    cases = [
        ("The Steel Remains (A Land Fit for Heroes #1) - Richard K. Morgan", "STRONG (title+author+series)"),
        ("Unsouled - Cradle Book 1 - Will Wight [Unabridged M4B]", "STRONG (noise stripped)"),
        ("The Gathering Storm - Kim Fielding", "NONE (same title, WRONG author -> rejected)"),
        ("The Steel Remains", "MAYBE (title only, no author to confirm)"),
        ("Some Book We Do Not Own - Nobody", "NONE (no match)"),
        # Guards added after the first real run:
        ("The Sandman [Spanish Edition] (Libros 1-3) - Neil Gaiman", "MAYBE (foreign edition -> not owned copy)"),
        ("The Sandman - Neil Gaiman, Dirk Maggs", "STRONG (English original, still matches)"),
        ("He Who Fights with Monsters, Books 01-10 - Shirtaloon", "MAYBE (bundle vs single owned volume)"),
        ("Sandman Slim - Richard Kadrey", "NONE (shared first name only -> author rejected)"),
    ]
    print("Self-test (thresholds: STRONG_TITLE=%.2f MAYBE_TITLE=%.2f AUTHOR_MIN=%.2f)\n"
          % (abs_match.STRONG_TITLE, abs_match.MAYBE_TITLE, abs_match.AUTHOR_MIN))
    for raw, expect in cases:
        title, author = abs_match.split_title_author(raw)
        tier, score, item, reason = abs_match.best_match(
            {"raw": raw, "title": title, "author": author}, library)
        matched = item["title"] if item else "-"
        print(f"  {TIER_MARK[tier]}  {raw[:55].ljust(55)}  [{score:.2f}] {matched}")
        print(f"          expected: {expect}\n          reason:   {reason}\n")


def main():
    args = sys.argv[1:]
    if "--selftest" in args:
        selftest()
        return
    if not ABS_URL or not ABS_TOKEN:
        raise SystemExit("Set ABS_URL and ABS_TOKEN (in .env) for a live run, "
                         "or use --selftest for an offline logic check.")
    queries = args or ["cradle"]
    lib_id, lib_name = pick_library()
    print(f"Loading Audiobookshelf library '{lib_name}'...")
    library = load_library(lib_id)
    print(f"Loaded {len(library)} items.")
    session = _session()
    totals = [0, 0, 0]
    for q in queries:
        s, m, n = run_query(session, library, q)
        totals[0] += s; totals[1] += m; totals[2] += n
    print(f"\nTOTAL across {len(queries)} query(ies): "
          f"{totals[0]} strong, {totals[1]} maybe, {totals[2]} none")
    print("Only STRONG would show as an 'In your library' badge. Tune thresholds "
          "at the top of skt/matching.py and re-run.")


if __name__ == "__main__":
    main()
