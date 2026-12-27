"""Sktorrent.eu (BtiTracker 1.4.8) scraping, login, and magnet construction.

`parse_search_page` and `magnet_from_id` are pure so tests can feed them the
logged-in HTML fixture without network access. `Scraper` owns the shared
account's login cookies; unlike AudioBook Bay, Sktorrent is semi-private and
returns an empty result list to anonymous requests, so every scrape must carry
a valid `uid`/`pass` session cookie pair.
"""

from __future__ import annotations

import logging
import re
import threading
import unicodedata
import uuid
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import parse_qs, quote, urljoin, urlparse

import requests
from bs4 import BeautifulSoup

log = logging.getLogger("skt.scraper")

BASE_URL = "https://sktorrent.eu"
SEARCH_PATH = "/torrent/torrents_v2.php"
LOGIN_PATH = "/torrent/login.php"
VISITOR_STATS_PATH = "/torrent/api/visitor-stats.php"
DOWNLOAD_PATH = "/torrent/download.php"

USER_AGENT = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
              " (KHTML, like Gecko) Chrome/115.0.0.0 Safari/537.36")

# SKT's own tracker plus public ones (from the community qBittorrent plugin).
# SKT's `id` is the 40-hex info_hash, so a magnet built from it works without
# downloading the cookie-protected .torrent file.
DEFAULT_TRACKERS = [
    "https://announce1.sktorrent.eu/torrent/announce.php?pid=1968a215113a4d87936336557ba8e800",
    "udp://tracker.opentrackr.org:1337",
    "udp://ipv4announce.sktorrent.eu:6969/announce",
    "udp://tracker.torrent.eu.org:451/announce",
    "udp://tracker.dler.org:6969/announce",
    "udp://open.stealth.si:80/announce",
    "udp://open.demonii.com:1337/announce",
]

FLAG_LANGUAGES = {
    "cz": "Czech",
    "sk": "Slovak",
    "eng": "English",
    "en": "English",
    "de": "German",
    "hu": "Hungarian",
    "pl": "Polish",
    "ru": "Russian",
    "fr": "French",
    "es": "Spanish",
    "it": "Italian",
    "ua": "Ukrainian",
    "czsk": "Czech/Slovak",
}

EMPTY_MARKERS = ("Nenasli ste co ste hladali", "Nenašli ste čo ste hľadali")
INFO_HASH_RE = re.compile(r"^[0-9a-f]{40}$", re.IGNORECASE)
LANG_TAG_RE = re.compile(r"\((CZ|SK|CZSK|ENG|EN|DE|HU|PL|RU|FR|ES|IT|UA)\)", re.IGNORECASE)


class SktAuthError(Exception):
    """Raised when the shared Sktorrent account cannot log in."""


def is_logged_in(html: str) -> bool:
    """Logged-in SKT pages show a logout link; anonymous ones show the login form."""
    return "logout.php" in (html or "") or "usercp.php" in (html or "")


def is_empty_page(html: str) -> bool:
    return any(marker in (html or "") for marker in EMPTY_MARKERS)


def strip_diacritics(text: str) -> str:
    """SKT titles mix Czech/Slovak diacritics and ASCII transliterations."""
    decomposed = unicodedata.normalize("NFD", text or "")
    return "".join(c for c in decomposed if unicodedata.category(c) != "Mn")


def normalize_title(raw: str, category: str = "") -> str:
    """Strip the tracker's boilerplate prefixes from a torrent's `title` attribute.

    Search cards use titles like ``Stiahni si Mluvené slovo Andrzej Sapkowski -
    ...``; the category name can appear once or twice (card header + tooltip).
    """
    title = re.sub(r"\s+", " ", raw or "").strip()
    title = re.sub(r"^Stiahni si\s+", "", title, flags=re.IGNORECASE)
    if category:
        prefix = category.strip()
        while prefix and title.lower().startswith(prefix.lower() + " "):
            title = title[len(prefix):].strip()
    return title


def infohash_from_url(url: str) -> str | None:
    """The `id` on details.php/download.php is the 40-hex info_hash."""
    try:
        qs = parse_qs(urlparse(url or "").query)
        value = (qs.get("id") or [""])[0].lower()
    except ValueError:
        return None
    return value if INFO_HASH_RE.match(value) else None


def magnet_from_id(info_hash: str, trackers=None) -> str | None:
    info_hash = (info_hash or "").lower()
    if not INFO_HASH_RE.match(info_hash):
        return None
    trackers = trackers or DEFAULT_TRACKERS
    tracker_query = "&".join(f"tr={quote(t, safe='')}" for t in trackers if t)
    return f"magnet:?xt=urn:btih:{info_hash}" + (f"&{tracker_query}" if tracker_query else "")


def infohash_from_magnet(magnet_link: str) -> str | None:
    m = re.search(r"btih:([0-9a-zA-Z]+)", magnet_link or "")
    return m.group(1).lower() if m else None


def _language_from_card(card, title: str) -> str:
    # The flag icon sits next to the category link in the v2 card header.
    for img in card.select("img[src]"):
        src = (img.get("src") or "").lower()
        m = re.search(r"/([a-z]{2,4})\.png(?:$|\?)", src)
        if m and m.group(1) in FLAG_LANGUAGES:
            return FLAG_LANGUAGES[m.group(1)]
    m = LANG_TAG_RE.search(title)
    if m:
        return FLAG_LANGUAGES.get(m.group(1).lower(), m.group(1).upper())
    return ""


def parse_search_page(html: str, base_url: str = BASE_URL) -> list[dict]:
    """Parse one logged-in SKT v2 results page into the app's standard book dicts.

    The v2 layout is a 3-column grid of ``table.lista > td.lista > div`` cards.
    Each card has a ``details.php?name=...&id=<40-hex>`` anchor whose ``title``
    is the full torrent name, plus size/date/seeders/leechers in plain text.
    """
    if is_empty_page(html):
        return []
    soup = BeautifulSoup(html, "html.parser")
    base_url = (base_url or BASE_URL).rstrip("/")
    results = []
    seen = set()

    for anchor in soup.select('a[href*="details.php"]'):
        info_hash = infohash_from_url(anchor.get("href", ""))
        if not info_hash or info_hash in seen:
            continue
        card = anchor.find_parent("td", class_="lista") or anchor.find_parent("div")
        if card is None:
            continue
        category = ""
        cat_link = card.select_one('a[href*="torrents_v2.php?category="] b') or \
            card.select_one('a[href*="torrents_v2.php?category="]')
        if cat_link:
            category = cat_link.get_text(" ", strip=True)

        title = normalize_title(anchor.get("title") or anchor.get_text(" ", strip=True), category)
        if not title:
            continue

        text = re.sub(r"\s+", " ", card.get_text(" ", strip=True))
        size = "Unknown"
        m = re.search(r"Velkost\s+([^|]+)", text, re.IGNORECASE)
        if m:
            size = m.group(1).strip()
        pub_date = ""
        m = re.search(r"Pridany\s+(\d{2}/\d{2}/\d{4})", text, re.IGNORECASE)
        if m:
            pub_date = m.group(1)
        seeds = 0
        m = re.search(r"Odosielaju\s*:\s*(\d+)", text, re.IGNORECASE)
        if m:
            seeds = int(m.group(1))
        leechers = 0
        m = re.search(r"Stahuju\s*:\s*(\d+)", text, re.IGNORECASE)
        if m:
            leechers = int(m.group(1))

        genres = [a.get_text(" ", strip=True) for a in card.select('a[href*="zaner="]')
                  if a.get_text(strip=True)]
        language = _language_from_card(card, title)

        # Cover art is hosted on cdn.sktorrent.eu under <info_hash>.jpg.
        cover = None
        meta_img = card.select_one('meta[itemprop="image"]')
        if meta_img and meta_img.get("content"):
            cover = meta_img["content"]
        if not cover:
            lozad = card.select_one("img.lozad[data-src]")
            if lozad:
                cover = lozad.get("data-src")
        if not cover:
            cover = f"https://cdn.sktorrent.eu/obrazky/{info_hash}.jpg"

        haystack = f"{title} {' '.join(genres)}".lower()
        is_m4b = "m4b" in haystack
        fmt = "M4B" if is_m4b else ("MP3" if "mp3" in haystack else "Unknown")
        # Keywords render as badges on the result card: genres + notable tags.
        keywords = list(dict.fromkeys(genres + ([fmt] if fmt != "Unknown" else [])))

        seen.add(info_hash)
        results.append({
            "title": title,
            "link": urljoin(base_url + "/", anchor["href"]),
            "cover": cover,
            "size": size,
            "format": fmt,
            "bitrate": "Unknown",
            "language": language,
            "keywords": keywords,
            "is_m4b": is_m4b,
            "info_hash": info_hash,
            "magnet": magnet_from_id(info_hash),
            "seeds": seeds,
            "leechers": leechers,
            "pub_date": pub_date,
            "category": category or "Mluvené slovo",
            "genres": genres,
        })
    return results


class Scraper:
    def __init__(self, config, outbound):
        self.config = config
        self.outbound = outbound
        self._lock = threading.Lock()
        self._cookies: dict[str, str] | None = None

    @property
    def base_url(self) -> str:
        return (getattr(self.config, "skt_base_url", None) or BASE_URL).rstrip("/")

    @property
    def trackers(self) -> list[str]:
        return getattr(self.config, "skt_trackers", None) or DEFAULT_TRACKERS

    def _headers(self):
        return {"User-Agent": USER_AGENT, "Referer": self.base_url + "/torrent/"}

    def _apply_cookies(self, sess, cookies):
        domain = urlparse(self.base_url).hostname or "sktorrent.eu"
        for name, value in cookies.items():
            sess.cookies.set(name, value, domain=domain, path="/")

    @staticmethod
    def _set_cookie_headers(headers):
        """Extract uid/pass cookie values from a requests header container.

        SKT's Apache merges several Set-Cookie headers into one comma-separated
        line (``uid=...; expires=Tue, ...; path=/, pass=...; ...``), so splitting
        only on ``;`` loses ``pass``. Match the cookie tokens directly instead:
        ``Expires`` dates contain a comma, but never ``uid=`` or ``pass=``.
        """
        raw = (headers.get_list("Set-Cookie")
               if hasattr(headers, "get_list")
               else [headers.get("Set-Cookie") or ""])
        # Requests gives a list of header strings; a plain dict mock can
        # hold either one string or a list of them.
        flat = []
        for item in raw:
            if isinstance(item, (list, tuple)):
                flat.extend(item)
            elif item:
                flat.append(item)
        cookies = {}
        for header in flat:
            for k, v in re.findall(r"(?:^|[,;\s])(uid|pass)=([^;,\s]+)", header):
                cookies[k] = v
        return cookies

    @staticmethod
    def _login_error(html):
        """Pull the tracker's red error line out of a rejected login page."""
        m = re.search(r'<font[^>]*color\s*=\s*["\']?#FF0000["\']?[^>]*>(.*?)</font>',
                      html or "", re.IGNORECASE | re.DOTALL)
        if m:
            return BeautifulSoup(m.group(1), "html.parser").get_text(" ", strip=True)
        return ""

    def _init_visitor_session(self, sess):
        """Emulate the browser's anti-piracy visitor-init.js handshake.

        SKT's login page loads visitor-init.js, which mints a `skt_sid` browser
        identity and POSTs it to visitor-stats.php before the form is submitted.
        Doing the same gives our login the cookies a real browser carries; this
        is best-effort so an unrelated outage there never blocks login.
        """
        try:
            headers = self._headers()
            sess.get(self.base_url + LOGIN_PATH, headers=headers,
                     timeout=self.config.request_timeout)
            sid = str(uuid.uuid4())
            sess.cookies.set("skt_sid", sid, domain=urlparse(self.base_url).hostname,
                             path="/")
            sess.post(self.base_url + VISITOR_STATS_PATH,
                      json={"p": LOGIN_PATH, "r": ""},
                      headers={**headers, "Content-Type": "application/json"},
                      timeout=self.config.request_timeout)
        except Exception as e:
            log.debug("visitor session handshake skipped: %s", e)

    def login(self, sess=None) -> bool:
        """Log in with the shared account and cache the resulting uid/pass cookies.

        Thread-safe: concurrent searches share one login rather than hammering
        login.php. `SKT_UID`/`SKT_PASS` can be used instead of username/password
        when the operator prefers pasting cookies.
        """
        with self._lock:
            uid = getattr(self.config, "skt_uid", None)
            pw_hash = getattr(self.config, "skt_pass", None)
            if uid and pw_hash:
                self._cookies = {"uid": uid, "pass": pw_hash}
                self._apply_cookies(sess or self.outbound.direct_session, self._cookies)
                return True

            username = getattr(self.config, "skt_username", None)
            password = getattr(self.config, "skt_password", None)
            if not username or not password:
                raise SktAuthError("SKT_USERNAME / SKT_PASSWORD (or SKT_UID / SKT_PASS) are not set")

            sess = sess or self.outbound.direct_session
            self._init_visitor_session(sess)
            try:
                # Match the main login form on the page (the header mini-form is
                # functionally identical, but this is what a browser submits).
                resp = sess.post(
                    self.base_url + LOGIN_PATH + "?returnto=index.php",
                    data={"uid": username, "pwd": password},
                    headers={**self._headers(), "Origin": self.base_url,
                             "Referer": self.base_url + LOGIN_PATH},
                    timeout=self.config.request_timeout,
                    allow_redirects=False,
                )
            except Exception as e:
                raise SktAuthError(f"Sktorrent login failed: {e}") from e

            cookies = self._set_cookie_headers(resp.headers)
            if not (cookies.get("uid") and cookies.get("pass")):
                reason = self._login_error(resp.text)
                raise SktAuthError(
                    "Sktorrent login rejected the credentials"
                    + (f": {reason}" if reason else " (no uid/pass cookies)")
                    + ". Check SKT_USERNAME / SKT_PASSWORD, or paste the browser's "
                    "uid + pass cookies as SKT_UID / SKT_PASS."
                )
            self._cookies = cookies
            self._apply_cookies(sess, cookies)
            log.info("logged in to Sktorrent as %s", username)
            return True

    def _ensure_auth(self, sess) -> None:
        if not self._cookies:
            self.login(sess)
        else:
            self._apply_cookies(sess, self._cookies)

    def _fetch_page(self, sess, query, page):
        """Fetch page `page` (0-based). Returns (books, ok).

        `ok=False` means the request itself failed; an empty `books` with
        `ok=True` means an empty results page or a session that needed re-login.
        """
        self._ensure_auth(sess)
        params = {
            "search": query,
            "category": str(getattr(self.config, "skt_category", 24) or 0),
            "zaner": "",
            "jazyk": "",
            "active": "0",
            "page": str(page),
        }
        url = self.base_url + SEARCH_PATH
        try:
            response = sess.get(url, params=params, headers=self._headers(),
                                timeout=self.config.request_timeout)
            if response.status_code != 200:
                log.error("failed to fetch page %s: status %s", page, response.status_code)
                return [], False
            # The explicit "nothing found" marker means the session is valid;
            # don't mistake it for a redirect to the login form.
            if is_empty_page(response.text):
                return [], True
            if not is_logged_in(response.text):
                log.info("Sktorrent session expired; logging in again")
                self._cookies = None
                self.login(sess)
                response = sess.get(url, params=params, headers=self._headers(),
                                    timeout=self.config.request_timeout)
                if response.status_code != 200 or not is_logged_in(response.text):
                    log.error("re-login did not restore the Sktorrent session")
                    return [], False
            return parse_search_page(response.text, self.base_url), True
        except SktAuthError as e:
            log.error("Sktorrent authentication error: %s", e)
            return [], False
        except Exception as e:
            log.error("error fetching page %s: %s", page, e)
            return [], False

    def search(self, query, max_pages=5, sess=None):
        """Search Sktorrent. Returns None when the tracker couldn't be reached,
        or a deduplicated list of result dicts (possibly empty)."""
        sess = sess or self.outbound.scrape_session()
        query = strip_diacritics(query).strip()
        first, ok = self._fetch_page(sess, query, 0)
        if not ok:
            return None
        results = list(first)
        if len(first) < 10 or max_pages < 2:
            return results
        with ThreadPoolExecutor(max_workers=max_pages - 1) as pool:
            pages = list(pool.map(lambda p: self._fetch_page(sess, query, p),
                                  range(1, max_pages)))
        seen = {b["info_hash"] for b in results}
        for page_results, page_ok in pages:
            if not page_ok or not page_results:
                break
            for book in page_results:
                if book["info_hash"] not in seen:
                    seen.add(book["info_hash"])
                    results.append(book)
        return results

    def extract_magnet_link(self, details_url):
        """Build a magnet from the 40-hex info_hash embedded in a SKT details URL.

        No authenticated .torrent download is required — the `id` *is* the
        info_hash, and the trackers are appended from config.
        """
        info_hash = infohash_from_url(details_url)
        return magnet_from_id(info_hash, self.trackers)
