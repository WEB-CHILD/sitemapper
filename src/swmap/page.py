"""Build the sitemap page: one self-contained HTML file, no server needed.

It shows the levels as a tree with one column per year, page counts, the first
capture of each level with links to local SolrWayback playback and the Wayback
Machine, and a footer saying how the data was made.

--table adds labels from a research table (.csv, or .xlsx with openpyxl
installed). It needs a column naming archive paths ("Archive path" or "path",
e.g. example.com/kids/) and one with labels ("Audience" or "label"). "Year"
and "Site" (or "name") columns are used when present. Labels go only on the
exact levels the table names.
"""

import csv
import html
import json
import re
import sys
from datetime import date
from importlib import resources

from . import __version__

PALETTE = ["#2f9e6b", "#2f7fd6", "#8a5cc8", "#d9822b", "#c2417a", "#5f7f1f", "#b8860b", "#4a6fa5"]
ALIASES = {"path": ("archive path", "path"), "label": ("audience", "label"),
           "year": ("year",), "name": ("site", "name")}


def add_arguments(ap):
    ap.add_argument("--levels", metavar="CSV",
                    help="levels file to show (default: the newest <outdir>/levels_depth<N>_*.csv)")
    ap.add_argument("--depth", type=int, default=2,
                    help="which levels file to pick when --levels is not given (default 2)")
    ap.add_argument("--table", metavar="FILE", help="research table with paths and labels")
    ap.add_argument("--heading", help="page heading (default: '<host> in the web archive, <years>')")


def read_levels(path):
    raw = []
    with open(path, newline="", encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            ys = [int(y) for y in (r.get("years") or "").split(";") if y.strip().isdigit()]
            raw.append((r, ys))
    years = [y for _, ys in raw for y in ys]
    if not years:
        sys.exit(f"{path} has no years; is it a levels file?")
    y0, y1 = min(years), max(years)
    rows = []
    for r, ys in raw:
        mask = 0
        for y in ys:
            mask |= 1 << (y - y0)
        rows.append([r["host"], r["path"], int(r["depth"]), int(r["pages"]),
                     int(r["first_year"]) if r["first_year"] else y0,
                     int(r["last_year"]) if r["last_year"] else y0, mask,
                     (r.get("title") or "").strip(), r.get("first_timestamp", ""),
                     r.get("first_url", ""), r.get("flag", ""), int(r.get("folded") or 0),
                     int(r.get("grouped") or 0)])
    return rows, y0, y1 - y0 + 1


def read_table(path):
    """Rows as dicts with lower-case header names."""
    if path.lower().endswith((".xlsx", ".xlsm")):
        try:
            from openpyxl import load_workbook
        except ImportError:
            sys.exit("Reading an .xlsx table needs openpyxl (pip install openpyxl), "
                     "or save the table as .csv.")
        wb = load_workbook(path, read_only=True, data_only=True)
        for ws in wb.worksheets:
            data = [list(r) for r in ws.iter_rows(values_only=True)]
            head = [str(c or "").strip().lower() for c in data[0]] if data else []
            if any(h in ALIASES["path"] for h in head):
                return [dict(zip(head, r)) for r in data[1:]]
        sys.exit(f'No sheet in {path} has an "Archive path" or "path" column.')
    with open(path, newline="", encoding="utf-8-sig") as f:
        return [{(k or "").strip().lower(): v for k, v in r.items()} for r in csv.DictReader(f)]


def column(row, field):
    for name in ALIASES[field]:
        if name in row:
            return str(row[name] if row[name] is not None else "").strip()
    return ""


def tags_for(names):
    """Short tags: initials ('Young children' -> 'YC'), the full name when initials clash."""
    initials = {n: "".join(w[0] for w in n.split()).upper() for n in names}
    clash = {t for t in initials.values() if list(initials.values()).count(t) > 1}
    return {n: (n if t in clash or len(t) > 4 else t) for n, t in initials.items()}


def labelled_levels(table):
    """({host+path: {n: [site names], a: {tag: [years]}}}, [label dicts])."""
    names, vet = [], {}
    for r in table:
        key, label = column(r, "path"), column(r, "label")
        if not key or not label:
            continue
        key = re.sub(r"^[a-z]+://", "", key.lower())
        key = key[4:] if key.startswith("www.") else key
        key = key if "/" in key else key + "/"
        key = key if key.endswith("/") else key + "/"
        canon = next((n for n in names if n.lower() == label.lower()), None)
        if canon is None:
            names.append(label)
            canon = label
        v = vet.setdefault(key, {"n": [], "a": {}})
        site = column(r, "name")
        if site and site not in v["n"]:
            v["n"].append(site)
        years = v["a"].setdefault(canon, set())
        try:
            years.add(int(float(column(r, "year").lstrip("'"))))
        except ValueError:
            pass
    tags = tags_for(names)
    labels = [{"tag": tags[n], "name": n, "color": PALETTE[i % len(PALETTE)]}
              for i, n in enumerate(names)]
    vet = {k: {"n": v["n"], "a": {tags[a]: sorted(ys) for a, ys in v["a"].items()}}
           for k, v in vet.items()}
    return vet, labels


def footer(host, levels_path, rows, y0, ny, outdir):
    """How the data was made, from the export manifest and the levels report."""
    esc = html.escape
    parts = []
    manifest = outdir / "manifest_export.json"
    report_path = levels_path.with_name(
        levels_path.name.replace("levels_depth", "levels_report_depth")).with_suffix(".json")
    report = json.loads(report_path.read_text(encoding="utf-8")) if report_path.exists() else {}
    if manifest.exists():
        m = json.loads(manifest.read_text(encoding="utf-8"))
        parts.append(f"Data: {m['rows_exported']:,} archived HTML captures exported from "
                     f"SolrWayback on {m['run_at_utc'][:10]} with the query "
                     f"<code>{esc(m['scope'])}</code>.")
    elif report:
        parts.append(f"Data: {report['rows']:,} archived HTML captures read from "
                     f"<code>{esc(report['input'].rsplit('/', 1)[-1])}</code>.")
    hosts = len({r[0] for r in rows})
    s = report.get("settings", {})
    depth = s.get("depth", max(r[2] for r in rows))
    parts.append(f"Reduced to {len(rows):,} levels on {hosts:,} hosts, up to {depth} folders "
                 f"deep, {y0}–{y0 + ny - 1}. Page counts are distinct archived HTML paths "
                 f"at or below each level; repeat captures and query-string variants count once.")
    folds = report.get("folding", [])
    if folds:
        listed = sum(f["folded"] for f in folds if f.get("listed", True))
        merged = sum(f["folded"] for f in folds if not f.get("listed", True))
        text = (f"Where more than {s.get('fold_min', 50)} small folders or hosts (at most "
                f"{s.get('thin_pages', 2)} pages each) sit side by side, they are gathered in a "
                f"group row")
        if listed:
            text += f" ({listed:,} of them can be opened in the page)"
        if merged:
            text += (f"; groups of more than {s.get('list_max', 500)} are one row only "
                     f"({merged:,} folders)")
        parts.append(text + f". All their names are in <code>{esc(report['outputs'][1])}</code>.")
    fixed = {}
    for note in report.get("title_charsets", {}).values():
        for conversion, k in note["charsets"].items():
            cs = conversion.rsplit(" -> ", 1)[-1]
            fixed[cs] = fixed.get(cs, 0) + k
    if fixed:
        n = sum(fixed.values())
        parts.append(f"{n:,} title{'s' if n != 1 else ''} stored with the wrong charset "
                     f"{'were' if n != 1 else 'was'} "
                     f"decoded again as {', '.join(esc(c) for c in sorted(fixed))}; the levels report lists "
                     f"the charsets they had been read with.")
    extra = [f"<code>--{k.replace('_', '-')} {esc(str(v))}</code>" for k, v in s.items()
             if v and k in ("from_year", "to_year", "path_param", "ignore_title", "title_charset")]
    if extra:
        parts.append("Settings: " + ", ".join(extra) + ".")
    parts.append("Archive links open the first capture found for a level; the Wayback Machine "
                 "may hold a different capture, or none, at that time.")
    parts.append(f"Generated {date.today().strftime('%d %B %Y').lstrip('0')} by "
                 f"swmap {__version__}.")
    return " ".join(parts)


def newest(outdir, pattern):
    found = sorted(outdir.glob(pattern))
    return found[-1] if found else None


def run(sw, args):
    from pathlib import Path
    outdir = args.outdir
    levels_path = Path(args.levels) if getattr(args, "levels", None) else \
        newest(outdir, f"levels_depth{args.depth}_*.csv")
    if not levels_path or not levels_path.exists():
        sys.exit(f"No levels_depth{args.depth}_<date>.csv in {outdir}. "
                 f"Run `swmap levels {args.host}` first, or pass --levels.")
    rows, y0, ny = read_levels(levels_path)
    vet, labels = labelled_levels(read_table(args.table)) if args.table else ({}, [])
    known = {r[0] + r[1] for r in rows}
    for key in vet:
        if key not in known:
            print(f"Warning: table path not among the levels: {key}", file=sys.stderr)
    # Opened and listed first. naver.com itself may hold nothing while jr.naver.com
    # is the site, so fall back to the shortest content host.
    roots = [r for r in rows if r[2] == 0 and not r[10] and not r[11] and not r[12]]
    main = args.host if any(r[0] == args.host for r in roots) else \
        min(roots, key=lambda r: (len(r[0]), -r[3]))[0] if roots else args.host
    # link to the SolrWayback the data came from, unless told otherwise
    playback = sw.playback_prefix()
    manifest = outdir / "manifest_export.json"
    if not args.solrwayback and manifest.exists():
        base = json.loads(manifest.read_text(encoding="utf-8")).get("solrwayback")
        playback = base.rstrip("/") + "/services/web/" if base else playback
    yrange = f"{y0}–{y0 + ny - 1}"
    heading = args.heading or f"{args.host} in the web archive, {yrange}"
    folded_csv = levels_path.name.replace("levels_depth", "folded_depth")

    def dumps(o):
        return json.dumps(o, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")

    page = resources.files("swmap").joinpath("sitemap.html").read_text(encoding="utf-8")
    for key, value in [
            ("__HOST__", html.escape(args.host)),
            ("__HEADING__", html.escape(heading)),
            ("__FOOTER__", footer(args.host, levels_path, rows, y0, ny, outdir)),
            ("__HASTABLE__", dumps(bool(args.table))),
            ("__MAINHOST__", dumps(main)),
            ("__FOLDEDCSV__", dumps(folded_csv)),
            ("__LABELS__", dumps(labels)),
            ("__VET__", dumps(vet)),
            ("__SWBASE__", dumps(playback)),
            ("__Y0__", str(y0)),
            ("__NY__", str(ny)),
            ("__DATA__", dumps(rows))]:  # last: titles may contain anything
        page = page.replace(key, value)
    out = outdir / levels_path.name.replace("levels_depth", "sitemap_depth").replace(".csv", ".html")
    out.write_text(page, encoding="utf-8")
    print(f"{len(rows)} levels, {yrange}, {len(vet)} labelled paths, {len(page) // 1024} KB "
          f"-> {out}", file=sys.stderr)
    return out
