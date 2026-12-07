"""Check each company name in research/checks/<ATS>.txt for Greek jobs on its own feed.
Names lists come from Wayback Machine address lists that the person saved in a browser."""
import os, re, csv, time, glob
from concurrent.futures import ThreadPoolExecutor
import requests
OUT = "research/checks-out"; os.makedirs(OUT, exist_ok=True)
GREEK = re.compile(r"\b(?:Greece|Athens|Athina|Thessaloniki|Heraklion|Patras|Piraeus|Hellas)\b|Αθήνα|Ελλάδα|Θεσσαλονίκη", re.I)
FEED = {"Personio": lambda s: f"https://{s}.jobs.personio.de/xml",
        "Recruitee": lambda s: f"https://{s}.recruitee.com/api/offers/",
        "Teamtailor": lambda s: f"https://{s}.teamtailor.com/jobs.rss",
        "SmartRecruiters": lambda s: f"https://api.smartrecruiters.com/v1/companies/{s}/postings?country=gr&limit=100",
        "SmartCV": lambda s: f"https://apply.smartcv.co/{s}/",
        "BambooHR": lambda s: f"https://{s}.bamboohr.com/careers/list"}
UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) Chrome/124"}

def check(args):
    ats, slug = args
    url = FEED[ats](slug)
    for attempt in range(3):
        try:
            r = requests.get(url, headers=UA, timeout=20)
            if r.status_code == 429:
                time.sleep(20 * (attempt + 1)); continue
            if r.status_code != 200:
                return ats, slug, r.status_code, 0
            if ats == "SmartRecruiters":
                return ats, slug, 200, (r.json() or {}).get("totalFound", 0)
            if ats == "SmartCV":
                return ats, slug, 200, len(set(re.findall(rf"/{re.escape(slug)}/job/([a-z0-9]+)", r.text, re.I)))
            return ats, slug, 200, len(GREEK.findall(r.text))
        except Exception:
            time.sleep(3)
    return ats, slug, 0, 0

for path in sorted(glob.glob("research/checks/*.txt")):
    ats = os.path.basename(path)[:-4]
    done_file = f"{OUT}/{ats}_checked.csv"
    done = {r[1] for r in csv.reader(open(done_file))} if os.path.exists(done_file) else set()
    todo = [s for s in open(path).read().split() if s not in done]
    codes = {}
    for start in range(0, len(todo), 400):
        with ThreadPoolExecutor(8) as pool:
            rows = list(pool.map(check, [(ats, s) for s in todo[start:start + 400]]))
        with open(done_file, "a", newline="") as f:
            csv.writer(f).writerows(rows)
        for r in rows:
            codes[r[2]] = codes.get(r[2], 0) + 1
        print(f"{ats}: {start + len(rows)} of {len(todo)} checked, HTTP codes {codes}", flush=True)
    rows = [r for r in csv.reader(open(done_file)) if r[3] not in ("0", "")]
    with open(f"{OUT}/{ats}_greek.csv", "w", newline="") as f:
        csv.writer(f).writerows([("ats", "board", "http", "greek_mentions")] + sorted(rows, key=lambda r: -int(r[3])))
    open(f"{OUT}/{ats}_summary.md", "w").write(f"{ats}: {len(rows)} of {len(done) + len(todo)} companies mention Greece; HTTP codes this run {codes}\n")

# details for every hit: where the Greek mentions are, so real Greek jobs can be told from passing mentions
for path in sorted(glob.glob(f"{OUT}/*_greek.csv")):
    ats = os.path.basename(path).split("_")[0]
    out = []
    for row in list(csv.reader(open(path)))[1:]:
        try:
            text = requests.get(FEED[ats](row[1]), headers=UA, timeout=20).text
        except Exception:
            continue
        snips = [re.sub(r"\s+", " ", text[max(0, m.start() - 80): m.end() + 40]) for m in GREEK.finditer(text)][:4]
        out.append((row[1], row[3], " || ".join(re.sub(r"<[^>]+>", " ", s) for s in snips)))
    with open(f"{OUT}/{ats}_details.csv", "w", newline="") as f:
        csv.writer(f).writerows([("board", "mentions", "context")] + out)
