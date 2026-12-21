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

Season and club come from build/season.py (env DRIBL_SEASON overrides the season).
Only Manningham United's games are fetched (club filter), then split by ground into
the four raw files; away games at other grounds are dropped. The script prints a
notice when Dribl's *current* season differs from the pinned one.
"""
import json, sys, time, urllib.parse
from datetime import datetime
from zoneinfo import ZoneInfo
import os

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import season as _season
SEASON = os.environ.get("DRIBL_SEASON") or _season.SEASON_ID
TENANT = _season.TENANT
CLUB = _season.CLUB_ID
# Only Manningham United's own games are fetched (club filter), then split by home
# ground. Games at any other ground (away games) are dropped: the site is about the
# club's own grounds. filename stem -> Dribl ground_name
GROUNDS = {
    "pettys":  "Pettys Reserve",
    "powl":    "Powerful Owl Park",
    "timber":  "Timber Ridge Reserve",
    "wilsons": "Wilsons Rd Reserve",   # club has no access; expected 0 fixtures
}
MIN_HOME_GAMES = 100   # sanity floor across all four grounds (2027 draw: ~210)
SYD = ZoneInfo("Australia/Sydney")
HERE = os.path.dirname(os.path.abspath(__file__))
SITE = "https://fv.dribl.com/fixtures/"
API = "https://mc-api.dribl.com/api"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")

# Runs inside the page: same-origin-looking fetch that carries the Cloudflare cookies.
_JS_FETCH = """async (url) => {
  const r = await fetch(url, {headers: {Accept: "application/json"}, credentials: "omit"});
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
        self.api_seen = []     # (status, url) of the site's own API calls, for diagnostics
        self.page.on("response", lambda r: self.api_seen.append((r.status, r.url))
                     if "mc-api.dribl.com" in r.url else None)
        self._open_site()
        for st, u in self.api_seen[:6]:
            print(f"   site's own API call: HTTP {st}  {u[:110]}")
        self._nav = None       # second tab for top-level API navigation (fallback)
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

    def _via_fetch(self, url):
        r = self.page.evaluate(_JS_FETCH, url)
        if r["status"] != 200:
            raise RuntimeError(f"fetch HTTP {r['status']}: {r['text'][:200]!r}")
        return json.loads(r["text"])

    def _via_nav(self, url):
        # Open the API URL as a page of its own, as a person pasting the link would.
        if self._nav is None:
            self._nav = self._ctx.new_page()
            self._nav.set_extra_http_headers({"Referer": SITE})
        resp = self._nav.goto(url, wait_until="domcontentloaded", timeout=60000)
        body = resp.text() if resp else ""
        if not resp or resp.status != 200:
            raise RuntimeError(f"nav HTTP {resp.status if resp else None}: {body[:200]!r}")
        return json.loads(body)

    def get(self, url, tries=3):
        last = []
        for n in range(tries):
            for how in (self._via_fetch, self._via_nav):
                try:
                    return how(url)
                except Exception as e:
                    last.append(f"{how.__name__}: {str(e)[:300]}")
            time.sleep(3 * (n + 1))
        raise SystemExit(f"FATAL: could not fetch {url}\n  errors: " + "\n          ".join(last[-2:]))

    def __exit__(self, *exc):
        try:
            self._b.close()
        finally:
            self._pw.stop()


def fetch_club(br, season=None):
    base = (f"{API}/fixtures"
            f"?season={season or SEASON}&tenant={TENANT}&club={CLUB}")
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
                       f"&club={CLUB}").get("data", []))
        msg = (f"Dribl's current season is {cur.get('name')} ({sid}) but capture is pinned "
               f"to {SEASON} in build/season.py. Club fixtures on its first page: {n}.")
        print(("::notice::" if n == 0 else "::warning::") + msg)
    except SystemExit as e:
        print(f"   (season check skipped: {e})")


def fmt(a):
    d = datetime.fromisoformat(a["date"].replace("Z", "+00:00")).astimezone(SYD)
    v = lambda k, blank="TBC": (a.get(k) or blank)   # Dribl sends null for byes / unset fields
    return "\n".join([
        d.strftime("%a %d %b %Y"),          # e.g. Sat 17 Jan 2026
        d.strftime("%H:%M"),                # 24h Sydney
        v("home_team_name"),
        "-",
        v("away_team_name", "No Team"),
        f'{v("competition_name")} | {v("league_name")}',
        f'{v("ground_name")} {v("field_name", "")}'.strip(),
        v("full_round", ""),
    ])


def main():
    print(f"Capturing season {SEASON}, club {CLUB}, via headless browser")
    with Browser() as br:
        season_notice(br)
        rows = fetch_club(br)
    by_ground = {name: [] for name in GROUNDS.values()}
    elsewhere = 0
    for f in rows:
        a = f["attributes"]
        local_day = datetime.fromisoformat(a["date"].replace("Z", "+00:00")).astimezone(SYD).date()
        if local_day < _season.CUTOFF or local_day > _season.END:
            continue                       # outside the season window in build/season.py
        if a.get("ground_name") in by_ground:
            by_ground[a["ground_name"]].append(a)
        else:
            elsewhere += 1
    home = sum(len(v) for v in by_ground.values())
    print(f"   {len(rows)} club fixtures: {home} at our grounds, {elsewhere} elsewhere (dropped)")
    # Guard: never overwrite a good capture with a short/empty one.
    if home < MIN_HOME_GAMES:
        raise SystemExit(f"Capture failed: only {home} fixtures at our grounds "
                         f"(< {MIN_HOME_GAMES}). Existing raw_*.txt left untouched.")
    summary = []
    for stem, name in GROUNDS.items():
        games = sorted(by_ground[name], key=lambda a: a["date"])
        path = os.path.join(HERE, f"raw_{stem}.txt")
        with open(path, "w", encoding="utf-8", newline="") as fh:
            fh.write("\n\n".join(fmt(a) for a in games))
        span = (f'{datetime.fromisoformat(games[0]["date"].replace("Z","+00:00")).astimezone(SYD):%d %b %Y}'
                f' -> {datetime.fromisoformat(games[-1]["date"].replace("Z","+00:00")).astimezone(SYD):%d %b %Y}'
                ) if games else "(empty)"
        summary.append((stem, len(games)))
        print(f"   {stem}: {len(games)} fixtures  [{span}]  -> {os.path.basename(path)}")
    print("\nCapture OK:", ", ".join(f"{s}={n}" for s, n in summary))


if __name__ == "__main__":
    main()
