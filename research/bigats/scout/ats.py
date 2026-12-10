"""Curated companies, read through their ATS (hiring system) public feeds.

`detect()` works out which ATS a company uses, once. `fetch()` then reads its
open jobs every day. Career pages are only opened during detection.
"""
import json
import os
import re
import threading
import time
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlparse

import requests

from . import bigats as _bigats
from . import website as _website
from .sources import UA, clean, job

TIMEOUT = 20
BROWSER_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
              "Chrome/126.0 Safari/537.36")  # Workday turns away anything that does not look like a browser

# (ATS name, pattern with the board id in group 1). Checked in this order.
PATTERNS = [
    ("Greenhouse", r"(?:boards|job-boards)(?:\.eu)?\.greenhouse\.io/(?:embed/job_board(?:/js)?\?for=)?([a-z0-9_-]+)"),
    ("Greenhouse", r"boards-api\.greenhouse\.io/v1/boards/([a-z0-9_-]+)"),
    ("Lever", r"jobs\.(?:eu\.)?lever\.co/([a-z0-9_.-]+)"),
    ("Ashby", r"jobs\.ashbyhq\.com/([a-z0-9_.%-]+)"),
    ("Workable", r"apply\.workable\.com/([a-z0-9_-]+)"),
    ("Workable", r"https?://([a-z0-9-]+)\.workable\.com"),
    ("SmartRecruiters", r"(?:careers|jobs)\.smartrecruiters\.com/([a-z0-9_-]+)"),
    ("Personio", r"https?://([a-z0-9-]+\.jobs\.personio\.(?:de|com))"),
    ("Recruitee", r"https?://([a-z0-9-]+)\.recruitee\.com"),
    ("Teamtailor", r"https?://([a-z0-9-]+)\.teamtailor\.com"),
    ("Workday", r"https?://([a-z0-9_-]+\.wd\d+\.myworkdayjobs\.com/(?:[a-z]{2}-[a-z]{2}/)?[a-z0-9_-]+)"),
    ("BambooHR", r"https?://([a-z0-9-]+)\.bamboohr\.com"),
    ("Breezy", r"https?://([a-z0-9-]+)\.breezy\.hr"),
    ("Pinpoint", r"https?://([a-z0-9-]+)\.pinpointhq\.com"),
    ("SmartCV", r"apply\.smartcv\.co/([a-z0-9_-]+)"),
]
SKIP_IDS = {"embed", "job_board", "www", "apply", "jobs", "careers", "api", "app", "help", "support",
            "widget", "js", "assets", "static", "cdn", "j", "get", "www2", "blog", "resources", "try",
            "info", "status", "id", "docs", "developers", "partners", "community", "hire", "recruiting"}


# Some hosts answer "429 too many requests" when several companies are checked at once.
# Requests to them are spaced out (seconds between two calls to the same host).
SLOW_HOSTS = {"myworkdayjobs.com": 2.0, "workable.com": 0.5, "smartcv.co": 0.3}
# Hosts spaced per company site (e.g. acme.wd3.myworkdayjobs.com) rather than all together.
# Off by default; the public site's run turns it on for Workday, where each employer is its own site.
PACE_PER_SITE = set()
_last_call, _host_locks, _locks_guard = {}, {}, threading.Lock()
# seconds each company's feed took in the last fetch_many (for the run summary)
LAST_TIMES = {}


def _pace(url):
    host = urlparse(url).hostname or ""
    key = next((h for h in SLOW_HOSTS if host == h or host.endswith("." + h)), None)
    if not key:
        return
    gap = SLOW_HOSTS[key]
    if key in PACE_PER_SITE:
        key = host
    with _locks_guard:
        lock = _host_locks.setdefault(key, threading.Lock())
    with lock:
        wait = _last_call.get(key, 0) + gap - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        _last_call[key] = time.monotonic()


def _request(method, url, headers=None, **kwargs):
    for wait in (5, 15, 40, None):  # a busy feed (429/503) gets three more tries, further apart
        _pace(url)
        send = requests.post if method == "POST" else requests.get
        response = send(url, headers=headers or UA, timeout=TIMEOUT, **kwargs)
        if response.status_code not in (429, 503) or wait is None:
            break
        time.sleep(wait)
    return response


def _get(url, kind="json", **kwargs):
    response = _request("GET", url, **kwargs)
    response.raise_for_status()
    return response.json() if kind == "json" else response.text


def find_all(text):
    """Every distinct ATS link in a URL or a page's HTML, in the order of PATTERNS."""
    out = []
    for name, pattern in PATTERNS:
        for match in re.finditer(pattern, text, flags=re.I):
            board = match.group(1).strip("/")
            if board.split(".")[0].lower() not in SKIP_IDS and (name, board) not in out:
                out.append((name, board))
    return out


def find_ats(text):
    """First ATS link found in a URL or a page's HTML."""
    found = find_all(text)
    return found[0] if found else ("", "")


# ------------------------------------------------------------------ fetchers
def _greenhouse(board, company):
    data = _get(f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs?content=true")
    return [job(company, j.get("title"), company, j.get("absolute_url"),
                location=(j.get("location") or {}).get("name"), description=clean(clean(j.get("content"))),
                posted=j.get("first_published") or j.get("updated_at"), job_id=j.get("id"))
            for j in data.get("jobs") or []]


def _lever(board, company):
    try:
        data = _get(f"https://api.lever.co/v0/postings/{board}?mode=json")
    except requests.RequestException:
        data = _get(f"https://api.eu.lever.co/v0/postings/{board}?mode=json")
    out = []
    for j in data if isinstance(data, list) else []:
        cats = j.get("categories") or {}
        text = " \n".join([j.get("descriptionPlain") or ""] +
                          [f"{l.get('text', '')}\n{l.get('content', '')}" for l in j.get("lists") or []] +
                          [j.get("additionalPlain") or ""])
        out.append(job(company, j.get("text"), company, j.get("hostedUrl"),
                       location=cats.get("location") or ", ".join(cats.get("allLocations") or []),
                       remote=True if j.get("workplaceType") == "remote" else None,
                       description=text, posted=j.get("createdAt"), job_id=j.get("id")))
    return out


def _ashby(board, company):
    data = _get(f"https://api.ashbyhq.com/posting-api/job-board/{board}?includeCompensation=true")
    out = []
    for j in data.get("jobs") or []:
        if j.get("isListed") is False:
            continue
        places = [j.get("location") or ""] + [s.get("location", "") for s in j.get("secondaryLocations") or []]
        out.append(job(company, j.get("title"), company, j.get("jobUrl"),
                       location=", ".join(p for p in places if p),
                       remote=True if j.get("isRemote") else None,
                       description=j.get("descriptionPlain") or j.get("descriptionHtml"),
                       posted=j.get("publishedAt"), job_id=j.get("id"),
                       salary=(j.get("compensation") or {}).get("scrapeableCompensationSalarySummary")
                       or (j.get("compensation") or {}).get("compensationTierSummary") or "",
                       arrangement={"Remote": "Remote", "Hybrid": "Hybrid", "OnSite": "On-site"}
                       .get(j.get("workplaceType") or "", "")))
    return out


def _workable(board, company):
    data = _get(f"https://apply.workable.com/api/v1/widget/accounts/{board}?details=true")
    return [job(company, j.get("title"), company, j.get("url") or j.get("shortlink"),
                location=", ".join(x for x in (j.get("city"), j.get("state"), j.get("country")) if x),
                remote=True if j.get("telecommuting") else False,
                restrictions=[j.get("country")] if j.get("telecommuting") else [],
                description=j.get("description"), posted=j.get("published_on") or j.get("created_at"),
                job_id=j.get("shortcode"))
            for j in data.get("jobs") or []]


def _smartrecruiters(board, company):
    board, _, country = board.partition("/")  # "Name/gr": only the jobs in that country (big global boards)
    out, offset = [], 0
    while offset < 500:
        data = _get(f"https://api.smartrecruiters.com/v1/companies/{board}/postings",
                    params=dict({"limit": 100, "offset": offset}, **({"country": country} if country else {})))
        rows = data.get("content") or []
        for j in rows:
            loc = j.get("location") or {}
            out.append(job(company, j.get("name"), company,
                           f"https://jobs.smartrecruiters.com/{board}/{j.get('id')}",
                           location=", ".join(x for x in (loc.get("city"), loc.get("country", "").upper()) if x),
                           remote=True if loc.get("remote") else None,
                           posted=j.get("releasedDate"), job_id=j.get("id")))
        offset += 100
        if len(rows) < 100:
            break
    return out


def _personio(board, company):
    root = ET.fromstring(_get(f"https://{board}/xml?language=en", kind="text"))
    out = []
    for p in root.findall(".//position"):
        text = " \n".join(f"{d.findtext('name') or ''}\n{d.findtext('value') or ''}"
                          for d in p.findall(".//jobDescription"))
        out.append(job(company, p.findtext("name"), company, f"https://{board}/job/{p.findtext('id')}",
                       location=p.findtext("office"), description=text,
                       posted=p.findtext("createdAt"), job_id=p.findtext("id")))
    return out


def _recruitee(board, company):
    data = _get(f"https://{board if '.' in board else board + '.recruitee.com'}/api/offers/")  # own domains too
    return [job(company, j.get("title"), company, j.get("careers_url"),
                location=", ".join(x for x in (j.get("city"), j.get("country")) if x) or j.get("location"),
                remote=True if j.get("remote") else None,
                description=f"{j.get('description') or ''}\n{j.get('requirements') or ''}",
                posted=j.get("published_at") or j.get("created_at"), job_id=j.get("id"))
            for j in data.get("offers") or []]


def _teamtailor(board, company):
    host = board if "." in board else f"{board}.teamtailor.com"  # own domains work too
    root = ET.fromstring(_get(f"https://{host}/jobs.rss", kind="text"))
    out = []
    for item in root.findall("./channel/item"):
        places = [el.text or "" for el in item.iter() if el.tag.endswith("}city") or el.tag.endswith("}country")]
        remote = next((el.text for el in item.iter() if el.tag.endswith("remoteStatus")), "") or ""
        out.append(job(company, item.findtext("title"), company, item.findtext("link"),
                       location=", ".join(dict.fromkeys(p for p in places if p)),
                       remote=True if "fully" in remote.lower() else None,
                       description=item.findtext("description"), posted=item.findtext("pubDate"),
                       job_id=item.findtext("guid")))
    return out


WORKDAY_SEARCHES = ("operations", "ecommerce", "marketplace", "automation", "coordinator",
                    "specialist", "assistant")
# searches by place are followed up to 100 jobs each, so a big employer's Greek jobs are all read
WORKDAY_PLACES = ("Greece", "Athens", "Thessaloniki")


def _workday_search(tenant, shard, site, text, offset=0):
    """One Workday job search. Workday refuses GitHub's servers, so when WORKDAY_PROXY (the public
    site's address) and WORKDAY_PROXY_KEY are set, the search goes through the site's relay
    (functions/api/workday.js) and reaches Workday from Cloudflare instead."""
    proxy, key = os.getenv("WORKDAY_PROXY", "").rstrip("/"), os.getenv("WORKDAY_PROXY_KEY", "")
    if proxy and key:
        _pace(f"https://{tenant}.{shard}.myworkdayjobs.com")  # same spacing as calling Workday directly
        return _request("POST", f"{proxy}/api/workday",
                        headers={"User-Agent": UA["User-Agent"], "Content-Type": "application/json",
                                 "x-proxy-key": key},
                        data=json.dumps({"tenant": tenant, "shard": shard, "site": site,
                                         "limit": 20, "offset": offset, "searchText": text}))
    base = f"https://{tenant}.{shard}.myworkdayjobs.com"
    return _request("POST", f"{base}/wday/cxs/{tenant}/{site}/jobs",
                    headers={"User-Agent": BROWSER_UA, "Content-Type": "application/json",
                             "Accept": "application/json", "Origin": base, "Referer": f"{base}/{site}"},
                    data=json.dumps({"limit": 20, "offset": offset, "searchText": text, "appliedFacets": {}}))


def _workday_place(text, path):
    """The job's place. Workday leaves it out, or writes "3 Locations", for jobs in several places;
    the link still starts with the main one ("/job/Bengaluru/Operations-Engineer_..."), and the search
    also returns big employers' jobs abroad, so that place decides."""
    text = str(text or "").strip()
    if text and not re.fullmatch(r"\d+\s+locations?", text, re.I):
        return text
    parts = str(path or "").strip("/").split("/")
    if len(parts) == 3 and parts[0] == "job":
        return parts[1].replace("-", " ")
    return text if not text[:1].isdigit() else ""


def _workday(board, company):
    match = re.match(r"([a-z0-9_-]+)\.(wd\d+)\.myworkdayjobs\.com/(?:[a-z]{2}-[a-z]{2}/)?([a-z0-9_-]+)", board, re.I)
    if not match:
        return []
    tenant, shard, site = match.groups()
    base = f"https://{tenant}.{shard}.myworkdayjobs.com"
    out, seen = [], set()

    def read(text, offset=0):
        response = _workday_search(tenant, shard, site, text, offset)
        response.raise_for_status()
        postings = response.json().get("jobPostings") or []
        for j in postings:
            path = j.get("externalPath")
            if not path or path in seen:
                continue
            seen.add(path)
            out.append(job(company, j.get("title"), company, f"{base}/{site}{path}",
                           location=_workday_place(j.get("locationsText"), path), job_id=path))
        return len(postings)

    for text in WORKDAY_SEARCHES:
        read(text)
    for place in WORKDAY_PLACES:
        offset = 0
        while read(place, offset) == 20 and offset < 80:  # a full page: there may be more
            offset += 20
    return out


def _bamboohr(board, company):
    data = _get(f"https://{board}.bamboohr.com/careers/list")
    out = []
    for j in data.get("result") or []:
        loc = j.get("location") or {}
        place = ", ".join(x for x in (loc.get("city"), loc.get("state"), loc.get("country")) if x)
        out.append(job(company, j.get("jobOpeningName"), company, f"https://{board}.bamboohr.com/careers/{j.get('id')}",
                       location=place or j.get("atsLocation", {}).get("city") or "",
                       remote=True if str(j.get("isRemote")).lower() in ("1", "true") else None,
                       job_id=j.get("id")))
    return out


def _breezy(board, company):
    data = _get(f"https://{board}.breezy.hr/json")
    out = []
    for j in data if isinstance(data, list) else []:
        loc = j.get("location") or {}
        country = loc.get("country") or {}
        place = loc.get("name") or ", ".join(x for x in (loc.get("city"), country.get("name") if isinstance(country, dict) else country) if x)
        out.append(job(company, j.get("name"), company, j.get("url"), location=place,
                       remote=True if loc.get("is_remote") else None,
                       description=j.get("description") or "", posted=j.get("published_date"), job_id=j.get("id")))
    return out


def _pinpoint(board, company):
    data = _get(f"https://{board}.pinpointhq.com/postings.json")
    out = []
    for j in data.get("data") or []:
        loc = j.get("location") or {}
        place = loc.get("name") or ", ".join(x for x in (loc.get("city"), loc.get("province")) if x)
        work = str(j.get("workplace_type") or "").lower()
        out.append(job(company, j.get("title"), company, j.get("url"), location=place,
                       remote=True if work == "remote" else None,
                       description=" \n".join(str(j.get(k) or "") for k in
                                               ("description", "key_responsibilities", "skills_knowledge_expertise")),
                       job_id=j.get("id"),
                       arrangement={"remote": "Remote", "hybrid": "Hybrid", "onsite": "On-site"}.get(work, "")))
    return out


# SAP SuccessFactors "Career Site Builder" sites (jobs.company.com) have a keyword RSS feed.
# The older successfactors.eu / sapsf.eu pages have no public list and are not read.
SF_SEARCHES = WORKDAY_SEARCHES + ("Greece", "Athens", "remote")
SF_MARKERS = ("rmkcdn.successfactors.com", "/services/rss/job/")


def _sf_title_place(title):
    """'Senior Engineer (Manila, Philippines, National Capital Region (NCR))' -> title and place.
    The place is the last bracket at the end, which may hold brackets of its own."""
    title = str(title or "").rstrip()
    if not title.endswith(")"):
        return title, ""
    depth = 0
    for i in range(len(title) - 1, -1, -1):
        depth += {")": 1, "(": -1}.get(title[i], 0)
        if depth == 0:
            return title[:i].rstrip(), title[i + 1:-1].strip()
    return title, ""


def _successfactors(board, company):
    out, seen = [], set()
    for text in SF_SEARCHES:
        try:
            root = ET.fromstring(_get(f"https://{board}/services/rss/job/",
                                      kind="text", params={"locale": "en_US", "keywords": f"({text})"}))
        except ET.ParseError:
            continue
        for item in root.iter("item"):
            link = (item.findtext("link") or "").strip().split("?")[0]  # drop the feed's tracking tags
            if not link or link in seen:
                continue
            seen.add(link)
            title, place = _sf_title_place(item.findtext("title") or "")
            out.append(job(company, title, company, link, location=place,
                           description=item.findtext("description") or "",
                           posted=item.findtext("pubDate") or "", job_id=link))
    return out



# SmartCV (now "Worklife Recruit"), a Greek hiring system: apply.smartcv.co/<company>/ lists the
# open jobs as a plain page (title, then "place | department"); each job page has the full ad.
_SMARTCV_ITEM = re.compile(r'href="/([A-Za-z0-9_-]+)/job/([a-z0-9]+)"[^>]*>\s*<h3[^>]*>([^<]*)</h3>\s*</a>\s*<div>([^<]*)</div>', re.I)
_SMARTCV_TEXT = re.compile(r'<div id="job_description"[^>]*>(.*?)</div>\s*(?:<div class="card-body|</div>)', re.S | re.I)
SMARTCV_MAX_ADS = 80  # ads read in full per company; the rest keep title and place only


def _smartcv(board, company):
    from html import unescape
    page = _get(f"https://apply.smartcv.co/{board}/", kind="text")
    out, seen = [], set()
    for slug, code, title, info in _SMARTCV_ITEM.findall(page):
        if slug.lower() != board.lower() or code in seen:
            continue
        seen.add(code)
        title = clean(unescape(re.sub(r"<[^>]+>", " ", title)))
        place = clean(unescape(re.sub(r"<[^>]+>", " ", info))).split("|")[0].strip(" ,")
        place = re.sub(r"\s*,\s*,\s*", ", ", place)
        url = f"https://apply.smartcv.co/{board}/job/{code}"
        description = ""
        if len(seen) <= SMARTCV_MAX_ADS:
            try:
                found = _SMARTCV_TEXT.search(_get(url, kind="text"))
                description = found.group(1) if found else ""
            except requests.RequestException:
                pass
        out.append(job(company, title, company, url, location=place, description=description, job_id=code))
    return out


FETCHERS = {"Greenhouse": _greenhouse, "Lever": _lever, "Ashby": _ashby, "Workable": _workable,
            "SmartRecruiters": _smartrecruiters, "Personio": _personio, "Recruitee": _recruitee,
            "Teamtailor": _teamtailor, "Workday": _workday, "BambooHR": _bamboohr, "Breezy": _breezy,
            "Pinpoint": _pinpoint,
            "SuccessFactors": _successfactors, "SmartCV": _smartcv,
            # a company's own careers page (board = its address), read from JobPosting data
            "Website": lambda board, company: _website.read(board, company)}
FETCHERS.update(_bigats.FETCHERS)  # big employers' own systems (Phenom, Eightfold, TalentBrew), Greek jobs only


def fetch(ats, board, company):
    found = [j for j in FETCHERS[ats](board, company) if j]
    for j in found:
        j["source"] = f"Company list ({ats})"
        if j["remote"] is None and re.search(r"\bremote\b", j["location"], flags=re.I):
            j["remote"] = True
    return found


# ------------------------------------------------------------------ detection
def _slugs(name, website):
    base = re.sub(r"\(.*?\)", "", name.lower())
    base = re.sub(r"\b(?:s\.?a\.?|group|ltd|gmbh|inc|hellas|greece)\b", "", base)
    words = re.findall(r"[a-z0-9]+", base)
    out = ["".join(words), "-".join(words)]
    host = urlparse(website if "//" in website else f"https://{website}").hostname or ""
    labels = [l for l in host.split(".") if l not in ("www", "careers", "jobs", "career", "corporate", "group")]
    if labels:
        out.append(labels[0])
    return [s for s in dict.fromkeys(out) if len(s) >= 3]


_NAME_NOISE = re.compile(r"\b(?:inc|ltd|llc|gmbh|ag|sa|s\.a|ae|aebe|group|hellas|greece|uk|jobs|careers|"
                         r"external|english|the|company|technologies|technology)\b\.?")


def _plain(text):
    text = re.sub(r"\(.*?\)", " ", str(text or "").lower())
    return " ".join(re.findall(r"[a-z0-9]+", _NAME_NOISE.sub(" ", text)))


def _same_company(name, other):
    """The feed's own name must be the company's name (give or take Inc, Ltd, UK...), or start
    with it. Sharing one word is not enough: "General Assembly Remote Jobs" is not Remote."""
    a, b = _plain(name), _plain(other)
    return bool(a and b) and (a == b or b.startswith(a + " ") or a.startswith(b + " "))


# BambooHR, Breezy and Pinpoint are never guessed from the name: their feeds carry no company
# name and short names are taken by other firms (google.breezy.hr is not Google). They are only
# used when the company's own careers page links to them.
def _guesses(name, website):
    """Boards whose id is the company's name, on the ATSs where that can be tried.
    Where the feed shows the company name, it has to match. The tries are independent web
    requests, so they run a few at a time (the result is the same, in the same order)."""
    tries = []  # (ats, slug, url, check) for one request each; ("group", ...) for the no-name feeds

    for slug in _slugs(name, website):
        tries += [
            ("Greenhouse", slug, f"https://boards-api.greenhouse.io/v1/boards/{slug}",
             lambda d: _same_company(name, d.get("name"))),
            ("Ashby", slug, f"https://api.ashbyhq.com/posting-api/job-board/{slug}",
             lambda d: bool(d.get("jobs"))),
            ("Lever", slug, f"https://api.lever.co/v0/postings/{slug}?mode=json&limit=1",
             lambda d: isinstance(d, list) and bool(d)),
            ("Workable", slug, f"https://apply.workable.com/api/v1/widget/accounts/{slug}",
             lambda d: bool(d.get("jobs")) and _same_company(name, d.get("name"))),
            ("SmartRecruiters", slug, f"https://api.smartrecruiters.com/v1/companies/{slug}/postings?limit=1",
             lambda d: bool(d.get("content")) and
             _same_company(name, (d["content"][0].get("company") or {}).get("name"))),
            ("Recruitee", slug, f"https://{slug}.recruitee.com/api/offers/",
             lambda d: bool(d.get("offers")) and _same_company(name, d["offers"][0].get("company_name"))),
            ("group", slug, None, None)]

    def run(item):
        ats, slug, url, check = item
        if ats == "group":
            for kind, board in (("Teamtailor", slug), ("Personio", f"{slug}.jobs.personio.de"),
                                ("Personio", f"{slug}.jobs.personio.com")):
                if _count(kind, board, name) > 0:  # these feeds carry no company name; the address is the company's own
                    return (kind, board)
            return None
        try:
            if check(_get(url)):
                return (ats, slug)
        except (requests.RequestException, ValueError, AttributeError, TypeError):
            pass
        return None

    with ThreadPoolExecutor(max_workers=4) as pool:
        return [hit for hit in pool.map(run, tries) if hit]


def _looks_like(name, website, board):
    """True when a board id resembles the company's own name."""
    whole = re.sub(r"[^a-z0-9]", "", board.lower())
    board = re.sub(r"[^a-z0-9]", "", board.split(".")[0].lower())
    for slug in _slugs(name, website):
        slug = slug.replace("-", "")
        if slug and board and (slug in board or board in slug or slug in whole):
            return True
    return False


ERRORS = {}  # (ats, board) -> why the feed could not be read


def _count(ats, board, name):
    """Number of open jobs on a board, or -1 when the feed cannot be read."""
    try:
        return len(fetch(ats, board, name))
    except Exception as exc:  # noqa: BLE001
        code = getattr(getattr(exc, "response", None), "status_code", "")
        ERRORS[(ats, board)] = f"{type(exc).__name__} {code}".strip()
        return -1


def _pages(website, careers):
    """Pages worth opening to look for a link to the company's hiring system."""
    pages = [careers] if careers else []
    if website:
        root = (website if "//" in website else f"https://{website}").rstrip("/")
        host = urlparse(root).hostname or ""
        bare = host[4:] if host.startswith("www.") else host
        pages += [f"{root}/careers", f"{root}/jobs", root, f"{root}/career", f"{root}/en/careers",
                  f"{root}/about/careers", f"{root}/company/careers", f"{root}/join-us"]
        if bare.count(".") == 1:
            pages += [f"https://careers.{bare}", f"https://jobs.{bare}"]
    return list(dict.fromkeys(pages))


def detect(name, website="", careers=""):
    """Returns (ats, board, status, jobs_count).

    Links on the company's own careers page come first, but only when the board
    has jobs and looks like this company. Then boards matched by company name.
    A board with no jobs is kept only if the careers page itself links to it."""
    website = "" if "not provided" in website.lower() else website.strip()
    careers = "" if "not provided" in careers.lower() else careers.strip()
    known = _bigats.known_board(careers, website)  # listed in data/big_boards.csv
    if known and known[0] in FETCHERS:
        count = _count(*known, name)
        if count >= 0:
            return (*known, "OK (big employer's hiring system)" if count else "OK (no open jobs right now)", count)
        return (*known, f"Feed error ({ERRORS.get(known, 'unknown')})", 0)
    linked = find_all(f"{careers} {website}")
    if not linked:
        for page in _pages(website, careers):
            try:
                response = requests.get(page, headers=UA, timeout=12)
            except requests.RequestException:
                continue
            if response.status_code >= 400:
                continue
            linked = find_all(f"{response.url} {response.text[:600000]}")
            if not linked and "teamtailor" in response.text.lower():
                host = urlparse(response.url).hostname  # Teamtailor on the company's own domain
                if _count("Teamtailor", host, name) >= 0:
                    linked = [("Teamtailor", host)]
            if not linked and any(m in response.text for m in SF_MARKERS):
                linked = [("SuccessFactors", urlparse(response.url).hostname)]  # SuccessFactors on its own domain
            if linked:
                break
    linked = [(a, b, _count(a, b, name)) for a, b in linked[:4]]
    for ats, board, count in linked:
        if count > 0 and _looks_like(name, website, board):
            return ats, board, "OK (found on careers page)", count
    guessed = [(a, b, _count(a, b, name)) for a, b in _guesses(name, website)
               if (a, b) not in [(x, y) for x, y, _ in linked]]
    guessed = sorted((g for g in guessed if g[2] > 0), key=lambda g: -g[2])
    if guessed:
        ats, board, count = guessed[0]
        return ats, board, "OK (matched by company name)", count
    for ats, board, count in linked:
        if count > 0:
            return ats, board, "OK (found on careers page, please check)", count
    for ats, board, count in linked:
        if count == 0 and _looks_like(name, website, board):
            return ats, board, "OK (no open jobs right now)", 0
    if linked:
        ats, board, count = linked[0]
        if count < 0:
            return ats, board, f"Feed error ({ERRORS.get((ats, board), 'unknown')})", 0
        return ats, board, "No feed found", 0
    page = careers or website
    if own_careers_page(page):  # no hiring system: the ads on the company's own careers page
        count = _count("Website", page, name)
        if count > 0:
            return "Website", page, "OK (job ads on the company's own site)", count
    return "", "", "No feed found", 0


def own_careers_page(address):
    """A full careers-page address (not just a domain), worth reading with the own-site reader.
    Only these are tried, so plain company domains cost no extra time in detection."""
    parsed = urlparse(address if "//" in str(address) else f"https://{address}")
    return bool(parsed.hostname) and (parsed.path.strip("/") != "" or parsed.hostname.split(".")[0] in ("careers", "jobs"))


def detect_many(companies, workers=6):
    """companies: [(name, website, careers)] -> same order list of detect() results."""
    with ThreadPoolExecutor(max_workers=workers) as pool:
        return list(pool.map(lambda c: detect(*c), companies))


def fetch_many(boards, workers=8):
    """boards: [(company, ats, board)] -> (jobs, {company: count}, {company: error})."""
    def one(item):
        company, ats, board = item
        start = time.monotonic()
        try:
            return company, fetch(ats, board, company), ""
        except Exception as exc:
            return company, [], f"{type(exc).__name__}: {exc}"[:120]
        finally:
            LAST_TIMES[company] = (ats, round(time.monotonic() - start, 1))
    jobs, counts, errors = [], {}, {}
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for company, found, error in pool.map(one, boards):
            jobs.extend(found)
            counts[company] = len(found)
            if error:
                errors[company] = error
    return jobs, counts, errors
