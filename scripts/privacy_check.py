#!/usr/bin/env python3
"""Privacy check: finds personal data and secrets before they reach a public repository.

    python scripts/privacy_check.py                  # files in this repository now
    python scripts/privacy_check.py --history        # also every old version, on every branch,
                                                     # plus commit authors and messages
    python scripts/privacy_check.py --history ../job-scout ../job-scout-app   # several repos

It looks for:
  - personal email addresses (no-reply and company/example addresses are fine)
  - phone numbers, Google Sheet / Doc / Apps Script links and ids
  - keys and tokens (Google, GitHub, OpenAI, Slack, AWS, private keys, service accounts)
  - personal files that must stay in private/ (real profiles, CVs, PDFs, Word files)
  - private words: names, employers and other details of real people. The list itself is
    private: one word or phrase per line in private/privacy_words.txt (unpacked from the
    PRIVATE_FILES secret) and/or the PRIVACY_WORDS environment variable (comma separated).

Known-good matches go in .privacy-allow (one regular expression per line, matched against
"path: text"). Exit code 1 when something is found, so CI fails.
"""
import os
import re
import subprocess
import sys

RULES = [
    ("email address", re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")),
    ("Greek mobile number", re.compile(r"(?<![\d.])(?:\+30[ -]?)?69\d[ -]?\d{3}[ -]?\d{4}(?![\d.])")),
    ("Greek landline number", re.compile(r"\+30[ -]?2\d{1,3}[ -]?\d{3}[ -]?\d{3,4}")),
    ("Google Sheet/Doc link", re.compile(r"docs\.google\.com/(?:spreadsheets|document|presentation|forms)/d/[A-Za-z0-9_-]{20,}")),
    ("Apps Script link", re.compile(r"script\.google\.com/macros/s/[A-Za-z0-9_-]{20,}")),
    ("Google API key", re.compile(r"AIza[0-9A-Za-z_-]{35}")),
    ("GitHub token", re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,}")),
    ("OpenAI/Anthropic key", re.compile(r"\bsk-(?:ant-|proj-)?[A-Za-z0-9_-]{32,}")),
    ("Slack token", re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}")),
    ("AWS key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("private key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----|\"private_key\"\s*:")),
    ("Google Sheet id assignment", re.compile(r"(?i)sheet_?id\s*[:=]\s*['\"][A-Za-z0-9_-]{30,}['\"]")),
]
OK_EMAIL = re.compile(r"(?i)(noreply|no-reply|@users\.noreply\.github\.com|@example\.|@acme\.|"
                      r"@anthropic\.com$|@[a-z0-9.-]+\.iam\.gserviceaccount\.com|@\d+x\.(png|jpg)$)")
PERSONAL_MAIL = re.compile(r"(?i)@(gmail|googlemail|hotmail|outlook|live|yahoo|icloud|me|proton(mail)?|"
                           r"pm|gmx|aol|windowslive|otenet|yandex|mail)\.[a-z.]+$")
# Paths that must never be committed (real people's files live in private/).
BAD_PATHS = re.compile(r"(?i)(^|/)private/|\.(pdf|docx?|odt|rtf)$|(^|/)cv[^/]*\.|(^|/)\.env$|"
                       r"service[-_]?account.*\.json$|credentials.*\.json$")
SKIP = re.compile(r"(^|/)(web/vendor|node_modules)/|\.(png|jpe?g|gif|ico|woff2?|ttf|zip|gz|min\.m?js)$|"
                  r"package-lock\.json$|(^|/)\.privacy-allow$")


def git(repo, *args):
    return subprocess.run(["git", "-C", repo, *args], capture_output=True, text=True,
                          errors="replace", check=True).stdout


def load_words(repo):
    words = [w.strip() for w in os.getenv("PRIVACY_WORDS", "").split(",") if w.strip()]
    file = os.path.join(repo, "private", "privacy_words.txt")
    if os.path.exists(file):
        with open(file, encoding="utf-8") as handle:
            words += [w.strip() for w in handle if w.strip() and not w.startswith("#")]
    return [re.compile(r"(?i)(?<!\w)" + re.escape(w) + r"(?!\w)") for w in words]


def load_allow(repo):
    file = os.path.join(repo, ".privacy-allow")
    if not os.path.exists(file):
        return []
    with open(file, encoding="utf-8") as handle:
        return [re.compile(line.strip()) for line in handle if line.strip() and not line.startswith("#")]


def check_text(where, text, words, allow, found):
    for line in text.splitlines():
        hits = []
        for label, rule in RULES:
            for match in rule.finditer(line):
                value = match.group(0)
                if label == "email address" and OK_EMAIL.search(value):
                    continue
                if label == "email address" and not PERSONAL_MAIL.search(value):
                    label = "email address (company?)"
                hits.append((label, value))
        for rule in words:
            for match in rule.finditer(line):
                hits.append(("private word", match.group(0)))
        for label, value in hits:
            key = f"{where}: {value}"
            if any(a.search(key) for a in allow):
                continue
            found.setdefault((label, value), set()).add(where)


def scan(repo, history):
    words, allow, found = load_words(repo), load_allow(repo), {}
    for path in git(repo, "ls-files").splitlines():
        if BAD_PATHS.search(path) and not any(a.search(f"{path}: {path}") for a in allow):
            found.setdefault(("file that should be private", path), set()).add(path)
        full = os.path.join(repo, path)
        if SKIP.search(path) or not os.path.isfile(full):
            continue
        with open(full, encoding="utf-8", errors="replace") as handle:
            check_text(path, handle.read(), words, allow, found)
    if history:
        for line in git(repo, "log", "--all", "--format=%h%x09%an <%ae>%x09%cn <%ce>").splitlines():
            commit, author, committer = line.split("\t")
            check_text(f"commit {commit} author", author + " " + committer, words, allow, found)
        for line in git(repo, "log", "--all", "--format=%h%x09%s %b").splitlines():
            commit, _, message = line.partition("\t")
            check_text(f"commit {commit} message", message, words, allow, found)
        for path in sorted(set(git(repo, "log", "--all", "--format=", "--name-only").splitlines()) - {""}):
            if BAD_PATHS.search(path):
                found.setdefault(("file that should be private (in history)", path), set()).add(path)
        # every version of every file that ever existed
        blobs = {}
        for line in git(repo, "rev-list", "--all", "--objects").splitlines():
            sha, _, path = line.partition(" ")
            if path and not SKIP.search(path):
                blobs.setdefault(sha, path)
        for sha, path in blobs.items():
            try:
                text = git(repo, "cat-file", "-p", sha)
            except subprocess.CalledProcessError:
                continue
            if "\0" in text[:2000]:
                continue
            check_text(f"{path} (history)", text, words, allow, found)
    return found


def main():
    args = sys.argv[1:]
    history = "--history" in args
    repos = [a for a in args if not a.startswith("--")] or ["."]
    total = 0
    for repo in repos:
        found = scan(repo, history)
        name = os.path.basename(os.path.abspath(repo))
        if not found:
            print(f"{name}: OK, nothing personal found" + (" (files and full history)" if history else ""))
            continue
        print(f"{name}: {len(found)} thing(s) to look at")
        for (label, value), places in sorted(found.items()):
            places = sorted(places)
            more = f" (+{len(places) - 3} more)" if len(places) > 3 else ""
            print(f"  - {label}: {value!r} in {', '.join(places[:3])}{more}")
        total += len(found)
    if total:
        print("\nMove personal data to private/ (see scripts/private_files.sh), or add a known-good "
              "match to .privacy-allow.")
    sys.exit(1 if total else 0)


if __name__ == "__main__":
    main()
