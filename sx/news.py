"""Headlines for a sector, a stock or the whole market, tagged as results, policy or news.

Two kinds of source are merged: Google News (India edition, searched per topic, cached 15 minutes per query) and the
publishers' own RSS feeds (Mint, Moneycontrol, The Hindu, Hindu BusinessLine, Economic Times, Business Standard ...; see
sx/feeds.py). When both carry the same headline, the publisher's own copy is kept."""
import re
import time
import urllib.parse
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

from . import feeds as FD
from . import market as M

_CACHE = {}
RESULTS = re.compile(r"\b(q[1-4]|quarter|results?|profit|earnings|revenue|ebitda|net income|fy2\d)\b", re.I)
POLICY = re.compile(r"\b(rbi|sebi|government|govt|ministry|policy|budget|tariff|gst|duty|cabinet|regulat|ban|subsid|import|export curb|centre|minister)\b", re.I)
QUERY = {"Railways": "railway stocks OR IRCTC OR RVNL OR IRFC", "Energy": "power stocks OR oil gas stocks india OR coal india OR ntpc",
         "Infra": "infrastructure stocks india OR L&T order", "Cons Durables": "consumer durables stocks india OR dixon OR voltas OR havells",
         "Metal": "metal stocks india OR tata steel OR hindalco OR jsw steel", "Tourism": "hotel stocks india OR indigo OR tourism stocks",
         "Defence": "defence stocks india OR HAL OR BEL OR mazagon dock", "Auto": "auto stocks india OR maruti OR tata motors sales",
         "Chemicals": "chemical stocks india", "PSU Bank": "psu bank stocks OR SBI OR bank of baroda", "Cap Markets": "BSE share OR CDSL OR MCX OR capital market stocks",
         "Realty": "realty stocks india OR DLF OR godrej properties", "FMCG": "fmcg stocks india OR HUL OR ITC OR nestle india",
         "Fin Services": "nbfc stocks india OR bajaj finance", "Healthcare": "hospital stocks india OR apollo hospitals OR max healthcare",
         "IT": "IT stocks india OR infosys OR tcs OR wipro", "Bank": "bank stocks india OR HDFC bank OR ICICI bank", "Pharma": "pharma stocks india OR sun pharma OR usfda",
         "Media": "media stocks india OR zee OR sun tv OR PVR", "Cement": "cement stocks india OR ultratech OR ambuja"}


def tag(title):
    return "RESULTS" if RESULTS.search(title) else "POLICY" if POLICY.search(title) else "NEWS"


def search(q, days=30, limit=20):
    key = (q, days)
    if key in _CACHE and time.time() - _CACHE[key][0] < 900:
        return _CACHE[key][1]
    url = "https://news.google.com/rss/search?q=" + urllib.parse.quote(f"{q} when:{days}d") + "&hl=en-IN&gl=IN&ceid=IN:en"
    try:
        root = ET.fromstring(M.get(url))
    except Exception:
        return _CACHE.get(key, (0, []))[1]
    out, seen, cutoff = [], set(), datetime.now(timezone.utc) - timedelta(days=days)
    for it in root.iter("item"):
        src, title = it.findtext("source", ""), it.findtext("title", "")
        if src and title.endswith(" - " + src):
            title = title[: -len(src) - 3]
        k = title.lower()[:60]
        if k in seen:
            continue
        seen.add(k)
        try:
            t = parsedate_to_datetime(it.findtext("pubDate"))
        except Exception:
            continue
        if t < cutoff:
            continue
        out.append({"time": t.isoformat(), "title": title, "source": src, "link": it.findtext("link", ""), "tag": tag(title)})
    out.sort(key=lambda x: x["time"], reverse=True)
    _CACHE[key] = (time.time(), out[:limit])
    return out[:limit]


def _key(title):
    return re.sub(r"\W+", "", title.lower())[:60]


def merge(direct, google, limit):
    """Publisher items first (so they win a tie), then Google News; one line per headline, newest first."""
    out, seen = [], set()
    for h in list(direct) + list(google):
        k = _key(h["title"])
        if k in seen:
            continue
        seen.add(k)
        out.append({"time": h["time"], "title": h["title"], "source": h["source"], "link": h["link"], "tag": h.get("tag") or tag(h["title"])})
    out.sort(key=lambda x: x["time"], reverse=True)
    return out[:limit]


def _direct(h):
    return {**h, "tag": tag(h["title"])}


def sector(name, wait=True):
    q = QUERY.get(name, name + " stocks india")
    pats = FD.terms_from_query(q)
    if not wait:
        # whatever the background warmer already has: no waiting on the network
        return merge([_direct(h) for h in FD.find(pats, days=30, limit=20, wait=False)], _CACHE.get((q, 30), (0, []))[1], 20)
    return merge([_direct(h) for h in FD.find(pats, days=30, limit=20)], search(q), 20)


def warm(names):
    """Keep every sector's and the market's headlines fresh in the background."""
    FD.refresh()
    for n in names:
        sector(n)
        time.sleep(0.5)
    market()


def stock(sym, company):
    short = re.sub(r"\b(limited|ltd\.?|corporation|corp\.?|india|industries)\b", "", company or sym, flags=re.I).strip(" .,")
    pats = [FD._phrase(x) for x in {short, sym} if len(x) >= 2]
    return merge([_direct(h) for h in FD.find(pats, days=60, limit=12)], search(f'"{short}" OR {sym}', days=60, limit=12), 12)


def market():
    return merge([_direct(h) for h in FD.find(market=True, days=30, limit=30)], search("sensex OR nifty OR \"stock market\" india", days=30, limit=30), 30)
