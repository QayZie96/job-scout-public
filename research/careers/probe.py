"""One-off: which big Greek employers' own career sites have a readable job list."""
import os, re, json, time
import xml.etree.ElementTree as ET
import requests

UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36"}
OUT = "research/careers-test"
os.makedirs(OUT, exist_ok=True)
SF = ["careers.eurobank.gr", "jobs.aegeanair.com", "careers.titan-cement.com", "careers.metlen.com",
      "careers.metlengroup.com", "careers.alpha.gr", "careers.cosmote.gr", "careers.ote.gr",
      "careers.helleniqenergy.gr", "careers.motoroil.gr", "careers.coca-colahellenic.com",
      "jobs.coca-colahellenic.com", "careers.nbg.gr", "careers.piraeusbank.gr", "careers.ppcgroup.com",
      "careers.intralot.com", "careers.lamdadev.com", "careers.kotsovolos.gr", "careers.sklavenitis.gr",
      "careers.jumbo.gr", "careers.ab.gr", "careers.mytilineos.gr", "careers.allwyn.gr", "careers.opap.gr",
      "careers.hellenic-train.gr", "careers.elvalhalcor.com", "careers.cenergyholdings.com",
      "careers.interamerican.gr", "careers.ethniki-asfalistiki.gr", "careers.nnhellas.gr",
      "careers.athensairport.gr", "careers.aia.gr", "careers.hygeia.gr", "careers.fourlis.gr",
      "careers.sarantis.gr", "careers.vianex.gr", "careers.lidl.gr", "jobs.lidl.gr"]
lines, rows = [], []

def note(s):
    print(s, flush=True); lines.append(s)

for host in SF:
    greek, total, err = set(), set(), ""
    for kw in ("", "Greece", "Athens", "Αθήνα"):
        try:
            r = requests.get(f"https://{host}/services/rss/job/", params={"locale": "en_US", "keywords": f"({kw})" if kw else ""},
                             headers=UA, timeout=25)
            if r.status_code != 200:
                err = f"HTTP {r.status_code}"; break
            root = ET.fromstring(r.content)
            for it in root.iter("item"):
                link = (it.findtext("link") or "").split("?")[0]
                total.add(link)
                if kw: greek.add(link)
        except Exception as e:
            err = type(e).__name__; break
        time.sleep(0.5)
    rows.append({"kind": "SF", "host": host, "jobs": len(total), "greek": len(greek), "error": err})
    note(f"SF {host}: {len(total)} jobs, {len(greek)} Greek/Athens {err}")

OTHER = {
    "icims_titan_materials": "https://careers-greece-titanmaterials.icims.com/jobs/search?ss=1&in_iframe=1&pr=0",
    "icims_titan_cement": "https://careers-titancement-greece.icims.com/jobs/search?ss=1&in_iframe=1&pr=0",
    "smartcv_ote": "https://apply.smartcv.co/ote",
    "smartcv_ote_jobs": "https://apply.smartcv.co/ote/jobs",
    "smartcv_evalue": "https://apply.smartcv.co/cosmote-evalue",
    "lidl_gr": "https://jobs.lidl.gr/",
    "nbg_experienced": "https://www.nbg.gr/en/group/human-resources/career-opportunities/experienced-professionals",
}
for name, url in OTHER.items():
    try:
        r = requests.get(url, headers=UA, timeout=30)
        text = r.text
        icims = len(set(re.findall(r"/jobs/(\d+)/[^\"'/]+/job", text)))
        apis = sorted(set(re.findall(r"https?://[^\"'\s<>]*(?:api|graphql|json|feed|rss)[^\"'\s<>]*", text)))[:15]
        with open(f"{OUT}/{name}.html", "w", encoding="utf-8") as f:
            f.write(text[:200000])
        note(f"{name}: HTTP {r.status_code}, {len(text)} chars, icims job links {icims}, api-ish urls {apis}")
    except Exception as e:
        note(f"{name}: {type(e).__name__} {e}")

with open(f"{OUT}/results.json", "w") as f:
    json.dump(rows, f, indent=1)
with open(f"{OUT}/summary.md", "w") as f:
    f.write("\n".join(lines) + "\n")
