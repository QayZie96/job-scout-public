# Notes for Claude sessions

## What this repo is
The **public**, generic version of Job Scout: a small Python tool that reads job feeds, screens, rates
and writes to a Google Sheet. It has an example profile only (`profiles/example-hr/`, `data/profile.txt`).
The real, private work happens in `job-scout` and `job-scout-app`.

## Rules
- It is public: **never** commit anything personal (CVs, names, emails, sheet links, keys, real profiles,
  the Greek employer lists from the private repos). `scripts/privacy_check.py` must pass.
- Never run code from the private repos here, and never copy private data into this repo.
- Layout: `scout/` (Python), `data/`, `profiles/`, `tests/`, `docs/`. Tests: `pip install -q gspread requests pytest`
  then `python -m pytest -q`. Don't add `push`/`pull_request` workflow triggers.
- Nothing runs by itself here: every workflow is by hand only.
- When a change makes a line here or in `README.md` outdated, rewrite that line in the same pull request.
