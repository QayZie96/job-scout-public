"""Board scan: read every Greenhouse, Lever and Ashby board in the LastRound AI ATS Company Directory
(CC BY 4.0, https://datahub.io/lastroundai-hiring-data/lastroundai-hiring-data/ats-directory)
and keep the companies with jobs located in Greece. Writes research/boards-test/."""
import csv, io, os, re, sys, time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import requests

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "lists"))
from scout.extract import country  # noqa: E402

OUT = "research/boards-test"; os.makedirs(OUT, exist_ok=True)
SRC = "https://datahub.io/lastroundai-hiring-data/lastroundai-hiring-data/_r/-/ats-directory/lastroundai-ats-company-directory-2026-08.csv"
H = {"User-Agent": "JobScoutResearch/0.5 (one-off test)"}
logf = open(f"{OUT}/log.txt", "w")
def log(m): print(m, flush=True); logf.write(str(m) + "\n"); logf.flush()

US = re.compile(r"\b(OH|Ohio|TX|Texas|GA|Georgia, US|United States|USA|Tennessee|TN|Alabama|AL|Wisconsin|WI|Ontario)\b")
def greek(loc): return bool(loc) and not US.search(loc) and "Greece" in country(loc)
def euremote(loc): return bool(re.search(r"remote", loc or "", re.I)) and country(loc) in ("Europe", "Worldwide")

def norm(n): return re.sub(r"[^a-z0-9]", "", re.sub(r"\b(inc|ltd|llc|gmbh|sa|group|hellas|greece)\b", "", (n or "").lower()))
KNOWN = {norm(r["Company"]) for r in csv.DictReader(open("research/known_companies.csv", encoding="utf-8"))}

def locations(ats, slug):
    if ats == "greenhouse":
        d = requests.get(f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs", headers=H, timeout=25).json()
        return [(j.get("location") or {}).get("name") or "" for j in d.get("jobs") or []]
    if ats == "lever":
        out = []
        for host in ("api.lever.co", "api.eu.lever.co"):
            r = requests.get(f"https://{host}/v0/postings/{slug}?mode=json", headers=H, timeout=25)
            if r.status_code == 200 and isinstance(r.json(), list):
                for j in r.json():
                    c = j.get("categories") or {}
                    out.append(", ".join([c.get("location") or ""] + (c.get("allLocations") or [])))
                return out
        return out
    if ats == "ashby":
        d = requests.get(f"https://api.ashbyhq.com/posting-api/job-board/{slug}", headers=H, timeout=25).json()
        return [", ".join([j.get("location") or ""] + [s.get("location", "") for s in j.get("secondaryLocations") or []])
                for j in d.get("jobs") or [] if j.get("isListed") is not False]
    return []

def one(row):
    ats, slug, name = row["ats_vendor"].strip().lower(), row["board_slug"].strip(), row["company_name"].strip()
    try:
        locs = locations(ats, slug)
    except Exception as e:
        return {"ats": ats, "slug": slug, "name": name, "jobs": -1, "greece": 0, "eu_remote": 0, "err": type(e).__name__}
    return {"ats": ats, "slug": slug, "name": name, "jobs": len(locs), "greece": sum(map(greek, locs)),
            "eu_remote": sum(map(euremote, locs)), "err": "", "sample": "; ".join(sorted({l for l in locs if greek(l)}))[:150]}

def main():
    t0 = time.time()
    rows = list(csv.DictReader(io.StringIO(requests.get(SRC, headers=H, timeout=120).text)))
    log(f"{len(rows)} boards in the directory: {dict(Counter(r['ats_vendor'] for r in rows))}")
    with ThreadPoolExecutor(max_workers=16) as pool:
        res = list(pool.map(one, rows))
    gr = sorted([r for r in res if r["greece"] > 0], key=lambda r: -r["greece"])
    for r in gr: r["in_current_list"] = "yes" if norm(r["name"]) in KNOWN else "no"
    with open(f"{OUT}/greek_boards.csv", "w", newline="") as f:
        w = csv.DictWriter(f, ["name", "ats", "slug", "jobs", "greece", "eu_remote", "in_current_list", "sample"], extrasaction="ignore")
        w.writeheader(); w.writerows(gr)
    new = [r for r in gr if r["in_current_list"] == "no"]
    lines = ["# Board scan results", "",
             f"- Boards in the directory: {len(rows)} ({dict(Counter(r['ats_vendor'] for r in rows))})",
             f"- Read: {sum(1 for r in res if r['jobs'] >= 0)}, failed: {sum(1 for r in res if r['jobs'] < 0)}",
             f"- With jobs in Greece: **{len(gr)}** boards, {sum(r['greece'] for r in gr)} jobs",
             f"- Not in the current list: **{len(new)}**, {sum(r['greece'] for r in new)} jobs in Greece",
             f"- By system: {dict(Counter(r['ats'] for r in gr))}",
             f"- Took {(time.time()-t0)/60:.1f} minutes", "", "## Companies with jobs in Greece", ""]
    lines += [f"- {r['name']} ({r['ats']}/{r['slug']}): {r['greece']} in Greece, {r['in_current_list']} in list. {r['sample']}" for r in gr]
    open(f"{OUT}/summary.md", "w").write("\n".join(lines) + "\n"); log("\n".join(lines[:9]))

if __name__ == "__main__":
    main()
