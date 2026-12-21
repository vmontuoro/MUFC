"""The one place that says which Dribl season the site is built from.

Moving to a new season: update SEASON_ID / YEAR / CUTOFF here, add that year's
Over 45 Friday games to manual_games.FRIDAY_O45, and clear last season's records
out of overrides.json. Season ids come from
https://mc-api.dribl.com/api/list/seasons?disable_paging=true&tenant=w8zdBWPmBX
(or the `season=` value in an fv.dribl.com fixtures URL).
"""
import datetime as dt

SEASON_ID = "3vmZEpDdq5"          # 2027  (2026 was nPmrj2rmow)
YEAR = 2027
CUTOFF = dt.date(2027, 1, 1)      # earliest game shown anywhere on the site
END = dt.date(2027, 9, 20)        # last game captured; the daily refresh stops after this day
CLUB_ID = "RwNlbeedjr"            # Manningham United Blues FC
TENANT = "w8zdBWPmBX"             # Football Victoria
