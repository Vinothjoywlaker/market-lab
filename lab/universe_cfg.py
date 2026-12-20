"""Which stocks Market Lab tracks. By default: Nifty 500 (plus every F&O stock for the price downloads).

To track more, create data/universe.json:
    {"index": "total_market"}
Choices for "index":
    nifty500        500 large and mid caps (default)
    total_market    Nifty Total Market, about 750 stocks (Nifty 500 + Microcap 250)
    microcap250     only the 250 microcaps (add to your own list with "extra")
Optional keys:
    "csv_url":  any NSE index list CSV with Symbol, Company Name, Industry columns (overrides "index")
    "extra":    ["SYMBOL", ...] stocks to add by hand (no sector name, so they show as 'Other')
    "exclude":  ["SYMBOL", ...] stocks to leave out, for example ones Yahoo cannot find

Bigger lists mean a longer first setup (about 1.5x for 750 stocks) and more calls to Yahoo; the downloader is
unchanged and still waits when Yahoo says slow down. A list that cannot be fetched falls back to Nifty 500."""
import csv
import io
import json

from sm import market as M

BASE = "https://nsearchives.nseindia.com/content/indices/"
LISTS = {"nifty500": BASE + "ind_nifty500list.csv",
         "total_market": BASE + "ind_niftytotalmarket_list.csv",
         "microcap250": BASE + "ind_niftymicrocap250_list.csv"}
CONFIG = M.DATA / "universe.json"


def config():
    try:
        return json.loads(CONFIG.read_text())
    except Exception:
        return {}


def rows(log=print):
    """[{Symbol, Company Name, Industry}] for the chosen list, minus 'exclude', plus 'extra'."""
    cfg = config()
    name = cfg.get("index", "nifty500")
    url = cfg.get("csv_url") or LISTS.get(name)
    if not url:
        log(f"universe.json: unknown index '{name}', using nifty500 (choices: {', '.join(LISTS)})")
        name, url = "nifty500", LISTS["nifty500"]
    try:
        out = list(csv.DictReader(io.StringIO(M.get(url).decode("utf-8-sig"))))
        if not out or "Symbol" not in out[0]:
            raise ValueError("no Symbol column")
    except Exception as e:
        if url == LISTS["nifty500"]:
            raise
        log(f"could not read {name} list ({str(e)[:60]}); using nifty500")
        out = list(csv.DictReader(io.StringIO(M.get(LISTS["nifty500"]).decode("utf-8-sig"))))
    skip = {s.upper() for s in cfg.get("exclude", [])}
    have = {r["Symbol"] for r in out}
    out = [r for r in out if r["Symbol"].upper() not in skip]
    out += [{"Symbol": s.upper(), "Company Name": s.upper(), "Industry": "Other"} for s in cfg.get("extra", []) if s.upper() not in have | skip]
    return out
