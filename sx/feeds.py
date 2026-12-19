"""Direct publisher feeds: Mint, Moneycontrol, The Hindu, Hindu BusinessLine, Economic Times, Business Standard,
Financial Express, CNBC-TV18 and Hindustan Times. Each is an ordinary public RSS feed, fetched politely from your own
computer (one request per feed, at most every 10 minutes). Only the headline, link, source name and time are kept:
the page links out to the publisher for the story.

Add or switch off feeds without touching code by creating data/news_sources.json:
    {"add": [{"name": "My Source", "url": "https://example.com/rss.xml", "market": true}],
     "disable": ["Business Standard", "hindustantimes"]}
"disable" entries match the feed's name or a piece of its address, case-insensitively. "market": true means every item
of that feed is market news; otherwise an item must mention the market (sensex, nifty, shares, RBI, SEBI ...).

A feed that fails is skipped and its last good items are kept; /api/news/sources shows each feed's health."""
import html
import json
import re
import threading
import time
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

from . import market as M

REFRESH = 600          # seconds a feed's items are reused
TIMEOUT = 8            # seconds to wait for one feed

# (source, section, address, every item is market news)
DEFAULT = [
    ("Mint", "Markets", "https://www.livemint.com/rss/markets", True),
    ("Mint", "Companies", "https://www.livemint.com/rss/companies", False),
    ("Moneycontrol", "Latest", "https://www.moneycontrol.com/rss/latestnews.xml", False),
    ("Moneycontrol", "Market reports", "https://www.moneycontrol.com/rss/marketreports.xml", True),
    ("Moneycontrol", "Business", "https://www.moneycontrol.com/rss/business.xml", False),
    ("Moneycontrol", "Results", "https://www.moneycontrol.com/rss/results.xml", False),
    ("The Hindu", "Markets", "https://www.thehindu.com/business/markets/feeder/default.rss", True),
    ("The Hindu", "Economy", "https://www.thehindu.com/business/Economy/feeder/default.rss", False),
    ("The Hindu BusinessLine", "Markets", "https://www.thehindubusinessline.com/markets/feeder/default.rss", True),
    ("The Hindu BusinessLine", "Companies", "https://www.thehindubusinessline.com/companies/feeder/default.rss", False),
    ("Economic Times", "Markets", "https://economictimes.indiatimes.com/markets/rssfeeds/1977021501.cms", True),
    ("Economic Times", "Stocks", "https://economictimes.indiatimes.com/markets/stocks/rssfeeds/2146842.cms", True),
    ("Economic Times", "Companies", "https://economictimes.indiatimes.com/news/company/rssfeeds/2143429.cms", False),
    ("Business Standard", "Markets", "https://www.business-standard.com/rss/markets-106.rss", True),
    ("Business Standard", "Companies", "https://www.business-standard.com/rss/companies-101.rss", False),
    ("Financial Express", "Markets", "https://www.financialexpress.com/market/feed/", True),
    ("CNBC-TV18", "Markets", "https://www.cnbctv18.com/commonfeeds/v1/cne/rss/market.xml", True),
    ("Hindustan Times", "Business", "https://www.hindustantimes.com/feeds/rss/business/rssfeed.xml", False),
]
MARKETY = re.compile(r"\b(sensex|nifty|stocks?|shares?|market|equit(?:y|ies)|rbi|sebi|ipo|fii|dii|rupee|results?|q[1-4])\b", re.I)
IST = timezone(timedelta(hours=5, minutes=30))
CONFIG = M.DATA / "news_sources.json"

_LOCK = threading.Lock()
_STATE = {}            # address -> {"t": fetched at, "items": [...], "ok": bool, "error": str|None, "n": int}


def feeds():
    """The feeds in use: the defaults, plus and minus whatever data/news_sources.json says."""
    rows = [{"source": s, "section": sec, "url": u, "market": m} for s, sec, u, m in DEFAULT]
    try:
        cfg = json.loads(CONFIG.read_text())
    except Exception:
        cfg = {}
    off = [str(x).lower() for x in cfg.get("disable", [])]
    for a in cfg.get("add", []):
        if a.get("url"):
            rows.append({"source": a.get("name") or a["url"], "section": a.get("section", ""), "url": a["url"], "market": bool(a.get("market"))})
    return [r for r in rows if not any(o in (r["source"] + " " + r["url"]).lower() for o in off)]


def _text(s):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", s or ""))).strip()


def _when(s):
    if not s:
        return None
    s = s.strip()
    try:
        t = parsedate_to_datetime(s)
    except Exception:
        try:
            t = datetime.fromisoformat(s.replace("Z", "+00:00"))
        except Exception:
            return None
    return t.replace(tzinfo=IST) if t.tzinfo is None else t


def parse(raw, source, section=""):
    """RSS 2.0 or Atom -> [{time, title, summary, source, link}]. Items without a title, link or date are dropped."""
    root = ET.fromstring(raw)
    out = []
    for it in root.iter():
        tag = it.tag.rsplit("}", 1)[-1]
        if tag not in ("item", "entry"):
            continue
        kid = {c.tag.rsplit("}", 1)[-1]: c for c in it}
        title = _text(kid["title"].text if "title" in kid else "")
        link = (kid["link"].text or kid["link"].get("href") or "").strip() if "link" in kid else ""
        if not link and "guid" in kid:
            link = (kid["guid"].text or "").strip()
        stamp = next((kid[k].text for k in ("pubDate", "published", "updated", "date") if k in kid), None)
        t = _when(stamp)
        if not (title and link.startswith("http") and t):
            continue
        body = next((kid[k].text for k in ("description", "summary") if k in kid), "")
        out.append({"time": t.astimezone(timezone.utc).isoformat(), "title": title, "summary": _text(body)[:300],
                    "source": source, "section": section, "link": link})
    return out


def _fetch(f):
    key = f["url"]
    try:
        items = parse(M.get(key, TIMEOUT), f["source"], f["section"])
        for i in items:
            i["market"] = f["market"]
        with _LOCK:
            _STATE[key] = {"t": time.time(), "items": items, "ok": True, "error": None, "n": len(items)}
    except Exception as e:
        with _LOCK:
            old = _STATE.get(key, {})
            _STATE[key] = {"t": time.time(), "items": old.get("items", []), "ok": False, "error": f"{type(e).__name__}: {str(e)[:80]}", "n": len(old.get("items", []))}


def refresh(force=False):
    """Fetch every feed that is older than REFRESH seconds, a few at a time."""
    due = [f for f in feeds() if force or time.time() - _STATE.get(f["url"], {}).get("t", 0) >= REFRESH]
    if due:
        with ThreadPoolExecutor(max_workers=6) as ex:
            list(ex.map(_fetch, due))


def _all(wait):
    if wait:
        refresh()
    with _LOCK:
        return [i for f in feeds() for i in _STATE.get(f["url"], {}).get("items", [])]


def _phrase(term):
    cs = len(term) <= 5 and term.upper() == term       # short names such as HAL, BEL, ITC must match as written
    return re.compile(r"(?<!\w)" + re.escape(term) + r"(?!\w)", 0 if cs else re.I)


def terms_from_query(q):
    """'railway stocks OR IRCTC OR RVNL' -> patterns for railway, IRCTC, RVNL."""
    out = []
    for part in re.split(r"\s+OR\s+", q or ""):
        part = re.sub(r"\b(stocks?|india|news)\b", " ", part.strip().strip('"'), flags=re.I).strip()
        if len(part) >= 3:
            out.append(_phrase(part))
    return out


def find(patterns=None, market=False, days=30, limit=30, wait=True):
    """Direct-feed headlines that mention any pattern (or market news when market=True), newest first."""
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    out, seen = [], set()
    for i in _all(wait):
        if datetime.fromisoformat(i["time"]) < cutoff:
            continue
        hay = i["title"] + " " + i["summary"]
        if market:
            if not (i["market"] or MARKETY.search(i["title"])):
                continue
        elif not any(p.search(hay) for p in patterns or []):
            continue
        k = re.sub(r"\W+", "", i["title"].lower())[:60]
        if k in seen:
            continue
        seen.add(k)
        out.append(i)
    out.sort(key=lambda x: x["time"], reverse=True)
    return out[:limit]


def status():
    with _LOCK:
        st = dict(_STATE)
    rows = []
    for f in feeds():
        s = st.get(f["url"])
        rows.append({"source": f["source"], "section": f["section"], "url": f["url"], "market": f["market"],
                     "checked": s and datetime.fromtimestamp(s["t"], timezone.utc).isoformat(timespec="seconds"),
                     "ok": s["ok"] if s else None, "items": s["n"] if s else 0, "error": s["error"] if s else None})
    return rows
