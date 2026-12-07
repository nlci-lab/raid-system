"""Notifications (the bell in the title bar).

Nothing here is stored as a "message". Each time the bell is opened we look at
the live data and list what concerns *this* person right now:

    everyone      their own overdue / due-today tasks, tasks a manager assigned
                  to them, books overdue or due soon, an answer on a leave or
                  WFH request, new blog posts from others
    RAID members  book requests waiting for a decision
    managers      leave / WFH requests waiting for approval
    developers    access requests waiting for approval

Only the "have I seen this" state is stored: notification_reads(email, key).
A key changes when the situation changes (a new request arrives, a task
becomes overdue), so the bell lights up again by itself.

Routes (login required):
    GET  /notifications.json        {"unread": n, "items": [...]}
    POST /notifications/read        key=<key> for one, all=1 for everything
"""

import sqlite3
from datetime import datetime, timedelta, timezone

from flask import Blueprint, jsonify, request, session

from apps.auth import login_required
from apps.db import ATTENDANCE_DB, BLOG_DB, LIBRARY_DB, TODO_DB, USERS_DB
from apps.levels import ADMIN_LEVEL, MANAGER_LEVEL, current_level, tier

notifications = Blueprint("notifications", __name__)

IST = timezone(timedelta(hours=5, minutes=30))
BLOG_DAYS = 7
MAX_ITEMS = 30


def _today():
    return datetime.now(IST).date()


def _connect(path):
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    return conn


def _ensure_table():
    conn = _connect(USERS_DB)
    conn.execute(
        """CREATE TABLE IF NOT EXISTS notification_reads (
               email TEXT NOT NULL, key TEXT NOT NULL, read_at TEXT NOT NULL,
               PRIMARY KEY (email, key))"""
    )
    conn.commit()
    conn.close()


def _plural(n, one, many=None):
    return f"{n} {one if n == 1 else (many or one + 's')}"


# --- sources: each returns a list of {key, kind, text, url, tone} ---------------

def _access_requests(email, level):
    if tier(level) > ADMIN_LEVEL:
        return []
    conn = _connect(USERS_DB)
    row = conn.execute("SELECT COUNT(*) n, MAX(id) m FROM access_requests WHERE status = 'pending'").fetchone()
    conn.close()
    if not row["n"]:
        return []
    return [{"key": f"access:{row['m']}:{row['n']}", "kind": "Approvals", "tone": "action",
             "text": f"{_plural(row['n'], 'access request')} waiting for approval",
             "url": "/dashboard/admin#access-requests"}]


def _leave_requests(email, level):
    if tier(level) > ADMIN_LEVEL:
        return []
    conn = _connect(ATTENDANCE_DB)
    row = conn.execute("SELECT COUNT(*) n, MAX(id) m FROM attendance WHERE approval_status = 'pending'").fetchone()
    conn.close()
    if not row["n"]:
        return []
    return [{"key": f"leave:{row['m']}:{row['n']}", "kind": "Approvals", "tone": "action",
             "text": f"{_plural(row['n'], 'leave / WFH request')} waiting for approval",
             "url": "/dashboard/raid-manager-dash#approvals"}]


def _book_requests(email, level):
    if tier(level) > MANAGER_LEVEL:
        return []
    conn = _connect(LIBRARY_DB)
    row = conn.execute("SELECT COUNT(*) n, MAX(id) m FROM loans WHERE status = 'pending'").fetchone()
    conn.close()
    if not row["n"]:
        return []
    return [{"key": f"books:{row['m']}:{row['n']}", "kind": "Library", "tone": "action",
             "text": f"{_plural(row['n'], 'book request')} waiting for a decision",
             "url": "/dashboard/raid-librarian-dash"}]


def _my_tasks(email, level):
    today = _today().isoformat()
    conn = _connect(TODO_DB)
    out = []
    over = conn.execute(
        "SELECT COUNT(*) n, MAX(id) m FROM tasks WHERE user_email = ? AND done = 0 AND day IS NOT NULL AND day < ?",
        (email, today)).fetchone()
    if over["n"]:
        out.append({"key": f"overdue:{today}:{over['n']}:{over['m']}", "kind": "My Week", "tone": "warn",
                    "text": f"{_plural(over['n'], 'task')} overdue", "url": "/todo"})
    due = conn.execute(
        "SELECT COUNT(*) n, MAX(id) m FROM tasks WHERE user_email = ? AND done = 0 AND day = ?",
        (email, today)).fetchone()
    if due["n"]:
        out.append({"key": f"due:{today}:{due['n']}:{due['m']}", "kind": "My Week", "tone": "info",
                    "text": f"{_plural(due['n'], 'task')} due today", "url": "/todo"})
    for r in conn.execute(
            "SELECT id, title, assigned_by FROM tasks WHERE user_email = ? AND assigned_by IS NOT NULL "
            "AND assigned_by != '' AND assigned_by != ? AND done = 0 AND created_at >= ? ORDER BY id DESC LIMIT 5",
            (email, email, (_today() - timedelta(days=7)).isoformat())):
        out.append({"key": f"assigned:{r['id']}", "kind": "My Week", "tone": "info",
                    "text": f"{r['assigned_by']} gave you a task: {r['title']}", "url": "/todo"})
    conn.close()
    return out


def _my_books(email, level):
    conn = _connect(LIBRARY_DB)
    conn.execute("ATTACH DATABASE ? AS users", (str(USERS_DB),))
    me = conn.execute("SELECT id FROM users.users WHERE lower(email) = ?", (email.lower(),)).fetchone()
    out = []
    if me:
        today = _today()
        for r in conn.execute(
                "SELECT loans.id, loans.expected_return_at, books.title FROM loans JOIN books ON books.id = loans.book_id "
                "WHERE loans.requested_by = ? AND loans.status = 'issued' AND loans.expected_return_at IS NOT NULL",
                (me["id"],)):
            try:
                due = datetime.fromisoformat(r["expected_return_at"][:10]).date()
            except ValueError:
                continue
            days = (due - today).days
            if days < 0:
                out.append({"key": f"book-over:{r['id']}", "kind": "Library", "tone": "warn",
                            "text": f"“{r['title']}” was due back {-days} day{'s' if days != -1 else ''} ago",
                            "url": "/library?tab=loans"})
            elif days <= 2:
                when = "today" if days == 0 else ("tomorrow" if days == 1 else f"in {days} days")
                out.append({"key": f"book-soon:{r['id']}", "kind": "Library", "tone": "info",
                            "text": f"“{r['title']}” is due back {when}", "url": "/library?tab=loans"})
    conn.close()
    return out


def _my_leave(email, level):
    conn = _connect(ATTENDANCE_DB)
    conn.execute("ATTACH DATABASE ? AS users", (str(USERS_DB),))
    since = (_today() - timedelta(days=3)).isoformat()
    out = []
    for r in conn.execute(
            "SELECT a.id, a.date, a.status, a.approval_status FROM attendance a JOIN users.users u ON u.id = a.user_id "
            "WHERE lower(u.email) = ? AND a.approval_status IN ('approved', 'rejected') AND a.date >= ? "
            "ORDER BY a.date LIMIT 5", (email.lower(), since)):
        out.append({"key": f"mine:{r['id']}:{r['approval_status']}", "kind": "Attendance", "tone": "info",
                    "text": f"Your {r['status'].lower()} request for {r['date']} was {r['approval_status']}",
                    "url": "/attendance"})
    conn.close()
    return out


def _new_posts(email, level):
    conn = _connect(BLOG_DB)
    since = (datetime.now(IST) - timedelta(days=BLOG_DAYS)).replace(tzinfo=None).isoformat(timespec="seconds")
    sql = "SELECT id, title, author_email FROM posts WHERE created_at >= ? AND lower(author_email) != ?"
    if tier(level) > ADMIN_LEVEL:  # internal posts are for managers only (see apps/blog)
        sql += " AND is_internal = 0"
    rows = conn.execute(sql + " ORDER BY created_at DESC LIMIT 5", (since, email.lower())).fetchall()
    conn.close()
    return [{"key": f"post:{r['id']}", "kind": "Blog", "tone": "info",
             "text": f"New post: {r['title']}", "url": f"/blog/{r['id']}"} for r in rows]


def _my_tasks_members(email, level):
    return _my_tasks(email, level) if tier(level) <= MANAGER_LEVEL else []  # My Week is for RAID members


SOURCES = (_access_requests, _leave_requests, _book_requests, _my_tasks_members, _my_books, _my_leave, _new_posts)


def collect(email, level):
    """Everything that applies to this person right now, unread first."""
    items = []
    for source in SOURCES:
        try:
            items.extend(source(email, level))
        except Exception:  # a broken source must never break a page
            continue
    _ensure_table()
    conn = _connect(USERS_DB)
    read = {r["key"] for r in conn.execute("SELECT key FROM notification_reads WHERE email = ?", (email,))}
    conn.close()
    for item in items:
        item["read"] = item["key"] in read
    items.sort(key=lambda i: i["read"])  # stable: keeps the source order inside each group
    return items[:MAX_ITEMS]


@notifications.route("/notifications.json")
@login_required
def feed():
    email = (session.get("user_email") or "").lower()
    level = current_level()
    if not email or level is None:
        return jsonify(unread=0, items=[])
    items = collect(email, level)
    return jsonify(unread=sum(1 for i in items if not i["read"]), items=items)


@notifications.route("/notifications/read", methods=["POST"])
@login_required
def mark_read():
    email = (session.get("user_email") or "").lower()
    level = current_level()
    if not email or level is None:
        return jsonify(ok=True)
    if request.form.get("all"):
        keys = [i["key"] for i in collect(email, level)]
    else:
        keys = [request.form.get("key", "")[:200]]
    _ensure_table()
    conn = _connect(USERS_DB)
    now = datetime.now(IST).replace(tzinfo=None).isoformat(timespec="seconds")
    conn.executemany("INSERT OR IGNORE INTO notification_reads (email, key, read_at) VALUES (?, ?, ?)",
                     [(email, k, now) for k in keys if k])
    # forget reads of notifications that no longer exist, so the table stays small
    conn.execute("DELETE FROM notification_reads WHERE email = ? AND read_at < ?",
                 (email, (datetime.now(IST) - timedelta(days=60)).replace(tzinfo=None).isoformat(timespec="seconds")))
    conn.commit()
    conn.close()
    return jsonify(ok=True)
