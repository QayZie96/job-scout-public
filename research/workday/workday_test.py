"""Workday test: for large employers whose careers site runs on Workday, try likely tenant addresses
(tenant x shard x site name) and count jobs whose location mentions Greece or Athens.
Writes research/workday-test/."""
import json, os, re, time, csv
from concurrent.futures import ThreadPoolExecutor
import requests

OUT = "research/workday-test"; os.makedirs(OUT, exist_ok=True)
UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
# company: (tenants, sites)
C = {
 "Pfizer": (["pfizer"], ["PfizerCareers"]), "GSK": (["gsk"], ["GSKCareers"]), "AstraZeneca": (["astrazeneca"], ["Careers"]),
 "Johnson & Johnson": (["jj"], ["JJ"]), "Sanofi": (["sanofi"], ["SanofiCareers"]), "Novartis": (["novartis"], ["Novartis_Careers"]),
 "Citi": (["citi"], ["2", "CitiCareers"]), "Accenture": (["accenture"], ["AccentureCareers"]), "Kraft Heinz": (["heinz"], ["KraftHeinz_Careers"]),
 "Diageo": (["diageo"], ["Diageo_Careers"]), "Mondelez": (["mdlz"], ["External"]), "PepsiCo": (["pepsico"], ["PepsiCoCareers"]),
 "Philip Morris International": (["pmi"], ["PMI"]), "Roche": (["roche"], ["roche-ext"]), "Bayer": (["bayer"], ["Bayer_Careers"]),
 "AbbVie": (["abbvie"], ["abbvie"]), "HP": (["hp"], ["ExternalCareerSite"]), "Hewlett Packard Enterprise": (["hpe"], ["Jobsathpe"]),
 "Dell": (["dell"], ["External"]), "Cisco": (["cisco"], ["Cisco_Careers"]), "Salesforce": (["salesforce"], ["External_Career_Site"]),
 "Mastercard": (["mastercard"], ["CorporateCareers"]), "Visa": (["visa"], ["Visa_Careers"]), "Unilever": (["unilever"], ["Unilever_Experienced_Professionals"]),
 "Nestle": (["nestle"], ["NestleCareers"]), "Heineken": (["heineken"], ["HEINEKEN"]), "Coca-Cola HBC": (["cchbc"], ["CCHBC"]),
 "Procter & Gamble": (["pg"], ["1000"]), "Danone": (["danone"], ["DanoneCareers"]), "Siemens Healthineers": (["healthineers"], ["Healthineers"]),
 "Philips": (["philips"], ["jobs-and-careers"]), "Ericsson": (["ericsson"], ["Ericsson_Careers"]), "Nokia": (["nokia"], ["nokia"]),
 "Booking.com": (["bookinggroup"], ["BookingCareers"]), "Amgen": (["amgen"], ["Careers"]), "Merck (MSD)": (["msd"], ["SearchJobs"]),
 "Takeda": (["takeda"], ["External"]), "Lilly": (["lilly"], ["LLY"]), "Viatris": (["viatris"], ["Careers"]), "Teva": (["teva"], ["TEVA"]),
 "Thermo Fisher": (["thermofisher"], ["ThermoFisherCareers"]), "Deutsche Bank": (["db"], ["DBWebsite"]), "Kyndryl": (["kyndryl"], ["KyndrylProfessionalCareers"]),
 "Canon": (["canon"], ["Canon"]), "Samsung": (["sec"], ["Samsung_Careers"]), "Intel": (["intel"], ["External"]),
}
SHARDS = ["wd1", "wd3", "wd5", "wd103", "wd12"]
GR = re.compile(r"Greece|Athens|Αθήνα|Thessaloniki|Marousi|Maroussi|Kifisia|Chalandri|Piraeus", re.I)
US = re.compile(r"Athens,?\s*(GA|Georgia|OH|Ohio|TX|Texas|TN|AL|PA)\b", re.I)

def search(tenant, shard, site, text):
    base = f"https://{tenant}.{shard}.myworkdayjobs.com"
    r = requests.post(f"{base}/wday/cxs/{tenant}/{site}/jobs", timeout=25,
                      headers={"User-Agent": UA, "Content-Type": "application/json", "Accept": "application/json", "Origin": base, "Referer": f"{base}/{site}"},
                      data=json.dumps({"limit": 20, "offset": 0, "searchText": text, "appliedFacets": {}}))
    return r.status_code, (r.json() if r.status_code == 200 else {})

def one(item):
    name, (tenants, sites) = item
    for t in tenants:
        for sh in SHARDS:
            for s in sites:
                try:
                    code, d = search(t, sh, s, "")
                except Exception:
                    continue
                if code != 200:
                    continue
                total = d.get("total", 0)
                gr = set()
                for q in ("Greece", "Athens"):
                    try:
                        _, d2 = search(t, sh, s, q)
                    except Exception:
                        continue
                    for j in d2.get("jobPostings") or []:
                        loc = j.get("locationsText") or ""
                        if GR.search(loc) and not US.search(loc):
                            gr.add(j.get("externalPath"))
                    time.sleep(0.5)
                return {"company": name, "board": f"{t}.{sh}.myworkdayjobs.com/{s}", "total": total, "greece": len(gr)}
            time.sleep(0.2)
    return {"company": name, "board": "", "total": 0, "greece": 0}

res = list(ThreadPoolExecutor(max_workers=6).map(one, C.items()))
res.sort(key=lambda r: -r["greece"])
with open(f"{OUT}/results.csv", "w", newline="") as f:
    w = csv.DictWriter(f, ["company", "board", "total", "greece"]); w.writeheader(); w.writerows(res)
found = [r for r in res if r["board"]]
lines = ["# Workday test", "", f"- Companies tried: {len(res)}; Workday site found: {len(found)}; with jobs in Greece: {sum(1 for r in res if r['greece'])}", ""]
lines += [f"- {r['company']}: {r['board'] or 'site not found'}, {r['greece']} in Greece (of {r['total']})" for r in res]
open(f"{OUT}/summary.md", "w").write("\n".join(lines) + "\n"); print("\n".join(lines))
