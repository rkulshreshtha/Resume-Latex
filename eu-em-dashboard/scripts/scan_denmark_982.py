#!/usr/bin/env python3
"""
Reverse-scans the 982 Denmark Fast-Track certified companies across public ATS
APIs (Greenhouse, Ashby, Lever, SmartRecruiters, Recruitee, Workable,
Teamtailor, Personio) to identify:
  1. Which companies have live, verified Danish ATS boards
  2. Which boards have active IT / Software engineering roles
  3. Which boards have open Engineering Manager / Senior EM / Head / Director roles

Outputs detailed JSON report to data/denmark_reverse_scan.json.
"""

from __future__ import annotations

import concurrent.futures
import html as html_lib
import json
import re
import sys
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import fetch_jobs as fj

DK_FILE = ROOT / "data" / "denmark_fasttrack_companies.json"
OUT_FILE = ROOT / "data" / "denmark_reverse_scan.json"

LEGAL_SUFFIX_RE = re.compile(
    r"\b(?:a/s|aps|p/s|i/s|k/s|s/i|ivs|smba|amba|gmbh|ltd\.?|inc\.?|llc|ab|oy|asa|nv|bv|se|plc|corp\.?|"
    r"denmark|danmark|dk|nordics?|nordic|scandinavia|europe|international|holding|group|services?|solutions?|"
    r"technologies|technology|software|global|consulting|advisory|partners|capital|ventures|digital|filial|"
    r"af|ved|copenhagen|aarhus|odense|aalborg|systems?|bank|corp|corporation|limited|company|the)\b",
    re.I,
)

# Extra well-known exact slug aliases where legal name differs slightly from ATS slug
KNOWN_DK_SLUGS: dict[str, list[str]] = {
    "zebra a/s": ["flyingtigercopenhagen", "flyingtiger"],
    "dansk supermarked": ["sallinggroup"],
    "salling group": ["sallinggroup"],
    "novo nordisk": ["novonordisk"],
    "a.p. møller": ["maersk"],
    "maersk": ["maersk"],
    "mærsk": ["maersk"],
    "danske bank": ["danskebank"],
    "too good to go": ["toogoodtogo"],
    "zero north": ["zeronorth"],
    "ønskeskyen": ["onskeskyen", "oenskeskyen", "gowish"],
    "ørsted": ["orsted", "oersted"],
    "gn store nord": ["gn", "gnstorenord", "jabra"],
    "jyske bank": ["jyskebank"],
    "saxo bank": ["saxobank"],
    "simcorp": ["simcorp"],
    "netcompany": ["netcompany"],
    "siteimprove": ["siteimprove"],
    "trustpilot": ["trustpilot"],
    "pleo": ["pleo"],
    "lunar": ["lunar"],
    "monta": ["monta"],
    "templafy": ["templafy"],
    "corti": ["corti"],
    "zendesk": ["zendesk"],
    "unity": ["unity", "unity3d"],
    "milestone": ["milestonesystems", "milestone"],
    "trackunit": ["trackunit"],
    "kamstrup": ["kamstrup"],
    "systematic": ["systematic"],
    "trifork": ["trifork"],
    "bankdata": ["bankdata"],
    "penneo": ["penneo"],
    "orderyoyo": ["orderyoyo"],
    "peakon": ["workday"],
    "flsmidth": ["flsmidth"],
    "rambøll": ["ramboll"],
    "cowi": ["cowi"],
    "dfds": ["dfds"],
    "dsv": ["dsv"],
    "vestas": ["vestas"],
    "danfoss": ["danfoss"],
    "grundfos": ["grundfos"],
    "carlsberg": ["carlsberg", "carlsberggroup"],
    "coloplast": ["coloplast"],
    "demant": ["demant"],
    "pandora": ["pandora"],
    "bestseller": ["bestseller"],
    "legogroup": ["lego"],
    "lego": ["lego"],
    "3shape": ["3shape"],
    "kmd": ["kmd"],
    "nnit": ["nnit"],
    "visma": ["visma"],
    "eg": ["eg"],
    "valtech": ["valtech"],
    "knowit": ["knowit"],
    "capgemini": ["capgemini"],
    "accenture": ["accenture"],
    "deloitte": ["deloitte"],
    "kpmg": ["kpmg"],
    "pwc": ["pwc"],
    "ey": ["ey"],
    "nets": ["nets", "nexi"],
    "bec": ["bec"],
    "tryg": ["tryg"],
    "topdanmark": ["topdanmark"],
    "nordea": ["nordea"],
    "seb": ["seb"],
    "dnb": ["dnb"],
    "handelsbanken": ["handelsbanken"],
    "uber": ["uber"],
    "apple": ["apple"],
    "microsoft": ["microsoft"],
    "google": ["google"],
    "amazon": ["amazon"],
    "meta": ["meta"],
    "ibm": ["ibm"],
    "oracle": ["oracle"],
    "sap": ["sap"],
    "cisco": ["cisco"],
    "salesforce": ["salesforce"],
    "servicenow": ["servicenow"],
    "siemens": ["siemens"],
    "schneider": ["se", "schneiderelectric"],
    "abb": ["abb"],
    "hitachi": ["hitachi"],
    "zensai": ["zensai", "lms365"],
    "leapwork": ["leapwork"],
    "anyday": ["anyday"],
    "cardlay": ["cardlay"],
    "coinify": ["coinify"],
    "chainalysis": ["chainalysis"],
    "kapa": ["kapa"],
    "dreamdata": ["dreamdata"],
    "dixa": ["dixa"],
    "pento": ["pento"],
    "veo": ["veo", "veotechnologies"],
    "semlab": ["semlab"],
    "flatpay": ["flatpay"],
    "clerk": ["clerk"],
    "kompas": ["kompas"],
    "secomea": ["secomea"],
    "moxso": ["moxso"],
    "skytem": ["skytem"],
    "mapspeople": ["mapspeople"],
    "airhelp": ["airhelp"],
    "shape": ["shape"],
    "abacus": ["abacusmedicine"],
    "nkt": ["nkt"],
    "topsoe": ["topsoe", "haldortopsoe"],
    "topsoe a/s": ["topsoe"],
    "novonesis": ["novonesis"],
    "novozymes": ["novonesis", "novozymes"],
    "chr. hansen": ["novonesis", "chrhansen"],
    "lundbeck": ["lundbeck"],
    "leo pharma": ["leopharma"],
    "genmab": ["genmab"],
    "alk-abelló": ["alk"],
    "bavarian nordic": ["bavariannordic"],
    "ferrosan": ["ferrosan"],
    "radiometer": ["radiometer"],
    "velux": ["velux"],
    "rockwool": ["rockwool"],
    "niras": ["niras"],
    "tietoevry": ["tietoevry"],
    "conscia": ["conscia"],
    "atea": ["atea"],
    "tdc": ["tdcnet", "nuuday"],
    "nuuday": ["nuuday"],
    "norlys": ["norlys"],
    "telia": ["telia"],
    "telenor": ["telenor"],
    "e-conomic": ["vismaeconomic", "economic"],
    "podimo": ["podimo"],
    "vivino": ["vivino"],
    "labster": ["labster"],
    "komfo": ["komfo"],
    "queue-it": ["queueit", "queue-it"],
    "relewise": ["relewise"],
    "umain": ["umain"],
    "contractbook": ["contractbook"],
    "legalmonster": ["legalmonster"],
    "pluto": ["pluto"],
    "enalyzer": ["enalyzer"],
    "actimo": ["actimo"],
    "getwhy": ["getwhy"],
    "aganalytics": ["aganalytics"],
    "tectra": ["tectra"],
    "cbrain": ["cbrain"],
    "netip": ["netip"],
    "prodata": ["prodataconsult"],
    "seven": ["seven"],
    "epos": ["eposaudio", "epos"],
    "jabra": ["jabra", "gn"],
    "oticon": ["oticon", "demant"],
    "widex": ["ws-audiology", "wsa"],
    "ws audiology": ["wsaudiology", "wsa"],
    "universal robots": ["universalrobots", "universal-robots"],
    "mir": ["mobileindustrialrobots"],
    "mobile industrial robots": ["mobileindustrialrobots"],
    "teradyne": ["teradyne"],
    "better collective": ["bettercollective"],
    "komma": ["komma"],
    "dansk": ["danskebank"],
}

DK_LOC_RE = re.compile(
    r"\b(?:denmark|danmark|dk|copenhagen|københavn|kobenhavn|aarhus|århus|odense|aalborg|ålborg|"
    r"esbjerg|randers|kolding|horsens|vejle|roskilde|herning|silkeborg|næstved|fredericia|"
    r"ballerup|lyngby|kongens lyngby|søborg|soborg|glostrup|gladsaxe|gentofte|hellerup|"
    r"frederiksberg|valby|taastrup|tåstrup|brøndby|brondby|billund|hørsholm|horsholm|"
    r"birkerød|birkerod|bagsværd|bagsvaerd|herlev|albertslund|amager|nordhavn|ørestad|orestad|"
    r"sønderborg|sonderborg|bjerringbro|brande|nordborg|ikast|viborg|holstebro|kalundborg|"
    r"hillerød|hillerod|farum|allerød|allerod|køge|koge|helsingør|helsingor|skanderborg|struer|"
    r"middelfart|svendborg|ringsted|sorø|slagelse|give|padborg|varde|tønder|ringkøbing|ry|horsholm)\b",
    re.I,
)

IT_TITLE_RE = re.compile(
    r"""
    \b(?:software|backend|back-?end|frontend|front-?end|full-?stack|fullstack|
       platform|cloud|devops|devsecops|sre|site\s+reliability|data\s+engineer|
       data\s+platform|ml\s+engineer|ai\s+engineer|machine\s+learning|
       cyber\s*security|security\s+engineer|appsec|infosec|
       ios\s+engineer|ios\s+developer|android\s+engineer|android\s+developer|
       mobile\s+engineer|mobile\s+developer|web\s+developer|
       python|java|golang|typescript|react|node\.?js|rust|c\+\+|c#|dotnet|\.net|
       kubernetes|terraform|aws|azure|gcp|
       developer|programmer|coder|tech\s+lead|technical\s+lead|
       solution\s+architect|software\s+architect|cloud\s+architect|data\s+architect|
       enterprise\s+architect|engineering\s+manager|head\s+of\s+engineering|
       director\s+of\s+engineering|vp\s+engineering|cto|chief\s+technology|
       embedded\s+software|firmware|qa\s+engineer|qa\s+automation|sdet|
       automation\s+engineer|scrum\s+master|product\s+manager|it\s+architect|
       it\s+manager|systems?\s+engineer|network\s+engineer|database|dba|sap\s+developer)\b
    """,
    re.I | re.VERBOSE,
)

# Heuristic keyword check for companies whose ATS isn't public/matched
IT_NAME_HINT_RE = re.compile(
    r"\b(?:tech|technologies|technology|software|systems?|digital|data|cloud|cyber|security|"
    r"ai|ml|robotics|analytics|platform|games?|interactive|labs?|dev|code|it\b|telecom|"
    r"communications|networks?|semiconductor|microelectronics|automation|saas|pay|payments?|"
    r"fintech|bank|banking|insurance|finans|kredit|consulting|consult|solutions?|engineering|"
    r"media|streaming|music|medtech|healthtech|edtech|biotech|pharma|energy|wind|power|shipping|"
    r"logistics|audio|acoustics|electronics|optical|vision|3shape|zendesk|trustpilot|pleo|"
    r"siteimprove|netcompany|systematic|trifork|simcorp|kmd|nnit|visma|unity|corti|monta|"
    r"templafy|lunar|dixa|dreamdata|leapwork|veo|queue-it|penneo|cbrain|conscia|atea|tdc|norlys|"
    r"telenor|telia|accenture|deloitte|capgemini|kpmg|pwc|ey|ibm|microsoft|google|apple|"
    r"oracle|sap|cisco|salesforce|servicenow|uber|amazon|meta|maersk|lego|novo|vestas|danfoss|"
    r"grundfos|carlsberg|orsted|ørsted|demant|gn|coloplast|lundbeck|genmab|bestseller|pandora|"
    r"salling|dsv|dfds|ramboll|rambøll|cowi|niras|flsmidth|rockwool|velux|nkt|topsoe|novonesis|"
    r"tryg|topdanmark|nordea|danske|jyske|saxo|bankdata|bec|alm\.?\s*brand|nets|nexi|flatpay|"
    r"too good to go|zeronorth|ønskeskyen|podimo|vivino|labster|contractbook|chainalysis)\b",
    re.I,
)


def translit(s: str) -> list[str]:
    low = s.lower()
    v1 = low.replace("ø", "o").replace("æ", "ae").replace("å", "a").replace("é", "e").replace("ü", "u").replace("ö", "o").replace("ä", "a")
    v2 = low.replace("ø", "oe").replace("æ", "ae").replace("å", "aa").replace("é", "e").replace("ü", "u").replace("ö", "oe").replace("ä", "ae")
    out = [v1]
    if v2 != v1:
        out.append(v2)
    return out


def candidate_slugs(name: str) -> list[str]:
    low = name.lower().strip()
    slugs: list[str] = []

    def add(s: str) -> None:
        s = re.sub(r"[^a-z0-9-]+", "", s).strip("-")
        if 2 <= len(s) <= 36 and s not in slugs:
            slugs.append(s)

    for k, vals in KNOWN_DK_SLUGS.items():
        if k in low:
            for v in vals:
                add(v)

    for variant in translit(name):
        # Remove parenthetical notes
        v = re.sub(r"\([^)]*\)", " ", variant)
        v = re.sub(r"[&.,'\"/]+", " ", v)
        stripped = LEGAL_SUFFIX_RE.sub(" ", v)
        stripped = re.sub(r"\s+", " ", stripped).strip()
        if stripped:
            joined = stripped.replace(" ", "")
            hyphen = stripped.replace(" ", "-")
            add(joined)
            if "-" in hyphen:
                add(hyphen)
            # First word only if long enough & distinctive
            first = stripped.split()[0]
            if len(first) >= 5:
                add(first)
        # Also full name minus A/S / ApS / P/S only
        min_strip = re.sub(r"\b(?:a/s|aps|p/s|i/s|k/s|s/i|ivs|smba|amba|gmbh|ltd|inc|ab|oy)\b", " ", variant)
        min_strip = re.sub(r"[^a-z0-9]+", " ", min_strip).strip()
        if min_strip:
            add(min_strip.replace(" ", ""))
    return slugs[:4]


def fetch_url(url: str, timeout: int = 7) -> str | None:
    req = urllib.request.Request(url, headers={"User-Agent": fj.USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            if r.status == 200:
                return r.read().decode("utf-8", "replace")
    except Exception:
        pass
    return None


def probe_board(ats: str, slug: str) -> tuple[bool, list[dict[str, str]], str]:
    """Returns (ok, jobs[{title, location, url, body}], display_name)."""
    if ats == "greenhouse":
        txt = fetch_url(f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true", timeout=8)
        if not txt:
            return False, [], ""
        try:
            d = json.loads(txt)
            jobs = d.get("jobs") or []
            if not jobs:
                return False, [], ""
            out = []
            for j in jobs:
                locs = [(j.get("location") or {}).get("name") or ""]
                locs.extend((o.get("name") or "") for o in (j.get("offices") or []))
                out.append({
                    "title": j.get("title") or "",
                    "location": "; ".join(x for x in locs if x),
                    "url": j.get("absolute_url") or f"https://job-boards.greenhouse.io/{slug}/jobs/{j.get('id')}",
                    "body": j.get("content") or "",
                })
            return True, out, slug
        except Exception:
            return False, [], ""

    if ats == "ashby":
        txt = fetch_url(f"https://api.ashbyhq.com/posting-api/job-board/{slug}", timeout=8)
        if not txt:
            return False, [], ""
        try:
            d = json.loads(txt)
            jobs = d.get("jobs") or []
            if not jobs:
                return False, [], ""
            out = []
            for j in jobs:
                locs = [j.get("location") or ""]
                for sl in j.get("secondaryLocations") or []:
                    locs.append(sl.get("location", "") if isinstance(sl, dict) else str(sl))
                out.append({
                    "title": j.get("title") or "",
                    "location": "; ".join(x for x in locs if x),
                    "url": j.get("jobUrl") or f"https://jobs.ashbyhq.com/{slug}/{j.get('id')}",
                    "body": j.get("descriptionHtml") or j.get("descriptionPlain") or "",
                })
            return True, out, slug
        except Exception:
            return False, [], ""

    if ats == "lever":
        txt = fetch_url(f"https://api.lever.co/v0/postings/{slug}?mode=json", timeout=8)
        if not txt:
            return False, [], ""
        try:
            jobs = json.loads(txt)
            if not isinstance(jobs, list) or not jobs:
                return False, [], ""
            out = []
            for j in jobs:
                cats = j.get("categories") or {}
                locs = [cats.get("location") or ""] + list(cats.get("allLocations") or [])
                out.append({
                    "title": j.get("text") or "",
                    "location": "; ".join(x for x in locs if x),
                    "url": j.get("hostedUrl") or "",
                    "body": j.get("descriptionPlain") or j.get("description") or "",
                })
            return True, out, slug
        except Exception:
            return False, [], ""

    if ats == "smartrecruiters":
        txt = fetch_url(f"https://api.smartrecruiters.com/v1/companies/{slug}/postings?limit=100", timeout=8)
        if not txt:
            return False, [], ""
        try:
            d = json.loads(txt)
            jobs = d.get("content") or []
            if not jobs:
                return False, [], ""
            cname = (jobs[0].get("company") or {}).get("name") or slug
            out = []
            for j in jobs:
                lo = j.get("location") or {}
                loc = lo.get("fullLocation") or ", ".join(x for x in [lo.get("city"), lo.get("country")] if x)
                out.append({
                    "title": j.get("name") or "",
                    "location": loc,
                    "url": f"https://jobs.smartrecruiters.com/{slug}/{j.get('id')}",
                    "body": "",  # detail fetched only for EM hits!
                })
            return True, out, cname
        except Exception:
            return False, [], ""

    if ats == "recruitee":
        txt = fetch_url(f"https://{slug}.recruitee.com/api/offers/", timeout=7)
        if not txt:
            return False, [], ""
        try:
            d = json.loads(txt)
            offers = d.get("offers") or []
            if not offers:
                return False, [], ""
            out = []
            for o in offers:
                loc = ", ".join(x for x in [o.get("city"), o.get("country")] if x) or o.get("location") or ""
                out.append({
                    "title": o.get("title") or "",
                    "location": loc,
                    "url": o.get("careers_url") or "",
                    "body": f"{o.get('description', '')}\n{o.get('requirements', '')}",
                })
            return True, out, slug
        except Exception:
            return False, [], ""

    if ats == "workable":
        txt = fetch_url(f"https://apply.workable.com/api/v1/widget/accounts/{slug}", timeout=7)
        if not txt:
            return False, [], ""
        try:
            d = json.loads(txt)
            jobs = d.get("jobs") or []
            if not jobs:
                return False, [], ""
            out = []
            for j in jobs:
                loc = ", ".join(x for x in [j.get("city"), j.get("state"), j.get("country")] if x)
                out.append({
                    "title": j.get("title") or "",
                    "location": loc,
                    "url": j.get("url") or j.get("shortlink") or "",
                    "body": "",
                })
            return True, out, d.get("name") or slug
        except Exception:
            return False, [], ""

    if ats == "teamtailor":
        txt = fetch_url(f"https://{slug}.teamtailor.com/jobs.rss", timeout=7)
        if not txt or "<item>" not in txt:
            return False, [], ""
        try:
            root = ET.fromstring(txt)
            ch = root.find("channel")
            if ch is None:
                return False, [], ""
            ch_title = (ch.findtext("title") or slug).strip()
            out = []
            for item in ch.findall("item"):
                t = (item.findtext("title") or "").strip()
                link = (item.findtext("link") or "").strip()
                desc = item.findtext("description") or ""
                # Teamtailor RSS includes tt:location tags sometimes
                loc_vals = []
                for elem in item.iter():
                    if elem.tag.endswith("location") or elem.tag.endswith("city") or elem.tag.endswith("country"):
                        if elem.text and elem.text.strip():
                            loc_vals.append(elem.text.strip())
                loc = ", ".join(dict.fromkeys(loc_vals))
                out.append({"title": t, "location": loc, "url": link, "body": desc})
            if not out:
                return False, [], ""
            return True, out, ch_title
        except Exception:
            return False, [], ""

    if ats == "personio":
        txt = fetch_url(f"https://{slug}.jobs.personio.de/xml", timeout=7)
        if not txt or "<position>" not in txt:
            return False, [], ""
        try:
            root = ET.fromstring(txt)
            out = []
            for pos in root.findall("position"):
                t = (pos.findtext("name") or "").strip()
                office = (pos.findtext("office") or "").strip()
                pid = (pos.findtext("id") or "").strip()
                descs = " ".join((jd.findtext("value") or "") for jd in pos.findall(".//jobDescription"))
                out.append({
                    "title": t,
                    "location": office,
                    "url": f"https://{slug}.jobs.personio.de/job/{pid}",
                    "body": descs,
                })
            if not out:
                return False, [], ""
            return True, out, slug
        except Exception:
            return False, [], ""

    return False, [], ""


def main() -> None:
    dk_data = json.loads(DK_FILE.read_text(encoding="utf-8"))
    raw_names: list[str] = dk_data["companies"]
    print(f"Loaded {len(raw_names)} Denmark Fast-Track companies.")

    # Map unique candidate slugs back to originating Danish company name(s)
    slug_to_companies: dict[str, list[str]] = {}
    for name in raw_names:
        for sl in candidate_slugs(name):
            slug_to_companies.setdefault(sl, []).append(name)

    # Prioritise top 1-2 slugs per company first (still covers ~1,300 slugs x 7 ATS -> fast!)
    primary_slugs: set[str] = set()
    for name in raw_names:
        for sl in candidate_slugs(name)[:2]:
            primary_slugs.add(sl)

    print(f"Probing {len(primary_slugs)} unique slugs across 8 public ATS platforms...")
    ats_list = ["greenhouse", "ashby", "lever", "smartrecruiters", "recruitee", "workable", "teamtailor", "personio"]

    tasks = [(ats, sl) for sl in sorted(primary_slugs) for ats in ats_list]
    print(f"Total lightweight HTTP checks: {len(tasks)}")

    verified_dk: list[dict[str, Any]] = []
    other_hits: list[dict[str, Any]] = []
    seen_boards: set[tuple[str, str]] = set()

    def worker(pair: tuple[str, str]) -> dict[str, Any] | None:
        ats, sl = pair
        ok, jobs, display = probe_board(ats, sl)
        if not ok:
            return None
        dk_jobs = [j for j in jobs if DK_LOC_RE.search(f"{j['location']} {j['title']}")]
        it_jobs = [j for j in jobs if IT_TITLE_RE.search(j["title"])]
        dk_it_jobs = [j for j in dk_jobs if IT_TITLE_RE.search(j["title"])]
        em_jobs = []
        for j in jobs:
            is_em, lvl = fj.classify_role(j["title"])
            if is_em:
                in_dk = bool(DK_LOC_RE.search(f"{j['location']} {j['title']}"))
                is_eu, cts, _ = fj.detect_europe_locations(j["location"])
                if in_dk or is_eu:
                    reloc = fj.analyze_relocation(fj.html_to_lines(j["body"])) if j["body"] else {"tier": "unchecked", "evidence": []}
                    em_jobs.append({
                        "title": j["title"],
                        "level": lvl,
                        "location": j["location"],
                        "in_dk": in_dk,
                        "countries": cts,
                        "url": j["url"],
                        "tier": reloc["tier"],
                        "evidence": reloc["evidence"],
                    })
        return {
            "ats": ats,
            "slug": sl,
            "display_name": display,
            "matched_companies": slug_to_companies.get(sl, [])[:5],
            "total_jobs": len(jobs),
            "dk_jobs": len(dk_jobs),
            "it_jobs": len(it_jobs),
            "dk_it_jobs": len(dk_it_jobs),
            "em_jobs": em_jobs,
            "sample_dk_locs": list(dict.fromkeys(j["location"] for j in dk_jobs if j["location"]))[:5],
        }

    done = 0
    with concurrent.futures.ThreadPoolExecutor(max_workers=40) as ex:
        for res in ex.map(worker, tasks, chunksize=8):
            done += 1
            if done % 1500 == 0:
                print(f"  progress: {done}/{len(tasks)} checks ({len(verified_dk)} DK boards verified)...")
            if res is None:
                continue
            key = (res["ats"], res["slug"])
            if key in seen_boards:
                continue
            seen_boards.add(key)
            if res["dk_jobs"] > 0:
                verified_dk.append(res)
            else:
                other_hits.append(res)

    verified_dk.sort(key=lambda r: (-len([e for e in r["em_jobs"] if e["in_dk"]]), -r["dk_it_jobs"], -r["dk_jobs"]))

    # Also build heuristic IT/Tech candidate list from all 982 for targeted web discovery
    it_name_candidates = [n for n in raw_names if IT_NAME_HINT_RE.search(n)]

    summary = {
        "total_fasttrack_companies": len(raw_names),
        "unique_slugs_probed": len(primary_slugs),
        "verified_dk_boards": len(verified_dk),
        "verified_dk_with_it": sum(1 for r in verified_dk if r["dk_it_jobs"] > 0 or r["it_jobs"] > 0),
        "verified_dk_with_em": sum(1 for r in verified_dk if any(e["in_dk"] for e in r["em_jobs"])),
        "verified_dk_with_eu_em": sum(1 for r in verified_dk if r["em_jobs"]),
        "non_dk_slug_collisions_ignored": len(other_hits),
        "it_name_hint_count": len(it_name_candidates),
    }

    OUT_FILE.write_text(json.dumps({
        "summary": summary,
        "verified_dk_boards": verified_dk,
        "other_hits_sample": [r for r in other_hits if r["em_jobs"]][:40],
        "it_name_candidates": it_name_candidates,
    }, indent=2, ensure_ascii=False), encoding="utf-8")

    print("\n=== DENMARK 982 REVERSE SCAN SUMMARY ===")
    print(json.dumps(summary, indent=2))
    print("\n=== VERIFIED DK BOARDS WITH OPEN EM ROLES ===")
    for r in verified_dk:
        if r["em_jobs"]:
            print(f"  {r['ats']:15s} | {r['slug']:22s} | {r['matched_companies'][0]} | DK={r['dk_jobs']} IT={r['dk_it_jobs']} | EM={len(r['em_jobs'])}")
            for e in r["em_jobs"]:
                flag = "DK" if e["in_dk"] else "EU"
                print(f"      [{flag}] {e['title']} | {e['location']} | tier={e['tier']} | {e['url']}")

    print("\n=== OTHER VERIFIED DK BOARDS WITH IT/SOFTWARE ROLES (NO EM YET) ===")
    for r in verified_dk:
        if not r["em_jobs"] and (r["dk_it_jobs"] > 0 or r["it_jobs"] > 0):
            print(f"  {r['ats']:15s} | {r['slug']:22s} | {r['matched_companies'][0]} | DK={r['dk_jobs']} DK_IT={r['dk_it_jobs']} Total_IT={r['it_jobs']}")


if __name__ == "__main__":
    main()
