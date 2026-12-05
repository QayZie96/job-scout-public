"""Second test, after the first run found that Common Crawl gave few boards.
A. Workable's public job search for Greece, paged and run for many words: every company hiring in Greece on Workable.
B. Common Crawl again, but with a fixed time share per hiring system and sample lines logged, to see what it holds.
Writes research/cc-test2/."""
import csv, json, os, re, time
from collections import defaultdict
from urllib.parse import urlparse
import requests

OUT = "research/cc-test2"
S = requests.Session(); S.headers.update({"User-Agent": "JobScoutResearch/0.2 (one-off test)"})
os.makedirs(OUT, exist_ok=True)
logf = open(f"{OUT}/log.txt", "w")
def log(m):
    print(m, flush=True); logf.write(str(m) + "\n"); logf.flush()

def known_names():
    k = set()
    for row in csv.DictReader(open("research/known_companies.csv")):
        k.add(re.sub(r"[^a-z0-9]", "", row["Company"].lower()))
    return k
def norm(n): return re.sub(r"[^a-z0-9]", "", (n or "").lower())

# ---------------- A. Workable search
WORDS = ["", "manager", "engineer", "developer", "sales", "marketing", "accountant", "finance", "hr", "analyst",
         "customer", "support", "operations", "assistant", "administrator", "designer", "data", "it", "logistics",
         "warehouse", "driver", "technician", "nurse", "pharmacist", "doctor", "teacher", "chef", "cook", "waiter",
         "hotel", "reception", "store", "retail", "cashier", "officer", "legal", "lawyer", "procurement",
         "quality", "production", "mechanical", "electrical", "civil", "architect", "intern", "junior", "senior",
         "director", "specialist", "consultant", "coordinator", "executive", "representative", "agent",
         "πωλήσεων", "λογιστής", "υπάλληλος", "οδηγός", "τεχνικός", "μηχανικός", "γραμματέας", "αποθήκη", "μάγειρας",
         "σερβιτόρος", "ταμίας", "πωλητής", "νοσηλευτής", "φαρμακοποιός", "εξυπηρέτηση", "διοικητικός"]
LOCS = ["Greece", "Athens, Greece", "Thessaloniki, Greece", "Heraklion, Greece", "Patras, Greece"]

def workable_harvest(minutes=45):
    end = time.time() + minutes * 60
    companies = defaultdict(lambda: {"jobs": set(), "cities": set(), "slug": ""})
    calls = 0; sample_done = False
    for loc in LOCS:
        for w in WORDS:
            token, pages = None, 0
            while time.time() < end and pages < 30:
                params = {"location": loc}
                if w: params["query"] = w
                if token: params["pageToken"] = token
                try:
                    r = S.get("https://jobs.workable.com/api/v1/jobs", params=params, timeout=30); calls += 1
                    if r.status_code == 429: time.sleep(20); continue
                    r.raise_for_status(); d = r.json()
                except Exception as e:
                    log(f"workable error {loc}/{w}: {e}"); break
                if not sample_done:
                    log("sample keys: " + json.dumps({k: (v if k != "jobs" else None) for k, v in d.items()})[:600])
                    if d.get("jobs"):
                        j0 = d["jobs"][0]; log("sample job company: " + json.dumps(j0.get("company"))[:400])
                        log("sample job location: " + json.dumps(j0.get("location"))[:300] + " url " + str(j0.get("url")))
                    sample_done = True
                for j in d.get("jobs") or []:
                    loc_ = j.get("location") or {}
                    if (loc_.get("countryName") or "").lower() not in ("greece", "ελλάδα") and "gr" != (loc_.get("countryCode") or "").lower():
                        continue
                    c = j.get("company") or {}
                    name = c.get("title") or c.get("name") or ""
                    e = companies[name]
                    e["jobs"].add(j.get("id")); e["cities"].add(loc_.get("city") or "")
                    m = re.search(r"apply\.workable\.com/([^/]+)", json.dumps(j))
                    if m: e["slug"] = m.group(1)
                    for k in ("url", "website", "slug", "subdomain"):
                        if c.get(k) and not e.get(k): e[k] = c.get(k)
                token = d.get("nextPageToken") or d.get("next_page_token") or d.get("nextPage")
                pages += 1
                time.sleep(0.5)
                if not token: break
        log(f"after {loc}: {len(companies)} companies, {sum(len(v['jobs']) for v in companies.values())} jobs, {calls} calls")
    return companies, calls

# ---------------- B. Common Crawl, fair share per system
PAT = [("Workable", "apply.workable.com/*"), ("Greenhouse", "job-boards.greenhouse.io/*"), ("Greenhouse", "boards.greenhouse.io/*"),
       ("Lever", "jobs.lever.co/*"), ("Ashby", "jobs.ashbyhq.com/*"), ("SmartRecruiters", "jobs.smartrecruiters.com/*"),
       ("Teamtailor", "*.teamtailor.com"), ("Personio", "*.jobs.personio.de"), ("Recruitee", "*.recruitee.com")]
def cc_probe(per_pattern_min=3):
    coll = "CC-MAIN-2026-47"; out = {}
    for ats, url in PAT:
        q = {"url": url[2:], "matchType": "domain"} if url.startswith("*.") else {"url": url}
        end = time.time() + per_pattern_min * 60
        urls, pages, t0 = 0, 0, time.time()
        boards = set()
        try:
            n = json.loads(S.get(f"https://index.commoncrawl.org/{coll}-index", params={**q, "showNumPages": "true", "output": "json"}, timeout=120).text).get("pages", 0)
        except Exception as e:
            log(f"cc {url}: pages error {e}"); continue
        while pages < n and time.time() < end:
            try:
                r = S.get(f"https://index.commoncrawl.org/{coll}-index", params={**q, "fl": "url,status", "output": "json", "page": pages}, timeout=180)
                lines = r.text.splitlines()
            except Exception as e:
                log(f"cc {url} page {pages}: {e}"); break
            if pages == 0:
                log(f"cc {url}: HTTP {r.status_code}, first lines: {lines[:3]}")
            for ln in lines:
                try: rec = json.loads(ln)
                except Exception: continue
                urls += 1
                u = urlparse(rec.get("url", ""))
                host, seg = u.hostname or "", (u.path.strip("/").split("/") or [""])[0]
                b = host.split(".")[0] if url.startswith("*.") else seg
                if b and b not in ("www", "embed", "robots.txt", "api", "j"): boards.add(b.lower())
            pages += 1
        secs = (time.time() - t0) / max(pages, 1)
        out[ats + " " + url] = {"index_pages": n, "pages_read": pages, "urls": urls, "boards": len(boards), "secs_per_page": round(secs)}
        log(f"cc {url}: {out[ats + ' ' + url]}")
    return out

def main():
    known = known_names()
    comp, calls = workable_harvest()
    rows = []
    for name, e in comp.items():
        rows.append({"company": name, "greek_jobs": len(e["jobs"]), "cities": "; ".join(sorted(x for x in e["cities"] if x))[:80],
                     "workable_account": e.get("slug") or e.get("subdomain") or "", "website": e.get("website") or e.get("url") or "",
                     "in_current_list": "yes" if norm(name) in known else "no"})
    rows.sort(key=lambda r: -r["greek_jobs"])
    with open(f"{OUT}/workable_greece_companies.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()) if rows else ["company"]); w.writeheader(); w.writerows(rows)
    cc = cc_probe()
    new = [r for r in rows if r["in_current_list"] == "no"]
    s = ["# Test 2 results", "",
         f"Workable search for Greece: {len(rows)} companies with {sum(r['greek_jobs'] for r in rows)} jobs in Greece, "
         f"{len(new)} not obviously in the current list ({calls} search calls).", "",
         "Companies by number of jobs in Greece: " + ", ".join(f"{k}: {v}" for k, v in [
            ("1", sum(1 for r in rows if r['greek_jobs'] == 1)), ("2-4", sum(1 for r in rows if 2 <= r['greek_jobs'] <= 4)),
            ("5-19", sum(1 for r in rows if 5 <= r['greek_jobs'] <= 19)), ("20+", sum(1 for r in rows if r['greek_jobs'] >= 20))]),
         "", "## Common Crawl probe (latest crawl, 3 minutes per system)", "",
         "| Pattern | Index pages | Pages read | URLs | Boards | Seconds per page |", "| --- | --- | --- | --- | --- | --- |"]
    s += [f"| {k} | {v['index_pages']} | {v['pages_read']} | {v['urls']} | {v['boards']} | {v['secs_per_page']} |" for k, v in cc.items()]
    open(f"{OUT}/summary.md", "w").write("\n".join(s) + "\n"); log("\n".join(s))

if __name__ == "__main__":
    main()
