"""Companies' own careers sites (no hiring system we can read).

Many sites mark each ad up for Google Jobs with schema.org "JobPosting" data (JSON-LD or
microdata). This reader finds those ads in three steps, stopping at the first that works:

1. the careers page itself (some list every ad's JobPosting data on one page);
2. links on the careers page that look like single ads;
3. the site's sitemap (from robots.txt or /sitemap.xml), for ad addresses.

It is polite and capped: robots.txt is respected, requests to one site are spaced out,
at most MAX_ADS ads are opened per site, it gives up early when the first ads it opens have no
JobPosting data, and each site has a time budget. Sites without JobPosting data get a
per-site rule in data/own_sites.csv: a link pattern for their ad pages (read here), or the name of
a small reader in scout/own_adapters.py (a JSON job list, or one page holding many ads).
"""
import csv
import json
import os
import re
import threading
import time
import xml.etree.ElementTree as ET
from html import unescape
from html.parser import HTMLParser
from urllib.parse import urldefrag, urljoin, urlparse
from urllib.robotparser import RobotFileParser

import requests

from .sources import UA, clean, job

TIMEOUT = 15
GAP = 1.0            # seconds between two requests to the same site
MAX_ADS = 40         # ad pages opened per site and run
GIVE_UP_AFTER = 6    # ... but stop when this many ad pages in a row have no JobPosting data
BUDGET = 90          # seconds per site, all steps together
MAX_BYTES = 3_000_000
MAX_JSON_BYTES = 20_000_000  # a site's whole job list in one answer (AB's is ~4 MB)
BOT_UA = {"User-Agent": UA["User-Agent"], "Accept-Language": "el-GR,el;q=0.9,en;q=0.8"}

# words in a link (address or text) that suggest a single job ad, in English and Greek
AD_WORDS = re.compile(
    r"job|career|vacanc|position|opening|opportunit|requisition|recruit|hiring|apply|role|"
    r"thesi|theseis|thesh|aggeli|aggelia|angeli|efkairi|eykairi|proslips|ergasi|"
    r"θέση|θεση|θέσεις|θεσεις|αγγελ|ευκαιρ|πρόσληψ|προσληψ|εργασ|καριέρ|καριερ", re.I)
SKIP_LINKS = re.compile(
    r"\.(?:pdf|docx?|xlsx?|jpe?g|png|gif|svg|zip|mp4)(?:$|\?)|^mailto:|^tel:|^javascript:|"
    r"linkedin\.com|facebook\.com|twitter\.com|x\.com/|instagram\.com|youtube\.com|"
    r"/(?:login|signin|register|cart|privacy|cookie|terms)\b", re.I)
SITES_FILE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "own_sites.csv")
SITEMAP_HINT = re.compile(r"job|career|vacanc|position|opening|thes|aggel|ergasi", re.I)


def decode(body, content_type=""):
    """Bytes to text: the charset the server or the page names, else UTF-8, else Greek Windows-1253.
    (requests guesses ISO-8859-1 when the server names none, which garbles Greek pages.)"""
    named = re.search(r"charset=[\"']?([\w-]+)", content_type, re.I) or \
        re.search(rb"<meta[^>]+charset=[\"']?([\w-]+)", body[:4096], re.I)
    names = [named.group(1)] if named else []
    names = [n.decode() if isinstance(n, bytes) else n for n in names] + ["utf-8", "cp1253"]
    for name in names:
        try:
            return body.decode(name)
        except (LookupError, UnicodeDecodeError):
            continue
    return body.decode("utf-8", errors="replace")


class _Site:
    """One careers site: robots.txt, spacing between requests, time budget."""

    def __init__(self, url, budget=BUDGET):
        self.root = f"{urlparse(url).scheme}://{urlparse(url).netloc}"
        self.deadline = time.monotonic() + budget
        self.last = 0.0
        self.lock = threading.Lock()
        self.requests = 0
        self.robots = None
        self.sitemaps = []
        try:
            text = self._raw(f"{self.root}/robots.txt")
        except requests.RequestException:
            text = None
        if text is not None:
            self.robots = RobotFileParser()
            self.robots.parse(text.splitlines())
            self.sitemaps = re.findall(r"(?im)^\s*sitemap:\s*(\S+)", text)

    def time_left(self):
        return self.deadline - time.monotonic()

    def allowed(self, url):
        return self.robots is None or self.robots.can_fetch(UA["User-Agent"], url)

    def _raw(self, url, method="GET", body=None, headers=None, max_bytes=MAX_BYTES):
        with self.lock:
            wait = self.last + GAP - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            self.last = time.monotonic()
        self.requests += 1
        timeout = max(3, min(TIMEOUT, self.time_left()))
        response = requests.request(method, url, headers={**BOT_UA, **(headers or {})}, timeout=timeout,
                                    stream=True, data=None if body is None else json.dumps(body))
        if response.status_code == 404 or response.status_code >= 500:
            return None
        response.raise_for_status()
        body = response.raw.read(max_bytes, decode_content=True)
        self.final_url = response.url
        return decode(body, response.headers.get("content-type", ""))

    def get(self, url):
        if self.time_left() <= 0 or not self.allowed(url):
            return None
        return self._raw(url)

    def get_json(self, url, body=None, headers=None):
        """JSON from a site's own job list address: GET, or POST when `body` is given."""
        if self.time_left() <= 0:
            return None
        text = self._raw(url, "GET" if body is None else "POST", body,
                         {"Accept": "application/json", **({"Content-Type": "application/json"} if body is not None else {}),
                          **(headers or {})}, MAX_JSON_BYTES)
        return None if text is None else json.loads(text)


# ------------------------------------------------------------------ JobPosting data
_LD = re.compile(r'<script[^>]+type=["\']?application/ld\+json["\']?[^>]*>(.*?)</script>', re.S | re.I)


def _walk(node):
    """Every dict inside a JSON-LD value (graphs, lists, ItemLists...)."""
    if isinstance(node, list):
        for item in node:
            yield from _walk(item)
    elif isinstance(node, dict):
        yield node
        for key in ("@graph", "itemListElement", "item", "mainEntity", "hasPart"):
            if key in node:
                yield from _walk(node[key])


def _types(node):
    kind = node.get("@type") or ""
    return {str(k).split("/")[-1].lower() for k in (kind if isinstance(kind, list) else [kind])}


def json_ld(page):
    """JobPosting dicts in a page's JSON-LD blocks, and ad links from ItemLists."""
    postings, links = [], []
    for block in _LD.findall(page or ""):
        text = block.strip().removeprefix("<!--").removesuffix("-->").strip()
        try:
            data = json.loads(text, strict=False)
        except ValueError:
            try:  # some sites leave raw line breaks or a trailing comma
                data = json.loads(re.sub(r",\s*([}\]])", r"\1", text.replace("\n", " ")), strict=False)
            except ValueError:
                continue
        for node in _walk(data):
            kinds = _types(node)
            if "jobposting" in kinds:
                postings.append(node)
            elif "listitem" in kinds and isinstance(node.get("url"), str):
                links.append(node["url"])
    return postings, links


class _Microdata(HTMLParser):
    """Tiny schema.org microdata reader: only JobPosting items and their simple properties."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack, self.items, self.prop, self.text = [], [], None, []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        scope = "itemscope" in attrs
        kind = (attrs.get("itemtype") or "").lower()
        prop = attrs.get("itemprop")
        if scope:
            item = {"@type": "JobPosting"} if "jobposting" in kind else {"@type": kind.split("/")[-1]}
            self.stack.append([tag, item, prop])
            return
        if prop and self.stack:
            value = attrs.get("content") or attrs.get("datetime") or attrs.get("href") or attrs.get("src")
            if value:
                self.stack[-1][1].setdefault(prop, value)
            elif tag not in ("meta", "link", "img", "br"):
                self.prop, self.text, self.depth = prop, [], tag

    def handle_endtag(self, tag):
        if self.prop and tag == self.depth and self.stack:
            self.stack[-1][1].setdefault(self.prop, " ".join(self.text).strip())
            self.prop = None
        if self.stack and self.stack[-1][0] == tag:
            _tag, item, prop = self.stack.pop()
            if item.get("@type") == "JobPosting":
                self.items.append(item)
            elif self.stack and prop:  # nested item, e.g. jobLocation > Place > address
                self.stack[-1][1].setdefault(prop, item)

    def handle_data(self, data):
        if self.prop:
            self.text.append(data)


def microdata(page):
    if "schema.org/JobPosting" not in (page or "") and "schema.org/jobposting" not in (page or "").lower():
        return []
    parser = _Microdata()
    try:
        parser.feed(page)
    except Exception:  # noqa: BLE001  broken HTML: keep what was read
        pass
    return parser.items


def postings(page):
    found, links = json_ld(page)
    return found + microdata(page), links


# ------------------------------------------------------------------ JobPosting -> job()
def _text(value):
    if isinstance(value, dict):
        return _text(value.get("name") or value.get("@value") or value.get("value") or "")
    if isinstance(value, list):
        return ", ".join(t for t in (_text(v) for v in value) if t)
    return clean(unescape(str(value or "")))


def _place(posting):
    places = posting.get("jobLocation") or []
    out = []
    for place in places if isinstance(places, list) else [places]:
        if isinstance(place, str):
            out.append(clean(place))
            continue
        if not isinstance(place, dict):
            continue
        address = place.get("address") or place
        if isinstance(address, str):
            out.append(clean(address))
            continue
        if isinstance(address, list):
            address = address[0] if address and isinstance(address[0], dict) else {}
        parts = [_text(address.get(k)) for k in ("addressLocality", "addressRegion", "addressCountry")]
        text = ", ".join(dict.fromkeys(p for p in parts if p))
        if text:
            out.append(text)
    return "; ".join(dict.fromkeys(out))


def _salary(posting):
    pay = posting.get("baseSalary")
    if not isinstance(pay, dict):
        return _text(pay) if isinstance(pay, (str, int, float)) else ""
    value = pay.get("value")
    currency = pay.get("currency") or ""
    if isinstance(value, dict):
        low, high = value.get("minValue"), value.get("maxValue")
        amount = f"{low}-{high}" if low and high else str(value.get("value") or low or high or "")
        unit = value.get("unitText") or ""
    else:
        amount, unit = str(value or ""), ""
    return " ".join(p for p in (amount, currency, f"/{unit.lower()}" if unit else "") if p).strip()


def _expired(posting, today):
    until = str(posting.get("validThrough") or "")[:10]
    return bool(re.match(r"\d{4}-\d{2}-\d{2}$", until)) and until < today


def to_job(posting, company, page_url):
    title = _text(posting.get("title") or posting.get("name"))
    url = posting.get("url") if isinstance(posting.get("url"), str) else ""
    url = urljoin(page_url, url) if url else page_url
    remote = None
    if "telecommute" in str(posting.get("jobLocationType") or "").lower():
        remote = True
    needs = posting.get("applicantLocationRequirements") or []
    restrictions = [_text(n) for n in (needs if isinstance(needs, list) else [needs])]
    ident = posting.get("identifier")
    ident = _text(ident.get("value") if isinstance(ident, dict) else ident) if ident else ""
    kind = posting.get("employmentType") or ""
    kind = ", ".join(kind) if isinstance(kind, list) else str(kind)
    return job(company, title, company, url, location=_place(posting), remote=remote,
               restrictions=restrictions, description=str(posting.get("description") or ""),
               posted=str(posting.get("datePosted") or "")[:10], salary=_salary(posting),
               job_id=f"{url}#{ident}" if ident and url == page_url else url, arrangement=kind)


# ------------------------------------------------------------------ finding the ads
_HREF = re.compile(r'<a\b[^>]*?href\s*=\s*["\']([^"\'#][^"\']*)["\'][^>]*>(.*?)</a>', re.S | re.I)


def _same_site(a, b):
    host_a, host_b = (urlparse(x).hostname or "" for x in (a, b))
    strip = lambda h: h[4:] if h.startswith("www.") else h  # noqa: E731
    host_a, host_b = strip(host_a), strip(host_b)
    return host_a == host_b or host_a.endswith("." + host_b) or host_b.endswith("." + host_a)


def _base(page, page_url):
    """The address relative links start from: the page's own <base href>, else the page."""
    found = re.search(r'<base\b[^>]*href\s*=\s*["\']([^"\']+)', page or "", re.I)
    return urljoin(page_url, unescape(found.group(1).strip())) if found else page_url


def ad_links(page, page_url):
    """Links on a careers page that may be single ads: same site, deeper or ad-like words."""
    start = _base(page, page_url)
    base = urlparse(page_url)
    base_path = base.path.rstrip("/")
    out = []
    for href, label in _HREF.findall(page or ""):
        href = unescape(href.strip())
        if SKIP_LINKS.search(href) or "{{" in href:  # "{{" = a template filled in by JavaScript
            continue
        url = urldefrag(urljoin(start, href))[0]
        if not url.startswith("http") or not _same_site(url, page_url):
            continue
        path = urlparse(url).path.rstrip("/")
        if url.rstrip("/") == page_url.rstrip("/") or path in ("", "/"):
            continue
        text = clean(label)
        deeper = base_path and path.startswith(base_path + "/") and path != base_path
        if deeper or AD_WORDS.search(path) or (urlparse(url).query and AD_WORDS.search(urlparse(url).query)):
            out.append((url, text))
    seen, unique = set(), []
    for url, text in out:
        if url not in seen:
            seen.add(url)
            unique.append((url, text))
    # deeper links first (most often the ads themselves), then the rest
    unique.sort(key=lambda item: 0 if base_path and urlparse(item[0]).path.startswith(base_path + "/") else 1)
    return unique


def sitemap_urls(site, limit=400):
    """Ad-like addresses from the site's sitemaps (one level of sitemap index)."""
    queue = list(dict.fromkeys(site.sitemaps or [f"{site.root}/sitemap.xml"]))[:4]
    found, opened = [], 0
    while queue and opened < 8 and site.time_left() > 10:
        url = queue.pop(0)
        opened += 1
        try:
            text = site.get(url)
            root = ET.fromstring(text.encode("utf-8")) if text else None
        except (requests.RequestException, ET.ParseError):
            continue
        if root is None:
            continue
        locs = [(e.text or "").strip() for e in root.iter() if e.tag.endswith("loc")]
        if root.tag.endswith("sitemapindex"):
            queue += sorted((loc for loc in locs if SITEMAP_HINT.search(loc)), key=len)[:4]
            continue
        found += [loc for loc in locs if AD_WORDS.search(urlparse(loc).path)]
        if len(found) >= limit:
            break
    return list(dict.fromkeys(found))[:limit]


def _read_ads(site, urls, company, notes, today):
    """Opens ad pages until MAX_ADS, the budget, or GIVE_UP_AFTER misses in a row."""
    out, misses = [], 0
    for url in urls:
        if len(notes["opened"]) >= MAX_ADS or site.time_left() <= 0 or (misses >= GIVE_UP_AFTER and not out):
            break
        notes["opened"].append(url)
        try:
            page = site.get(url)
        except requests.RequestException:
            misses += 1
            continue
        found, _links = postings(page)
        if not found:
            misses += 1
            continue
        misses = 0
        out += [to_job(p, company, url) for p in found if not _expired(p, today)]
    return out


# ------------------------------------------------------------------ link-pattern sites
def _key(url):
    """A careers address without scheme, "www." and end slash, to look a site up."""
    parsed = urlparse(url if "//" in str(url) else f"https://{url}")
    host = (parsed.hostname or "").removeprefix("www.")
    return f"{host}{parsed.path.rstrip('/')}{'?' + parsed.query if parsed.query else ''}".lower()


_RULES = {}


def site_rules(path=SITES_FILE):
    """{careers address key: {"url", "pattern", "adapter", "keep", "place", "title_pattern"}} from
    data/own_sites.csv. A row names either a link pattern or one of scout/own_adapters.py's readers."""
    if path not in _RULES:
        rules = {}
        if os.path.exists(path):
            with open(path, encoding="utf-8") as handle:
                for row in csv.DictReader(handle):
                    pattern, adapter = (row.get("ad_pattern") or "").strip(), (row.get("adapter") or "").strip()
                    if (row.get("careers_url") or "").strip() and (pattern or adapter):
                        rules[_key(row["careers_url"].strip())] = {
                            "url": row["careers_url"].strip(), "pattern": pattern, "adapter": adapter,
                            "keep": (row.get("keep_label") or "").strip(),
                            "place": (row.get("place") or "").strip(),
                            "title_pattern": (row.get("title_pattern") or "").strip()}
        _RULES[path] = rules
    return _RULES[path]


_QUOTED = re.compile(r'["\'](https?://[^"\'\s<>]{4,300}|/[^"\'\s<>]{2,300})["\']')
_META = r'<meta[^>]+(?:property|name)=["\']{}["\'][^>]*content=["\']([^"\']*)'
GENERIC_LABELS = re.compile(r"^(?:read more|more|learn more|apply|apply now|details|view|περισσότερα|"
                            r"μάθε περισσότερα|διάβασε περισσότερα|δείτε περισσότερα|αίτηση)$", re.I)


def pattern_links(page, page_url, rule):
    """[(ad address, link text)] on a careers page whose address matches the site's pattern."""
    start = _base(page, page_url)
    labels = {}
    for href, label in _HREF.findall(page or ""):
        url = urldefrag(urljoin(start, unescape(href.strip())))[0]
        text = clean(label)
        if len(text) > len(labels.get(url, "")):
            labels[url] = text
        labels.setdefault(url, text)
    urls = list(labels) + [urldefrag(urljoin(start, unescape(q)))[0] for q in _QUOTED.findall(page or "")]
    pattern = re.compile(rule["pattern"], re.I)
    keep = re.compile(rule["keep"], re.I) if rule.get("keep") else None
    out = []
    for url in dict.fromkeys(urls):
        if "{{" in url or not pattern.search(url) or url.rstrip("/") == page_url.rstrip("/"):
            continue
        if keep and not keep.search(labels.get(url, "")):
            continue
        out.append((url, labels.get(url, "")))
    return out


TITLE_SOURCES = (("h1", r"<h1\b[^>]*>(.*?)</h1>"), ("og", _META.format("og:title")),
                 ("title", r"<title[^>]*>(.*?)</title>"))


def _titles(page):
    """{source: title} from an ad page's <h1>, og:title and <title> ("Driver | Acme" -> "Driver")."""
    out = {}
    for name, pattern in TITLE_SOURCES:
        found = re.search(pattern, page, re.S | re.I)
        text = clean(unescape(found.group(1))) if found else ""
        if name != "h1":  # drop the site's name at the end: "Driver | Acme Careers" -> "Driver"
            text = re.split(r"\s+[|–—]\s+(?!.*\s[|–—]\s)", text)[0].strip()
        if 3 < len(text) < 160:
            out[name] = text
    return out


def _main_text(page):
    page = re.sub(r"<(script|style|noscript|nav|header|footer|form)\b[^>]*>.*?</\1>", " ", page, flags=re.S | re.I)
    found = re.search(r"<(main|article)\b[^>]*>(.*)</\1>", page, re.S | re.I)
    text = clean(found.group(2)) if found else ""
    return (text if len(text) >= 300 else clean(page))[:8000]  # a thin <main> is not the ad


def ad_job(page, url, label, rule, company, today):
    """One ad from its own page (JobPosting data when there, else title and text), or from the link."""
    if page:
        found, _links = postings(page)
        for posting in found:
            if not _expired(posting, today):
                j = to_job(posting, company, url)
                if j and not j["location"] and rule.get("place"):
                    j["location"] = rule["place"]
                return j
        if found:
            return None  # the ad's own data says it has expired
        posted = re.search(_META.format("article:published_time"), page, re.I)
        titles = _titles(page)
        label = " ".join(label.split())
        if label and not GENERIC_LABELS.match(label):
            titles["link"] = label
        if rule.get("title_pattern"):  # only titles the site's pattern finds, e.g. "Τίτλος θέσης (.+) Τμήμα"
            found_titles = {k: re.search(rule["title_pattern"], v, re.I) for k, v in titles.items()}
            titles = {k: m.group(1).strip() for k, m in found_titles.items() if m}
        titles = {k: v for k, v in titles.items() if len(v) < 160}
        title = next(iter(titles.values()), "")
        j = job(company, title, company, url, location=rule.get("place", ""),
                description=_main_text(page), posted=posted.group(1)[:10] if posted else "")
        if j:
            j["_titles"] = titles
        return j
    if label and not GENERIC_LABELS.match(label):
        return job(company, label, company, url, location=rule.get("place", ""))
    return None


def read_pattern(site, page, page_url, rule, company, notes, today):
    out = []
    links = pattern_links(page, page_url, rule)
    notes["links"] = len(links)
    for url, label in links[:MAX_ADS]:
        ad = None
        if site.time_left() > 0:
            notes["opened"].append(url)
            try:
                ad = site.get(url)
            except requests.RequestException:
                ad = None
        j = ad_job(ad, url, label, rule, company, today)
        if j:
            out.append(j)
    return _pick_titles(out)


def _pick_titles(jobs):
    """Titles taken from the ad pages: use the first source (h1, og:title, <title>, link text) that
    tells the ads apart. A site whose <h1> is "Job Opportunities" on every ad then uses another;
    a few ads with the same title ("Sales staff" in several shops) are fine."""
    from collections import Counter
    plain = [j for j in jobs if "_titles" in j]
    if len(plain) > 1:
        for source in ("h1", "og", "title", "link"):
            values = [j["_titles"].get(source, "") for j in plain]
            if all(values) and Counter(values).most_common(1)[0][1] <= max(1, len(values) // 2):
                for j, value in zip(plain, values):
                    j["title"] = value
                break
    for j in jobs:
        j.pop("_titles", None)
    return jobs


def read(url, company, today="", budget=BUDGET, notes=None):
    """Open jobs on a company's own careers page `url`, from JobPosting data.

    `notes` (a dict, optional) is filled with what was tried, for the test report."""
    from datetime import date
    today = today or date.today().isoformat()
    notes = notes if notes is not None else {}
    notes.update(opened=[], step="", links=0, sitemap=0, status="")
    site = _Site(url, budget)
    if not site.allowed(url):
        notes["status"] = "robots.txt says no"
        return []
    rule = site_rules().get(_key(url))
    if rule and rule.get("adapter"):  # a site with its own small reader (scout/own_adapters.py)
        from . import own_adapters
        jobs = own_adapters.read(rule["adapter"], site, url, rule, company, today, notes)
        notes["step"] = f"adapter {rule['adapter']}" if jobs else ""
        notes["requests"] = site.requests
        return [j for j in dict((j["url"], j) for j in jobs if j).values()]
    page = site.get(url)
    if page is None:
        notes["status"] = "careers page not found"
        return []
    page_url = getattr(site, "final_url", url)
    notes["page"] = page
    if rule:  # a site with a link pattern in data/own_sites.csv
        jobs = read_pattern(site, page, page_url, rule, company, notes, today)
        notes["step"] = "link pattern" if jobs else ""
        notes["requests"] = site.requests
        return [j for j in dict((j["url"], j) for j in jobs if j).values()]
    found, list_links = postings(page)
    jobs = [to_job(p, company, page_url) for p in found if not _expired(p, today)]
    notes["step"] = "careers page" if jobs else ""
    links = [(u, "") for u in list_links] + ad_links(page, page_url)
    notes["links"] = len(links)
    if not jobs and links:
        jobs = _read_ads(site, [u for u, _t in links], company, notes, today)
        notes["step"] = "ad links" if jobs else ""
    if not jobs:
        urls = sitemap_urls(site)
        notes["sitemap"] = len(urls)
        jobs = _read_ads(site, [u for u in urls if u not in notes["opened"]], company, notes, today)
        notes["step"] = "sitemap" if jobs else ""
    notes["requests"] = site.requests
    seen, out = set(), []
    for j in jobs:
        if j and (j["url"], j["title"]) not in seen:
            seen.add((j["url"], j["title"]))
            out.append(j)
    return out
