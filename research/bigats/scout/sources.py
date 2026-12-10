"""Readers for free public job feeds. No LLM, no scraping of career pages.

Every reader returns a list of jobs in one common shape (see `job()`), and
every reader may fail on its own without stopping the run.
"""
import html
import os
import re
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

import requests

from .extract import salary_range

UA = {"User-Agent": "Mozilla/5.0 (compatible; job-scout/1.0; personal job search)"}
TIMEOUT = 30


def clean(text):
    """HTML to plain text."""
    text = re.sub(r"<(br|/p|/li|/h\d|/div)[^>]*>", "\n", str(text or ""), flags=re.I)
    text = re.sub(r"<[^>]+>", " ", text)
    text = html.unescape(text)
    return re.sub(r"[ \t\r\f\v]+", " ", text).strip()


def iso_date(value):
    if value in (None, ""):
        return ""
    if isinstance(value, (int, float)):
        seconds = value / 1000 if value > 1e11 else value
        return datetime.fromtimestamp(seconds, tz=timezone.utc).date().isoformat()
    value = str(value).strip()
    if re.match(r"^[A-Za-z]+ +\d{1,2}, \d{4}$", value):  # "November  5, 2026" (amazon.jobs)
        try:
            return datetime.strptime(re.sub(r" +", " ", value), "%B %d, %Y").date().isoformat()
        except ValueError:
            return ""
    if re.match(r"^[A-Za-z]{3},", value):  # RFC 2822 (RSS)
        try:
            return parsedate_to_datetime(value).date().isoformat()
        except (TypeError, ValueError):
            return ""
    return value[:10]


def job(source, title, company, url, *, location="", remote=None, restrictions=None,
        description="", posted="", job_id="", salary="", arrangement=""):
    title, company, url = clean(title), clean(company), str(url or "").strip()
    if not title or not company or not url.startswith("http"):
        return None
    return {
        "source": source, "id": str(job_id or url), "title": title, "company": company,
        "url": url, "location": clean(location), "remote": remote,
        "restrictions": [str(r) for r in (restrictions or []) if r],
        "description": clean(description), "posted": iso_date(posted),
        "salary": clean(salary)[:60], "arrangement": arrangement,
    }


def _get(url, params=None, kind="json"):
    response = requests.get(url, params=params, headers=UA, timeout=TIMEOUT)
    response.raise_for_status()
    return response.json() if kind == "json" else response.text


def _keep(items):
    return [i for i in items if i]


# ---------------------------------------------------------------- Workable
def workable(settings):
    """jobs.workable.com public search: Greek employers, Athens and Greece-remote."""
    seen, out = set(), []
    for location in settings["workable_locations"]:
        for keyword in [""] + list(settings["workable_keywords"]):
            params = {"location": location}
            if keyword:
                params["query"] = keyword
            # the search with no keyword is followed page by page: in Greece that is every
            # employer hiring on Workable (about 450 companies), not just the first 10 ads
            pages = int(settings.get("workable_max_pages", 150)) if not keyword else 1
            items = []
            for _ in range(max(1, pages)):
                try:
                    data = _get("https://jobs.workable.com/api/v1/jobs", params)
                except requests.RequestException:
                    break
                items += data.get("jobs") or []
                token = data.get("nextPageToken")
                if not token or not data.get("jobs"):
                    break
                params = {**params, "pageToken": token}
                if pages > 1:
                    time.sleep(0.4)
            for item in items:
                if item.get("state") not in (None, "published") or item.get("id") in seen:
                    continue
                seen.add(item.get("id"))
                loc = item.get("location") or {}
                place = ", ".join(x for x in (loc.get("city"), loc.get("subregion"),
                                                   loc.get("countryName")) if x)
                workplace = item.get("workplace") or ""
                description = " \n".join(str(item.get(k) or "") for k in
                                         ("description", "requirementsSection", "benefitsSection"))
                out.append(_with_site(job(
                    "Workable", item.get("title"), (item.get("company") or {}).get("title"),
                    item.get("url"), location=place or ", ".join(item.get("locations") or []),
                    remote=True if workplace == "remote" else False if workplace else None,
                    restrictions=[loc.get("countryName")] if workplace == "remote" else [],
                    description=description, posted=item.get("created"), job_id=item.get("id"),
                    arrangement={"remote": "Remote", "hybrid": "Hybrid", "on_site": "On-site",
                                 "onsite": "On-site"}.get(str(workplace).lower(), "")),
                    (item.get("company") or {}).get("website")))
            time.sleep(0.4)
    return _keep(out)


def _with_site(item, website):
    """Keeps the employer's website on a Workable job, so a newly found employer can be looked up."""
    if item and website:
        item["website"] = str(website).strip()
    return item


def _known_place(place):
    from .screen import EU_CITIES, EU_COUNTRIES, NON_EU, _word
    text = f" {place.lower()} "
    return _word(text, EU_CITIES) or _word(text, EU_COUNTRIES) or _word(text, NON_EU)


# ---------------------------------------------------------------- Remote boards
def arbeitnow(settings):
    out, url, pages = [], "https://www.arbeitnow.com/api/job-board-api", 0
    while url and pages < 5:
        data = _get(url)
        pages += 1
        for item in data.get("data") or []:
            place = item.get("location") or ""
            # Arbeitnow is mostly a German board and often lists only a German town
            if place and "," not in place and not _known_place(place):
                place += ", Germany"
            out.append(job("Arbeitnow", item.get("title"), item.get("company_name"), item.get("url"),
                           location=place, remote=bool(item.get("remote")),
                           description=item.get("description"), posted=item.get("created_at"),
                           job_id=item.get("slug")))
        url = (data.get("links") or {}).get("next")
    return _keep(out)


def remotive(settings):
    data = _get("https://remotive.com/api/remote-jobs")
    return _keep(job("Remotive", i.get("title"), i.get("company_name"), i.get("url"),
                     location=i.get("candidate_required_location"), remote=True,
                     description=i.get("description"), posted=i.get("publication_date"),
                     job_id=i.get("id"), salary=i.get("salary") or "") for i in data.get("jobs") or [])


def himalayas(settings):
    out, seen = [], set()
    plans = [({"country": "GR", "sort": "recent", "page": p}) for p in (1, 2, 3)]
    plans += [{"q": q, "country": "GR", "sort": "recent"} for q in
              ("operations", "ecommerce", "automation", "assistant", "marketplace", "ai")]
    for params in plans:
        try:
            data = _get("https://himalayas.app/jobs/api/search", params)
        except requests.RequestException:
            continue
        for i in data.get("jobs") or []:
            guid = i.get("guid") or i.get("applicationLink")
            if guid in seen:
                continue
            seen.add(guid)
            restrictions = [r.get("name") or r.get("alpha2") for r in (i.get("locationRestrictions") or [])
                            if isinstance(r, dict)]
            out.append(job("Himalayas", i.get("title"), i.get("companyName"), i.get("applicationLink"),
                           location=", ".join(restrictions) or "Worldwide", remote=True,
                           # these searches are limited to jobs open to people in Greece
                           restrictions=(restrictions or ["Worldwide"]) + ["Greece"],
                           description=i.get("description") or i.get("excerpt"),
                           posted=i.get("pubDate"), job_id=guid,
                           salary=salary_range(i.get("minSalary"), i.get("maxSalary"),
                                               i.get("currency") or i.get("salaryCurrency"))))
        time.sleep(0.5)
    return _keep(out)


def jobicy(settings):
    out, seen = [], set()
    for geo in ("greece", "europe", "emea"):
        try:
            data = _get("https://jobicy.com/api/v2/remote-jobs", {"count": 50, "geo": geo})
        except requests.RequestException:
            continue
        for i in data.get("jobs") or []:
            if i.get("id") in seen:
                continue
            seen.add(i.get("id"))
            out.append(job("Jobicy", i.get("jobTitle"), i.get("companyName"), i.get("url"),
                           location=i.get("jobGeo") or "", remote=True,
                           description=i.get("jobDescription") or i.get("jobExcerpt"),
                           posted=i.get("pubDate"), job_id=i.get("id"),
                           salary=salary_range(i.get("annualSalaryMin") or i.get("salaryMin"),
                                               i.get("annualSalaryMax") or i.get("salaryMax"),
                                               i.get("salaryCurrency"), "year")))
        time.sleep(1)
    return _keep(out)


def remote_ok(settings):
    data = _get("https://remoteok.com/api")
    return _keep(job("Remote OK", i.get("position"), i.get("company"), i.get("url"),
                     location=i.get("location") or "", remote=True,
                     description=i.get("description"), posted=i.get("date"), job_id=i.get("id"),
                     salary=salary_range(i.get("salary_min"), i.get("salary_max"), "USD", "year"))
                 for i in data if isinstance(i, dict) and i.get("position"))


def we_work_remotely(settings):
    out, seen = [], set()
    feeds = ["https://weworkremotely.com/remote-jobs.rss",
             "https://weworkremotely.com/categories/remote-customer-support-jobs.rss",
             "https://weworkremotely.com/categories/remote-management-and-finance-jobs.rss",
             "https://weworkremotely.com/categories/remote-sales-and-marketing-jobs.rss",
             "https://weworkremotely.com/categories/all-other-remote-jobs.rss"]
    for feed in feeds:
        try:
            root = ET.fromstring(_get(feed, kind="text"))
        except (requests.RequestException, ET.ParseError):
            continue
        for item in root.findall("./channel/item"):
            full = item.findtext("title") or ""
            link = item.findtext("link") or ""
            if ":" not in full or link in seen:
                continue
            seen.add(link)
            company, title = full.split(":", 1)
            out.append(job("We Work Remotely", title, company, link,
                           location=item.findtext("region") or "", remote=True,
                           description=item.findtext("description"),
                           posted=item.findtext("pubDate"), job_id=item.findtext("guid")))
    return _keep(out)


def remotejobs_org(settings):
    data = _get("https://remotejobs.org/api/v1/jobs")
    out = []
    for i in data.get("data") or []:
        company = i.get("company")
        company = company.get("name") if isinstance(company, dict) else company
        place = i.get("location")
        if isinstance(place, dict):
            place = place.get("name") or place.get("display_name") or ""
        out.append(job("RemoteJobs.org", i.get("title"), company, i.get("url") or i.get("job_url"),
                       location=place or "", remote=True, description=i.get("description"),
                       posted=i.get("posted_at"), job_id=i.get("id")))
    return _keep(out)


# ---------------------------------------------------------------- Indeed Greece
def indeed(settings):
    """Indeed has no free feed. The open-source JobSpy library reads the same search
    the Indeed phone app uses. It can stop working without notice; the run goes on."""
    from jobspy import scrape_jobs  # installed from requirements.txt

    def text(value):
        return "" if value is None or value != value else str(value)  # value != value: empty cell (NaN)

    seen, out = set(), []
    for keyword in settings["indeed_keywords"]:
        try:
            table = scrape_jobs(site_name=["indeed"], search_term=keyword, location=settings["indeed_location"],
                                country_indeed="Greece", results_wanted=int(settings["indeed_results_per_search"]),
                                hours_old=int(settings["indeed_hours_old"]), verbose=0)
        except Exception:  # noqa: BLE001
            continue
        for _, row in table.iterrows():
            if text(row.get("id")) in seen:
                continue
            seen.add(text(row.get("id")))
            remote = bool(row.get("is_remote")) if text(row.get("is_remote")) else False
            out.append(job("Indeed", text(row.get("title")), text(row.get("company")), text(row.get("job_url")),
                           location=text(row.get("location")), remote=remote,
                           restrictions=["Greece"] if remote else [],
                           description=text(row.get("description")), posted=text(row.get("date_posted")),
                           job_id=text(row.get("id")),
                           salary=salary_range(text(row.get("min_amount")), text(row.get("max_amount")),
                                               text(row.get("currency")),
                                               {"monthly": "month", "yearly": "year", "hourly": "hour"}
                                               .get(text(row.get("interval")), text(row.get("interval")))),
                           arrangement="Remote" if remote else ""))
        time.sleep(1)
    return _keep(out)


# ---------------------------------------------------------------- Jobfind.gr
def jobfind(settings):
    """Jobfind's own published RSS feed: the 100 newest ads in Greece, all professions.
    The feed gives no company name, so each ad is listed as "Jobfind ad" with its number."""
    response = requests.get("https://www.jobfind.gr/rss/rssjobfind_recentads.ashx", headers=UA, timeout=TIMEOUT)
    response.raise_for_status()
    root = ET.fromstring(response.content.decode("utf-8-sig").encode("utf-8"))
    out = []
    for item in root.findall("./channel/item"):
        title, link = clean(item.findtext("title")), (item.findtext("link") or "").strip()
        region = clean(item.findtext("region"))
        parts = [p.strip() for p in title.split(" - ")]
        places = []
        while len(parts) > 1 and (parts[-1] == region or parts[-1].isupper()) and len(places) < 2:
            places.insert(0, parts.pop())
        if region and region not in places:
            places.append(region)
        out.append(job("Jobfind", " - ".join(parts), f"Jobfind ad {link.rsplit('/', 1)[-1][:8]}", link,
                       location=", ".join(places + ["Greece"]), remote=False,
                       description=item.findtext("description"), posted=item.findtext("pubDate"),
                       job_id=link))
    return _keep(out)


# ---------------------------------------------------------------- Jooble (needs a free key)
def jooble(settings):
    """Jooble collects ads from many Greek job sites. Runs only when JOOBLE_API_KEY is set."""
    key = os.getenv("JOOBLE_API_KEY", "").strip()
    if not key:
        return []
    seen, out = set(), []
    for keyword in settings["jooble_keywords"]:
        try:
            response = requests.post(f"https://jooble.org/api/{key}", json={
                "keywords": keyword, "location": settings["jooble_location"], "page": "1"},
                headers=UA, timeout=TIMEOUT)
            if response.status_code == 429:  # the key's daily limit is used up: later searches would fail too
                break
            response.raise_for_status()
            rows = response.json().get("jobs") or []
        except (requests.RequestException, ValueError):
            continue
        for j in rows:
            if j.get("id") in seen:
                continue
            seen.add(j.get("id"))
            out.append(job("Jooble", j.get("title"), j.get("company") or f"Jooble ad ({j.get('source') or 'unknown site'})",
                           j.get("link"), location=j.get("location"), description=j.get("snippet"),
                           posted=j.get("updated"), job_id=j.get("id"), salary=j.get("salary") or ""))
        time.sleep(1)
    return _keep(out)


# ---------------------------------------------------------------- Adzuna (needs a free key)
ADZUNA_COUNTRY = {"de": ("Germany", "EUR"), "nl": ("Netherlands", "EUR"), "es": ("Spain", "EUR"),
                  "it": ("Italy", "EUR"), "at": ("Austria", "EUR"), "ch": ("Switzerland", "CHF"),
                  "fr": ("France", "EUR"), "be": ("Belgium", "EUR"), "pl": ("Poland", "PLN")}


def adzuna(settings):
    """Adzuna search in EU relocation countries (it does not cover Greece).
    Runs only when ADZUNA_APP_ID and ADZUNA_APP_KEY are set."""
    app_id, app_key = os.getenv("ADZUNA_APP_ID", "").strip(), os.getenv("ADZUNA_APP_KEY", "").strip()
    if not (app_id and app_key):
        return []
    seen, out = set(), []
    for country in settings["adzuna_countries"]:
        country = country.strip().lower()
        name, currency = ADZUNA_COUNTRY.get(country, ("", ""))
        # title searches, then full-text searches (e.g. "greek": jobs that ask for a Greek speaker)
        plans = [("title_only", k) for k in settings["adzuna_keywords"]]
        plans += [("what", k) for k in settings.get("adzuna_text_keywords") or []]
        for field, keyword in plans:
            try:
                data = _get(f"https://api.adzuna.com/v1/api/jobs/{country}/search/1",
                            {"app_id": app_id, "app_key": app_key, field: keyword, "results_per_page": 20,
                             "max_days_old": 7, "content-type": "application/json"})
            except (requests.RequestException, ValueError):
                continue
            for j in data.get("results") or []:
                if j.get("id") in seen:
                    continue
                seen.add(j.get("id"))
                low, high = j.get("salary_min"), j.get("salary_max")
                out.append(job("Adzuna", j.get("title"), (j.get("company") or {}).get("display_name"),
                               j.get("redirect_url"),
                               location=", ".join(x for x in ((j.get("location") or {}).get("display_name"), name) if x),
                               description=j.get("description"), posted=j.get("created"), job_id=j.get("id"),
                               salary=salary_range(low, high, currency, "year")
                               if j.get("salary_is_predicted") in ("0", 0) else ""))
            time.sleep(2)  # the free plan allows about 25 searches a minute
    return _keep(out)


# ---------------------------------------------------------------- Amazon (its own job site)
def amazon(settings):
    """amazon.jobs search. Each entry of amazon_searches is "words|country codes", e.g.
    "|GRC" (everything in Greece) or "account manager|ESP,IRL,LUX" (ISO 3-letter codes)."""
    seen, out = set(), []
    for entry in settings.get("amazon_searches") or []:
        words, _, codes = str(entry).partition("|")
        params = {"base_query": words.strip(), "result_limit": 50, "sort": "recent"}
        codes = [c.strip().upper() for c in codes.split(",") if c.strip()]
        if codes:
            params["normalized_country_code[]"] = codes
        try:
            data = _get("https://www.amazon.jobs/en/search.json", params)
        except (requests.RequestException, ValueError):
            continue
        for j in data.get("jobs") or []:
            if j.get("id") in seen or not j.get("job_path"):
                continue
            seen.add(j.get("id"))
            description = " \n".join(str(j.get(k) or "") for k in
                                     ("description", "basic_qualifications", "preferred_qualifications"))
            out.append(job("Amazon", j.get("title"), j.get("company_name") or "Amazon",
                           "https://www.amazon.jobs" + j["job_path"],
                           location=j.get("normalized_location") or j.get("location") or "",
                           description=description, posted=j.get("posted_date"), job_id=j.get("id")))
        time.sleep(1)
    return _keep(out)


# ---------------------------------------------------------------- EU agencies with offices in Greece
def eu_agencies(settings):
    """ENISA (EU Agency for Cybersecurity, Athens and Heraklion): open vacancies from its
    careers table, with the text of each vacancy page. Contract agent posts often accept
    experience in place of a degree."""
    if str(settings.get("eu_agencies", "yes")).strip().lower() not in ("yes", "true", "1"):
        return []
    base = "https://www.enisa.europa.eu"
    page = _get(f"{base}/careers", kind="text")
    out = []
    for row in re.findall(r'<tr class="career-item">(.*?)</tr>', page, flags=re.S):
        link = re.search(r'href="(/recruitment/vacancies/[^"]+)"[^>]*>(.*?)</a>', row, flags=re.S)
        if not link or not re.search(r"class='open'|class=\"open\"", row):
            continue
        cells = [clean(c) for c in re.findall(r"<td[^>]*>(.*?)</td>", row, flags=re.S)]
        closing = re.search(r'datetime="(\d{4}-\d{2}-\d{2})', row)
        url = base + link.group(1)
        text = ""
        try:
            body = _get(url, kind="text")
            main = re.search(r"<main.*?</main>", body, flags=re.S)
            text = clean((main.group(0) if main else body))[:6000]
        except requests.RequestException:
            pass
        kind = cells[2] if len(cells) > 2 else ""
        out.append(job("EU agencies", link.group(2), "ENISA (EU Agency for Cybersecurity)", url,
                       location="Athens, Greece", remote=False,
                       description=f"{kind} post, reference {cells[1] if len(cells) > 1 else ''}, "
                                   f"applications close {closing.group(1) if closing else 'see the ad'}.\n{text}",
                       job_id=url))
        time.sleep(0.5)
    return _keep(out)


SOURCES = [
    ("Jooble", jooble), ("Adzuna", adzuna),
    ("Indeed", indeed), ("Jobfind", jobfind),
    ("Workable", workable), ("Himalayas", himalayas), ("Jobicy", jobicy),
    ("Remotive", remotive), ("Arbeitnow", arbeitnow), ("Remote OK", remote_ok),
    ("We Work Remotely", we_work_remotely), ("RemoteJobs.org", remotejobs_org),
    ("Amazon", amazon), ("EU agencies", eu_agencies),
]


SOURCE_TIMES = {}  # seconds each source took in the last collect() (printed in the run log)


def collect(settings, only=None):
    """Run every source, several at once (each is a different website, so this only saves
    waiting time). Results keep the order of SOURCES. Returns (jobs, counts, errors)."""
    import time
    from concurrent.futures import ThreadPoolExecutor
    off = {str(n).strip().lower() for n in settings.get("sources_off") or []}
    todo = [(name, reader) for name, reader in SOURCES
            if not ((only and name not in only) or name.lower() in off)]

    def one(item):
        name, reader = item
        start = time.monotonic()
        try:
            return name, reader(settings), ""
        except Exception as exc:  # one broken feed must never stop the run
            return name, [], f"{type(exc).__name__}: {exc}"[:200]
        finally:
            SOURCE_TIMES[name] = round(time.monotonic() - start)

    jobs, counts, errors = [], {}, {}
    with ThreadPoolExecutor(max_workers=6) as pool:
        for name, found, error in pool.map(one, todo):
            counts[name] = len(found)
            jobs.extend(found)
            if error:
                errors[name] = error
    print("Sources (seconds):", dict(sorted(SOURCE_TIMES.items(), key=lambda kv: -kv[1])), flush=True)
    return jobs, counts, errors
