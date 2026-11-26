# solrwayback-sitemap

A one-page overview of every archived section of a website, built from a local
[SolrWayback](https://github.com/netarchivesuite/solrwayback).

Give it a host name. It exports every archived HTML capture of that host and its
subdomains, reduces millions of captures to a short list of levels (hosts,
sections and subsections) and builds one self-contained HTML page: a tree with a
column per year, page counts, and a link to each level's first capture in your
SolrWayback and in the Wayback Machine.

## Requirements

- Python 3.9 or newer. Only the standard library is used (openpyxl for an
  `.xlsx` research table).
- A running SolrWayback (4.x or newer), with your WARC/ARC files indexed. Only
  `swmap export` needs it.

## Install

```sh
python3 -m venv .venv
.venv/bin/pip install -e .
```

## Pointing it at your SolrWayback

The default is `http://localhost:8080/solrwayback`. Pass `--solrwayback URL` or
set it once in your shell:

```sh
export SOLRWAYBACK_URL=http://localhost:8090/solrwayback
```

## Usage

All in one go:

```sh
swmap run example.com --from-year 1996 --to-year 2005
open sitemap-example.com/sitemap_depth2_<date>.html
```

Or step by step. Only `export` talks to SolrWayback, so `levels` and `page` can be
rerun offline with other settings:

```sh
swmap export example.com                  # -> captures_<date>.csv
swmap levels example.com --from-year 1996 --to-year 2005
swmap page example.com                    # -> sitemap_depth2_<date>.html
```

Use `-o DIR` to choose where the files go and `swmap COMMAND --help` for every
option. `swmap levels` can also read a SolrWayback CSV export made some other way
(`--input FILE`). It needs a `url_norm` or `url` column, and uses `crawl_year`,
`crawl_date`, `wayback_date`, `status_code`, `title` and `content_encoding` when
they are present.

## The export

The query is `(host:"example.com" OR host:*.example.com) AND content_type_norm:html`
(`--no-subdomains` keeps only the host and `www.`). Only HTML pages are exported.
With `--from-year`/`--to-year` (both inclusive) the query also gets
`AND crawl_year:[FROM TO TO]`, so other years are never exported.

SolrWayback's CSV export can stop early and still answer HTTP 200, so the export
is split into chunks: one per crawl year, and per month or day when a year holds
more than `--chunk-limit` captures (default 150,000). Every chunk must end on a
complete row and hold as many rows as Solr counts for the same query, or it is
exported again. The combined file is written only when the chunks add up to the
count for the whole host. A rerun reuses complete chunks; `--force` exports them
again. `manifest_export.json` records the queries, row counts and checksums.

## How captures become levels

**pages** counts distinct *paths* at or below a level. Repeat captures and
query-string variants (`?id=…`, `;jsessionid=…`) count once, so the numbers
describe the site's structure, not crawl volume. An extensionless last segment
(`/search`, `/servlet/dict`) counts as a folder.

Site quirks are handled by rules based on the shape of the data, not by settings
per site:

- **Grouping small folders.** When a folder has more than 50 subfolders holding
  at most 2 pages each, those small subfolders are gathered in one group row,
  "52 small folders (1–2 pages each), e.g. …", which the page shows collapsed.
  Open it to see every folder in it, with its own years, title and archive link.
  Larger subfolders keep their place. Sites that give every user, club or ID its
  own folder produce groups of tens of thousands, so a group of more than 500 is
  one row only. Every small folder is listed in `folded_depth<N>_<date>.csv`
  (column `in_page`). The same applies to hosts. Change the rule with
  `--thin-pages`, `--fold-min` and `--list-max`.
- **Titles.** A level's title is the most common title of its own page (`/x/` or
  `/x/index.htm`), otherwise of the pages directly in it. A title that turns up on
  five or more levels of a host (the site's name, a section banner) loses to a
  title specific to the level. Titles of non-200 captures and English error pages
  are ignored. For error pages in other languages, pass
  `--ignore-title 'ikke fundet|fejlside'`.
- **Garbled titles.** When SolrWayback misdetected a page's charset, a title like
  `창의력 스쿨` is stored as `Ã¢ÀÇ·Â ½ºÄð` (or, read as Cyrillic, `┴ой─╚И╗у`). On a
  site whose captures are mostly in one non-Western charset (the host's, else the
  whole export's), titles read with another charset are turned back into bytes
  with the charset they were read with and decoded again. Elsewhere only UTF-8
  read as Latin-1 (`Ã¦` for `æ`) is repaired. A title is changed only if it
  decodes cleanly. For exports without `content_encoding`, use
  `--title-charset NAME`.
- **Flags.** Asset, mail and test hosts (`static.`, `img.`, `mail.`…) are flagged
  `service`, and folders such as `css`, `js` and `images` are flagged
  `technical`, by name only. Flagged rows are greyed out but shown; tick "Hide
  service / technical" on the page to hide them. `cgi-bin` is not flagged: on
  1990s sites it often served real content (dr.dk's teletext pages, for one).
- **Real paths in a query parameter.** Some CMSs serve every page from one
  template, with the page's real location in a parameter
  (`/templates/x.aspx?nroriginalurl=/sport/`). `--path-param nroriginalurl` files
  those pages under their real path.

Everything these rules did is printed and written to
`levels_report_depth<N>_<date>.json`.

## Labels from a research table

`swmap page example.com --table sites.csv` labels the levels a table names. The
table needs a column of archive paths (`Archive path` or `path`, e.g.
`example.com/kids/`) and one of labels (`Audience` or `label`, any values).
`Year` and `Site` (or `name`) are used when present. Each label gets a colour and
a short tag (its initials: "Young children" becomes YC), and the page gets an
"Only the research sites" filter. An `.xlsx` table needs
`pip install -e '.[xlsx]'`.

## Output

| File | Contents |
|---|---|
| `exports/<chunk>_<date>.csv` | The raw export chunks. |
| `captures_<date>.csv` | Every capture, one header. |
| `manifest_export.json` | Queries, counts and checksums of the export. |
| `levels_depth<N>_<date>.csv` | One row per level: `host, path, depth, pages, first_year, last_year, years, title, first_crawl_date, first_timestamp, first_url, flag, folded, grouped`. `folded` is the size of a group row, `grouped` marks the folders in a group. |
| `folded_depth<N>_<date>.csv` | Every small folder or host in a group, and whether the page lists it. |
| `levels_report_depth<N>_<date>.json` | What the rules did. |
| `sitemap_depth<N>_<date>.html` | The page. Self-contained; open it from disk. |

The page links to the SolrWayback the export came from (recorded in
`manifest_export.json`), unless you pass `--solrwayback`. A playback link for a level is
`<solrwayback>/services/web/<first_timestamp>/<first_url>`.

## Licence

MIT, see [LICENSE](LICENSE).

## Development

```sh
.venv/bin/pip install -e '.[dev]'
.venv/bin/pytest
```
