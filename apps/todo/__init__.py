"""My Week -- a personal to-do planner for the current week.

Every logged-in user gets their own private list: tasks belong to the
signed-in e-mail and no route ever reads or changes another user's rows.
Laid out like the department's weekly-plan sheet: one list per week, each row
having the work, an optional due date and an actual status
(Not started / In progress / Done / Blocked).

Routes (all require login):
    GET  /todo                  the week board (?week=YYYY-MM-DD, any date in it)
    POST /todo/add              add a task
    POST /todo/<id>/toggle      tick / untick (JSON when called with fetch)
    POST /todo/<id>/status      set the status (JSON when called with fetch)
    POST /todo/<id>/edit        change title, note, due date, status, priority
    POST /todo/<id>/delete      remove a task
    POST /todo/carry-over       move last week's unfinished tasks into this week
    POST /todo/clear-done       remove this week's completed tasks
"""

import sqlite3
from datetime import date, datetime, timedelta, timezone

from flask import Blueprint, abort, flash, jsonify, redirect, render_template, request, session, url_for

from apps.auth import login_required
from apps.levels import current_level, tier
from apps.db import TODO_DB, USERS_DB

todo = Blueprint("todo", __name__, template_folder="templates")


@todo.before_request
def _raid_members_only():
    """My Week is for RAID members and above (version 6)."""
    level = current_level()
    if level is None or tier(level) > 3:
        abort(403)

TITLE_MAX = 200
NOTE_MAX = 1000
PRIORITIES = {1: "High", 2: "Normal", 3: "Low"}
STATUSES = ("Not started", "In progress", "Done", "Blocked")
DEFAULT_STATUS = STATUSES[0]
DONE_STATUS = "Done"
DEFAULT_PRIORITY = 2

_SCHEMA = """
    CREATE TABLE IF NOT EXISTS tasks (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_email TEXT NOT NULL,
        title TEXT NOT NULL,
        notes TEXT,
        week_start TEXT NOT NULL,      -- the Monday of the week this task belongs to
        day TEXT,                      -- due date (any date), or NULL = none
        priority INTEGER NOT NULL DEFAULT 2,
        done INTEGER NOT NULL DEFAULT 0,
        done_at TEXT,
        created_at TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'Not started'
    );
    CREATE INDEX IF NOT EXISTS idx_tasks_user_week ON tasks (user_email, week_start);
"""


def get_conn():
    conn = sqlite3.connect(TODO_DB)
    conn.row_factory = sqlite3.Row
    conn.executescript(_SCHEMA)
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(tasks)")}
    if "status" not in cols:  # table made before statuses existed
        conn.execute("ALTER TABLE tasks ADD COLUMN status TEXT NOT NULL DEFAULT 'Not started'")
        conn.execute("UPDATE tasks SET status = 'Done' WHERE done = 1")
        conn.commit()
    if "assigned_by" not in cols:  # tasks a manager hands to a team member
        conn.execute("ALTER TABLE tasks ADD COLUMN assigned_by TEXT")
        conn.commit()
    if "position" not in cols:  # the owner's drag-and-drop order within a week
        conn.execute("ALTER TABLE tasks ADD COLUMN position INTEGER")
        conn.commit()
    return conn


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------
# RAID works on India time. The server clock runs on UTC, which is still
# "yesterday" until 05:30 IST, so "today" and "this week" must not come from
# date.today() / datetime.now().
IST = timezone(timedelta(hours=5, minutes=30))


def today_ist():
    return datetime.now(IST).date()


def _now():
    return datetime.now(IST).replace(tzinfo=None).isoformat(timespec="seconds")


def week_start_of(d):
    """Monday of the week containing d."""
    return d - timedelta(days=d.weekday())


def _parse_date(text):
    try:
        return date.fromisoformat((text or "").strip())
    except ValueError:
        return None


def _requested_week():
    """Monday of the week named by ?week= / the form's `week` field; falls
    back to the current week for anything missing or malformed."""
    raw = request.values.get("week")
    d = _parse_date(raw) if raw else None
    return week_start_of(d or today_ist())


def _me():
    return (session.get("user_email") or "").lower()


def week_label(monday):
    sunday = monday + timedelta(days=6)
    if monday.year != sunday.year:
        return f"{monday.day} {monday:%b %Y} – {sunday.day} {sunday:%b %Y}"
    if monday.month != sunday.month:
        return f"{monday.day} {monday:%b} – {sunday.day} {sunday:%b %Y}"
    return f"{monday.day} – {sunday.day} {sunday:%b %Y}"


def _back(monday):
    return redirect(url_for("todo.index", week=monday.isoformat()))


class TaskGone(Exception):
    """The task doesn't exist, or isn't the signed-in user's. Both look the
    same on purpose, so nobody can probe for other people's task ids."""


@todo.errorhandler(TaskGone)
def _task_gone(_exc):
    # fetch() callers (the page's own JS) get a plain 404 and just refresh the
    # list; a normal form post -- e.g. a stale tab -- is sent back to the list
    # with a note instead of a dead "page not found".
    if request.headers.get("X-Requested-With") == "fetch":
        return jsonify(error="gone"), 404
    flash("That task no longer exists. The list has been refreshed.", "error")
    return redirect(url_for("todo.index", week=request.values.get("week") or ""))


def _own_task(conn, task_id):
    row = conn.execute(
        "SELECT * FROM tasks WHERE id = ? AND user_email = ?", (task_id, _me())
    ).fetchone()
    if row is None:
        conn.close()
        raise TaskGone()
    return row


def _clean_fields():
    """Validate the add/edit form. Returns (title, notes, due, priority,
    status) or None after flashing why it isn't acceptable."""
    title = " ".join((request.form.get("title") or "").split())
    notes = (request.form.get("notes") or "").strip()
    if not title:
        flash("Give the task a title.", "error")
        return None
    if len(title) > TITLE_MAX:
        flash(f"Title is too long (max {TITLE_MAX} characters).", "error")
        return None
    if len(notes) > NOTE_MAX:
        flash(f"Note is too long (max {NOTE_MAX} characters).", "error")
        return None

    raw_due = (request.form.get("due") or "").strip()
    due = _parse_date(raw_due)
    if raw_due and due is None:
        flash("That due date isn't a valid date.", "error")
        return None

    try:
        priority = int(request.form.get("priority", DEFAULT_PRIORITY))
    except ValueError:
        priority = DEFAULT_PRIORITY
    if priority not in PRIORITIES:
        priority = DEFAULT_PRIORITY

    status = request.form.get("status") or DEFAULT_STATUS
    if status not in STATUSES:
        status = DEFAULT_STATUS

    return title, notes or None, due.isoformat() if due else None, priority, status


def _name_for(email):
    """Display name for someone's email (their email if they have no name)."""
    if not email:
        return ""
    conn = sqlite3.connect(USERS_DB)
    row = conn.execute("SELECT name FROM users WHERE lower(email) = ?", (email.lower(),)).fetchone()
    conn.close()
    return (row[0] if row and row[0] else email)


def assign_task(to_email, by_email, title, notes, due, priority):
    """Create a task in someone else's plan on a manager's behalf. The task
    lands in the week its due date falls in (this week when there is none)."""
    due_date = _parse_date(due) if due else None
    monday = week_start_of(due_date or today_ist())
    conn = get_conn()
    cur = conn.execute(
        "INSERT INTO tasks (user_email, title, notes, week_start, day, priority, status, done, created_at, assigned_by) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?, ?)",
        (to_email.lower(), title, notes or None, monday.isoformat(),
         due_date.isoformat() if due_date else None, priority, DEFAULT_STATUS, _now(), by_email.lower()),
    )
    conn.commit()
    conn.close()
    return cur.lastrowid


def open_assigned_counts(by_email):
    """{member_email: number of not-yet-done tasks this manager assigned}."""
    conn = get_conn()
    rows = conn.execute(
        "SELECT user_email, COUNT(*) AS n FROM tasks WHERE assigned_by = ? AND done = 0 GROUP BY user_email",
        (by_email.lower(),),
    ).fetchall()
    conn.close()
    return {r["user_email"].lower(): r["n"] for r in rows}


def _task_dict(row, today):
    day = _parse_date(row["day"])
    overdue = bool(not row["done"] and day is not None and day < today)
    return {
        "id": row["id"],
        "title": row["title"],
        "notes": row["notes"] or "",
        "day": row["day"] or "",
        "priority": row["priority"],
        "priority_label": PRIORITIES.get(row["priority"], "Normal"),
        "done": bool(row["done"]),
        "status": row["status"],
        "assigned_by": row["assigned_by"] or "",
        "assigned_by_name": _name_for(row["assigned_by"]),
        "overdue": overdue,
        "due_label": f"{day.day} {day:%b %Y}" if day else "",
    }


def _progress(conn, monday):
    row = conn.execute(
        "SELECT COUNT(*) AS total, COALESCE(SUM(done), 0) AS done FROM tasks "
        "WHERE user_email = ? AND week_start = ?",
        (_me(), monday.isoformat()),
    ).fetchone()
    total, done = row["total"], int(row["done"])
    return {"total": total, "done": done, "pct": round(100 * done / total) if total else 0}


def week_summary(email):
    """This week's progress for one person (used on the profile page)."""
    monday = week_start_of(today_ist())
    conn = get_conn()
    row = conn.execute(
        "SELECT COUNT(*) AS total, COALESCE(SUM(done), 0) AS done, "
        "COALESCE(SUM(CASE WHEN done = 0 AND day IS NOT NULL AND day < ? THEN 1 ELSE 0 END), 0) AS overdue "
        "FROM tasks WHERE user_email = ? AND week_start = ?",
        (today_ist().isoformat(), (email or "").lower(), monday.isoformat()),
    ).fetchone()
    conn.close()
    total, done = row["total"], int(row["done"])
    return {
        "label": week_label(monday), "total": total, "done": done, "overdue": int(row["overdue"]),
        "pct": round(100 * done / total) if total else 0,
    }


def team_week(raw_week=None):
    """Read-only roll-up of everyone's plan for one week, for the RAID Manager
    Dash "Team weekly plan" tab. Lists every RAID member and leader (level <= 3) --
    people with nothing planned show up too, because an empty week is exactly
    what a manager wants to notice."""
    d = _parse_date(raw_week) if raw_week else None
    today = today_ist()
    this_monday = week_start_of(today)
    monday = week_start_of(d or today)

    conn = get_conn()
    conn.execute("ATTACH DATABASE ? AS users", (str(USERS_DB),))
    people = conn.execute(
        "SELECT LOWER(email) AS email, COALESCE(NULLIF(name, ''), email) AS name "
        "FROM users.users WHERE level <= 3 AND email IS NOT NULL ORDER BY name COLLATE NOCASE"
    ).fetchall()
    rows = conn.execute(
        "SELECT * FROM tasks WHERE week_start = ? "
        "ORDER BY position IS NULL, position, done, COALESCE(day, '9999-12-31'), priority, id",
        (monday.isoformat(),),
    ).fetchall()
    conn.close()

    by_user = {}
    for row in rows:
        by_user.setdefault(row["user_email"].lower(), []).append(_task_dict(row, today))

    team, total, done, overdue = [], 0, 0, 0
    for person in people:
        tasks = by_user.get(person["email"], [])
        n_done = sum(1 for t in tasks if t["done"])
        n_over = sum(1 for t in tasks if t["overdue"])
        total += len(tasks); done += n_done; overdue += n_over
        team.append({
            "name": person["name"], "email": person["email"], "tasks": tasks,
            "total": len(tasks), "done": n_done, "overdue": n_over,
            "pct": round(100 * n_done / len(tasks)) if tasks else 0,
        })
    # people with a plan first, then the ones who haven't planned yet
    me = _me()
    for p in team:
        p["is_me"] = p["email"] == me
    # people with a plan first, then the ones who haven't planned yet
    team.sort(key=lambda p: (p["total"] == 0, p["name"].lower()))
    return {
        "monday": monday.isoformat(), "label": week_label(monday),
        "prev_week": (monday - timedelta(days=7)).isoformat(),
        "next_week": (monday + timedelta(days=7)).isoformat(),
        "is_this_week": monday == this_monday,
        "team": team, "total": total, "done": done, "overdue": overdue,
        "planned": sum(1 for p in team if p["total"]), "people": len(team),
        "pct": round(100 * done / total) if total else 0,
    }


# --------------------------------------------------------------------------
# routes
# --------------------------------------------------------------------------
@todo.route("/todo")
@login_required
def index():
    monday = _requested_week()
    today = today_ist()
    this_monday = week_start_of(today)

    conn = get_conn()
    rows = conn.execute(
        "SELECT * FROM tasks WHERE user_email = ? AND week_start = ? "
        "ORDER BY position IS NULL, position, done, COALESCE(day, '9999-12-31'), priority, id",
        (_me(), monday.isoformat()),
    ).fetchall()
    prev_open = conn.execute(
        "SELECT COUNT(*) FROM tasks WHERE user_email = ? AND week_start = ? AND done = 0",
        (_me(), (monday - timedelta(days=7)).isoformat()),
    ).fetchone()[0]
    progress = _progress(conn, monday)
    conn.close()

    tasks = [_task_dict(row, today) for row in rows]

    return render_template(
        "todo.html",
        monday=monday.isoformat(),
        sunday=(monday + timedelta(days=6)).isoformat(),
        label=week_label(monday),
        prev_week=(monday - timedelta(days=7)).isoformat(),
        next_week=(monday + timedelta(days=7)).isoformat(),
        is_this_week=monday == this_monday,
        relation="past" if monday < this_monday else "future" if monday > this_monday else "current",
        tasks=tasks,
        progress=progress,
        carry_over_count=prev_open if monday >= this_monday else 0,
        priorities=PRIORITIES,
        statuses=STATUSES,
        default_due=today.isoformat() if monday == this_monday else "",
    )


@todo.route("/todo/add", methods=["POST"])
@login_required
def add():
    monday = _requested_week()
    fields = _clean_fields()
    if fields is None:
        return _back(monday)
    title, notes, due, priority, status = fields
    conn = get_conn()
    conn.execute(
        "INSERT INTO tasks (user_email, title, notes, week_start, day, priority, status, done, done_at, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (_me(), title, notes, monday.isoformat(), due, priority, status,
         int(status == DONE_STATUS), _now() if status == DONE_STATUS else None, _now()),
    )
    conn.commit()
    conn.close()
    return _back(monday)


@todo.route("/todo/<int:task_id>/toggle", methods=["POST"])
@login_required
def toggle(task_id):
    conn = get_conn()
    task = _own_task(conn, task_id)
    return _set_status(conn, task, DEFAULT_STATUS if task["done"] else DONE_STATUS)


@todo.route("/todo/reorder", methods=["POST"])
@login_required
def reorder():
    """Save the order the owner dragged the week's tasks into. `order` is the
    comma-separated task ids, top to bottom; only the signed-in user's own
    tasks of that week are accepted, so ids can't be used to touch anyone
    else's rows."""
    monday = _requested_week()
    try:
        ids = [int(x) for x in (request.form.get("order") or "").split(",") if x.strip()]
    except ValueError:
        abort(400)
    if not ids or len(ids) != len(set(ids)) or len(ids) > 500:
        abort(400)
    conn = get_conn()
    mine = {
        r["id"]
        for r in conn.execute(
            "SELECT id FROM tasks WHERE user_email = ? AND week_start = ?", (_me(), monday.isoformat())
        )
    }
    if not set(ids) <= mine:
        conn.close()
        abort(400)
    # tasks not in the list (e.g. added in another tab meanwhile) keep going after
    rest = [i for i in sorted(mine) if i not in set(ids)]
    for pos, task_id in enumerate(ids + rest, start=1):
        conn.execute("UPDATE tasks SET position = ? WHERE id = ?", (pos, task_id))
    conn.commit()
    conn.close()
    if request.headers.get("X-Requested-With") == "fetch":
        return jsonify(ok=True)
    return _back(monday)


@todo.route("/todo/<int:task_id>/status", methods=["POST"])
@login_required
def set_status(task_id):
    conn = get_conn()
    task = _own_task(conn, task_id)
    status = request.form.get("status")
    if status not in STATUSES:
        conn.close()
        abort(400)
    return _set_status(conn, task, status)


def _set_status(conn, task, status):
    done = int(status == DONE_STATUS)
    conn.execute(
        "UPDATE tasks SET status = ?, done = ?, done_at = ? WHERE id = ?",
        (status, done, _now() if done else None, task["id"]),
    )
    conn.commit()
    monday = date.fromisoformat(task["week_start"])
    progress = _progress(conn, monday)
    conn.close()
    if request.headers.get("X-Requested-With") == "fetch":
        return jsonify(done=bool(done), status=status, progress=progress)
    return _back(monday)


@todo.route("/todo/<int:task_id>/edit", methods=["POST"])
@login_required
def edit(task_id):
    conn = get_conn()
    task = _own_task(conn, task_id)
    monday = date.fromisoformat(task["week_start"])
    if task["assigned_by"]:
        conn.close()
        flash("This task was assigned to you, so only its status can be changed.", "error")
        return _back(monday)
    fields = _clean_fields()
    if fields is None:
        conn.close()
        return _back(monday)
    title, notes, due, priority, status = fields
    done = int(status == DONE_STATUS)
    conn.execute(
        "UPDATE tasks SET title = ?, notes = ?, day = ?, priority = ?, status = ?, done = ?, "
        "done_at = CASE WHEN ? = 1 THEN COALESCE(done_at, ?) ELSE NULL END WHERE id = ?",
        (title, notes, due, priority, status, done, done, _now(), task_id),
    )
    conn.commit()
    conn.close()
    return _back(monday)


@todo.route("/todo/<int:task_id>/delete", methods=["POST"])
@login_required
def delete(task_id):
    conn = get_conn()
    task = _own_task(conn, task_id)
    if task["assigned_by"]:
        conn.close()
        flash("This task was assigned to you, so it can't be deleted. Ask whoever assigned it.", "error")
        return _back(date.fromisoformat(task["week_start"]))
    conn.execute("DELETE FROM tasks WHERE id = ?", (task_id,))
    conn.commit()
    conn.close()
    return _back(date.fromisoformat(task["week_start"]))


@todo.route("/todo/carry-over", methods=["POST"])
@login_required
def carry_over():
    """Move the previous week's unfinished tasks into the week being viewed
    (they keep their title, note, due date, status and priority)."""
    monday = _requested_week()
    prev = (monday - timedelta(days=7)).isoformat()
    conn = get_conn()
    moved = conn.execute(
        "UPDATE tasks SET week_start = ? WHERE user_email = ? AND week_start = ? AND done = 0",
        (monday.isoformat(), _me(), prev),
    ).rowcount
    conn.commit()
    conn.close()
    flash(f"Moved {moved} unfinished task{'' if moved == 1 else 's'} from last week.", "success")
    return _back(monday)


@todo.route("/todo/clear-done", methods=["POST"])
@login_required
def clear_done():
    monday = _requested_week()
    conn = get_conn()
    removed = conn.execute(
        "DELETE FROM tasks WHERE user_email = ? AND week_start = ? AND done = 1 AND assigned_by IS NULL",
        (_me(), monday.isoformat()),
    ).rowcount
    conn.commit()
    conn.close()
    if removed:
        flash(f"Removed {removed} completed task{'' if removed == 1 else 's'}.", "success")
    return _back(monday)
