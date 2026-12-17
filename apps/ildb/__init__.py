"""Internal Database module.

Read-only data-table viewer over every .db file in db/ — the app's own
SQLite databases (users, books, ildb, ...), picked one at a time via
the ?db= query param, one table at a time via ?table=. Admin-only, since
this now exposes users.db/audit_log alongside the original NLCI-India BT
Language Database data (see achieved/schema.sql and
achieved/RAID_Digital_Ecosystem.md, Ch. 6 "Indian Language Database").
"""

import math
import re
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


def _optional_column(conn, table, value_candidates):
    """{language id: value} from a related table, if that table and one of the
    candidate value columns exist. Used for the list's Population / Scripture
    columns; skipped quietly on a database that doesn't have them."""
    if not _table_exists(conn, table):
        return {}
    lang_table = _language_table(conn)
    info = _table_info(conn, table)
    link = _link_column(conn, table, lang_table) if lang_table else None
    by_lower = {c[1].lower(): c[1] for c in info}
    value = next((by_lower[v.lower()] for v in value_candidates if v.lower() in by_lower), None)
    if not link or not value:
        return {}
    out = {}
    for lid, v in conn.execute(f'SELECT "{link}", "{value}" FROM "{table}"').fetchall():
        out.setdefault(lid, v)
    return out


LIST_CELL_MAX = 60  # long text is cut in the list; the detail page has all of it


@ildb.route("/languages")
@viewer_required
def languages():
    """Read-only table of languages from ildb.db. Columns come from the
    language table itself (foreign keys shown as text), so a different
    database layout still lists; Population and Scripture are added when
    the tables for them exist. Each name links to its detail page. Opened
    read-only and never created if missing."""
    columns, rows = ["Language"], []
    error = None

    if not ILDB_DB.exists():
        error = "The language database (ildb.db) isn't available on this server."
    else:
        conn = sqlite3.connect(f"file:{ILDB_DB.as_posix()}?mode=ro", uri=True)
        try:
            lang_table = _language_table(conn)
            if not lang_table:
                raise sqlite3.DatabaseError("no language table")
            info = _table_info(conn, lang_table)
            names = [c[1] for c in info]
            types = {c[1]: c[2] for c in info}
            fks = _fk_map(conn, lang_table)
            pk = _pk_column(conn, lang_table) or next(
                (n for n in names if n.lower() in ("language_id", "id")), names[0]
            )
            name_col = _language_name_column(names)
            order = f'ORDER BY "{name_col}"' if name_col else ""
            cache = {}
            data = []
            for raw in conn.execute(f'SELECT * FROM "{lang_table}" {order}').fetchall():
                record = dict(zip(names, raw))
                fields = _row_values(conn, record, names, types, fks, {pk, name_col}, cache)
                data.append((record[pk], record.get(name_col) if name_col else record[pk], fields))

            # keep only columns that have a value somewhere
            labels = [(f[0], f[1]) for f in (data[0][2] if data else [])]
            keep = [i for i in range(len(labels)) if any(d[2][i][2] not in (None, "") for d in data)]
            columns += [labels[i][1] for i in keep]
            pop = _optional_column(conn, "population", ["Estimated_population"])
            scripture = _optional_column(conn, "translation_project", ["Scripture_status"])
            if pop:
                columns.append("Population")
            if scripture:
                columns.append("Scripture")
            for lid, name, fields in data:
                cells = []
                for i in keep:
                    v = fields[i][2]
                    if isinstance(v, str) and len(v) > LIST_CELL_MAX:
                        v = v[:LIST_CELL_MAX].rstrip() + "…"
                    cells.append(v)
                if pop:
                    cells.append(pop.get(lid))
                if scripture:
                    cells.append(scripture.get(lid))
                rows.append((lid, name, *cells))
        except sqlite3.DatabaseError:
            error = "ildb.db couldn't be read."
            rows = []
        finally:
            conn.close()

    return render_template("languages.html", columns=columns, rows=rows, error=error)


# ---- Language detail page -------------------------------------------------
# Fully schema-driven: nothing here names a table or column the page depends
# on. Whatever ildb.db holds about a language is shown, by walking the
# foreign-key graph out from the language:
#   * every column of the language row (quick-facts box, or a text section
#     when the value is long; foreign keys like family_id / egids_id shown
#     as readable text),
#   * every table that points at language -- by a declared foreign key, or a
#     column called language_id / languageid / lang_id / lg_id. That covers
#     direct tables (alternate names) and link tables (language_country,
#     language_survey, ...); a link table's target row is folded into the
#     same section, so "language_survey" shows the survey's own columns,
#   * every table that points at one of those (survey -> survey_photo,
#     people_group -> literacy, ...), however many steps away.
# Values are shown by kind: yes/no flags as Yes/No, big numbers with
# separators, links as links. Add a table or column to the database and it
# appears on the page with no code change. The dicts below only give
# friendlier names and an order to tables we already know.
SECTION_ORDER = [
    "alternate_name", "alternative_name", "population", "literacy",
    "religion_profile", "translation_project", "survey", "language_location",
    "language_organization", "media_resource",
]
SECTION_TITLES = {
    "alternate_name": "Alternate names",
    "religion_profile": "Religion",
    "translation_project": "Bible translation",
    "language_location": "Locations",
    "language_organization": "Organizations",
    "media_resource": "Media resources",
}
FIELD_LABELS = {
    "iso_code": "ISO 639-3",
    "LgFly": "Language family code",
    "Lg_Status": "Status",
    "grn_rolv": "GRN / ROLV",
    "GRN_ROLV": "GRN / ROLV",
}

# Readable label column for a foreign-key target table (lower-case table
# name -> candidate columns, first one that exists wins). Tables not listed
# fall back to: a column called name / label / title, else the first column
# with "name" in it, else the first text column.
LABEL_COLUMNS = {
    "state": ["State/Union_Territory", "State_Name"],
    "strategic_zone": ["Zone_name"],
    "organization": ["organizationName"],
    "location": ["Location", "CountryNames"],
}

# Integer columns with these names are yes/no flags.
FLAG_NAMES = {
    "confirmed", "active", "enabled", "verified", "available", "revised",
    "approved", "completed", "published", "primary", "standard",
}

_LANG_ID_RE = re.compile(r"^(language|lang|lg)_?id$", re.I)
LONG_TEXT = 90        # a language-row value longer than this gets its own section
MAX_MERGED_COLS = 6   # columns folded in from a link table's target row
MAX_NODES = 60        # safety cap on how many tables one page walks


def _pretty(name, is_fk=False):
    """Column name -> heading: 'StateID' -> 'State', 'Bt_status' -> 'BT status'."""
    if name.isupper() and (len(name) > 3 or "_" in name):
        name = name.lower()  # ALTERNATIVE_NAME -> alternative name (ISO, URL stay as acronyms)
    if is_fk:
        name = re.sub(r"_?id$", "", name, flags=re.I) or name
    if "_" not in name and re.search(r"[a-z][A-Z]", name):
        # MapAvailable / organizationType -> "Map available" / "Organization type"
        words = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", name).split()
        name = " ".join(w if w.isupper() else w.lower() for w in words)
    if name.islower() or "_" in name or name != name.strip():
        name = name.replace("_", " ").strip()
        name = name[:1].upper() + name[1:]
    elif name[:1].islower():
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


def _fk_map(conn, table):
    """{column: (target table, target column or None)} for a table's foreign keys."""
    return {
        fk[3]: (fk[2], fk[4])
        for fk in conn.execute(f'PRAGMA foreign_key_list("{table}")').fetchall()
    }


def _pk_column(conn, table):
    pks = [c[1] for c in _table_info(conn, table) if c[5]]
    return pks[0] if len(pks) == 1 else None


def _label_column(conn, table, cache):
    key = ("label-col", table.lower())
    if key in cache:
        return cache[key]
    info = _table_info(conn, table)
    by_lower = {c[1].lower(): c[1] for c in info}
    pk = {c[1] for c in info if c[5]}
    found = None
    for cand in LABEL_COLUMNS.get(table.lower(), []):
        if cand.lower() in by_lower:
            found = by_lower[cand.lower()]
            break
    if found is None:
        found = next((by_lower[n] for n in ("name", "label", "title") if n in by_lower), None)
    if found is None:
        found = next((c[1] for c in info if c[1] not in pk and "name" in c[1].lower()), None)
    if found is None:
        found = next(
            (c[1] for c in info
             if c[1] not in pk and any(t in (c[2] or "").upper() for t in ("CHAR", "TEXT", "CLOB"))),
            None,
        )
    cache[key] = found
    return found


def _label_for(conn, target_table, target_col, value, cache):
    """Readable text for a foreign-key value (e.g. state_id 5 -> 'Kerala',
    egids_id 3 -> '6a \u2013 Vigorous')."""
    if value is None:
        return None
    key = (target_table.lower(), target_col, value)
    if key in cache:
        return cache[key]
    label = value
    target_col = target_col or _pk_column(conn, target_table)
    if target_col:
        by_lower = {c[1].lower(): c[1] for c in _table_info(conn, target_table)}
        if "level" in by_lower and "label" in by_lower:
            row = conn.execute(
                f'SELECT "{by_lower["level"]}", "{by_lower["label"]}" FROM "{target_table}" WHERE "{target_col}" = ?',
                (value,),
            ).fetchone()
            if row and row[0] not in (None, ""):
                label = f"{row[0]} \u2013 {row[1]}" if row[1] not in (None, "") else row[0]
        else:
            label_col = _label_column(conn, target_table, cache)
            if label_col:
                row = conn.execute(
                    f'SELECT "{label_col}" FROM "{target_table}" WHERE "{target_col}" = ?', (value,)
                ).fetchone()
                if row and row[0] not in (None, ""):
                    label = row[0]
    cache[key] = label
    return label


def _display(value, declared_type, name):
    """Value as it should read on the page."""
    if isinstance(value, (bytes, bytearray)):
        return f"({len(value)} bytes)"
    d = (declared_type or "").upper()
    n = name.lower()
    if isinstance(value, (int, float)) and not isinstance(value, bool) and value in (0, 1) and (
        d.startswith(("TINYINT", "BOOL", "BIT")) or n.startswith(("is_", "has_")) or n.endswith("_flag")
        or n in FLAG_NAMES
    ):
        return "Yes" if value else "No"
    if isinstance(value, int) and not isinstance(value, bool) and abs(value) >= 10000:
        return f"{value:,}"
    return value


def _language_table(conn):
    row = conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND lower(name) = 'language'"
    ).fetchone()
    return row[0] if row else None


def _link_column(conn, table, lang_table):
    """The column that points a row of `table` at a language, if it has one."""
    for col, (target, _to) in _fk_map(conn, table).items():
        if target.lower() == lang_table.lower():
            return col
    for c in _table_info(conn, table):
        if _LANG_ID_RE.match(c[1]):
            return c[1]
    return None


def _entity_extras(conn, table, cache):
    """Columns of a link table's target row worth folding into the section:
    everything except its id and its label (the label is already shown as the
    foreign-key value). A pure lookup (id + name) has none."""
    key = ("extras", table.lower())
    if key in cache:
        return cache[key]
    label_col = _label_column(conn, table, cache)
    out = [
        (c[1], c[2]) for c in _table_info(conn, table)
        if not c[5] and c[1] != label_col
    ][:MAX_MERGED_COLS]
    cache[key] = out
    return out


def _title_for(table):
    t = table.lower()
    if t in SECTION_TITLES:
        return SECTION_TITLES[t]
    if t.startswith("language_") and len(t) > len("language_"):
        table = table[len("language_"):]
    return _pretty(table)


def _fetch(conn, table, lang_table, pred, language_id, hide, via, cache):
    """(headings, rows) for one table. Ids are hidden, foreign keys shown as
    text, a link table's target row folded in, empty columns dropped.
    None when there is nothing to show."""
    info = _table_info(conn, table)
    types = {c[1]: c[2] for c in info}
    fks = _fk_map(conn, table)
    pk_cols = [c[1] for c in info if c[5]]
    hidden = set(hide)
    # A composite key like (language_id, country_id) is all foreign keys, so
    # only a single-column key counts as a bare id.
    if len(pk_cols) == 1:
        hidden |= set(pk_cols)
    shown = [c[1] for c in info if c[1] not in hidden]
    if not shown:
        return None
    sql = f'SELECT {", ".join(chr(34) + n + chr(34) for n in shown)} FROM "{table}" WHERE {pred}'
    raw = conn.execute(sql, {"lid": language_id}).fetchall()
    if not raw:
        return None
    # The column we arrived by (a child table's foreign key to its parent)
    # is redundant when every row shares one parent.
    if via in shown:
        i = shown.index(via)
        if len({r[i] for r in raw}) == 1:
            shown.pop(i)
            raw = [tuple(v for j, v in enumerate(r) if j != i) for r in raw]
            if not shown:
                return None

    # Column plan: each column, then (for link-table targets) the target's extras.
    plan = []  # (heading, kind, ...)
    target_of = {}
    for n in shown:
        plan.append(("col", n))
        if n in fks and n != via and fks[n][0].lower() != lang_table.lower() and _table_exists(conn, fks[n][0]):
            target = fks[n][0]
            to = fks[n][1] or _pk_column(conn, target)
            if to:
                target_of[n] = (target, to)
                tfks = _fk_map(conn, target)
                for ename, etype in _entity_extras(conn, target, cache):
                    plan.append(("extra", n, ename, etype, ename in tfks))

    entity_rows = {}

    def entity_value(fk_col, ename, etype, key):
        target, to = target_of[fk_col]
        ck = (target.lower(), to, key)
        if ck not in entity_rows:
            cols = [c[1] for c in _table_info(conn, target)]
            r = conn.execute(f'SELECT * FROM "{target}" WHERE "{to}" = ?', (key,)).fetchone()
            entity_rows[ck] = dict(zip(cols, r)) if r else {}
        v = entity_rows[ck].get(ename)
        efks = _fk_map(conn, target)
        if v is not None and ename in efks:
            v = _label_for(conn, efks[ename][0], efks[ename][1], v, cache)
        return _display(v, etype, ename)

    rows = []
    for r in raw:
        by_col = dict(zip(shown, r))
        out = []
        for step in plan:
            if step[0] == "col":
                n = step[1]
                v = by_col[n]
                if n in fks:
                    v = _label_for(conn, fks[n][0], fks[n][1], v, cache)
                out.append(_display(v, types.get(n), n))
            else:
                _, fk_col, ename, etype, _is_fk = step
                key = by_col[fk_col]
                out.append(entity_value(fk_col, ename, etype, key) if key is not None else None)
        rows.append(out)

    keep = [i for i in range(len(plan)) if any(r[i] not in (None, "") for r in rows)]
    if not keep:
        return None
    headings, seen = [], set()
    for i in keep:
        step = plan[i]
        h = _pretty(step[1], step[1] in fks) if step[0] == "col" else _pretty(step[2], step[4])
        if h.lower() in seen and step[0] == "extra":
            h = f"{_pretty(step[1], True)} {h[:1].lower()}{h[1:]}"
        seen.add(h.lower())
        headings.append(h)
    return headings, [[r[i] for i in keep] for r in rows]


def _discover_sections(conn, lang_table, language_id, cache):
    """Walk the foreign-key graph out from the language. Returns
    [{'title', 'table', 'columns', 'rows'}] for every table with data."""
    tables = [
        r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
        ).fetchall()
        if r[0].lower() != lang_table.lower()
    ]
    by_lower = {t.lower(): t for t in tables}
    fks = {t: _fk_map(conn, t) for t in tables}

    def target(t, col):
        """(target table, target column) of one of t's foreign keys, or None."""
        tgt, to = fks[t][col]
        tt = by_lower.get(tgt.lower())
        to = to or (_pk_column(conn, tt) if tt else None)
        return (tt, to) if tt and to else None

    # reached[table] = how to select this language's rows from it.
    reached = {}
    order = []
    for t in tables:
        link = _link_column(conn, t, lang_table)
        if link:
            reached[t] = {"pred": f'"{link}" = :lid', "hide": {link}, "via": None, "depth": 0}
            order.append(t)

    # Entities: a link table's target rows (people_group, survey, ...). They
    # are folded into the link table's section, but their children
    # (literacy, survey_photo, ...) are real sections, so we walk from them
    # too. A bare lookup (id + name, like country) is not walked from -- that
    # would pull in rows that have nothing to do with this language.
    nodes = [(t, reached[t]["pred"], 0) for t in order]
    entity_seen = set()
    i = 0
    while i < len(nodes) and len(nodes) < MAX_NODES:
        node, pred, depth = nodes[i]
        i += 1
        # forward: a section's foreign keys lead to entities
        if node in reached:
            for col in fks[node]:
                if col in reached[node]["hide"] or col == reached[node]["via"]:
                    continue
                tt = target(node, col)
                if not tt or tt[0] in reached or tt[0] in entity_seen:
                    continue
                if not _entity_extras(conn, tt[0], cache):
                    continue
                entity_seen.add(tt[0])
                epred = f'"{tt[1]}" IN (SELECT "{col}" FROM "{node}" WHERE {pred})'
                nodes.append((tt[0], epred, depth + 1))
        # reverse: tables that point at this node
        for z in tables:
            if z in reached or z == node or z in entity_seen:
                continue
            for col in fks[z]:
                tt = target(z, col)
                if tt and tt[0] == node:
                    zpred = f'"{col}" IN (SELECT "{tt[1]}" FROM "{node}" WHERE {pred})'
                    reached[z] = {"pred": zpred, "hide": set(), "via": col, "depth": depth + 1}
                    order.append(z)
                    nodes.append((z, zpred, depth + 1))
                    break

    found = []
    for t in order:
        r = reached[t]
        data = _fetch(conn, t, lang_table, r["pred"], language_id, r["hide"], r["via"], cache)
        if data:
            found.append({"table": t, "columns": data[0], "rows": data[1], "depth": r["depth"]})

    def sort_key(sec):
        t = sec["table"].lower()
        return (sec["depth"], SECTION_ORDER.index(t) if t in SECTION_ORDER else len(SECTION_ORDER), t)

    found.sort(key=sort_key)
    for sec in found:
        sec["title"] = _title_for(sec["table"])
    return found


def _row_values(conn, record, names, types, fks, skip, cache):
    """[(column, label, value, is_egids)] for one language row, foreign keys
    shown as text. EGIDS is either a foreign key (shown as "level - label")
    or a bare Status_ID in the row."""
    out = []
    for n in names:
        if n in skip:
            continue
        v = record[n]
        is_egids = "egids" in n.lower()
        if v not in (None, ""):
            if n in fks:
                v = _label_for(conn, fks[n][0], fks[n][1], v, cache)
            elif is_egids and _table_exists(conn, "EGIDS_level"):
                cols = [c[1].lower() for c in _table_info(conn, "EGIDS_level")]
                found = conn.execute(
                    "SELECT Level" + (", Label" if "label" in cols else ", NULL")
                    + " FROM EGIDS_level WHERE Status_ID = ?", (v,)
                ).fetchone()
                if found:
                    v = f"{found[0]} – {found[1]}" if found[1] else found[0]
            v = _display(v, types.get(n), n)
        label = "EGIDS" if is_egids else (FIELD_LABELS.get(n) or _pretty(n, n in fks))
        out.append((n, label, v, is_egids))
    return out


def _language_name_column(names):
    return next((n for n in names if n.lower() == "language_name"), None) or next(
        (n for n in names if n.lower() == "name"), None
    ) or next((n for n in names if "name" in n.lower()), None)


# Headline numbers lifted into the quick-facts box if a section has them:
# (label, heading to look for).
STAT_TILES = [
    ("Speakers", "Estimated population"),
    ("Christians", "Christian population"),
    ("Literacy L1", "Literacy L1"),
    ("Literacy L2", "Literacy L2"),
]


def _format_number(value):
    """5000 / '5000' -> '5,000'; anything else comes back unchanged."""
    try:
        text = str(value).strip()
        if text.lstrip("-").isdigit():
            return f"{int(text):,}"
    except (TypeError, ValueError):
        pass
    return value


def _norm(text):
    return re.sub(r"[^a-z0-9]", "", str(text).lower()).rstrip("s")


def _build_cards(sections):
    """Turn raw sections into display blocks and pull out the headline numbers.

    One row -> label/value list; a lone column -> a plain list (alternate
    names, countries); anything else -> a small table."""
    stats = []
    for label, heading in STAT_TILES:
        for s in sections:
            if len(s["rows"]) == 1 and heading in s["columns"]:
                i = s["columns"].index(heading)
                value = s["rows"][0][i]
                if value not in (None, ""):
                    stats.append((label, _format_number(value)))
                s["columns"].pop(i)
                s["rows"][0].pop(i)
                break
    cards = []
    for s in sections:
        cols, rows = s["columns"], s["rows"]
        if not cols:
            continue
        if len(cols) == 1 and (len(rows) > 1 or _norm(cols[0]) == _norm(s["title"])):
            items = [r[0] for r in rows if r[0] not in (None, "")]
            if items:
                cards.append({"title": s["title"], "kind": "list", "text": ", ".join(str(i) for i in items)})
        elif len(rows) == 1:
            pairs = [(c, v) for c, v in zip(cols, rows[0]) if v not in (None, "")]
            if pairs:
                cards.append({"title": s["title"], "kind": "facts", "pairs": pairs})
        else:
            cards.append({"title": s["title"], "kind": "table", "columns": cols, "rows": rows})
    return stats, cards


@ildb.route("/languages/<int:language_id>")
@viewer_required
def language_detail(language_id):
    """Everything ildb.db holds about one language. Read-only."""
    if not ILDB_DB.exists():
        abort(404)
    conn = sqlite3.connect(f"file:{ILDB_DB.as_posix()}?mode=ro", uri=True)
    conn.row_factory = None
    try:
        lang_table = _language_table(conn)
        if not lang_table:
            abort(404)
        info = _table_info(conn, lang_table)
        names = [c[1] for c in info]
        types = {c[1]: c[2] for c in info}
        lang_pk = _pk_column(conn, lang_table) or next(
            (n for n in names if n.lower() in ("language_id", "id")), names[0]
        )
        row = conn.execute(
            f'SELECT * FROM "{lang_table}" WHERE "{lang_pk}" = ?', (language_id,)
        ).fetchone()
        if row is None:
            abort(404)
        record = dict(zip(names, row))
        cache = {}
        fks = _fk_map(conn, lang_table)

        name_col = _language_name_column(names)
        name = record.get(name_col) if name_col else None

        # Every column of the language row: short values go in the quick-facts
        # box, long ones become a text section.
        egids_text = None
        infobox, long_cards = [], []
        for n, label, v, is_egids in _row_values(
            conn, record, names, types, fks, {lang_pk, name_col}, cache
        ):
            if v in (None, ""):
                continue
            if is_egids:
                egids_text = egids_text or str(v)
            if isinstance(v, str) and (len(v) > LONG_TEXT or "\n" in v):
                long_cards.append({"title": label, "kind": "text", "text": v})
            else:
                infobox.append((label, v))

        sections = _discover_sections(conn, lang_table, language_id, cache)
    except sqlite3.DatabaseError:
        abort(500)
    finally:
        conn.close()

    stats, cards = _build_cards(sections)
    infobox.extend(stats)
    cards = long_cards + cards

    # One plain sentence up top, built only from what the database says.
    name = name or f"Language {language_id}"
    iso = record.get("iso_code")
    script = record.get("script")
    status = record.get("Lg_Status")
    bits = []
    if iso:
        bits.append(f"ISO 639-3 code {iso}")
    if script:
        bits.append(f"written in {script} script")
    lead = f"{name} is a language" + (" (" + "; ".join(bits) + ")" if bits else "") + "."
    follow = []
    if status:
        follow.append(f"status is recorded as {status}")
    if egids_text:
        follow.append(f"EGIDS level is {egids_text}")
    if follow:
        lead += " Its " + " and its ".join(follow) + "."
    speakers = dict(stats).get("Speakers")
    if speakers:
        lead += f" The estimated population is {speakers}."

    return render_template(
        "language_detail.html",
        name=name,
        lead=lead,
        infobox=infobox,
        cards=cards,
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
