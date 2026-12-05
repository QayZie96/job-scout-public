"""One-off: find companies with Greek jobs on Personio, Teamtailor, Recruitee, BambooHR and
SmartRecruiters (board names from the Wayback Machine's URL index), and see how SmartCV pages work."""
import os, re, json, time, csv
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlparse
import requests

UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36"}
OUT = "research/ats-sweep-test"; os.makedirs(OUT, exist_ok=True)
GREEK = re.compile(r"\b(?:Greece|Athens|Athina|Thessaloniki|Heraklion|Patras|Piraeus|Hellas)\b|Αθήνα|Ελλάδα|Θεσσαλονίκη", re.I)
T0 = time.time(); log = []

def note(s):
    s = f"[{round((time.time()-T0)/60,1)}m] {s}"; print(s, flush=True); log.append(s)

def cdx(url, match="domain", limit=150000):
    try:
        r = requests.get("http://web.archive.org/cdx/search/cdx", params={"url": url, "matchType": match, "fl": "original",
                         "collapse": "urlkey", "limit": limit}, headers=UA, timeout=600)
        return r.text.split("\n") if r.ok else []
    except Exception as e:
        note(f"cdx {url}: {e}"); return []

def subdomains(lines, suffix):
    out = set()
    for u in lines:
        h = (urlparse(u if "://" in u else "http://" + u).hostname or "").lower()
        if h.endswith(suffix):
            s = h[: -len(suffix)].strip(".")
            if s and "." not in s and s not in ("www", "api", "app", "career", "careers"):
                out.add(s)
    return out

def firstpath(lines, host):
    out = set()
    for u in lines:
        p = urlparse(u if "://" in u else "http://" + u)
        if (p.hostname or "").lower() == host:
            seg = p.path.strip("/").split("/")[0]
            if seg and re.fullmatch(r"[A-Za-z0-9_.-]{2,80}", seg):
                out.add(seg)
    return out

ATS = {
    "Personio": (lambda: subdomains(cdx("jobs.personio.de"), ".jobs.personio.de") | subdomains(cdx("jobs.personio.com"), ".jobs.personio.com"),
                 lambda s: f"https://{s}.jobs.personio.de/xml"),
    "Teamtailor": (lambda: subdomains(cdx("teamtailor.com"), ".teamtailor.com"), lambda s: f"https://{s}.teamtailor.com/jobs.rss"),
    "Recruitee": (lambda: subdomains(cdx("recruitee.com"), ".recruitee.com"), lambda s: f"https://{s}.recruitee.com/api/offers/"),
    "BambooHR": (lambda: subdomains(cdx("bamboohr.com"), ".bamboohr.com"), lambda s: f"https://{s}.bamboohr.com/careers/list"),
    "SmartRecruiters": (lambda: firstpath(cdx("jobs.smartrecruiters.com/", "prefix"), "jobs.smartrecruiters.com"),
                        lambda s: f"https://api.smartrecruiters.com/v1/companies/{s}/postings?country=gr&limit=100"),
}
MAX = 5000
found = []

def check(args):
    ats, slug, url = args
    try:
        r = requests.get(url, headers=UA, timeout=20)
        if r.status_code != 200:
            return None
        if ats == "SmartRecruiters":
            n = (r.json() or {}).get("totalFound", 0)
        else:
            n = len(GREEK.findall(r.text))
        return (ats, slug, n) if n else None
    except Exception:
        return None

for ats, (boards, url) in ATS.items():
    slugs = sorted(boards())
    note(f"{ats}: {len(slugs)} boards in the index")
    with ThreadPoolExecutor(16) as pool:
        hits = [h for h in pool.map(check, [(ats, s, url(s)) for s in slugs[:MAX]]) if h]
    found += hits
    note(f"{ats}: {len(hits)} boards mention Greece/Athens")
    with open(f"{OUT}/found.csv", "w", newline="") as f:
        csv.writer(f).writerows([("ats", "board", "greek_mentions")] + sorted(found, key=lambda x: -x[2]))
    if time.time() - T0 > 70 * 60:
        note("time limit"); break

# SmartCV: which companies use it, and what a job page looks like
lines = cdx("apply.smartcv.co/", "prefix", 50000)
paths = [urlparse(u if "://" in u else "http://" + u).path for u in lines]
slugs = sorted({p.strip("/").split("/")[0] for p in paths if p.count("/") >= 2})
jobs = [p for p in paths if "/job/" in p]
note(f"SmartCV: {len(slugs)} companies, {len(jobs)} job URLs in the index: {slugs[:200]}")
with open(f"{OUT}/smartcv_paths.txt", "w") as f:
    f.write("\n".join(sorted(set(paths))[:5000]))
for i, p in enumerate(jobs[-3:]):
    try:
        r = requests.get("https://apply.smartcv.co" + p, headers=UA, timeout=30)
        with open(f"{OUT}/smartcv_job{i}.html", "w") as f:
            f.write(r.text[:300000])
        scripts = re.findall(r'src="([^"]+\.js[^"]*)"', r.text)
        note(f"SmartCV job page {p}: HTTP {r.status_code}, {len(r.text)} chars, scripts {scripts[:5]}, ld+json {'ld+json' in r.text}")
        for s in scripts[:3]:
            js = requests.get(s if s.startswith("http") else "https://apply.smartcv.co" + s, headers=UA, timeout=30).text
            apis = sorted(set(re.findall(r"[\"'`](/?(?:api|v\d)/[A-Za-z0-9_/{}$.-]{3,80})", js)))[:40]
            hosts = sorted(set(re.findall(r"https://[a-z0-9.-]+\.[a-z]{2,}", js)))[:20]
            note(f"  {s}: api paths {apis} hosts {hosts}")
    except Exception as e:
        note(f"SmartCV {p}: {e}")
with open(f"{OUT}/summary.md", "w") as f:
    f.write("\n".join(log) + "\n")
