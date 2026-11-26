from collections import Counter
from types import SimpleNamespace

import pytest

from swmap.archive import normalise_host
from swmap.export import FIELDS, ExportError, count_rows, months, scope_query
from swmap.levels import (FOLDED, Level, choose_titles, fix_title, flag_of, fold,
                          host_charsets, parent_key, split_url)


def test_normalise_host():
    assert normalise_host("https://www.Example.com:80/a/") == "example.com"
    assert normalise_host("jr.naver.com") == "jr.naver.com"
    with pytest.raises(ValueError):
        normalise_host("not a host")


def test_scope_query():
    assert scope_query("dr.dk") == '(host:"dr.dk" OR host:*.dr.dk) AND content_type_norm:html'
    assert 'host:"www.dr.dk"' in scope_query("dr.dk", subdomains=False)
    assert scope_query("dr.dk", from_year=1995, to_year=2005).endswith(
        " AND crawl_year:[1995 TO 2005]")
    assert scope_query("dr.dk", to_year=2005).endswith(" AND crawl_year:[* TO 2005]")


def test_months_cover_the_year():
    ms = list(months(2004))
    assert ms[0][1].isoformat() == "2004-01-01" and ms[-1][2].isoformat() == "2005-01-01"


def test_count_rows_rejects_truncation():
    head = ",".join(FIELDS) + "\n"
    row = ",".join(["x"] * len(FIELDS)) + "\n"
    assert count_rows(head + row * 3) == 3
    with pytest.raises(ExportError):
        count_rows(head + row + "x,y")          # no final newline
    with pytest.raises(ExportError):
        count_rows(head + row + "x,y\n")        # short final row


def test_split_url():
    assert split_url("http://www.dr.dk/p3/strax/index.htm") == ("dr.dk", ["p3", "strax"], "index.htm", "/p3/strax/index.htm")
    assert split_url("http://x.com/a;jsessionid=1/b//c")[1] == ["a", "b", "c"]
    assert split_url("http://x.com/krdic_jr?query=x")[1] == ["krdic_jr"]  # endpoint as folder
    t = split_url("http://dr.dk/templates/x.aspx?nroriginalurl=/sporten/fodbold/", "nroriginalurl")
    assert t[1] == ["sporten", "fodbold"]


def test_parent_key():
    assert parent_key(("h", "/a/b/")) == ("h", "/a/")
    assert parent_key(("h", "/a/")) == ("h", "/")
    assert parent_key(("h", "/")) is None


def test_fix_title():
    korean = "창의력 스쿨"  # 창의력 스쿨
    garbled = korean.encode("cp949").decode("latin-1")
    assert fix_title(garbled, ["cp949", "utf-8"]) == (korean, "cp949")
    # cp1252 extras such as Ž (Ž) are mapped back too
    garbled2 = "쥬니어".encode("cp949").decode("cp1252", "replace")
    assert fix_title(garbled2, ["cp949"])[1] in ("cp949", None)
    assert fix_title("Ã¦bler", ["utf-8"]) == ("æbler", "utf-8")
    # Danish with doubled letters is left alone: not valid UTF-8, no Korean host charset
    assert fix_title("Bææltedyrene", ["utf-8"]) == ("Bææltedyrene", None)


def test_fix_title_uses_the_charset_the_title_was_read_as():
    korean = "\uc96c\ub2c8\uc5b4\ub124\uc774\ubc84"  # 쥬니어네이버
    garbled = korean.encode("cp949").decode("iso8859-15")  # 'ÁêŽÏŸî³×ÀÌ¹ö'
    assert fix_title(garbled, ["cp949"], "iso8859-15") == (korean, "cp949")
    assert fix_title(garbled, ["cp949"])[0] != korean      # read back as cp1252: wrong


def test_fix_title_undoes_other_misdetected_charsets():
    title = "NHN \uc8fc\uc2dd\ud68c\uc0ac"  # NHN 주식회사
    misread = title.encode("cp949").decode("cp855")
    assert fix_title(misread, ["cp949", "utf-8"], "cp855") == (title, "cp949")
    assert fix_title(title, ["cp949", "utf-8"], "cp949") == (title, None)  # read right
    # page read right, title garbled anyway
    garbled = title.encode("cp949").decode("latin-1")
    assert fix_title(garbled, ["cp949", "utf-8"], "cp949") == (title, "cp949")
    # a Western site: Cyrillic titles are left alone unless they are UTF-8
    assert fix_title("\u0414\u0430", ["utf-8"], "koi8_r") == ("\u0414\u0430", None)


def test_fix_title_tolerates_a_cut_off_last_character():
    korean = "\uc720\uc544\ud559\uc2b5"  # 유아학습
    cut = korean.encode("cp949")[:-1].decode("latin-1")
    assert fix_title(cut, ["cp949"]) == (korean[:-1], "cp949")


def test_host_charsets():
    assert host_charsets(Counter({"cp949": 349, "cp1252": 154})) == ["cp949", "utf-8"]
    assert host_charsets(Counter({"cp1252": 900, "koi8_r": 8})) == ["utf-8"]
    # host misdetected as Western throughout: fall back to the export's charset
    assert host_charsets(Counter({"cp1252": 900}), corpus="cp949") == ["cp949", "utf-8"]


def make(levels, host, path, pages, titles=None):
    lv = Level(host, path, path.count("/") - 1)
    lv.pages = lv.captures = pages
    lv.years = {2001}
    lv.titles = Counter(titles or {})
    levels[(host, path)] = lv
    return lv


def club_site():
    levels = {}
    make(levels, "club.x", "/", 1000)
    for i in range(60):
        make(levels, "club.x", f"/c{i}/", 1)
    make(levels, "club.x", "/c0/sub/", 1)
    make(levels, "club.x", "/main/", 40)
    return levels


def test_small_group_is_listed():
    levels = club_site()
    names, notes = fold(levels, thin_pages=2, fold_min=50, list_max=500)
    node = levels[("club.x", f"/{FOLDED}/")]
    assert node.folded == 60 and node.pages == 60
    assert levels[("club.x", "/c5/")].grouped and levels[("club.x", "/c0/sub/")]
    assert not levels[("club.x", "/main/")].grouped
    assert notes[0]["listed"] and notes[0]["kept"] == 1 and len(names) == 60


def test_big_group_is_merged():
    levels = club_site()
    names, notes = fold(levels, thin_pages=2, fold_min=50, list_max=59)
    assert ("club.x", "/main/") in levels
    assert ("club.x", "/c0/sub/") not in levels and ("club.x", "/c5/") not in levels
    assert levels[("club.x", f"/{FOLDED}/")].folded == 60
    assert not notes[0]["listed"] and {n[5] for n in names} == {"no"}


def test_fold_leaves_few_thin_folders():
    levels = {}
    make(levels, "dr.dk", "/", 100)
    for i in range(10):
        make(levels, "dr.dk", f"/s{i}/", 1)
    fold(levels, thin_pages=2, fold_min=50)
    assert len(levels) == 11


def test_specific_titles_beat_sitewide_ones():
    levels = {}
    make(levels, "h", "/", 50, {"Site": 5})
    for i in range(12):
        make(levels, "h", f"/s{i}/", 2, {"Site": 1})
    make(levels, "h", "/own/", 2, {"Site": 3, "Own section": 1})
    make(levels, "h", "/none/", 2)
    choose_titles(levels, {}, None)
    assert levels[("h", "/")].title == "Site"
    levels[("h", "/")].titles["Shop banner"] = 1          # rarer title on the root page
    choose_titles(levels, {}, None)
    assert levels[("h", "/")].title == "Site"                # the root keeps the site's name
    assert levels[("h", "/own/")].title == "Own section"    # specific title wins
    assert levels[("h", "/s9/")].title == "Site"             # site-wide, but nothing better
    assert levels[("h", "/none/")].title == ""


def test_flags():
    assert flag_of(Level("static.naver.com", "/", 0)) == "service"
    assert flag_of(Level("esc2001.dr.dk", "/", 0)) == ""
    assert flag_of(Level("dr.dk", "/images/x/", 2)) == "technical"
    assert flag_of(Level("dr.dk", "/cgi-bin/", 1)) == ""   # often content on old sites
