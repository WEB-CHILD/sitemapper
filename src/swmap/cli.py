"""swmap: a one-page overview of every archived section of a website, from a local SolrWayback."""

import argparse
import os
import pathlib
import re
import sys
from datetime import date

from . import export, levels, page
from .archive import DEFAULT_BASE, ENV_VAR, SolrWayback, normalise_host

STEPS = {
    "export": (export, "export every HTML capture of the host (the only step that needs SolrWayback)"),
    "levels": (levels, "reduce the captures to host and folder levels"),
    "page": (page, "build the sitemap page"),
}


def common(ap):
    ap.add_argument("host", help="host name, e.g. example.com (subdomains are included)")
    ap.add_argument("--solrwayback", metavar="URL",
                    help=f"SolrWayback base URL (default: ${ENV_VAR} or {DEFAULT_BASE})")
    ap.add_argument("-o", "--outdir", type=pathlib.Path,
                    help="where exports and outputs go (default: ./sitemap-HOST)")
    ap.add_argument("--date", default=date.today().isoformat(),
                    help="date stamp for files written by this run (default: today)")


def main(argv=None):
    ap = argparse.ArgumentParser(prog="swmap", description=__doc__)
    sub = ap.add_subparsers(dest="command", required=True, metavar="COMMAND")
    run_all = sub.add_parser("run", help="export, levels and page in one go",
                             description="Run export, levels and page in order.",
                             conflict_handler="resolve")
    common(run_all)
    for name, (module, summary) in STEPS.items():
        step = sub.add_parser(name, help=summary, description=module.__doc__,
                              formatter_class=argparse.RawDescriptionHelpFormatter)
        common(step)
        module.add_arguments(step)
        module.add_arguments(run_all)

    args = ap.parse_args(argv)
    try:
        args.host = normalise_host(args.host)
    except ValueError as exc:
        sys.exit(str(exc))
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", args.date):
        sys.exit("--date must be YYYY-MM-DD")
    args.outdir = args.outdir or pathlib.Path(f"sitemap-{args.host}")
    sw = SolrWayback(args.solrwayback or os.environ.get(ENV_VAR) or DEFAULT_BASE)
    if args.command in ("export", "run"):
        sw.check()
    if args.command == "run":
        export.run(sw, args)
        args.input = None
        args.levels = levels.run(sw, args)
        out = page.run(sw, args)
        print(f"Open {out}", file=sys.stderr)
    else:
        STEPS[args.command][0].run(sw, args)


if __name__ == "__main__":
    main()
