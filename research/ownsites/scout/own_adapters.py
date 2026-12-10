"""Small readers for companies' own careers sites that have no JobPosting data.

data/own_sites.csv names one of these readers (column "adapter") for a careers page. There are
two kinds:

* JSON job lists: the careers page loads its ads from the site's own address (Sky Express,
  Optima bank, AB Vassilopoulos, Praktiker, Lidl, IBM) or keeps them in the page (Sklavenitis);
* "one page, many ads": every ad sits on the careers page as a title plus a hidden text block
  (accordions). SECTIONS describes where each title starts; an ad runs to the next title.

Each reader gets the polite `website._Site` (robots.txt, 1 s between requests, time budget) and
returns jobs in the usual format (sources.job). Ads without a page of their own link to the careers
page with "#job-..." at the end, so every ad keeps its own key.
"""
import json
import re
from datetime import date, datetime
from urllib.parse import quote, urljoin

from .sources import clean, job

MAX_PAGES = 12  # pages of a paged JSON list, per run


def _slug(text):
    text = re.sub(r"[^\w]+", "-", clean(text).lower()).strip("-")
    return text[:60] or "ad"


def _anchor(page_url, ident):
    return f"{page_url.split('#')[0]}#job-{_slug(str(ident))}"


def _closed(until, today):
    until = str(until or "")[:10]
    return bool(re.match(r"\d{4}-\d{2}-\d{2}$", until)) and until < today


# ------------------------------------------------------------------ JSON job lists
def sky_express(site, url, rule, company, today, notes):
    data = site.get_json("https://cms4.skyexpress.gr/api/careers?pagination[pageSize]=100") or {}
    out = []
    for item in data.get("data") or []:
        a = item.get("attributes") or {}
        out.append(job(company, a.get("title"), company, _anchor(url, item.get("id")),
                       location=rule["place"] or "Greece", posted=str(a.get("publishedAt") or "")[:10],
                       job_id=item.get("id")))
    return out


def optima(site, url, rule, company, today, notes):
    out, seen = [], set()
    for page in range(1, MAX_PAGES + 1):
        data = site.get_json("https://www.optimabank.gr/umbraco/api/optimaapi/getjobslist"
                             f"?currentpageid=2921&culture=el-GR&cpage={page}") or {}
        items = (data.get("results") or {}).get("data") or []
        new = [i for i in items if i.get("id") not in seen]
        if not new:
            break
        for i in new:
            seen.add(i.get("id"))
            out.append(job(company, i.get("title"), company, urljoin(url, i.get("url") or "") if i.get("url")
                           else _anchor(url, i.get("id")), location=i.get("locationName") or rule["place"],
                           description=i.get("text") or "", job_id=i.get("id")))
    return out


_SOURCE_DATA = re.compile(r"sourceData\s*=\s*JSON\.parse\(\s*(['\"`])(.*?)(?<!\\)\1\s*\)", re.S)
_SOURCE_LITERAL = re.compile(r"sourceData\s*=\s*(\[.*?\])\s*;", re.S)
_JS_ESCAPE = re.compile(r"\\(u[0-9a-fA-F]{4}|x[0-9a-fA-F]{2}|.)", re.S)
_JS_CHARS = {"n": "\n", "t": "\t", "r": "\r", "b": "\b", "f": "\f", "v": "\v", "0": "\0"}


def _js_string(raw):
    """The text of a JavaScript string literal (without its quotes)."""
    def one(m):
        code = m.group(1)
        if code[0] in "ux" and len(code) > 1:
            return chr(int(code[1:], 16))
        return _JS_CHARS.get(code, code)
    return _JS_ESCAPE.sub(one, raw)


def page_list(page):
    """Sklavenitis keeps its ads in the careers page: var sourceData = JSON.parse('...')."""
    m = _SOURCE_DATA.search(page or "")
    if m:
        return json.loads(_js_string(m.group(2)))
    m = _SOURCE_LITERAL.search(page or "")
    return json.loads(m.group(1)) if m else []


def sklavenitis(site, url, rule, company, today, notes):
    page = site.get(url)
    out = []
    for i in page_list(page):
        title = i.get("title") or (i.get("job_title") or {}).get("title")
        area = i.get("perioxi") or {}
        place = ", ".join(x for x in (area.get("title"), (area.get("regional_unit") or {}).get("title")) if x)
        link = f"https://jobs.sklavenitis.gr/aitisiproslipsis/{i['job_code']}" if i.get("job_code") \
            else _anchor(url, i.get("job_id"))
        out.append(job(company, title, company, link, location=place or rule["place"],
                       description=i.get("description") or (i.get("job_title") or {}).get("description") or "",
                       posted=str(i.get("open_date") or "")[:10], job_id=i.get("job_code") or i.get("job_id"),
                       arrangement=i.get("work_status") or ""))
    return out


AB_LINK = "https://careers.ab.gr/efkairies-karieras/{id}/{slug}"


def ab(site, url, rule, company, today, notes):
    out, seen = [], set()
    for page in range(1, MAX_PAGES + 1):
        data = site.get_json(f"https://careers.ab.gr/api/vacancy/?sort=created&sortDir=DESC&pageNumber={page}") or {}
        items = [v for v in data.get("vacancies") or [] if v.get("id") not in seen]
        if not items:
            break
        for v in items:
            seen.add(v.get("id"))
            if v.get("internal_vacancy"):
                continue
            out.append(job(company, v.get("title"), company, AB_LINK.format(id=v.get("id"), slug=v.get("slug") or ""),
                           location=(v.get("city") or "").title() or rule["place"],
                           posted=str(v.get("created") or "")[:10], job_id=v.get("external_id") or v.get("id")))
        if page >= int((data.get("meta") or {}).get("totalPageCount") or 1):
            break
    return out


def praktiker(site, url, rule, company, today, notes):
    data = site.get_json("https://careers.praktiker.gr/api/sinapsi/jobs", {"request": {"FilterByCity": ""}},
                         {"Origin": "https://careers.praktiker.gr", "Referer": "https://careers.praktiker.gr/"}) or {}
    out = []
    for a in (data.get("d") or {}).get("JobAnnounces") or []:
        if a.get("AcceptsApplicants") is False:
            continue
        ms = re.search(r"\d{10,}", str(a.get("PublishDate") or ""))
        out.append(job(company, a.get("Function"), company, _anchor(url, a.get("Id")),
                       location=a.get("City") or a.get("WorkingPoint") or rule["place"],
                       description=a.get("AnnounceText") or "", posted=int(ms.group()) if ms else "",
                       job_id=a.get("Id"), arrangement=a.get("ContractType") or ""))
    return out


def lidl(site, url, rule, company, today, notes):
    out, seen = [], set()
    for page in range(1, MAX_PAGES + 1):
        query = json.dumps({"page": page, "resultsPerPage": 10, "sortField": "", "sortOrder": "asc"},
                           separators=(",", ":"))
        data = site.get_json(f"https://team.lidl.gr/api/v1/search?general={quote(query)}") or {}
        items = [j for j in data.get("jobs") or [] if j.get("jobDetailUrl") not in seen]
        if not items:
            break
        for j in items:
            seen.add(j.get("jobDetailUrl"))
            if _closed(j.get("onlineUntil"), today):
                continue
            loc = j.get("location") or {}
            out.append(job(company, j.get("title"), company, j.get("jobDetailUrl") or _anchor(url, j.get("postingId")),
                           location=loc.get("city") or loc.get("name") or rule["place"],
                           description=" ".join(str(j.get(k) or "") for k in ("descHeader", "descResponsibilities")),
                           posted=str(j.get("onlineFrom") or "")[:10], salary=j.get("salaryValue") or "",
                           job_id=j.get("postingId"), arrangement=j.get("contractType") or ""))
        meta = data.get("meta") or {}
        if page * int(meta.get("resultsPerPage") or 10) >= int(meta.get("totalCount") or 0):
            break
    return out


IBM_QUERY = {"appId": "careers", "scopes": ["careers2"], "query": {"bool": {"must": []}},
             "post_filter": {"term": {"field_keyword_05": "Greece"}}, "size": 50, "from": 0,
             "sort": [{"_score": "desc"}, {"pageviews": "desc"}], "lang": "zz", "localLang": "zz",
             "sm": {"query": "", "lang": "zz"},
             "_source": ["_id", "title", "url", "description", "language", "entitled", "field_keyword_17",
                         "field_keyword_08", "field_keyword_18", "field_keyword_19"]}


def ibm(site, url, rule, company, today, notes):
    data = site.get_json("https://www-api.ibm.com/search/api/v2", IBM_QUERY,
                         {"Origin": "https://www.ibm.com", "Referer": "https://www.ibm.com/"}) or {}
    out = []
    for hit in (data.get("hits") or {}).get("hits") or []:
        s = hit.get("_source") or {}
        kind = str(s.get("field_keyword_17") or "")
        out.append(job(company, s.get("title"), company, s.get("url"), location=s.get("field_keyword_19") or "Greece",
                       remote=True if kind.lower() == "remote" else None, description=s.get("description") or "",
                       job_id=s.get("url"), arrangement=kind))
    return out


# ------------------------------------------------------------------ one page, many ads
# start: a title's start; group 1 is the title (HTML is fine). An ad runs to the next start, or to
# `end`. area: only read the page from this point. skip: titles that are not ads. need: an ad is
# kept only when its text matches (e.g. a place in Greece). until: the closing date in the text.
SECTIONS = {
    "generali": {"start": r"<h3[^>]*faq-acc-title[^>]*>(.*?)</h3>", "place_in_text": r"Location:\s*([^\n<]{3,60})"},
    "interlife": {"start": r"class=[\"']accordionHeader[\"'][^>]*>(.*?)</div>", "drop": r"\(\s*Κωδ[^)]*\)"},
    "seanergy": {"start": r"<p[^>]*class=[\"']tag[\"'][^>]*>(.*?)</p>", "end": r"/{6,}"},
    "starbulk": {"start": r"Position:\s*</span>\s*<span[^>]*>(.*?)</span>"},
    "pct": {"start": r"<a[^>]*uk-accordion-title[^>]*>(.*?)</a>",
            "skip": r"^(?:address|direction|directions|operating hours|contact)\b"},
    "sarmed": {"start": r"vc_toggle_title[^>]*>\s*<h4[^>]*>(.*?)</h4>", "drop": r"^\s*\d{1,2}/\d{4}\s*\|\s*"},
    "elta": {"start": r"<p[^>]*>\s*<strong>\s*([^<]{4,120}?)\s*</strong>\s*</p>", "area": r"cdescr",
             "until": r"έως\s*(\d{1,2})\.(\d{1,2})\.(\d{4})"},
    "louis": {"start": r"<button[^>]*accordion-head[^>]*>(.*?)</button>",
              "need": r"Greece|Ελλάδα|Crete|Κρήτη|Corfu|Κέρκυρα|Rhodes|Ρόδο|Zante|Zakynthos|Ζάκυνθο|Athens|Αθήνα"
                      r"|Kos\b|Κω\b|Mykonos|Μύκονο|Santorini|Σαντορίνη|Halkidiki|Χαλκιδική|Chania|Χανιά|Heraklion|Ηράκλειο",
              "until": r"(?:deadline|by|until|έως|μέχρι)[^0-9]{0,40}(\d{1,2})[./](\d{1,2})[./](\d{4})"},
}
MAX_SECTION = 20000


def sections(page, page_url, conf, company, rule, today):
    """Ads from one page that holds many: a title, then its text, until the next title."""
    page = page or ""
    if conf.get("area"):
        m = re.search(conf["area"], page)
        page = page[m.start():] if m else ""
    starts = list(re.finditer(conf["start"], page, re.S | re.I))
    out = []
    for n, m in enumerate(starts):
        stop = starts[n + 1].start() if n + 1 < len(starts) else len(page)
        body = page[m.end():min(stop, m.end() + MAX_SECTION)]
        if conf.get("end"):
            e = re.search(conf["end"], body)
            body = body[:e.start()] if e else body
        title = clean(m.group(1))
        if conf.get("drop"):
            title = clean(re.sub(conf["drop"], " ", title))
        if not title or len(title) > 160 or (conf.get("skip") and re.search(conf["skip"], title, re.I)):
            continue
        text = clean(body)
        if conf.get("need") and not re.search(conf["need"], title + " " + text[:1500], re.I):
            continue
        if conf.get("until"):
            d = re.search(conf["until"], text, re.I)
            if d:
                try:
                    if date(int(d.group(3)), int(d.group(2)), int(d.group(1))).isoformat() < today:
                        continue
                except ValueError:
                    pass
        place = ""
        if conf.get("place_in_text"):
            p = re.search(conf["place_in_text"], text)
            place = clean(p.group(1)) if p else ""
        out.append(job(company, title, company, _anchor(page_url, title), location=place or rule["place"],
                       description=text[:8000]))
    return out


def _sections_reader(name):
    def reader(site, url, rule, company, today, notes):
        page = site.get(url)
        return sections(page, url, SECTIONS[name], company, rule, today)
    return reader


ADAPTERS = {"skyexpress": sky_express, "optima": optima, "sklavenitis": sklavenitis, "ab": ab,
            "praktiker": praktiker, "lidl": lidl, "ibm": ibm,
            **{name: _sections_reader(name) for name in SECTIONS}}


def read(name, site, url, rule, company, today, notes):
    reader = ADAPTERS.get(name)
    if not reader:
        notes["status"] = f"no reader called {name}"
        return []
    try:
        jobs = [j for j in reader(site, url, rule, company, today or datetime.now().date().isoformat(), notes) if j]
    except (ValueError, KeyError, TypeError, AttributeError) as error:
        notes["status"] = f"reader {name} failed: {error}"[:200]
        return []
    # these sites list jobs in Greece only: say so where the ad names just a town ("Platanias")
    if re.search(r"greece|ελλ[αά]δα", rule.get("place") or "", re.I):
        for j in jobs:
            if not re.search(r"greece|ελλ[αά]δα|hellas|\bgr\b", j["location"], re.I):
                j["location"] = f"{j['location']}, Greece" if j["location"] else rule["place"]
    return jobs
