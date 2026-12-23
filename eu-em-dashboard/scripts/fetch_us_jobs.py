#!/usr/bin/env python3
"""
US H-1B Engineering Manager Tracker (zero-dependency companion to fetch_jobs.py).
Scans verified US tech/fintech/AI/SaaS employers from config/us_h1b_companies.json
(sourced from H1B_Visa-2023.xlsx), detects US locations, extracts verbatim visa /
work-authorization / relocation quotes (rejecting explicit non-sponsors, US-citizen
restrictions, and no-relocation postings), scores fit against config/profile.json,
and persists active/closed history to data/us_jobs_state.json.
"""

from __future__ import annotations

import concurrent.futures
import datetime as dt
import html as html_lib
import json
import re
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
US_COMPANIES_FILE = ROOT / "config" / "us_h1b_companies.json"
US_STATE_FILE = ROOT / "data" / "us_jobs_state.json"

US_TIER_RANK = {
    "us_reloc_and_visa": 4,
    "us_visa_sponsor": 3,
    "us_h1b_active": 2,
    "us_h1b_transfer": 1,
    "rejected": 0,
}

US_STATE_MAP = {
    "california": "CA", "new york": "NY", "washington": "WA", "texas": "TX",
    "massachusetts": "MA", "illinois": "IL", "colorado": "CO", "georgia": "GA",
    "florida": "FL", "virginia": "VA", "north carolina": "NC", "pennsylvania": "PA",
    "arizona": "AZ", "utah": "UT", "minnesota": "MN", "ohio": "OH",
    "new jersey": "NJ", "oregon": "OR", "michigan": "MI", "maryland": "MD",
    "district of columbia": "DC",
}

US_CITY_STATE = {
    "san francisco": "CA", "palo alto": "CA", "mountain view": "CA", "sunnyvale": "CA",
    "santa clara": "CA", "menlo park": "CA", "redwood city": "CA", "san mateo": "CA",
    "san jose": "CA", "foster city": "CA", "oakland": "CA", "san diego": "CA",
    "los angeles": "CA", "culver city": "CA", "santa monica": "CA", "irvine": "CA",
    "new york": "NY", "new york city": "NY", "nyc": "NY", "brooklyn": "NY",
    "seattle": "WA", "bellevue": "WA", "redmond": "WA", "kirkland": "WA",
    "austin": "TX", "dallas": "TX", "houston": "TX", "plano": "TX",
    "boston": "MA", "cambridge": "MA", "somerville": "MA",
    "chicago": "IL", "denver": "CO", "boulder": "CO", "atlanta": "GA",
    "miami": "FL", "raleigh": "NC", "durham": "NC", "charlotte": "NC",
    "pittsburgh": "PA", "philadelphia": "PA", "phoenix": "AZ", "scottsdale": "AZ",
    "salt lake city": "UT", "lehi": "UT", "minneapolis": "MN", "portland": "OR",
    "detroit": "MI", "mclean": "VA", "arlington": "VA", "reston": "VA",
    "jersey city": "NJ", "hoboken": "NJ", "washington, dc": "DC", "washington d.c.": "DC",
}

US_LOC_RE = re.compile(
    r"\b(?:united\s+states|u\.s\.a?\.?|usa|san\s+francisco|new\s+york|nyc|seattle|bellevue|"
    r"redmond|austin|chicago|boston|los\s+angeles|san\s+jose|palo\s+alto|mountain\s+view|"
    r"sunnyvale|santa\s+clara|menlo\s+park|redwood\s+city|san\s+mateo|foster\s+city|san\s+diego|"
    r"oakland|denver|boulder|atlanta|miami|dallas|houston|raleigh|durham|charlotte|"
    r"washington,?\s*d\.?c\.?|arlington,?\s*va|mclean|reston|phoenix|scottsdale|portland|"
    r"minneapolis|pittsburgh|detroit|salt\s+lake|lehi|philadelphia|jersey\s+city|hoboken|"
    r"brooklyn|culver\s+city|santa\s+monica|irvine|remote\s*[-–—,/(\s]*(?:us|usa|united\s+states))\b"
    r"|,\s*(?:CA|NY|WA|TX|MA|IL|CO|GA|FL|VA|NC|PA|AZ|UT|MN|OH|NJ|OR|MI|MD|DC)\b"
)

CANADA_RE = re.compile(r"\b(?:toronto|vancouver|montreal|ottawa|waterloo|calgary|canada)\b", re.I)
NON_US_RE = re.compile(
    r"\b(?:india|bengaluru|bangalore|hyderabad|pune|noida|gurgaon|uk|united\s+kingdom|london|"
    r"dublin|ireland|germany|berlin|munich|france|paris|netherlands|amsterdam|spain|madrid|"
    r"barcelona|poland|warsaw|krakow|mexico|brazil|sao\s+paulo|australia|sydney|melbourne|"
    r"singapore|tokyo|japan|korea|seoul|israel|tel\s+aviv|sweden|stockholm|denmark|copenhagen|"
    r"romania|bucharest|portugal|lisbon|italy|milan|switzerland|zurich|colombia|argentina|"
    r"philippines|manila|estonia|lithuania|czech|prague|austria|vienna|taiwan|china|shanghai|beijing)\b",
    re.I,
)

US_SALARY_RANGE_RE = re.compile(
    r"\$\s?\d{2,3},\d{3}(?:\.\d{2})?\s*(?:[-–—]|to)\s*\$?\s*\d{2,3},\d{3}(?:\.\d{2})?(?:\s*(?:USD|per\s+year|/\s*yr|annually))?"
    r"|\$\s?\d{2,3}\s*[kK]\s*[-–—]\s*\$?\s*\d{2,3}\s*[kK]",
    re.I,
)
US_SALARY_SINGLE_RE = re.compile(r"\$\s?\d{3},\d{3}(?:\.\d{2})?")

# Negative / restricted patterns (explicitly disallow international H-1B relocation)
US_NEG_RE = re.compile(
    r"(?:cannot|unable\s+to|will\s+not|does\s+not|do\s+not|don't|not\s+(?:able|eligible|currently\s+able|offering|providing)\s+(?:to\s+)?)\s*(?:provide\s+|offer\s+)?(?:visa\s+|work\s+authorization\s+)?sponsor"
    r"|no\s+visa\s+sponsorship"
    r"|without\s+(?:future\s+|current\s+|the\s+need\s+for\s+|requiring\s+)?(?:employer\s+)?(?:visa\s+)?sponsorship"
    r"|not\s+eligible\s+for\s+(?:relocation|visa\s+sponsorship|sponsorship)"
    r"|no\s+relocation(?:\s+assistance|\s+package|\s+support)?"
    r"|not\s+offering\s+relocation"
    r"|\bu\.?\s*s\.?\s+citizenship\s+(?:is\s+)?(?:required|due\s+to)"
    r"|\bcitizenship\s+(?:is\s+)?(?:required|due\s+to)"
    r"|must\s+be\s+a\s+u\.?\s*s\.?\s+(?:citizen|national|person)"
    r"|u\.?\s*s\.?\s+citizen\s+or\s+(?:national|lawful\s+permanent\s+resident|permanent\s+resident)"
    r"|permanent\s+resident\s*\(i\.e\."
    r"|itar\s+(?:restricted|compliance|requirement)"
    r"|export\s+control\s+(?:restricted|license)",
    re.I,
)

# Positive visa sponsorship patterns (strict — avoids "sponsor engineers' growth" & "sponsored life insurance")
US_POS_VISA_RE = re.compile(
    r"visa\s+sponsorship\s*:\s*we\s+(?:do\s+|can\s+|will\s+)?sponsor"
    r"|we\s+(?:do\s+|can\s+|will\s+|are\s+able\s+to\s+|are\s+happy\s+to\s+|proudly\s+)?sponsor\s+(?:work\s+)?visas?"
    r"|we\s+(?:do\s+|can\s+|will\s+)?sponsor\s+(?:h-?1b|immigration|work\s+authorization)"
    r"|h-?1b\s+(?:visa\s+)?sponsorship\s+(?:is\s+)?(?:available|offered|provided|supported)"
    r"|visa\s+sponsorship\s+(?:is\s+)?(?:available|offered|provided|supported)"
    r"|supports?\s+work\s+authorization(?:\s+and\s+relocation)?"
    r"|open\s+to\s+(?:visa\s+)?sponsorship",
    re.I,
)

# Positive relocation ASSISTANCE patterns (strict — avoids "ability to relocate to Pittsburgh")
US_POS_RELOC_RE = re.compile(
    r"supports?\s+work\s+authorization\s+and\s+relocation"
    r"|relocation\s+(?:assistance|support|package|stipend|bonus|reimbursement)\s+(?:is\s+)?(?:available|offered|provided|included)?"
    r"|we\s+(?:offer|provide|cover|support)\s+(?:a\s+)?relocation"
    r"|full\s+relocation(?:\s+support|\s+package|\s+assistance)?",
    re.I,
)

# Sentence extractor for clean verbatim snippets
US_SNIPPET_RE = re.compile(
    r"[^.!?\n]{0,90}(?:visa\s+sponsor|we\s+do\s+sponsor|h-?1b|work\s+authorization|relocation|citizenship|u\.?\s*s\.?\s+citizen|permanent\s+resident|export\s+control|itar|cannot\s+sponsor|unable\s+to\s+sponsor|will\s+not\s+sponsor)[^.!?\n]{0,220}",
    re.I,
)


def detect_us_locations(loc_str: str) -> tuple[bool, list[str]]:
    """Returns (is_us, state_or_hub_labels)."""
    if not loc_str:
        return False, []
    low = loc_str.lower()
    explicit_us = bool(re.search(r"\b(?:united\s+states|u\.s\.a?\.?|usa)\b", loc_str, re.I))
    has_ca_city = bool(re.search(r"\b(?:san\s+francisco|new\s+york|nyc|seattle|bellevue|austin|chicago|boston|palo\s+alto|mountain\s+view|sunnyvale|santa\s+clara|san\s+jose|menlo\s+park|foster\s+city|pittsburgh|los\s+angeles|atlanta|denver|miami|dallas|remote\s*[-–,]?\s*us)\b", low))

    if not explicit_us and not US_LOC_RE.search(loc_str):
        return False, []
    if CANADA_RE.search(low) and not explicit_us and not has_ca_city:
        return False, []
    if NON_US_RE.search(low) and not explicit_us and not has_ca_city:
        return False, []

    hubs: list[str] = []
    if re.search(r"\bremote\b", low) and (explicit_us or "remote - us" in low or "remote, us" in low or "us remote" in low or not has_ca_city):
        hubs.append("Remote - US")
    for city, st in US_CITY_STATE.items():
        if re.search(r"\b" + re.escape(city) + r"\b", low) and st not in hubs:
            hubs.append(st)
    for st_name, abbr in US_STATE_MAP.items():
        if re.search(r"\b" + re.escape(st_name) + r"\b", low) and abbr not in hubs:
            hubs.append(abbr)
    for m in re.finditer(r",\s*(CA|NY|WA|TX|MA|IL|CO|GA|FL|VA|NC|PA|AZ|UT|MN|OH|NJ|OR|MI|MD|DC)\b", loc_str):
        if m.group(1) not in hubs:
            hubs.append(m.group(1))
    if not hubs:
        hubs.append("US")
    return True, hubs


def extract_us_salary(text: str, comp_override: str = "") -> str:
    if comp_override and "$" in comp_override:
        return comp_override.strip()[:60]
    m = US_SALARY_RANGE_RE.search(text or "")
    if m:
        return re.sub(r"\s+", " ", m.group(0)).strip()
    m2 = US_SALARY_SINGLE_RE.search(text or "")
    if m2:
        return m2.group(0).strip() + "+"
    return ""


def _clean_plain(raw_html_or_text: str) -> str:
    # Greenhouse double-escapes HTML (&lt;p&gt;...&lt;/p&gt;), so unescape FIRST.
    txt = html_lib.unescape(raw_html_or_text or "")
    txt = html_lib.unescape(txt)
    # Remove inline spans/strong/em cleanly so pay ranges stay intact
    txt = re.sub(r"(?i)</?(?:span|strong|b|em|i|a|u|small|sup|sub)[^>]*>", "", txt)
    # Turn block boundaries into sentence delimiters
    txt = re.sub(r"(?i)</?(?:p|div|li|br|h[1-6]|tr|ul|ol|table|td|th)[^>]*>", ". ", txt)
    txt = re.sub(r"<[^>]+>", " ", txt)
    txt = txt.replace("\xa0", " ").replace("&nbsp;", " ")
    # Collapse redundant punctuation/whitespace from adjacent block tags
    txt = re.sub(r"(?:\.\s*){2,}", ". ", txt)
    txt = re.sub(r"\s+", " ", txt).strip(" .")
    return txt


def analyze_us_visa(plain_text: str, h1b_2023: dict[str, Any]) -> tuple[str, bool, bool, list[str], list[str]]:
    """Classify a US posting strictly against negative rules first, then explicit positive rules,
    falling back to FY2023 USCIS H-1B approval history.
    Returns (tier, has_relocation, has_visa, evidence_lines, negative_notes).
    """
    init_a = int(h1b_2023.get("init_app") or 0)
    cont_a = int(h1b_2023.get("cont_app") or 0)
    neg_notes: list[str] = []
    pos_visa_ev: list[str] = []
    pos_reloc_ev: list[str] = []

    # Check sentence-by-sentence cleanly (protecting abbreviations like U.S. from splitting)
    norm_text = re.sub(r"\bU\.\s*S\.", "US", plain_text or "")
    norm_text = re.sub(r"\be\.\s*g\.", "eg", norm_text)
    norm_text = re.sub(r"\bi\.\s*e\.", "ie", norm_text)
    sentences = re.split(r"(?<=[.!?])\s+|\s+\|\s+", norm_text)
    for s in sentences:
        sc = s.strip(" \t\r\n.-•")
        if len(sc) < 8 or sc.endswith("?"):
            continue
        # Skip EEO boilerplate
        if re.search(r"do\s+not\s+discriminate\s+on\s+the\s+basis", sc, re.I):
            continue
        # Always check explicit negative disqualifiers FIRST
        if US_NEG_RE.search(sc):
            neg_notes.append(sc[:240])
            continue
        # Skip boilerplate template prompt strings like "Relocation Statement: Insert whether..." for positive checks
        if re.search(r"\binsert\s+whether\b", sc, re.I):
            continue
        if US_POS_VISA_RE.search(sc):
            pos_visa_ev.append(sc[:260])
        if US_POS_RELOC_RE.search(sc) and not re.search(r"\bnot\s+eligible\b", sc, re.I):
            if re.search(r"supports?|available|offered|provided|included|we\s+(?:offer|provide|cover)", sc, re.I):
                pos_reloc_ev.append(sc[:240])

    # Explicit negative disqualifier always wins
    if neg_notes:
        return "rejected", False, False, [], neg_notes[:2]

    # Deduplicate evidence preserving order
    ev: list[str] = []
    for line in pos_visa_ev + pos_reloc_ev:
        if line not in ev:
            ev.append(line)

    has_visa = bool(pos_visa_ev)
    has_reloc = bool(pos_reloc_ev)

    if has_visa and has_reloc:
        return "us_reloc_and_visa", True, True, ev[:3], []
    if has_visa:
        # Capture Anthropic-style full visa policy paragraph cleanly
        m = re.search(r"(Visa sponsorship:\s*We do sponsor visas![^.]{0,200}\.(?:[^.]{0,220}\.)?)", plain_text or "", re.I)
        if m:
            ev = [re.sub(r"\s+", " ", m.group(1)).strip()]
        return "us_visa_sponsor", False, True, ev[:3], []
    if has_reloc:
        # Relocation assistance offered, sponsorship unstated — pair with H-1B history
        ev.append(f"FY2023 H-1B filings: {init_a} Initial / {cont_a} Continuing approvals — verify new H-1B sponsorship.")
        return "us_h1b_active" if init_a >= 1 else "us_h1b_transfer", True, False, ev[:3], []

    # Silent JD — categorize strictly by FY2023 Initial vs Continuing approvals
    if init_a >= 1:
        return (
            "us_h1b_active",
            False,
            False,
            [f"JD silent on visa/relocation. FY2023 USCIS H-1B: {init_a} Initial / {cont_a} Continuing approvals (verify current sponsorship & fee policy)."],
            [],
        )
    return (
        "us_h1b_transfer",
        False,
        False,
        [f"JD silent on visa/relocation. FY2023 USCIS H-1B: 0 Initial / {cont_a} Continuing approvals (transfers/extensions only in 2023 — harder from India without prior H-1B/L-1)."],
        [],
    )


def _build_us_record(
    fj: Any,
    entry: dict[str, Any],
    title: str,
    location: str,
    url: str,
    raw_html_or_text: str,
    updated_at: Any,
    profile: dict[str, Any],
    workplace_type: str = "",
    comp_override: str = "",
) -> dict[str, Any] | None:
    is_em, level = fj.classify_role(title)
    if not is_em:
        return None
    is_us, hubs = detect_us_locations(location)
    if not is_us:
        return None

    plain = _clean_plain(raw_html_or_text)
    h1b = entry.get("h1b_2023") or {}
    tier, has_reloc, has_visa, evidence, neg_notes = analyze_us_visa(plain, h1b)
    salary = extract_us_salary(plain, comp_override)
    score, matched_kws, breakdown = fj.score_job(title, plain, profile)

    wm = "Unspecified"
    low_wm = (workplace_type + " " + location).lower()
    if "remote" in low_wm:
        wm = "Remote"
    elif "hybrid" in low_wm:
        wm = "Hybrid"
    elif "onsite" in low_wm or "on-site" in low_wm or "in-person" in low_wm or "office" in low_wm:
        wm = "Onsite"

    return {
        "id": fj.make_job_id("US:" + entry["name"], title, url),
        "company": entry["name"],
        "title": title.strip(),
        "level": level,
        "location": re.sub(r"\s+", " ", location).strip()[:140],
        "countries": hubs,
        "flag": "🇺🇸",
        "work_mode": wm,
        "salary": salary,
        "url": url,
        "source": entry["ats"],
        "posted_at": fj.normalize_date(str(updated_at or "")),
        "tier": tier,
        "has_relocation": has_reloc,
        "has_visa": has_visa,
        "evidence": evidence,
        "negative_notes": neg_notes,
        "match_score": score,
        "matched_keywords": matched_kws,
        "score_breakdown": breakdown,
        "tags": entry.get("tags", []),
        "h1b_2023": h1b,
        "status": "active",
    }


def _fetch_us_company(fj: Any, entry: dict[str, Any], profile: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    name = entry["name"]
    ats = entry["ats"].lower()
    slug = entry["slug"]
    records: list[dict[str, Any]] = []
    total_jobs = 0
    try:
        if ats == "greenhouse":
            data = fj.http_get_json(f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true", timeout=22)
            jobs = data.get("jobs") or []
            total_jobs = len(jobs)
            for j in jobs:
                rec = _build_us_record(
                    fj, entry,
                    title=j.get("title") or "",
                    location=(j.get("location") or {}).get("name") or "",
                    url=j.get("absolute_url") or "",
                    raw_html_or_text=j.get("content") or "",
                    updated_at=j.get("updated_at") or "",
                    profile=profile,
                )
                if rec:
                    records.append(rec)
        elif ats == "ashby":
            data = fj.http_get_json(f"https://api.ashbyhq.com/posting-api/job-board/{slug}", timeout=22)
            jobs = data.get("jobs") or []
            total_jobs = len(jobs)
            for j in jobs:
                locs = [j.get("location") or ""] + [s.get("locationName") or "" for s in (j.get("secondaryLocations") or [])]
                loc = " | ".join(x for x in locs if x)
                comp = ""
                if isinstance(j.get("compensation"), dict):
                    comp = str(j["compensation"].get("compensationTierSummary") or "")
                rec = _build_us_record(
                    fj, entry,
                    title=j.get("title") or "",
                    location=loc,
                    url=j.get("jobUrl") or "",
                    raw_html_or_text=j.get("descriptionPlain") or j.get("descriptionHtml") or "",
                    updated_at=j.get("publishedAt") or "",
                    profile=profile,
                    workplace_type=str(j.get("workplaceType") or ""),
                    comp_override=comp,
                )
                if rec:
                    records.append(rec)
        elif ats == "lever":
            jobs = fj.http_get_json(f"https://api.lever.co/v0/postings/{slug}?mode=json", timeout=22)
            if isinstance(jobs, list):
                total_jobs = len(jobs)
                for j in jobs:
                    cats = j.get("categories") or {}
                    locs = [cats.get("location") or ""] + list(cats.get("allLocations") or [])
                    loc = " | ".join(dict.fromkeys(x for x in locs if x))
                    lists_txt = " ".join((l.get("text") or "") + " " + (l.get("content") or "") for l in (j.get("lists") or []))
                    desc = f"{j.get('descriptionPlain') or ''} {lists_txt} {j.get('additionalPlain') or ''}"
                    rec = _build_us_record(
                        fj, entry,
                        title=j.get("text") or "",
                        location=loc,
                        url=j.get("hostedUrl") or "",
                        raw_html_or_text=desc,
                        updated_at=j.get("createdAt") or "",
                        profile=profile,
                        workplace_type=str(j.get("workplaceType") or ""),
                    )
                    if rec:
                        records.append(rec)
        elif ats == "workday":
            host, tenant, site = slug.split("|")
            api_url = f"https://{host}/wday/cxs/{tenant}/{site}/jobs"
            seen_paths: set[str] = set()
            candidates: list[dict[str, Any]] = []
            for q in ("Engineering Manager", "Senior Engineering Manager"):
                offset = 0
                while offset < 60:
                    data = fj.http_post_json(api_url, {"appliedFacets": {}, "limit": 20, "offset": offset, "searchText": q}, timeout=20)
                    total_jobs = max(total_jobs, int(data.get("total") or 0))
                    posts = data.get("jobPostings") or []
                    if not posts:
                        break
                    for p in posts:
                        ep = p.get("externalPath") or ""
                        if not ep or ep in seen_paths:
                            continue
                        seen_paths.add(ep)
                        is_em, _ = fj.classify_role(p.get("title") or "")
                        if not is_em:
                            continue
                        loc_hint = p.get("locationsText") or ""
                        if re.search(r"\b(?:india|noida|bangalore|bucharest|london|munich|paris|basel|israel|tokyo|china|poland|mexico)\b", loc_hint, re.I) and "location" not in loc_hint.lower():
                            continue
                        candidates.append(p)
                    offset += len(posts)
                    if offset >= int(data.get("total") or 0):
                        break
            for p in candidates[:25]:
                ep = p["externalPath"]
                try:
                    det = fj.http_get_json(f"https://{host}/wday/cxs/{tenant}/{site}{ep}", timeout=16)
                except Exception:
                    continue
                jpi = det.get("jobPostingInfo") or {}
                loc_parts = []
                if jpi.get("location"):
                    loc_parts.append(str(jpi["location"]))
                for al in jpi.get("additionalLocations") or []:
                    if al and str(al) not in loc_parts:
                        loc_parts.append(str(al))
                country_name = ((jpi.get("country") or {}).get("descriptor")) or ""
                if country_name and country_name not in " ".join(loc_parts):
                    loc_parts.append(str(country_name))
                loc_str = "; ".join(loc_parts) or (p.get("locationsText") or "")
                job_url = jpi.get("externalUrl") or f"https://{host}/en-US/{site}{ep}"
                rec = _build_us_record(
                    fj, entry,
                    title=jpi.get("title") or p.get("title") or "",
                    location=loc_str,
                    url=job_url,
                    raw_html_or_text=jpi.get("jobDescription") or "",
                    updated_at=jpi.get("startDate") or "",
                    profile=profile,
                    workplace_type=str(jpi.get("remoteType") or ""),
                )
                if rec:
                    records.append(rec)
        else:
            return [], {"company": name, "ats": ats, "slug": slug, "region": "US", "status": f"unsupported ats: {ats}", "total_jobs": 0, "eu_em_jobs": 0, "confirmed_reloc": 0}
    except Exception as e:
        return [], {"company": name, "ats": ats, "slug": slug, "region": "US", "status": f"error: {str(e)[:70]}", "total_jobs": 0, "eu_em_jobs": 0, "confirmed_reloc": 0}

    confirmed = sum(1 for r in records if r["tier"] in ("us_reloc_and_visa", "us_visa_sponsor"))
    kept = sum(1 for r in records if r["tier"] != "rejected")
    return records, {
        "company": name, "ats": ats, "slug": slug, "region": "US",
        "status": "ok", "total_jobs": total_jobs,
        "eu_em_jobs": kept, "confirmed_reloc": confirmed,
    }


def _update_us_state(fj: Any, fresh: list[dict[str, Any]], now_iso: str) -> list[dict[str, Any]]:
    state = fj.load_json(US_STATE_FILE, {"jobs": {}, "scan_count": 0})
    jobs_map: dict[str, dict[str, Any]] = state.get("jobs", {})
    scan_count = int(state.get("scan_count", 0)) + 1
    today = now_iso[:10]

    kept = [r for r in fresh if r["tier"] != "rejected"]
    seen_ids = set()
    for r in kept:
        jid = r["id"]
        seen_ids.add(jid)
        prev = jobs_map.get(jid)
        if prev:
            r["first_seen"] = prev.get("first_seen", today)
            r["last_seen"] = today
            r["closed_at"] = None
            r["status"] = "active"
            r["is_new"] = False
            try:
                if (dt.date.fromisoformat(today) - dt.date.fromisoformat(r["first_seen"])).days <= 3 and scan_count > 1:
                    r["is_new"] = True
            except Exception:
                pass
        else:
            r["first_seen"] = today
            r["last_seen"] = today
            r["closed_at"] = None
            r["status"] = "active"
            r["is_new"] = scan_count > 1
        jobs_map[jid] = r

    for jid, prev in jobs_map.items():
        if jid not in seen_ids and prev.get("status") == "active":
            prev["status"] = "closed"
            prev["closed_at"] = today
            prev["is_new"] = False

    fj.save_json(US_STATE_FILE, {"last_updated": now_iso, "scan_count": scan_count, "jobs": jobs_map})
    return list(jobs_map.values())


def run_us_scan(fj: Any, profile: dict[str, Any], now_iso: str) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    cfg = fj.load_json(US_COMPANIES_FILE, {"companies": []})
    companies = cfg.get("companies") or []
    all_recs: list[dict[str, Any]] = []
    sources: list[dict[str, Any]] = []

    with concurrent.futures.ThreadPoolExecutor(max_workers=12) as ex:
        futs = [ex.submit(_fetch_us_company, fj, entry, profile) for entry in companies]
        for fut in concurrent.futures.as_completed(futs):
            recs, diag = fut.result()
            all_recs.extend(recs)
            sources.append(diag)

    # Deduplicate by normalized URL
    by_url: dict[str, dict[str, Any]] = {}
    for r in all_recs:
        key = r["url"].split("?")[0].rstrip("/")
        if key not in by_url or US_TIER_RANK.get(r["tier"], 0) > US_TIER_RANK.get(by_url[key]["tier"], 0):
            by_url[key] = r
    deduped = list(by_url.values())
    rejected_cnt = sum(1 for r in deduped if r["tier"] == "rejected")

    all_jobs = _update_us_state(fj, deduped, now_iso)
    all_jobs.sort(
        key=lambda j: (
            0 if j.get("status") == "active" else 1,
            -US_TIER_RANK.get(j.get("tier", "us_h1b_transfer"), 0),
            -int(j.get("match_score", 0)),
            -int((j.get("h1b_2023") or {}).get("init_app", 0)),
            j.get("posted_at") or j.get("first_seen") or "",
        )
    )
    sources.sort(key=lambda s: (-s.get("confirmed_reloc", 0), -s.get("eu_em_jobs", 0), s.get("company", "")))

    active = [j for j in all_jobs if j.get("status") == "active"]
    ok_cnt = sum(1 for s in sources if s.get("status") == "ok")
    meta = {
        "companies_scanned": len(sources),
        "companies_ok": ok_cnt,
        "total_raw_jobs": sum(s.get("total_jobs", 0) for s in sources),
        "us_em_total": len(deduped),
        "rejected_restricted": rejected_cnt,
        "active_counts": {
            "us_reloc_and_visa": sum(1 for j in active if j["tier"] == "us_reloc_and_visa"),
            "us_visa_sponsor": sum(1 for j in active if j["tier"] == "us_visa_sponsor"),
            "us_h1b_active": sum(1 for j in active if j["tier"] == "us_h1b_active"),
            "us_h1b_transfer": sum(1 for j in active if j["tier"] == "us_h1b_transfer"),
            "new": sum(1 for j in active if j.get("is_new")),
        },
        "sources": sources,
    }
    return all_jobs, meta


if __name__ == "__main__":
    import sys
    sys.path.insert(0, str(ROOT / "scripts"))
    import fetch_jobs as fj_mod
    prof = fj_mod.load_json(fj_mod.PROFILE_FILE, {"scoring_buckets": []})
    now = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    jobs, meta = run_us_scan(fj_mod, prof, now)
    ac = meta["active_counts"]
    print(
        f"US H-1B Scan: {meta['companies_ok']}/{meta['companies_scanned']} OK, "
        f"{meta['total_raw_jobs']} postings, {meta['us_em_total']} US EM roles -> "
        f"{ac['us_reloc_and_visa']} WorkAuth+Reloc | {ac['us_visa_sponsor']} Visa Sponsor | "
        f"{ac['us_h1b_active']} 2023 Init | {ac['us_h1b_transfer']} 2023 Cont Only | "
        f"{meta['rejected_restricted']} rejected/restricted."
    )
