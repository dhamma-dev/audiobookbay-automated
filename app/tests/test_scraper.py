"""Sktorrent.eu scraper tests — driven by a real logged-in search page fixture."""

import os

import pytest

from skt.config import Config
from skt.scraper import (
    DEFAULT_TRACKERS,
    Scraper,
    SktAuthError,
    infohash_from_magnet,
    infohash_from_url,
    is_empty_page,
    is_logged_in,
    magnet_from_id,
    normalize_title,
    parse_search_page,
    strip_diacritics,
)

FIXTURE_PATH = os.path.join(os.path.dirname(__file__), "fixtures", "sktorrent_logged_in.html")
FIXTURE = open(FIXTURE_PATH, encoding="utf-8").read()


def test_parse_search_page_from_logged_in_fixture():
    books = parse_search_page(FIXTURE)
    assert len(books) == 17

    first = books[0]
    assert first["title"] == "Andrzej Sapkowski - Sága o Zaklínači 9 - Rozcestí krkavců (2025)"
    assert first["info_hash"] == "c325ef6a871c2b9fc2152310401709a645b38e33"
    assert first["link"].startswith("https://sktorrent.eu/torrent/details.php?")
    assert "&id=c325ef6a871c2b9fc2152310401709a645b38e33" in first["link"]
    assert first["cover"] == "https://cdn.sktorrent.eu/obrazky/c325ef6a871c2b9fc2152310401709a645b38e33.jpg"
    assert first["size"] == "517.6 MB"
    assert first["pub_date"] == "20/11/2025"
    assert first["seeds"] == 53
    assert first["leechers"] == 0
    assert first["language"] == ""
    assert first["genres"] == []
    assert first["magnet"].startswith("magnet:?xt=urn:btih:c325ef6a871c2b9fc2152310401709a645b38e33&tr=")
    assert "announce1.sktorrent.eu" in first["magnet"]

    # Second card has the Czech flag, a genre link, and multiple genres nearby.
    second = books[1]
    assert second["language"] == "Czech"
    assert second["genres"] == ["Fantasy"]
    assert second["keywords"] == ["Fantasy"]
    assert second["size"] == "3.1 GB"
    assert second["seeds"] == 3 and second["leechers"] == 1

    # One row carries the Slovak flag despite a "(CZ)" tag in its title.
    assert any(b["language"] == "Slovak" for b in books)
    # Genre combinations from a card with two genre links.
    multi = next(b for b in books if len(b["genres"]) > 1)
    assert multi["genres"] == ["Fantasy", "Povidkovy"]


def test_empty_and_logged_in_detection():
    assert is_logged_in(FIXTURE)
    assert not is_empty_page(FIXTURE)
    assert not is_logged_in('<form action="login.php">')
    assert is_empty_page("Nenasli ste co ste hladali???...")


def test_title_and_query_normalization():
    assert normalize_title(
        "Stiahni si Mluvené slovo Andrzej Sapkowski - Zaklínač (2013)", "Mluvené slovo"
    ) == "Andrzej Sapkowski - Zaklínač (2013)"
    assert strip_diacritics("Zaklínač · Přání") == "Zaklinac · Prani"


def test_infohash_and_magnet_helpers():
    h = "c325ef6a871c2b9fc2152310401709a645b38e33"
    url = f"https://sktorrent.eu/torrent/details.php?name=x&id={h}"
    assert infohash_from_url(url) == h
    assert infohash_from_url("https://sktorrent.eu/torrent/details.php?id=short") is None
    magnet = magnet_from_id(h.upper(), ["udp://tracker.example:1337"])
    assert magnet == f"magnet:?xt=urn:btih:{h}&tr=udp%3A%2F%2Ftracker.example%3A1337"
    assert magnet_from_id("not-a-hash") is None
    assert infohash_from_magnet(magnet) == h
    assert len(DEFAULT_TRACKERS) > 1


class FakeResponse:
    def __init__(self, text="", status_code=200, headers=None):
        self.text = text
        self.status_code = status_code
        self.headers = headers or {}


class FakeSession:
    def __init__(self, responses):
        self.responses = list(responses)
        self.posted = []
        self.get_urls = []
        self.cookies = FakeCookies()

    def post(self, url, data=None, headers=None, timeout=None, allow_redirects=False, json=None):
        self.posted.append((url, data))
        return self.responses.pop(0)

    def get(self, url, params=None, headers=None, timeout=None):
        self.get_urls.append((url, params))
        return self.responses.pop(0)


class FakeCookies:
    def __init__(self):
        self.store = {}

    def set(self, name, value, domain=None, path=None):
        self.store[name] = value


def _scraper():
    cfg = Config(skt_username="alice", skt_password="secret", request_timeout=10)
    return Scraper(cfg, outbound=None)


LOGIN_HANDSHAKE = [
    FakeResponse(),  # GET login.php
    FakeResponse(),  # POST api/visitor-stats.php
]


def test_login_captures_cookies():
    s = _scraper()
    sess = FakeSession(LOGIN_HANDSHAKE + [
        FakeResponse(headers={"Set-Cookie": [
            "uid=123456; expires=Sat, 01 Jan 2030 00:00:00 GMT; path=/",
            "pass=abcdef0123456789; path=/",
        ]})
    ])
    assert s.login(sess)
    assert s._cookies == {"uid": "123456", "pass": "abcdef0123456789"}
    assert sess.posted[1][1] == {"uid": "alice", "pwd": "secret"}
    assert "?returnto=index.php" in sess.posted[1][0]
    assert {k: sess.cookies.store[k] for k in s._cookies} == s._cookies


def test_login_parses_combined_set_cookie_header():
    """SKT's Apache returns uid, pass and __utmu in a single comma-joined line."""
    s = _scraper()
    sess = FakeSession(LOGIN_HANDSHAKE + [
        FakeResponse(headers={"Set-Cookie":
            "uid=978774; expires=Tue, 19-Jan-2038 03:14:07 GMT; Max-Age=349101557; path=/, "
            "pass=5df41991eca3e00d63ea1410cebcfae7; expires=Tue, 19-Jan-2038 03:14:07 GMT; "
            "Max-Age=349101557; path=/, __utmu=1; expires=Sun, 27-Dec-2026 14:35:10 GMT; "
            "Max-Age=20; path=/"})
    ])
    assert s.login(sess)
    assert s._cookies == {"uid": "978774", "pass": "5df41991eca3e00d63ea1410cebcfae7"}


def test_login_rejects_bad_credentials_with_tracker_error():
    s = _scraper()
    with pytest.raises(SktAuthError, match="Username Incorrect"):
        s.login(FakeSession(LOGIN_HANDSHAKE + [
            FakeResponse('<font size="2" color="#FF0000">Username Incorrect</font>')
        ]))


def test_login_supports_cookie_override():
    cfg = Config(skt_uid="123456", skt_pass="abcdef", request_timeout=10)
    s = Scraper(cfg, outbound=None)
    sess = FakeSession([])
    assert s.login(sess)
    assert s._cookies == {"uid": "123456", "pass": "abcdef"}
    assert sess.posted == []  # no login.php call needed


def test_search_uses_zero_based_pages_and_fixture():
    s = _scraper()
    sess = FakeSession(LOGIN_HANDSHAKE + [
        # login
        FakeResponse(headers={"Set-Cookie": ["uid=1; path=/", "pass=abc; path=/"]}),
        # page 0
        FakeResponse(FIXTURE),
        # page 1 (empty end marker -> stops)
        FakeResponse("Nenasli ste co ste hladali???..."),
    ])
    books = s.search("Zaklínač", max_pages=3, sess=sess)
    assert books is not None and len(books) == 17
    assert sess.get_urls[1][1]["page"] == "0"
    assert sess.get_urls[1][1]["category"] == "24"
    assert sess.get_urls[1][1]["search"] == "Zaklinac"  # diacritics stripped
    assert sess.get_urls[2][1]["page"] == "1"


def test_search_re_logs_in_when_session_expires():
    s = _scraper()
    sess = FakeSession(LOGIN_HANDSHAKE + [
        FakeResponse(headers={"Set-Cookie": ["uid=1; path=/", "pass=abc; path=/"]}),
        FakeResponse('<form action="login.php">'),          # expired
    ] + LOGIN_HANDSHAKE + [
        FakeResponse(headers={"Set-Cookie": ["uid=1; path=/", "pass=new; path=/"]}),
        FakeResponse(FIXTURE),
    ])
    books = s.search("Zaklinac", max_pages=1, sess=sess)
    assert len(books) == 17
    assert s._cookies["pass"] == "new"


def test_extract_magnet_link():
    s = _scraper()
    h = "c325ef6a871c2b9fc2152310401709a645b38e33"
    magnet = s.extract_magnet_link(f"https://sktorrent.eu/torrent/details.php?id={h}")
    assert magnet == magnet_from_id(h)
    assert s.extract_magnet_link("https://evil.example/details.php?id=x") is None
