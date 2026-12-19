# EU EM Relocation Radar

Your personal, zero-subscription alternative to Relocate.me focused specifically on **Engineering Manager** and **Senior Engineering Manager** roles across Europe with verified **relocation support and/or visa sponsorship**.

## Files

- [`dashboard.html`](dashboard.html) — Self-contained interactive dashboard (open directly in any browser, no server required).
- [`scripts/fetch_jobs.py`](scripts/fetch_jobs.py) — Zero-dependency Python 3 scanner, negative-aware relocation/visa extractor, match scorer, history tracker, and HTML generator.
- [`scripts/template.html`](scripts/template.html) — Dashboard UI template (dark/light mode, card/table view, filters, localStorage tracking, export/import, LinkedIn boolean search links).
- [`config/companies.json`](config/companies.json) — Verified European tech/fintech ATS watchlist (Greenhouse, Ashby, Lever, SmartRecruiters, Recruitee, Workable), pinned direct URLs (including JOIN.com), and Arbeitnow feed settings.
- [`config/profile.json`](config/profile.json) — Match-scoring keywords derived from `rkulshreshtha_resume_EM_2page.tex`.
- [`data/jobs_state.json`](data/jobs_state.json) — Persistent history (`first_seen`, `last_seen`, `closed_at`, `is_new`).
- [`data/web_discovered.json`](data/web_discovered.json) — Verified extra roles discovered via web search outside the main ATS watchlist.
- [`data/scan_report.json`](data/scan_report.json) — Per-source scan health diagnostics.
- [`PROMPT.md`](PROMPT.md) — Standalone copy-paste AI prompt to reproduce or run this workflow anywhere.
- [`skill/eu-em-relocation-radar/SKILL.md`](skill/eu-em-relocation-radar/SKILL.md) — Reusable Antigravity skill.

## Quick Commands

```bash
# Run a fresh live scan and rebuild dashboard.html
python3 /Users/gurudev122/Desktop/Resume/LaTex/eu-em-dashboard/scripts/fetch_jobs.py

# Rebuild dashboard.html from cached state (no network)
python3 /Users/gurudev122/Desktop/Resume/LaTex/eu-em-dashboard/scripts/fetch_jobs.py --rebuild-only

# Pin any new job posting URL (Greenhouse or JOIN.com / JSON-LD career pages)
python3 /Users/gurudev122/Desktop/Resume/LaTex/eu-em-dashboard/scripts/fetch_jobs.py --add-url "https://join.com/companies/..." --company "Acme" --hub "DE"
```

## Opening the Dashboard

Open `eu-em-dashboard/dashboard.html` directly in Chrome/Safari/Firefox:

```bash
open /Users/gurudev122/Desktop/Resume/LaTex/eu-em-dashboard/dashboard.html
```

Your application statuses (`Saved`, `Applied`, `Interviewing`, `Dismissed`) and personal notes are saved automatically in browser `localStorage` and can be backed up via **Export State** / **Import** in the top-right bar.

## Why LinkedIn Isn't Scraped

LinkedIn gates job listings behind authentication walls, rate limits, and anti-bot checks, and prohibits automated scraping. Instead:
1. This tool scans public company ATS APIs directly (where most LinkedIn tech listings originate anyway!).
2. The **LinkedIn & Prompts** tab provides 1-click pre-filtered Boolean search links per European hub (`past week`, `relocation OR visa sponsorship`) so you can skim LinkedIn cleanly and pin interesting direct company URLs into `companies.json`.
3. Scheduled Antigravity runs also perform public web search discovery (`search_web`) across `greenhouse.io`, `ashbyhq.com`, `lever.co`, and `join.com`.
