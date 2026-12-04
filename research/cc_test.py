"""Test: how many companies hiring in Greece can we find by working backwards from hiring systems?

1. Ask the Common Crawl index (a free public web archive) for every URL it saw on each
   hiring system's job-board domain, and pull out the board names.
2. Read each board's public job feed once and count the jobs located in Greece.
Writes research/cc-test/greek_boards.csv and research/cc-test/summary.md.
"""
import csv, json, os, re, sys, threading, time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlparse, parse_qs
import requests

OUT = "research/cc-test"
COLLECTIONS = ["CC-MAIN-2026-47", "CC-MAIN-2026-43"]
DEADLINE = time.time() + float(os.getenv("BUDGET_MIN", "270")) * 60
CDX_SHARE = 0.30  # part of the time budget for step 1
UA = {"User-Agent": "JobScoutResearch/0.1 (one-off test; contact via github.com/QayZie96)"}
S = requests.Session(); S.headers.update(UA)

# (ATS, CDX query params, slug extractor)
def first_seg(u):
    p = urlparse(u).path.strip("/").split("/")
    return p[0] if p and p[0] else ""
def sub(u, suffix):
    h = (urlparse(u).hostname or "").lower()
    return h[: -len(suffix)].rstrip(".") if h.endswith(suffix) else ""
def gh(u):
    q = parse_qs(urlparse(u).query)
    if "for" in q: return q["for"][0]
    s = first_seg(u)
    return "" if s in ("embed", "v1") else s

PATTERNS = [
    ("Workable", {"url": "apply.workable.com/*"}, first_seg),
    ("Workable", {"url": "workable.com", "matchType": "domain"}, lambda u: sub(u, ".workable.com")),
    ("Greenhouse", {"url": "boards.greenhouse.io/*"}, gh),
    ("Greenhouse", {"url": "job-boards.greenhouse.io/*"}, gh),
    ("Greenhouse", {"url": "job-boards.eu.greenhouse.io/*"}, gh),
    ("Lever", {"url": "jobs.lever.co/*"}, first_seg),
    ("Lever", {"url": "jobs.eu.lever.co/*"}, first_seg),
    ("Ashby", {"url": "jobs.ashbyhq.com/*"}, first_seg),
    ("SmartRecruiters", {"url": "jobs.smartrecruiters.com/*"}, first_seg),
    ("SmartRecruiters", {"url": "careers.smartrecruiters.com/*"}, first_seg),
    ("Teamtailor", {"url": "teamtailor.com", "matchType": "domain"}, lambda u: sub(u, ".teamtailor.com")),
    ("Personio", {"url": "jobs.personio.de", "matchType": "domain"}, lambda u: sub(u, ".jobs.personio.de")),
    ("Personio", {"url": "jobs.personio.com", "matchType": "domain"}, lambda u: sub(u, ".jobs.personio.com")),
    ("Recruitee", {"url": "recruitee.com", "matchType": "domain"}, lambda u: sub(u, ".recruitee.com")),
    ("Breezy", {"url": "breezy.hr", "matchType": "domain"}, lambda u: sub(u, ".breezy.hr")),
]
SKIP = {"www", "apply", "jobs", "help", "resources", "app", "api", "careers", "career", "static", "assets",
        "blog", "status", "docs", "support", "developers", "partners", "cdn", "j", "embed", "login", "signup",
        "favicon.ico", "robots.txt", "sitemap.xml", "media", "images", "img", "info", "community", "career-page"}

def cdx(coll, params, timeout=90):
    for wait in (5, 20, 60, None):
        try:
            r = S.get(f"https://index.commoncrawl.org/{coll}-index", params=params, timeout=timeout)
            if r.status_code == 404: return ""  # no captures
            if r.status_code < 500 and r.status_code != 429:
                r.raise_for_status(); return r.text
        except requests.RequestException:
            pass
        if wait is None: raise RuntimeError("cdx failed")
        time.sleep(wait)

def collect_boards(log):
    boards = defaultdict(set)  # ats -> slugs
    stats = {}
    cdx_end = time.time() + (DEADLINE - time.time()) * CDX_SHARE
    for ats, q, ex in PATTERNS:
        for coll in COLLECTIONS:
            key = f"{ats} {q['url']} {coll}"
            try:
                n = json.loads(cdx(coll, {**q, "showNumPages": "true", "output": "json"}) or '{"pages":0}').get("pages", 0)
            except Exception as e:
                stats[key] = f"error {e}"; continue
            done = 0
            for page in range(n):
                if time.time() > cdx_end: break
                try:
                    text = cdx(coll, {**q, "fl": "url", "page": page})
                except Exception:
                    continue
                for line in text.splitlines():
                    s = (ex(line.strip()) or "").lower().strip()
                    s = re.sub(r"[?#].*", "", s)
                    if s and s not in SKIP and re.fullmatch(r"[a-z0-9][a-z0-9._%-]{1,80}", s):
                        boards[ats].add(s)
                done += 1
                time.sleep(1)
            stats[key] = f"{done}/{n} index pages"
            log(f"{key}: {done}/{n} pages, {len(boards[ats])} {ats} boards so far")
    return boards, stats

GREEK = re.compile(r"\b(greece|hellas|hellenic republic|athens|athina|thessaloniki|piraeus|heraklion|"
                   r"iraklio|patras|larissa|ioannina|chania|volos|marousi|maroussi|chalandri|halandri|kifisia|"
                   r"kifissia|glyfada|attica|attiki|kallithea|nea smyrni|alimos|peristeri|koropi|spata)\b|"
                   r"ελλάδα|ελλαδα|αθήνα|αθηνα|θεσσαλονίκη|θεσσαλονικη|πειραιάς|ηράκλειο|πάτρα", re.I)

_last, _lock = {}, threading.Lock()
PACE = {"workable.com": 0.6, "smartrecruiters.com": 0.3, "lever.co": 0.2, "greenhouse.io": 0.1,
        "ashbyhq.com": 0.2, "teamtailor.com": 0.2, "personio": 0.2, "recruitee.com": 0.2, "breezy.hr": 0.2}
def get(url, kind="json"):
    host = urlparse(url).hostname or ""
    key = next((k for k in PACE if k in host), host)
    for wait in (3, 10, None):
        with _lock:
            t = max(time.time(), _last.get(key, 0) + PACE.get(key, 0.2)); _last[key] = t
        time.sleep(max(0, t - time.time()))
        r = S.get(url, timeout=25)
        if r.status_code in (429, 503) and wait:
            time.sleep(wait); continue
        r.raise_for_status()
        return r.json() if kind == "json" else r.text

def jobs_of(ats, b):
    """[(title, location text)]"""
    if ats == "Greenhouse":
        d = get(f"https://boards-api.greenhouse.io/v1/boards/{b}/jobs")
        return [(j.get("title", ""), (j.get("location") or {}).get("name", "")) for j in d.get("jobs") or []]
    if ats == "Lever":
        try: d = get(f"https://api.lever.co/v0/postings/{b}?mode=json")
        except Exception: d = get(f"https://api.eu.lever.co/v0/postings/{b}?mode=json")
        return [(j.get("text", ""), " | ".join([(j.get("categories") or {}).get("location") or ""] +
                 ((j.get("categories") or {}).get("allLocations") or []) + [j.get("country") or ""])) for j in d or []]
    if ats == "Ashby":
        d = get(f"https://api.ashbyhq.com/posting-api/job-board/{b}")
        out = []
        for j in d.get("jobs") or []:
            locs = [j.get("location") or ""] + [x.get("location", "") for x in j.get("secondaryLocations") or []]
            addr = ((j.get("address") or {}).get("postalAddress") or {})
            out.append((j.get("title", ""), " | ".join(locs + [addr.get("addressCountry") or ""])))
        return out
    if ats == "Workable":
        d = get(f"https://apply.workable.com/api/v1/widget/accounts/{b}")
        out = []
        for j in d.get("jobs") or []:
            locs = [j.get("country") or "", j.get("city") or "", j.get("state") or ""]
            for l in j.get("locations") or []:
                locs += [l.get("country") or "", l.get("city") or "", "Greece" if l.get("countryCode") == "GR" else ""]
            out.append((j.get("title", ""), " | ".join(x for x in locs if x)))
        return out
    if ats == "SmartRecruiters":
        d = get(f"https://api.smartrecruiters.com/v1/companies/{b}/postings?limit=100")
        return [(j.get("name", ""), " | ".join(filter(None, [(j.get("location") or {}).get("city"),
                 (j.get("location") or {}).get("country"),
                 "Greece" if ((j.get("location") or {}).get("country") or "").lower() == "gr" else ""])))
                for j in d.get("content") or []]
    if ats == "Recruitee":
        d = get(f"https://{b}.recruitee.com/api/offers/")
        return [(j.get("title", ""), " | ".join(filter(None, [j.get("location"), j.get("country"), j.get("city")])))
                for j in d.get("offers") or []]
    if ats == "Breezy":
        d = get(f"https://{b}.breezy.hr/json")
        return [(j.get("name", ""), " | ".join(filter(None, [((j.get("location") or {}).get("name")),
                 (((j.get("location") or {}).get("country") or {}).get("name"))]))) for j in d or []]
    if ats == "Teamtailor":
        t = get(f"https://{b}.teamtailor.com/jobs.rss", kind="text")
        items = re.findall(r"<item>(.*?)</item>", t, flags=re.S)
        return [((re.search(r"<title>(.*?)</title>", i, re.S) or [None, ""])[1],
                 " | ".join(re.findall(r"<tt:(?:city|country|name)>(.*?)</tt:", i))) for i in items]
    if ats == "Personio":
        for dom in ("jobs.personio.de", "jobs.personio.com"):
            try:
                t = get(f"https://{b}.{dom}/xml", kind="text"); break
            except Exception:
                t = ""
        return [((re.search(r"<name>(.*?)</name>", p, re.S) or [None, ""])[1],
                 " | ".join(re.findall(r"<office>(.*?)</office>", p))) for p in re.findall(r"<position>(.*?)</position>", t, re.S)]
    return []

def main():
    os.makedirs(OUT, exist_ok=True)
    logf = open(f"{OUT}/log.txt", "w")
    def log(m):
        print(m, flush=True); logf.write(m + "\n"); logf.flush()
    boards, stats = collect_boards(log)
    known = set()
    try:
        for row in csv.DictReader(open("data/extra_companies.csv")):
            known.add(re.sub(r"[^a-z0-9]", "", row["Company"].lower()))
    except Exception:
        pass
    extra = os.getenv("KNOWN_CSV")
    if extra and os.path.exists(extra):
        for row in csv.DictReader(open(extra)):
            known.add(re.sub(r"[^a-z0-9]", "", row["Company"].lower()))
    items = [(a, b) for a in boards for b in sorted(boards[a])]
    log(f"Checking {len(items)} boards")
    res, checked = [], defaultdict(lambda: [0, 0, 0, 0])  # found, checked, live, greek

    def one(item):
        a, b = item
        if time.time() > DEADLINE - 300: return a, b, None, "skipped (time)"
        try:
            return a, b, jobs_of(a, b), ""
        except Exception as e:
            return a, b, None, type(e).__name__
    with ThreadPoolExecutor(max_workers=24) as pool:
        for i, (a, b, js, err) in enumerate(pool.map(one, items)):
            c = checked[a]; c[0] += 1
            if err.startswith("skipped"): continue
            c[1] += 1
            if not js: continue
            c[2] += 1
            g = [(t, l) for t, l in js if GREEK.search(l or "")]
            if g:
                c[3] += 1
                res.append({"ats": a, "board": b, "greek_jobs": len(g), "all_jobs": len(js),
                            "in_current_list": "yes" if re.sub(r"[^a-z0-9]", "", b) in known else "no",
                            "example_title": g[0][0][:90], "example_location": g[0][1][:90]})
            if i % 1000 == 0:
                log(f"{i}/{len(items)} checked, {len(res)} boards with Greek jobs")
    res.sort(key=lambda r: -r["greek_jobs"])
    with open(f"{OUT}/greek_boards.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(res[0].keys()) if res else ["ats"]); w.writeheader(); w.writerows(res)
    lines = ["# Common Crawl test results", "", "| Hiring system | Boards found | Boards read | Boards with open jobs | Boards with jobs in Greece | Jobs in Greece |",
             "| --- | --- | --- | --- | --- | --- |"]
    for a in sorted(checked, key=lambda a: -checked[a][3]):
        c = checked[a]
        lines.append(f"| {a} | {c[0]} | {c[1]} | {c[2]} | {c[3]} | {sum(r['greek_jobs'] for r in res if r['ats']==a)} |")
    new = [r for r in res if r["in_current_list"] == "no"]
    lines += ["", f"Total boards with Greek jobs: {len(res)}; not obviously in the current list: {len(new)}; "
              f"jobs in Greece: {sum(r['greek_jobs'] for r in res)}.", "", "## Index coverage", ""] + \
             [f"- {k}: {v}" for k, v in stats.items()]
    open(f"{OUT}/summary.md", "w").write("\n".join(lines) + "\n")
    log("\n".join(lines))

if __name__ == "__main__":
    main()
