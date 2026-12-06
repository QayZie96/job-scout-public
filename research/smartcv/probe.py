"""One-off: SmartCV (Worklife Recruit) company pages, and its sitemap, to build a reader."""
import os, re, csv, time, requests
UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36"}
OUT = "research/smartcv-test"; os.makedirs(OUT, exist_ok=True)
SLUGS = """Autohellas Autotechnica accelion aktor alfa alfawood altp andrikopoulos andronis antiselgr arivia artogeuseis attica
attica-group avax-sa boxnow pegasos cosmote-evalue ote star-automotive entersoft entersoft-softone salfo saracakis lalizas
scytalis kotronis ingroup holland-barrett faisgroup fourlis-holdings grecruitment""".split()
log = []
for path in ("/sitemap.xml", "/robots.txt", "/atom.xml"):
    r = requests.get("https://apply.smartcv.co" + path, headers=UA, timeout=60)
    open(f"{OUT}/{path.strip('/')}", "w").write(r.text[:2_000_000])
    found = sorted(set(re.findall(r"apply\.smartcv\.co/([A-Za-z0-9_-]+)/", r.text)))
    log.append(f"{path}: HTTP {r.status_code}, {len(r.text)} chars, {len(found)} company names: {found[:400]}")
    SLUGS += [s for s in found if s not in SLUGS]
rows = []
for slug in SLUGS:
    try:
        r = requests.get(f"https://apply.smartcv.co/{slug}/", headers=UA, timeout=30)
        links = sorted(set(re.findall(rf'/{re.escape(slug)}/job/([a-z0-9]+)', r.text, re.I)))
        rows.append((slug, r.status_code, len(links), len(r.text)))
        if links and not os.path.exists(f"{OUT}/list_{slug}.html") and len([f for f in os.listdir(OUT) if f.startswith("list_")]) < 3:
            open(f"{OUT}/list_{slug}.html", "w").write(r.text)
            j = requests.get(f"https://apply.smartcv.co/{slug}/job/{links[0]}", headers=UA, timeout=30)
            open(f"{OUT}/job_{slug}.html", "w").write(j.text)
    except Exception as e:
        rows.append((slug, 0, 0, str(e)[:60]))
    time.sleep(0.4)
with open(f"{OUT}/companies.csv", "w", newline="") as f:
    csv.writer(f).writerows([("slug", "http", "open_jobs", "chars")] + rows)
log.append(f"{sum(1 for r in rows if r[2])} of {len(rows)} companies have open jobs, {sum(r[2] for r in rows)} jobs")
open(f"{OUT}/summary.md", "w").write("\n".join(log) + "\n")
print("\n".join(log))
