"""Live test of the big-employer readers (scout/bigats.py) on data/big_boards.csv.

Writes out/result.csv (one row per company) and out/jobs.csv (every Greek job found)."""
import csv
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from scout import ats, bigats  # noqa: E402


def one(row):
    start, error, jobs = time.monotonic(), "", []
    try:
        jobs = [j for j in ats.FETCHERS[row["system"]](row["board"], row["company"]) if j]
    except Exception as exc:  # noqa: BLE001
        response = getattr(exc, "response", None)
        body = (getattr(response, "text", "") or "")[:200].replace("\n", " ")
        error = f"{type(exc).__name__}: {exc} {body}"[:400]
    return row, jobs, error, round(time.monotonic() - start, 1)


def offer_keys():
    """Debug: the fields of the first Talentsoft offer (to find its link)."""
    import json, re, requests
    page = requests.get("https://toyota-forklifts.gr/kariera/", headers=bigats.BROWSER, timeout=25).text
    found = re.search(r'<script[^>]*id="offers-data"[^>]*>(.*?)</script>', page, re.S)
    data = json.loads(found.group(1)) if found else {}
    offers = data.get("offers") if isinstance(data, dict) else data
    print("OFFER", {k: str(v)[:120] for k, v in (offers or [{}])[0].items()})
    print("LINKS", sorted(set(re.findall(r'href="([^"]*(?:offre|offer|job|kariera)[^"]*)"', page)))[:20])


def main():
    if "keys" in sys.argv:
        return offer_keys()
    with open(os.path.join(HERE, "data", "big_boards.csv"), encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    only = set(sys.argv[1:])
    if only:
        rows = [r for r in rows if r["system"] in only or r["company"] in only]
    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(one, rows))
    os.makedirs(os.path.join(HERE, "out"), exist_ok=True)
    with open(os.path.join(HERE, "out", "result.csv"), "w", newline="", encoding="utf-8") as handle:
        out = csv.writer(handle)
        out.writerow(["company", "system", "board", "greek_jobs", "seconds", "error", "first_jobs"])
        for row, jobs, error, seconds in results:
            out.writerow([row["company"], row["system"], row["board"], len(jobs), seconds, error,
                          " | ".join(f"{j['title']} ({j['location']})" for j in jobs[:4])])
    with open(os.path.join(HERE, "out", "jobs.csv"), "w", newline="", encoding="utf-8") as handle:
        out = csv.writer(handle)
        out.writerow(["company", "title", "location", "url", "posted", "arrangement", "description_chars"])
        for row, jobs, _, _ in results:
            for j in jobs:
                out.writerow([row["company"], j["title"], j["location"], j["url"], j["posted"], j["arrangement"],
                              len(j["description"])])
    for row, jobs, error, seconds in results:
        print(f"{row['company']:30} {row['system']:10} {len(jobs):4} {seconds:6}s {error[:150]}")


if __name__ == "__main__":
    main()
