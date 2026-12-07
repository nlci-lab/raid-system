"""Survey Tools: lists and serves the files in survey_tools/ (a sibling of
core/ on the server, uploaded directly, not part of the git repo). Staff
(tier <= 4) only; read-only."""

from pathlib import Path

from flask import Blueprint, abort, render_template, send_from_directory

from apps.levels import current_level, tier

survey_tools = Blueprint("survey_tools", __name__, template_folder="templates")

TOOLS_DIR = Path(__file__).resolve().parent.parent.parent.parent / "survey_tools"

# (heading, [file names or folder prefixes]) in display order
GROUPS = [
    ("Wordlist", ["Wordlist - RAID NLCI.pdf", "Wordlist Sample.txt", "English Wordlist.cogx", "English Wordlist (old-pc).cogx"]),
    ("Questionnaires", ["LUAV Questionnaire file.pdf", "Village Questionnire 2023.pdf", "Domains of Language Use 2023.pdf", "Bilingualism Tool Notes.pdf"]),
    ("Dialect mapping", ["Dialect Mapping 2023.pdf", "Geodata/"]),
    ("SIR / Paint Brush", ["Paint Brush - SIR_MUDUGA_Pilot Test.xlsx"]),
    ("Survey documentation", ["RAID Survey Documentation Guide- Standard Formatting.docx.pdf",
                              "RAID Survey Library & Archieve - RAID Library.csv",
                              "RAID Website Language Info - LNG Info.csv"]),
]


TEXT_EXTS = (".txt", ".csv", ".md", ".json", ".geojson", ".topojson")


def _require_staff():
    level = current_level()
    if level is None or tier(level) > 3:  # RAID members and above
        abort(403)


def _size(n):
    for unit in ("B", "KB", "MB"):
        if n < 1024 or unit == "MB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024


def _files():
    out = []
    for p in sorted(TOOLS_DIR.rglob("*")):
        if p.is_file():
            rel = p.relative_to(TOOLS_DIR).as_posix()
            ext = p.suffix.lstrip(".").upper() or "FILE"
            out.append({"rel": rel, "name": p.name, "size": _size(p.stat().st_size), "ext": ext[:5]})
    return out


@survey_tools.route("/survey-tools")
def index():
    _require_staff()
    files = _files() if TOOLS_DIR.is_dir() else []
    used, groups = set(), []
    for heading, keys in GROUPS:
        items = [f for f in files if any(f["rel"] == k or (k.endswith("/") and f["rel"].startswith(k)) for k in keys)]
        used.update(f["rel"] for f in items)
        geo = [f for f in items if f["rel"].startswith("Geodata/")]
        items = [f for f in items if f not in geo]
        if items:
            groups.append({"heading": heading, "files": items})
        for folder in sorted({f["rel"].split("/")[1] for f in geo}):
            groups.append({"heading": "Geodata: " + folder.replace("_", " "),
                           "files": [f for f in geo if f["rel"].split("/")[1] == folder]})
    rest = [f for f in files if f["rel"] not in used]
    if rest:
        groups.append({"heading": "Other", "files": rest})
    return render_template("survey_tools.html", groups=groups)


@survey_tools.route("/survey-tools/file/<path:rel>")
def download(rel):
    _require_staff()
    # Shown in the browser, not downloaded. Text-like files are served as
    # plain UTF-8 text so the browser displays them; PDFs and images render
    # natively; formats a browser cannot show (.xlsx, .cogx, shapefiles)
    # still fall back to the browser's own download.
    mimetype = "text/plain" if rel.lower().endswith(TEXT_EXTS) else None
    return send_from_directory(TOOLS_DIR, rel, as_attachment=False, mimetype=mimetype)
