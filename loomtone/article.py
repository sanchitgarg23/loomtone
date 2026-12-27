"""Gets the readable part of a blog post, from a link or from pasted text."""
import ipaddress
import re
import socket
from dataclasses import dataclass
from urllib.parse import urljoin, urlsplit

import httpx
import trafilatura

MAX_PAGE_BYTES = 5 * 1024 * 1024


class ArticleError(Exception):
    """A problem worth showing to the person, in plain words."""


@dataclass
class Article:
    title: str
    paragraphs: list[str]
    source: str = ""

    @property
    def words(self) -> int:
        return sum(len(p.split()) for p in self.paragraphs)


def _check_public(url: str):
    """Only fetch real websites, never addresses inside the home or office network."""
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ArticleError("That does not look like a web link.")
    try:
        found = socket.getaddrinfo(parts.hostname, parts.port or 443, type=socket.SOCK_STREAM)
    except (OSError, UnicodeError, ValueError) as e:
        raise ArticleError("That website could not be found. Check the link.") from e
    if not all(ipaddress.ip_address(info[4][0].split("%")[0]).is_global for info in found):
        raise ArticleError("That link points to a private network, not a public website.")


def fetch(url: str, client: httpx.Client | None = None) -> str:
    with client or httpx.Client(timeout=20, headers={"User-Agent": "Mozilla/5.0 (compatible; Loomtone/1.0)"}) as http:
        for _ in range(6):
            try:
                _check_public(url)
                with http.stream("GET", url) as r:
                    if r.is_redirect:
                        url = urljoin(url, r.headers["location"])
                        continue
                    if r.status_code in (401, 402, 403, 429):
                        raise ArticleError("That website blocks automatic reading. Paste the article text instead.")
                    if r.status_code >= 400:
                        raise ArticleError(f"That page returned error {r.status_code}. Check the link.")
                    if not re.search(r"html|text/plain", r.headers.get("content-type", "html")):
                        raise ArticleError("That link is a file, not a web page. Paste the article text instead.")
                    data = bytearray()
                    for chunk in r.iter_bytes():
                        data += chunk
                        if len(data) > MAX_PAGE_BYTES:
                            raise ArticleError("That page is too large. Paste the article text instead.")
                    return bytes(data).decode(r.charset_encoding or "utf-8", errors="replace")
            except (httpx.HTTPError, httpx.InvalidURL) as e:
                raise ArticleError("That page could not be opened. Paste the article text instead.") from e
    raise ArticleError("That link redirects too many times.")


def from_html(html: str, url: str = "") -> Article:
    doc = trafilatura.bare_extraction(html, url=url or None, include_comments=False, include_tables=False, with_metadata=True)
    text = (doc.text if doc else "") or ""
    paragraphs = [p.strip() for p in text.split("\n") if p.strip()]
    title = ((doc.title if doc else "") or "").strip()
    if paragraphs and paragraphs[0] == title:
        paragraphs = paragraphs[1:]
    article = Article(title or "Untitled post", paragraphs, url)
    if article.words < 40:
        raise ArticleError("No article text was found on that page. Paste the text instead.")
    return article


def from_text(text: str) -> Article:
    lines = [re.sub(r"^#+\s*", "", l).strip() for l in text.splitlines()]
    lines = [l for l in lines if l]
    title = "Untitled post"
    if len(lines) > 1 and len(lines[0].split()) <= 16 and lines[0][-1] not in ".:;,":
        title, lines = lines[0], lines[1:]
    article = Article(title, lines)
    if article.words < 20:
        raise ArticleError("That is too short for an episode. Paste a link or a few paragraphs.")
    return article


def read(source: str) -> Article:
    source = source.strip()
    if re.fullmatch(r"https?://\S+", source, re.I):
        return from_html(fetch(source), source)
    if re.fullmatch(r"[\w-]+(\.[\w-]+)+(/\S*)?", source):  # a link typed without https://
        return from_html(fetch("https://" + source), "https://" + source)
    return from_text(source)
