#!/usr/bin/env python3
"""Server-side capture of Manningham United Blues' full-season home fixtures from
Dribl's JSON API, one file per ground -> build/raw_<ground>.txt (8-line format that
dribl_parse.py consumes).

Since 9 Dec 2026 Dribl's Cloudflare returns HTTP 403 to any bare HTTP client
(urllib/curl), even from a home connection. The API still answers normally when it is
called from inside a real browser page on fv.dribl.com, so this script now:
  1. opens https://fv.dribl.com/fixtures/ in headless Chrome (Playwright),
  2. lets Cloudflare's checks pass, then
  3. calls mc-api.dribl.com/api/fixtures with fetch() from inside that page.
Needs:  pip install playwright  (uses the runner's installed Google Chrome if present,
otherwise Playwright's Chromium: python -m playwright install chromium).

Season: pinned to SEASON below (override with env DRIBL_SEASON). The generators are
written for one season (cut-off dates, manual games), so moving to a new season is a
deliberate change, not automatic. The script prints a notice when Dribl's *current*
season differs from the pinned one and already has fixtures published.

Ground IDs are tenant-level and carry across seasons; if a run comes back empty,
grab fresh ones from the ground filter URLs on fv.dribl.com.
"""
import json, sys, time, urllib.parse
from datetime import datetime
from zoneinfo import ZoneInfo
import os

SEASON = os.environ.get("DRIBL_SEASON") or "nPmrj2rmow"   # 2026; 2027 = 3vmZEpDdq5
TENANT = "w8zdBWPmBX"
GROUNDS = {                      # filename stem -> (ground id, sane minimum count)
    "pettys":  ("gld49gj0mW", 250),
    "powl":    ("AnmYl5x1dz", 150),
    "timber":  ("jJmXYXRWNn", 0),
    "wilsons": ("gld4npypNW", 0),   # real Wilsons Rd Reserve id; expected 0 fixtures
}
SYD = ZoneInfo("Australia/Sydney")
HERE = os.path.dirname(os.path.abspath(__file__))
SITE = "https://fv.dribl.com/fixtures/"
API = "https://mc-api.dribl.com/api"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")

# Runs inside the page: same-origin-looking fetch that carries the Cloudflare cookies.
_JS_FETCH = """async (url) => {
  const r = await fetch(url, {headers: {Accept: "application/json"}, credentials: "include"});
  return {status: r.status, text: await r.text()};
}"""


class Browser:
    """Headless browser session parked on fv.dribl.com, used to call the API."""

    def __enter__(self):
        from playwright.sync_api import sync_playwright
        self._pw = sync_playwright().start()
        launch = dict(headless=True, args=["--disable-blink-features=AutomationControlled"])
        try:
            self._b = self._pw.chromium.launch(channel="chrome", **launch)   # real Chrome
            print("   browser: Google Chrome")
        except Exception:
            self._b = self._pw.chromium.launch(**launch)                     # bundled Chromium
            print("   browser: Playwright Chromium")
        self._ctx = self._b.new_context(user_agent=UA, locale="en-AU",
                                        timezone_id="Australia/Melbourne",
                                        viewport={"width": 1366, "height": 900})
        self.page = self._ctx.new_page()
        self._open_site()
        return self

    def _open_site(self):
        for n in range(3):
            resp = self.page.goto(SITE, wait_until="domcontentloaded", timeout=60000)
            try:
                self.page.wait_for_load_state("networkidle", timeout=30000)
            except Exception:
                pass
            title = self.page.title()
            status = resp.status if resp else None
            print(f"   opened {SITE} -> HTTP {status}, title {title!r}")
            if "Attention Required" not in title and "Just a moment" not in title:
                return
            time.sleep(10 * (n + 1))    # give a Cloudflare challenge time to clear
        raise SystemExit("FATAL: Cloudflare blocked the browser on fv.dribl.com "
                         f"(last title {title!r}). Capture from a home connection instead.")

    def get(self, url, tries=4):
        last = None
        for n in range(tries):
            try:
                r = self.page.evaluate(_JS_FETCH, url)
                if r["status"] == 200:
                    return json.loads(r["text"])
                last = f"HTTP {r['status']}: {r['text'][:200]!r}"
            except Exception as e:
                last = repr(e)
            time.sleep(2 * (n + 1))
        raise SystemExit(f"FATAL: could not fetch {url}\n  last error: {last}")

    def __exit__(self, *exc):
        try:
            self._b.close()
        finally:
            self._pw.stop()


def fetch_ground(br, gid, season=None):
    base = (f"{API}/fixtures"
            f"?season={season or SEASON}&tenant={TENANT}&ground={gid}")
    url, out, guard = base, [], 0
    while url and guard < 200:
        guard += 1
        j = br.get(url)
        out.extend(j.get("data", []))
        nxt = (j.get("links") or {}).get("next")
        if not nxt:
            break
        # links.next drops the query params -> lift just the cursor onto the full base
        cur = urllib.parse.parse_qs(urllib.parse.urlparse(nxt).query).get("cursor", [None])[0]
        if not cur:
            break
        url = base + "&cursor=" + urllib.parse.quote(cur)
    return out


def season_notice(br):
    """Flag (don't act on) a new Dribl season that already has fixtures."""
    try:
        seasons = br.get(f"{API}/list/seasons?disable_paging=true&tenant={TENANT}").get("data", [])
        cur = next((s for s in seasons if s.get("is_current")), None)
        if not cur or cur.get("value", cur.get("id")) == SEASON:
            return
        sid = cur.get("value", cur.get("id"))
        n = len(br.get(f"{API}/fixtures?season={sid}&tenant={TENANT}"
                       f"&ground={GROUNDS['pettys'][0]}").get("data", []))
        msg = (f"Dribl's current season is {cur.get('name')} ({sid}) but capture is pinned "
               f"to {SEASON}. Pettys fixtures published for it so far: {n}.")
        print(("::notice::" if n == 0 else "::warning::") + msg)
    except SystemExit as e:
        print(f"   (season check skipped: {e})")


def fmt(a):
    d = datetime.fromisoformat(a["date"].replace("Z", "+00:00")).astimezone(SYD)
    return "\n".join([
        d.strftime("%a %d %b %Y"),          # e.g. Sat 17 Jan 2026
        d.strftime("%H:%M"),                # 24h Sydney
        a["home_team_name"],
        "-",
        a["away_team_name"],
        f'{a["competition_name"]} | {a["league_name"]}',
        f'{a["ground_name"]} {a["field_name"]}',
        a.get("full_round", ""),
    ])


def main():
    summary = []
    ok = True
    print(f"Capturing season {SEASON} via headless browser")
    with Browser() as br:
        season_notice(br)
        captured = {stem: fetch_ground(br, gid) for stem, (gid, _) in GROUNDS.items()}
    for stem, (gid, floor) in GROUNDS.items():
        rows = captured[stem]
        text = "\n\n".join(fmt(f["attributes"]) for f in rows)
        path = os.path.join(HERE, f"raw_{stem}.txt")
        # Guard: never overwrite a good capture with a short/empty one.
        if len(rows) < floor:
            print(f"!! {stem}: {len(rows)} fixtures < expected minimum {floor} "
                  f"-- NOT writing (possible partial capture / API change)")
            ok = False
            continue
        with open(path, "w", encoding="utf-8", newline="") as fh:
            fh.write(text)
        dates = sorted(f["attributes"]["date"] for f in rows) if rows else []
        span = (f'{datetime.fromisoformat(dates[0].replace("Z","+00:00")).astimezone(SYD):%d %b}'
                f' -> {datetime.fromisoformat(dates[-1].replace("Z","+00:00")).astimezone(SYD):%d %b}'
                ) if dates else "(empty)"
        summary.append((stem, len(rows), span))
        print(f"   {stem}: {len(rows)} fixtures  [{span}]  -> {os.path.basename(path)}")
    if not ok:
        raise SystemExit("Capture failed a sanity floor -- see messages above. "
                         "Existing raw_*.txt left untouched.")
    print("\nCapture OK:", ", ".join(f"{s}={n}" for s, n, _ in summary))


if __name__ == "__main__":
    main()
