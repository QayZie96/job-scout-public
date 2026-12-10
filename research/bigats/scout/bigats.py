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


# ------------------------------------------------------------------ the company list
def _key(address):
    address = str(address or "").strip().lower()
    address = re.sub(r"^https?://", "", address)
    return address.rstrip("/")


_BOARDS = None


def boards():
    """{careers address: (system, board)} from data/big_boards.csv."""
    global _BOARDS
    if _BOARDS is None:
        _BOARDS = {}
        if os.path.exists(BOARDS_FILE):
            with open(BOARDS_FILE, encoding="utf-8") as handle:
                for row in csv.DictReader(handle):
                    if row.get("careers_url") and row.get("system") in FETCHERS:
                        _BOARDS[_key(row["careers_url"])] = (row["system"], row["board"].strip())
    return _BOARDS


def known_board(*addresses):
    """(system, board) when a company's listed address is one of data/big_boards.csv, else None."""
    for address in addresses:
        hit = boards().get(_key(address))
        if hit:
            return hit
    return None
