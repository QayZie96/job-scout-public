"""Company-list test: find Greek companies in public lists, then check which have a readable job feed.

Lists tried:
  A. AmCham Greece Chamber Directory 2026 (public PDF): member companies and their websites.
  B. Elevate Greece startup database (public, loaded by the page with JavaScript).
  C. Athens Stock Exchange listed companies (public, loaded with JavaScript).
robots.txt is read first and a disallowed page is skipped. For B and C this first run mainly
records how the data is loaded (JSON calls), plus whatever companies it can read.
Every company not already in research/known_companies.csv is run through Job Scout's own detector,
and its feed is read to count jobs located in Greece.

Writes research/lists-test/: summary.md, candidates.csv, found.csv, log.txt and probe files.
"""
import csv, json, os, re, subprocess, sys, time
from collections import Counter
from urllib import robotparser
from urllib.parse import urlparse

import requests

sys.path.insert(0, os.path.dirname(__file__))
from scout.ats import detect_many, fetch  # noqa: E402
from scout.extract import country  # noqa: E402

OUT = "research/lists-test"
os.makedirs(OUT, exist_ok=True)
UA = "JobScoutResearch/0.3 (one-off test)"
S = requests.Session(); S.headers.update({"User-Agent": UA})
logf = open(f"{OUT}/log.txt", "w")


def log(m):
    print(m, flush=True); logf.write(str(m) + "\n"); logf.flush()


def norm(n):
    n = (n or "").lower()
    n = re.sub(r"\b(s\.?a\.?|a\.?e\.?|aebe|abee|ltd|llc|inc|gmbh|single member|p\.?c\.?|ike|epe|hellas|greece|group|co)\b", "", n)
    return re.sub(r"[^a-z0-9α-ω]", "", n)


def domain(u):
    u = (u or "").strip().lower()
    if not u:
        return ""
    if "://" not in u:
        u = "http://" + u
    h = urlparse(u).hostname or ""
    return h[4:] if h.startswith("www.") else h


KNOWN = list(csv.DictReader(open("research/known_companies.csv", encoding="utf-8")))
KNOWN_NAMES = {norm(r["Company"]) for r in KNOWN}
KNOWN_DOMAINS = {domain(r.get("Website", "")) for r in KNOWN} - {""}


def allowed(url):
    p = urlparse(url)
    rp = robotparser.RobotFileParser()
    try:
        r = S.get(f"{p.scheme}://{p.netloc}/robots.txt", timeout=20)
        rp.parse(r.text.splitlines() if r.status_code == 200 else [])
    except Exception as e:
        log(f"robots.txt error {p.netloc}: {e}")
        return True
    ok = rp.can_fetch(UA, url)
    log(f"robots.txt {p.netloc}: {'allowed' if ok else 'DISALLOWED'} for {url}")
    return ok


# ---------------------------------------------------------------- A. AmCham directory PDF
DOM_RE = re.compile(r"\b(?:https?://)?(?:www\.)?([a-z0-9][a-z0-9-]*(?:\.[a-z0-9-]+)*\.(?:gr|com|eu|net|org|io|co|biz|info|ai|tech|travel|de|uk|it|fr|nl|cy))\b", re.I)
SKIP_DOM = ("amcham.gr", "gmail.com", "hotmail.com", "yahoo.com", "otenet.gr", "gov.gr", "state.gov", "outlook.com")


def amcham():
    url = "https://www.amcham.gr/chamber-directory/DIR2026.pdf"
    if not allowed(url):
        return []
    r = S.get(url, timeout=120); r.raise_for_status()
    open("/tmp/dir.pdf", "wb").write(r.content)
    log(f"AmCham PDF {len(r.content)//1024} KB")
    text = subprocess.run(["pdftotext", "-layout", "/tmp/dir.pdf", "-"], capture_output=True, text=True).stdout
    pages = text.split("\f")
    log(f"AmCham PDF {len(pages)} pages")
    # keep the member sections: from the page titled "Chamber Members" to the list of advertisers
    start = next((i for i, p in enumerate(pages) if i > 100 and re.search(r"CHAMBER\s+MEMBERS", p)), 140)
    end = next((i for i, p in enumerate(pages) if i > start and re.search(r"LIST OF ADVERTISERS", p, re.I)), len(pages))
    log(f"member pages {start}..{end}")
    open(f"{OUT}/amcham_sample.txt", "w").write("\n\f\n".join(pages[start:start + 3]))
    out, seen = [], set()
    for p in pages[start:end]:
        lines = [l for l in p.splitlines()]
        for i, line in enumerate(lines):
            for m in DOM_RE.finditer(line):
                if "@" in line[max(0, m.start() - 40):m.start()] and not re.search(r"www\.|http", m.group(0), re.I):
                    continue  # e-mail address, not a website
                d = m.group(1).lower()
                if d in seen or any(d.endswith(s) for s in SKIP_DOM):
                    continue
                seen.add(d)
                # company name: nearest line above that is mostly capitals
                name = ""
                for back in range(i, max(-1, i - 12), -1):
                    seg = re.split(r"\s{3,}", lines[back].strip())[0] if lines[back].strip() else ""
                    letters = re.sub(r"[^A-Za-zΑ-Ωα-ω]", "", seg)
                    if len(letters) >= 3 and sum(c.isupper() for c in letters) / len(letters) > 0.8 and not DOM_RE.search(seg):
                        name = seg.strip(" ,.-"); break
                out.append({"source": "AmCham", "name": name or d.split(".")[0], "website": d})
    log(f"AmCham: {len(out)} websites")
    return out


# ---------------------------------------------------------------- B/C. JavaScript pages: record JSON calls
def js_probe(label, url, max_pages=40):
    if not allowed(url):
        return [], []
    from playwright.sync_api import sync_playwright
    calls, rows = [], []
    with sync_playwright() as p:
        b = p.chromium.launch(); pg = b.new_page(user_agent=UA)

        def on_resp(resp):
            ct = resp.headers.get("content-type", "")
            if "json" in ct or resp.request.resource_type in ("xhr", "fetch"):
                try:
                    body = resp.text()
                except Exception:
                    body = ""
                calls.append({"url": resp.url, "method": resp.request.method, "status": resp.status,
                              "type": ct, "size": len(body), "post": (resp.request.post_data or "")[:500],
                              "head": body[:1500]})
        pg.on("response", on_resp)
        try:
            pg.goto(url, wait_until="networkidle", timeout=90000)
        except Exception as e:
            log(f"{label} load: {e}")
        pg.wait_for_timeout(4000)
        open(f"{OUT}/{label}_page.html", "w").write(pg.content()[:3_000_000])
        for n in range(max_pages):
            for tr in pg.query_selector_all("table tbody tr"):
                cells = [c.inner_text().strip() for c in tr.query_selector_all("td")]
                links = [a.get_attribute("href") or "" for a in tr.query_selector_all("a")]
                if cells:
                    rows.append({"cells": cells, "links": links})
            nxt = None
            for sel in ["a[rel=next]", "button[aria-label*=ext]", "li.next a", ".pagination .next", "text=›", "text=»", "text=Next"]:
                try:
                    el = pg.query_selector(sel)
                except Exception:
                    el = None
                if el and el.is_visible():
                    nxt = el; break
            if not nxt:
                break
            try:
                nxt.click(); pg.wait_for_timeout(2500)
            except Exception:
                break
        b.close()
    json.dump(calls, open(f"{OUT}/{label}_calls.json", "w"), ensure_ascii=False, indent=1)
    log(f"{label}: {len(calls)} JSON/XHR calls, {len(rows)} table rows")
    for c in sorted(calls, key=lambda c: -c["size"])[:8]:
        log(f"   {c['method']} {c['status']} {c['size']}B {c['url'][:200]}")
    return calls, rows


def rows_to_companies(source, rows):
    out = []
    for r in rows:
        web = next((l for l in r["links"] if l.startswith("http") and not any(s in l for s in ("elevategreece", "athexgroup", "helex"))), "")
        if not web:
            web = next((c for c in r["cells"] if DOM_RE.fullmatch(c.strip().lower().replace("https://", "").replace("http://", "").rstrip("/"))), "")
        out.append({"source": source, "name": r["cells"][0].split("\n")[0], "website": domain(web)})
    return out


# ---------------------------------------------------------------- main
def greek(loc):
    if re.search(r"\b(OH|Ohio|TX|Texas|GA|Georgia, US|United States|USA)\b", loc or ""):
        return False
    return "Greece" in country(loc or "")


def main():
    cands = []
    for fn in (amcham,):
        try:
            cands += fn()
        except Exception as e:
            log(f"{fn.__name__} failed: {e}")
    for label, url in (("elevate", "https://elevategreece.gov.gr/the-startup-database/"),
                       ("athex", "https://athexgroup.gr/companies")):
        try:
            _, rows = js_probe(label, url)
            got = rows_to_companies(label, rows)
            cands += [c for c in got if c["name"]]
            log(f"{label}: {len(got)} companies read, {sum(1 for c in got if c['website'])} with a website")
        except Exception as e:
            log(f"{label} probe failed: {e}")

    seen, new = set(), []
    per_source = Counter(c["source"] for c in cands)
    for c in cands:
        key = c["website"] or norm(c["name"])
        if not key or key in seen:
            continue
        seen.add(key)
        if (c["website"] and c["website"] in KNOWN_DOMAINS) or norm(c["name"]) in KNOWN_NAMES:
            continue
        new.append(c)
    with open(f"{OUT}/candidates.csv", "w", newline="") as f:
        w = csv.DictWriter(f, ["source", "name", "website"]); w.writeheader(); w.writerows(new)
    log(f"candidates: {len(cands)} read, {len(seen)} unique, {len(new)} not in the current list")

    budget_end = time.time() + int(os.getenv("DETECT_MIN", "60")) * 60
    found, checked = [], 0
    for start in range(0, len(new), 40):
        if time.time() > budget_end:
            log("detect budget used up"); break
        part = new[start:start + 40]
        res = detect_many([(c["name"], c["website"], "") for c in part], workers=10)
        checked += len(part)
        for c, (ats, board, status, count) in zip(part, res):
            if not str(status).startswith("OK"):
                continue
            gr = 0
            if count:
                try:
                    gr = sum(1 for j in fetch(ats, board, c["name"]) if greek(j.get("location")))
                except Exception as e:
                    log(f"fetch {c['name']}: {e}")
            found.append({**c, "ats": ats, "board": board, "status": status, "jobs": count, "jobs_greece": gr})
        log(f"checked {checked}/{len(new)}: {len(found)} with a feed so far")

    with open(f"{OUT}/found.csv", "w", newline="") as f:
        w = csv.DictWriter(f, ["source", "name", "website", "ats", "board", "status", "jobs", "jobs_greece"])
        w.writeheader(); w.writerows(sorted(found, key=lambda r: -r["jobs_greece"]))
    by_src = Counter(r["source"] for r in found)
    gr_src = Counter(r["source"] for r in found if r["jobs_greece"])
    lines = ["# Company-list test results", "",
             "| List | Companies read | New (not in list) | Checked | With a job feed | With jobs in Greece |",
             "| --- | --- | --- | --- | --- | --- |"]
    for s in per_source:
        n_new = sum(1 for c in new if c["source"] == s)
        n_chk = sum(1 for c in new[:checked] if c["source"] == s)
        lines.append(f"| {s} | {per_source[s]} | {n_new} | {n_chk} | {by_src[s]} | {gr_src[s]} |")
    lines += ["", f"Jobs in Greece from new companies: {sum(r['jobs_greece'] for r in found)}",
              f"By hiring system: {dict(Counter(r['ats'] for r in found))}", "",
              "## Top new companies", ""]
    for r in sorted(found, key=lambda r: -r["jobs_greece"])[:40]:
        lines.append(f"- {r['name']} ({r['website']}): {r['ats']} {r['board']}, {r['jobs']} jobs, {r['jobs_greece']} in Greece")
    open(f"{OUT}/summary.md", "w").write("\n".join(lines) + "\n")
    log("\n".join(lines))


if __name__ == "__main__":
    main()
