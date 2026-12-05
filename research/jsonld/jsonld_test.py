"""JobPosting test: for companies in the current list that have no hiring-system feed, can we read
their job ads straight from their own careers pages, using schema.org JobPosting markup
(the markup Google for Jobs reads)?

1. Run Job Scout's detector on every company in research/known_companies.csv.
2. For each company with no feed: open its careers pages (English and Greek paths), plus up to
   12 job-looking links found there, and collect JobPosting JSON-LD blocks. robots.txt is respected.
Writes research/jsonld-test/: summary.md, results.csv, log.txt.
"""
import csv, json, os, re, sys, time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from urllib import robotparser
from urllib.parse import urljoin, urlparse

import requests

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "lists"))
from scout.ats import detect_many  # noqa: E402

OUT = "research/jsonld-test"
os.makedirs(OUT, exist_ok=True)
UA = "JobScoutResearch/0.4 (one-off test)"
H = {"User-Agent": UA, "Accept-Language": "el,en;q=0.8"}
logf = open(f"{OUT}/log.txt", "w")


def log(m):
    print(m, flush=True); logf.write(str(m) + "\n"); logf.flush()


PATHS = ["/careers", "/jobs", "/career", "/en/careers", "/el/careers", "/karieres", "/el/karieres", "/kariera",
         "/theseis-ergasias", "/el/theseis-ergasias", "/ergasia", "/join-us", "/work-with-us", "/about/careers",
         "/company/careers", "/en/career", "/el/career", ""]
LINK_RE = re.compile(r"job|career|vacanc|position|opening|karier|thesei|ergasi|θέσ|θεσ|καριέρ|εργασ", re.I)
LD_RE = re.compile(r'<script[^>]+application/ld\+json[^>]*>(.*?)</script>', re.S | re.I)
ROBOTS = {}


def can(url):
    p = urlparse(url); key = f"{p.scheme}://{p.netloc}"
    if key not in ROBOTS:
        rp = robotparser.RobotFileParser()
        try:
            r = requests.get(key + "/robots.txt", headers=H, timeout=10)
            rp.parse(r.text.splitlines() if r.status_code == 200 else [])
        except Exception:
            rp.parse([])
        ROBOTS[key] = rp
    return ROBOTS[key].can_fetch(UA, url)


def postings(html):
    out = []
    for block in LD_RE.findall(html):
        try:
            data = json.loads(block.strip())
        except Exception:
            continue
        stack = [data]
        while stack:
            d = stack.pop()
            if isinstance(d, list):
                stack += d
            elif isinstance(d, dict):
                t = d.get("@type")
                if t == "JobPosting" or (isinstance(t, list) and "JobPosting" in t):
                    loc = json.dumps(d.get("jobLocation") or d.get("applicantLocationRequirements") or "", ensure_ascii=False)
                    out.append({"title": str(d.get("title") or "")[:120], "loc": loc[:200]})
                stack += [v for v in d.values() if isinstance(v, (list, dict))]
    return out


def check(company):
    name, site = company
    root = (site if "//" in site else f"https://{site}").rstrip("/")
    seen_pages, found, robots_block, job_links = 0, {}, 0, set()
    careers_hit = ""
    for path in PATHS:
        url = root + path
        if not can(url):
            robots_block += 1; continue
        try:
            r = requests.get(url, headers=H, timeout=12)
        except requests.RequestException:
            continue
        seen_pages += 1
        if r.status_code >= 400 or "html" not in r.headers.get("content-type", ""):
            continue
        for p in postings(r.text):
            found[p["title"]] = p
        if path and not careers_hit:
            careers_hit = r.url
        for href in re.findall(r'href=["\']([^"\'#]+)', r.text):
            u = urljoin(r.url, href)
            if urlparse(u).netloc.endswith(urlparse(root).netloc.replace("www.", "")) and LINK_RE.search(urlparse(u).path):
                job_links.add(u)
        if careers_hit and path:
            break
    for u in list(job_links)[:12]:
        if not can(u):
            continue
        try:
            r = requests.get(u, headers=H, timeout=12)
        except requests.RequestException:
            continue
        for p in postings(r.text):
            found[p["title"]] = p
    gr = sum(1 for p in found.values() if re.search(r"GR|Greece|Ελλάδα|Athens|Αθήνα|Thessaloniki", p["loc"]))
    return {"company": name, "website": site, "careers_page": careers_hit, "job_links": len(job_links),
            "postings": len(found), "postings_greece": gr, "robots_blocked": robots_block,
            "sample": "; ".join(list(found)[:3])}


def main():
    rows = [(r["Company"].strip(), r["Website"].strip()) for r in csv.DictReader(open("research/known_companies.csv", encoding="utf-8"))]
    rows = [r for r in rows if r[1] and "not provided" not in r[1].lower()]
    log(f"{len(rows)} companies with a website")
    t0 = time.time()
    det = detect_many([(n, w, "") for n, w in rows], workers=12)
    nofeed = [r for r, d in zip(rows, det) if not str(d[2]).startswith("OK")]
    log(f"detector: {len(rows) - len(nofeed)} with a feed, {len(nofeed)} without ({(time.time()-t0)/60:.1f} min)")
    with ThreadPoolExecutor(max_workers=12) as pool:
        res = list(pool.map(check, nofeed))
    with open(f"{OUT}/results.csv", "w", newline="") as f:
        w = csv.DictWriter(f, list(res[0].keys())); w.writeheader(); w.writerows(sorted(res, key=lambda r: -r["postings"]))
    has = [r for r in res if r["postings"]]
    lines = ["# JobPosting markup test", "",
             f"- Companies in the list with a website: {len(rows)}",
             f"- With a hiring-system feed (detector): {len(rows) - len(nofeed)}",
             f"- Without a feed: {len(nofeed)}",
             f"- Of those, careers page found: {sum(1 for r in res if r['careers_page'])}",
             f"- Of those, with JobPosting markup: **{len(has)}** companies, {sum(r['postings'] for r in has)} ads "
             f"({sum(r['postings_greece'] for r in has)} marked as in Greece)",
             f"- Pages skipped because robots.txt forbids them: {sum(r['robots_blocked'] for r in res)}",
             f"- Took {(time.time()-t0)/60:.1f} minutes", "", "## Companies with markup", ""]
    for r in sorted(has, key=lambda r: -r["postings"]):
        lines.append(f"- {r['company']} ({r['website']}): {r['postings']} ads, {r['postings_greece']} in Greece. e.g. {r['sample'][:150]}")
    lines += ["", "## Detector result by hiring system", "", str(dict(Counter(d[0] for d in det if str(d[2]).startswith('OK'))))]
    open(f"{OUT}/summary.md", "w").write("\n".join(lines) + "\n")
    log("\n".join(lines))


if __name__ == "__main__":
    main()
