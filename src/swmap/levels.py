"""Reduce the captures to site levels: hosts, sections and subsections.

One row per host and path level, up to --depth folders deep. pages counts
distinct paths at or below the level: repeat captures and query-string
variants (?id=..., ;jsessionid=...) count once, so the numbers describe the
site's structure, not crawl volume.

Site-specific quirks are handled by rules based on the shape of the data,
not by per-site settings:

  grouping  A folder with more than --fold-min subfolders of at most
            --thin-pages pages each gets those small subfolders gathered
            under one {folded} level, which the page shows collapsed. Larger
            subfolders keep their place. Up to --list-max small folders are
            kept as rows of their own (grouped=1) so the group can be
            opened; a bigger group (one folder per user, club or ID: tens of
            thousands) is merged into the single row. The same applies to
            hosts. Every small folder is listed in folded_<date>.csv.
  titles    A title that turns up on many levels of a host (the site's
            name, a section banner) loses to a title specific to the level,
            but is still used when there is nothing better. Titles of non-200
            captures and English error pages are ignored, and so is anything
            matching --ignore-title (for error pages in other languages).
  charsets  Titles garbled by a misdetected charset ('Ã¢ÀÇ·Â') are decoded
            again with the host's dominant non-Western content_encoding, or
            as UTF-8. A title is changed only if it decodes cleanly.
  flags     Asset, mail and test hosts are flagged 'service', folders such as
            css, js and images 'technical'. Flags only grey a row out.
            cgi-bin is not flagged: on 1990s sites it often served content.

What every rule did goes into levels_report_<date>.json and is printed.
"""

import codecs
import csv
import json
import re
import sys
from collections import Counter, defaultdict
from urllib.parse import parse_qs, urlsplit

csv.field_size_limit(sys.maxsize)

COLUMNS = ["host", "path", "depth", "pages", "first_year", "last_year", "years", "title",
           "first_crawl_date", "first_timestamp", "first_url", "flag", "folded", "grouped"]
FOLDED = "{folded}"

INDEX_LIKE = re.compile(r"^(index|default|home|main|start|welcome)\.[a-z0-9]+$", re.I)
# A backstop only; error pages in other languages need --ignore-title.
ERROR_TITLE = re.compile(r"\b40[0-9]\b|\b50[0-9]\b|not found|\berror\b|under construction|"
                         r"^\s*30[0-9]\b|moved (permanently|temporarily)|^\s*found\s*$|"
                         r"^\s*redirect", re.I)
TECHNICAL_SEGMENTS = {
    "css", "js", "script", "scripts", "javascript", "include", "includes",
    "inc", "ssi", "img", "image", "images", "gfx", "graphics", "pics", "icons", "_vti_bin",
    "_vti_cnf", "_vti_pvt", "aspnet_client", "admin", "error", "errors", "templates",
}
SERVICE_HOST = re.compile(
    r"^(img|image|images|static|media|cdn|assets|file|files|upload|download|ftp|mail|webmail|"
    r"smtp|pop|imap|chat|test|dev|stage|staging|admin|ad|ads|adserver|banner|stat|stats|"
    r"counter|log|proxy|cache)\d*\.", re.I)
WESTERN = {"ascii", "utf-8", "iso8859-1", "iso8859-15", "cp1252"}
SUPERSET = {"euc_kr": "cp949", "gb2312": "gb18030", "gbk": "gb18030", "shift_jis": "cp932",
            "big5": "big5hkscs"}
GARBLED = re.compile(r"[\x80-\xff]{2,}")
CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")


def add_arguments(ap):
    ap.add_argument("--input", metavar="CSV",
                    help="a SolrWayback CSV export to read instead of the newest "
                         "<outdir>/captures_<date>.csv")
    ap.add_argument("--depth", type=int, default=2, help="folder levels to keep (default 2)")
    ap.add_argument("--from-year", type=int, help="ignore captures before this year")
    ap.add_argument("--to-year", type=int, help="ignore captures after this year")
    ap.add_argument("--thin-pages", type=int, default=2, metavar="N",
                    help="a folder with at most N pages counts as thin (default 2)")
    ap.add_argument("--fold-min", type=int, default=50, metavar="N",
                    help="group thin subfolders when there are more than N of them (default 50)")
    ap.add_argument("--list-max", type=int, default=500, metavar="N",
                    help="keep the folders of a group as rows the page can open when there are "
                         "at most N of them; bigger groups become one row (default 500)")
    ap.add_argument("--path-param", metavar="NAME",
                    help="query parameter that holds a page's real path, "
                         "e.g. nroriginalurl for /templates/x.aspx?nroriginalurl=/sport/")
    ap.add_argument("--ignore-title", metavar="REGEX",
                    help="ignore titles matching this (case-insensitive), e.g. "
                         "'ikke fundet|fejlside' for Danish error pages")
    ap.add_argument("--title-charset", metavar="NAME",
                    help="try this charset first for garbled titles (needed for exports "
                         "without a content_encoding column)")


# ---------------------------------------------------------------- parsing

def split_url(raw, path_param=None):
    """(host, [folder segments], filename, dedupe path) or None.

    www. is dropped, as in url_norm. An extensionless last segment counts as a
    folder, so endpoints like /search or /servlet/dict get a level of their own.
    """
    raw = (raw or "").strip()
    if not raw:
        return None
    if "//" not in raw:
        raw = "http://" + raw
    try:
        parts = urlsplit(raw)
        host = (parts.hostname or "").lower()
    except ValueError:
        return None
    if not host:
        return None
    if host.startswith("www."):
        host = host[4:]
    path = parts.path or "/"
    if path_param and parts.query:
        for key, values in parse_qs(parts.query).items():
            if key.lower() == path_param.lower() and values and values[0]:
                orig = values[0]
                path = urlsplit(orig).path if "//" in orig else orig
                if not path.startswith("/"):
                    path = "/" + path
                break
    path = re.sub(r";[^/]*", "", path)
    path = re.sub(r"/{2,}", "/", path)
    segs = [s for s in path.split("/") if s]
    filename = ""
    if segs and not path.endswith("/") and "." in segs[-1]:
        filename = segs.pop()
    return host, segs, filename, path.lower()


def year_of(row, year_col, date_col):
    if year_col and (row.get(year_col) or "").strip().isdigit():
        return int(row[year_col].strip())
    d = (row.get(date_col) or "").strip() if date_col else ""
    return int(d[:4]) if d[:4].isdigit() else None


def codec_name(label):
    try:
        name = codecs.lookup((label or "").strip()).name
    except LookupError:
        return None
    return SUPERSET.get(name, name)


# ---------------------------------------------------------------- titles

def as_bytes(text, read_as=None):
    """The bytes a mis-decoded title came from.

    Characters below 256 are their own byte. The rest (Ž, Ÿ, Œ, €...) sit at
    different bytes in cp1252 and ISO-8859-15, so they are mapped back with the
    charset the capture was read as, cp1252 when that is not known.
    """
    extras = read_as if read_as in ("cp1252", "iso8859-15") else "cp1252"
    out = bytearray()
    for ch in text:
        if ord(ch) < 256:
            out.append(ord(ch))
        else:
            try:
                out += ch.encode(extras)
            except UnicodeEncodeError:
                return None
    return bytes(out)


def fix_title(title, charsets, read_as=None):
    """(title decoded again with the first charset that fits cleanly, that charset).

    read_as is the charset Solr read the capture with. A title read with a
    non-Western charset that is not among charsets (Cyrillic IBM855 on a Korean
    site, say) is turned back into bytes with it. Without that, only titles with
    a run of Latin-1 high characters are tried. Titles that no charset decodes
    cleanly come back unchanged with charset None.
    """
    if read_as and read_as not in WESTERN and read_as not in charsets:
        try:
            raw = title.encode(read_as)
        except (UnicodeEncodeError, LookupError):
            return title, None
    elif GARBLED.search(title):
        # also when the page itself was read right: Solr decodes titles on their own
        raw = as_bytes(title, read_as)
    else:
        return title, None
    if raw is None or raw.isascii():
        return title, None
    for cs in charsets:
        try:
            fixed = raw.decode(cs)
        except UnicodeDecodeError as exc:
            # titles are sometimes cut off in the middle of a two-byte character
            if exc.start < len(raw) - 1:
                continue
            try:
                fixed = raw[:-1].decode(cs)
            except UnicodeDecodeError:
                continue
        except LookupError:
            continue
        if fixed != title and not CONTROL.search(fixed):
            return fixed, cs
    return title, None


def dominant_charset(encodings, min_share=0.2):
    """The most common non-Western charset, if it has at least min_share."""
    total = sum(encodings.values())
    for name, n in encodings.most_common():
        if name not in WESTERN and n >= min_share * total:
            return name
    return None


def host_charsets(encodings, override=None, corpus=None):
    """Charsets to try on a host's garbled titles, most likely first.

    The host's own dominant non-Western charset, else the whole export's: on
    some hosts most captures were misdetected, so the host alone cannot tell.
    """
    charsets = [override] if override else []
    charsets.append(dominant_charset(encodings) or corpus)
    return [cs for cs in charsets if cs] + ["utf-8"]


# ---------------------------------------------------------------- levels

class Level:
    __slots__ = ("host", "path", "depth", "pages", "captures", "years", "titles",
                 "fallback", "first_any", "first_own", "folded", "grouped", "title", "flag")

    def __init__(self, host, path, depth):
        self.host, self.path, self.depth = host, path, depth
        self.pages = self.captures = self.folded = 0
        self.grouped = False
        self.years = set()
        self.titles = self.fallback = None
        self.first_any = self.first_own = None
        self.title = self.flag = ""


def parent_key(key):
    host, lpath = key
    if lpath == "/":
        return None
    return host, lpath[:lpath.rstrip("/").rfind("/") + 1]


def read_captures(path, args, report):
    levels = {}
    seen = set()
    encodings = defaultdict(Counter)
    read_as = {}  # (host, title) -> charset its first capture was read as
    rows = skipped = 0
    with open(path, newline="", encoding="utf-8", errors="replace") as f:
        reader = csv.DictReader(f)
        cols = {(c or "").strip().lower(): c for c in (reader.fieldnames or [])}
        norm_col = cols.get("url_norm") or cols.get("url")
        if not norm_col:
            sys.exit(f"{path}: no url_norm or url column. Columns: {list(cols)}")
        raw_col = cols.get("url") or norm_col
        year_col, date_col = cols.get("crawl_year"), cols.get("crawl_date")
        title_col, status_col = cols.get("title"), cols.get("status_code")
        wb_col, enc_col = cols.get("wayback_date"), cols.get("content_encoding")
        report["input_has_content_encoding"] = bool(enc_col)
        ignore = re.compile(args.ignore_title, re.I) if args.ignore_title else None

        for row in reader:
            rows += 1
            parsed = split_url(row.get(norm_col), args.path_param)
            if not parsed:
                skipped += 1
                continue
            host, segs, filename, lpath = parsed
            year = year_of(row, year_col, date_col)
            if year is not None and ((args.from_year and year < args.from_year) or
                                     (args.to_year and year > args.to_year)):
                continue
            if enc_col:
                cs = codec_name(row.get(enc_col))
                if cs:
                    encodings[host][cs] += 1
            key = host + "|" + lpath
            new_page = key not in seen
            if new_page:
                seen.add(key)
            ok = not status_col or (row.get(status_col) or "").strip() == "200"
            title = (row.get(title_col) or "").strip() if title_col and ok else ""
            if title and (ERROR_TITLE.search(title) or (ignore and ignore.search(title))):
                title = ""
            if title and enc_col and (host, title) not in read_as:
                read_as[(host, title)] = codec_name(row.get(enc_col))
            section_page = not filename or bool(INDEX_LIKE.match(filename))
            when = (row.get(date_col) or "").strip() if date_col else ""
            stamp = (row.get(wb_col) or "").strip() if wb_col else ""
            capture = (when, stamp, (row.get(raw_col) or "").strip()) if when else None

            for depth in range(min(len(segs), args.depth) + 1):
                p = "/" + "".join(s + "/" for s in segs[:depth])
                lv = levels.get((host, p))
                if lv is None:
                    lv = levels[(host, p)] = Level(host, p, depth)
                lv.captures += 1
                if new_page:
                    lv.pages += 1
                if year is not None:
                    lv.years.add(year)
                if capture:
                    if lv.first_any is None or capture < lv.first_any:
                        lv.first_any = capture
                    if depth == len(segs) and section_page and (
                            lv.first_own is None or capture < lv.first_own):
                        lv.first_own = capture
                if title and depth == len(segs):
                    if section_page:
                        lv.titles = lv.titles or Counter()
                        lv.titles[title] += 1
                    else:
                        lv.fallback = lv.fallback or Counter()
                        lv.fallback[title] += 1
    report.update(input=str(path), rows=rows, skipped_rows=skipped, distinct_paths=len(seen))
    return levels, encodings, read_as


def readable(name):
    return bool(re.fullmatch(r"[a-z0-9][a-z0-9._~-]{0,30}", name)) and not name.isdigit()


def fold(levels, thin_pages, fold_min, list_max=500):
    """Gather long runs of thin sibling folders (and hosts) under one level each.

    Groups of at most list_max keep their members as levels marked grouped;
    bigger groups are merged into the group level. Returns (name rows, report
    entries).
    """
    children = defaultdict(list)
    for key in levels:
        children[parent_key(key)].append(key)
    names, notes = [], []

    def drop(key):
        for child in children.pop(key, []):
            drop(child)
        levels.pop(key, None)

    def visit(parent):
        kids = children.get(parent, [])
        thin = [k for k in kids if levels[k].pages <= thin_pages]
        if len(thin) > fold_min:
            if parent is None:
                node = Level(FOLDED, "/", 0)
                where, what = "hosts", "hosts"
            else:
                host, lpath = parent
                node = Level(host, lpath + FOLDED + "/", levels[parent].depth + 1)
                where, what = host + lpath, "folders"
            ranked = sorted(thin, key=lambda k: (-levels[k].captures, k))
            label = (lambda k: k[0]) if parent is None else (lambda k: k[1].rstrip("/").rsplit("/", 1)[-1])
            examples = [label(k) for k in ranked if readable(label(k))][:3] or [label(ranked[0])]
            for k in thin:
                lv = levels[k]
                node.pages += lv.pages
                node.captures += lv.captures
                node.years |= lv.years
                if lv.first_any and (node.first_any is None or lv.first_any < node.first_any):
                    node.first_any = lv.first_any
            listed = len(thin) <= list_max
            for k in thin:
                lv = levels[k]
                ys = sorted(lv.years)
                names.append([where, label(k), lv.pages, ys[0] if ys else "", ys[-1] if ys else "",
                              "yes" if listed else "no"])
                if listed:
                    lv.grouped = True
                else:
                    drop(k)
            node.folded = len(thin)
            each = "1 page" if thin_pages == 1 else f"1–{thin_pages} pages"
            node.title = f"{len(thin):,} small {what} ({each} each), e.g. {', '.join(examples)}"
            levels[(node.host, node.path)] = node
            notes.append({"under": where, "folded": len(thin), "pages": node.pages,
                          "kept": len(kids) - len(thin), "listed": listed, "examples": examples})
            kids = [k for k in kids if k in levels]
        for k in kids:
            visit(k)

    visit(None)
    return names, notes


def choose_titles(levels, encodings, override, read_as=None, min_levels=5):
    """Fix garbled titles, then pick each level's title, preferring specific ones."""
    by_host = defaultdict(list)
    for lv in levels.values():
        if not lv.folded:
            by_host[lv.host].append(lv)
    charset_notes, sitewide = {}, {}
    read_as = read_as or {}
    total = Counter()
    for counts in encodings.values():
        total.update(counts)
    corpus = dominant_charset(total)

    for host, lvs in by_host.items():
        charsets = host_charsets(encodings.get(host, Counter()), override, corpus)
        cache, fixed, garbled = {}, Counter(), set()
        for lv in lvs:
            for attr in ("titles", "fallback"):
                counter = getattr(lv, attr)
                if not counter:
                    continue
                merged = Counter()
                for t, n in counter.items():
                    if t not in cache:
                        was = read_as.get((host, t))
                        cache[t], cs = fix_title(t, charsets, was)
                        if cs:
                            fixed[f"{was or '?'} -> {cs}"] += 1
                        elif not t.isascii() and (GARBLED.search(t) or (
                                was and was not in WESTERN and was not in charsets)):
                            garbled.add(t)
                    merged[cache[t]] += n
                setattr(lv, attr, merged)
        if fixed or garbled:
            charset_notes[host] = {"fixed": sum(fixed.values()), "charsets": dict(fixed),
                                   "still_garbled": len(garbled),
                                   "examples": sorted(garbled)[:3]}

        spread = Counter()
        for lv in lvs:
            ts = set(lv.titles or ()) | set(lv.fallback or ())
            spread.update(ts)
        common = {t for t, n in spread.items() if n >= min_levels}
        passed = 0
        for lv in lvs:
            # the level's own page first; among equally frequent titles the least widespread
            ranked = [t for c in (lv.titles, lv.fallback) if c
                      for t, _ in sorted(c.items(), key=lambda kv: (-kv[1], spread[kv[0]], kv[0]))]
            # a host's root page is where the site's own name belongs
            lv.title = next((t for t in ranked if t not in common or lv.depth == 0),
                            ranked[0] if ranked else "")
            passed += bool(ranked) and lv.title != ranked[0]
        if common:
            sitewide[host] = {"titles": sorted(common, key=lambda t: -spread[t])[:5],
                              "levels_with_a_more_specific_title": passed}
    return charset_notes, sitewide


def flag_of(lv):
    if SERVICE_HOST.match(lv.host + "."):
        return "service"
    if any(seg in TECHNICAL_SEGMENTS for seg in lv.path.strip("/").split("/")):
        return "technical"
    return ""


def newest(outdir, pattern):
    found = sorted(outdir.glob(pattern))
    return found[-1] if found else None


def run(sw, args):
    outdir = args.outdir
    outdir.mkdir(parents=True, exist_ok=True)
    src = args.input or newest(outdir, "captures_*.csv")
    if not src:
        sys.exit(f"No captures_<date>.csv in {outdir}. Run `swmap export {args.host}` first, "
                 f"or pass --input.")
    report = {"step": "levels", "settings": {k: getattr(args, k) for k in (
        "depth", "from_year", "to_year", "thin_pages", "fold_min", "list_max", "path_param", "ignore_title", "title_charset")}}
    print(f"reading {src}", file=sys.stderr)
    levels, encodings, read_as = read_captures(src, args, report)
    names, fold_notes = fold(levels, args.thin_pages, args.fold_min, args.list_max)
    charset_notes, sitewide = choose_titles(levels, encodings, args.title_charset, read_as)
    for lv in levels.values():
        lv.flag = flag_of(lv)

    out = outdir / f"levels_depth{args.depth}_{args.date}.csv"
    with open(out, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(COLUMNS)
        for key in sorted(levels):
            lv = levels[key]
            ys = sorted(lv.years)
            own, any_ = lv.first_own, lv.first_any
            first = own if own and ys and own[0][:4] == str(ys[0]) else any_
            when, stamp, url = first if first else ("", "", "")
            stamp = stamp or re.sub(r"\D", "", when)[:14]
            w.writerow([lv.host, lv.path, lv.depth, lv.pages, ys[0] if ys else "",
                        ys[-1] if ys else "", ";".join(map(str, ys)), lv.title, when, stamp,
                        url, lv.flag, lv.folded, int(lv.grouped)])
    folded_out = outdir / f"folded_depth{args.depth}_{args.date}.csv"
    with open(folded_out, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["under", "name", "pages", "first_year", "last_year", "in_page"])
        w.writerows(names)

    hosts = {lv.host for lv in levels.values()}
    report.update(levels=len(levels), hosts=len(hosts), folding=fold_notes,
                  title_charsets=charset_notes, sitewide_titles=sitewide,
                  flagged={"service": sorted({lv.host for lv in levels.values()
                                              if lv.flag == "service"}),
                           "technical_levels": sum(lv.flag == "technical"
                                                   for lv in levels.values())},
                  outputs=[out.name, folded_out.name])
    report_out = outdir / f"levels_report_depth{args.depth}_{args.date}.json"
    report_out.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n",
                          encoding="utf-8")

    print(f"{report['rows']} captures, {report['distinct_paths']} distinct paths -> "
          f"{len(levels)} levels on {len(hosts)} hosts", file=sys.stderr)
    for n in fold_notes:
        how = "listed in a collapsed group" if n["listed"] else "merged into one row"
        print(f"  {n['folded']:,} small {'hosts' if n['under'] == 'hosts' else 'folders'} "
              f"under {n['under']}: {how} ({n['kept']} larger "
              f"{'one keeps its' if n['kept'] == 1 else 'ones keep their'} place)", file=sys.stderr)
    for host, n in sorted(charset_notes.items()):
        print(f"  titles on {host}: {n['fixed']} re-decoded {n['charsets']}, "
              f"{n['still_garbled']} still garbled", file=sys.stderr)
    if not report["input_has_content_encoding"]:
        print("  (input has no content_encoding column; garbled titles were only tried as "
              "UTF-8 and --title-charset)", file=sys.stderr)
    print(f"wrote {out}, {folded_out.name}, {report_out.name}", file=sys.stderr)
    return out
