"""Big employers' own hiring systems, read for their jobs in Greece only.

Global groups (Allianz, Vodafone, AstraZeneca...) run worldwide career sites on systems
with no plain public feed. Each reader here asks the site's own search for Greece (so
a 2,000-job board costs one or two requests) and keeps only jobs with a place in Greece:

- Phenom: the "/widgets" search behind careers.<company>.com (board = host/country/lang,
  e.g. careers.allianz.com/global/en)
- Eightfold: the "/api/pcsx/search" (or older "/api/apply/v2/jobs") search
  (board = host/domain, e.g. jobs.vodafone.com/vodafone.com)
- TalentBrew (Radancy): the server-built "jobs in Greece" location page
  (board = that page's address without https://)

Which company uses which is listed in data/big_boards.csv (careers_url, system, board):
the company list's Website column holds the careers_url, and detect() finds the row.
Keep both repositories' copies of this file and the csv identical.
"""
import csv
import json
import os
import re
import time
from html import unescape
from urllib.parse import urlparse

import requests

from .screen import ATHENS, GREECE
from .sources import UA, clean, job
from .text import fold

TIMEOUT = 25
MAX_JOBS = 400       # per company: no Greek board is near this, it stops a runaway loop
BROWSER = {"User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                          "Chrome/126.0 Safari/537.36"),
           "Accept-Language": "en-GB,en;q=0.9"}
GREECE_VALUES = ["Greece", "Ελλάδα"]  # Phenom's country facet is in the site's language
BOARDS_FILE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "big_boards.csv")


def in_greece(place):
    """True when a place names Greece or a Greek town ("Agios Dimitrios, Greece, 173 42", "GR")."""
    text = f" {fold(place)} "
    return (any(w in text for w in GREECE) or any(w in text for w in ATHENS)
            or bool(re.search(r"(?<![a-z])gr(?![a-z])", text)))


def _greek_places(places):
    return [p for p in dict.fromkeys(str(p or "").strip() for p in places) if p and in_greece(p)]


def _call(send, url, **kwargs):
    """One request; a busy site ("429 too many requests", 503) gets two more tries, further apart."""
    for wait in (8, 20, None):
        response = send(url, timeout=TIMEOUT, **kwargs)
        if response.status_code not in (429, 503) or wait is None:
            return response
        time.sleep(wait)


def _slug(title):
    return re.sub(r"[^A-Za-z0-9]+", "-", str(title or "")).strip("-")[:80] or "job"


# ------------------------------------------------------------------ Phenom
def _phenom(board, company):
    host, country, lang = (board.strip("/").split("/") + ["", ""])[:3]
    country, lang = country or "global", lang or "en"
    session = requests.Session()
    session.headers.update(BROWSER)
    seed = _call(session.get, f"https://{host}/{country}/{lang}/search-results")
    seed.raise_for_status()
    host = urlparse(seed.url).hostname or host  # some sites move to a new address
    token = re.search(r'"csrfToken"\s*:\s*"([^"]+)"', seed.text)
    headers = {"Content-Type": "application/json", "Accept": "application/json",
               "Origin": f"https://{host}", "Referer": seed.url}
    if token:
        headers["x-csrf-token"] = token.group(1)
    out, seen, start = [], set(), 0
    while start < MAX_JOBS:
        body = {"lang": f"{lang}_{country}", "deviceType": "desktop", "country": country,
                "pageName": "search-results", "ddoKey": "refineSearch", "sortBy": "", "subsearch": "",
                "from": start, "jobs": True, "counts": True, "all_fields": ["country"], "size": 50,
                "clearAll": False, "jdsource": "facets", "isSliderEnable": False, "pageId": "pageId",
                "siteType": "external", "keywords": "", "global": True,
                "selected_fields": {"country": GREECE_VALUES}, "locationData": {}}
        response = _call(session.post, f"https://{host}/widgets", data=json.dumps(body), headers=headers)
        response.raise_for_status()
        found = (response.json().get("refineSearch") or {})
        rows = (found.get("data") or {}).get("jobs") or []
        for j in rows:
            key = j.get("jobId") or j.get("jobSeqNo")
            if not key or key in seen:
                continue
            seen.add(key)
            places = _greek_places([j.get("location")] + list(j.get("multi_location") or []) +
                                   [", ".join(x for x in (j.get("city"), j.get("country")) if x)])
            if not places:
                continue  # the country filter also returns a few jobs abroad
            remote = str(j.get("remote") or j.get("workLocationOption") or "").lower()
            out.append(job(company, j.get("title"), company,
                           f"https://{host}/{country}/{lang}/job/{key}/{_slug(j.get('title'))}",
                           location=places[0], description=j.get("descriptionTeaser") or "",
                           posted=j.get("postedDate") or j.get("dateCreated") or "", job_id=key,
                           remote=True if remote in ("remote", "fully remote") else None,
                           arrangement="Hybrid" if "hybrid" in remote else ""))
        start += len(rows)
        if not rows or start >= int(found.get("totalHits") or 0):
            break
    return out


# ------------------------------------------------------------------ Eightfold
def _eightfold(board, company):
    host, domain = (board.strip("/").split("/") + [""])[:2]
    domain = domain or ".".join(host.split(".")[-2:])
    session = requests.Session()
    session.headers.update(dict(BROWSER, Accept="application/json"))
    out, seen, start, api = [], set(), 0, "pcsx"
    while start < MAX_JOBS:
        if api == "pcsx":
            response = _call(session.get, f"https://{host}/api/pcsx/search",
                             params={"domain": domain, "query": "", "location": "Greece",
                                           "start": start, "num": 10})
            if start == 0 and response.status_code in (403, 404):
                api = "v2"  # an older Eightfold site
                continue
            response.raise_for_status()
            data = response.json().get("data") or {}
        else:
            response = _call(session.get, f"https://{host}/api/apply/v2/jobs",
                             params={"domain": domain, "location": "Greece", "start": start, "num": 10})
            response.raise_for_status()
            data = response.json()
        rows = data.get("positions") or []
        for p in rows:
            key = p.get("id")
            if not key or key in seen:
                continue
            seen.add(key)
            codes = [str(c).upper() for c in p.get("standardizedLocations") or []]
            places = _greek_places(list(p.get("locations") or []) + [p.get("location")])
            if not places and "GR" not in codes:
                continue  # "near Greece" matches, and jobs in several countries without Greece
            url = p.get("canonicalPositionUrl") or f"https://{host}{p.get('positionUrl') or f'/careers/job/{key}'}"
            option = str(p.get("workLocationOption") or p.get("work_location_option") or "").lower()
            posted = p.get("postedTs") or p.get("creationTs") or p.get("t_create") or ""
            out.append(job(company, p.get("name") or p.get("posting_name"), company, url,
                           location=(places or ["Greece"])[0], job_id=key,
                           posted=time.strftime("%Y-%m-%d", time.gmtime(float(posted))) if posted else "",
                           description=p.get("job_description") or "",
                           remote=True if option == "remote" else None,
                           arrangement={"hybrid": "Hybrid", "onsite": "On-site", "remote": "Remote",
                                        "remote_local": "Remote"}.get(option, "")))
        start += len(rows)
        if not rows or start >= int(data.get("count") or 0):
            break
    return out


# ------------------------------------------------------------------ TalentBrew
_TB_LINK = re.compile(r'<a\b[^>]*href="(/(?:[^"]*?/)?job/[^"]+?/(\d+))"[^>]*>(.*?)</a>', re.S | re.I)
_TB_TITLE = re.compile(r"<h[23][^>]*>(.*?)</h[23]>", re.S | re.I)
_TB_PLACE = re.compile(r'<span[^>]*class="[^"]*location[^"]*"[^>]*>(.*?)</span>', re.S | re.I)


def _talentbrew(board, company):
    """Radancy's TalentBrew sites build each search page on the server; the Greece location page
    (/location/greece-jobs/<site>/390903/2) lists 15 jobs a page, with title and place."""
    base = board if "//" in board else f"https://{board}"
    host = f"https://{urlparse(base).hostname}"
    out, seen = [], set()
    for page in range(1, 21):
        response = _call(requests.get, base, params={"p": page} if page > 1 else None, headers=BROWSER)
        response.raise_for_status()
        total = re.search(r'data-total-results="(\d+)"', response.text)
        new = 0
        for path, key, inner in _TB_LINK.findall(response.text):
            if key in seen:
                continue
            seen.add(key)
            new += 1
            title = _TB_TITLE.search(inner)
            place = _TB_PLACE.search(inner)
            title = clean(unescape(title.group(1) if title else inner))
            place = clean(unescape(place.group(1))) if place else ""
            if place and not in_greece(place):
                continue
            out.append(job(company, title, company, host + path, location=place or "Greece", job_id=key))
        if not new or (total and len(seen) >= int(total.group(1))):
            break
    return out


FETCHERS = {"Phenom": _phenom, "Eightfold": _eightfold, "TalentBrew": _talentbrew}


# ------------------------------------------------------------------ smaller systems
_TL_ITEM = re.compile(r'<a\b[^>]*href="([^"]+)"[^>]*data-job-id="(\d+)"[^>]*>(.*?)</a>', re.S | re.I)


def _talentlyft(board, company):
    """TalentLyft career sites (decathlongr.talentlyft.com): the site's own /JobList fragment, 12 a page.
    It answers only inside a visit, so the home page is opened first for its cookies."""
    host = board.strip("/")
    session = requests.Session()
    session.headers.update(BROWSER)
    _call(session.get, f"https://{host}/").raise_for_status()
    out, seen = [], set()
    for page in range(1, 21):
        response = _call(session.get, f"https://{host}/JobList", headers={"X-Requested-With": "XMLHttpRequest"},
                         params={"layoutId": "Jobs-1", "websiteUrl": f"https://{host}", "themeId": 2,
                                 "language": "en", "subdomain": host.split(".")[0], "page": page,
                                 "pageSize": 12, "contains": ""})
        response.raise_for_status()
        new = 0
        for url, key, inner in _TL_ITEM.findall(response.text):
            if key in seen:
                continue
            seen.add(key)
            new += 1
            title = re.search(r"<h3[^>]*>(.*?)</h3>", inner, re.S)
            place = re.search(r"<p[^>]*>(.*?)</p>", inner, re.S)
            place = clean(unescape(place.group(1))) if place else ""
            if place and not in_greece(place):
                continue
            out.append(job(company, clean(unescape(title.group(1) if title else inner)), company, url,
                           location=place or "Greece", job_id=key))
        if new < 12:
            break
    return out


def _manatal(board, company):
    """Manatal career pages (www.careers-page.com/<client>): a plain public list API."""
    out, page = [], 1
    while page <= 10:
        response = _call(requests.get, f"https://www.careers-page.com/api/v1.0/c/{board}/jobs/",
                         params={"page_size": 50, "page": page}, headers=BROWSER)
        response.raise_for_status()
        data = response.json()
        for j in data.get("results") or []:
            place = ", ".join(x for x in (j.get("city"), j.get("country")) if x)
            if place and not in_greece(place):
                continue
            out.append(job(company, j.get("position_name"), company,
                           f"https://www.careers-page.com/{board}/job/{j.get('hash')}",
                           location=place or "Greece", description=j.get("description") or "", job_id=j.get("id")))
        if not data.get("next"):
            break
        page += 1
    return out


_ICIMS_CARD = re.compile(r'<li class="iCIMS_JobCardItem">(.*?)</li>', re.S | re.I)


def _icims(board, company):
    """Classic iCIMS boards (careers-<x>.icims.com): the search list, read as the site's own iframe page."""
    host = board.strip("/")
    out, seen = [], set()
    for page in range(0, 10):
        response = _call(requests.get, f"https://{host}/jobs/search", headers=BROWSER,
                         params={"ss": 1, "in_iframe": 1, "pr": page})
        response.raise_for_status()
        new = 0
        for card in _ICIMS_CARD.findall(response.text):
            link = re.search(r'href="(https?://[^"]*/jobs/(\d+)/[^"]*)"', card)
            if not link or link.group(2) in seen:
                continue
            seen.add(link.group(2))
            new += 1
            title = re.search(r"<h3[^>]*>(.*?)</h3>", card, re.S)
            title = clean(unescape(title.group(1))) if title else ""
            place = re.search(r"Location</span>\s*</dt>\s*<dd[^>]*>\s*<span[^>]*>(.*?)</span>", card, re.S)
            place = clean(unescape(place.group(1))) if place else ""
            text = re.search(r'<div class="col-xs-12 description">(.*?)</div>', card, re.S)
            if re.search(r"express (?:your )?interest|general application", title, re.I):
                continue  # an open CV form, not a job
            if place and not in_greece(place.replace("GR-", "Greece ")):
                continue
            out.append(job(company, title, company, link.group(1).split("?")[0],
                           location=re.sub(r"^GR-", "", place) + (", Greece" if place.startswith("GR-") else ""),
                           description=text.group(1) if text else "", job_id=link.group(2)))
        if not new:
            break
    return out


def _jibe(board, company):
    """Jibe (iCIMS Talent Cloud) career sites such as www.pepsicojobs.com: /api/jobs?country=Greece."""
    host = board.strip("/")
    out, page, read = [], 1, 0
    while page <= 10:
        response = _call(requests.get, f"https://{host}/api/jobs", headers=BROWSER,
                         params={"country": "Greece", "page": page, "limit": 100})
        response.raise_for_status()
        data = response.json()
        rows = [r.get("data") or {} for r in data.get("jobs") or []]
        for j in rows:
            place = j.get("full_location") or ", ".join(x for x in (j.get("city"), j.get("country")) if x)
            if str(j.get("country_code") or "").upper() != "GR" and not in_greece(place):
                continue
            out.append(job(company, j.get("title"), company,
                           f"https://{host}/jobs/{j.get('slug') or j.get('req_id')}?lang={j.get('language') or 'en-us'}",
                           location=place, description=j.get("description") or "",
                           posted=j.get("posted_date") or "", job_id=j.get("req_id") or j.get("slug")))
        read += len(rows)
        if not rows or read >= int(data.get("totalCount") or 0):
            break
        page += 1
    return out


def _csod(board, company):
    """Cornerstone (CSOD) career sites: <client>.csod.com/ux/ats/careersite/<id>/home?c=<client>.
    The page carries a short-lived token for the site's job search API; the search's place
    filter is ignored, so every page is read (a few hundred jobs) and Greek ones kept."""
    client, _, site = board.strip("/").partition("/")
    site = site or "1"
    session = requests.Session()
    session.headers.update(BROWSER)
    seed = _call(session.get, f"https://{client}.csod.com/ux/ats/careersite/{site}/home", params={"c": client})
    seed.raise_for_status()
    token = re.search(r'"token"\s*:\s*"([^"]+)"', seed.text)
    cloud = re.search(r'"cloud"\s*:\s*"([^"]+)"', seed.text)
    if not token:
        raise ValueError("no search token on the CSOD career page")
    api = (cloud.group(1) if cloud else "https://uk.api.csod.com").rstrip("/")
    api = api if api.startswith("http") else f"https://{api}"
    out = []
    for page in range(1, 41):
        body = {"careerSiteId": int(site), "careerSitePageId": int(site), "pageNumber": page, "pageSize": 25,
                "cultureId": 1, "cultureName": "en-US", "searchText": "", "locations": [], "categories": [],
                "organizations": [], "postedDateFacet": [], "workplaceTypes": []}
        response = _call(session.post, f"{api}/rec-job-search/external/jobs", data=json.dumps(body),
                         headers={"Authorization": f"Bearer {token.group(1)}", "Content-Type": "application/json"})
        response.raise_for_status()
        data = response.json().get("data") or {}
        rows = data.get("requisitions") or []
        for j in rows:
            places = [", ".join(x for x in (l.get("city"), l.get("country")) if x) for l in j.get("locations") or []]
            if not any(str(l.get("country") or "").upper() == "GR" for l in j.get("locations") or []):
                continue
            key = j.get("requisitionId")
            out.append(job(company, j.get("displayJobTitle"), company,
                           f"https://{client}.csod.com/ux/ats/careersite/{site}/home/requisition/{key}?c={client}",
                           location=(_greek_places(p.replace(", GR", ", Greece") for p in places) or ["Greece"])[0],
                           job_id=key, description=j.get("externalDescription") or ""))
        if not rows or page * 25 >= int(data.get("totalCount") or 0):
            break
    return out


def _talentsoft(board, company):
    """A company page with Talentsoft offers built in (<script id="offers-data">), e.g. toyota-forklifts.gr/kariera/."""
    base = board if "//" in board else f"https://{board}"
    response = _call(requests.get, base, headers=BROWSER)
    response.raise_for_status()
    found = re.search(r'<script[^>]*id="offers-data"[^>]*>(.*?)</script>', response.text, re.S)
    if not found:
        raise ValueError("no Talentsoft offers on the page")
    data = json.loads(unescape(found.group(1)))
    offers = data.get("offers") if isinstance(data, dict) else data
    out = []
    for o in offers or []:
        link = o.get("url") or o.get("offerUrl") or o.get("link") or ""
        link = link if link.startswith("http") else (f"https://{urlparse(base).hostname}{link}" if link else "")
        out.append(job(company, o.get("title"), company, link or f"{base}#{o.get('offerReference')}",
                       location=o.get("location") or o.get("locationLabel") or "Greece",
                       description=" \n".join(str(o.get(k) or "") for k in ("description1Formatted", "description2Formatted")),
                       job_id=o.get("offerReference") or link))
    return out


FETCHERS.update({"TalentLyft": _talentlyft, "Manatal": _manatal, "iCIMS": _icims, "Jibe": _jibe,
                 "CSOD": _csod, "Talentsoft": _talentsoft})


# ------------------------------------------------------------------ the company list
def _key(address):
    address = str(address or "").strip().lower()
    address = re.sub(r"^https?://", "", address)
    return address.rstrip("/")


_BOARDS = None


def boards():
    """{careers address: (system, board)} from data/big_boards.csv. The system may also be one of
    scout/ats.py's own (a Teamtailor or Recruitee board on the company's own domain, say)."""
    global _BOARDS
    if _BOARDS is None:
        _BOARDS = {}
        if os.path.exists(BOARDS_FILE):
            with open(BOARDS_FILE, encoding="utf-8") as handle:
                for row in csv.DictReader(handle):
                    if row.get("careers_url") and row.get("system") and row.get("board"):
                        _BOARDS[_key(row["careers_url"])] = (row["system"], row["board"].strip())
    return _BOARDS


def known_board(*addresses):
    """(system, board) when a company's listed address is one of data/big_boards.csv, else None."""
    for address in addresses:
        hit = boards().get(_key(address))
        if hit:
            return hit
    return None
