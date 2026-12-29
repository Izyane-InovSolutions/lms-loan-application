"""The signed-in staff member's home overview (api/_handlers/overview.js): people and
activity for auditors, the team for team leads."""
import datetime as dt

from accounts.auth import demo_enabled
from core.contract import documented
from core.rbac import can, require_user
from staff.db import fetch_all, now
from staff.views.audit import SELECT as AUDIT_COLUMNS
from staff.views.users import user_counts
from .common import DAY_MS, DB_TIME_ZONE, ms_before


@documented("GET", "/api/v1/overview")
def overview(request):
    viewer = require_user(request, staff=True)
    result = {"role": viewer["role"], "permissions": viewer["permissions"]}

    if can(viewer, "audit.view"):
        since = ms_before(now(), 14 * DAY_MS)
        recent = fetch_all(f"SELECT {AUDIT_COLUMNS} FROM audit_log ORDER BY id DESC LIMIT 8")
        # Node truncates to a day in the database's own time zone and then prints that
        # instant's UTC date (`new Date(day).toISOString().slice(0, 10)`): reproduced exactly.
        activity = fetch_all(f"""SELECT date_trunc('day', at AT TIME ZONE {DB_TIME_ZONE}) AT TIME ZONE {DB_TIME_ZONE} AS day, count(*)::int AS count
            FROM audit_log WHERE at >= %s GROUP BY 1 ORDER BY 1""", [since])
        result.update({
            # Where demo access is on, the sample staff count, so the walkthrough has a team.
            "userCounts": user_counts(include_demo=demo_enabled()),
            "recentActivity": recent,
            "activityByDay": [{"day": row["day"].astimezone(dt.timezone.utc).date().isoformat(), "count": row["count"]} for row in activity],
        })

    if can(viewer, "team.lead"):
        result["team"] = fetch_all('''SELECT id, name, email, role, status, referral_code AS "referralCode"
            FROM users WHERE manager_id = %s ORDER BY name''', [viewer["id"]])

    return result


ROUTES = [("GET", "/overview", overview)]
