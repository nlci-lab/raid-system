"""Who is who in RAID-system (version 6): roles come from the e-mail address,
plus the RAID manager's own list of RAID members. Nobody is promoted by
hand-editing a number any more.

    e-mail                                   role                   level
    ---------------------------------------  ---------------------  -----
    raid_admin@nlife.in                      developer              0.1
    raid_director@nlife.in                   director               1.1
    raid_senior_manager@nlife.in             senior manager         1.2
    raid_manager@nlife.in                    manager                1.3
    anyone else @nlife.in the manager added  RAID member            3
    any other @nlife.in address              NLCI staff             4
    any other address                        outsider               5
    not signed in                            anonymous              6

The levels are still the numbers every module already checks (see
apps/levels.py: lower = more access, and a decimal is just a label inside its
whole tier). This module works out the number and keeps `users.level` in step
with it -- on every sign-in, whenever the manager changes the RAID members,
and once at start-up -- so no other module needed to change how it checks.

Three small tables live in users.db:
  raid_teams      the manager's named teams
  raid_members    who is a RAID member
  raid_team_members  which teams each member is in (a person can be in several)
  role_overrides  a developer's exceptions (e.g. an outside collaborator who
                  must be treated as NLCI staff). Rare; shown on the roles page.
"""

import sqlite3
from datetime import datetime

from apps.db import USERS_DB

DOMAIN = "nlife.in"

# The shared mailboxes that carry a leadership role. Whoever can sign in to
# one of these mailboxes holds the role. Change them here and nowhere else.
ROLE_MAILBOXES = {
    f"raid_admin@{DOMAIN}": 0.1,
    f"raid_director@{DOMAIN}": 1.1,
    f"raid_senior_manager@{DOMAIN}": 1.2,
    f"raid_manager@{DOMAIN}": 1.3,
}

RAID_MEMBER_LEVEL = 3.0
STAFF_LEVEL = 4.0
OUTSIDER_LEVEL = 5.0

# Why a person has the role they have (shown on the roles page).
REASON_MAILBOX = "role mailbox"
REASON_OVERRIDE = "developer override"
REASON_MEMBER = "added by the RAID manager"
REASON_DOMAIN = "nlife.in address"
REASON_OUTSIDER = "outside address"

_SCHEMA = """
    CREATE TABLE IF NOT EXISTS raid_teams (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL UNIQUE COLLATE NOCASE,
        created_by TEXT,
        created_at TEXT
    );
    CREATE TABLE IF NOT EXISTS raid_members (
        email TEXT PRIMARY KEY,
        team_id INTEGER REFERENCES raid_teams(id) ON DELETE SET NULL,
        added_by TEXT,
        added_at TEXT
    );
    CREATE TABLE IF NOT EXISTS raid_team_members (
        team_id INTEGER NOT NULL,
        email TEXT NOT NULL,
        PRIMARY KEY (team_id, email)
    );
    CREATE TABLE IF NOT EXISTS roles_meta (
        key TEXT PRIMARY KEY,
        value TEXT
    );
    CREATE TABLE IF NOT EXISTS role_overrides (
        email TEXT PRIMARY KEY,
        level REAL NOT NULL,
        note TEXT,
        set_by TEXT,
        set_at TEXT
    );
"""


def _now():
    return datetime.now().isoformat(timespec="seconds")


def get_conn():
    conn = sqlite3.connect(USERS_DB, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.executescript(_SCHEMA)
    _migrate_single_team(conn)
    _keep_v5_levels(conn)
    return conn


def _migrate_single_team(conn):
    """Early version 6 builds gave a member exactly one team (raid_members.team_id).
    Copy those into the many-to-many table, once."""
    if conn.execute("SELECT 1 FROM roles_meta WHERE key = 'teams_many'").fetchone():
        return
    conn.execute(
        "INSERT OR IGNORE INTO raid_team_members (team_id, email) "
        "SELECT team_id, email FROM raid_members WHERE team_id IS NOT NULL"
    )
    conn.execute("UPDATE raid_members SET team_id = NULL")
    conn.execute("INSERT INTO roles_meta (key, value) VALUES ('teams_many', '1')")
    conn.commit()


# Version 5 stored a hand-typed level per person. Version 6 works the level out from the
# e-mail address, so on the first start after the upgrade everybody who had a level above
# plain NLCI staff would silently drop to it (including the only developer). Carry those
# levels over once, as developer exceptions, so nobody loses access; a developer then
# reviews them in Users & roles and sets each to "automatic" when they are no longer needed.
_V5_LEVEL_MAP = {0.0: 0.1, 0.5: 0.2, 1.0: 1.0}


def _keep_v5_levels(conn):
    if conn.execute("SELECT 1 FROM roles_meta WHERE key = 'v5_levels_kept'").fetchone():
        return
    try:
        users = conn.execute("SELECT email, level FROM users WHERE email IS NOT NULL").fetchall()
    except sqlite3.OperationalError:  # no users table yet: nothing to carry over
        return
    kept = 0
    for u in users:
        email, old = clean(u["email"]), float(u["level"])
        if old >= STAFF_LEVEL or resolve(conn, email)[0] == old:
            continue  # already what the rule gives
        if int(old) == 0:
            new = old if old in (0.1, 0.2) else _V5_LEVEL_MAP.get(old, 0.2)
        elif int(old) == 1:
            new = _V5_LEVEL_MAP.get(old, old)
        else:
            new = RAID_MEMBER_LEVEL
        conn.execute(
            "INSERT OR IGNORE INTO role_overrides (email, level, note, set_by, set_at) VALUES (?, ?, ?, ?, ?)",
            (email, new, f"kept from version 5 (was {old:g})", "migration", _now()),
        )
        kept += 1
    conn.execute("INSERT INTO roles_meta (key, value) VALUES ('v5_levels_kept', ?)", (str(kept),))
    conn.commit()


def clean(email):
    return (email or "").strip().lower()


def is_staff_address(email):
    return clean(email).endswith("@" + DOMAIN)


# --------------------------------------------------------------------------
# the rule
# --------------------------------------------------------------------------
def resolve(conn, email):
    """(level, reason) for this e-mail address, by the table at the top."""
    email = clean(email)
    row = conn.execute("SELECT level FROM role_overrides WHERE email = ?", (email,)).fetchone()
    if row is not None:
        return float(row["level"]), REASON_OVERRIDE
    if email in ROLE_MAILBOXES:
        return ROLE_MAILBOXES[email], REASON_MAILBOX
    if not is_staff_address(email):
        return OUTSIDER_LEVEL, REASON_OUTSIDER
    if conn.execute("SELECT 1 FROM raid_members WHERE email = ?", (email,)).fetchone():
        return RAID_MEMBER_LEVEL, REASON_MEMBER
    return STAFF_LEVEL, REASON_DOMAIN


def level_for(email):
    conn = get_conn()
    try:
        return resolve(conn, email)[0]
    finally:
        conn.close()


def sync_user(email):
    """Write the resolved level into users.level for one person."""
    conn = get_conn()
    try:
        level, _ = resolve(conn, email)
        conn.execute("UPDATE users SET level = ? WHERE lower(email) = ? AND level != ?", (level, clean(email), level))
        conn.commit()
        return level
    finally:
        conn.close()


def sync_all():
    """Bring every user's stored level in line with the rule. Run at start-up."""
    conn = get_conn()
    try:
        changed = 0
        for user in conn.execute("SELECT id, email, level FROM users WHERE email IS NOT NULL").fetchall():
            level, _ = resolve(conn, user["email"])
            if float(user["level"]) != level:
                conn.execute("UPDATE users SET level = ? WHERE id = ?", (level, user["id"]))
                changed += 1
        conn.commit()
        return changed
    finally:
        conn.close()


# --------------------------------------------------------------------------
# RAID teams and members (the RAID manager's job)
# --------------------------------------------------------------------------
class RoleError(ValueError):
    """A user-facing reason an assignment was refused."""


def teams():
    conn = get_conn()
    try:
        return conn.execute(
            "SELECT t.id, t.name, COUNT(m.email) AS members FROM raid_teams t "
            "LEFT JOIN raid_team_members m ON m.team_id = t.id GROUP BY t.id ORDER BY t.name COLLATE NOCASE"
        ).fetchall()
    finally:
        conn.close()


def create_team(name, by):
    name = " ".join((name or "").split())
    if not name or len(name) > 60:
        raise RoleError("Give the team a name (up to 60 characters).")
    conn = get_conn()
    try:
        conn.execute("INSERT INTO raid_teams (name, created_by, created_at) VALUES (?, ?, ?)", (name, clean(by), _now()))
        conn.commit()
    except sqlite3.IntegrityError:
        raise RoleError(f"There is already a team called “{name}”.")
    finally:
        conn.close()
    return name


def rename_team(team_id, name):
    name = " ".join((name or "").split())
    if not name or len(name) > 60:
        raise RoleError("Give the team a name (up to 60 characters).")
    conn = get_conn()
    try:
        conn.execute("UPDATE raid_teams SET name = ? WHERE id = ?", (name, team_id))
        conn.commit()
    except sqlite3.IntegrityError:
        raise RoleError(f"There is already a team called “{name}”.")
    finally:
        conn.close()


def delete_team(team_id):
    """Its members stay RAID members (and keep their other teams)."""
    conn = get_conn()
    try:
        conn.execute("DELETE FROM raid_team_members WHERE team_id = ?", (team_id,))
        conn.execute("DELETE FROM raid_teams WHERE id = ?", (team_id,))
        conn.commit()
    finally:
        conn.close()


def _team_or_none(conn, team_id):
    if team_id in (None, "", 0, "0"):
        return None
    row = conn.execute("SELECT id FROM raid_teams WHERE id = ?", (team_id,)).fetchone()
    if row is None:
        raise RoleError("That team no longer exists.")
    return row["id"]


def add_member(email, team_id, by):
    """Make an NLCI-staff person a RAID member (level 3), optionally in a team."""
    email = clean(email)
    if not is_staff_address(email):
        raise RoleError(f"Only @{DOMAIN} addresses can be RAID members.")
    if email in ROLE_MAILBOXES:
        raise RoleError("That is a role mailbox, it already has its own role.")
    conn = get_conn()
    try:
        if conn.execute("SELECT 1 FROM users WHERE lower(email) = ?", (email,)).fetchone() is None:
            raise RoleError("That person has not signed in to RAID-system yet.")
        team = _team_or_none(conn, team_id)
        conn.execute(
            "INSERT OR IGNORE INTO raid_members (email, added_by, added_at) VALUES (?, ?, ?)",
            (email, clean(by), _now()),
        )
        if team is not None:
            conn.execute("INSERT OR IGNORE INTO raid_team_members (team_id, email) VALUES (?, ?)", (team, email))
        conn.commit()
    finally:
        conn.close()
    sync_user(email)


def join_team(email, team_id):
    """Put a RAID member in one more team (they keep the ones they have)."""
    email = clean(email)
    conn = get_conn()
    try:
        team = _team_or_none(conn, team_id)
        if team is None:
            raise RoleError("Choose a team.")
        if conn.execute("SELECT 1 FROM raid_members WHERE email = ?", (email,)).fetchone() is None:
            raise RoleError("That person is not a RAID member.")
        conn.execute("INSERT OR IGNORE INTO raid_team_members (team_id, email) VALUES (?, ?)", (team, email))
        conn.commit()
    finally:
        conn.close()


def leave_team(email, team_id):
    """Take a member out of one team; they stay a RAID member."""
    conn = get_conn()
    try:
        conn.execute("DELETE FROM raid_team_members WHERE team_id = ? AND email = ?", (team_id, clean(email)))
        conn.commit()
    finally:
        conn.close()


def remove_member(email):
    """Back to plain NLCI staff (and out of every team)."""
    email = clean(email)
    conn = get_conn()
    try:
        conn.execute("DELETE FROM raid_members WHERE email = ?", (email,))
        conn.execute("DELETE FROM raid_team_members WHERE email = ?", (email,))
        conn.commit()
    finally:
        conn.close()
    sync_user(email)


def members():
    """Every RAID member, each with a `teams` list of (id, name) they are in."""
    conn = get_conn()
    try:
        rows = conn.execute(
            "SELECT m.email, COALESCE(NULLIF(u.name, ''), m.email) AS name, u.id AS user_id, u.level "
            "FROM raid_members m LEFT JOIN users u ON lower(u.email) = m.email "
            "ORDER BY name COLLATE NOCASE"
        ).fetchall()
        by_person = {}
        for r in conn.execute(
            "SELECT tm.email, t.id, t.name FROM raid_team_members tm JOIN raid_teams t ON t.id = tm.team_id "
            "ORDER BY t.name COLLATE NOCASE"
        ):
            by_person.setdefault(r["email"], []).append({"id": r["id"], "name": r["name"]})
        return [dict(r, teams=by_person.get(r["email"], [])) for r in rows]
    finally:
        conn.close()


def candidates():
    """NLCI staff who could be added as RAID members."""
    conn = get_conn()
    try:
        rows = conn.execute(
            "SELECT COALESCE(NULLIF(name, ''), email) AS name, lower(email) AS email FROM users "
            "WHERE email IS NOT NULL ORDER BY name COLLATE NOCASE"
        ).fetchall()
        taken = {r["email"] for r in conn.execute("SELECT email FROM raid_members")}
        return [
            r for r in rows
            if is_staff_address(r["email"]) and r["email"] not in taken and r["email"] not in ROLE_MAILBOXES
        ]
    finally:
        conn.close()


# --------------------------------------------------------------------------
# developer overrides
# --------------------------------------------------------------------------
def set_override(email, level, note, by):
    email = clean(email)
    conn = get_conn()
    try:
        if level is None:
            conn.execute("DELETE FROM role_overrides WHERE email = ?", (email,))
        else:
            conn.execute(
                "INSERT INTO role_overrides (email, level, note, set_by, set_at) VALUES (?, ?, ?, ?, ?) "
                "ON CONFLICT(email) DO UPDATE SET level = excluded.level, note = excluded.note, "
                "set_by = excluded.set_by, set_at = excluded.set_at",
                (email, float(level), (note or "").strip()[:120], clean(by), _now()),
            )
        conn.commit()
    finally:
        conn.close()
    sync_user(email)


def everyone():
    """All users with their role and the reason for it (the roles page)."""
    conn = get_conn()
    try:
        out = []
        for u in conn.execute(
            "SELECT id, name, email, level, last_login_at FROM users WHERE email IS NOT NULL ORDER BY level, name COLLATE NOCASE"
        ).fetchall():
            level, reason = resolve(conn, u["email"])
            team_names = [r["name"] for r in conn.execute(
                "SELECT t.name FROM raid_team_members m JOIN raid_teams t ON t.id = m.team_id WHERE m.email = ? "
                "ORDER BY t.name COLLATE NOCASE",
                (clean(u["email"]),),
            )]
            out.append({
                "id": u["id"], "name": u["name"] or u["email"], "email": u["email"], "level": level,
                "reason": reason, "team": ", ".join(team_names), "last_login_at": u["last_login_at"],
            })
        return out
    finally:
        conn.close()
