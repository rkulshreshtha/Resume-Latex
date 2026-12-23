#!/usr/bin/env python3
"""
EU Engineering Manager Relocation Radar
Zero-dependency Python 3 collector that scans public ATS APIs (Greenhouse, Ashby,
Lever, SmartRecruiters, Recruitee, Workable, Arbeitnow), pinned career URLs
(e.g. JOIN.com), and agent-discovered web postings (data/web_discovered.json),
extracts verbatim relocation & visa sponsorship evidence, scores fit against the
candidate profile, persists history, and builds a self-contained dashboard.html.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import datetime as dt
import hashlib
import html as html_lib
import json
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
CONFIG_DIR = ROOT / "config"
DATA_DIR = ROOT / "data"
SCRIPTS_DIR = ROOT / "scripts"
COMPANIES_FILE = CONFIG_DIR / "companies.json"
PROFILE_FILE = CONFIG_DIR / "profile.json"
STATE_FILE = DATA_DIR / "jobs_state.json"
WEB_DISCOVERED_FILE = DATA_DIR / "web_discovered.json"
REPORT_FILE = DATA_DIR / "scan_report.json"
TEMPLATE_FILE = SCRIPTS_DIR / "template.html"
DASHBOARD_FILE = ROOT / "dashboard.html"

USER_AGENT = "Mozilla/5.0 (compatible; EU-EM-Relocation-Radar/1.0; personal-job-search)"

# ---------------------------------------------------------------------------
# Role Title Filtering
# ---------------------------------------------------------------------------

ROLE_INCLUDE_RE = re.compile(
    r"""
    \b(?:senior|sr\.?|staff|principal|lead|group)?\s*
    (?:software\s+|platform\s+|backend\s+|back-?end\s+|frontend\s+|front-?end\s+|
       full-?stack\s+|mobile\s+|ios\s+|android\s+|web\s+|data\s+|ml\s+|ai\s+|
       machine\s+learning\s+|infrastructure\s+|infra\s+|cloud\s+|security\s+|
       site\s+reliability\s+|sre\s+|product\s+|core\s+|payments?\s+|fintech\s+|
       developer\s+experience\s+|devex\s+|runtime\s+|systems?\s+|applied\s+ai\s+|
       distributed\s+systems?\s+|trust\s+|risk\s+|identity\s+|merchant\s+|
       consumer\s+|growth\s+|api\s+|checkout\s+|observability\s+|search\s+|
       delivery\s+|quality\s+|qa\s+|test\s+|analytics\s+|genai\s+|llm\s+)?
    engineering\s+manager\b
    |
    \b(?:senior\s+|sr\.?\s+)?software\s+(?:development|engineering)\s+manager\b
    |
    \bmanager,?\s+(?:software\s+engineering|software\s+development|engineering|
       backend\s+engineering|platform\s+engineering|mobile\s+engineering|
       frontend\s+engineering|data\s+engineering|ml\s+engineering|ai\s+engineering|
       infrastructure\s+engineering|cloud\s+engineering|security\s+engineering|
       site\s+reliability(?:\s+engineering)?)\b
    |
    \bhead\s+of\s+(?:software\s+)?engineering\b
    |
    \bdirector\s+of\s+(?:software\s+)?engineering\b
    |
    \bengineering\s+director\b
    """,
    re.IGNORECASE | re.VERBOSE,
)

ROLE_EXCLUDE_RE = re.compile(
    r"""
    \b(?:sales|solutions?|pre-?sales|field|customer|forward\s+deployed|partner|
       support|value|account|client|gtm|revenue|commercial|technical\s+account|
       mechanical|electrical|civil|chemical|structural|industrial|manufacturing|
       facilities|construction|process|plant|hvac|battery|thermal|automotive|
       avionics|aerospace|silicon|asic|fpga|pcb|validation|compliance\s+hardware|
       supply\s+chain|logistics|clinical|biomedical|acoustic|optical|mechatronics|
       robotics\s+hardware|embedded\s+hardware|verification\s+hardware|
       intern|internship|graduate|trainee|apprentice)\b
    """,
    re.IGNORECASE | re.VERBOSE,
)


def classify_role(title: str) -> tuple[bool, str]:
    t = re.sub(r"\s+", " ", (title or "").strip())
    if not t:
        return False, ""
    if not ROLE_INCLUDE_RE.search(t):
        return False, ""
    if ROLE_EXCLUDE_RE.search(t):
        return False, ""
    low = t.lower()
    if "director" in low:
        return True, "Director"
    if "head of" in low:
        return True, "Head of Eng"
    if re.search(r"\b(senior|sr\.?|staff|principal|group)\b", low):
        return True, "Senior EM"
    return True, "EM"


# ---------------------------------------------------------------------------
# Europe Location Detection
# ---------------------------------------------------------------------------

NON_EU_QUALIFIERS_RE = re.compile(
    r"\b(?:london,?\s*(?:on|ontario|canada)|dublin,?\s*(?:oh|ohio|ca|california|ga)|"
    r"paris,?\s*(?:tx|texas|tn)|rome,?\s*(?:ga|ny)|cambridge,?\s*(?:ma|massachusetts)|"
    r"birmingham,?\s*(?:al|alabama)|york,?\s*pa|oxford,?\s*(?:ms|oh)|"
    r"manchester,?\s*(?:nh|ct)|bristol,?\s*(?:ct|pa|tn|va)|plymouth,?\s*mn)\b",
    re.IGNORECASE,
)

# Order matters: check countries and unambiguous cities
EU_PATTERNS: list[tuple[str, str, re.Pattern[str]]] = [
    ("UK", "🇬🇧", re.compile(r"\b(united kingdom|uk|england|scotland|wales|london|cardiff|manchester|edinburgh|cambridge|oxford|bristol|glasgow|belfast|birmingham|leeds|brighton)\b", re.I)),
    ("Germany", "🇩🇪", re.compile(r"\b(germany|deutschland|berlin|munich|münchen|muenchen|hamburg|frankfurt|cologne|köln|koeln|stuttgart|düsseldorf|duesseldorf|leipzig|dresden|karlsruhe|heidelberg|hanover|hannover|bonn|nuremberg|nürnberg)\b", re.I)),
    ("Netherlands", "🇳🇱", re.compile(r"\b(netherlands|the netherlands|holland|amsterdam|rotterdam|utrecht|eindhoven|the hague|den haag|delft|groningen|haarlem|leiden)\b", re.I)),
    ("Sweden", "🇸🇪", re.compile(r"\b(sweden|sverige|stockholm|gothenburg|göteborg|malmö|malmo|uppsala)\b", re.I)),
    ("Ireland", "🇮🇪", re.compile(r"\b(ireland|dublin|cork|galway|limerick)\b", re.I)),
    ("France", "🇫🇷", re.compile(r"\b(france|paris|lyon|toulouse|nantes|bordeaux|lille|nice|grenoble|montpellier|marseille)\b", re.I)),
    ("Spain", "🇪🇸", re.compile(r"\b(spain|españa|espana|madrid|barcelona|valencia|seville|sevilla|malaga|málaga|bilbao|granada)\b", re.I)),
    ("Switzerland", "🇨🇭", re.compile(r"\b(switzerland|schweiz|suisse|zurich|zürich|geneva|genève|geneve|basel|bern|lausanne|zug|winterthur)\b", re.I)),
    ("Denmark", "🇩🇰", re.compile(r"\b(denmark|danmark|copenhagen|københavn|kobenhavn|aarhus|århus|odense|aalborg|esbjerg|fredericia|billund|kolding|vejle|ballerup|lyngby|søborg|soborg|glostrup|frederiksberg|valby|herning|silkeborg|roskilde|hørsholm|horsholm)\b", re.I)),
    ("Poland", "🇵🇱", re.compile(r"\b(poland|polska|warsaw|warszawa|krakow|kraków|wroclaw|wrocław|gdansk|gdańsk|poznan|poznań|lodz|katowice)\b", re.I)),
    ("Finland", "🇫🇮", re.compile(r"\b(finland|suomi|helsinki|espoo|tampere|turku|oulu)\b", re.I)),
    ("Norway", "🇳🇴", re.compile(r"\b(norway|norge|oslo|bergen|trondheim|stavanger)\b", re.I)),
    ("Austria", "🇦🇹", re.compile(r"\b(austria|österreich|oesterreich|vienna|wien|graz|linz|salzburg|innsbruck)\b", re.I)),
    ("Portugal", "🇵🇹", re.compile(r"\b(portugal|lisbon|lisboa|porto|braga|coimbra)\b", re.I)),
    ("Belgium", "🇧🇪", re.compile(r"\b(belgium|belgique|brussels|bruxelles|antwerp|antwerpen|ghent|gent|leuven)\b", re.I)),
    ("Czechia", "🇨🇿", re.compile(r"\b(czech republic|czechia|prague|praha|brno)\b", re.I)),
    ("Estonia", "🇪🇪", re.compile(r"\b(estonia|tallinn|tartu)\b", re.I)),
    ("Lithuania", "🇱🇹", re.compile(r"\b(lithuania|vilnius|kaunas)\b", re.I)),
    ("Latvia", "🇱🇻", re.compile(r"\b(latvia|riga)\b", re.I)),
    ("Romania", "🇷🇴", re.compile(r"\b(romania|bucharest|bucuresti|cluj|cluj-napoca|timisoara|iasi)\b", re.I)),
    ("Hungary", "🇭🇺", re.compile(r"\b(hungary|budapest)\b", re.I)),
    ("Italy", "🇮🇹", re.compile(r"\b(italy|italia|milan|milano|rome|roma|turin|torino|bologna|florence|firenze)\b", re.I)),
    ("Luxembourg", "🇱🇺", re.compile(r"\b(luxembourg)\b", re.I)),
    ("Greece", "🇬🇷", re.compile(r"\b(greece|athens|thessaloniki)\b", re.I)),
    ("Bulgaria", "🇧🇬", re.compile(r"\b(bulgaria|sofia|plovdiv)\b", re.I)),
    ("Serbia", "🇷🇸", re.compile(r"\b(serbia|belgrade|novi sad)\b", re.I)),
    ("Croatia", "🇭🇷", re.compile(r"\b(croatia|zagreb|split)\b", re.I)),
    ("Slovakia", "🇸🇰", re.compile(r"\b(slovakia|bratislava)\b", re.I)),
    ("Slovenia", "🇸🇮", re.compile(r"\b(slovenia|ljubljana)\b", re.I)),
    ("Cyprus", "🇨🇾", re.compile(r"\b(cyprus|limassol|nicosia)\b", re.I)),
    ("Malta", "🇲🇹", re.compile(r"\b(malta|valletta|sliema)\b", re.I)),
    ("Iceland", "🇮🇸", re.compile(r"\b(iceland|reykjavik)\b", re.I)),
    ("Europe (Remote/Hub)", "🇪🇺", re.compile(r"\b(europe|european union|eu\b|emea)\b", re.I)),
]

NON_EU_ONLY_RE = re.compile(
    r"\b(united states|usa|u\.s\.|u\.s\.a|canada|india|bengaluru|bangalore|hyderabad|pune|mumbai|delhi|chennai|noida|gurgaon|"
    r"san francisco|new york|nyc|seattle|austin|boston|chicago|los angeles|denver|atlanta|miami|toronto|vancouver|montreal|"
    r"singapore|tokyo|japan|sydney|melbourne|australia|brazil|são paulo|sao paulo|mexico|argentina|colombia|israel|tel aviv|dubai|uae|china|beijing|shanghai|hong kong|taiwan|korea|seoul|philippines|manila|indonesia|vietnam|nigeria|south africa|kenya|egypt)\b",
    re.I,
)


def detect_europe_locations(location_text: str) -> tuple[bool, list[str], str]:
    """Returns (is_europe, matched_countries, primary_flag)."""
    if not location_text:
        return False, [], "🌍"
    raw = re.sub(r"\s+", " ", location_text).strip()
    # Strip known North-American city collisions (London ON, Dublin OH, etc.)
    cleaned = NON_EU_QUALIFIERS_RE.sub(" ", raw)
    # Also strip trailing US state codes like ", CA" ", NY" ", TX" ", MA" ", OH" ", IL" ", WA"
    segments = [s.strip() for s in re.split(r"[;|•\n]+|\s/\s", cleaned) if s.strip()]
    matched_countries: list[str] = []
    primary_flag = "🇪🇺"

    def scan_chunk(chunk: str) -> None:
        nonlocal primary_flag
        # Ignore chunks that look strictly like "City, XX" (US 2-letter state other than EU/UK/NL/DE/SE/IE/FR/ES/CH/DK/PL/FI/NO/AT/PT/BE/CZ/EE/LT/LV/RO/HU/IT/LU/GR/BG/RS/HR)
        if re.search(r",\s*(?:AL|AK|AZ|AR|CA|CO|CT|FL|GA|HI|ID|IL|IN|IA|KS|KY|LA|ME|MD|MA|MI|MN|MS|MO|MT|NE|NV|NH|NJ|NM|NY|NC|ND|OH|OK|OR|PA|RI|SC|SD|TN|TX|UT|VT|VA|WA|WV|WI|WY|DC|BC|ON|QC|AB)\b", chunk):
            return
        # Handle special case: "DE" in US is Delaware — only match explicit "Germany" / German cities
        for country, flag, pat in EU_PATTERNS:
            if country == "Europe (Remote/Hub)" and matched_countries:
                continue
            if pat.search(chunk):
                if country not in matched_countries:
                    if not matched_countries:
                        primary_flag = flag
                    matched_countries.append(country)

    for seg in segments:
        scan_chunk(seg)

    # Extra guard: if "Remote" + "Americas" / "APAC" / "US" with no EU match -> False
    if not matched_countries:
        return False, [], "🌍"
    # If ONLY "Europe (Remote/Hub)" matched and the string clearly restricts to US/India/etc.
    if matched_countries == ["Europe (Remote/Hub)"]:
        if re.search(r"\b(emea|europe)\b", cleaned, re.I) is None:
            return False, [], "🌍"
    # Drop generic "Europe (Remote/Hub)" if specific countries also matched
    if len(matched_countries) > 1 and "Europe (Remote/Hub)" in matched_countries:
        matched_countries = [c for c in matched_countries if c != "Europe (Remote/Hub)"]
    return True, matched_countries, primary_flag


def detect_work_mode(location_text: str, full_text: str, is_remote_flag: bool | None = None, workplace_type: str = "") -> str:
    combined = f"{workplace_type} {location_text}".lower()
    if "hybrid" in combined:
        return "Hybrid"
    if is_remote_flag is True or "remote" in combined or "distributed" in combined or "work from anywhere" in combined:
        return "Remote"
    if "on-site" in combined or "onsite" in combined or "in-office" in combined or "in office" in combined:
        return "Onsite"
    sample = full_text[:3000].lower()
    if re.search(r"\bhybrid\b.{0,40}\b(office|days|week|model|work|role)\b", sample) or re.search(r"\b(2|3|two|three)\s+days?\s+(a|per)\s+week\s+(in|from)\s+(the\s+)?office\b", sample):
        return "Hybrid"
    if re.search(r"\bfully remote\b|\b100%\s*remote\b|\bremote[- ]first\b|\bremote\s+(in|across)\s+(europe|eu|uk|germany|the netherlands)\b", sample):
        return "Remote"
    return "Unspecified"


# ---------------------------------------------------------------------------
# Relocation & Visa Sponsorship Evidence Extractor (Negative-Aware)
# ---------------------------------------------------------------------------

NEGATIVE_SENTENCE_RE = re.compile(
    r"""
    \b(?:no|not|without|unable\s+to|cannot|can't|do\s+not|don't|does\s+not|doesn't|
       won't|will\s+not|not\s+able\s+to|not\s+offering|not\s+currently\s+offering|
       not\s+eligible\s+for|ineligible\s+for|exclude[sd]?|excluding)\b
    .{0,45}
    \b(?:relocat\w*|visa\s+sponsor\w*|work\s+permit\s+sponsor\w*|sponsorship|
       moving\s+allowance|relocation\s+package|relocation\s+assistance|relocation\s+support)\b
    |
    \b(?:relocation|relocation\s+costs?|visa\s+sponsorship|sponsorship|work\s+permit\s+sponsorship)\b
    .{0,30}
    \b(?:is|are)\s+not\s+(?:available|offered|provided|supported|included|possible|covered)\b
    |
    \bnot\s+sponsor(?:ing)?\s+(?:visas?|work\s+permits?|candidates?)\b
    |
    \bmust\s+(?:already\s+)?(?:have|hold|possess)\s+(?:the\s+)?(?:legal\s+)?
    (?:right|authori[sz]ation|eligibility)\s+to\s+work\b
    |
    \bvalid\s+(?:eu|uk|german|dutch|swedish|irish|swiss|french|spanish|polish|work)\s+
    (?:work\s+)?permit\s+(?:is\s+)?required\b
    |
    \bno\s+visa\s+sponsorship\b|\bno\s+sponsorship\b|\bno\s+relocation\b
    """,
    re.IGNORECASE | re.VERBOSE,
)

# Strong positive relocation offers (explicit employer support)
STRONG_RELOC_RE = re.compile(
    r"""
    \b(?:we|company|team)\s+(?:can|will|'ll|do|are\s+happy\s+to|are\s+able\s+to|also|proudly|gladly)?
    \s*(?:help\s+you\s+relocate|assist\s+(?:you\s+)?(?:in|with)\s+relocat\w*|
       support\s+(?:your\s+)?relocat\w*|offer\s+(?:a\s+)?(?:full\s+|generous\s+|comprehensive\s+)?relocat\w*|
       provide\s+(?:a\s+)?(?:full\s+|generous\s+|comprehensive\s+)?relocat\w*|
       cover\s+(?:your\s+)?relocat\w*|fund\s+(?:your\s+)?relocat\w*)
    |
    \b(?:full|generous|comprehensive|international|tailored|financial|paid|complete)?\s*
    relocation\s+(?:support|package|assistance|allowance|budget|stipend|bonus|compensation|
       reimbursement|grant|benefits?|costs?\s+covered|help|services?|program|programme|aid)\b
    |
    \brelocation\s+(?:is\s+)?(?:available|offered|provided|supported|included|covered)\b
    |
    \b(?:moving|settling[- ]in)\s+(?:allowance|package|stipend|bonus|assistance|support)\b
    |
    \b(?:assist(?:ance)?|support|help)\s+with\s+(?:relocation|moving\s+costs|paperwork.{0,25}travel|
       housing.{0,30}relocat\w*)\b
    |
    \bone\s+month\s+of\s+furnished\s+accommodation\b
    |
    \btemporary\s+(?:housing|accommodation)\b.{0,50}\brelocat\w*
    """,
    re.IGNORECASE | re.VERBOSE,
)

# Strong positive visa sponsorship offers
STRONG_VISA_RE = re.compile(
    r"""
    \b(?:we|company|team)\s+(?:can|will|'ll|do|are\s+happy\s+to|are\s+able\s+to|also|gladly)?
    \s*(?:sponsor\s+(?:your\s+)?(?:work\s+visas?|visa|visas|work\s+permit|work\s+permits|immigration|eu\s+blue\s+card)|
       offer\s+(?:full\s+)?(?:visa|work\s+permit|immigration)\s+sponsor\w*|
       provide\s+(?:full\s+)?(?:visa|work\s+permit|immigration)\s+sponsor\w*|
       support\s+(?:your\s+)?(?:visa|work\s+permit|eu\s+blue\s+card|blue\s+card|skilled\s+worker|
          highly\s+skilled\s+migrant|hsm|immigration)|
       assist\s+(?:you\s+)?with\s+(?:your\s+)?(?:visa|work\s+permit|eu\s+blue\s+card|blue\s+card|
          skilled\s+worker|highly\s+skilled\s+migrant|immigration|paperwork))
    |
    \b(?:full\s+|international\s+|tier\s*2\s+|skilled\s+worker\s+|eu\s+blue\s+card\s+|
       blue\s+card\s+|highly\s+skilled\s+migrant\s+|hsm\s+|ind\s+)?
    (?:visa|work\s+permit)\s+sponsorship\s+(?:is\s+)?(?:available|offered|provided|included|supported|possible)\b
    |
    \b(?:visa|work\s+permit)\s+sponsorship\s*[—–\-:,]\s*(?:yes|available|offered|provided|included|supported)\b
    |
    \b(?:full|comprehensive|paid)\s+(?:visa|work\s+permit)\s+(?:sponsorship|support|assistance)\b
    |
    \bsponsor(?:ed|s|ing)?\s+(?:work\s+visas?|visas?|work\s+permits?|skilled\s+worker\s+visas?|eu\s+blue\s+cards?)\b
    |
    \bcertificate\s+of\s+sponsorship\b
    |
    \b(?:visa\s+support|work\s+permit\s+support|visa\s+assistance|work\s+permit\s+assistance)\b
    |
    \b(?:visa\s+sponsorship\s+and\s+relocation|relocation\s+and\s+visa\s+sponsorship)\b
    |
    \bwe\s+are\s+a\s+(?:registered|recognized|recognised|licensed|ind)\s+sponsor\b
    |
    \b(?:recognized|recognised|registered|licensed)\s+(?:ind\s+)?visa\s+sponsor\b
    |
    \beu\s+blue\s+card\s+(?:support|sponsorship|assistance|eligible|welcome)\b
    """,
    re.IGNORECASE | re.VERBOSE,
)

# Weak / ambiguous mentions (kept behind "Needs Verify" toggle)
WEAK_MENTION_RE = re.compile(
    r"""
    \b(?:relocation\s+(?:considered|may\s+be|negotiable|possible|depends)|
       open\s+to\s+relocat\w*|
       30%\s*(?:tax\s+)?ruling|
       highly\s+skilled\s+migrant|
       immigration\s+(?:support|assistance|guidance)|
       blue\s+card|
       visa\s+sponsorship)\b
    """,
    re.IGNORECASE | re.VERBOSE,
)

# Screening questions that must NOT trigger positive offers (e.g. "Will you require visa sponsorship?")
QUESTION_NOISE_RE = re.compile(
    r"""
    \b(?:will\s+you\s+(?:now\s+or\s+in\s+the\s+future\s+)?(?:require|need)|
       do\s+you\s+(?:now\s+or\s+in\s+the\s+future\s+)?(?:require|need)|
       are\s+you\s+(?:currently\s+)?(?:legally\s+)?(?:authori[sz]ed|eligible|willing\s+to\s+relocate|open\s+to\s+relocat)|
       if\s+not\s+(?:currently\s+)?(?:based|located).{0,40}willing\s+to\s+relocate|
       require\s+(?:visa\s+)?sponsorship\s+to\s+work)\b
    """,
    re.IGNORECASE | re.VERBOSE,
)


def html_to_lines(raw_html: str) -> list[str]:
    if not raw_html:
        return []
    # Unescape first if entities were double-encoded (some Greenhouse boards do &lt;p&gt;)
    text = raw_html
    if "&lt;p" in text or "&lt;div" in text or "&lt;li" in text:
        text = html_lib.unescape(text)
    # Remove script/style blocks
    text = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", text, flags=re.I | re.S)
    # Turn block boundaries into newlines
    text = re.sub(r"</?(?:p|div|li|br|h[1-6]|tr|ul|ol|section|article|blockquote)[^>]*>", "\n", text, flags=re.I)
    text = re.sub(r"<[^>]+>", " ", text)
    text = html_lib.unescape(text)
    text = text.replace("\xa0", " ").replace("\u200b", "").replace("\r", "\n")
    lines: list[str] = []
    for raw_line in text.split("\n"):
        line = re.sub(r"\s+", " ", raw_line).strip()
        if not line:
            continue
        # Split very long paragraphs into sentence-like chunks while keeping short bullets intact
        if len(line) > 260:
            parts = re.split(r"(?<=[.!?])\s+(?=[A-Z✈️✅🏠🌍🚀•\-])", line)
            for p in parts:
                p = p.strip()
                if p:
                    lines.append(p)
        else:
            lines.append(line)
    return lines


def analyze_relocation(lines: list[str]) -> dict[str, Any]:
    reloc_quotes: list[str] = []
    visa_quotes: list[str] = []
    weak_quotes: list[str] = []
    neg_quotes: list[str] = []

    def add_unique(bucket: list[str], snippet: str, limit: int = 3) -> None:
        s = snippet.strip()
        if len(s) > 240:
            s = s[:237].rstrip() + "..."
        norm = re.sub(r"\W+", " ", s.lower()).strip()
        if norm and len(bucket) < limit and all(
            re.sub(r"\W+", " ", existing.lower()).strip() != norm for existing in bucket
        ):
            bucket.append(s)

    # Split multi-sentence lines so a sentence like "We sponsor work visas. Relocation costs are not covered."
    # preserves the positive visa offer while flagging the negative relocation clause separately.
    sentences: list[str] = []
    for line in lines:
        parts = re.split(r"(?<=[.!?])\s+(?=[A-Z✈️✅🏠🌍🚀•\-])", line)
        sentences.extend(p.strip() for p in parts if p.strip())

    for line in sentences:
        low = line.lower()
        # Quick keyword gate
        if not any(k in low for k in ("relocat", "visa", "sponsor", "permit", "blue card", "30% ruling", "30% tax", "moving allowance", "settling", "furnished accommodation", "immigration")):
            continue

        # Skip pure application form questions
        if line.endswith("?") and QUESTION_NOISE_RE.search(line):
            continue

        if NEGATIVE_SENTENCE_RE.search(line):
            add_unique(neg_quotes, line, limit=2)
            continue

        has_reloc = bool(STRONG_RELOC_RE.search(line))
        has_visa = bool(STRONG_VISA_RE.search(line))

        if has_reloc:
            add_unique(reloc_quotes, line, limit=3)
        if has_visa:
            add_unique(visa_quotes, line, limit=3)
        if not has_reloc and not has_visa:
            if QUESTION_NOISE_RE.search(line):
                continue
            if WEAK_MENTION_RE.search(line):
                add_unique(weak_quotes, line, limit=2)

    # Check if there's an explicit blanket negative WITHOUT stronger explicit positives
    if reloc_quotes and visa_quotes:
        tier = "relocation_and_visa"
    elif reloc_quotes:
        tier = "relocation"
    elif visa_quotes:
        tier = "visa_only"
    elif neg_quotes:
        tier = "rejected"
    elif weak_quotes:
        tier = "verify"
    else:
        tier = "rejected"

    # Guard: if a company says "cannot sponsor" / "no relocation" specifically in neg_quotes AND only weak positives, reject
    if neg_quotes and tier in ("relocation", "visa_only", "relocation_and_visa"):
        # Keep only if positive evidence is strong; annotate warning!
        pass

    evidence = []
    for q in reloc_quotes + visa_quotes:
        if q not in evidence:
            evidence.append(q)
    if not evidence:
        evidence = weak_quotes[:2]

    return {
        "tier": tier,
        "has_relocation": bool(reloc_quotes),
        "has_visa": bool(visa_quotes),
        "evidence": evidence[:4],
        "negative_notes": neg_quotes[:2],
    }


# ---------------------------------------------------------------------------
# Salary Extractor
# ---------------------------------------------------------------------------

SALARY_RE = re.compile(
    r"""
    (?:
      (?:£|€|CHF\s*|SEK\s*|DKK\s*|PLN\s*|NOK\s*|GBP\s*|EUR\s*)
      \s*\d{2,3}(?:[.,]\d{3})*(?:k|K)?
      (?:\s*(?:[-–—]|to)\s*(?:£|€|CHF\s*|SEK\s*|DKK\s*|PLN\s*|NOK\s*|GBP\s*|EUR\s*)?\s*\d{2,3}(?:[.,]\d{3})*(?:k|K)?)?
    )
    |
    (?:
      \d{2,3}(?:[.,]\d{3})*(?:k|K)?
      \s*(?:[-–—]|to)\s*
      \d{2,3}(?:[.,]\d{3})*(?:k|K)?
      \s*(?:€|£|EUR|GBP|CHF|SEK|DKK|PLN|NOK)
    )
    """,
    re.IGNORECASE | re.VERBOSE,
)


def extract_salary(text: str, structured: str = "") -> str:
    if structured and structured.strip():
        return structured.strip()
    for m in SALARY_RE.finditer(text):
        val = re.sub(r"\s+", " ", m.group(0)).strip()
        # Filter out tiny numbers like "€20" meal vouchers or "£500" equipment stipends
        nums = [int(n.replace(",", "").replace(".", "")) for n in re.findall(r"\d+(?:[.,]\d{3})*", val)]
        if not nums:
            continue
        top = max(nums)
        if "k" in val.lower() and 35 <= top <= 600:
            return val
        if 35000 <= top <= 2000000:
            return val
    return ""


# ---------------------------------------------------------------------------
# Candidate Match Scoring
# ---------------------------------------------------------------------------

def score_job(title: str, full_text: str, profile: dict[str, Any]) -> tuple[int, list[str], dict[str, int]]:
    haystack = f"{title} {title} {full_text}".lower()
    total_score = 0.0
    matched_all: list[str] = []
    breakdown: dict[str, int] = {}

    for bucket in profile.get("scoring_buckets", []):
        weight = float(bucket.get("weight", 20))
        kws = bucket.get("keywords", [])
        hits: list[str] = []
        for kw in kws:
            kw_low = kw.lower()
            if len(kw_low) <= 3:
                pat = re.compile(rf"\b{re.escape(kw_low)}\b")
                found = bool(pat.search(haystack))
            else:
                found = kw_low in haystack
            if found:
                hits.append(kw)
        # Saturate smoothly: hitting ~4-6 strong signals earns full bucket weight
        target_hits = max(2, min(6, len(kws) // 4))
        ratio = min(1.0, len(hits) / target_hits) if target_hits else 0.0
        pts = round(weight * ratio)
        breakdown[bucket["name"]] = pts
        total_score += pts
        for h in hits:
            if h not in matched_all:
                matched_all.append(h)

    return min(100, int(round(total_score))), matched_all[:12], breakdown


# ---------------------------------------------------------------------------
# HTTP Helpers
# ---------------------------------------------------------------------------

def http_get_text(url: str, timeout: int = 18) -> str:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/json, text/html;q=0.9, */*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", "replace")


def http_get_json(url: str, timeout: int = 18) -> Any:
    return json.loads(http_get_text(url, timeout=timeout))


def normalize_date(raw: Any) -> str:
    if not raw:
        return ""
    if isinstance(raw, (int, float)):
        # Epoch ms vs seconds
        ts = raw / 1000.0 if raw > 10_000_000_000 else float(raw)
        try:
            return dt.datetime.fromtimestamp(ts, tz=dt.timezone.utc).date().isoformat()
        except Exception:
            return ""
    s = str(raw).strip()
    m = re.match(r"(\d{4}-\d{2}-\d{2})", s)
    return m.group(1) if m else ""


ISO_COUNTRY_MAP = {
    "gb": "UK", "uk": "UK", "de": "Germany", "nl": "Netherlands", "se": "Sweden",
    "ie": "Ireland", "fr": "France", "es": "Spain", "ch": "Switzerland", "dk": "Denmark",
    "pl": "Poland", "fi": "Finland", "no": "Norway", "at": "Austria", "pt": "Portugal",
    "be": "Belgium", "cz": "Czechia", "ee": "Estonia", "lt": "Lithuania", "lv": "Latvia",
    "ro": "Romania", "hu": "Hungary", "it": "Italy", "lu": "Luxembourg", "gr": "Greece",
    "bg": "Bulgaria", "rs": "Serbia", "hr": "Croatia", "sk": "Slovakia", "si": "Slovenia",
    "cy": "Cyprus", "mt": "Malta", "is": "Iceland",
}


def prettify_location(loc: str) -> str:
    raw = re.sub(r"\s+", " ", (loc or "")).strip()
    if not raw:
        return ""
    seen: set[str] = set()
    parts: list[str] = []
    for seg in [s.strip() for s in raw.split(";") if s.strip()]:
        # Expand trailing ", de" / ", gb" style ISO codes
        m = re.match(r"^(.*),\s*([a-zA-Z]{2})$", seg)
        if m and m.group(2).lower() in ISO_COUNTRY_MAP:
            seg = f"{m.group(1).strip()}, {ISO_COUNTRY_MAP[m.group(2).lower()]}"
        key = seg.lower()
        if key not in seen:
            seen.add(key)
            parts.append(seg)
    return "; ".join(parts)


def make_job_id(company: str, title: str, url: str) -> str:
    raw = f"{company.strip().lower()}|{title.strip().lower()}|{url.strip().lower()}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:12]


# ---------------------------------------------------------------------------
# ATS Connectors
# ---------------------------------------------------------------------------

def build_record(
    *,
    company: str,
    ats: str,
    title: str,
    location: str,
    url: str,
    raw_html_or_text: str,
    updated_at: str,
    profile: dict[str, Any],
    is_remote_flag: bool | None = None,
    workplace_type: str = "",
    structured_salary: str = "",
    department: str = "",
    tags: list[str] | None = None,
    dk_fast_track: bool = False,
) -> dict[str, Any] | None:
    is_em, level = classify_role(title)
    if not is_em:
        return None
    is_eu, countries, flag = detect_europe_locations(location)
    if not is_eu:
        return None

    lines = html_to_lines(raw_html_or_text)
    full_text = "\n".join(lines)
    reloc = analyze_relocation(lines)
    is_dk_ft = bool(dk_fast_track and "Denmark" in countries)
    if is_dk_ft and reloc["tier"] == "rejected" and not reloc["negative_notes"]:
        reloc["tier"] = "dk_fast_track"
        reloc["evidence"] = [
            "Certified on Denmark's SIRI Fast-Track Scheme (eligible for fast-track work permit sponsorship). "
            "JD does not explicitly specify relocation cost coverage — confirm during recruiter screen."
        ]
    salary = extract_salary(full_text, structured_salary)
    work_mode = detect_work_mode(location, full_text, is_remote_flag=is_remote_flag, workplace_type=workplace_type)
    score, matched_kws, breakdown = score_job(title, full_text, profile)

    # Compact summary excerpt (first useful 260 chars omitting tiny headers)
    excerpt = ""
    for line in lines:
        if len(line) >= 70 and not line.lower().startswith(("about ", "who we are", "location")):
            excerpt = line[:260].rstrip() + ("..." if len(line) > 260 else "")
            break
    if not excerpt and lines:
        excerpt = " ".join(lines[:2])[:260]

    clean_loc = prettify_location(location)
    return {
        "id": make_job_id(company, title, url),
        "company": company,
        "title": re.sub(r"\s+", " ", title).strip(),
        "level": level,
        "department": department or "",
        "location": clean_loc or ", ".join(countries),
        "countries": countries,
        "flag": flag,
        "work_mode": work_mode,
        "salary": salary,
        "url": url,
        "source": ats,
        "posted_at": normalize_date(updated_at),
        "tier": reloc["tier"],
        "has_relocation": reloc["has_relocation"],
        "has_visa": reloc["has_visa"],
        "evidence": reloc["evidence"],
        "negative_notes": reloc["negative_notes"],
        "match_score": score,
        "matched_keywords": matched_kws,
        "score_breakdown": breakdown,
        "excerpt": excerpt,
        "tags": tags or [],
        "dk_fast_track": is_dk_ft,
        "status": "active",
    }


def fetch_greenhouse(entry: dict[str, Any], profile: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    slug = entry["slug"]
    company = entry["name"]
    url = f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true"
    data = http_get_json(url, timeout=22)
    jobs = data.get("jobs", [])
    records: list[dict[str, Any]] = []
    eu_em_total = 0
    for j in jobs:
        loc_parts = []
        loc = (j.get("location") or {}).get("name") or ""
        if loc:
            loc_parts.append(loc)
        for off in j.get("offices") or []:
            oname = off.get("name") or ""
            if oname and oname not in loc_parts:
                loc_parts.append(oname)
        loc_str = "; ".join(loc_parts)
        depts = [d.get("name", "") for d in (j.get("departments") or []) if d.get("name")]
        rec = build_record(
            company=company,
            ats="greenhouse",
            title=j.get("title", ""),
            location=loc_str,
            url=j.get("absolute_url", f"https://job-boards.greenhouse.io/{slug}/jobs/{j.get('id')}"),
            raw_html_or_text=j.get("content", ""),
            updated_at=j.get("updated_at") or j.get("first_published") or "",
            profile=profile,
            department=", ".join(depts[:2]),
            tags=entry.get("tags", []),
            dk_fast_track=bool(entry.get("dk_fast_track")),
        )
        if rec:
            eu_em_total += 1
            records.append(rec)
    confirmed = sum(1 for r in records if r["tier"] in ("relocation_and_visa", "relocation", "visa_only"))
    return records, {
        "company": company, "ats": "greenhouse", "slug": slug,
        "status": "ok", "total_jobs": len(jobs), "eu_em_jobs": eu_em_total,
        "confirmed_reloc": confirmed,
    }


def fetch_ashby(entry: dict[str, Any], profile: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    slug = entry["slug"]
    company = entry["name"]
    url = f"https://api.ashbyhq.com/posting-api/job-board/{slug}?includeCompensation=true"
    data = http_get_json(url, timeout=22)
    jobs = data.get("jobs", [])
    records: list[dict[str, Any]] = []
    eu_em_total = 0
    for j in jobs:
        locs = [j.get("location") or ""]
        for sl in j.get("secondaryLocations") or []:
            if isinstance(sl, dict) and sl.get("location"):
                locs.append(sl["location"])
            elif isinstance(sl, str):
                locs.append(sl)
        loc_str = "; ".join([l for l in locs if l])
        comp = j.get("compensation") or {}
        comp_str = ""
        if isinstance(comp, dict):
            comp_str = comp.get("compensationTierSummary") or comp.get("summary") or ""
        body = j.get("descriptionHtml") or j.get("descriptionPlain") or ""
        rec = build_record(
            company=company,
            ats="ashby",
            title=j.get("title", ""),
            location=loc_str,
            url=j.get("jobUrl") or f"https://jobs.ashbyhq.com/{slug}/{j.get('id')}",
            raw_html_or_text=body,
            updated_at=j.get("publishedAt") or "",
            profile=profile,
            is_remote_flag=j.get("isRemote"),
            workplace_type=str(j.get("workplaceType") or ""),
            structured_salary=comp_str,
            department=j.get("department") or j.get("team") or "",
            tags=entry.get("tags", []),
            dk_fast_track=bool(entry.get("dk_fast_track")),
        )
        if rec:
            eu_em_total += 1
            records.append(rec)
    confirmed = sum(1 for r in records if r["tier"] in ("relocation_and_visa", "relocation", "visa_only"))
    return records, {
        "company": company, "ats": "ashby", "slug": slug,
        "status": "ok", "total_jobs": len(jobs), "eu_em_jobs": eu_em_total,
        "confirmed_reloc": confirmed,
    }


def fetch_lever(entry: dict[str, Any], profile: dict[str, Any], eu_region: bool = False) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    slug = entry["slug"]
    company = entry["name"]
    host = "api.eu.lever.co" if eu_region else "api.lever.co"
    ats_label = "lever_eu" if eu_region else "lever"
    url = f"https://{host}/v0/postings/{slug}?mode=json"
    jobs = http_get_json(url, timeout=22)
    if not isinstance(jobs, list):
        jobs = []
    records: list[dict[str, Any]] = []
    eu_em_total = 0
    for j in jobs:
        cats = j.get("categories") or {}
        locs = []
        if cats.get("location"):
            locs.append(cats["location"])
        for al in cats.get("allLocations") or []:
            if al and al not in locs:
                locs.append(al)
        parts = [j.get("description") or j.get("descriptionPlain") or ""]
        for lst in j.get("lists") or []:
            parts.append(lst.get("text", ""))
            parts.append(lst.get("content", ""))
        parts.append(j.get("additional") or j.get("additionalPlain") or "")
        sr = j.get("salaryRange") or {}
        sal = ""
        if isinstance(sr, dict) and sr.get("min") and sr.get("max"):
            sal = f"{sr.get('currency', '')} {sr['min']:,}–{sr['max']:,}".strip()
        rec = build_record(
            company=company,
            ats=ats_label,
            title=j.get("text", ""),
            location="; ".join(locs),
            url=j.get("hostedUrl") or "",
            raw_html_or_text="\n".join(parts),
            updated_at=j.get("createdAt") or "",
            profile=profile,
            workplace_type=str(j.get("workplaceType") or ""),
            structured_salary=sal,
            department=cats.get("team") or cats.get("department") or "",
            tags=entry.get("tags", []),
            dk_fast_track=bool(entry.get("dk_fast_track")),
        )
        if rec:
            eu_em_total += 1
            records.append(rec)
    confirmed = sum(1 for r in records if r["tier"] in ("relocation_and_visa", "relocation", "visa_only"))
    return records, {
        "company": company, "ats": ats_label, "slug": slug,
        "status": "ok", "total_jobs": len(jobs), "eu_em_jobs": eu_em_total,
        "confirmed_reloc": confirmed,
    }


def fetch_lever_eu(entry: dict[str, Any], profile: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    return fetch_lever(entry, profile, eu_region=True)


def fetch_teamtailor(entry: dict[str, Any], profile: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    import xml.etree.ElementTree as ET
    slug = entry["slug"]
    company = entry["name"]
    rss_url = entry.get("rss_url") or f"https://{slug}.teamtailor.com/jobs.rss"
    rss = http_get_text(rss_url, timeout=18)
    root = ET.fromstring(rss)
    ch = root.find("channel")
    items = ch.findall("item") if ch is not None else []
    records: list[dict[str, Any]] = []
    for item in items:
        title = (item.findtext("title") or "").strip()
        is_em, _ = classify_role(title)
        if not is_em:
            continue
        link = (item.findtext("link") or "").strip()
        loc_vals = []
        for elem in item.iter():
            if elem.tag.endswith(("location", "city", "country")) and elem.text and elem.text.strip():
                loc_vals.append(elem.text.strip())
        loc_str = ", ".join(dict.fromkeys(loc_vals)) or ", ".join(entry.get("hubs", []))
        is_eu, _, _ = detect_europe_locations(loc_str)
        if not is_eu:
            continue
        pub_raw = (item.findtext("pubDate") or "").strip()
        posted = ""
        try:
            import email.utils
            posted = email.utils.parsedate_to_datetime(pub_raw).date().isoformat()
        except Exception:
            posted = normalize_date(pub_raw)
        # Fetch full HTML page for accurate relocation/visa extraction (RSS is truncated!)
        body = item.findtext("description") or ""
        if link:
            try:
                full_page = http_get_text(link, timeout=15)
                if len(full_page) > len(body):
                    body = full_page
            except Exception:
                pass
        rec = build_record(
            company=company,
            ats="teamtailor",
            title=title,
            location=loc_str,
            url=link,
            raw_html_or_text=body,
            updated_at=posted,
            profile=profile,
            tags=entry.get("tags", []),
            dk_fast_track=bool(entry.get("dk_fast_track")),
        )
        if rec:
            records.append(rec)
    confirmed = sum(1 for r in records if r["tier"] in ("relocation_and_visa", "relocation", "visa_only"))
    return records, {
        "company": company, "ats": "teamtailor", "slug": slug,
        "status": "ok", "total_jobs": len(items), "eu_em_jobs": len(records),
        "confirmed_reloc": confirmed,
    }


def fetch_smartrecruiters(entry: dict[str, Any], profile: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    slug = entry["slug"]
    company = entry["name"]
    all_postings: list[dict[str, Any]] = []
    offset = 0
    total = 0
    while offset < 2000:
        url = f"https://api.smartrecruiters.com/v1/companies/{slug}/postings?limit=100&offset={offset}"
        data = http_get_json(url, timeout=20)
        batch = data.get("content") or []
        total = data.get("totalFound", len(all_postings) + len(batch))
        if not batch:
            break
        all_postings.extend(batch)
        offset += len(batch)
        if offset >= total:
            break

    candidates: list[tuple[dict[str, Any], str]] = []
    for p in all_postings:
        title = p.get("name", "")
        is_em, _ = classify_role(title)
        if not is_em:
            continue
        loc_obj = p.get("location") or {}
        cc = (loc_obj.get("country") or "").lower()
        country_name = ISO_COUNTRY_MAP.get(cc, loc_obj.get("country") or "")
        loc_str = loc_obj.get("fullLocation") or ", ".join(x for x in [loc_obj.get("city"), loc_obj.get("region"), country_name] if x)
        is_eu, _, _ = detect_europe_locations(loc_str)
        if not is_eu and country_name:
            is_eu, _, _ = detect_europe_locations(country_name)
        if not is_eu:
            continue
        candidates.append((p, loc_str))

    records: list[dict[str, Any]] = []
    for p, loc_str in candidates[:30]:
        pid = p.get("id")
        try:
            detail = http_get_json(f"https://api.smartrecruiters.com/v1/companies/{slug}/postings/{pid}", timeout=15)
        except Exception:
            continue
        sections = ((detail.get("jobAd") or {}).get("sections")) or {}
        body_parts = []
        for sec in ("companyDescription", "jobDescription", "qualifications", "additionalInformation"):
            val = (sections.get(sec) or {}).get("text") or ""
            if val:
                body_parts.append(val)
        job_url = detail.get("applyUrl") or f"https://jobs.smartrecruiters.com/{slug}/{pid}"
        loc_obj = detail.get("location") or p.get("location") or {}
        remote_flag = bool(loc_obj.get("remote")) if "remote" in loc_obj else None
        hybrid_flag = loc_obj.get("hybrid")
        wt = "hybrid" if hybrid_flag else ("remote" if remote_flag else "")
        rec = build_record(
            company=company,
            ats="smartrecruiters",
            title=detail.get("name") or p.get("name", ""),
            location=loc_str,
            url=job_url,
            raw_html_or_text="\n".join(body_parts),
            updated_at=detail.get("releasedDate") or p.get("releasedDate") or "",
            profile=profile,
            is_remote_flag=remote_flag,
            workplace_type=wt,
            department=(detail.get("department") or {}).get("label", ""),
            tags=entry.get("tags", []),
            dk_fast_track=bool(entry.get("dk_fast_track")),
        )
        if rec:
            records.append(rec)

    confirmed = sum(1 for r in records if r["tier"] in ("relocation_and_visa", "relocation", "visa_only"))
    return records, {
        "company": company, "ats": "smartrecruiters", "slug": slug,
        "status": "ok", "total_jobs": total, "eu_em_jobs": len(records),
        "confirmed_reloc": confirmed,
    }


def fetch_recruitee(entry: dict[str, Any], profile: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    slug = entry["slug"]
    company = entry["name"]
    data = http_get_json(f"https://{slug}.recruitee.com/api/offers/", timeout=18)
    offers = data.get("offers", [])
    records: list[dict[str, Any]] = []
    for o in offers:
        loc_str = ", ".join(x for x in [o.get("city"), o.get("country")] if x) or o.get("location") or ""
        wt = "hybrid" if o.get("hybrid") else ("remote" if o.get("remote") else "")
        body = f"{o.get('description', '')}\n{o.get('requirements', '')}"
        rec = build_record(
            company=company,
            ats="recruitee",
            title=o.get("title", ""),
            location=loc_str,
            url=o.get("careers_url") or "",
            raw_html_or_text=body,
            updated_at=o.get("published_at") or o.get("created_at") or "",
            profile=profile,
            is_remote_flag=o.get("remote"),
            workplace_type=wt,
            department=o.get("department") or "",
            tags=entry.get("tags", []),
            dk_fast_track=bool(entry.get("dk_fast_track")),
        )
        if rec:
            records.append(rec)
    confirmed = sum(1 for r in records if r["tier"] in ("relocation_and_visa", "relocation", "visa_only"))
    return records, {
        "company": company, "ats": "recruitee", "slug": slug,
        "status": "ok", "total_jobs": len(offers), "eu_em_jobs": len(records),
        "confirmed_reloc": confirmed,
    }


def fetch_workable(entry: dict[str, Any], profile: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    slug = entry["slug"]
    company = entry["name"]
    data = http_get_json(f"https://apply.workable.com/api/v1/widget/accounts/{slug}?details=true", timeout=18)
    jobs = data.get("jobs", [])
    records: list[dict[str, Any]] = []
    for j in jobs:
        loc_str = ", ".join(x for x in [j.get("city"), j.get("state"), j.get("country")] if x)
        rec = build_record(
            company=company,
            ats="workable",
            title=j.get("title", ""),
            location=loc_str,
            url=j.get("url") or j.get("shortlink") or "",
            raw_html_or_text=j.get("description") or "",
            updated_at=j.get("published_on") or "",
            profile=profile,
            is_remote_flag=bool(j.get("telecommuting")),
            department=j.get("department") or "",
            tags=entry.get("tags", []),
            dk_fast_track=bool(entry.get("dk_fast_track")),
        )
        if rec:
            records.append(rec)
    confirmed = sum(1 for r in records if r["tier"] in ("relocation_and_visa", "relocation", "visa_only"))
    return records, {
        "company": company, "ats": "workable", "slug": slug,
        "status": "ok", "total_jobs": len(jobs), "eu_em_jobs": len(records),
        "confirmed_reloc": confirmed,
    }


def fetch_arbeitnow(cfg: dict[str, Any], profile: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    if not cfg.get("enabled", True):
        return [], {"company": "Arbeitnow Feed", "ats": "arbeitnow", "slug": "feed", "status": "disabled", "total_jobs": 0, "eu_em_jobs": 0, "confirmed_reloc": 0}
    pages = int(cfg.get("pages", 5))
    base_url = cfg.get("url", "https://www.arbeitnow.com/api/job-board-api")
    total_seen = 0
    seen_urls: set[str] = set()
    records: list[dict[str, Any]] = []
    endpoints = [f"{base_url}?page={p}" for p in range(1, pages + 1)]
    if cfg.get("include_visa_endpoint", True):
        endpoints.append(f"{base_url}?visa_sponsorship=true")
    for ep in endpoints:
        try:
            data = http_get_json(ep, timeout=18)
        except Exception:
            continue
        items = data.get("data") or []
        if not items:
            continue
        for j in items:
            ju = j.get("url") or ""
            if ju in seen_urls:
                continue
            seen_urls.add(ju)
            total_seen += 1
            rec = build_record(
                company=j.get("company_name") or "Unknown",
                ats="arbeitnow",
                title=j.get("title", ""),
                location=j.get("location") or ("Europe (Remote)" if j.get("remote") else ""),
                url=ju,
                raw_html_or_text=j.get("description") or "",
                updated_at=j.get("created_at") or "",
                profile=profile,
                is_remote_flag=bool(j.get("remote")),
                tags=[str(t) for t in (j.get("tags") or [])[:4]],
            )
            if rec:
                records.append(rec)
    confirmed = sum(1 for r in records if r["tier"] in ("relocation_and_visa", "relocation", "visa_only"))
    slug_label = f"{pages} pages + visa" if cfg.get("include_visa_endpoint", True) else f"{pages} pages"
    return records, {
        "company": "Arbeitnow (EU Feed)", "ats": "arbeitnow", "slug": slug_label,
        "status": "ok", "total_jobs": total_seen, "eu_em_jobs": len(records),
        "confirmed_reloc": confirmed,
    }


def fetch_jobtech_se(cfg: dict[str, Any], profile: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Official Swedish Government Arbetsformedlingen / Platsbanken open JSON API."""
    if not cfg.get("enabled", True):
        return [], {"company": "Arbetsformedlingen (SE)", "ats": "jobtech_se", "slug": "feed", "status": "disabled", "total_jobs": 0, "eu_em_jobs": 0, "confirmed_reloc": 0}
    base_url = cfg.get("url", "https://jobsearch.api.jobtechdev.se/search")
    queries = cfg.get("queries") or ['"engineering manager"', '"senior engineering manager"']
    seen_ids: set[str] = set()
    records: list[dict[str, Any]] = []
    total_seen = 0
    for q in queries:
        qs = urllib.parse.urlencode({"q": q, "limit": 100})
        try:
            data = http_get_json(f"{base_url}?{qs}", timeout=20)
        except Exception as e:
            if total_seen == 0:
                return [], {"company": "Arbetsformedlingen (SE)", "ats": "jobtech_se", "slug": "platsbanken", "status": f"error: {str(e)[:70]}", "total_jobs": 0, "eu_em_jobs": 0, "confirmed_reloc": 0}
            continue
        for h in data.get("hits") or []:
            hid = str(h.get("id") or "")
            if hid in seen_ids:
                continue
            seen_ids.add(hid)
            total_seen += 1
            emp = (h.get("employer") or {}).get("name") or "Unknown"
            addr = h.get("workplace_address") or {}
            muni = addr.get("municipality") or addr.get("city") or ""
            country = addr.get("country") or "Sweden"
            loc_str = ", ".join(x for x in [muni, country] if x)
            desc = (h.get("description") or {}).get("text") or ""
            url = h.get("webpage_url") or ""
            rec = build_record(
                company=emp,
                ats="jobtech_se",
                title=h.get("headline") or "",
                location=loc_str,
                url=url,
                raw_html_or_text=desc,
                updated_at=h.get("publication_date") or "",
                profile=profile,
                tags=["sweden", "platsbanken"],
            )
            if rec:
                records.append(rec)
    confirmed = sum(1 for r in records if r["tier"] in ("relocation_and_visa", "relocation", "visa_only"))
    return records, {
        "company": "Arbetsformedlingen (SE)", "ats": "jobtech_se", "slug": "platsbanken",
        "status": "ok", "total_jobs": total_seen, "eu_em_jobs": len(records),
        "confirmed_reloc": confirmed,
    }


def extract_json_ld_job(page_html: str) -> dict[str, Any] | None:
    for m in re.finditer(r'<script[^>]+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>', page_html, re.I | re.S):
        blob = m.group(1).strip()
        try:
            parsed = json.loads(blob)
        except Exception:
            continue
        items = parsed if isinstance(parsed, list) else [parsed]
        for item in items:
            if isinstance(item, dict) and item.get("@type") == "JobPosting":
                return item
            if isinstance(item, dict) and isinstance(item.get("@graph"), list):
                for g in item["@graph"]:
                    if isinstance(g, dict) and g.get("@type") == "JobPosting":
                        return g
    return None


def fetch_pinned_url(pin: dict[str, Any], profile: dict[str, Any]) -> tuple[dict[str, Any] | None, dict[str, Any]]:
    url = pin["url"]
    company = pin.get("name") or urllib.parse.urlparse(url).netloc
    try:
        # Special fast path for Greenhouse URLs
        gh_m = re.match(r"https?://(?:job-boards|boards)\.greenhouse\.io/([^/]+)/jobs/(\d+)", url)
        if gh_m:
            board, jid = gh_m.group(1), gh_m.group(2)
            j = http_get_json(f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs/{jid}", timeout=18)
            loc = (j.get("location") or {}).get("name") or pin.get("hub", "")
            rec = build_record(
                company=company,
                ats="greenhouse",
                title=j.get("title", ""),
                location=loc,
                url=j.get("absolute_url") or url,
                raw_html_or_text=j.get("content", ""),
                updated_at=j.get("updated_at") or "",
                profile=profile,
            )
            return rec, {"company": company, "ats": "pinned", "slug": url, "status": "ok", "total_jobs": 1, "eu_em_jobs": 1 if rec else 0, "confirmed_reloc": 1 if (rec and rec["tier"] in ("relocation_and_visa", "relocation", "visa_only")) else 0}

        # General HTML / JSON-LD (handles JOIN.com & standard career pages)
        page = http_get_text(url, timeout=20)
        ld = extract_json_ld_job(page)
        title = ""
        location = pin.get("hub", "")
        posted = ""
        desc = page
        if ld:
            title = str(ld.get("title") or "")
            posted = str(ld.get("datePosted") or "")
            if ld.get("description"):
                desc = str(ld["description"])
            hiring_org = ld.get("hiringOrganization")
            if isinstance(hiring_org, dict) and hiring_org.get("name"):
                company = str(hiring_org["name"])
            jloc = ld.get("jobLocation")
            if isinstance(jloc, list) and jloc:
                jloc = jloc[0]
            if isinstance(jloc, dict):
                addr = jloc.get("address") or {}
                if isinstance(addr, dict):
                    parts = [addr.get("addressLocality"), addr.get("addressRegion"), addr.get("addressCountry")]
                    loc_built = ", ".join(str(x) for x in parts if x)
                    if loc_built:
                        location = loc_built
        if not title:
            tm = re.search(r"<title[^>]*>(.*?)</title>", page, re.I | re.S)
            if tm:
                raw_t = html_lib.unescape(re.sub(r"\s+", " ", tm.group(1))).strip()
                # JOIN format: "JOIN (Berlin): Engineering Manager (m/f/d)"
                jm = re.match(r"(.+?)\s*\(([^)]+)\)\s*:\s*(.+)", raw_t)
                if jm:
                    company = company or jm.group(1).strip()
                    location = jm.group(2).strip()
                    title = jm.group(3).strip()
                else:
                    title = raw_t
        ats_name = "join.com" if "join.com" in url else "pinned"
        # Combine JSON-LD description + plain page fallback for JOIN bullets
        combined = desc if ld and ("relocat" in desc.lower() or "visa" in desc.lower()) else f"{desc}\n{page}"
        rec = build_record(
            company=company,
            ats=ats_name,
            title=title,
            location=location,
            url=url,
            raw_html_or_text=combined,
            updated_at=posted,
            profile=profile,
        )
        return rec, {"company": company, "ats": ats_name, "slug": url, "status": "ok", "total_jobs": 1, "eu_em_jobs": 1 if rec else 0, "confirmed_reloc": 1 if (rec and rec["tier"] in ("relocation_and_visa", "relocation", "visa_only")) else 0}
    except Exception as e:
        return None, {"company": company, "ats": "pinned", "slug": url, "status": f"error: {str(e)[:80]}", "total_jobs": 0, "eu_em_jobs": 0, "confirmed_reloc": 0}


def http_post_json(url: str, payload: dict[str, Any], timeout: int = 20) -> Any:
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers={
            "User-Agent": USER_AGENT,
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", "replace"))


def fetch_workday(entry: dict[str, Any], profile: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Workday public CXS JSON API (myworkdayjobs.com).
    slug format: '<host>|<tenant>|<site>' (or pass explicit host/tenant/site keys).
    """
    company = entry["name"]
    slug = entry.get("slug", "")
    parts = slug.split("|") if "|" in slug else []
    host = entry.get("host") or (parts[0] if len(parts) == 3 else "")
    tenant = entry.get("tenant") or (parts[1] if len(parts) == 3 else "")
    site = entry.get("site") or (parts[2] if len(parts) == 3 else "")
    search_texts = entry.get("search_texts") or [
        "Engineering Manager",
        "Head of Engineering",
        "Director of Engineering",
    ]
    api_url = f"https://{host}/wday/cxs/{tenant}/{site}/jobs"
    seen_paths: set[str] = set()
    candidates: list[dict[str, Any]] = []
    total_reported = 0
    for q in search_texts:
        offset = 0
        while offset < 100:
            payload = {"appliedFacets": {}, "limit": 20, "offset": offset, "searchText": q}
            data = http_post_json(api_url, payload, timeout=20)
            total_reported = max(total_reported, int(data.get("total") or 0))
            postings = data.get("jobPostings") or []
            if not postings:
                break
            for p in postings:
                ep = p.get("externalPath") or ""
                if not ep or ep in seen_paths:
                    continue
                seen_paths.add(ep)
                title = p.get("title") or ""
                is_em, _ = classify_role(title)
                if not is_em:
                    continue
                candidates.append(p)
            offset += len(postings)
            if offset >= int(data.get("total") or 0):
                break

    records: list[dict[str, Any]] = []
    for p in candidates[:40]:
        ep = p["externalPath"]
        loc_hint = p.get("locationsText") or ""
        try:
            det = http_get_json(f"https://{host}/wday/cxs/{tenant}/{site}{ep}", timeout=16)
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
        loc_str = prettify_location("; ".join(loc_parts) or loc_hint)
        job_url = jpi.get("externalUrl") or f"https://{host}/{site}{ep}"
        rec = build_record(
            company=company,
            ats="workday",
            title=jpi.get("title") or p.get("title") or "",
            location=loc_str,
            url=job_url,
            raw_html_or_text=jpi.get("jobDescription") or "",
            updated_at=jpi.get("startDate") or "",
            profile=profile,
            workplace_type=str(jpi.get("remoteType") or ""),
            tags=entry.get("tags", []),
            dk_fast_track=bool(entry.get("dk_fast_track")),
        )
        if rec:
            records.append(rec)
    confirmed = sum(1 for r in records if r["tier"] in ("relocation_and_visa", "relocation", "visa_only"))
    return records, {
        "company": company, "ats": "workday", "slug": slug,
        "status": "ok", "total_jobs": total_reported or len(seen_paths),
        "eu_em_jobs": len(records), "confirmed_reloc": confirmed,
    }


def fetch_jobylon(entry: dict[str, Any], profile: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Jobylon public embed widget -> JobPosting JSON-LD on matching role pages."""
    slug = str(entry["slug"])
    company = entry["name"]
    js = http_get_text(f"https://cdn.jobylon.com/jobs/companies/{slug}/embed/v1/", timeout=18)
    job_urls = sorted(set(re.findall(r"https?://emp\.jobylon\.com/jobs/\d+-[^\"'\s<>\\]+/?", js)))
    records: list[dict[str, Any]] = []
    for ju in job_urls:
        # Pre-filter by slug to avoid fetching unrelated postings
        slug_part = re.sub(r"^\d+-", "", ju.rstrip("/").split("/")[-1]).replace("-", " ")
        is_em, _ = classify_role(slug_part)
        if not is_em:
            continue
        try:
            page = http_get_text(ju, timeout=16)
        except Exception:
            continue
        ld = extract_json_ld_job(page)
        title = str((ld or {}).get("title") or slug_part)
        posted = str((ld or {}).get("datePosted") or "")
        desc = str((ld or {}).get("description") or page)
        loc_str = ""
        if ld:
            jloc = ld.get("jobLocation")
            if isinstance(jloc, list) and jloc:
                jloc = jloc[0]
            if isinstance(jloc, dict):
                addr = jloc.get("address") or {}
                if isinstance(addr, dict):
                    parts = [addr.get("addressLocality"), addr.get("addressRegion"), addr.get("addressCountry")]
                    loc_str = ", ".join(str(x) for x in parts if x)
        if not loc_str:
            loc_str = ", ".join(entry.get("hubs", ["Sweden"]))
        loc_str = prettify_location(loc_str)
        rec = build_record(
            company=company,
            ats="jobylon",
            title=title,
            location=loc_str,
            url=ju,
            raw_html_or_text=desc,
            updated_at=posted,
            profile=profile,
            tags=entry.get("tags", []),
            dk_fast_track=bool(entry.get("dk_fast_track")),
        )
        if rec:
            records.append(rec)
    confirmed = sum(1 for r in records if r["tier"] in ("relocation_and_visa", "relocation", "visa_only"))
    return records, {
        "company": company, "ats": "jobylon", "slug": slug,
        "status": "ok", "total_jobs": len(job_urls),
        "eu_em_jobs": len(records), "confirmed_reloc": confirmed,
    }


def fetch_deel(entry: dict[str, Any], profile: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Deel ATS public career page SSR JSON (jobs.deel.com/{slug})."""
    slug = entry["slug"]
    company = entry["name"]
    page = http_get_text(f"https://jobs.deel.com/{slug}", timeout=22)
    # Unescape Next.js RSC embedded JSON payloads to locate job objects cleanly
    unesc = page.replace('\\"', '"')
    # Deduplicate by posting id
    matches = list(re.finditer(
        r'"id":"([0-9a-f-]{36})","jobId":"[0-9a-f-]{36}","title":"([^"]+)"',
        unesc,
    ))
    seen_ids: set[str] = set()
    candidates: list[tuple[str, str, str, str]] = []
    for m in matches:
        pid, title = m.group(1), m.group(2)
        if pid in seen_ids:
            continue
        seen_ids.add(pid)
        is_em, _ = classify_role(title)
        if not is_em:
            continue
        snippet = unesc[m.start():m.start() + 2500]
        locs: list[str] = []
        for lm in re.finditer(r'"location":\{"id":"[^"]+","name":"([^"]+)"(?:,"locationGroup":[^,]+)?,"country":\{"code":"([A-Z]{2})","name":"([^"]+)"', snippet):
            city, cc, cname = lm.group(1), lm.group(2), lm.group(3)
            label = f"{city}, {cname}" if city and city.lower() != cname.lower() else cname
            if label not in locs:
                locs.append(label)
        loc_str = "; ".join(locs) or ", ".join(entry.get("hubs", ["Sweden"]))
        wm_m = re.search(r'"workArrangementEnum":"([^"]+)"', snippet)
        wm = (wm_m.group(1).replace("_", " ").title() if wm_m else "")
        dt_m = re.search(r'"createdAt":"([^"]+)"', snippet)
        posted = dt_m.group(1) if dt_m else ""
        candidates.append((pid, title, loc_str, f"{wm}|{posted}"))

    records: list[dict[str, Any]] = []
    for pid, title, loc_str, meta in candidates[:25]:
        wm, posted = meta.split("|", 1)
        is_eu, _, _ = detect_europe_locations(loc_str)
        if not is_eu:
            continue
        ju = f"https://jobs.deel.com/{slug}/job-details/{pid}/overview"
        try:
            detail_html = http_get_text(ju, timeout=18)
        except Exception:
            continue
        rec = build_record(
            company=company,
            ats="deel",
            title=title,
            location=prettify_location(loc_str),
            url=ju,
            raw_html_or_text=detail_html,
            updated_at=posted,
            profile=profile,
            workplace_type=wm,
            tags=entry.get("tags", []),
            dk_fast_track=bool(entry.get("dk_fast_track")),
        )
        if rec:
            records.append(rec)
    confirmed = sum(1 for r in records if r["tier"] in ("relocation_and_visa", "relocation", "visa_only"))
    return records, {
        "company": company, "ats": "deel", "slug": slug,
        "status": "ok", "total_jobs": len(seen_ids),
        "eu_em_jobs": len(records), "confirmed_reloc": confirmed,
    }


def fetch_eightfold(entry: dict[str, Any], profile: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Eightfold AI PCSX public JSON API (e.g. jobs.ericsson.com).
    slug format: '<host>|<domain>' (optional location/queries keys).
    """
    company = entry["name"]
    slug = entry["slug"]
    parts = slug.split("|")
    host = entry.get("host") or (parts[0] if len(parts) == 2 else slug)
    domain = entry.get("domain") or (parts[1] if len(parts) == 2 else "")
    queries = entry.get("search_texts") or ["Engineering Manager", "Head of Engineering", "Director of Engineering"]
    location_filter = entry.get("location_filter", "Sweden")

    seen_ids: set[str] = set()
    candidates: list[dict[str, Any]] = []
    total_reported = 0
    for q in queries:
        qs_dict: dict[str, Any] = {"domain": domain, "query": q, "start": 0}
        if location_filter:
            qs_dict["location"] = location_filter
        url = f"https://{host}/api/pcsx/search?{urllib.parse.urlencode(qs_dict)}"
        data = http_get_json(url, timeout=20)
        positions = ((data.get("data") or {}).get("positions")) or []
        total_reported = max(total_reported, int((data.get("data") or {}).get("count") or len(positions)))
        for p in positions:
            pid = str(p.get("id") or "")
            if not pid or pid in seen_ids:
                continue
            seen_ids.add(pid)
            title = p.get("name") or ""
            is_em, _ = classify_role(title)
            if not is_em:
                continue
            candidates.append(p)

    records: list[dict[str, Any]] = []
    for p in candidates[:30]:
        pid = str(p["id"])
        try:
            det_resp = http_get_json(
                f"https://{host}/api/pcsx/position_details?position_id={pid}&domain={urllib.parse.quote(domain)}",
                timeout=16,
            )
            det = det_resp.get("data") or {}
        except Exception:
            det = {}
        locs = det.get("standardizedLocations") or p.get("standardizedLocations") or det.get("locations") or p.get("locations") or []
        loc_str = prettify_location("; ".join(str(x) for x in locs if x))
        job_url = det.get("publicUrl") or (f"https://{host}{p.get('positionUrl')}" if p.get("positionUrl") else f"https://{host}/careers/job/{pid}")
        rec = build_record(
            company=company,
            ats="eightfold",
            title=det.get("name") or p.get("name") or "",
            location=loc_str,
            url=job_url,
            raw_html_or_text=det.get("jobDescription") or "",
            updated_at=det.get("postedTs") or p.get("postedTs") or "",
            profile=profile,
            workplace_type=str(det.get("workLocationOption") or p.get("workLocationOption") or ""),
            department=str(det.get("department") or ""),
            tags=entry.get("tags", []),
            dk_fast_track=bool(entry.get("dk_fast_track")),
        )
        if rec:
            records.append(rec)
    confirmed = sum(1 for r in records if r["tier"] in ("relocation_and_visa", "relocation", "visa_only"))
    return records, {
        "company": company, "ats": "eightfold", "slug": slug,
        "status": "ok", "total_jobs": total_reported or len(seen_ids),
        "eu_em_jobs": len(records), "confirmed_reloc": confirmed,
    }


def fetch_sf_rss(entry: dict[str, Any], profile: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """SAP SuccessFactors RMK RSS 2.0 sitemap.xml feed (e.g. jobs.tetrapak.com/sitemap.xml)."""
    import xml.etree.ElementTree as ET
    company = entry["name"]
    slug = entry["slug"]
    rss_url = entry.get("rss_url") or f"https://{slug}/sitemap.xml"
    rss = http_get_text(rss_url, timeout=25)
    root = ET.fromstring(rss)
    ch = root.find("channel")
    items = ch.findall("item") if ch is not None else []
    records: list[dict[str, Any]] = []
    for item in items:
        raw_title = (item.findtext("title") or "").strip()
        # Often formatted as "Role Title (City, CC)"
        title = raw_title
        loc_str = ""
        tm = re.match(r"^(.*?)\s*\(([^()]+)\)\s*$", raw_title)
        if tm:
            title = tm.group(1).strip()
            loc_str = tm.group(2).strip()
        is_em, _ = classify_role(title)
        if not is_em:
            continue
        for elem in item.iter():
            if elem.tag.endswith("location") and elem.text and elem.text.strip():
                loc_str = elem.text.strip()
                break
        loc_str = prettify_location(loc_str or ", ".join(entry.get("hubs", [])))
        link = (item.findtext("link") or "").strip()
        desc = item.findtext("description") or ""
        pub = (item.findtext("pubDate") or "").strip()
        posted = ""
        try:
            import email.utils
            posted = email.utils.parsedate_to_datetime(pub).date().isoformat()
        except Exception:
            posted = normalize_date(pub)
        rec = build_record(
            company=company,
            ats="sf_rss",
            title=title,
            location=loc_str,
            url=link,
            raw_html_or_text=desc,
            updated_at=posted,
            profile=profile,
            tags=entry.get("tags", []),
            dk_fast_track=bool(entry.get("dk_fast_track")),
        )
        if rec:
            records.append(rec)
    confirmed = sum(1 for r in records if r["tier"] in ("relocation_and_visa", "relocation", "visa_only"))
    return records, {
        "company": company, "ats": "sf_rss", "slug": slug,
        "status": "ok", "total_jobs": len(items),
        "eu_em_jobs": len(records), "confirmed_reloc": confirmed,
    }


def fetch_sf_sitemap(entry: dict[str, Any], profile: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """SAP SuccessFactors RMK XML urlset sitemap.xml (e.g. jobs.scania.com/sitemap.xml)."""
    import xml.etree.ElementTree as ET
    company = entry["name"]
    slug = entry["slug"]
    sitemap_url = entry.get("sitemap_url") or f"https://{slug}/sitemap.xml"
    xml_txt = http_get_text(sitemap_url, timeout=22)
    root = ET.fromstring(xml_txt)
    urls: list[tuple[str, str]] = []
    for u_el in root:
        loc_text = ""
        lastmod = ""
        for ch in u_el:
            tag = ch.tag.split("}")[-1]
            if tag == "loc" and ch.text:
                loc_text = ch.text.strip()
            elif tag == "lastmod" and ch.text:
                lastmod = ch.text.strip()
        if "/job/" in loc_text:
            urls.append((loc_text, lastmod))

    records: list[dict[str, Any]] = []
    for ju, lastmod in urls:
        m = re.search(r"/job/([^/]+)/\d+/?$", ju)
        slug_text = urllib.parse.unquote(m.group(1)).replace("-", " ") if m else ""
        is_em, _ = classify_role(slug_text)
        if not is_em:
            continue
        try:
            page = http_get_text(ju, timeout=16)
        except Exception:
            continue
        title = ""
        tm = re.search(r'itemprop=["\']title["\'][^>]*>([^<]+)<', page, re.I)
        if tm:
            title = html_lib.unescape(tm.group(1)).strip()
        if not title:
            tm2 = re.search(r"<title[^>]*>(.*?)</title>", page, re.I | re.S)
            if tm2:
                title = html_lib.unescape(re.sub(r"\s+Job Details.*$", "", tm2.group(1).strip(), flags=re.I))
        country_cc = ""
        cm = re.search(r'data-careersite-propertyid=["\']country["\'][^>]*>\s*([^<\s]+)\s*<', page, re.I)
        if cm:
            country_cc = cm.group(1).strip().lower()
        city_hint = slug_text.split()[0] if slug_text else ""
        country_name = ISO_COUNTRY_MAP.get(country_cc, country_cc.upper() if country_cc else "")
        loc_str = prettify_location(", ".join(x for x in [city_hint, country_name] if x))
        rec = build_record(
            company=company,
            ats="sf_sitemap",
            title=title or slug_text,
            location=loc_str,
            url=ju,
            raw_html_or_text=page,
            updated_at=lastmod,
            profile=profile,
            tags=entry.get("tags", []),
            dk_fast_track=bool(entry.get("dk_fast_track")),
        )
        if rec:
            records.append(rec)
    confirmed = sum(1 for r in records if r["tier"] in ("relocation_and_visa", "relocation", "visa_only"))
    return records, {
        "company": company, "ats": "sf_sitemap", "slug": slug,
        "status": "ok", "total_jobs": len(urls),
        "eu_em_jobs": len(records), "confirmed_reloc": confirmed,
    }


def fetch_company(entry: dict[str, Any], profile: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    ats = entry.get("ats", "").lower()
    dispatch = {
        "greenhouse": fetch_greenhouse,
        "ashby": fetch_ashby,
        "lever": fetch_lever,
        "lever_eu": fetch_lever_eu,
        "smartrecruiters": fetch_smartrecruiters,
        "recruitee": fetch_recruitee,
        "workable": fetch_workable,
        "teamtailor": fetch_teamtailor,
        "workday": fetch_workday,
        "jobylon": fetch_jobylon,
        "deel": fetch_deel,
        "eightfold": fetch_eightfold,
        "sf_rss": fetch_sf_rss,
        "sf_sitemap": fetch_sf_sitemap,
    }
    fn = dispatch.get(ats)
    if not fn:
        return [], {"company": entry.get("name", "?"), "ats": ats, "slug": entry.get("slug", ""), "status": f"unsupported ats: {ats}", "total_jobs": 0, "eu_em_jobs": 0, "confirmed_reloc": 0}
    try:
        return fn(entry, profile)
    except urllib.error.HTTPError as e:
        return [], {"company": entry["name"], "ats": ats, "slug": entry["slug"], "status": f"HTTP {e.code}", "total_jobs": 0, "eu_em_jobs": 0, "confirmed_reloc": 0}
    except Exception as e:
        return [], {"company": entry["name"], "ats": ats, "slug": entry["slug"], "status": f"error: {str(e)[:80]}", "total_jobs": 0, "eu_em_jobs": 0, "confirmed_reloc": 0}


# ---------------------------------------------------------------------------
# Deduplication, State Persistence & Dashboard Build
# ---------------------------------------------------------------------------

TIER_RANK = {
    "relocation_and_visa": 5,
    "relocation": 4,
    "visa_only": 3,
    "dk_fast_track": 2,
    "verify": 1,
    "rejected": 0,
}


def dedup_key(rec: dict[str, Any]) -> str:
    norm_co = re.sub(r"[^a-z0-9]+", "", (rec.get("company") or "").lower())
    norm_ti = re.sub(r"[^a-z0-9]+", " ", (rec.get("title") or "").lower()).strip()
    norm_ct = ",".join(sorted(rec.get("countries") or []))
    return f"{norm_co}|{norm_ti}|{norm_ct}"


def load_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def save_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def merge_web_discovered(records: list[dict[str, Any]], profile: dict[str, Any]) -> list[dict[str, Any]]:
    discovered = load_json(WEB_DISCOVERED_FILE, [])
    if not isinstance(discovered, list):
        return records
    out = list(records)
    for item in discovered:
        if not isinstance(item, dict) or not item.get("url") or not item.get("title"):
            continue
        company = item.get("company") or "Unknown"
        title = item["title"]
        location = item.get("location") or ""
        is_eu, countries, flag = detect_europe_locations(location)
        if not is_eu and item.get("countries"):
            countries = item["countries"]
            flag = item.get("flag") or "🇪🇺"
            is_eu = True
        if not is_eu:
            continue
        evidence = item.get("evidence") or []
        if isinstance(evidence, str):
            evidence = [evidence]
        tier = item.get("tier") or "verify"
        score, matched_kws, breakdown = score_job(title, " ".join(evidence) + " " + item.get("excerpt", ""), profile)
        _, level = classify_role(title)
        out.append({
            "id": make_job_id(company, title, item["url"]),
            "company": company,
            "title": title,
            "level": item.get("level") or level or "EM",
            "department": item.get("department") or "",
            "location": location,
            "countries": countries,
            "flag": item.get("flag") or flag,
            "work_mode": item.get("work_mode") or "Unspecified",
            "salary": item.get("salary") or "",
            "url": item["url"],
            "source": item.get("source") or "web-discovery",
            "posted_at": normalize_date(item.get("posted_at") or ""),
            "tier": tier,
            "has_relocation": tier in ("relocation_and_visa", "relocation") or bool(item.get("has_relocation")),
            "has_visa": tier in ("relocation_and_visa", "visa_only") or bool(item.get("has_visa")),
            "evidence": evidence[:4],
            "negative_notes": [],
            "match_score": max(score, int(item.get("match_score", 0))),
            "matched_keywords": matched_kws,
            "score_breakdown": breakdown,
            "excerpt": item.get("excerpt") or "",
            "tags": item.get("tags") or [],
            "status": "active",
        })
    return out


def _source_priority(src: str) -> int:
    # Prefer direct ATS APIs / pinned company portals over aggregator feeds like Arbeitnow
    if src == "arbeitnow":
        return 0
    if src == "web-discovery":
        return 1
    return 2


def _rec_quality(r: dict[str, Any]) -> tuple[int, int, int, int, int]:
    return (
        TIER_RANK.get(r.get("tier", "rejected"), 0),
        _source_priority(r.get("source", "")),
        int(bool(r.get("salary"))),
        len(r.get("countries") or []),
        len(r.get("evidence") or []),
    )


def deduplicate(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    by_url: dict[str, dict[str, Any]] = {}
    for r in records:
        u = r["url"].split("?")[0].rstrip("/")
        prev = by_url.get(u)
        if not prev or _rec_quality(r) > _rec_quality(prev):
            by_url[u] = r

    # Merge exact (company, title) duplicates when country sets overlap or are subsets
    merged: list[dict[str, Any]] = []
    for r in sorted(by_url.values(), key=_rec_quality, reverse=True):
        nc = re.sub(r"[^a-z0-9]+", "", (r.get("company") or "").lower())
        nt = re.sub(r"[^a-z0-9]+", " ", (r.get("title") or "").lower()).strip()
        r_cts = set(r.get("countries") or [])
        is_dup = False
        for existing in merged:
            ec = re.sub(r"[^a-z0-9]+", "", (existing.get("company") or "").lower())
            et = re.sub(r"[^a-z0-9]+", " ", (existing.get("title") or "").lower()).strip()
            if nc == ec and nt == et:
                e_cts = set(existing.get("countries") or [])
                if r_cts == e_cts or (r_cts and e_cts and (r_cts <= e_cts or e_cts <= r_cts)):
                    is_dup = True
                    break
        if not is_dup:
            merged.append(r)
    return merged


def update_state(fresh_records: list[dict[str, Any]], now_iso: str) -> list[dict[str, Any]]:
    state = load_json(STATE_FILE, {"jobs": {}, "scan_count": 0})
    jobs_map: dict[str, dict[str, Any]] = state.get("jobs", {})
    scan_count = int(state.get("scan_count", 0)) + 1
    today = now_iso[:10]

    # Only persist roles that are NOT rejected
    kept = [r for r in fresh_records if r["tier"] != "rejected"]
    seen_ids = set()

    for r in kept:
        jid = r["id"]
        seen_ids.add(jid)
        prev = jobs_map.get(jid)
        if prev:
            r["first_seen"] = prev.get("first_seen", today)
            r["last_seen"] = today
            r["is_new"] = False
            r["closed_at"] = None
            r["status"] = "active"
            # Preserve first seen within 3 days as recent
            try:
                fs = dt.date.fromisoformat(r["first_seen"])
                td = dt.date.fromisoformat(today)
                if (td - fs).days <= 3 and scan_count > 1:
                    r["is_new"] = True
            except Exception:
                pass
        else:
            r["first_seen"] = today
            r["last_seen"] = today
            r["is_new"] = scan_count > 1
            r["closed_at"] = None
            r["status"] = "active"
        jobs_map[jid] = r

    # Mark disappeared active jobs as closed (do NOT delete so user history stays intact)
    for jid, prev in jobs_map.items():
        if jid not in seen_ids and prev.get("status") == "active":
            prev["status"] = "closed"
            prev["closed_at"] = today
            prev["is_new"] = False

    new_state = {
        "last_updated": now_iso,
        "scan_count": scan_count,
        "jobs": jobs_map,
    }
    save_json(STATE_FILE, new_state)
    return list(jobs_map.values())


def build_dashboard(
    jobs: list[dict[str, Any]],
    report: dict[str, Any],
    profile: dict[str, Any],
    companies_cfg: dict[str, Any],
    us_jobs: list[dict[str, Any]] | None = None,
    us_report: dict[str, Any] | None = None,
) -> None:
    if not TEMPLATE_FILE.exists():
        print(f"ERROR: Missing template at {TEMPLATE_FILE}", file=sys.stderr)
        sys.exit(1)

    # Sort default order: active first, tier rank desc, match score desc, posted date desc
    jobs_sorted = sorted(
        jobs,
        key=lambda j: (
            0 if j.get("status") == "active" else 1,
            -TIER_RANK.get(j.get("tier", "verify"), 0),
            -int(j.get("match_score", 0)),
            j.get("posted_at") or j.get("first_seen") or "",
        ),
    )

    us_rep = us_report or {}
    salary_data = load_json(DATA_DIR / "salary_benchmarks.json", {"locations": []})
    payload = {
        "meta": {
            "generated_at": report.get("timestamp"),
            "generated_ist": report.get("timestamp_ist"),
            "scan_count": report.get("scan_count", 1),
            "companies_scanned": report.get("companies_scanned", 0),
            "companies_ok": report.get("companies_ok", 0),
            "total_raw_jobs": report.get("total_raw_jobs", 0),
            "eu_em_total": report.get("eu_em_total", 0),
            "rejected_no_reloc": report.get("rejected_no_reloc", 0),
            "profile_name": profile.get("name", "Candidate"),
            "profile_origin": profile.get("origin", "Bengaluru, India"),
            "profile_summary": profile.get("summary", ""),
            "source_resume": profile.get("source_resume", ""),
        },
        "jobs": jobs_sorted,
        "sources": report.get("sources", []),
        "pinned_count": len(companies_cfg.get("pinned_urls", [])),
        "us_meta": {
            "companies_scanned": us_rep.get("companies_scanned", 0),
            "companies_ok": us_rep.get("companies_ok", 0),
            "total_raw_jobs": us_rep.get("total_raw_jobs", 0),
            "us_em_total": us_rep.get("us_em_total", 0),
            "rejected_restricted": us_rep.get("rejected_restricted", 0),
            "active_counts": us_rep.get("active_counts", {}),
        },
        "us_jobs": us_jobs or [],
        "us_sources": us_rep.get("sources", []),
        "salary_analysis": salary_data,
    }

    encoded = json.dumps(payload, ensure_ascii=False).replace("</script>", "<\\/script>").replace("<!--", "<\\!--")
    template = TEMPLATE_FILE.read_text(encoding="utf-8")
    out_html = template.replace("__DASHBOARD_DATA__", encoded)
    DASHBOARD_FILE.write_text(out_html, encoding="utf-8")


def add_pinned_url(url: str, company: str, hub: str) -> None:
    cfg = load_json(COMPANIES_FILE, {"companies": [], "pinned_urls": [], "feeds": {}})
    pins = cfg.setdefault("pinned_urls", [])
    if any(p.get("url") == url for p in pins):
        print(f"Already pinned: {url}")
        return
    pins.append({"name": company, "url": url, "hub": hub, "note": "Added via CLI"})
    save_json(COMPANIES_FILE, cfg)
    print(f"Added pinned URL: {company} -> {url}")


def main() -> None:
    parser = argparse.ArgumentParser(description="EU Engineering Manager Relocation Radar")
    parser.add_argument("--rebuild-only", action="store_true", help="Rebuild dashboard.html from cached state without fetching")
    parser.add_argument("--add-url", help="Pin a specific job posting URL into config/companies.json")
    parser.add_argument("--company", default="", help="Company name when using --add-url")
    parser.add_argument("--hub", default="Europe", help="Country/hub label when using --add-url")
    parser.add_argument("--quiet", action="store_true", help="Print only compact summary")
    parser.add_argument("--skip-us", action="store_true", help="Skip scanning US H-1B sponsor boards")
    args = parser.parse_args()

    if args.add_url:
        co = args.company or urllib.parse.urlparse(args.add_url).netloc
        add_pinned_url(args.add_url, co, args.hub)
        return

    companies_cfg = load_json(COMPANIES_FILE, {"companies": [], "pinned_urls": [], "feeds": {}})
    profile = load_json(PROFILE_FILE, {"scoring_buckets": []})

    if args.rebuild_only:
        state = load_json(STATE_FILE, {"jobs": {}, "scan_count": 0})
        report = load_json(REPORT_FILE, {"timestamp": dt.datetime.now(dt.timezone.utc).isoformat()})
        jobs = list(state.get("jobs", {}).values())
        us_state = load_json(DATA_DIR / "us_jobs_state.json", {"jobs": {}})
        us_jobs = list(us_state.get("jobs", {}).values())
        build_dashboard(jobs, report, profile, companies_cfg, us_jobs=us_jobs, us_report=report.get("us", {}))
        print(f"Rebuilt {DASHBOARD_FILE} with {len(jobs)} EU jobs and {len(us_jobs)} US H-1B jobs.")
        return

    now_utc = dt.datetime.now(dt.timezone.utc)
    now_ist = now_utc.astimezone(dt.timezone(dt.timedelta(hours=5, minutes=30)))
    now_iso = now_utc.isoformat(timespec="seconds")

    companies = companies_cfg.get("companies", [])
    pinned = companies_cfg.get("pinned_urls", [])
    feeds = companies_cfg.get("feeds", {})

    all_records: list[dict[str, Any]] = []
    sources_report: list[dict[str, Any]] = []

    if not args.quiet:
        print(f"Scanning {len(companies)} ATS boards, {len(pinned)} pinned URLs, and public feeds...")

    with concurrent.futures.ThreadPoolExecutor(max_workers=16) as ex:
        comp_futs = [ex.submit(fetch_company, entry, profile) for entry in companies]
        pin_futs = [ex.submit(fetch_pinned_url, pin, profile) for pin in pinned]
        an_fut = ex.submit(fetch_arbeitnow, feeds.get("arbeitnow", {}), profile)
        jt_fut = ex.submit(fetch_jobtech_se, feeds.get("jobtech_se", {}), profile)

        for fut in concurrent.futures.as_completed(comp_futs):
            recs, diag = fut.result()
            all_records.extend(recs)
            sources_report.append(diag)

        for fut in concurrent.futures.as_completed(pin_futs):
            rec, diag = fut.result()
            if rec:
                all_records.append(rec)
            sources_report.append(diag)

        an_recs, an_diag = an_fut.result()
        all_records.extend(an_recs)
        sources_report.append(an_diag)

        jt_recs, jt_diag = jt_fut.result()
        all_records.extend(jt_recs)
        sources_report.append(jt_diag)

    # Merge any agent-discovered postings from search_web
    all_records = merge_web_discovered(all_records, profile)

    # Deduplicate across overlapping boards / pinned URLs
    deduped = deduplicate(all_records)
    rejected_count = sum(1 for r in deduped if r["tier"] == "rejected")

    all_jobs = update_state(deduped, now_iso)
    state = load_json(STATE_FILE, {"scan_count": 1})

    sources_report.sort(key=lambda s: (-s.get("confirmed_reloc", 0), -s.get("eu_em_jobs", 0), s.get("company", "")))

    active_jobs = [j for j in all_jobs if j.get("status") == "active"]
    reloc_visa = sum(1 for j in active_jobs if j["tier"] == "relocation_and_visa")
    reloc_only = sum(1 for j in active_jobs if j["tier"] == "relocation")
    visa_only = sum(1 for j in active_jobs if j["tier"] == "visa_only")
    dk_ft = sum(1 for j in active_jobs if j["tier"] == "dk_fast_track")
    verify_cnt = sum(1 for j in active_jobs if j["tier"] == "verify")
    new_cnt = sum(1 for j in active_jobs if j.get("is_new"))
    ok_cnt = sum(1 for s in sources_report if s.get("status") == "ok")
    err_cnt = sum(1 for s in sources_report if str(s.get("status", "")).startswith(("HTTP", "error")))

    # US H-1B sponsor scan (kept in separate state file & dashboard tab)
    us_jobs: list[dict[str, Any]] = []
    us_report: dict[str, Any] = {}
    if not args.skip_us:
        sys.path.insert(0, str(SCRIPTS_DIR))
        import fetch_us_jobs
        if not args.quiet:
            print("Scanning US H-1B sponsor boards...")
        us_jobs, us_report = fetch_us_jobs.run_us_scan(sys.modules[__name__], profile, now_iso)
    else:
        prev_rep = load_json(REPORT_FILE, {})
        us_report = prev_rep.get("us", {})
        us_state = load_json(DATA_DIR / "us_jobs_state.json", {"jobs": {}})
        us_jobs = list(us_state.get("jobs", {}).values())

    report = {
        "timestamp": now_iso,
        "timestamp_ist": now_ist.strftime("%Y-%m-%d %H:%M IST"),
        "scan_count": state.get("scan_count", 1),
        "companies_scanned": len(sources_report),
        "companies_ok": ok_cnt,
        "companies_errors": err_cnt,
        "total_raw_jobs": sum(s.get("total_jobs", 0) for s in sources_report),
        "eu_em_total": len(deduped),
        "rejected_no_reloc": rejected_count,
        "active_counts": {
            "relocation_and_visa": reloc_visa,
            "relocation": reloc_only,
            "visa_only": visa_only,
            "dk_fast_track": dk_ft,
            "verify": verify_cnt,
            "new": new_cnt,
        },
        "sources": sources_report,
        "us": us_report,
    }
    save_json(REPORT_FILE, report)
    build_dashboard(all_jobs, report, profile, companies_cfg, us_jobs=us_jobs, us_report=us_report)

    print(
        f"Scan #{report['scan_count']} complete ({report['timestamp_ist']}): "
        f"{ok_cnt}/{len(sources_report)} sources OK, {report['total_raw_jobs']} total postings scanned, "
        f"{len(deduped)} EU EM roles found -> "
        f"{reloc_visa} Reloc+Visa | {reloc_only} Reloc | {visa_only} Visa Only | {dk_ft} DK Fast-Track | {verify_cnt} Needs Verify | "
        f"{rejected_count} filtered out (no reloc/visa) | {new_cnt} new."
    )
    if us_report:
        uac = us_report.get("active_counts", {})
        print(
            f"US H-1B Scan: {us_report.get('companies_ok', 0)}/{us_report.get('companies_scanned', 0)} OK, "
            f"{us_report.get('total_raw_jobs', 0)} postings, {us_report.get('us_em_total', 0)} US EM roles -> "
            f"{uac.get('us_reloc_and_visa', 0)} WorkAuth+Reloc | {uac.get('us_visa_sponsor', 0)} Visa Sponsor | "
            f"{uac.get('us_h1b_active', 0)} 2023 Init | {uac.get('us_h1b_transfer', 0)} 2023 Cont Only | "
            f"{us_report.get('rejected_restricted', 0)} restricted/excluded."
        )
    print(f"Dashboard updated: {DASHBOARD_FILE}")
    if err_cnt and not args.quiet:
        print(f"Sources with errors ({err_cnt}):")
        for s in sources_report:
            if str(s.get("status", "")).startswith(("HTTP", "error")):
                print(f"  - {s['company']} ({s['ats']}): {s['status']}")


if __name__ == "__main__":
    main()
