#!/usr/bin/env python3
"""Compute location-wise salary expectations for all EU/UK & US hubs in EU EM Dashboard.

Zero external dependencies. Reads cached jobs_state.json and us_jobs_state.json,
applies December 2026 FX rates, Numbeo 2026 Cost-of-Living-Plus-Rent multipliers
(anchored to London = 4.27x Bengaluru), and 2026 income tax + social security rules
(including major European expat tax regimes).

Writes: eu-em-dashboard/data/salary_benchmarks.json
"""

from __future__ import annotations

import datetime as dt
import json
import re
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
EU_STATE = DATA_DIR / "jobs_state.json"
US_STATE = DATA_DIR / "us_jobs_state.json"
OUT_FILE = DATA_DIR / "salary_benchmarks.json"

# Baseline from user: ₹3,00,000/month net in Bengaluru
DEFAULT_INDIA_NET_MO_INR = 300_000.0
DEFAULT_SPEND_FRAC = 0.50

# December 2026 internally consistent spot FX rates (INR per 1 unit of foreign currency)
FX_INR: dict[str, float] = {
    "GBP": 118.0,
    "EUR": 98.7,
    "USD": 92.2,
    "DKK": 13.23,
    "SEK": 8.81,
}
CURR_SYM: dict[str, str] = {
    "GBP": "£",
    "EUR": "€",
    "USD": "$",
    "DKK": "DKK ",
    "SEK": "SEK ",
}

# Numbeo 2026 Cost of Living Plus Rent anchor:
# London index 79.7 => direct Numbeo London vs Bengaluru ratio = 4.27x
# (Implied Bengaluru effective index = 79.7 / 4.27 = 18.665)
LONDON_INDEX = 79.7
LONDON_VS_BLR_MULT = 4.27


def col_mult(index: float) -> float:
    return round((index / LONDON_INDEX) * LONDON_VS_BLR_MULT, 2)


# ---------------------------------------------------------------------------
# 2026 Tax & Social Security Engines (Single Filer, 0% Voluntary Pension)
# ---------------------------------------------------------------------------

def tax_uk(gross: float, expat: bool = False) -> tuple[float, float, float]:
    """UK (England, Wales & NI) 2026/27 HMRC income tax + Class 1 Employee NI."""
    pa = max(0.0, 12_570.0 - max(0.0, (gross - 100_000.0) / 2.0))
    taxable = max(0.0, gross - pa)
    b1 = min(taxable, 37_700.0)
    b2 = min(max(taxable - 37_700.0, 0.0), 125_140.0 - 37_700.0)
    b3 = max(taxable - 125_140.0, 0.0)
    it = b1 * 0.20 + b2 * 0.40 + b3 * 0.45
    ni = min(max(gross - 12_570.0, 0.0), 50_270.0 - 12_570.0) * 0.08 + max(gross - 50_270.0, 0.0) * 0.02
    return it, ni, gross - it - ni


def _de_estg_income_tax(zve: float) -> float:
    """German 2026 EStG progressive income tax approximation (Grundfreibetrag €12,348)."""
    x = max(0.0, zve)
    if x <= 12_348.0:
        return 0.0
    if x <= 17_799.0:
        y = (x - 12_348.0) / 10_000.0
        return (914.51 * y + 1_400.0) * y
    if x <= 69_878.0:
        z = (x - 17_799.0) / 10_000.0
        # Smoothly blends 24% -> 42% matching 2026 statutory curvature
        return (173.10 * z + 2_397.0) * z + 1_034.87
    if x <= 277_825.0:
        return 0.42 * x - 11_135.63
    return 0.45 * x - 19_470.38


def tax_de(gross: float, expat: bool = False) -> tuple[float, float, float]:
    """Germany 2026 Tax Class I (no church tax; 2026 SS ceilings €101.4K / €69.75K)."""
    rv_av = min(gross, 101_400.0) * (0.093 + 0.013)   # Pension 9.3% + Unemployment 1.3%
    kv_pv = min(gross, 69_750.0) * (0.0815 + 0.020)   # Health ~8.15% (incl Zusatz) + Care ~2.0%
    social = rv_av + kv_pv
    # Deductible portion of social contributions + employee lump-sum €1,230
    deduction = min(gross, 101_400.0) * 0.093 + min(gross, 69_750.0) * 0.099 + 1_230.0
    zve = max(0.0, gross - deduction)
    it = _de_estg_income_tax(zve)
    # Solidarity surcharge (5.5% above exemption ~€20,350 income tax, phased in at 11.9%)
    if it > 20_350.0:
        soli = min(it * 0.055, (it - 20_350.0) * 0.119)
    else:
        soli = 0.0
    total_it = it + soli
    return total_it, social, gross - total_it - social


def tax_nl(gross: float, expat: bool = False) -> tuple[float, float, float]:
    """Netherlands 2026 Box 1 (3-bracket) + optional 30% ruling (drops to 27% in 2027)."""
    taxable = gross * (0.70 if (expat and gross >= 68_000.0) else 1.0)
    b1 = min(taxable, 38_883.0)
    b2 = min(max(taxable - 38_883.0, 0.0), 79_137.0 - 38_883.0)
    b3 = max(taxable - 79_137.0, 0.0)
    # Note: 35.75% in bracket 1 already includes Dutch national insurance (volksverzekeringen)
    raw_tax = b1 * 0.3575 + b2 * 0.3756 + b3 * 0.4950
    # Approximate general tax credit (algemene heffingskorting) + labour tax credit (arbeidskorting)
    gen_credit = max(0.0, 3_115.0 - max(0.0, taxable - 29_736.0) * 0.06337)
    if taxable <= 45_592.0:
        lab_credit = min(5_685.0, taxable * 0.125)
    else:
        lab_credit = max(0.0, 5_685.0 - (taxable - 45_592.0) * 0.0651)
    total_tax = max(0.0, raw_tax - gen_credit - lab_credit)
    # Separate out display-only social share ~0 (already bundled into Box 1)
    return total_tax, 0.0, gross - total_tax


def tax_es(gross: float, expat: bool = False) -> tuple[float, float, float]:
    """Spain 2026 IRPF (blended national + Madrid/Catalonia) or Beckham Law (flat 24%)."""
    ss_cap = 5_101.20 * 12.0  # €61,214.40 (2026 max contribution base)
    ss = min(gross, ss_cap) * 0.0648
    # Employee solidarity contribution above max base (approx 0.15%–0.2% blended in 2026)
    if gross > ss_cap:
        excess = gross - ss_cap
        ss += min(excess, ss_cap * 0.10) * 0.0015 + min(max(excess - ss_cap * 0.10, 0.0), ss_cap * 0.40) * 0.0017 + max(excess - ss_cap * 0.50, 0.0) * 0.0020
    if expat:
        it = min(gross, 600_000.0) * 0.24 + max(gross - 600_000.0, 0.0) * 0.47
        return it, ss, gross - it - ss
    taxable = max(0.0, gross - ss - 2_000.0)
    brackets = [
        (12_450.0, 0.19),
        (20_200.0, 0.24),
        (35_200.0, 0.30),
        (60_000.0, 0.37),
        (300_000.0, 0.45),
        (float("inf"), 0.47),
    ]
    it = 0.0
    prev = 0.0
    for cap, rate in brackets:
        if taxable <= prev:
            break
        it += (min(taxable, cap) - prev) * rate
        prev = cap
    # Personal minimum allowance €5,550 credit at 19%
    it = max(0.0, it - 5_550.0 * 0.19)
    return it, ss, gross - it - ss


def tax_dk(gross: float, expat: bool = False) -> tuple[float, float, float]:
    """Denmark 2026 post-reform tax or Forskerordningen (8% AM + 27% = 32.84% eff)."""
    am = gross * 0.08
    rem = gross - am
    if expat and gross >= 65_400.0 * 12.0:
        it = rem * 0.27
        return it, am, gross - it - am
    # Standard 2026: personal allowance ~DKK 54,100; bottom+municipal avg ~37.1%;
    # middle/top tax reform 7.5% above DKK 641,200 / +7.5% above DKK 777,900 / +5% above DKK 2,592,700
    pa = 54_100.0
    base_tax = max(0.0, rem - pa) * 0.371
    mid_tax = max(0.0, rem - 641_200.0) * 0.075
    top_tax = max(0.0, rem - 777_900.0) * 0.075
    toptop = max(0.0, rem - 2_592_700.0) * 0.05
    it = base_tax + mid_tax + top_tax + toptop
    return it, am, gross - it - am


def tax_se(gross: float, municipal_rate: float = 0.306, expat: bool = False) -> tuple[float, float, float]:
    """Sweden 2026 municipal + 20% state tax above SEK 643,000 taxable; 25% Expert Tax relief."""
    eff_gross = gross * (0.75 if (expat and gross >= 88_801.0 * 12.0) else 1.0)
    # Approximate basic allowance + jobbskatteavdrag (earned income tax credit) for high earners
    basic = 17_300.0
    taxable = max(0.0, eff_gross - basic)
    mun_tax = taxable * municipal_rate
    state_tax = max(0.0, taxable - 643_000.0) * 0.20
    # Earned income tax credit phased down slightly; ~SEK 35,000 cap approximation
    eitc = min(35_000.0, taxable * 0.04)
    it = max(0.0, mun_tax + state_tax - eitc)
    return it, 0.0, gross - it


def tax_it(gross: float, expat: bool = False) -> tuple[float, float, float]:
    """Italy 2026 IRPEF + regional/municipal (~2.5%) + INPS 9.19%; Impatriati 50% exempt."""
    inps = gross * 0.0919
    base = max(0.0, gross - inps)
    if expat:
        exempt = min(gross, 600_000.0) * 0.50
        taxable = max(0.0, base - exempt)
    else:
        taxable = base
    b1 = min(taxable, 28_000.0)
    b2 = min(max(taxable - 28_000.0, 0.0), 50_000.0 - 28_000.0)
    b3 = max(taxable - 50_000.0, 0.0)
    irpef = b1 * 0.23 + b2 * 0.35 + b3 * 0.43 + taxable * 0.025
    return irpef, inps, gross - irpef - inps


def tax_fr(gross: float, expat: bool = False) -> tuple[float, float, float]:
    """France 2026 progressive IR (10% deduction cap €14,426) + employee social ~13.5% eff."""
    # Employee social contributions (capped pension + CSG/CRDS ~17–19% eff on €110K–130K)
    social = min(gross, 47_100.0) * 0.22 + max(gross - 47_100.0, 0.0) * 0.155
    # Deductible portion of social/CSG (~68% deductible in France; remaining CSG/CRDS non-deductible)
    net_before_abat = gross - social * 0.68
    if expat:
        net_before_abat *= 0.70  # 30% flat Impatriate regime exemption on IR base
    deduct = min(14_426.0, net_before_abat * 0.10)
    taxable = max(0.0, net_before_abat - deduct)
    brackets = [
        (11_497.0, 0.00),
        (29_315.0, 0.11),
        (83_823.0, 0.30),
        (180_294.0, 0.41),
        (float("inf"), 0.45),
    ]
    it = 0.0
    prev = 0.0
    for cap, rate in brackets:
        if taxable <= prev:
            break
        it += (min(taxable, cap) - prev) * rate
        prev = cap
    return it, social, gross - it - social


def _us_state_tax(gross: float, state: str) -> float:
    """2026 simplified US state + local income tax (single filer)."""
    if state in ("TX", "WA"):
        return gross * 0.0058 if state == "WA" else 0.0  # WA Cares 0.58%
    if state == "CA":
        t = max(0.0, gross - 5_706.0)
        brackets = [
            (11_079.0, 0.01), (26_264.0, 0.02), (41_452.0, 0.04),
            (57_542.0, 0.06), (72_724.0, 0.08), (371_479.0, 0.093),
            (445_771.0, 0.103), (742_953.0, 0.113), (float("inf"), 0.123),
        ]
        st = 0.0
        prev = 0.0
        for cap, rate in brackets:
            if t <= prev:
                break
            st += (min(t, cap) - prev) * rate
            prev = cap
        sdi = gross * 0.012  # Uncapped CA SDI
        return st + sdi
    if state == "NY_NYC":
        t = max(0.0, gross - 8_000.0)
        ny = (
            min(t, 8_500.0) * 0.04 +
            min(max(t - 8_500.0, 0.0), 11_700.0 - 8_500.0) * 0.045 +
            min(max(t - 11_700.0, 0.0), 13_900.0 - 11_700.0) * 0.0525 +
            min(max(t - 13_900.0, 0.0), 80_650.0 - 13_900.0) * 0.055 +
            min(max(t - 80_650.0, 0.0), 215_400.0 - 80_650.0) * 0.06 +
            max(t - 215_400.0, 0.0) * 0.0685
        )
        nyc = (
            min(t, 12_000.0) * 0.03078 +
            min(max(t - 12_000.0, 0.0), 25_000.0 - 12_000.0) * 0.03762 +
            min(max(t - 25_000.0, 0.0), 50_000.0 - 25_000.0) * 0.03819 +
            max(t - 50_000.0, 0.0) * 0.03876
        )
        return ny + nyc
    if state == "MA":
        return max(0.0, gross - 4_400.0) * 0.05
    if state == "OR":
        t = max(0.0, gross - 2_800.0)
        return (
            min(t, 4_400.0) * 0.0475 +
            min(max(t - 4_400.0, 0.0), 11_050.0 - 4_400.0) * 0.0675 +
            min(max(t - 11_050.0, 0.0), 125_000.0 - 11_050.0) * 0.0875 +
            max(t - 125_000.0, 0.0) * 0.099
        )
    if state == "DC":
        t = max(0.0, gross - 15_750.0)
        return (
            min(t, 10_000.0) * 0.04 +
            min(max(t - 10_000.0, 0.0), 40_000.0 - 10_000.0) * 0.06 +
            min(max(t - 40_000.0, 0.0), 60_000.0 - 40_000.0) * 0.065 +
            min(max(t - 60_000.0, 0.0), 250_000.0 - 60_000.0) * 0.085 +
            max(t - 250_000.0, 0.0) * 0.0925
        )
    if state == "PA":
        return gross * (0.0307 + 0.01)  # PA flat 3.07% + ~1% municipal EIT
    if state == "NC":
        return max(0.0, gross - 12_750.0) * 0.0399
    if state == "CO":
        return max(0.0, gross - 15_750.0) * 0.044
    # US Remote average blended state tax
    return max(0.0, gross - 15_750.0) * 0.045


def make_us_tax(state: str) -> Callable[[float, bool], tuple[float, float, float]]:
    def _fn(gross: float, expat: bool = False) -> tuple[float, float, float]:
        # 2026 IRS Single Filer
        taxable = max(0.0, gross - 15_750.0)
        brackets = [
            (12_400.0, 0.10), (50_400.0, 0.12), (105_700.0, 0.22),
            (201_750.0, 0.24), (256_050.0, 0.32), (640_600.0, 0.35),
            (float("inf"), 0.37),
        ]
        fed = 0.0
        prev = 0.0
        for cap, rate in brackets:
            if taxable <= prev:
                break
            fed += (min(taxable, cap) - prev) * rate
            prev = cap
        st = _us_state_tax(gross, state)
        fica = min(gross, 184_500.0) * 0.062 + gross * 0.0145 + max(gross - 200_000.0, 0.0) * 0.009
        total_it = fed + st
        return total_it, fica, gross - total_it - fica
    return _fn


def solve_gross(target_net: float, fn: Callable[[float, bool], tuple[float, float, float]], expat: bool = False) -> float:
    lo, hi = target_net, target_net * 2.8
    for _ in range(100):
        mid = (lo + hi) / 2.0
        if fn(mid, expat)[2] < target_net:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2.0


def parse_salary_range(text: str | None, default_curr: str) -> tuple[float, float, str] | None:
    if not text:
        return None
    curr = default_curr
    if "£" in text:
        curr = "GBP"
    elif "€" in text:
        curr = "EUR"
    elif "DKK" in text:
        curr = "DKK"
    elif "SEK" in text:
        curr = "SEK"
    elif "$" in text or "USD" in text:
        curr = "USD"
    nums = []
    for m in re.finditer(r"(\d[\d,\.]*)\s*([KkMm])?", text):
        raw = m.group(1).replace(",", "")
        try:
            val = float(raw)
        except ValueError:
            continue
        suf = (m.group(2) or "").lower()
        if suf == "k":
            val *= 1_000.0
        elif suf == "m":
            val *= 1_000_000.0
        if val >= 20_000:
            nums.append(val)
    if not nums:
        return None
    return (min(nums), max(nums), curr)


# ---------------------------------------------------------------------------
# All Unique Locations Captured in EU EM Dashboard
# ---------------------------------------------------------------------------

LOCATIONS: list[dict[str, Any]] = [
    # ---- EUROPE & UK ----
    {
        "id": "london_uk", "region": "EU", "city": "London", "country": "UK", "flag": "🇬🇧",
        "currency": "GBP", "tax_code": "UK", "numbeo_index": 79.7,
        "match_patterns": [r"\blondon\b"], "source_tab": "jobs", "hub_status": "active",
        "expat_scheme": None,
        "market_low": 125_000, "market_high": 175_000,
        "target_low": 145_000, "target_high": 165_000, "target_note": "base (+ equity)",
        "tax_note": "2026/27 HMRC (England/Wales). Personal Allowance £12,570 tapers above £100K (62% effective marginal rate £100K–£125,140 incl. NI). No expat income tax discount; 5% salary-sacrifice pension cuts tax efficiently.",
    },
    {
        "id": "cardiff_uk", "region": "EU", "city": "Cardiff", "country": "UK", "flag": "🇬🇧",
        "currency": "GBP", "tax_code": "UK", "numbeo_index": 51.4,
        "match_patterns": [r"\bcardiff\b"], "source_tab": "jobs", "hub_status": "active",
        "expat_scheme": None,
        "market_low": 100_000, "market_high": 140_000,
        "target_low": 115_000, "target_high": 135_000, "target_note": "base (+ equity)",
        "tax_note": "Same UK HMRC 2026/27 tax bands as London (62% effective marginal taper £100K–£125,140). ~35% cheaper than London on housing/living costs — Monzo offers UK-wide remote pay.",
    },
    {
        "id": "amsterdam_nl", "region": "EU", "city": "Amsterdam", "country": "Netherlands", "flag": "🇳🇱",
        "currency": "EUR", "tax_code": "NL", "numbeo_index": 72.5,
        "match_patterns": [r"\bamsterdam\b"], "source_tab": "jobs", "hub_status": "active",
        "expat_scheme": "30% ruling (2026; 27% from Jan 2027)",
        "market_low": 95_000, "market_high": 135_000,
        "target_low": 115_000, "target_high": 135_000, "target_note": "base (+ 8% holiday/equity)",
        "tax_note": "2026 Box 1 top rate 49.5% above €79,137. Eligible inbound hires get the 30% tax-free ruling (phasing to 27% on Jan 1, 2027 for new post-2024 rulings) for up to 5 years. Huge net boost.",
    },
    {
        "id": "copenhagen_dk", "region": "EU", "city": "Copenhagen", "country": "Denmark", "flag": "🇩🇰",
        "currency": "DKK", "tax_code": "DK", "numbeo_index": 68.0,
        "match_patterns": [r"copenhagen|københavn"], "source_tab": "jobs", "hub_status": "active",
        "expat_scheme": "Forskerordningen (27% + 8% AM = 32.84%)",
        "market_low": 750_000, "market_high": 1_050_000,
        "target_low": 880_000, "target_high": 1_050_000, "target_note": "base (+ pension/bonus)",
        "tax_note": "2026 reform introduces tiered top taxes (up to ~60.5% marginal). However, inbound hires earning ≥ DKK 65,400/mo (DKK 784.8K/yr) may qualify for the 7-year 32.84% flat expat scheme!",
    },
    {
        "id": "aarhus_dk", "region": "EU", "city": "Aarhus", "country": "Denmark", "flag": "🇩🇰",
        "currency": "DKK", "tax_code": "DK", "numbeo_index": 58.5,
        "match_patterns": [r"\baarhus\b"], "source_tab": "jobs", "hub_status": "active",
        "expat_scheme": "Forskerordningen (27% + 8% AM = 32.84%)",
        "market_low": 720_000, "market_high": 1_000_000,
        "target_low": 850_000, "target_high": 1_050_000, "target_note": "base (+ bonus/equity)",
        "tax_note": "~14% lower living cost than Copenhagen. Chainalysis Aarhus EM role posts DKK 870K–1.175M — safely clears the DKK 784.8K/yr threshold for the 32.84% flat expat tax scheme.",
    },
    {
        "id": "stockholm_se", "region": "EU", "city": "Stockholm", "country": "Sweden", "flag": "🇸🇪",
        "currency": "SEK", "tax_code": "SE_STHLM", "numbeo_index": 59.7,
        "match_patterns": [r"\bstockholm\b"], "source_tab": "reference", "hub_status": "reference",
        "expat_scheme": "Expert Tax Relief (25% tax-free, ≥ SEK 88.8K/mo)",
        "market_low": 820_000, "market_high": 1_150_000,
        "target_low": 1_070_000, "target_high": 1_200_000, "target_note": "base (aim ≥ SEK 1.07M for Expert Tax!)",
        "tax_note": "Reference hub (H&M Pricing Foundation). 2026 municipal (~30.6%) + 20% state tax above SEK 643K taxable. Automatic Expert Tax Relief (25% tax-free, 7 yrs) triggers at SEK 88,801/mo (SEK 1,065,612/yr); apply within 3 months.",
    },
    {
        "id": "lund_se", "region": "EU", "city": "Lund", "country": "Sweden", "flag": "🇸🇪",
        "currency": "SEK", "tax_code": "SE_LUND", "numbeo_index": 47.0,
        "match_patterns": [r"\blund\b"], "source_tab": "jobs", "hub_status": "active",
        "expat_scheme": "Expert Tax Relief (25% tax-free, ≥ SEK 88.8K/mo)",
        "market_low": 720_000, "market_high": 980_000,
        "target_low": 880_000, "target_high": 1_070_000, "target_note": "base (+ bonus)",
        "tax_note": "~21% cheaper than Stockholm. Axis Communications Lund roles. Municipal tax ~32.4% + 20% state above SEK 643K. Stretch to SEK 1.07M/yr unlocks automatic 25% tax-free Expert Tax Relief.",
    },
    {
        "id": "berlin_de", "region": "EU", "city": "Berlin", "country": "Germany", "flag": "🇩🇪",
        "currency": "EUR", "tax_code": "DE", "numbeo_index": 54.9,
        "match_patterns": [r"\bberlin\b"], "source_tab": "jobs", "hub_status": "active",
        "expat_scheme": None,
        "market_low": 88_000, "market_high": 125_000,
        "target_low": 110_000, "target_high": 125_000, "target_note": "base (+ equity)",
        "tax_note": "2026 Tax Class I (single; married Class III/V lowers tax meaningfully). Social security caps at €101.4K (pension/unemp) and €69.75K (health/care). JOIN Berlin EM pays €110K–€120K — well above EU Blue Card threshold.",
    },
    {
        "id": "hamburg_de", "region": "EU", "city": "Hamburg", "country": "Germany", "flag": "🇩🇪",
        "currency": "EUR", "tax_code": "DE", "numbeo_index": 54.2,
        "match_patterns": [r"\bhamburg\b"], "source_tab": "jobs", "hub_status": "active",
        "expat_scheme": None,
        "market_low": 88_000, "market_high": 125_000,
        "target_low": 108_000, "target_high": 125_000, "target_note": "base (+ equity)",
        "tax_note": "Identical 2026 federal tax & social security ceilings as Berlin; living costs virtually identical (~1% lower). No expat tax scheme in Germany; statutory health insurance capped at €69,750.",
    },
    {
        "id": "barcelona_es", "region": "EU", "city": "Barcelona", "country": "Spain", "flag": "🇪🇸",
        "currency": "EUR", "tax_code": "ES", "numbeo_index": 48.9,
        "match_patterns": [r"\bbarcelona\b|remote spain"], "source_tab": "jobs", "hub_status": "active",
        "expat_scheme": "Beckham Law (flat 24% up to €600K, 6 yrs)",
        "market_low": 75_000, "market_high": 115_000,
        "target_low": 95_000, "target_high": 115_000, "target_note": "base (+ equity; Affirm Remote ES pays €119–155K)",
        "tax_note": "Standard IRPF hits 45% over €60K, so the Beckham Law (flat 24% + SS capped at €5,101.20/mo) is massive! Must apply strictly within 6 months of Spanish Social Security registration.",
    },
    {
        "id": "madrid_es", "region": "EU", "city": "Madrid", "country": "Spain", "flag": "🇪🇸",
        "currency": "EUR", "tax_code": "ES", "numbeo_index": 49.4,
        "match_patterns": [r"\bmadrid\b"], "source_tab": "jobs", "hub_status": "active",
        "expat_scheme": "Beckham Law (flat 24% up to €600K, 6 yrs)",
        "market_low": 75_000, "market_high": 115_000,
        "target_low": 95_000, "target_high": 115_000, "target_note": "base (+ bonus/equity)",
        "tax_note": "Virtually identical CoL to Barcelona. Standard Madrid IRPF is slightly lower than Catalonia, and Beckham Law (flat 24% for 6 tax years) delivers huge savings above €60K gross.",
    },
    {
        "id": "leon_es", "region": "EU", "city": "León", "country": "Spain", "flag": "🇪🇸",
        "currency": "EUR", "tax_code": "ES", "numbeo_index": 36.0,
        "match_patterns": [r"\ble[oó]n\b"], "source_tab": "jobs", "hub_status": "active",
        "expat_scheme": "Beckham Law (flat 24% up to €600K, 6 yrs)",
        "market_low": 60_000, "market_high": 90_000,
        "target_low": 75_000, "target_high": 95_000, "target_note": "base (regional Spain band)",
        "tax_note": "Ebury lists Madrid; León. Regional Spain CoL ~27% cheaper than Madrid/Barcelona (Numbeo regional estimate ~36). Eligible for Beckham Law flat 24% tax if recruited from abroad.",
    },
    {
        "id": "milan_it", "region": "EU", "city": "Milan", "country": "Italy", "flag": "🇮🇹",
        "currency": "EUR", "tax_code": "IT", "numbeo_index": 58.9,
        "match_patterns": [r"\bmilan\b"], "source_tab": "jobs", "hub_status": "active",
        "expat_scheme": "Impatriati Regime (50% exempt; 60% w/ child, 5 yrs)",
        "market_low": 75_000, "market_high": 105_000,
        "target_low": 95_000, "target_high": 115_000, "target_note": "base (Satispay lists €97.2K)",
        "tax_note": "Standard IRPEF hits 43% over €50K + 9.19% INPS. Under Italy's 2026 Impatriati Regime, 50% of income (60% with a minor child) is tax-exempt up to €600K for 5 years (must stay 4+ years).",
    },
    {
        "id": "paris_fr", "region": "EU", "city": "Paris", "country": "France", "flag": "🇫🇷",
        "currency": "EUR", "tax_code": "FR", "numbeo_index": 62.9,
        "match_patterns": [r"\bparis\b"], "source_tab": "jobs", "hub_status": "closed",
        "expat_scheme": "Impatriate Regime (30% IR exemption, 8 yrs)",
        "market_low": 85_000, "market_high": 125_000,
        "target_low": 110_000, "target_high": 130_000, "target_note": "base (+ equity/bonus)",
        "tax_note": "Tracked via Brevo (currently closed). France's Impatriate Regime offers a flat 30% income tax exemption (not social contributions) for up to 8 years for inbound hires.",
    },

    # ---- UNITED STATES (H-1B TAB) ----
    {
        "id": "sf_bay_us", "region": "US", "city": "San Francisco / Bay Area", "country": "USA (CA)", "flag": "🇺🇸",
        "currency": "USD", "tax_code": "US_CA", "numbeo_index": 90.0,
        "match_patterns": [r"san francisco|foster city|menlo park|bay area|remote california"], "source_tab": "us", "hub_status": "active",
        "expat_scheme": None,
        "market_low": 215_000, "market_high": 295_000,
        "target_low": 235_000, "target_high": 275_000, "target_note": "base (+ RSU/equity)",
        "tax_note": "2026 IRS Single + CA progressive tax + uncapped 1.2% CA SDI + FICA (SS capped $184.5K). Note: US healthcare premiums & 401(k) sit outside this tax table; L-1A may beat H-1B lottery from PayPal.",
    },
    {
        "id": "sv_sj_us", "region": "US", "city": "Santa Clara / Sunnyvale / San Jose", "country": "USA (CA)", "flag": "🇺🇸",
        "currency": "USD", "tax_code": "US_CA", "numbeo_index": 80.5,
        "match_patterns": [r"santa clara|sunnyvale|san jose"], "source_tab": "us", "hub_status": "active",
        "expat_scheme": None,
        "market_low": 210_000, "market_high": 285_000,
        "target_low": 225_000, "target_high": 265_000, "target_note": "base (+ RSU/equity)",
        "tax_note": "Silicon Valley South Bay (~11% cheaper than SF proper on rent/CoL). Same 2026 CA income tax + uncapped 1.2% SDI + Federal/FICA as San Francisco.",
    },
    {
        "id": "nyc_us", "region": "US", "city": "New York City", "country": "USA (NY)", "flag": "🇺🇸",
        "currency": "USD", "tax_code": "US_NY_NYC", "numbeo_index": 100.0,
        "match_patterns": [r"new york|\bnyc\b"], "source_tab": "us", "hub_status": "active",
        "expat_scheme": None,
        "market_low": 215_000, "market_high": 295_000,
        "target_low": 240_000, "target_high": 280_000, "target_note": "base (+ RSU/equity)",
        "tax_note": "Highest US Numbeo baseline (100.0). Combines 2026 Federal + NY State (~6.85%) + NYC local income tax (~3.88%) + FICA. Strong total comp packages offset taxes via RSUs.",
    },
    {
        "id": "boston_us", "region": "US", "city": "Boston", "country": "USA (MA)", "flag": "🇺🇸",
        "currency": "USD", "tax_code": "US_MA", "numbeo_index": 82.4,
        "match_patterns": [r"\bboston\b|westford"], "source_tab": "us", "hub_status": "active",
        "expat_scheme": None,
        "market_low": 195_000, "market_high": 265_000,
        "target_low": 215_000, "target_high": 255_000, "target_note": "base (+ RSU/equity)",
        "tax_note": "2026 Massachusetts flat 5.0% state tax (+4% surtax only above $1.08M). Lower tax drag than CA/NYC while housing remains high (Numbeo 82.4).",
    },
    {
        "id": "dc_us", "region": "US", "city": "Washington, DC", "country": "USA (DC)", "flag": "🇺🇸",
        "currency": "USD", "tax_code": "US_DC", "numbeo_index": 79.1,
        "match_patterns": [r"washington,\s*dc|us,\s*dc"], "source_tab": "us", "hub_status": "active",
        "expat_scheme": None,
        "market_low": 190_000, "market_high": 255_000,
        "target_low": 205_000, "target_high": 245_000, "target_note": "base (+ equity/bonus)",
        "tax_note": "2026 DC progressive tax (~8.5%–9.25% marginal at EM salaries). Living costs comparable to London (79.1 vs 79.7).",
    },
    {
        "id": "seattle_us", "region": "US", "city": "Seattle / Bellevue", "country": "USA (WA)", "flag": "🇺🇸",
        "currency": "USD", "tax_code": "US_WA", "numbeo_index": 76.9,
        "match_patterns": [r"seattle|bellevue|redmond"], "source_tab": "us", "hub_status": "active",
        "expat_scheme": None,
        "market_low": 205_000, "market_high": 280_000,
        "target_low": 215_000, "target_high": 255_000, "target_note": "base (+ RSU/equity)",
        "tax_note": "0% Washington wage income tax (only 0.58% WA Cares payroll deduction)! Highest after-tax take-home among Tier-1 US tech hubs alongside Austin.",
    },
    {
        "id": "colorado_us", "region": "US", "city": "Denver / Colorado (Remote)", "country": "USA (CO)", "flag": "🇺🇸",
        "currency": "USD", "tax_code": "US_CO", "numbeo_index": 64.0,
        "match_patterns": [r"us,\s*co|colorado|denver"], "source_tab": "us", "hub_status": "active",
        "expat_scheme": None,
        "market_low": 180_000, "market_high": 240_000,
        "target_low": 190_000, "target_high": 225_000, "target_note": "base (+ equity)",
        "tax_note": "2026 Colorado flat 4.4% state income tax. Uses Denver metro Numbeo CoL (~64.0).",
    },
    {
        "id": "portland_us", "region": "US", "city": "Portland", "country": "USA (OR)", "flag": "🇺🇸",
        "currency": "USD", "tax_code": "US_OR", "numbeo_index": 63.3,
        "match_patterns": [r"\bportland\b"], "source_tab": "us", "hub_status": "active",
        "expat_scheme": None,
        "market_low": 180_000, "market_high": 240_000,
        "target_low": 195_000, "target_high": 230_000, "target_note": "base (+ equity)",
        "tax_note": "2026 Oregon progressive tax up to 9.9% above $125K (no state sales tax offsets some everyday spending).",
    },
    {
        "id": "austin_us", "region": "US", "city": "Austin", "country": "USA (TX)", "flag": "🇺🇸",
        "currency": "USD", "tax_code": "US_TX", "numbeo_index": 59.2,
        "match_patterns": [r"\baustin\b|us,\s*tx"], "source_tab": "us", "hub_status": "active",
        "expat_scheme": None,
        "market_low": 180_000, "market_high": 245_000,
        "target_low": 190_000, "target_high": 230_000, "target_note": "base (+ equity)",
        "tax_note": "0% Texas state income tax! Best purchasing-power-to-pay ratio among all US tech hubs in this dashboard (~41% cheaper than NYC).",
    },
    {
        "id": "durham_us", "region": "US", "city": "Durham / Raleigh", "country": "USA (NC)", "flag": "🇺🇸",
        "currency": "USD", "tax_code": "US_NC", "numbeo_index": 56.1,
        "match_patterns": [r"\bdurham\b|raleigh|us,\s*nc"], "source_tab": "us", "hub_status": "active",
        "expat_scheme": None,
        "market_low": 175_000, "market_high": 230_000,
        "target_low": 185_000, "target_high": 220_000, "target_note": "base (+ equity)",
        "tax_note": "2026 North Carolina flat 3.99% tax (phased lower vs prior years). Research Triangle uses Raleigh Numbeo CoL (56.1).",
    },
    {
        "id": "pittsburgh_us", "region": "US", "city": "Pittsburgh", "country": "USA (PA)", "flag": "🇺🇸",
        "currency": "USD", "tax_code": "US_PA", "numbeo_index": 54.5,
        "match_patterns": [r"\bpittsburgh\b|us,\s*pa"], "source_tab": "us", "hub_status": "active",
        "expat_scheme": None,
        "market_low": 175_000, "market_high": 225_000,
        "target_low": 185_000, "target_high": 215_000, "target_note": "base (+ equity)",
        "tax_note": "2026 Pennsylvania flat 3.07% state tax + ~1% local Earned Income Tax. Very affordable US housing relative to EM pay.",
    },
    {
        "id": "us_remote", "region": "US", "city": "US Remote (National Avg)", "country": "USA (Remote)", "flag": "🇺🇸",
        "currency": "USD", "tax_code": "US_AVG", "numbeo_index": 64.0,
        "match_patterns": [r"remote\s*-\s*u|united states\s*-\s*remote|united states\s*\|\s*remote|^united states$|^usa$"], "source_tab": "us", "hub_status": "active",
        "expat_scheme": None,
        "market_low": 195_000, "market_high": 265_000,
        "target_low": 210_000, "target_high": 250_000, "target_note": "base (+ RSU/equity)",
        "tax_note": "Blended 4.5% state tax estimate + mid-tier US metro CoL (~64.0). Actual take-home varies widely by state chosen (0% WA/TX vs 9–13% CA/NY).",
    },
]

TAX_FNS: dict[str, Callable[[float, bool], tuple[float, float, float]]] = {
    "UK": tax_uk,
    "DE": tax_de,
    "NL": tax_nl,
    "ES": tax_es,
    "DK": tax_dk,
    "SE_STHLM": lambda g, e=False: tax_se(g, 0.306, e),
    "SE_LUND": lambda g, e=False: tax_se(g, 0.324, e),
    "IT": tax_it,
    "FR": tax_fr,
    "US_CA": make_us_tax("CA"),
    "US_NY_NYC": make_us_tax("NY_NYC"),
    "US_WA": make_us_tax("WA"),
    "US_TX": make_us_tax("TX"),
    "US_MA": make_us_tax("MA"),
    "US_OR": make_us_tax("OR"),
    "US_DC": make_us_tax("DC"),
    "US_PA": make_us_tax("PA"),
    "US_NC": make_us_tax("NC"),
    "US_CO": make_us_tax("CO"),
    "US_AVG": make_us_tax("AVG"),
}


def compute_scenario(
    india_net_mo_inr: float,
    spend_frac: float,
    mult: float,
    curr: str,
    tax_fn: Callable[[float, bool], tuple[float, float, float]],
    expat: bool = False,
) -> dict[str, Any]:
    fx = FX_INR[curr]
    net_mo_local = (india_net_mo_inr * spend_frac * mult + india_net_mo_inr * (1.0 - spend_frac)) / fx
    net_yr_local = net_mo_local * 12.0
    gross_yr = solve_gross(net_yr_local, tax_fn, expat=expat)
    it, soc, _ = tax_fn(gross_yr, expat)
    tot_tax = it + soc
    return {
        "spend_frac": spend_frac,
        "net_mo": round(net_mo_local),
        "net_yr": round(net_yr_local),
        "gross_yr": round(gross_yr),
        "gross_mo": round(gross_yr / 12.0),
        "income_tax_yr": round(it),
        "social_yr": round(soc),
        "total_tax_yr": round(tot_tax),
        "eff_tax_pct": round((tot_tax / gross_yr) * 100.0, 1) if gross_yr else 0.0,
        "gross_yr_inr": round(gross_yr * fx),
        "net_mo_inr": round(net_mo_local * fx),
    }


def main() -> None:
    eu_jobs = list(json.loads(EU_STATE.read_text(encoding="utf-8")).get("jobs", {}).values())
    us_jobs = list(json.loads(US_STATE.read_text(encoding="utf-8")).get("jobs", {}).values())

    records: list[dict[str, Any]] = []
    for loc in LOCATIONS:
        curr = loc["currency"]
        fx = FX_INR[curr]
        mult = col_mult(loc["numbeo_index"])
        tax_fn = TAX_FNS[loc["tax_code"]]

        # Collect matching jobs & disclosed salaries from cached state
        pool = eu_jobs if loc["source_tab"] == "jobs" else (us_jobs if loc["source_tab"] == "us" else [])
        matched_jobs = []
        for j in pool:
            loc_str = j.get("location") or ""
            if any(re.search(pat, loc_str, re.I) for pat in loc["match_patterns"]):
                matched_jobs.append(j)
        active_matched = [j for j in matched_jobs if j.get("status") == "active"]
        companies = sorted({j.get("company", "") for j in (active_matched or matched_jobs) if j.get("company")})

        posted_samples = []
        posted_lows, posted_highs = [], []
        for j in active_matched:
            sal = j.get("salary") or ""
            if not sal:
                continue
            parsed = parse_salary_range(sal, curr)
            if parsed and parsed[2] == curr:
                posted_lows.append(parsed[0])
                posted_highs.append(parsed[1])
                posted_samples.append({
                    "company": j.get("company", ""),
                    "title": j.get("title", ""),
                    "salary": sal,
                })

        # Compute baseline 4 scenarios (standard + expat if eligible)
        std_50 = compute_scenario(DEFAULT_INDIA_NET_MO_INR, 0.50, mult, curr, tax_fn, expat=False)
        exp_50 = compute_scenario(DEFAULT_INDIA_NET_MO_INR, 0.50, mult, curr, tax_fn, expat=True) if loc["expat_scheme"] else None

        scenarios = {}
        for key, sf in [("s40", 0.40), ("s50", 0.50), ("s65", 0.65), ("s100", 1.00)]:
            scenarios[key] = {
                "std": compute_scenario(DEFAULT_INDIA_NET_MO_INR, sf, mult, curr, tax_fn, expat=False),
                "exp": compute_scenario(DEFAULT_INDIA_NET_MO_INR, sf, mult, curr, tax_fn, expat=True) if loc["expat_scheme"] else None,
            }

        sym = CURR_SYM[curr]
        tlo, thi = loc["target_low"], loc["target_high"]
        if curr in ("DKK", "SEK"):
            paste_text = f"{sym}{tlo:,.0f} – {sym}{thi:,.0f}/year {loc['target_note']}"
        else:
            paste_text = f"{sym}{tlo:,.0f} – {sym}{thi:,.0f} {loc['target_note']}"

        records.append({
            "id": loc["id"],
            "region": loc["region"],
            "city": loc["city"],
            "country": loc["country"],
            "flag": loc["flag"],
            "currency": curr,
            "symbol": sym,
            "fx_inr": fx,
            "tax_code": loc["tax_code"],
            "numbeo_index": loc["numbeo_index"],
            "col_mult": mult,
            "hub_status": loc["hub_status"],
            "active_roles": len(active_matched),
            "total_roles": len(matched_jobs),
            "companies": companies[:12],
            "posted_samples": posted_samples[:6],
            "posted_low": round(min(posted_lows)) if posted_lows else None,
            "posted_high": round(max(posted_highs)) if posted_highs else None,
            "expat_scheme": loc["expat_scheme"],
            "std_50": std_50,
            "exp_50": exp_50,
            "scenarios": scenarios,
            "market_low": loc["market_low"],
            "market_high": loc["market_high"],
            "target_low": tlo,
            "target_high": thi,
            "target_note": loc["target_note"],
            "paste_text": paste_text,
            "tax_note": loc["tax_note"],
        })

    payload = {
        "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "baseline_india_net_mo_inr": DEFAULT_INDIA_NET_MO_INR,
        "baseline_india_net_yr_inr": DEFAULT_INDIA_NET_MO_INR * 12,
        "default_spend_frac": DEFAULT_SPEND_FRAC,
        "london_anchor_index": LONDON_INDEX,
        "london_anchor_mult": LONDON_VS_BLR_MULT,
        "fx_inr": FX_INR,
        "curr_sym": CURR_SYM,
        "closed_pan_eu_note": "Note: A closed n8n listing in jobs_state.json spanned 23 European countries (including Norway, Ireland, Poland, Estonia, Portugal, etc.; posted €108.6K–€149.3K) and is omitted from city rows to keep active hubs readable. Stockholm, Sweden is included as a reference row (H&M Pricing Foundation role).",
        "locations": records,
    }

    OUT_FILE.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")

    # Summary print
    print(f"Wrote {OUT_FILE} ({len(records)} locations)")
    print(f"{'Location':36s} {'Mult':>5s} {'Std Net/mo':>14s} {'Std Gross/yr':>15s} {'Eff%':>5s} {'Exp Gross/yr':>15s} {'Target':>24s} {'Roles':>5s}")
    for r in records:
        s = r["std_50"]
        e = r["exp_50"]
        sym = r["symbol"]
        e_str = f"{sym}{e['gross_yr']:,.0f}" if e else "—"
        net_str = f"{sym}{s['net_mo']:,.0f}"
        grs_str = f"{sym}{s['gross_yr']:,.0f}"
        tgt_str = f"{sym}{r['target_low']//1000}K-{r['target_high']//1000}K"
        print(
            f"{r['city'] + ', ' + r['country']:36s} {r['col_mult']:4.2f}x "
            f"{net_str:>14s} {grs_str:>15s} "
            f"{s['eff_tax_pct']:4.1f}% {e_str:>15s} {tgt_str:>24s} {r['active_roles']:5d}"
        )


if __name__ == "__main__":
    main()
