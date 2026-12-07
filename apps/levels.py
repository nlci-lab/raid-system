"""Numeric access-level tiers, replacing the old text `role` column.

Lower number = more privileged. Single source of truth for the thresholds
used across access/attendance/blog/dashboard/ildb/library.

Levels can carry an optional decimal sub-level (e.g. 1.1, 1.3) — these are
purely organizational/reporting labels within their whole-number tier and
carry the *same permissions* as that tier. All permission checks must
compare on tier(level), the floored whole number, never the raw level.

There is no such thing as an int level — every level, whole-tier or
sub-level, is a float. `users.level` is declared REAL (SQLite forces float
storage on every value regardless of what's inserted), and every constant
below is a float literal to match — never write a bare `1`, always `1.0`.

Every gated module should call current_level() (not query users.level
itself) so a real dev's "view as" override is honored everywhere uniformly.
"""

import sqlite3

from flask import session

from apps.db import USERS_DB

ANONYMOUS_LEVEL = 6.0

# Version 6 roles (see apps/roles.py for how a person gets one). Tier 2
# (data_manager) and the plain admin tier-1 account no longer exist as roles.
LEVEL_NAMES = {
    0.0: "developer",
    1.0: "RAID leadership",
    3.0: "RAID member",
    4.0: "NLCI staff",
    5.0: "outsider",
}

# Optional organizational sub-labels for specific decimal levels — same
# permissions as their whole-number tier, just a more specific title for
# display/reporting. Not every decimal needs an entry here; undefined
# decimals just show their tier's generic name.
SUB_LEVEL_LABELS = {
    0.1: "developer",
    0.2: "technical tester",
    1.1: "director",
    1.2: "senior manager",
    1.3: "manager",
}

# Sub-levels that get routed to their own dedicated dashboard instead of the
# shared one — value is the Flask endpoint name. A level not listed here
# (including plain 1.0 or 0.0) just uses the shared dashboard.index.
# 0.1-0.5 (developer/technical-tester/non-technical-tester/outside-developer/
# outside-tester) had stub dashboards, all removed 2026-09-12 -- those roles
# don't need a dashboard in raid-system at all, so they fall through to the
# shared hub like plain dev/admin does.
SUB_LEVEL_DASHBOARD_ENDPOINTS = {
    1.1: "dashboard.director_dashboard",
    1.2: "dashboard.senior_manager_dashboard",
    # 1.3 (manager) has no dashboard of its own -- that's RAID Manager Dash
    # (attendance.manager_dashboard), the real thing, not a stub clone of
    # the admin layout. Removed 2026-09-12.
    1.3: "attendance.manager_dashboard",
}


def tier(level):
    """The whole-number tier a (possibly decimal) level belongs to, still as
    a float. All permission checks compare against this, never the raw
    level, so sub-levels share their tier's permissions exactly."""
    return float(int(level))


def level_label(level):
    """Human label for a level: its specific sub-label if one is defined,
    else its tier's generic name."""
    if level in SUB_LEVEL_LABELS:
        return SUB_LEVEL_LABELS[level]
    if tier(level) == ANONYMOUS_LEVEL:
        return "anonymous"
    return LEVEL_NAMES.get(tier(level), "unknown")


def role_name(level):
    """The role as it is shown to people: just its name, capitalised for
    display ("Senior manager", "NLCI staff"). Never the level number."""
    if level in SUB_LEVEL_LABELS:
        name = SUB_LEVEL_LABELS[level]
    elif tier(level) == ANONYMOUS_LEVEL:
        name = "anonymous"
    else:
        name = LEVEL_NAMES.get(tier(level), "unknown")
    return name if name[:2].isupper() else name[:1].upper() + name[1:]  # keep "RAID ...", "NLCI ..."


def real_level():
    """The DB-stored level for the current session, ignoring any dev
    'view as' override. None if not logged in."""
    email = session.get("user_email")
    if not email:
        return None
    conn = sqlite3.connect(USERS_DB)
    try:
        row = conn.execute("SELECT level FROM users WHERE lower(email) = ?", (email.lower(),)).fetchone()
        return row[0] if row else None
    finally:
        conn.close()


def current_level():
    """Effective level for every permission check in the app: a real lvl-0
    dev's 'view as' override if one is set (session['view_as_level']), else
    the real DB level. Only a true dev (tier(real_level()) == 0.0) can have
    an override — see apps.dashboard.set_view_as."""
    level = real_level()
    if level is not None and tier(level) == 0.0:
        override = session.get("view_as_level")
        if override is not None:
            return override
    return level


ADMIN_LEVEL = 1.0     # dashboard page, roles page, audit log — developer + RAID leadership
                       # (also the ceiling for any future dev-only "backdoor" routes,
                       # which would additionally need to check level == 0.0)
ILDB_LEVEL = 1.0       # /internal-database — dev/admin only (browses every .db
                       # file in db/, including users.db/audit_log, not just ildb.db)
MANAGER_LEVEL = 3.0    # manager actions (attendance marking, blog creation, library
                       # accept/reject/return, access-request resolution) and
                       # attendance *visibility* — developer, RAID leadership and RAID members
VIEWER_LEVEL = 4.0     # profile page, languages, library browsing/requests —
                       # everyone logged in except outsiders (lvl-5): NLCI staff
                       # (any @nlife.in address) and above

# lvl-6 "anonymous" (not logged in) has no DB row — it's whoever
# app.py's require_login lets through via PUBLIC_ENDPOINTS. Currently only
# the home page is public for anonymous visitors.
