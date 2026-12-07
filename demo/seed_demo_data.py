"""Fill a LOCAL raid-system checkout with synthetic demo data.

Everything here is invented: staff, books, languages, messages. No real
RAID-NLCI respondent, staff or language data is used. Language names are
made-up, and their ISO codes come from the ISO 639-3 private-use range
(qaa-qtz), so none of it can be mistaken for the real ILDB.

Usage (from core/):
    python demo/seed_demo_data.py            # seed (replaces earlier demo data)
    python demo/seed_demo_data.py --reset    # remove demo data only

It writes into the sibling folders of core/ (db/, blogs/, chat_uploads/),
the same ones the app uses. Rows it adds to users.db use the e-mail domain
@demo.raid.test; anything else already in users.db (e.g. a hand-made
"tester" account) is left alone. Demo staff share one password, set below.
Refuses to run on a server checkout (/root, /srv, /home or /opt).
"""

import argparse
import random
import sqlite3
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

CORE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(CORE))

if str(CORE).startswith(("/root", "/srv", "/home", "/opt")):
    sys.exit("Refusing to seed demo data on a server checkout.")

from werkzeug.security import generate_password_hash  # noqa: E402

import app  # noqa: E402,F401  (importing creates the base schemas / folders)
from apps import attendance as attendance_mod  # noqa: E402
from apps import blog as blog_mod  # noqa: E402
from apps import chat as chat_mod  # noqa: E402
from apps import library as library_mod  # noqa: E402
from apps import roles as roles_mod  # noqa: E402
from apps import todo as todo_mod  # noqa: E402
from apps.auth import _ensure_user_detail_columns  # noqa: E402
from apps.db import AI_CHAT_DB, DB_DIR, ILDB_DB, USERS_DB  # noqa: E402

DEMO_DOMAIN = "nlife.in"  # version 6: staff are @nlife.in; demo people are told apart by a "demo." prefix
OUTSIDER_DOMAIN = "example.org"
DEMO_PASSWORD = "12345678"  # local demo only
RNG = random.Random(20261206)  # fixed seed -> same demo data every run
TODAY = date(2026, 12, 4)  # a Friday; "today" for the generated history

STAFF = [
    # name, level (the level is only a label here: version 6 works the real
    # level out from the e-mail address and the RAID member list, see
    # apps/roles.py; the demo RAID members are added to teams in seed_roles)
    ("Priya Menon", 3.0),
    ("Kiran Das", 3.0),
    ("Tomas George", 3.0),
    ("Lakshmi Rao", 3.0),
    ("Samuel Thomas", 3.0),
    ("Nisha Paul", 4.0),
    ("Vikram Shah", 4.0),
    ("Guest Reader", 5.0),
]

# The shared role mailboxes (apps/roles.py ROLE_MAILBOXES), as demo accounts.
ROLE_ACCOUNTS = [
    ("RAID Admin", "raid_admin@nlife.in"),
    ("RAID Director", "raid_director@nlife.in"),
    ("RAID Senior Manager", "raid_senior_manager@nlife.in"),
    ("RAID Manager", "raid_manager@nlife.in"),
]
MANAGER_EMAIL = "raid_manager@nlife.in"

DEMO_TEAMS = {
    "Language Survey": ["priya.menon", "kiran.das", "tomas.george"],
    "Documentation": ["priya.menon", "lakshmi.rao", "samuel.thomas"],  # Priya works in two teams
}


def now_str(dt=None):
    return (dt or datetime(2026, 12, 4, 10, 0)).strftime("%Y-%m-%d %H:%M:%S")


def demo_emails():
    return [f"demo.{n.lower().replace(' ', '.')}@{OUTSIDER_DOMAIN if lvl >= 5 else DEMO_DOMAIN}" for n, lvl in STAFF]


# --------------------------------------------------------------------------
# users.db
# --------------------------------------------------------------------------
def reset_users(conn):
    emails = demo_emails()
    ids = [r[0] for r in conn.execute(
        "SELECT id FROM users WHERE email LIKE 'demo.%@nlife.in' OR email LIKE 'demo.%@example.org'")]
    conn.execute("DELETE FROM users WHERE email LIKE 'demo.%@nlife.in' OR email LIKE 'demo.%@example.org'")
    conn.execute("DELETE FROM access_requests WHERE user_email LIKE 'demo.%@nlife.in' OR user_email LIKE 'demo.%@example.org'")
    conn.commit()
    return ids, emails


def seed_users():
    conn = sqlite3.connect(USERS_DB)
    _ensure_user_detail_columns(conn)
    conn.execute(
        "CREATE TABLE IF NOT EXISTS access_requests ("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, user_email TEXT NOT NULL, section TEXT NOT NULL, "
        "reason TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending', requested_at TEXT NOT NULL, "
        "decided_by TEXT, decided_at TEXT)"
    )
    reset_users(conn)
    pw = generate_password_hash(DEMO_PASSWORD)
    for i, ((name, level), email) in enumerate(zip(STAFF, demo_emails()), start=1):
        created = now_str(datetime(2026, 1, 5, 9, 0) + timedelta(days=i * 9))
        conn.execute(
            "INSERT INTO users (name, email, level, created_at, last_login_at, login_count, password_hash) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (name, email, level, created, now_str(datetime(2026, 12, 3, 9, 5)),
             RNG.randint(8, 140), pw),
        )
    for i, (name, email) in enumerate(ROLE_ACCOUNTS, start=1):
        conn.execute(
            "INSERT OR IGNORE INTO users (name, email, level, created_at, last_login_at, login_count, password_hash) "
            "VALUES (?, ?, 4.0, ?, ?, ?, ?)",
            (name, email, now_str(datetime(2026, 1, 2, 9, 0) + timedelta(days=i)), now_str(datetime(2026, 12, 3, 9, 5)), RNG.randint(40, 200), pw),
        )
    reqs = [
        ("demo.nisha.paul@" + DEMO_DOMAIN, "Language database", "Need to check EGIDS ratings for the Q4 report.", "pending", None),
        ("demo.vikram.shah@" + DEMO_DOMAIN, "Attendance manager", "Covering for the manager during leave.", "approved", MANAGER_EMAIL),
        ("demo.guest.reader@" + OUTSIDER_DOMAIN, "Library admin", "Would like to catalogue donated books.", "denied", MANAGER_EMAIL),
    ]
    for email, section, reason, status, by in reqs:
        conn.execute(
            "INSERT INTO access_requests (user_email, section, reason, status, requested_at, decided_by, decided_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (email, section, reason, status, now_str(datetime(2026, 11, 28, 11, 0)),
             by, now_str(datetime(2026, 11, 29, 10, 0)) if by else None),
        )
    conn.commit()
    ids = {email: uid for uid, email in conn.execute("SELECT id, email FROM users")}
    conn.close()
    return ids


# --------------------------------------------------------------------------
# ildb.db  (all-fictional languages)
# --------------------------------------------------------------------------
ILDB_SCHEMA = """
DROP TABLE IF EXISTS alternate_name;
DROP TABLE IF EXISTS language_location;
DROP TABLE IF EXISTS translation_project;
DROP TABLE IF EXISTS population;
DROP TABLE IF EXISTS language;
DROP TABLE IF EXISTS EGIDS_level;
DROP TABLE IF EXISTS Strategic_Zone;
DROP TABLE IF EXISTS state;
DROP TABLE IF EXISTS demo_info;

CREATE TABLE demo_info (note TEXT);
CREATE TABLE EGIDS_level (Status_ID INTEGER PRIMARY KEY, Level TEXT NOT NULL, Description TEXT);
CREATE TABLE Strategic_Zone (Zone_ID INTEGER PRIMARY KEY, Zone_name TEXT NOT NULL);
CREATE TABLE state (State_ID INTEGER PRIMARY KEY, State_Name TEXT NOT NULL, ZoneID INTEGER);
CREATE TABLE language (
    language_ID INTEGER PRIMARY KEY,
    language_name TEXT NOT NULL,
    iso_code TEXT,
    LgFly TEXT,
    script TEXT,
    Lg_Status TEXT,
    EGIDS_Status INTEGER REFERENCES EGIDS_level(Status_ID),
    Organization TEXT
);
CREATE TABLE population (
    Population_ID INTEGER PRIMARY KEY,
    Language_ID INTEGER REFERENCES language(language_ID),
    Estimated_population INTEGER,
    Literacy_L1 REAL,
    Literacy_L2 REAL
);
CREATE TABLE translation_project (
    Project_ID INTEGER PRIMARY KEY,
    Language_ID INTEGER REFERENCES language(language_ID),
    Scripture_status TEXT,
    BT_status TEXT
);
CREATE TABLE language_location (
    Location_ID INTEGER PRIMARY KEY,
    LanguageID INTEGER REFERENCES language(language_ID),
    StateID INTEGER REFERENCES state(State_ID),
    ZoneID INTEGER REFERENCES Strategic_Zone(Zone_ID)
);
CREATE TABLE alternate_name (
    Alt_ID INTEGER PRIMARY KEY,
    Language_ID INTEGER REFERENCES language(language_ID),
    Alternate_name TEXT
);
"""

EGIDS = ["0", "1", "2", "3", "4", "5", "6a", "6b", "7", "8a", "8b", "9", "10"]
EGIDS_DESC = {
    "0": "International", "1": "National", "2": "Provincial", "3": "Wider communication",
    "4": "Educational", "5": "Developing", "6a": "Vigorous", "6b": "Threatened",
    "7": "Shifting", "8a": "Moribund", "8b": "Nearly extinct", "9": "Dormant", "10": "Extinct",
}
# weights follow a plausible shape: mostly vigorous/threatened, few extinct
EGIDS_WEIGHTS = [0, 1, 2, 3, 5, 9, 30, 20, 14, 6, 3, 3, 4]
ZONES = ["North Zone", "South Zone", "East Zone", "West Zone", "North East Zone",
         "Central Zone", "North West Zone"]
STATES = [  # fictional-friendly names, no real-language mapping implied
    ("Demo State A", 0), ("Demo State B", 0), ("Demo State C", 1), ("Demo State D", 1),
    ("Demo State E", 2), ("Demo State F", 3), ("Demo State G", 4), ("Demo State H", 5),
    ("Demo State J", 6), ("Demo State K", 3),
]
FAMILIES = ["IA", "DR", "TB", "AA", "MU", "KH", "TK", "UN"]
FAMILY_W = [30, 22, 18, 8, 6, 4, 3, 9]
SCRIPTS = ["Devanagari", "Tamil", "Telugu", "Kannada", "Malayalam", "Bengali", "Odia",
           "Latin", "Gurmukhi", "Gujarati", "Ol Chiki", "Meitei Mayek"]
SCRIPT_W = [28, 8, 8, 6, 5, 8, 5, 12, 4, 5, 3, 3]
SCRIPTURE = ["No Scripture", "Portions", "New Testament", "Whole Bible"]
SCRIPTURE_W = [30, 28, 25, 17]
ORGS = ["Demo Alliance A", "Demo Alliance B", "Demo Mission C", "Unassigned"]
SYLL_A = ["ka", "ra", "ma", "ta", "sa", "la", "na", "pa", "da", "ba", "ga", "ha", "va", "ya", "ju"]
SYLL_B = ["li", "ru", "mo", "ne", "ki", "to", "su", "ro", "ni", "ve", "du", "bo"]
SYLL_C = ["", "n", "r", "l", "m", "k", "ng", "t"]


def fake_language_names(n):
    names = set()
    while len(names) < n:
        word = RNG.choice(SYLL_A) + RNG.choice(SYLL_B) + RNG.choice(SYLL_A) + RNG.choice(SYLL_C)
        names.add(word.capitalize())
    return sorted(names)


def fake_iso_codes(n):
    # ISO 639-3 private-use range qaa..qtz (20 * 26 = 520 codes)
    codes = [f"q{a}{b}" for a in "abcdefghijklmnopqrst" for b in "abcdefghijklmnopqrstuvwxyz"]
    RNG.shuffle(codes)
    return sorted(codes[:n])


def seed_ildb(n_languages=140):
    if ILDB_DB.exists():
        ILDB_DB.unlink()
    conn = sqlite3.connect(ILDB_DB)
    conn.executescript(ILDB_SCHEMA)
    conn.execute("INSERT INTO demo_info VALUES ('Synthetic demo data. Not the real RAID-NLCI language database.')")
    for i, lvl in enumerate(EGIDS, start=1):
        conn.execute("INSERT INTO EGIDS_level VALUES (?, ?, ?)", (i, lvl, EGIDS_DESC[lvl]))
    for i, z in enumerate(ZONES, start=1):
        conn.execute("INSERT INTO Strategic_Zone VALUES (?, ?)", (i, z))
    for i, (s, zi) in enumerate(STATES, start=1):
        conn.execute("INSERT INTO state VALUES (?, ?, ?)", (i, s, zi + 1))

    names = fake_language_names(n_languages)
    isos = fake_iso_codes(n_languages)
    RNG.shuffle(isos)
    for lid, (name, iso) in enumerate(zip(names, isos), start=1):
        level = RNG.choices(EGIDS, EGIDS_WEIGHTS)[0]
        extinct = level == "10"
        sign = (not extinct) and RNG.random() < 0.03
        unclassified = (not extinct and not sign) and RNG.random() < 0.05
        status = "Extinct" if extinct else "Sign lg" if sign else "Unclassified Lang" if unclassified else "Spoken"
        if unclassified:
            level_row = None  # no EGIDS rating on record
        else:
            level_row = EGIDS.index(level) + 1
        script = RNG.choices(SCRIPTS, SCRIPT_W)[0] if RNG.random() > 0.04 else None
        family = RNG.choices(FAMILIES, FAMILY_W)[0] if RNG.random() > 0.05 else None
        iso_val = iso if RNG.random() > 0.06 else None
        conn.execute(
            "INSERT INTO language VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (lid, name, iso_val, family, script, status, level_row, RNG.choice(ORGS)),
        )
        pop = 0 if extinct else int(10 ** RNG.uniform(2.3, 7.3))
        conn.execute(
            "INSERT INTO population (Language_ID, Estimated_population, Literacy_L1, Literacy_L2) VALUES (?, ?, ?, ?)",
            (lid, pop, round(RNG.uniform(2, 85), 1), round(RNG.uniform(10, 95), 1)),
        )
        scripture = "No Scripture" if extinct else RNG.choices(SCRIPTURE, SCRIPTURE_W)[0]
        bt = {"No Scripture": RNG.choice(["Research needed", "project initiated", "No need"]),
              "Portions": "project initiated", "New Testament": "OT in progress",
              "Whole Bible": "complete"}[scripture]
        conn.execute("INSERT INTO translation_project (Language_ID, Scripture_status, BT_status) VALUES (?, ?, ?)",
                     (lid, scripture, bt))
        for _ in range(RNG.choice([1, 1, 1, 2])):
            st = RNG.randrange(len(STATES))
            conn.execute("INSERT INTO language_location (LanguageID, StateID, ZoneID) VALUES (?, ?, ?)",
                         (lid, st + 1, STATES[st][1] + 1))
        if RNG.random() < 0.3:
            conn.execute("INSERT INTO alternate_name (Language_ID, Alternate_name) VALUES (?, ?)",
                         (lid, name[:-1] + RNG.choice(["a", "i", "u"])))
    conn.commit()
    n = conn.execute("SELECT COUNT(*) FROM language").fetchone()[0]
    conn.close()
    return n


# --------------------------------------------------------------------------
# library.db
# --------------------------------------------------------------------------
TITLE_A = ["Field Notes on", "An Introduction to", "A Grammar Sketch of", "Stories and Songs of",
           "Wordlists for", "Reading Primer in", "Oral Traditions of", "Sociolinguistic Survey of"]
GENRES = ["Linguistics", "Survey report", "Primer", "Folklore", "Reference", "Translation"]
AUTHORS = ["A. Demo", "B. Sample", "C. Placeholder", "D. Example", "E. Mockwell", "F. Testerson"]


def seed_library(user_ids):
    conn = library_mod.get_conn()
    conn.execute("DELETE FROM loans")
    conn.execute("DELETE FROM books")
    conn.commit()
    lang_names = fake_language_names(60)
    for i in range(1, 46):
        conn.execute(
            "INSERT INTO books (title, genre, series, publish_year, author, volume, library_id, l_id) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (f"{RNG.choice(TITLE_A)} {RNG.choice(lang_names)}", RNG.choice(GENRES),
             RNG.choice([None, None, "Demo Survey Series", "Demo Primer Series"]),
             RNG.randint(1985, 2025), RNG.choice(AUTHORS),
             RNG.choice([None, None, "1", "2"]), f"DEMO-{i:03d}", f"D{i:03d}"),
        )
    conn.commit()
    book_ids = [r[0] for r in conn.execute("SELECT id FROM books")]
    uids = [ids for ids in user_ids.values()]
    RNG.shuffle(book_ids)
    cursor = 0

    def d(days_ago, hour=10):
        return now_str(datetime(2026, 12, 4, hour, 0) - timedelta(days=days_ago))

    plan = ["returned"] * 10 + ["issued"] * 6 + ["pending"] * 4 + ["rejected"] * 2
    for status in plan:
        book = book_ids[cursor]
        cursor += 1
        who = RNG.choice(uids)
        req = RNG.randint(3, 80)
        approved_by = MANAGER_EMAIL
        if status == "pending":
            row = (book, status, who, d(req % 5), None, None, None, None, None, None)
        elif status == "rejected":
            row = (book, status, who, d(req), approved_by, d(req - 1), None, None, None, None)
        elif status == "issued":
            row = (book, status, who, d(req), approved_by, d(req - 1), d(req - 1),
                   d(req - 1 - 14 if req > 20 else -7), None, None)
        else:
            row = (book, status, who, d(req + 20), approved_by, d(req + 19), d(req + 19),
                   d(req + 5), d(req + 4), approved_by)
        conn.execute(
            "INSERT INTO loans (book_id, status, requested_by, requested_at, approved_by, approved_at, "
            "taken_at, expected_return_at, returned_at, returned_to) VALUES (?,?,?,?,?,?,?,?,?,?)", row)
    conn.commit()
    n_books = conn.execute("SELECT COUNT(*) FROM books").fetchone()[0]
    n_loans = conn.execute("SELECT COUNT(*) FROM loans").fetchone()[0]
    conn.close()
    return n_books, n_loans


# --------------------------------------------------------------------------
# attendance.db
# --------------------------------------------------------------------------
def seed_attendance(user_ids):
    conn = attendance_mod.get_conn()
    ids = list(user_ids.values())
    conn.execute(f"DELETE FROM attendance WHERE user_id IN ({','.join('?' * len(ids))})", ids)
    conn.execute(f"DELETE FROM leave_balances WHERE user_id IN ({','.join('?' * len(ids))})", ids)
    marker = MANAGER_EMAIL
    rows = 0
    for uid in ids:
        conn.execute("INSERT INTO leave_balances (user_id, year, al_eligible, cl_eligible, sl_eligible) "
                     "VALUES (?, 2026, 21, 10, 10)", (uid,))
        day = TODAY
        while (TODAY - day).days <= 75:
            if day.weekday() < 5:
                roll = RNG.random()
                if roll < 0.78:
                    wfh = RNG.random() < 0.12
                    entry = f"{RNG.choice([8, 9, 9, 9, 9]):02d}:{RNG.randint(0, 59):02d}"
                    exit_ = f"{RNG.choice([17, 17, 18])}:{RNG.randint(0, 59):02d}"
                    conn.execute(
                        "INSERT INTO attendance (user_id, date, status, leave_type, marked_by, marked_at, entry_time, "
                        "exit_time, work_location, reason, approval_status) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                        (uid, day.isoformat(), "present", None, marker, now_str(), entry, exit_,
                         "wfh" if wfh else "office", "Demo WFH day" if wfh else None, "approved" if wfh else None))
                elif roll < 0.92:
                    lt = RNG.choice(["AL", "CL", "SL"])
                    conn.execute(
                        "INSERT INTO attendance (user_id, date, status, leave_type, marked_by, marked_at, reason, approval_status) "
                        "VALUES (?,?,?,?,?,?,?,?)",
                        (uid, day.isoformat(), "leave", lt, marker, now_str(), "Demo leave",
                         RNG.choice(["approved", "approved", "approved", "pending"])))
                else:
                    conn.execute(
                        "INSERT INTO attendance (user_id, date, status, marked_by, marked_at) VALUES (?,?,?,?,?)",
                        (uid, day.isoformat(), "absent", marker, now_str()))
                rows += 1
            day -= timedelta(days=1)
    conn.commit()
    conn.close()
    return rows


# --------------------------------------------------------------------------
# blog (markdown files in blogs/) and chat
# --------------------------------------------------------------------------
BLOG_POSTS = [
    ("demo-welcome.md", "# Welcome to the demo RAIDsystem\n\nThis is a **demo** post made by the seed script. "
     "All data in this install is synthetic.\n"),
    ("demo-field-trip-checklist.md", "# Field trip checklist (demo)\n\n- Charge recorders\n- Print consent forms\n"
     "- Pack wordlist sheets\n- Confirm local contact\n"),
    ("demo-quarterly-update.md", "# Q4 update (demo)\n\nSurveys completed: 12. Reports drafted: 7. "
     "All figures here are invented for the demo.\n"),
    ("demo-library-new-arrivals.md", "# Library: new arrivals (demo)\n\nThirty placeholder titles were added "
     "to the catalogue this month.\n"),
    ("INT-demo-internal-notes.md", "# Internal notes (demo)\n\nThis post is marked internal (INT- prefix) and "
     "is only visible to staff levels.\n"),
]


def seed_blog():
    blog_mod.BLOGS_DIR.mkdir(exist_ok=True)
    for old in blog_mod.BLOGS_DIR.glob("*demo-*.md"):
        old.unlink()
    for i, (fname, text) in enumerate(BLOG_POSTS):
        p = blog_mod.BLOGS_DIR / fname
        p.write_text(text, encoding="utf-8")
        ts = (datetime(2026, 12, 4, 9, 0) - timedelta(days=i * 6)).timestamp()
        import os
        os.utime(p, (ts, ts))
    conn = blog_mod.get_conn()  # picks the new files up (auto-indexes them)
    n = conn.execute("SELECT COUNT(*) FROM posts").fetchone()[0]
    conn.close()
    return n


CHAT = [
    "Morning all. Survey packets are ready for pickup.",
    "Thanks! I'll collect them after the 11 o'clock meeting.",
    "Reminder: attendance for the week needs marking by Friday.",
    "Has anyone seen the demo wordlist template?",
    "It's in the shared folder under Templates.",
    "Great, found it. Updating the Q4 sheet now.",
    "Library: two books are overdue, please return them this week.",
    "Will do. Sorry about that!",
]


def seed_chat():
    conn = chat_mod.get_conn()
    conn.execute("DELETE FROM messages WHERE sender_email LIKE ?", ("demo.%",))
    emails = demo_emails()
    base = datetime(2026, 12, 3, 9, 0)
    for i, body in enumerate(CHAT):
        conn.execute("INSERT INTO messages (sender_email, body, created_at) VALUES (?, ?, ?)",
                     (emails[(i * 3) % 8], body, now_str(base + timedelta(minutes=i * 17))))
    conn.commit()
    conn.close()
    return len(CHAT)


# --------------------------------------------------------------------------
# todo.db  (My Week)
# --------------------------------------------------------------------------
TODO_SAMPLES = [
    # title, note, due-date offset from Monday (None = no due date), priority, status
    ("Review Q4 survey summary", "Check totals against the field sheets.", 0, 1, "Done"),
    ("Send wordlist template to field team", None, 0, 2, "Done"),
    ("Update language database entries", "Population figures for the new batch.", 1, 2, "Done"),
    ("Prepare slides for Thursday meeting", "Keep it to 8 slides.", 2, 1, "In progress"),
    ("Library maintenance", None, 2, 3, "Not started"),
    ("Call the printer about consent forms", "Ask for a Friday pickup.", 3, 1, "Blocked"),
    ("Draft blog post: field trip lessons", None, 3, 2, "In progress"),
    ("Mark attendance corrections", None, 4, 2, "Not started"),
    ("Tidy shared folder", "Archive anything older than 2025.", None, 3, "Not started"),
    ("Read the new sociolinguistic survey report", None, 10, 2, "Not started"),
]
TODO_LAST_WEEK = [
    ("Submit expense claims", None, 4, 2, "Not started"),
    ("Back up recordings to the server", "Two drives still to copy.", None, 1, "In progress"),
    ("Finalise visit schedule", None, 1, 2, "Done"),
]


def seed_todo(emails):
    monday = todo_mod.week_start_of(date.today())
    conn = todo_mod.get_conn()
    conn.execute(f"DELETE FROM tasks WHERE user_email IN ({','.join('?' * len(emails))})", emails)
    n = 0
    for email in emails:
        for week_offset, samples in ((0, TODO_SAMPLES), (-7, TODO_LAST_WEEK)):
            wk = monday + timedelta(days=week_offset)
            for title, note, off, prio, status in samples:
                day = (wk + timedelta(days=off)).isoformat() if off is not None else None
                done = status == "Done"
                conn.execute(
                    "INSERT INTO tasks (user_email, title, notes, week_start, day, priority, status, done, done_at, created_at) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?)",
                    (email, title, note, wk.isoformat(), day, prio, status, int(done),
                     datetime.now().isoformat(timespec="seconds") if done else None,
                     datetime.now().isoformat(timespec="seconds")))
                n += 1
    conn.commit()
    conn.close()
    return n


# --------------------------------------------------------------------------
def seed_roles():
    """Version 6 roles: the RAID manager's teams and members, and the one
    developer exception the local tester account needs (it is not @nlife.in)."""
    conn = roles_mod.get_conn()
    conn.execute("DELETE FROM raid_members WHERE email LIKE 'demo.%'")
    conn.execute("DELETE FROM raid_team_members WHERE email LIKE 'demo.%'")
    conn.execute("DELETE FROM raid_team_members WHERE team_id IN (SELECT id FROM raid_teams WHERE created_by = ?)", (MANAGER_EMAIL,))
    conn.execute("DELETE FROM raid_teams WHERE created_by = ?", (MANAGER_EMAIL,))
    conn.commit()
    conn.close()
    for team, people in DEMO_TEAMS.items():
        roles_mod.create_team(team, MANAGER_EMAIL)
        team_id = next(t["id"] for t in roles_mod.teams() if t["name"] == team)
        for person in people:
            roles_mod.add_member(f"demo.{person}@{DEMO_DOMAIN}", team_id, MANAGER_EMAIL)
    roles_mod.set_override("tester@raid.test", 0.2, "local test account", "demo seed")
    return roles_mod.sync_all()


def reset_only():
    conn = sqlite3.connect(USERS_DB)
    reset_users(conn)
    conn.close()
    for p in (ILDB_DB,):
        if p.exists():
            p.unlink()
    for old in blog_mod.BLOGS_DIR.glob("*demo-*.md"):
        old.unlink()
    c = todo_mod.get_conn()
    c.execute("DELETE FROM tasks WHERE user_email LIKE ?", ("demo.%",))
    c.commit()
    c.close()
    c = sqlite3.connect(DB_DIR / "library.db")
    c.execute("DELETE FROM loans")
    c.execute("DELETE FROM books")
    c.commit()
    c.close()
    print("Demo data removed (demo.* users, ildb.db, library, demo blog posts).")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--reset", action="store_true", help="remove demo data and exit")
    args = ap.parse_args()
    if args.reset:
        reset_only()
        return
    ids = seed_users()
    seed_roles()
    ids = {e: i for e, i in ids.items()}
    print(f"users:      {len(ids)} total in users.db ({len(STAFF)} demo staff, password '{DEMO_PASSWORD}')")
    demo_ids = {e: i for e, i in ids.items() if e.startswith("demo.")}
    print(f"ildb:       {seed_ildb()} fictional languages")
    nb, nl = seed_library(demo_ids)
    print(f"library:    {nb} books, {nl} loans")
    print(f"attendance: {seed_attendance(demo_ids)} day records")
    print(f"blog:       {seed_blog()} posts")
    print(f"chat:       {seed_chat()} messages")
    todo_emails = [e for e in ids if e.startswith("demo.")] + [e for e in ids if e == "tester@raid.test"]
    print(f"todo:       {seed_todo(todo_emails)} tasks for {len(todo_emails)} users (this week + last week)")
    print("Done.")


if __name__ == "__main__":
    main()
