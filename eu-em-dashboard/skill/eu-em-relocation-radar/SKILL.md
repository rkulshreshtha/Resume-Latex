---
name: eu-em-relocation-radar
description: Refreshes the personal EU Engineering Manager and Senior Engineering Manager relocation dashboard by scanning public ATS APIs, pinned career URLs, and public web search, verifying verbatim relocation/visa quotes, and updating dashboard.html.
---

# EU EM Relocation Radar Skill

Use this skill whenever the user asks to refresh, audit, expand, or rebuild their personal EU Engineering Manager relocation dashboard at `/Users/gurudev122/Desktop/Resume/LaTex/eu-em-dashboard/`.

## Workflow

1. **Run the deterministic ATS & pinned-URL scan:**
   ```bash
   python3 /Users/gurudev122/Desktop/Resume/LaTex/eu-em-dashboard/scripts/fetch_jobs.py
   ```
   Review the printed summary (sources OK, EU EM roles found, confirmed Reloc+Visa / Reloc / Visa Only / Verify counts, and any source errors).

2. **Run public web discovery for newly posted roles outside the watchlist:**
   Use web search with queries such as:
   - `site:job-boards.greenhouse.io OR site:boards.greenhouse.io ("Engineering Manager" OR "Senior Engineering Manager") ("help you relocate" OR "relocation package" OR "visa sponsorship") (London OR Berlin OR Amsterdam OR Stockholm OR Dublin OR Munich OR Barcelona OR Paris)`
   - `site:jobs.ashbyhq.com ("Engineering Manager" OR "Senior Engineering Manager") ("relocation" OR "visa sponsorship") (Europe OR London OR Berlin OR Amsterdam OR Stockholm OR Dublin OR Paris)`
   - `site:jobs.lever.co ("Engineering Manager" OR "Senior Engineering Manager") ("relocation" OR "visa sponsorship") (London OR Berlin OR Amsterdam OR Stockholm OR Dublin OR Paris OR Munich)`
   - `site:join.com "Engineering Manager" ("relocation" OR "visa") (Germany OR Berlin OR Munich OR Netherlands OR Amsterdam OR Europe)`

   Do **not** scrape LinkedIn or attempt to bypass login/CAPTCHA gates.

3. **Verify before adding:**
   - For any promising direct Greenhouse/JOIN URL, pin it cleanly:
     ```bash
     python3 /Users/gurudev122/Desktop/Resume/LaTex/eu-em-dashboard/scripts/fetch_jobs.py --add-url "<URL>" --company "<Company>" --hub "<CountryCode>"
     ```
   - For other verified non-ATS postings (after checking the exact JD wording for positive relocation/visa text and no disqualifiers like `"no sponsorship"` or `"right to work required"`), append structured JSON entries to `data/web_discovered.json` matching:
     ```json
     {
       "company": "Company Name",
       "title": "Engineering Manager",
       "location": "Berlin, Germany",
       "countries": ["Germany"],
       "flag": "🇩🇪",
       "work_mode": "Hybrid",
       "salary": "",
       "url": "https://...",
       "source": "web-discovery",
       "posted_at": "YYYY-MM-DD",
       "tier": "relocation_and_visa",
       "evidence": ["Verbatim sentence from job posting..."]
     }
     ```
   - Then rerun `fetch_jobs.py` so deduplication, match scoring, state history, and `dashboard.html` stay consistent.

4. **Check for broken watchlist entries:**
   If any company in `data/scan_report.json` fails repeatedly with HTTP 404 (migrated ATS), check its new career board and update `config/companies.json`.

5. **Report clearly:**
   Summarize:
   - Total sources scanned / OK, total EU EM roles checked, and confirmed counts by tier.
   - Any **newly discovered** confirmed roles since the previous scan (company, title, country/city, salary if disclosed, verbatim relocation quote, match score, and direct apply link).
   - Direct link to `dashboard.html`.
