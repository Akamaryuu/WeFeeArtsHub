#!/usr/bin/env python3
"""WeFeeArts 各サイトの新着を集約して docs/data/pickup.json を生成する。

標準ライブラリのみ使用。取得に失敗したサイトは黙って飛ばす。
GitHub Actions（.github/workflows/pickup.yml）から1日1回実行される想定。
手動実行: python3 tools/build_pickup.py
"""
import json
import re
import sys
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone, timedelta
from email.utils import parsedate_to_datetime
from pathlib import Path

JST = timezone(timedelta(hours=9))
UA = {"User-Agent": "WeFeeArtsHub-pickup/1.0 (+https://akamaryuu.github.io/WeFeeArtsHub/)"}
OUT = Path(__file__).resolve().parent.parent / "docs" / "data" / "pickup.json"
ATOM = "{http://www.w3.org/2005/Atom}"


def fetch(url):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=20) as r:
        return r.read()


def clean(text, limit=120):
    text = re.sub(r"<[^>]+>", " ", text or "")
    text = re.sub(r"\s+", " ", text).strip()
    return text[:limit] + ("…" if len(text) > limit else "")


def parse_date(s):
    """ISO8601 / RFC822 / YYYY-MM-DD を JST の datetime にする。失敗したら None。"""
    if not s:
        return None
    s = s.strip()
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=JST)
        return dt.astimezone(JST)
    except ValueError:
        pass
    try:
        return parsedate_to_datetime(s).astimezone(JST)
    except (TypeError, ValueError):
        return None


def item(site, title, url, date, description=""):
    if not (title and url and date):
        return None
    return {
        "site": site,
        "title": clean(title, 100),
        "url": url,
        "date": date.isoformat(),
        "description": clean(description),
    }


def from_atom(site, url):
    """Atomフィード（ブログ / YouTube）の最新1件。"""
    root = ET.fromstring(fetch(url))
    entry = root.find(f"{ATOM}entry")
    if entry is None:
        return None
    link = entry.find(f"{ATOM}link[@rel='alternate']")
    if link is None:
        link = entry.find(f"{ATOM}link")
    desc = ""
    summary = entry.find(f"{ATOM}summary")
    content = entry.find(f"{ATOM}content")
    if summary is not None and summary.text:
        desc = summary.text
    elif content is not None and content.text:
        desc = content.text
    if not desc:
        # YouTube: media:group/media:description
        media = entry.find("{http://search.yahoo.com/mrss/}group/{http://search.yahoo.com/mrss/}description")
        if media is not None and media.text:
            desc = media.text
    return item(
        site,
        entry.findtext(f"{ATOM}title"),
        link.get("href") if link is not None else None,
        parse_date(entry.findtext(f"{ATOM}published") or entry.findtext(f"{ATOM}updated")),
        desc,
    )


def from_rss(site, url):
    """RSS 2.0（note）の最新1件。"""
    root = ET.fromstring(fetch(url))
    first = root.find("./channel/item")
    if first is None:
        return None
    return item(
        site,
        first.findtext("title"),
        first.findtext("link"),
        parse_date(first.findtext("pubDate")),
        first.findtext("description") or "",
    )


def from_works_json(site, url):
    """Laboratory works.json（date/title/url/description）の最新1件。"""
    works = json.loads(fetch(url).decode("utf-8"))
    dated = [w for w in works if parse_date(w.get("date"))]
    if not dated:
        return None
    w = max(dated, key=lambda w: parse_date(w["date"]))
    return item(site, w.get("title"), w.get("url"), parse_date(w["date"]), w.get("description", ""))


def from_knowledge_json(site, url):
    """Library knowledge.json（date/title/slug/summary）の最新1件。"""
    entries = json.loads(fetch(url).decode("utf-8"))
    dated = [e for e in entries if parse_date(e.get("date"))]
    if not dated:
        return None
    e = max(dated, key=lambda e: parse_date(e["date"]))
    page_url = f"https://akamaryuu.github.io/WeFeeArtsLibrary/knowledge/{e['slug']}/"
    return item(site, e.get("title"), page_url, parse_date(e["date"]), e.get("summary", ""))


SOURCES = [
    ("note", lambda: from_rss("note", "https://note.com/wefeearts/rss")),
    ("ブログ（赤魔龍の工房）", lambda: from_atom("ブログ（赤魔龍の工房）", "https://akamaryuu.github.io/WeFeeArtsBlogs/feed.xml")),
    ("WeFeeArtsLaboratory", lambda: from_works_json("WeFeeArtsLaboratory", "https://akamaryuu.github.io/WeFeeArtsLaboratory/data/works.json")),
    ("WeFeeArtsLibrary", lambda: from_knowledge_json("WeFeeArtsLibrary", "https://akamaryuu.github.io/WeFeeArtsLibrary/data/knowledge.json")),
    # channel_id は https://www.youtube.com/@WeFeeArts のページ内 externalId から取得（2026-12-16確認）
    ("YouTube", lambda: from_atom("YouTube", "https://www.youtube.com/feeds/videos.xml?channel_id=UCZuJrCrJ-_G72mYj_ZUvC6w")),
    # WeFeeArtsGameLibrary / WeFeeArtsNextLab / X は日付付き新着データが無いため対象外
]


def main():
    items = []
    for name, fn in SOURCES:
        try:
            got = fn()
        except Exception as e:  # 取得失敗サイトは黙って飛ばす
            print(f"skip {name}: {e}", file=sys.stderr)
            continue
        if got:
            items.append(got)
            print(f"ok   {name}: {got['date']} {got['title']}")
        else:
            print(f"skip {name}: no dated item", file=sys.stderr)
    items.sort(key=lambda i: i["date"], reverse=True)
    data = {"generated_at": datetime.now(JST).isoformat(timespec="seconds"), "items": items}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {OUT} ({len(items)} items)")
    return 0 if items else 1


if __name__ == "__main__":
    sys.exit(main())
