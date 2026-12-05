"""Workday/SuccessFactors test, round 2: real career-site addresses found by web search
(job pages located in Athens), read with Job Scout's own fetchers; jobs in Greece counted.
Writes research/workday-test/."""
import csv, os, re, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "lists"))
from scout.ats import fetch  # noqa: E402
from scout.extract import country  # noqa: E402

OUT = "research/workday-test3"; os.makedirs(OUT, exist_ok=True)
BOARDS = [
 ("NRF (shipping finance, Athens)", "Workday", "nrf.wd3.myworkdayjobs.com/External"),
 ("Ticketmaster (Live Nation)", "Workday", "livenation.wd1.myworkdayjobs.com/TMExternalSite"),
 ("Live Nation", "Workday", "livenation.wd1.myworkdayjobs.com/LNExternalSite"),
 ("Concentrix", "Workday", "cnx.wd1.myworkdayjobs.com/external_global"),
 ("Diageo", "Workday", "diageo.wd3.myworkdayjobs.com/Diageo_Careers"),
 ("IQVIA", "Workday", "iqvia.wd1.myworkdayjobs.com/IQVIA"),
 ("Hewlett Packard Enterprise", "Workday", "hpe.wd5.myworkdayjobs.com/ACJobSite"),
 ("Salesforce", "Workday", "salesforce.wd12.myworkdayjobs.com/External_Career_Site"),
 ("Vodafone", "SuccessFactors", "opportunities.vodafone.com"),
 ("Coca-Cola HBC", "SuccessFactors", "careers.coca-colahellenic.com"),
 ("TaskUs", "Workday", "taskus.wd1.myworkdayjobs.com/Careers"),
 ("SAP", "SuccessFactors", "jobs.sap.com"),
 ("EY", "SuccessFactors", "careers.ey.com"),
]
US = re.compile(r"\b(GA|Georgia|OH|Ohio|TX|Texas|TN|AL|PA)\b")
def greek(loc): return bool(loc) and not US.search(loc) and "Greece" in country(loc)
rows = []
import time
ONLY = {"TaskUs", "SAP", "EY", "Ticketmaster (Live Nation)", "Diageo", "Hewlett Packard Enterprise"}
for name, ats, board in [b for b in BOARDS if b[0] in ONLY]:
    time.sleep(30)  # Workday answered 429 when called back to back
    try:
        jobs = fetch(ats, board, name); err = ""
    except Exception as e:
        jobs, err = [], f"{type(e).__name__}: {e}"[:150]
    gr = [j for j in jobs if greek(j.get("location"))]
    rows.append({"company": name, "ats": ats, "board": board, "jobs": len(jobs), "greece": len(gr), "error": err,
                 "sample": "; ".join(f"{j['title']} ({j['location']})" for j in gr[:3])[:300]})
    print(rows[-1], flush=True)
with open(f"{OUT}/results.csv", "w", newline="") as f:
    w = csv.DictWriter(f, list(rows[0])); w.writeheader(); w.writerows(rows)
lines = ["# Workday test, round 2", ""] + [f"- {r['company']} ({r['ats']} {r['board']}): {r['greece']} in Greece of {r['jobs']} read. {r['error']} {r['sample']}" for r in rows]
open(f"{OUT}/summary.md", "w").write("\n".join(lines) + "\n")
