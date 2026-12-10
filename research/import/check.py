"""Checks every candidate board: loads, names the company, has jobs in Greece. Writes research/import/out/result.csv"""
import csv, re, os, json, sys, time, concurrent.futures as cf
import requests
H = {"User-Agent": "Mozilla/5.0 (compatible; research)"}
GR = re.compile(r"greece|hellas|ellada|athens|thessaloniki|piraeus|patras|heraklion|ελλάδα|αθήνα|θεσσαλονίκη|πειραι|πάτρα|ηράκλειο|, gr\b|\bGR\b|marousi|maroussi|kifisia|peristeri|glyfada|chalandri|halandri|nea ionia|pallini|aspropyrgos|kallithea|metamorfosi|agia paraskevi|vari\b|voula|vouliagmeni|rhodes|crete|corfu|mykonos|santorini|chania|heraklion|kos\b|zakynthos|larissa|volos|ioannina|kavala|alexandroupoli|thessaly|attica", re.I)

def get(u, **k):
    try:
        return requests.get(u, headers=H, timeout=25, **k)
    except Exception as e:
        return e

def check(r):
    u, ats = r["board_url"], r["ats"]
    res = {"status": "", "page_title": "", "jobs_total": "", "jobs_greece": "", "sample": "", "note": ""}
    m = re.search(r"workable\.com/(?:api/v1/widget/accounts/)?([a-z0-9_-]+)", u, re.I)
    if m:
        slug = m.group(1)
        x = get(f"https://apply.workable.com/api/v1/widget/accounts/{slug}?details=true")
        if isinstance(x, Exception): res["status"] = "ERR"; res["note"] = str(x)[:100]; return res
        res["status"] = x.status_code
        if x.ok:
            try:
                d = x.json(); j = d.get("jobs", [])
                res["page_title"] = d.get("name", "")
                res["jobs_total"] = len(j)
                g = [t for t in j if (t.get("country") or "").lower() in ("greece", "ελλάδα") or t.get("country") == "GR"]
                res["jobs_greece"] = len(g)
                res["sample"] = " ; ".join(t.get("title", "") for t in g[:3])
                res["note"] = "slug=" + slug
            except Exception as e: res["note"] = "bad json"
        return res
    m = re.search(r"smartcv\.co/([a-z0-9_-]+)", u, re.I)
    if m:
        x = get(f"https://apply.smartcv.co/{m.group(1)}/")
        if isinstance(x, Exception): res["status"] = "ERR"; return res
        res["status"] = x.status_code
        items = re.findall(r'href="/[^"/]+/job/([a-z0-9]+)"[^>]*>\s*<h3[^>]*>([^<]*)</h3>\s*</a>\s*<div>([^<]*)</div>', x.text, re.I)
        res["jobs_total"] = len(items)
        g = [i for i in items if GR.search(i[2]) or not i[2].strip()]
        res["jobs_greece"] = len(g)
        res["sample"] = " ; ".join(f"{i[1]} ({i[2].strip()[:30]})" for i in items[:3])
        t = re.search(r"<title>(.*?)</title>", x.text, re.S | re.I); res["page_title"] = (t.group(1).strip() if t else "")[:80]
        return res
    m = re.search(r"smartrecruiters\.com/([A-Za-z0-9_-]+)", u)
    if m:
        x = get(f"https://api.smartrecruiters.com/v1/companies/{m.group(1)}/postings?limit=100&country=gr")
        if isinstance(x, Exception): res["status"] = "ERR"; return res
        res["status"] = x.status_code
        if x.ok:
            d = x.json(); res["jobs_greece"] = d.get("totalFound", ""); res["sample"] = " ; ".join(p.get("name", "") for p in d.get("content", [])[:3])
        return res
    x = get(u, allow_redirects=True)
    if isinstance(x, Exception): res["status"] = "ERR"; res["note"] = type(x).__name__; return res
    res["status"] = x.status_code
    t = re.search(r"<title>(.*?)</title>", x.text, re.S | re.I); res["page_title"] = re.sub(r"\s+", " ", t.group(1)).strip()[:80] if t else ""
    host = re.match(r"https?://[^/]+", x.url)
    res["note"] = "final=" + x.url[:80]
    if ats in ("SuccessFactors",) and host:
        y = get(host.group(0) + "/services/rss/job/?locale=en_US&keywords=(Greece)")
        if not isinstance(y, Exception) and y.ok and "<rss" in y.text[:500]:
            res["jobs_greece"] = y.text.count("<item>"); res["note"] += " SF-RSS-OK"
        else: res["note"] += " no-SF-RSS"
    if "myworkdayjobs.com" in u and ats == "Workday":
        res["note"] += " workday"
    res["jobs_greece"] = res["jobs_greece"] or (len(GR.findall(x.text[:300000])) if x.ok else "")
    if res["jobs_greece"] != "" and not ("SF-RSS-OK" in res["note"]): res["note"] += " (greek-word mentions, not a job count)"
    return res

rows = list(csv.DictReader(open("research/import/candidates.csv", encoding="utf-8")))
with cf.ThreadPoolExecutor(6) as ex:
    results = list(ex.map(check, rows))
os.makedirs("research/import/out", exist_ok=True)
fn = list(rows[0]) + list(results[0])
with open("research/import/out/result.csv", "w", newline="", encoding="utf-8") as f:
    w = csv.DictWriter(f, fieldnames=fn); w.writeheader()
    for r, s in zip(rows, results): w.writerow({**r, **s})
print(len(rows), "checked")
# run
# run2
