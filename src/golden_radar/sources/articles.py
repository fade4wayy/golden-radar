"""Full text of a news article: the page is fetched once and its paragraphs are kept.

The feeds give a headline and sometimes a lead. What happened, where, for how long and who said it is in the
article itself, so the scoring core reads the article. Texts are stored in the database and in the archive
(data/archive/bodies.jsonl.gz): the system scores them without the network.
"""

from __future__ import annotations

import gzip
import json
import re
from concurrent.futures import ThreadPoolExecutor
from html.parser import HTMLParser
from pathlib import Path

from . import describe_error, http_get

BODY_LIMIT = 6000        # characters kept per article: the lead and the facts are at the top
MIN_PARAGRAPH = 40       # shorter blocks are captions, bylines and buttons
_SKIP = {"script", "style", "nav", "footer", "aside", "header", "form", "figure", "figcaption", "noscript", "button"}
_TEXT_CLASSES = ("article__text",)  # sites that do not use <p>
# site furniture that sits inside the article block
_FURNITURE = re.compile(
    r"^(читайте|смотрите|подпис|данный материал находится в архиве|сообщи|если вы обнаружили|ошибка в тексте|"
    r"поделиться|ссылка скопирована|фото |видео |источник фото|©|все права|при использовании материалов|"
    r"эта ссылка открывает|по теме)", re.I)
_TAIL = re.compile(r"\s*(читайте также|читайте по теме|смотрите также)\b.*$", re.I | re.S)  # glued to the last paragraph
# «Бишкек, 08.12.26. /Кабар/.», «БИШКЕК, 8 дек — Sputnik.», «Tazabek — »: where the newsroom sits, not where it happened
_PAYWALL = "Чтобы подписаться, пройдите регистрацию"
_DATELINE = re.compile(
    r"^(?:[А-ЯЁ][А-ЯЁа-яё\- ]{1,25},\s*\d{1,2}[ .][^—–/\n]{0,20}?(?:\s[—–-]\s*[^.\n]{2,30}\.|\.?\s*/[^/\n]{2,30}/\.?)"
    r"|(?:Tazabek|АКИpress|AKIpress|24\.kg|Kaktus\.media|Кабар|Sputnik[^—–\n]{0,20})\s*[—–-])\s*")
_SENTENCE_END = tuple(".!?…»\"”:;")  # a block that does not end like a sentence is a headline of another story
_SPACES = re.compile(r"\s+")


class _Paragraphs(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.skip = 0
        self.depth = 0          # inside <p> or a text block
        self.stack: list[bool] = []
        self.buffer: list[str] = []
        self.blocks: list[str] = []

    def handle_starttag(self, tag: str, attrs: list) -> None:
        if tag in _SKIP:
            self.skip += 1
            return
        if tag in ("br", "img", "hr", "input", "meta", "link"):
            return
        classes = dict(attrs).get("class") or ""
        opens = tag == "p" or (tag == "div" and any(name in classes for name in _TEXT_CLASSES))
        if tag in ("p", "div"):
            self.stack.append(opens)
        if opens and not self.skip:
            if self.depth == 0:
                self.buffer = []
            self.depth += 1

    def handle_endtag(self, tag: str) -> None:
        if tag in _SKIP:
            self.skip = max(0, self.skip - 1)
            return
        if tag in ("p", "div") and self.stack:
            if self.stack.pop() and self.depth:
                self.depth -= 1
                if self.depth == 0:
                    self.blocks.append(_SPACES.sub(" ", "".join(self.buffer)).strip())

    def handle_data(self, data: str) -> None:
        if self.depth and not self.skip:
            self.buffer.append(data)


def extract(page: str) -> str:
    """Article paragraphs of an HTML page as plain text, one paragraph per line."""
    if _PAYWALL in page:  # the page shows a subscription notice and a teaser of another story instead of the article
        return ""
    parser = _Paragraphs()
    try:
        parser.feed(page)
    except Exception:  # a broken page gives what was read so far
        pass
    kept, seen = [], set()
    for block in parser.blocks:
        block = _TAIL.sub("", block.replace("\xa0", " ").replace("\u00ad", "")).strip()
        if len(block) < MIN_PARAGRAPH or _FURNITURE.match(block) or block in seen or not block.endswith(_SENTENCE_END):
            continue
        seen.add(block)
        kept.append(block)
    return strip_dateline("\n".join(kept))[:BODY_LIMIT]


def strip_dateline(text: str) -> str:
    """The article without the newsroom dateline at its start."""
    return _DATELINE.sub("", text, count=1)


def fetch_body(url: str) -> tuple[str, str | None]:
    """(text, error). An empty text with no error means the page has no readable paragraphs."""
    if not url.startswith("http"):
        return "", None
    try:
        return extract(http_get(url).text), None
    except Exception as exc:
        return "", describe_error(exc)


def fetch_many(urls: list[str], workers: int = 12) -> dict[str, str]:
    """Bodies of many articles; http_get keeps the per-host pace. Failed pages are left out."""
    with ThreadPoolExecutor(max_workers=workers) as pool:
        results = pool.map(fetch_body, urls)
        return {url: text for url, (text, error) in zip(urls, results) if text and not error}


def read_archive(path: Path) -> dict[str, str]:
    if not path.exists():
        return {}
    with gzip.open(path, "rt", encoding="utf-8") as fh:
        return {row["url"]: row["body"] for row in map(json.loads, fh)}


def write_archive(path: Path, bodies: dict[str, str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(path, "wt", encoding="utf-8") as fh:
        for url in sorted(bodies):
            fh.write(json.dumps({"url": url, "body": bodies[url]}, ensure_ascii=False) + "\n")
