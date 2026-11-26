"""Export every archived HTML capture of a host and its subdomains as one CSV.

SolrWayback's CSV export can stop early and still answer HTTP 200, so the
export is split into chunks: one per crawl year, and per month (or day) when a
year holds more than --chunk-limit captures. Every chunk must end on a complete
row and hold exactly as many rows as Solr counts for the same query, otherwise
it is exported again. The combined file is written only when the chunks add up
to the count for the whole host.

Chunks are kept in <outdir>/exports/ and reused by later runs if they are still
complete (--force exports them again). manifest_export.json records every
query, row count and file checksum.
"""

import csv
import hashlib
import io
import json
import re
import sys
import time
from datetime import date, datetime, timedelta, timezone

from . import __version__
from .archive import solr_phrase

csv.field_size_limit(sys.maxsize)

FIELDS = ["url", "url_norm", "host", "crawl_year", "crawl_date", "wayback_date",
          "status_code", "title", "content_encoding"]
TRIES = 5


class ExportError(RuntimeError):
    pass


def add_arguments(ap):
    ap.add_argument("--no-subdomains", action="store_true",
                    help="only the host itself (and www.HOST), not *.HOST")
    ap.add_argument("--chunk-limit", type=int, default=150_000, metavar="N",
                    help="split a year by month, and a month by day, above N captures "
                         "(default %(default)s)")
    ap.add_argument("--force", action="store_true", help="export chunks already on disk again")
    ap.add_argument("--from-year", type=int, help="ignore captures before this year")
    ap.add_argument("--to-year", type=int, help="ignore captures after this year")


def scope_query(host, subdomains=True, from_year=None, to_year=None):
    """Every HTML capture of host, within the years if given. host:*.X also covers www.X."""
    other = f"host:*.{host}" if subdomains else f"host:{solr_phrase('www.' + host)}"
    query = f"(host:{solr_phrase(host)} OR {other}) AND content_type_norm:html"
    if from_year or to_year:
        query += f" AND crawl_year:[{from_year or '*'} TO {to_year or '*'}]"
    return query


def date_clause(start, end):
    return f"crawl_date:[{start.isoformat()}T00:00:00Z TO {end.isoformat()}T00:00:00Z}}"


def months(year):
    for m in range(1, 13):
        end = date(year + 1, 1, 1) if m == 12 else date(year, m + 1, 1)
        yield f"{year}-{m:02d}", date(year, m, 1), end


def days(start, end):
    d = start
    while d < end:
        yield d.isoformat(), d, d + timedelta(days=1)
        d += timedelta(days=1)


def plan_chunks(sw, scope, limit):
    """[(name, query, expected rows)], split until every chunk is at most limit.

    crawl_year stays in the month and day queries so the chunks partition
    exactly by year as well.
    """
    chunks = []
    for year, n in sorted(sw.year_counts(scope).items()):
        yq = f"{scope} AND crawl_year:{year}"
        if n <= limit:
            chunks.append((str(year), yq, sw.num_found(yq)))
            continue
        for name, start, end in months(year):
            mq = f"{yq} AND {date_clause(start, end)}"
            mn = sw.num_found(mq)
            if mn <= limit:
                if mn:
                    chunks.append((name, mq, mn))
                continue
            for dname, dstart, dend in days(start, end):
                dq = f"{yq} AND {date_clause(dstart, dend)}"
                dn = sw.num_found(dq)
                if dn > limit:
                    print(f"  {dname} holds {dn} captures, more than --chunk-limit; "
                          f"exporting it whole", file=sys.stderr)
                if dn:
                    chunks.append((dname, dq, dn))
    return chunks


def count_rows(text):
    """Rows in an export body, or ExportError if it looks truncated."""
    if not text.strip():
        return 0
    if not text.endswith("\n"):
        raise ExportError("body does not end on a row boundary (truncated)")
    reader = csv.reader(io.StringIO(text))
    header = next(reader)
    if header != FIELDS:
        raise ExportError(f"unexpected header {header}")
    n, last = 0, None
    for last in reader:
        n += 1
    if last is not None and len(last) != len(FIELDS):
        raise ExportError("final row is incomplete (truncated)")
    return n


def existing_chunk(exports, name):
    pat = re.compile(re.escape(name) + r"_\d{4}-\d{2}-\d{2}\.csv")
    found = sorted(p for p in exports.iterdir() if pat.fullmatch(p.name))
    return found[-1] if found else None


def export_chunk(sw, exports, name, query, expect, force, stamp):
    old = existing_chunk(exports, name)
    if old is not None and not force:
        try:
            n = count_rows(old.read_text(encoding="utf-8"))
        except ExportError:
            n = -1
        if n == expect:
            print(f"{name:<10} {n:>9} rows (on disk: {old.name})", file=sys.stderr)
            return old, n
        print(f"{name:<10} on disk has {n} rows, Solr counts {expect}: exporting again",
              file=sys.stderr)
    path = exports / f"{name}_{stamp}.csv"
    for attempt in range(TRIES):
        t0 = time.time()
        text = sw.export_csv(query, FIELDS, name).decode("utf-8", "replace")
        try:
            n = count_rows(text)
            if n != expect:
                raise ExportError(f"got {n} rows, Solr counts {expect}")
        except ExportError as exc:
            print(f"  {name}: {exc}; exporting again ({attempt + 1}/{TRIES})", file=sys.stderr)
            time.sleep(3 * (attempt + 1))
            continue
        path.write_text(text, encoding="utf-8")
        print(f"{name:<10} {n:>9} rows  {time.time() - t0:.0f}s", file=sys.stderr)
        return path, n
    raise ExportError(f"{name}: the export never came back complete")


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def run(sw, args):
    stamp = args.date
    outdir = args.outdir
    exports = outdir / "exports"
    exports.mkdir(parents=True, exist_ok=True)
    scope = scope_query(args.host, subdomains=not args.no_subdomains,
                        from_year=args.from_year, to_year=args.to_year)

    total_expect = sw.num_found(scope)
    print(f"{total_expect} captures match {scope}", file=sys.stderr)
    if not total_expect:
        sys.exit(f"Nothing archived for {args.host}. Try the query above in the SolrWayback "
                 f"search box.")

    done = []
    for name, query, expect in plan_chunks(sw, scope, args.chunk_limit):
        path, n = export_chunk(sw, exports, name, query, expect, args.force, stamp)
        done.append({"chunk": name, "query": query, "rows": n, "file": path})

    total = sum(c["rows"] for c in done)
    out = outdir / f"captures_{stamp}.csv"
    if total != total_expect:
        sys.exit(f"The chunks hold {total} rows but Solr counts {total_expect} for the whole "
                 f"host. Not writing {out.name}. Run the export again.")

    with open(out, "w", encoding="utf-8", newline="") as f:
        f.write(",".join(FIELDS) + "\n")
        for c in done:
            with open(c["file"], encoding="utf-8") as chunk:
                chunk.readline()
                for line in chunk:
                    f.write(line)
    print(f"wrote {out} ({total} rows)", file=sys.stderr)

    manifest = {
        "step": "export",
        "tool": f"swmap {__version__}",
        "run_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "host": args.host,
        "solrwayback": sw.base,
        "endpoint": sw.base + "/services/export/csv",
        "scope": scope,
        "fields": FIELDS,
        "num_found_scope": total_expect,
        "rows_exported": total,
        "output": out.name,
        "chunks": [dict(c, file=str(c["file"].relative_to(outdir))) for c in done],
        "files": {str(p.relative_to(outdir)): {"sha256": sha256(p), "bytes": p.stat().st_size}
                  for p in [out] + [c["file"] for c in done]},
    }
    (outdir / "manifest_export.json").write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"wrote {outdir / 'manifest_export.json'}", file=sys.stderr)
    return out
