"""A small client for the parts of the SolrWayback API this tool needs.

Everything goes through SolrWayback itself, so the only setting a user needs is
the base URL of their instance (for example http://localhost:8080/solrwayback).
Shared in spirit with solrwayback-screencap's archive.py.
"""

import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

DEFAULT_BASE = "http://localhost:8080/solrwayback"
ENV_VAR = "SOLRWAYBACK_URL"
TRIES = 5


def normalise_host(text):
    """'https://www.Example.com:80/a/' -> 'example.com'."""
    text = text.strip()
    if "://" not in text:
        text = "http://" + text
    host = (urllib.parse.urlsplit(text).hostname or "").lower().rstrip(".")
    if host.startswith("www."):
        host = host[4:]
    if not re.fullmatch(r"[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)*", host):
        raise ValueError(f"not a host name: {text!r}")
    return host


def solr_phrase(text):
    """Quote text as a Solr phrase."""
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


class SolrWayback:
    def __init__(self, base):
        self.base = base.rstrip("/")

    def get(self, path, params=None, timeout=180):
        url = f"{self.base}/services/{path}"
        if params:
            url += "?" + urllib.parse.urlencode(params, doseq=True)
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            return resp.read()

    def get_retrying(self, path, params, label, timeout=1800):
        """get(), retried with a growing pause. The local instance stalls now and then."""
        last = None
        for attempt in range(TRIES):
            try:
                return self.get(path, params, timeout=timeout)
            except (urllib.error.URLError, OSError) as exc:
                last = exc
                wait = 3 * (attempt + 1)
                print(f"  {label}: {type(exc).__name__}, retrying in {wait}s", file=sys.stderr)
                time.sleep(wait)
        raise RuntimeError(f"{label}: failed after {TRIES} tries: {last}")

    def check(self):
        """Fail early, with a helpful message, if the base URL is wrong.

        A base URL without the /solrwayback path is a common slip, so that is
        tried as well before giving up.
        """
        for base in (self.base, self.base + "/solrwayback"):
            try:
                SolrWayback(base).get("frontend/solr/search/results/",
                                      {"query": "id:none", "start": 0}, timeout=30)
            except urllib.error.HTTPError:
                continue
            except (urllib.error.URLError, OSError) as exc:
                sys.exit(f"Could not reach SolrWayback at {self.base} ({exc}).\n"
                         f"Is it running? Set the address with --solrwayback or ${ENV_VAR}.")
            if base != self.base:
                print(f"Using {base} (added /solrwayback to the base URL)", file=sys.stderr)
                self.base = base
            return
        sys.exit(f"{self.base} answered, but not like SolrWayback.\n"
                 f"The base URL usually ends in /solrwayback, "
                 f"for example {DEFAULT_BASE}.")

    def num_found(self, query):
        body = self.get_retrying("frontend/solr/search/results/",
                                 {"query": query, "start": 0, "grouping": "false"},
                                 "count", timeout=300)
        return int(json.loads(body)["response"]["numFound"])

    def year_counts(self, query):
        """crawl_year -> hits, from the facet service (same filters as search)."""
        body = json.loads(self.get_retrying("frontend/solr/search/facets/", {"query": query},
                                            "facets", timeout=300))
        f = body["facet_counts"]["facet_fields"]["crawl_year"]
        return {int(f[i]): int(f[i + 1]) for i in range(0, len(f), 2) if int(f[i + 1])}

    def export_csv(self, query, fields, label):
        return self.get_retrying("export/csv", {"query": query, "fields": ",".join(fields)}, label)

    def playback_prefix(self):
        return f"{self.base}/services/web/"
