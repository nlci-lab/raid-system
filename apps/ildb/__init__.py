"""Internal Database module.

Read-only data-table viewer over every .db file in db/ — the app's own
SQLite databases (users, books, ildb, ...), picked one at a time via
the ?db= query param, one table at a time via ?table=. Admin-only, since
this now exposes users.db/audit_log alongside the original NLCI-India BT
Language Database data (see achieved/schema.sql and
achieved/RAID_Digital_Ecosystem.md, Ch. 6 "Indian Language Database").
"""

import math
import sqlite3
from functools import wraps

from flask import Blueprint, abort, render_template, request

from apps.db import ILDB_DB, all_databases
from apps.levels import ILDB_LEVEL, VIEWER_LEVEL, current_level, tier

ildb = Blueprint("ildb", __name__, template_folder="templates")


def admin_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        level = current_level()
        if level is None or tier(level) > ILDB_LEVEL:
            abort(403)
        return view(*args, **kwargs)

    return wrapped


@ildb.route("/internal-database")
@admin_required
def index():
    db_paths = all_databases()
    db_names = list(db_paths)

    active_db = request.args.get("db")
    if active_db not in db_paths:
        active_db = db_names[0] if db_names else None

    tables = []
    table = None
    columns = []
    rows = []

    if active_db:
        conn = sqlite3.connect(db_paths[active_db])
        conn.row_factory = sqlite3.Row
        try:
            tables = [
                row[0]
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
                ).fetchall()
            ]

            table = request.args.get("table")
            if table not in tables:
                table = tables[0] if tables else None

            if table:
                columns = [col["name"] for col in conn.execute(f'PRAGMA table_info("{table}")').fetchall()]
                rows = conn.execute(f'SELECT * FROM "{table}"').fetchall()
        finally:
            conn.close()

    return render_template(
        "ildb_index.html",
        db_names=db_names,
        active_db=active_db,
        tables=tables,
        table=table,
        columns=columns,
        rows=rows,
    )


def viewer_required(view):
    """Same gate as the other viewer-tier pages (library, india map):
    everyone logged in except external (lvl-5)."""

    @wraps(view)
    def wrapped(*args, **kwargs):
        level = current_level()
        if level is None or tier(level) > VIEWER_LEVEL:
            abort(403)
        return view(*args, **kwargs)

    return wrapped


LANGUAGES_COLUMNS = ["Language", "ISO code", "Family", "Script", "Status", "EGIDS", "Scripture", "Population"]


@ildb.route("/languages")
@viewer_required
def languages():
    """Read-only table of languages from ildb.db. Foreign keys are resolved
    to readable values (EGIDS level via EGIDS_level, scripture status via
    translation_project, population via population). Opened read-only and
    never created if missing."""
    rows = []
    error = None

    if not ILDB_DB.exists():
        error = "The language database (ildb.db) isn't available on this server."
    else:
        conn = sqlite3.connect(f"file:{ILDB_DB.as_posix()}?mode=ro", uri=True)
        try:
            rows = conn.execute(
                """
                SELECT l.language_ID, l.language_name, l.iso_code, l.LgFly, l.script, l.Lg_Status,
                       el.Level, tp.Scripture_status,
                       (SELECT p.Estimated_population FROM population p
                        WHERE p.Language_ID = l.language_ID LIMIT 1)
                FROM language l
                LEFT JOIN EGIDS_level el ON l.EGIDS_Status = el.Status_ID
                LEFT JOIN translation_project tp ON tp.Language_ID = l.language_ID
                ORDER BY l.language_name
                """
            ).fetchall()
        except sqlite3.DatabaseError:
            error = "ildb.db couldn't be read."
        finally:
            conn.close()

    return render_template("languages.html", columns=LANGUAGES_COLUMNS, rows=rows, error=error)


# ---- Language detail page -------------------------------------------------
# One page per language: everything ildb.db holds about it. The real database
# and the demo seed don't have identical tables/columns, so the page reads
# whatever exists (PRAGMA) instead of hard-coding one schema. Sections are
# listed in display order; a table that's missing or has no rows for the
# language is simply left out.
DETAIL_SECTIONS = [
    ("Alternate names", "alternate_name"),
    ("Population", "population"),
    ("Literacy", "literacy"),
    ("Religion", "religion_profile"),
    ("Bible translation", "translation_project"),
    ("Survey", "survey"),
    ("Locations", "language_location"),
    ("Organizations", "language_organization"),
    ("Media resources", "media_resource"),
]

# Readable label column for a foreign-key target table (lower-case table
# name -> candidate columns, first one that exists wins).
LABEL_COLUMNS = {
    "state": ["State/Union_Territory", "State_Name"],
    "strategic_zone": ["Zone_name"],
    "organization": ["organizationName"],
    "location": ["Location", "CountryNames"],
    "egids_level": ["Label", "Level"],
}


def _pretty(name, is_fk=False):
    """Column name -> heading: 'StateID' -> 'State', 'Bt_status' -> 'BT status'."""
    import re
    if is_fk:
        name = re.sub(r"_?id$", "", name, flags=re.I) or name
    if name.islower() or "_" in name:
        name = name.replace("_", " ").strip()
        name = name[:1].upper() + name[1:]
    for a in ("BT", "NT", "OT", "EGIDS", "ISO", "L1", "L2", "GRN", "ROLV"):
        name = re.sub(rf"\b{a}\b", a, name, flags=re.I)
    return name


def _table_exists(conn, table):
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND lower(name) = lower(?)", (table,)
    ).fetchone() is not None


def _table_info(conn, table):
    return conn.execute(f'PRAGMA table_info("{table}")').fetchall()


def _language_id_column(columns):
    for c in columns:
        if c.lower() in ("language_id", "languageid"):
            return c
    return None


def _label_for(conn, target_table, target_col, value, cache):
    """Readable text for a foreign-key value (e.g. StateID 5 -> 'Kerala')."""
    if value is None:
        return None
    key = (target_table.lower(), target_col, value)
    if key in cache:
        return cache[key]
    label = value
    for cand in LABEL_COLUMNS.get(target_table.lower(), []):
        if cand.lower() in [c[1].lower() for c in _table_info(conn, target_table)]:
            row = conn.execute(
                f'SELECT "{cand}" FROM "{target_table}" WHERE "{target_col}" = ?', (value,)
            ).fetchone()
            if row and row[0] not in (None, ""):
                label = row[0]
            break
    cache[key] = label
    return label


def _section_rows(conn, table, language_id, cache):
    """(columns, rows) for one related table, ids hidden, foreign keys shown
    as readable text. None when the table is missing or empty for this language."""
    if not _table_exists(conn, table):
        return None
    info = _table_info(conn, table)
    names = [c[1] for c in info]
    lang_col = _language_id_column(names)
    if not lang_col:
        return None
    fks = {
        fk[3]: (fk[2], fk[4])
        for fk in conn.execute(f'PRAGMA foreign_key_list("{table}")').fetchall()
    }
    pk_cols = {c[1] for c in info if c[5]}
    # Hide the language link and bare primary keys; keep foreign keys (they get
    # resolved to text). A composite key like (LanguageID, locationID) is all
    # foreign keys, so only a single-column key counts as a bare id here.
    hidden = {lang_col}
    if len(pk_cols) == 1:
        hidden |= pk_cols
    shown = [n for n in names if n not in hidden]
    raw = conn.execute(
        f'SELECT {", ".join(chr(34) + n + chr(34) for n in shown)} FROM "{table}" WHERE "{lang_col}" = ?',
        (language_id,),
    ).fetchall()
    if not raw:
        return None
    rows = []
    for r in raw:
        out = []
        for n, v in zip(shown, r):
            if n in fks:
                v = _label_for(conn, fks[n][0], fks[n][1], v, cache)
            out.append(v)
        rows.append(out)
    # drop columns that are empty in every row, and tidy the headings
    keep = [i for i in range(len(shown)) if any(r[i] not in (None, "") for r in rows)]
    if not keep:
        return None
    headings = [_pretty(shown[i], shown[i] in fks) for i in keep]
    return headings, [[r[i] for i in keep] for r in rows]


@ildb.route("/languages/<int:language_id>")
@viewer_required
def language_detail(language_id):
    """Everything ildb.db holds about one language. Read-only."""
    if not ILDB_DB.exists():
        abort(404)
    conn = sqlite3.connect(f"file:{ILDB_DB.as_posix()}?mode=ro", uri=True)
    conn.row_factory = None
    try:
        info = _table_info(conn, "language")
        names = [c[1] for c in info]
        row = conn.execute(
            'SELECT * FROM language WHERE language_ID = ?', (language_id,)
        ).fetchone()
        if row is None:
            abort(404)
        record = dict(zip(names, row))
        cache = {}
        facts = []
        egids = record.get("EGIDS_Status")
        for n, v in record.items():
            if n == "language_ID" or v in (None, ""):
                continue
            if n == "EGIDS_Status":
                # Either a key into EGIDS_level.Status_ID (demo) or the code itself.
                found = conn.execute(
                    "SELECT Level FROM EGIDS_level WHERE Status_ID = ?", (v,)
                ).fetchone() if _table_exists(conn, "EGIDS_level") else None
                v = found[0] if found else v
                n = "EGIDS"
            facts.append((_pretty(n), v))
        sections = []
        for title, table in DETAIL_SECTIONS:
            data = _section_rows(conn, table, language_id, cache)
            if data:
                sections.append({"title": title, "columns": data[0], "rows": data[1]})
    except sqlite3.DatabaseError:
        abort(500)
    finally:
        conn.close()

    return render_template(
        "language_detail.html",
        name=record.get("language_name") or "Language",
        facts=facts,
        sections=sections,
    )


# EGIDS (Expanded Graded Intergenerational Disruption Scale) bands, safest
# to most gone. "Safe" = still learned by children without institutional
# help (0-6a); everything from 6b down is losing ground. Order here is the
# display order for the vitality chart -- top to bottom, safe to extinct.
#
# Colors: a single-hue ordinal ramp on the brand's own gold (COLOR_PALETTE.md,
# OKLCH H 71.5) from light/safe to dark/dormant, with extinct switching to
# brand charcoal to read as genuinely "gone" rather than just the ramp's
# darkest step. Validated with dataviz skill's validate_palette.js --ordinal
# (lightness-monotone, light-end contrast, hue spread all pass) plus a
# categorical check on the dormant->extinct transition (CVD ΔE 11.2,
# normal-vision ΔE 18.0, both clear). The brand-neutral steps (extinct) read
# as structural "chroma floor" fails in the categorical check by design --
# they're genuine brand grays, not accidentally-desaturated hues; the checks
# that actually predict distinguishability (CVD + normal-vision separation)
# both pass.
EGIDS_BANDS = [
    ("safe", "Safe / Institutional", ["0", "1", "2", "3", "4", "5"], "#f2a01a"),
    ("vigorous", "Vigorous", ["6a"], "#d48400"),
    ("threatened", "Threatened", ["6b"], "#b96b00"),
    ("shifting", "Shifting", ["7"], "#a35600"),
    ("moribund", "Moribund", ["8a", "8b"], "#8c4100"),
    ("dormant", "Dormant", ["9"], "#762c00"),
    ("extinct", "Extinct", ["10"], "#1e2f42"),
]


def health_snapshot():
    """The Director Dashboard's ILDB section -- a language-situation-at-a-
    glance rollup (EGIDS vitality spread, family/geographic/script
    diversity, endangerment headline), not row-level browsing (that's
    index() above) and not just a data-completeness readout. Read-only;
    tolerates any table being missing/empty.

    Schema notes (2026-10-01 fix -- this previously crashed every load,
    sqlite3.OperationalError: no such column: egids, because it was written
    against apps/ildb/query_spec.md's planned schema instead of the real
    one):
      - EGIDS isn't a plain column value. language.EGIDS_Status is a
        foreign key into EGIDS_level.Status_ID; the actual code ('0'..'10',
        '6a'/'6b'/'8a'/'8b') is EGIDS_level.Level. Needs a join.
      - There's no lg_family column or zone/script_language_import table.
        language.LgFly holds a short family code (IA, TB, DR, ...) and is
        used as-is -- this module has no verified code->full-name mapping
        for it, so it isn't expanded. language.script already holds the
        script directly. Zone lives two hops away via
        language_location -> Strategic_Zone.
      - A language can have multiple language_location rows (one per
        location), so zone counts use DISTINCT language_ID to avoid
        double-counting a language present in two locations of the same
        zone.
    """
    conn = sqlite3.connect(ILDB_DB)
    conn.row_factory = sqlite3.Row
    try:
        existing = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
            ).fetchall()
        }

        def group_counts(table, col, where_extra=""):
            if table not in existing:
                return []
            rows = conn.execute(
                f'SELECT {col} AS k, COUNT(*) AS n FROM "{table}" '
                f"WHERE {col} IS NOT NULL AND TRIM({col}) != '' {where_extra} "
                f"GROUP BY {col} ORDER BY n DESC"
            ).fetchall()
            return [{"name": r["k"], "count": r["n"]} for r in rows]

        total = (
            conn.execute("SELECT COUNT(*) FROM language").fetchone()[0]
            if "language" in existing else 0
        )

        egids_counts = {}
        if total and {"language", "EGIDS_level"} <= existing:
            for row in conn.execute("""
                SELECT el.Level AS k, COUNT(*) AS n
                FROM language l
                JOIN EGIDS_level el ON l.EGIDS_Status = el.Status_ID
                GROUP BY el.Level
            """).fetchall():
                egids_counts[row["k"]] = row["n"]
        egids_classified_n = sum(egids_counts.values())

        vitality = []
        for key, label, codes, color in EGIDS_BANDS:
            n = sum(egids_counts.get(c, 0) for c in codes)
            vitality.append({
                "key": key,
                "label": label,
                "color": color,
                "count": n,
                "pct": round(100 * n / total) if total else 0,
            })

        safe_n = vitality[0]["count"] + vitality[1]["count"]  # safe + vigorous
        endangered_n = sum(v["count"] for v in vitality[2:6])  # threatened..dormant
        extinct_n = vitality[6]["count"]
        # Whatever's tracked but doesn't map to a known EGIDS code at all
        # (blank/unrecognized) -- surfaced separately so it isn't silently
        # dropped from the total.
        unclassified_n = total - (safe_n + endangered_n + extinct_n)

        # Per-language rows for the dashboard's click-to-expand popups --
        # one query, bucketed in Python into both the 7 vitality bands and
        # the 4 headline groupings (safe+vigorous / threatened..dormant /
        # extinct / unmatched), rather than a separate query per box.
        code_to_band = {code: key for key, _, codes, _ in EGIDS_BANDS for code in codes}
        band_to_headline = {
            "safe": "safe", "vigorous": "safe",
            "threatened": "endangered", "shifting": "endangered",
            "moribund": "endangered", "dormant": "endangered",
            "extinct": "extinct",
        }
        vitality_detail = {key: [] for key, *_ in EGIDS_BANDS}
        headline_detail = {"safe": [], "endangered": [], "extinct": [], "unclassified": []}
        if total and {"language", "EGIDS_level"} <= existing:
            for row in conn.execute("""
                SELECT l.language_name AS name, l.iso_code AS iso_code, l.script AS script,
                       el.Level AS egids_code
                FROM language l
                LEFT JOIN EGIDS_level el ON l.EGIDS_Status = el.Status_ID
                ORDER BY l.language_name
            """).fetchall():
                entry = {"label": row["name"], "value": row["iso_code"] or row["script"] or ""}
                band_key = code_to_band.get(row["egids_code"])
                if band_key:
                    vitality_detail[band_key].append(entry)
                    headline_detail[band_to_headline[band_key]].append(entry)
                else:
                    headline_detail["unclassified"].append(entry)

        def pct_filled(col):
            if not total or "language" not in existing:
                return 0
            filled = conn.execute(
                f'SELECT COUNT(*) FROM language WHERE {col} IS NOT NULL AND TRIM({col}) != \'\''
            ).fetchone()[0]
            return round(100 * filled / total)

        # Cap each breakdown list to a top-N "at a glance" view instead of a
        # long scroll -- the full list is one click away via /internal-database.
        TOP_N = 8

        def top_n(rows):
            return rows[:TOP_N], max(0, len(rows) - TOP_N)

        zones = []
        if {"language_location", "Strategic_Zone"} <= existing:
            zones = [
                {"name": r["k"], "count": r["n"]}
                for r in conn.execute("""
                    SELECT sz.Zone_name AS k, COUNT(DISTINCT ll.LanguageID) AS n
                    FROM language_location ll
                    JOIN Strategic_Zone sz ON ll.ZoneID = sz.Zone_ID
                    GROUP BY sz.Zone_name
                    ORDER BY n DESC
                """).fetchall()
            ]

        families_full = group_counts("language", "LgFly")
        zones_full = zones
        scripts_full = group_counts("language", "script")
        families, families_more = top_n(families_full)
        zones, zones_more = top_n(zones_full)
        scripts, scripts_more = top_n(scripts_full)

        # Click-to-expand popup payloads, pre-built here so the template just
        # drops {{ x|tojson }} into a data attribute -- see
        # static/js/main.js's setupIldbDetail() for the renderer.
        def popup(title, subtitle, items, chart=None):
            return {"title": title, "subtitle": subtitle, "items": items, "chart": chart}

        def plural(n):
            return "" if n == 1 else "s"

        vitality_popups = {}
        for key, label, codes, color in EGIDS_BANDS:
            items = vitality_detail[key]
            vitality_popups[key] = popup(
                f"{label} (EGIDS {'/'.join(codes)})",
                f"{len(items)} language{plural(len(items))}",
                [{"label": it["label"], "value": it["value"] or "—", "color": color} for it in items],
            )

        HEADLINE_TITLES = {
            "safe": "Safe / vigorous languages",
            "endangered": "Endangered languages (threatened → dormant)",
            "extinct": "Extinct languages",
            "unclassified": "Languages with no EGIDS rating on record",
        }
        headline_popups = {
            hkey: popup(
                HEADLINE_TITLES[hkey],
                f"{len(items)} language{plural(len(items))}",
                [{"label": it["label"], "value": it["value"] or "—"} for it in items],
            )
            for hkey, items in headline_detail.items()
        }

        # Bible translation progress, from translation_project.Scripture_status
        # -- one row per language (703/703, no dupes), ordered worst-to-best
        # same as the vitality chart above. Brand-constrained (COLOR_PALETTE.md):
        # charcoal (absent) -> light steel tint -> dark gold -> bright gold
        # (complete), alternating cool/warm each step for separation since
        # there's no independent red/green to lean on. Validated: CVD ΔE 20.5,
        # normal-vision ΔE 22.5 (both well clear); lightness-band/chroma-floor
        # "fail" structurally because two steps are genuine brand neutrals --
        # expected, not a real accessibility problem (see EGIDS_BANDS comment).
        SCRIPTURE_STATUS_BANDS = [
            ("No Scripture", "#1e2f42"),
            ("Portions", "#8ca1b7"),
            ("New Testament", "#a95c00"),
            ("Whole Bible", "#fdaa2c"),
        ]
        scripture_counts = {}
        scripture_detail = {label: [] for label, _ in SCRIPTURE_STATUS_BANDS}
        if {"language", "translation_project"} <= existing:
            for row in conn.execute("""
                SELECT l.language_name AS name, l.iso_code AS iso_code, l.script AS script,
                       tp.Scripture_status AS status
                FROM language l
                JOIN translation_project tp ON l.language_ID = tp.Language_ID
                ORDER BY l.language_name
            """).fetchall():
                status = row["status"]
                if status in scripture_detail:
                    scripture_counts[status] = scripture_counts.get(status, 0) + 1
                    scripture_detail[status].append({
                        "label": row["name"], "value": row["iso_code"] or row["script"] or "",
                    })
        scripture_total = sum(scripture_counts.values())

        scripture_status = []
        scripture_status_popups = {}
        for label, color in SCRIPTURE_STATUS_BANDS:
            n = scripture_counts.get(label, 0)
            scripture_status.append({
                "key": label,
                "label": label,
                "color": color,
                "count": n,
                "pct": round(100 * n / scripture_total) if scripture_total else 0,
            })
            items = scripture_detail[label]
            scripture_status_popups[label] = popup(
                f"{label} languages",
                f"{len(items)} language{plural(len(items))}",
                [{"label": it["label"], "value": it["value"] or "—", "color": color} for it in items],
            )

        # Language Status, from language.Lg_Status -- a distinct column from
        # EGIDS_Status (vitality/endangerment) and Scripture_status (BT
        # progress): this is just what kind of language it is (spoken, sign,
        # extinct, or not yet classified). Nominal categories, not ordered.
        # Brand-constrained (COLOR_PALETTE.md): mid charcoal for the default/
        # majority category, bright gold as the one that should pop (Sign lg),
        # light steel and dark charcoal for the remaining two. Validated:
        # CVD ΔE 18.8, normal-vision ΔE 21.7 (both well clear of the floors).
        LANGUAGE_STATUS_BANDS = [
            ("Spoken", "#4b6077"),
            ("Sign lg", "#fdaa2c"),
            ("Unclassified Lang", "#90a0b2"),
            ("Extinct", "#1c2f44"),
        ]
        language_status_counts = {}
        language_status_detail = {label: [] for label, _ in LANGUAGE_STATUS_BANDS}
        if "language" in existing:
            for row in conn.execute("""
                SELECT language_name AS name, iso_code, script, Lg_Status AS status
                FROM language
                ORDER BY language_name
            """).fetchall():
                status = row["status"]
                if status in language_status_detail:
                    language_status_counts[status] = language_status_counts.get(status, 0) + 1
                    language_status_detail[status].append({
                        "label": row["name"], "value": row["iso_code"] or row["script"] or "",
                    })
        language_status_total = sum(language_status_counts.values())

        language_status = []
        language_status_popups = {}
        for label, color in LANGUAGE_STATUS_BANDS:
            n = language_status_counts.get(label, 0)
            language_status.append({
                "key": label,
                "label": label,
                "color": color,
                "count": n,
                "pct": round(100 * n / language_status_total) if language_status_total else 0,
            })
            items = language_status_detail[label]
            language_status_popups[label] = popup(
                f"{label} languages",
                f"{len(items)} language{plural(len(items))}",
                [{"label": it["label"], "value": it["value"] or "—", "color": color} for it in items],
            )

        # Brand-constrained (COLOR_PALETTE.md: gold/charcoal/grey only) 7-slot
        # nominal palette for the zone donut -- alternates gold-family and
        # charcoal/grey-family steps at varied lightness to maximize adjacent
        # separation, since there's no independent hue wheel to draw 7
        # identities from. Validated (dataviz skill, validate_palette.js
        # --mode light): adjacent CVD ΔE 15.1, normal-vision ΔE 16.5 (both
        # clear of the 8/15 floors) -- lightness-band and chroma-floor read
        # as structural fails because several steps are genuine brand
        # neutrals, not accidentally gray hues; see EGIDS_BANDS comment.
        # Not reused for family/script -- too many categories (11 and 115+)
        # for a pie/donut to stay readable; those stay ranked lists.
        ZONE_DONUT_COLORS = ["#1c2f44", "#fdaa2c", "#849bb4", "#ac5f00", "#6c7c8d", "#d48400", "#4b6077"]

        def donut_slices(items):
            """Precomputed SVG <circle> geometry (stroke-dasharray/-dashoffset)
            for a ring chart built from one circle per slice -- rendered
            directly on the page (not behind a popup), so the math happens
            here once rather than in client JS on every load. items: list of
            {'label', 'count', 'color'}."""
            r, stroke_width, gap = 45, 18, 3
            circumference = 2 * math.pi * r
            grand_total = sum(it["count"] for it in items) or 1
            offset = 0.0
            slices = []
            for it in items:
                fraction = it["count"] / grand_total
                raw_length = fraction * circumference
                length = max(raw_length - gap, 0)
                slices.append({
                    "label": it["label"],
                    "count": it["count"],
                    "pct": round(fraction * 100),
                    "color": it["color"],
                    "dasharray": f"{length:.2f} {max(circumference - length, 0):.2f}",
                    "dashoffset": f"{-offset:.2f}",
                })
                offset += raw_length
            return {"r": r, "stroke_width": stroke_width, "cx": 60, "cy": 60, "slices": slices}

        zone_donut = donut_slices([
            {"label": r["name"], "count": r["count"], "color": ZONE_DONUT_COLORS[i % len(ZONE_DONUT_COLORS)]}
            for i, r in enumerate(zones_full)
        ])
        # Bible Translation Status and Language Status both already carry
        # their own per-band color (the same ones driving the bar charts),
        # and sit at 4 categories each -- well within the <=6-8 "stays
        # readable" range, unlike family/script's long tails. EGIDS Vitality
        # (7 bands) doesn't get one -- just the bars, by request.
        scripture_donut = donut_slices([
            {"label": s["label"], "count": s["count"], "color": s["color"]} for s in scripture_status
        ])
        language_status_donut = donut_slices([
            {"label": s["label"], "count": s["count"], "color": s["color"]} for s in language_status
        ])

        families_popup = popup(
            "By language family — full data",
            f"{sum(r['count'] for r in families_full)} of {total} languages have a family on record",
            [{"label": r["name"], "value": r["count"]} for r in families_full],
        )
        scripts_popup = popup(
            "By script — full data",
            f"{sum(r['count'] for r in scripts_full)} of {total} languages have a script on record",
            [{"label": r["name"], "value": r["count"]} for r in scripts_full],
        )

        return {
            "total_languages": total,
            "safe_count": safe_n,
            "endangered_count": endangered_n,
            "extinct_count": extinct_n,
            "unclassified_count": unclassified_n,
            "vitality": vitality,
            "vitality_popups": vitality_popups,
            "headline_popups": headline_popups,
            "scripture_status": scripture_status,
            "scripture_status_popups": scripture_status_popups,
            "scripture_donut": scripture_donut,
            "language_status": language_status,
            "language_status_popups": language_status_popups,
            "language_status_donut": language_status_donut,
            "families": families,
            "families_more": families_more,
            "families_popup": families_popup,
            "zones": zones,
            "zones_more": zones_more,
            "zone_donut": zone_donut,
            "scripts": scripts,
            "scripts_more": scripts_more,
            "scripts_popup": scripts_popup,
            "pct_iso_code": pct_filled("iso_code"),
            "pct_egids": round(100 * egids_classified_n / total) if total else 0,
            "alternate_name_count": (
                conn.execute("SELECT COUNT(*) FROM alternate_name").fetchone()[0]
                if "alternate_name" in existing else 0
            ),
        }
    finally:
        conn.close()
