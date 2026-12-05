"""Big-employer test: large employers in Greece (often on Workday or SuccessFactors) from
(a) the AmCham Greece 2026 directory (public PDF) and (b) a hand-made seed list of large employers,
run through Job Scout's detector; jobs located in Greece are counted. Writes research/big-test/."""
import csv, os, re, subprocess, sys, time
from collections import Counter
import requests

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "lists"))
from scout.ats import detect_many, fetch  # noqa: E402
from scout.extract import country  # noqa: E402

OUT = "research/big-test"; os.makedirs(OUT, exist_ok=True)
H = {"User-Agent": "JobScoutResearch/0.6 (one-off test)"}
logf = open(f"{OUT}/log.txt", "w")
def log(m): print(m, flush=True); logf.write(str(m) + "\n"); logf.flush()
def norm(n):
    n = (n or "").lower()
    n = re.sub(r"\b(s\.?a\.?|a\.?e\.?|single member|ltd|llc|inc|gmbh|hellas|greece|group|ike|p\.?c\.?)\b", "", n)
    return re.sub(r"[^a-z0-9]", "", n)
def dom(u):
    u = re.sub(r"^https?://", "", (u or "").lower().strip()); u = u.split("/")[0]
    return u[4:] if u.startswith("www.") else u
KNOWN = list(csv.DictReader(open("research/known_companies.csv", encoding="utf-8")))
KN, KD = {norm(r["Company"]) for r in KNOWN}, {dom(r["Website"]) for r in KNOWN} - {""}

DOM_RE = re.compile(r"(?:https?://)?(?:www\.)?([a-z0-9][a-z0-9-]*(?:\.[a-z0-9-]+)*\.(?:gr|com|eu|net|org|io|co|biz|info|travel|de|uk|it|fr|nl|cy|energy))\b", re.I)
SKIP = ("amcham.gr", "gmail.com", "hotmail.com", "yahoo.com", "otenet.gr", "gov.gr", "state.gov", "outlook.com", "hol.gr", "forthnet.gr")

def amcham():
    r = requests.get("https://www.amcham.gr/chamber-directory/DIR2026.pdf", headers=H, timeout=180)
    open("/tmp/dir.pdf", "wb").write(r.content)
    pages = subprocess.run(["pdftotext", "/tmp/dir.pdf", "-"], capture_output=True, text=True).stdout.split("\f")
    start = next((i for i, p in enumerate(pages) if "CLASSIFIED LIST OF MEMBERS" in p and i > 100), 135)
    log(f"AmCham: {len(pages)} pages, members from page {start + 1}")
    for i in (start + 15, start + 30, start + 80):
        if i < len(pages):
            open(f"{OUT}/amcham_page_{i + 1}.txt", "w").write(pages[i])
    out, seen = [], set()
    for p in pages[start:]:
        lines = [l.strip() for l in p.splitlines()]
        for i, line in enumerate(lines):
            if "@" in line:
                continue
            for m in DOM_RE.finditer(line):
                d = m.group(1).lower()
                if d in seen or any(d.endswith(s) for s in SKIP) or not re.search(r"www\.|https?://", line, re.I) and "." not in line.split()[0]:
                    continue
                seen.add(d); name = ""
                for back in range(i - 1, max(-1, i - 15), -1):
                    seg = lines[back]; letters = re.sub(r"[^A-Za-z]", "", seg)
                    if len(letters) >= 3 and sum(c.isupper() for c in letters) / len(letters) > 0.85 and not DOM_RE.search(seg) \
                            and not re.search(r"\d{3}", seg):
                        name = seg.strip(" ,.-"); break
                out.append({"source": "AmCham", "name": name or d.split(".")[0], "website": d})
    log(f"AmCham: {len(out)} websites")
    return out

def greek(loc):
    if re.search(r"\b(OH|Ohio|TX|Texas|GA|Georgia, US|United States|USA)\b", loc or ""): return False
    return "Greece" in country(loc or "")

def main():
    t0 = time.time()
    cands = []
    try: cands += amcham()
    except Exception as e: log(f"amcham failed: {e}")
    cands += [{"source": "Seed list", "name": r["Company"], "website": r["Website"]} for r in csv.DictReader(open("research/big/seed.csv"))]
    new, seen = [], set()
    for c in cands:
        k = dom(c["website"]) or norm(c["name"])
        if k in seen or norm(c["name"]) in KN or dom(c["website"]) in KD: continue
        seen.add(k); new.append(c)
    log(f"{len(cands)} candidates, {len(new)} new")
    end = t0 + 75 * 60; found, checked = [], 0
    for s in range(0, len(new), 40):
        if time.time() > end: log("time budget used up"); break
        part = new[s:s + 40]; checked += len(part)
        for c, (ats, board, status, count) in zip(part, detect_many([(c["name"], c["website"], "") for c in part], workers=10)):
            c.update(ats=ats, board=board, status=status, jobs=count, greece=0)
            if str(status).startswith("OK") and count:
                try: c["greece"] = sum(1 for j in fetch(ats, board, c["name"]) if greek(j.get("location")))
                except Exception as e: c["status"] += f" (read failed: {type(e).__name__})"
            found.append(c)
        log(f"checked {checked}/{len(new)}")
    with open(f"{OUT}/results.csv", "w", newline="") as f:
        w = csv.DictWriter(f, ["source", "name", "website", "ats", "board", "status", "jobs", "greece"]); w.writeheader()
        w.writerows(sorted(found, key=lambda r: -r["greece"]))
    ok = [c for c in found if str(c["status"]).startswith("OK")]
    gr = [c for c in ok if c["greece"]]
    lines = ["# Big-employer test", "",
             f"- Candidates: {Counter(c['source'] for c in cands)}; new (not in the 463): {len(new)}; checked: {checked}",
             f"- With a readable feed: **{len(ok)}** ({dict(Counter(c['ats'] for c in ok))})",
             f"- With jobs in Greece: **{len(gr)}** companies, {sum(c['greece'] for c in gr)} jobs ({dict(Counter(c['ats'] for c in gr))})",
             f"- By source, with jobs in Greece: {dict(Counter(c['source'] for c in gr))}",
             f"- Took {(time.time()-t0)/60:.1f} minutes", "", "## With jobs in Greece", ""]
    lines += [f"- {c['name']} ({c['website']}): {c['ats']} {c['board']}, {c['greece']} in Greece of {c['jobs']}" for c in sorted(gr, key=lambda c: -c["greece"])]
    lines += ["", "## Feed found, no jobs in Greece now", ""] + [f"- {c['name']}: {c['ats']} {c['board']}" for c in ok if not c["greece"]]
    lines += ["", "## No feed found (first 80)", ""] + [f"- {c['name']} ({c['website']}): {c['status']}" for c in found if not str(c['status']).startswith('OK')][:80]
    open(f"{OUT}/summary.md", "w").write("\n".join(lines) + "\n"); log("\n".join(lines[:8]))

if __name__ == "__main__":
    main()
