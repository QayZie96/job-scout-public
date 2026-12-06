"""Slow, resumable harvest of company names from the Wayback Machine's URL index, one index page at a
time, then a check of each company's own job feed for Greek jobs. Progress is saved after every page,
so a later run continues where this one stopped."""
import os, re, json, time, csv
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlparse
import requests

UA = {"User-Agent": "job-scout research (one-off company list; contact via GitHub QayZie96/job-scout-public)"}
OUT = "research/ats-names"; os.makedirs(OUT, exist_ok=True)
PROGRESS = f"{OUT}/progress.json"
GAP, LIMIT_MIN = 12, 320  # seconds between index pages; minutes before saving and stopping
GREEK = re.compile(r"\b(?:Greece|Athens|Athina|Thessaloniki|Heraklion|Patras|Piraeus|Hellas)\b|Αθήνα|Ελλάδα|Θεσσαλονίκη", re.I)
T0 = time.time()
prog = json.load(open(PROGRESS)) if os.path.exists(PROGRESS) else {}

def note(s):
    line = f"[{round((time.time() - T0) / 60, 1)}m] {s}"; print(line, flush=True)
    open(f"{OUT}/log.txt", "a").write(line + "\n")

def save():
    json.dump(prog, open(PROGRESS, "w"), indent=1)

def host_slug(u, suffix):
    h = (urlparse(u if "://" in u else "http://" + u).hostname or "").lower()
    s = h[: -len(suffix)].strip(".") if h.endswith(suffix) else ""
    return s if s and "." not in s and s not in ("www", "api", "app", "career", "careers") else ""

def path_slug(u, host):
    p = urlparse(u if "://" in u else "http://" + u)
    seg = p.path.strip("/").split("/")[0] if (p.hostname or "").lower() == host else ""
    return seg if re.fullmatch(r"[A-Za-z0-9_.-]{2,80}", seg or "") else ""

TARGETS = {  # name: (index query, match type, how to read a company name, feed URL)
    "SmartCV": ("apply.smartcv.co", "domain", lambda u: path_slug(u, "apply.smartcv.co"), lambda s: f"https://apply.smartcv.co/{s}/"),
    "Recruitee": ("recruitee.com", "domain", lambda u: host_slug(u, ".recruitee.com"), lambda s: f"https://{s}.recruitee.com/api/offers/"),
    "Teamtailor": ("teamtailor.com", "domain", lambda u: host_slug(u, ".teamtailor.com"), lambda s: f"https://{s}.teamtailor.com/jobs.rss"),
    "SmartRecruiters": ("jobs.smartrecruiters.com/", "prefix", lambda u: path_slug(u, "jobs.smartrecruiters.com"),
                        lambda s: f"https://api.smartrecruiters.com/v1/companies/{s}/postings?country=gr&limit=100"),
    "Personio": ("jobs.personio.de", "domain", lambda u: host_slug(u, ".jobs.personio.de"), lambda s: f"https://{s}.jobs.personio.de/xml"),
    "BambooHR": ("bamboohr.com", "domain", lambda u: host_slug(u, ".bamboohr.com"), lambda s: f"https://{s}.bamboohr.com/careers/list"),
}

for name, (query, match, slug_of, _) in TARGETS.items():
    p = prog.setdefault(name, {"page": 0, "done": False, "fails": 0})
    names_file = f"{OUT}/{name}.txt"
    names = set(open(names_file).read().split()) if os.path.exists(names_file) else set()
    while not p["done"] and time.time() - T0 < LIMIT_MIN * 60:
        try:
            r = requests.get("http://web.archive.org/cdx/search/cdx", headers=UA, timeout=240,
                             params={"url": query, "matchType": match, "fl": "original", "collapse": "urlkey", "page": p["page"]})
            ok = r.status_code == 200 and not r.text.lstrip().startswith("<")
        except requests.RequestException as e:
            ok, r = False, None
        if not ok:
            p["fails"] += 1
            wait = min(600, 30 * 2 ** min(p["fails"], 5))
            note(f"{name} page {p['page']}: refused ({getattr(r, 'status_code', 'error')}), waiting {wait}s")
            save(); time.sleep(wait); continue
        p["fails"] = 0
        lines = [l for l in r.text.split("\n") if l.strip()]
        if not lines:
            p["done"] = True; note(f"{name}: index finished at page {p['page']}, {len(names)} companies")
        else:
            names |= {s for s in map(slug_of, lines) if s}
            p["page"] += 1
            if p["page"] % 10 == 0:
                note(f"{name}: page {p['page']}, {len(names)} companies so far")
        open(names_file, "w").write("\n".join(sorted(names)) + "\n"); save()
        time.sleep(GAP)

# check the feeds of names not checked yet
def check(args):
    ats, slug, url = args
    try:
        r = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=20)
        if r.status_code == 429:
            time.sleep(15); r = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=20)
        if r.status_code != 200:
            return ats, slug, r.status_code, 0
        if ats == "SmartRecruiters":
            return ats, slug, 200, (r.json() or {}).get("totalFound", 0)
        if ats == "SmartCV":
            return ats, slug, 200, len(set(re.findall(rf"/{re.escape(slug)}/job/([a-z0-9]+)", r.text, re.I)))
        return ats, slug, 200, len(GREEK.findall(r.text))
    except Exception:
        return ats, slug, 0, 0

checked_file = f"{OUT}/checked.csv"
checked = {(row[0], row[1]) for row in csv.reader(open(checked_file))} if os.path.exists(checked_file) else set()
for name, (_, _, _, feed) in TARGETS.items():
    if not os.path.exists(f"{OUT}/{name}.txt"):
        continue
    todo = [s for s in open(f"{OUT}/{name}.txt").read().split() if (name, s) not in checked]
    for start in range(0, len(todo), 500):
        if time.time() - T0 > (LIMIT_MIN + 25) * 60:
            break
        with ThreadPoolExecutor(8) as pool:
            rows = list(pool.map(check, [(name, s, feed(s)) for s in todo[start:start + 500]]))
        with open(checked_file, "a", newline="") as f:
            csv.writer(f).writerows(rows)
        hits = sum(1 for r in rows if r[3])
        note(f"{name}: checked {start + len(rows)} of {len(todo)}, {hits} with Greek mentions in this batch")
rows = [r for r in csv.reader(open(checked_file)) if r[3] not in ("0", "")] if os.path.exists(checked_file) else []
with open(f"{OUT}/greek.csv", "w", newline="") as f:
    csv.writer(f).writerows([("ats", "board", "http", "greek_mentions")] + sorted(rows, key=lambda r: -int(r[3])))
note(f"done for now: {len(rows)} boards mention Greece; progress {json.dumps(prog)}")
