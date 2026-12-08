import json, re, requests, collections, os
H = {"User-Agent": "Mozilla/5.0 (research)"}
out = []
def p(*a):
    s = " ".join(str(x) for x in a); print(s); out.append(s)
for b in ["imitheamg", "bioiatriki", "iassis-medical-group"]:
    r = requests.get(f"https://apply.workable.com/api/v1/widget/accounts/{b}?details=true", headers=H, timeout=30)
    p("WORKABLE", b, r.status_code)
    if r.ok:
        d = r.json(); j = d.get("jobs", [])
        p(" name:", d.get("name"), "jobs:", len(j))
        p(" countries:", collections.Counter(x.get("country") for x in j).most_common(5))
        p(" cities:", collections.Counter(x.get("city") for x in j).most_common(8))
        p(" depts:", collections.Counter(x.get("department") for x in j).most_common(12))
        for x in j[:3]: p("  sample:", x.get("title"), "|", x.get("city"), "|", x.get("department"))
r = requests.get("https://apply.smartcv.co/iaso-group/", headers=H, timeout=30)
p("SMARTCV iaso-group", r.status_code, len(r.text), len(set(re.findall(r"/job/\w+", r.text))), "job links")
for name, url in [("iatriko", "https://www.iatriko.gr/eukairies_karieras/"), ("euroclinic", "https://www.euroclinic.gr/career/"), ("euromedica", "https://www.euromedica.gr/en/career/")]:
    try:
        r = requests.get(url, headers=H, timeout=30)
        t = r.text
        links = sorted(set(re.findall(r'href="(https?://[^"]*(?:career|karieras)[^"]*)"', t)))
        p("OWNSITE", name, r.status_code, len(t), "jsonld JobPosting:", "JobPosting" in t, "wp-json:", "wp-json" in t, "career links:", len(links))
        for l in links[:8]: p("   ", l)
        base = "/".join(url.split("/")[:3])
        w = requests.get(base + "/wp-json/wp/v2/types", headers=H, timeout=30)
        p("   wp-json types:", w.status_code, list(w.json().keys())[:15] if w.ok and w.text.startswith("{") else "")
    except Exception as e:
        p("OWNSITE", name, "ERR", e)
os.makedirs("research/health/out", exist_ok=True)
open("research/health/out/result.txt", "w").write("\n".join(out))
