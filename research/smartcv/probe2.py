"""One-off: OTE / Cosmote pages, and whether the Wayback and Common Crawl indexes answer now."""
import os, re, requests
UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36"}
OUT = "research/smartcv-test2"; os.makedirs(OUT, exist_ok=True); log = []
def get(url, **kw):
    try:
        r = requests.get(url, headers=UA, timeout=60, **kw); return r.status_code, r.text
    except Exception as e:
        return 0, str(e)[:100]
for slug in ["ote", "OTE", "Ote", "ote-group", "otegroup", "cosmote", "Cosmote", "cosmote-evalue", "Cosmote-eValue", "cosmote-e-value"]:
    code, t = get(f"https://apply.smartcv.co/{slug}/")
    log.append(f"smartcv /{slug}/: {code}, job links {len(set(re.findall(r'/job/([a-z0-9]+)', t)))}")
for p in ["/ote/job/8x4q", "/ote/job/ydjg", "/ote/job/jllz", "/cosmote-evalue/job/epqx"]:
    code, t = get("https://apply.smartcv.co" + p)
    title = re.search(r"<title>([^<]*)", t)
    home = re.findall(r'href="(/[^"/]+/)"', t)[:3]
    log.append(f"job {p}: {code}, title {title.group(1).strip() if title else ''}, closed={'δεν είναι πια' in t or 'no longer' in t}, home links {home}")
    if code == 200 and p.endswith("8x4q"):
        open(f"{OUT}/ote_job.html", "w").write(t)
for name, url in [("workable cosmote-global-solutions-nv", "https://apply.workable.com/api/v1/widget/accounts/cosmote-global-solutions-nv"),
                  ("workable cosmote", "https://apply.workable.com/api/v1/widget/accounts/cosmote"),
                  ("workable ote", "https://apply.workable.com/api/v1/widget/accounts/ote")]:
    code, t = get(url)
    n = len(re.findall(r'"shortcode"', t)); gr = len(re.findall(r'"country":"Greece"', t))
    log.append(f"{name}: {code}, jobs {n}, in Greece {gr}")
code, t = get("http://web.archive.org/cdx/search/cdx", params={"url": "recruitee.com", "matchType": "domain", "showNumPages": "true"})
log.append(f"wayback cdx: {code} {t[:80]!r}")
code, t = get("https://index.commoncrawl.org/collinfo.json")
log.append(f"common crawl collinfo: {code} {t[:120]!r}")
if code == 200:
    coll = re.search(r'"id":\s*"([^"]+)"', t).group(1)
    code, t = get(f"https://index.commoncrawl.org/{coll}-index", params={"url": "*.recruitee.com", "output": "json", "showNumPages": "true"})
    log.append(f"common crawl {coll} recruitee pages: {code} {t[:120]!r}")
code, t = get("https://crt.sh/", params={"q": "%.recruitee.com", "output": "json"})
log.append(f"crt.sh recruitee: {code}, names {len(set(re.findall(r'([a-z0-9-]+)\\.recruitee\\.com', t)))}")
open(f"{OUT}/summary.md", "w").write("\n".join(log) + "\n"); print("\n".join(log))
# rerun
