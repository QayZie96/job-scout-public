"""Test the generic own-site reader (scout/website.py) on the held-back companies.

Writes out/result.csv (one row per site) and out/details.jsonl (titles, links, page text)."""
import csv
import json
import os
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, os.path.dirname(__file__))
from scout import ats, website  # noqa: E402
from scout.sources import clean  # noqa: E402
from scout.text import fold  # noqa: E402

HERE = os.path.dirname(__file__)
GREEK = re.compile(r"\b(gr|grc|greece|hellas|ελλαδα|athens|αθηνα|attica|αττικη|thessaloniki|θεσσαλονικη|piraeus|πειραια|"
                   r"heraklion|ηρακλει|patra|πατρα|larisa|λαρισα|crete|κρητη|rhodes|ροδο|mykonos|μυκονο|santorini|σαντοριν|"
                   r"marousi|μαρουσι|kifisia|κηφισια|halandri|χαλανδρι|aspropyrgos|ασπροπυργο|volos|βολο|ioannina|ιωαννινα)", re.I)


def one(row):
    start = time.monotonic()
    notes, error, jobs = {}, "", []
    try:
        jobs = website.read(row["careers_url"], row["company"], notes=notes)
    except Exception as exc:  # noqa: BLE001
        error = f"{type(exc).__name__}: {exc}"[:160]
    page = notes.get("page") or ""
    text = clean(re.sub(r"<(script|style|noscript)[^>]*>.*?</\1>", " ", page, flags=re.S | re.I))
    links = website.ad_links(page, row["careers_url"]) if page else []
    greek = [j for j in jobs if GREEK.search(fold(j["location"])) or not j["location"]]
    out = {
        "company": row["company"], "sector": row["sector"], "url": row["careers_url"],
        "status": notes.get("status") or ("error" if error else "ok"), "error": error,
        "found_by": notes.get("step", ""), "jobs": len(jobs), "jobs_greece_or_no_place": len(greek),
        "page_kb": round(len(page) / 1024), "text_chars": len(text),
        "ad_links": len(links), "sitemap_ads": notes.get("sitemap", 0), "opened": len(notes.get("opened", [])),
        "requests": notes.get("requests", 0), "seconds": round(time.monotonic() - start, 1),
        "ats_links": " ".join(f"{a}:{b}" for a, b in ats.find_all(page)[:3]),
        "iframes": " ".join(re.findall(r'<iframe[^>]+src=["\']([^"\']+)', page, re.I)[:3])[:200],
        "pdfs": len(re.findall(r'href=["\'][^"\']+\.pdf', page, re.I)),
        "spa": int(bool(re.search(r'id=["\'](?:root|app|__next)["\']|ng-app|__NEXT_DATA__|data-reactroot', page)) and len(text) < 1500),
        "sample": " ; ".join(j["title"] + (f" [{j['location']}]" if j["location"] else "") for j in jobs[:4])[:300],
    }
    detail = dict(out, jobs_full=jobs, titles=[(j["title"], j["location"], j["url"], j["posted"]) for j in jobs[:60]],
                  links=links[:60], text=text[:4000])
    if page:  # hints for judging by hand what a custom adapter would need (no raw HTML: it can hold site keys)
        hints = sorted({h.split("?")[0] for h in re.findall(
            r'["\'](https?://[^"\'\s]{3,200}|/[^"\'\s]{1,200})["\']', page)
            if re.search(r"api|ajax|json|graphql|feed|rss|jobs?\b|career|vacanc|search", h, re.I)})[:80]
        detail["hints"] = hints
        detail["scripts"] = re.findall(r'<script[^>]+src=["\']([^"\'?]+)', page, re.I)[:40]
        detail["all_links"] = [(u, t[:60]) for u, t in website.ad_links(page, row["careers_url"])][:120]
        detail["text"] = re.sub(r"\s+", " ", text)[:15000]
    return out, detail


def probes():
    """Where single ads live on sites whose job lists have no links (for the adapters' links)."""
    import requests
    found = {}
    for api in ("https://careers.ab.gr/api/vacancy/map?pageSize=999",
                "https://careers.ab.gr/api/vacancy/?sort=created&sortDir=DESC&pageSize=999",
                "https://careers.ab.gr/api/vacancy/?pageSize=100&pageNumber=2"):
        r = requests.get(api, headers={**website.BOT_UA, "Accept": "application/json", "X-Requested-With": "XMLHttpRequest"}, timeout=20)
        info = {"status": r.status_code, "type": r.headers.get("content-type")}
        try:
            d = r.json()
            vs = d.get("vacancies") or []
            info.update(n=len(vs), keys=sorted(vs[0]) if vs else [], first=json.dumps(vs[0], ensure_ascii=False)[:600] if vs else "",
                        meta={k: v for k, v in (d.get("meta") or {}).items() if not isinstance(v, (list, dict))})
        except ValueError:
            info["start"] = r.text[:200]
        found[api] = info
    for attempt in range(3):
        try:
            site = website._Site("https://careers.ab.gr/efkairies-karieras")
            orig = website.requests.request
            seen = []
            def spy(*a, **k):
                r = orig(*a, **k)
                seen.append((a[:2], r.status_code, r.headers.get("content-type"), dict(k.get("headers") or {})))
                return r
            website.requests.request = spy
            from scout import own_adapters
            jobs = own_adapters.ab(site, "https://careers.ab.gr/efkairies-karieras", {"place": "Greece"}, "AB", "2026-12-10", {})
            website.requests.request = orig
            found[f"ab direct {attempt}"] = {"jobs": len(jobs), "first": jobs[:1], "calls": seen}
        except Exception as exc:  # noqa: BLE001
            found[f"ab direct {attempt}"] = repr(exc)[:300]
        time.sleep(3)
    try:
        crowe = ats.fetch("Workable", "sol-crowe", "Crowe Greece")
        found["workable sol-crowe"] = [(j["title"], j["location"]) for j in crowe]
    except Exception as exc:  # noqa: BLE001
        found["workable sol-crowe"] = str(exc)[:200]
    with open(os.path.join(HERE, "out", "probes.json"), "w", encoding="utf-8") as handle:
        json.dump(found, handle, ensure_ascii=False, indent=1)


def main():
    name = sys.argv[1] if len(sys.argv) > 1 else "sites.csv"
    prefix = name.replace("sites", "result").removesuffix(".csv")
    with open(os.path.join(HERE, name), encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    os.makedirs(os.path.join(HERE, "out"), exist_ok=True)
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(one, rows))
    with open(os.path.join(HERE, "out", f"{prefix}.csv"), "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(results[0][0]))
        writer.writeheader()
        writer.writerows(r for r, _d in results)
    with open(os.path.join(HERE, "out", f"{prefix}_details.jsonl"), "w", encoding="utf-8") as handle:
        for _r, detail in results:
            handle.write(json.dumps(detail, ensure_ascii=False) + "\n")
    with open(os.path.join(HERE, "out", f"{prefix}_jobs.csv"), "w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["company", "title", "location", "posted", "description_chars", "description_start", "url"])
        for _r, detail in results:
            for j in detail["jobs_full"]:
                writer.writerow([detail["company"], j["title"], j["location"], j["posted"], len(j["description"]),
                                 j["description"][:160], j["url"]])
    try:  # Motor Oil group's careers site looks like SAP SuccessFactors, which we can read already
        moh = ats.fetch("SuccessFactors", "careers.moh.gr", "Motor Oil group")
        print(f"careers.moh.gr via SuccessFactors: {len(moh)} jobs")
        with open(os.path.join(HERE, "out", "moh_successfactors.csv"), "w", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle)
            writer.writerow(["title", "location", "posted", "url"])
            writer.writerows([j["title"], j["location"], j["posted"], j["url"]] for j in moh)
    except Exception as exc:  # noqa: BLE001
        print("careers.moh.gr via SuccessFactors failed:", exc)
    try:  # what the live site already knows about these companies
        import requests
        state = requests.get("https://job-scout-afk.pages.dev/data/state.json", timeout=60).json()
        words = ("motor oil", "nrg", "jumbo", "katikies", "terna", "kleemann", "karelia", "elin", "hellenic train",
                 "adacom", "jungheinrich", "diana", "piraeus port", "development bank", "euroins", "portes", "olp")
        with open(os.path.join(HERE, "out", "live_state_matches.csv"), "w", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle)
            writer.writerow(["company", "website", "ats", "board", "status"])
            for name, e in sorted(state.get("companies", {}).items()):
                if any(w in name.lower() for w in words):
                    writer.writerow([name, e.get("website"), e.get("ats"), e.get("board"), e.get("status")])
    except Exception as exc:  # noqa: BLE001
        print("live state failed:", exc)
    if "adapters" in sys.argv[-1]:
        probes()
    hits = [r for r, _d in results if r["jobs"]]
    print(f"{len(hits)} of {len(results)} sites gave jobs; {sum(r['jobs'] for r in hits)} jobs")


if __name__ == "__main__":
    main()
