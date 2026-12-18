#!/usr/bin/env python3
"""
Congress Trading History Seeder
===============================

Scrapes historical congressional trading data from an external source
into the congress_trades table.

Uses FlareSolverr to bypass Cloudflare protection and extracts data from
the embedded Next.js data chunks.

Usage:
    python web_dashboard/scripts/seed_capitol_trades.py [--months-back N]
"""

import sys
import os
import time
import argparse
import re
import json
from pathlib import Path
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from typing import Dict, Any, Optional, List

# Fix Windows console encoding (only when run as a script so importing in pytest
# does not wrap/close pytest's captured stdout/stderr streams).
if sys.platform == 'win32' and __name__ == '__main__':
    import io
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    elif hasattr(sys.stdout, 'buffer'):
        sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')
    if hasattr(sys.stderr, 'reconfigure'):
        sys.stderr.reconfigure(encoding='utf-8', errors='replace')
    elif hasattr(sys.stderr, 'buffer'):
        sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding='utf-8', errors='replace')

# Add project root to path
project_root = Path(__file__).parent.parent.parent
sys.path.insert(0, str(project_root))
sys.path.insert(0, str(project_root / 'web_dashboard'))

# Load environment variables
from dotenv import load_dotenv
env_path = project_root / 'web_dashboard' / '.env'
if env_path.exists():
    load_dotenv(env_path)
else:
    load_dotenv()

import requests
import logging
from bs4 import BeautifulSoup

# Setup logging
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

# The website URL (from environment variable)
BASE_URL = os.getenv("CONGRESS_TRADES_BASE_URL", "")
if not BASE_URL:
    raise ValueError("CONGRESS_TRADES_BASE_URL environment variable not set")

from web_fetch_client import fetch_page_via_flaresolverr, get_web_fetch_client

# Direct request headers (fallback if FlareSolverr unavailable)
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.5",
}

# Module-level cache for politician state lookups (avoids repeated DB queries)
_POLITICIAN_STATE_CACHE = {}

# Pre-loaded flag to avoid repeated bulk queries
_POLITICIAN_CACHE_LOADED = False

# Reusable Supabase client (initialized once)
_SUPABASE_CLIENT = None

def get_supabase_client():
    """Get or create a reusable Supabase client for state lookups."""
    global _SUPABASE_CLIENT
    if _SUPABASE_CLIENT is None:
        try:
            from supabase_client import SupabaseClient
            _SUPABASE_CLIENT = SupabaseClient(use_service_role=True)
        except Exception:
            pass
    return _SUPABASE_CLIENT

def preload_politician_states():
    """Pre-load all politician states from database to avoid per-trade queries."""
    global _POLITICIAN_STATE_CACHE, _POLITICIAN_CACHE_LOADED
    
    if _POLITICIAN_CACHE_LOADED:
        return  # Already loaded
    
    client = get_supabase_client()
    if not client:
        _POLITICIAN_CACHE_LOADED = True
        return
    # If not found by bioguide, try to find by name (case insensitive)
    if not existing:
        existing = client.supabase.table('politicians')\
            .select('*')\
            .ilike('name', name)\
            .execute()
            
        if existing.data:
            return existing.data[0]['id']

    # Check KNOWN_HISTORICAL_MAP
    # If the name matches a known missing/historical politician, force use of that metadata
    # This prevents creating a TMP record for someone who just hasn't been imported yet.
    name_lower = name.lower().strip()
    if name_lower in KNOWN_HISTORICAL_MAP:
        hist_data = KNOWN_HISTORICAL_MAP[name_lower]
        logger.info(f"Using known historical metadata for {name}: {hist_data['bioguide']}")
        
        # Check if this real bioguide already exists (failed name match?)
        real_check = client.supabase.table('politicians').select('*').eq('bioguide_id', hist_data['bioguide']).execute()
        if real_check.data:
            # We found the real record by ID! Use it.
            return real_check.data[0]['id']
            
        # Create new real record
        new_pol = {
            'name': name,  # Use scraper name, or maybe hardcoded proper name? Scraper name usually fine.
            'bioguide_id': hist_data['bioguide'],
            'party': hist_data['party'],
            'state': hist_data['state'],
            'chamber': hist_data['chamber'],
            'updated_at': datetime.now().isoformat()
        }
        res = client.supabase.table('politicians').insert(new_pol).execute()
        if res.data:
            logger.info(f"Created historical politician: {name} ({hist_data['bioguide']})")
            return res.data[0]['id']

    # Create new politician with temp ID if no match found
    # Generate a deterministic temp ID based on name hash if no bioguide provided
    try:
        from supabase_pagination import fetch_all_rows

        rows = fetch_all_rows(
            client,
            'politicians',
            'name, state',
            order='id',
        )
        
        if rows:
            for pol in rows:
                name = pol.get('name', '').strip()
                state = pol.get('state')
                if name and state:
                    _POLITICIAN_STATE_CACHE[name] = state
                    # Also cache by first + last name variations
                    parts = name.split()
                    if len(parts) >= 2:
                        # "John Smith" -> cache as "John Smith"
                        _POLITICIAN_STATE_CACHE[f"{parts[0]} {parts[-1]}"] = state
            
            logger.info(f"Pre-loaded {len(_POLITICIAN_STATE_CACHE)} politician state mappings")
    except Exception as e:
        logger.debug(f"Could not pre-load politician states: {e}")
    
    _POLITICIAN_CACHE_LOADED = True


def fetch_page_direct(url: str) -> Optional[str]:
    """Fetch a page directly (may be blocked by Cloudflare)."""
    try:
        response = requests.get(url, headers=HEADERS, timeout=30)
        if response.status_code == 200:
            return response.text
        else:
            logger.warning(f"Direct request returned status {response.status_code}")
            return None
    except Exception as e:
        logger.warning(f"Direct request failed: {e}")
        return None


_FLIGHT_REF_RE = re.compile(r"^\$([0-9a-fA-F]+)$")
_FLIGHT_ROW_START_RE = re.compile(r"(?:^|[\r\n])([0-9a-fA-F]+):(?=\s*[\{\[])")
_NEXT_F_PUSH_STR_RE = re.compile(r'__next_f\.push\(\[\s*\d+\s*,\s*(?=")')


def _extract_next_f_payload(all_script_text: str) -> str:
    """Decode Next.js ``__next_f.push([n, "..."])`` string chunks into a flight payload.

    Falls back to simple unescaping when the script text is not wrapped in standard
    JSON-quoted ``__next_f.push`` calls.
    """
    decoder = json.JSONDecoder()
    chunks: List[str] = []
    for match in _NEXT_F_PUSH_STR_RE.finditer(all_script_text):
        try:
            chunk, _ = decoder.raw_decode(all_script_text, match.end())
            if isinstance(chunk, str):
                chunks.append(chunk)
        except json.JSONDecodeError:
            continue

    if chunks:
        return "".join(chunks)

    return all_script_text.replace('\\"', '"').replace('\\\\', '\\').replace('\\n', '\n')


def build_flight_ref_map(payload: str) -> Dict[str, Any]:
    """Build a ``row_id -> parsed JSON object`` map for all ``<id>:{...}`` / ``<id>:[...]`` rows."""
    decoder = json.JSONDecoder()
    ref_map: Dict[str, Any] = {}
    for match in _FLIGHT_ROW_START_RE.finditer(payload):
        row_id = match.group(1).lower()
        val_start = match.end()
        while val_start < len(payload) and payload[val_start].isspace():
            val_start += 1
        try:
            obj, _ = decoder.raw_decode(payload, val_start)
            ref_map[row_id] = obj
        except json.JSONDecodeError:
            continue
    return ref_map


def resolve_flight_refs(
    obj: Any,
    ref_map: Dict[str, Any],
    max_depth: int = 8,
    _depth: int = 0,
    _seen: Optional[set] = None,
) -> Any:
    """Recursively replace ``$<id>`` flight references with their objects from ``ref_map``."""
    if _depth >= max_depth or not ref_map:
        return obj

    if isinstance(obj, str):
        m = _FLIGHT_REF_RE.match(obj)
        if m:
            key = m.group(1).lower()
            if key in ref_map and (_seen is None or key not in _seen):
                next_seen = {key} if _seen is None else (_seen | {key})
                return resolve_flight_refs(
                    ref_map[key],
                    ref_map,
                    max_depth=max_depth,
                    _depth=_depth + 1,
                    _seen=next_seen,
                )
        return obj

    if isinstance(obj, dict):
        return {
            k: resolve_flight_refs(v, ref_map, max_depth=max_depth, _depth=_depth + 1, _seen=_seen)
            for k, v in obj.items()
        }

    if isinstance(obj, list):
        return [
            resolve_flight_refs(item, ref_map, max_depth=max_depth, _depth=_depth + 1, _seen=_seen)
            for item in obj
        ]

    return obj


_TABLE_SIZE_MAP: Dict[str, str] = {
    "<1k": "$1 - $1,000",
    "1k-15k": "$1,001 - $15,000",
    "15k-50k": "$15,001 - $50,000",
    "50k-100k": "$50,001 - $100,000",
    "100k-250k": "$100,001 - $250,000",
    "250k-500k": "$250,001 - $500,000",
    "500k-1m": "$500,001 - $1,000,000",
    "1m-5m": "$1,000,001 - $5,000,000",
    "5m-25m": "$5,000,001 - $25,000,000",
    "25m-50m": "$25,000,001 - $50,000,000",
    ">50m": "Over $50,000,000",
    ">1m": "Over $1,000,000",
}


def _parse_table_size(raw: Optional[str]) -> str:
    """Convert capitoltrades table size shorthand (e.g. '15K–50K') to standard DB range."""
    if not raw:
        return ""
    text = str(raw).strip()
    if not text or text.upper() in {"N/A", "--"}:
        return ""
    # Normalize en-dash / em-dash to hyphen and strip spaces for lookup
    key = re.sub(r"[\u2013\u2014]", "-", text).replace(" ", "").lower()
    if key in _TABLE_SIZE_MAP:
        return _TABLE_SIZE_MAP[key]
    return re.sub(r"[\u2013\u2014]", " - ", text)


def parse_table_date(
    raw: Optional[str],
    reference_date: Optional[date] = None,
) -> Optional[str]:
    """Parse a capitoltrades HTML table date cell (e.g. '06:05 | Today', '11 Dec | 2026') to YYYY-MM-DD."""
    if not raw:
        return None
    ref = reference_date or datetime.now(timezone.utc).date()
    cleaned = re.sub(r"[\|\n\r\t]+", " ", str(raw))
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if not cleaned:
        return None

    lower = cleaned.lower()
    if "today" in lower:
        return ref.isoformat()
    if "yesterday" in lower:
        return (ref - timedelta(days=1)).isoformat()

    # Strip leading HH:MM time if present alongside a date
    no_time = re.sub(r"^\d{1,2}:\d{2}\s*", "", cleaned).strip()
    # capitoltrades writes September as "Sept" ("30 Sept 2026"), which %b does not accept.
    no_time = re.sub(r"\bSept\b", "Sep", no_time, flags=re.IGNORECASE)
    cleaned = re.sub(r"\bSept\b", "Sep", cleaned, flags=re.IGNORECASE)

    for candidate in (no_time, cleaned):
        for fmt in ("%d %b %Y", "%d %B %Y", "%b %d %Y", "%b %d, %Y", "%B %d, %Y", "%Y-%m-%d"):
            try:
                return datetime.strptime(candidate, fmt).date().isoformat()
            except ValueError:
                continue

    # Match embedded "11 Dec 2026" or "Dec 11 2026"
    m = re.search(r"\b(\d{1,2}\s+[A-Za-z]{3,9}\s+\d{4})\b", cleaned)
    if m:
        for fmt in ("%d %b %Y", "%d %B %Y"):
            try:
                return datetime.strptime(m.group(1), fmt).date().isoformat()
            except ValueError:
                continue

    return None


def _parse_table_price(raw: Optional[str]) -> Optional[float]:
    """Parse a table price cell like '$117.12' or '$1,113.23' to float, or None."""
    if not raw:
        return None
    cleaned = str(raw).strip().replace("$", "").replace(",", "")
    if not cleaned or cleaned.upper() in {"N/A", "--"}:
        return None
    try:
        return float(cleaned)
    except ValueError:
        return None


def _parse_table_time_minutes(raw: Optional[str]) -> Optional[int]:
    """Extract ``HH:MM`` as minutes since midnight from a published cell, or None."""
    if not raw:
        return None
    m = re.search(r"\b(\d{1,2}):(\d{2})\b", str(raw))
    if not m:
        return None
    hour, minute = int(m.group(1)), int(m.group(2))
    if 0 <= hour <= 23 and 0 <= minute <= 59:
        return hour * 60 + minute
    return None


@dataclass(frozen=True)
class DateCalibration:
    """Browser-timezone calibration derived from overlapping HTML-table and flight trades."""

    tx_shift_days: int
    display_offset_hours: float
    overlap_count: int
    source: str  # "calibrated" or "fallback"

    def local_reference_date(self, now_utc: Optional[datetime] = None) -> date:
        now = now_utc or datetime.now(timezone.utc)
        if now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)
        return (now + timedelta(hours=self.display_offset_hours)).date()


def _fallback_display_offset_hours(tz_name: str, now_utc: Optional[datetime] = None) -> float:
    now = now_utc or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    try:
        offset = now.astimezone(ZoneInfo(tz_name)).utcoffset()
        if offset is not None:
            return offset.total_seconds() / 3600.0
    except Exception as exc:
        logger.warning("Could not resolve timezone %r (%s); defaulting offset to -8h", tz_name, exc)
    return -8.0


def _format_offset_hours(hours: float) -> str:
    if float(hours).is_integer():
        return f"{int(hours):+d}h"
    return f"{hours:+.1f}h"


def _extract_trades_from_flight(soup: BeautifulSoup) -> List[Dict[str, Any]]:
    """Extract trade objects from Next.js ``__next_f.push`` scripts (resolving ``$<id>`` refs)."""
    trades: List[Dict[str, Any]] = []
    scripts = soup.find_all('script')

    all_script_text = ""
    for script in scripts:
        if script.string and '__next_f.push' in script.string:
            all_script_text += script.string + "\n"

    if not all_script_text:
        return trades

    payload = _extract_next_f_payload(all_script_text)
    ref_map = build_flight_ref_map(payload)

    tx_id_pattern = r'"_txId"\s*:\s*(\d+)'
    tx_matches = list(re.finditer(tx_id_pattern, payload))
    if not tx_matches:
        return trades

    decoder = json.JSONDecoder()
    for match in tx_matches:
        start_pos = match.start()

        brace_count = 0
        obj_start = start_pos
        for i in range(start_pos, -1, -1):
            if payload[i] == '}':
                brace_count += 1
            elif payload[i] == '{':
                if brace_count == 0:
                    obj_start = i
                    break
                brace_count -= 1

        try:
            trade_obj, _ = decoder.raw_decode(payload, obj_start)
            if not isinstance(trade_obj, dict):
                continue
            if ref_map:
                trade_obj = resolve_flight_refs(trade_obj, ref_map)

            if '_txId' in trade_obj and ('politician' in trade_obj or 'txDate' in trade_obj):
                trades.append(trade_obj)
        except json.JSONDecodeError:
            continue

    seen_ids = set()
    unique_trades = []
    for trade in trades:
        tx_id = trade.get('_txId')
        if tx_id and tx_id not in seen_ids:
            seen_ids.add(tx_id)
            unique_trades.append(trade)
    return unique_trades


_TRADE_ROW_LINK_RE = re.compile(r"/trades/\d+")


def has_trade_rows(html: Optional[str]) -> bool:
    """True when ``html`` contains real trade-row links (``/trades/<id>``).

    A plain ``"/trades/"`` substring is not enough: pages served without their table still
    contain it in navigation and scripts (seen on page 6 in production, 2026-12-16).
    """
    return bool(html) and _TRADE_ROW_LINK_RE.search(html) is not None


def calibrate_table_dates(
    html: str,
    now_utc: Optional[datetime] = None,
) -> DateCalibration:
    """Calibrate HTML table date shift and browser timezone offset from overlapping flight trades.

    Raises ``ParserBrokenError("date calibration inconsistent: ...")`` when fewer than 80%
    of overlapping rows agree on the shift or timezone offset.
    Falls back to ``CONGRESS_TRADES_DISPLAY_TZ`` (default ``America/Los_Angeles``) and
    ``tx_shift=+1`` when no overlapping rows are present.
    """
    soup = BeautifulSoup(html, 'html.parser')
    table_trades = extract_trades_from_table(soup, reference_date=None, tx_shift_days=0)
    flight_trades = _extract_trades_from_flight(soup)

    flight_by_id = {
        int(t['_txId']): t for t in flight_trades if t.get('_txId') is not None
    }

    tx_shifts: List[int] = []
    tz_offsets: List[float] = []

    for row in table_trades:
        tx_id = row.get('_txId')
        if tx_id is None or int(tx_id) not in flight_by_id:
            continue
        flight = flight_by_id[int(tx_id)]

        # 1. Compare flight txDate (UTC date) vs unshifted table traded date
        table_tx_str = row.get('txDate')
        flight_tx_str = flight.get('txDate')
        if table_tx_str and flight_tx_str:
            try:
                table_tx = datetime.strptime(str(table_tx_str)[:10], "%Y-%m-%d").date()
                flight_tx = datetime.strptime(str(flight_tx_str)[:10], "%Y-%m-%d").date()
                tx_shifts.append((flight_tx - table_tx).days)
            except ValueError:
                pass

        # 2. Compare table published HH:MM (browser local) vs flight pubDate (UTC)
        raw_pub_cell = row.get('_rawPubCell')
        flight_pub_str = flight.get('pubDate')
        table_mins = _parse_table_time_minutes(raw_pub_cell)
        if table_mins is not None and flight_pub_str and 'T' in str(flight_pub_str):
            try:
                pub_dt = datetime.fromisoformat(str(flight_pub_str).replace('Z', '+00:00'))
                pub_utc = pub_dt.astimezone(timezone.utc)
                utc_mins = pub_utc.hour * 60 + pub_utc.minute
                diff_mins = (table_mins - utc_mins) % 1440
                if diff_mins > 720:
                    diff_mins -= 1440
                # Round to nearest 15 minutes so seconds do not split buckets
                offset_h = round(diff_mins / 15.0) * 15.0 / 60.0
                tz_offsets.append(offset_h)
            except ValueError:
                pass

    default_tz = os.getenv("CONGRESS_TRADES_DISPLAY_TZ", "America/Los_Angeles")

    if not tx_shifts:
        fallback_offset = _fallback_display_offset_hours(default_tz, now_utc=now_utc)
        logger.warning(
            "date calibration: no overlapping table/flight trades found; "
            "falling back to tx_shift=+1d, display_tz=%s (offset=%s)",
            default_tz,
            _format_offset_hours(fallback_offset),
        )
        return DateCalibration(
            tx_shift_days=1,
            display_offset_hours=fallback_offset,
            overlap_count=0,
            source="fallback",
        )

    tx_counts = Counter(tx_shifts)
    best_tx_shift, tx_agree = tx_counts.most_common(1)[0]
    if tx_agree / len(tx_shifts) < 0.80:
        raise ParserBrokenError(
            f"date calibration inconsistent: tx_shift_days={dict(tx_counts)} "
            f"({tx_agree}/{len(tx_shifts)} agree)"
        )

    if tz_offsets:
        tz_counts = Counter(tz_offsets)
        best_offset, tz_agree = tz_counts.most_common(1)[0]
        if tz_agree / len(tz_offsets) < 0.80:
            raise ParserBrokenError(
                f"date calibration inconsistent: display_offset_hours={dict(tz_counts)} "
                f"({tz_agree}/{len(tz_offsets)} agree)"
            )
    else:
        best_offset = _fallback_display_offset_hours(default_tz, now_utc=now_utc)

    logger.info(
        "date calibration: tx_shift=%+dd, display offset=%s from %d rows",
        best_tx_shift,
        _format_offset_hours(best_offset),
        len(tx_shifts),
    )
    return DateCalibration(
        tx_shift_days=best_tx_shift,
        display_offset_hours=best_offset,
        overlap_count=len(tx_shifts),
        source="calibrated",
    )


def extract_trade_data_from_html(
    html: str,
    reference_date: Optional[date] = None,
    calibration: Optional[DateCalibration] = None,
    now_utc: Optional[datetime] = None,
    allow_flight_fallback: bool = True,
) -> List[Dict[str, Any]]:
    """Extract trade data from HTML table (primary) or Next.js flight scripts (fallback)."""
    soup = BeautifulSoup(html, 'html.parser')

    # Never parse table dates uncalibrated: the table renders in the browser's time
    # zone, so raw dates are off by a day. Callers without a run-level calibration
    # (e.g. seed_capitol_trades.py) calibrate from this page, or fall back with a warning.
    if calibration is None and has_trade_rows(html):
        calibration = calibrate_table_dates(html, now_utc=now_utc)

    if calibration is not None:
        ref_date = reference_date or calibration.local_reference_date(now_utc=now_utc)
        tx_shift = calibration.tx_shift_days
    else:
        ref_date = reference_date
        tx_shift = 0

    # Primary source: rendered HTML trade table (contains the actual paginated page rows;
    # the Next.js flight payload only carries a repeating 12-trade "latest" widget).
    table_trades = extract_trades_from_table(
        soup, reference_date=ref_date, tx_shift_days=tx_shift
    )
    if table_trades:
        return table_trades

    if not allow_flight_fallback:
        return []

    # Fallback (page 1 / unit tests only): Next.js __next_f.push flight payload
    flight_trades = _extract_trades_from_flight(soup)
    if flight_trades:
        logger.info(
            f"Successfully extracted {len(flight_trades)} unique trades from flight fallback"
        )
    else:
        logger.warning("No HTML trade table or Next.js data scripts found")
    return flight_trades


_DEFAULT_EXTRACT_TRADE_DATA = extract_trade_data_from_html


def extract_trades_from_table(
    soup: BeautifulSoup,
    reference_date: Optional[date] = None,
    tx_shift_days: int = 0,
) -> List[Dict[str, Any]]:
    """Primary extractor: parse trade rows from capitoltrades' rendered HTML table."""
    trades: List[Dict[str, Any]] = []
    seen_ids = set()

    # Find all trade links (each row has a link like /trades/20003805007)
    trade_links = soup.find_all('a', href=lambda h: h and '/trades/' in h)
    if not trade_links:
        return trades

    for link in trade_links:
        try:
            href = link.get('href', '')
            tx_id_match = re.search(r'/trades/(\d+)', href)
            if not tx_id_match:
                continue
            tx_id = int(tx_id_match.group(1))
            if tx_id in seen_ids:
                continue

            row = link.find_parent('tr')
            if not row:
                continue
            tds = row.find_all('td')
            if len(tds) < 8:
                continue

            trade: Dict[str, Any] = {
                '_txId': tx_id,
                'politician': {},
                'issuer': {},
            }

            # Col 0: Politician (name, bioguide_id, party, chamber, state)
            pol_cell = tds[0]
            politician_link = pol_cell.find('a', href=lambda h: h and '/politicians/' in h)
            if politician_link:
                pol_href = politician_link.get('href', '')
                bio_match = re.search(r'/politicians/([A-Za-z0-9]+)', pol_href)
                if bio_match:
                    bioguide = bio_match.group(1).upper()
                    trade['_politicianId'] = bioguide
                    trade['politician']['_politicianId'] = bioguide

                pol_name = politician_link.get_text(" ", strip=True)
                parts = pol_name.split()
                if parts:
                    trade['politician']['firstName'] = parts[0]
                    trade['politician']['lastName'] = ' '.join(parts[1:])

            party_el = pol_cell.find('span', class_=lambda c: c and 'party' in c)
            chamber_el = pol_cell.find('span', class_=lambda c: c and 'chamber' in c)
            state_el = pol_cell.find('span', class_=lambda c: c and 'us-state' in c)

            pol_cell_text = pol_cell.get_text(separator=' ', strip=True)
            party_val = party_el.get_text(strip=True) if party_el else extract_party_from_text(pol_cell_text)
            if party_val:
                trade['politician']['party'] = party_val

            chamber_val = chamber_el.get_text(strip=True) if chamber_el else None
            if not chamber_val:
                cm = re.search(r'\b(House|Senate)\b', pol_cell_text, re.IGNORECASE)
                chamber_val = cm.group(1) if cm else None
            if chamber_val:
                trade['politician']['chamber'] = chamber_val.title()
                trade['chamber'] = chamber_val.lower()

            state_val = state_el.get_text(strip=True) if state_el else extract_state_from_text(pol_cell_text)
            if state_val:
                trade['politician']['_stateId'] = state_val.upper()[:2]

            # Col 1: Traded Issuer (issuerName + issuerTicker)
            issuer_cell = tds[1]
            issuer_link = issuer_cell.find('a', href=lambda h: h and '/issuers/' in h)
            if issuer_link:
                trade['issuer']['issuerName'] = issuer_link.get_text(" ", strip=True)
            ticker_el = issuer_cell.find('span', class_=lambda c: c and 'issuer-ticker' in c)
            if ticker_el:
                raw_ticker = ticker_el.get_text(strip=True)
                if raw_ticker and raw_ticker.upper() not in {'N/A', '--'}:
                    trade['issuer']['issuerTicker'] = raw_ticker
            elif issuer_link:
                issuer_text = issuer_cell.get_text(" ", strip=True)
                ticker_match = re.search(r'\b([A-Z]{1,5}:[A-Z]{2})\b', issuer_text)
                if ticker_match:
                    trade['issuer']['issuerTicker'] = ticker_match.group(1)

            # Col 2: Published (disclosure_date in browser-local US time)
            raw_pub_text = tds[2].get_text(" | ", strip=True)
            trade['_rawPubCell'] = raw_pub_text
            pub_iso = parse_table_date(raw_pub_text, reference_date=reference_date)
            if pub_iso:
                trade['pubDate'] = pub_iso

            # Col 3: Traded (transaction_date = table traded date + tx_shift_days)
            tx_iso = parse_table_date(tds[3].get_text(" | ", strip=True), reference_date=reference_date)
            if tx_iso:
                if tx_shift_days:
                    shifted = datetime.strptime(tx_iso, "%Y-%m-%d").date() + timedelta(days=tx_shift_days)
                    tx_iso = shifted.isoformat()
                trade['txDate'] = tx_iso

            # Col 5: Owner
            owner_text = tds[5].get_text(" ", strip=True)
            if owner_text:
                trade['owner'] = owner_text

            # Col 6: Type (buy / sell / exchange / receive)
            type_text = tds[6].get_text(" ", strip=True)
            if type_text:
                trade['txType'] = type_text

            # Col 7: Size (amount range)
            size_text = _parse_table_size(tds[7].get_text(" ", strip=True))
            if size_text:
                trade['value'] = size_text

            # Col 8: Price (optional)
            if len(tds) > 8:
                price_val = _parse_table_price(tds[8].get_text(" ", strip=True))
                if price_val is not None:
                    trade['price'] = price_val

            seen_ids.add(tx_id)
            trades.append(trade)
        except Exception as e:
            logger.debug(f"Error parsing table row: {e}")
            continue

    logger.info(f"Successfully extracted {len(trades)} unique trades from HTML table")
    return trades


def clean_ticker(issuer_data: Optional[Dict[str, Any]]) -> Optional[str]:
    """Extracts ticker from 'NVDA:US' format or uses the ticker field directly"""
    if not isinstance(issuer_data, dict) or not issuer_data:
        return None
    
    # Check for issuerTicker (newer format)
    raw = issuer_data.get('issuerTicker') or issuer_data.get('ticker')
    if not raw:
        return None
    
    # Handle "NVDA:US" format
    if ':' in str(raw):
        ticker = str(raw).split(':')[0].strip().upper()
    else:
        ticker = str(raw).strip().upper()
    
    # Skip invalid tickers
    if not ticker or ticker == '--' or ticker == 'N/A':
        return None
    
    # Validation: Must be 1-5 alphabetic chars (US stocks)
    if not re.match(r'^[A-Z]{1,5}$', ticker):
        return None
        
    return ticker


def normalize_chamber(chamber: Optional[str]) -> Optional[str]:
    """Normalize 'house'/'senate' to 'House'/'Senate'"""
    if not chamber:
        return None
    
    chamber_lower = str(chamber).lower().strip()
    if chamber_lower == 'house':
        return 'House'
    elif chamber_lower == 'senate':
        return 'Senate'
    else:
        if 'house' in chamber_lower:
            return 'House'
        elif 'senate' in chamber_lower:
            return 'Senate'
        return None


def normalize_transaction_type(tx_type: Optional[str]) -> Optional[str]:
    """Normalize transaction types to Purchase/Sale/Exchange/Received"""
    if not tx_type:
        return None
    from web_dashboard.utils.congress_trade_normalize import normalize_trade_type
    return normalize_trade_type(tx_type)


def extract_party_from_text(text: Optional[str]) -> Optional[str]:
    """Extract party from text like 'Richard Blumenthal Democrat Senate CT' or 'Jefferson Shreve Republican House IN'.
    
    Returns normalized party name: 'Democrat', 'Republican', or 'Independent', or None if not found.
    """
    if not text:
        return None
    
    text_lower = str(text).lower().strip()
    
    # Check for party names (check in order of specificity)
    if 'democrat' in text_lower or 'democratic' in text_lower:
        return 'Democrat'
    elif 'republican' in text_lower:
        return 'Republican'
    elif 'independent' in text_lower:
        return 'Independent'
    
    # Check for party codes in parentheses or as standalone: (D), (R), (I), D, R, I
    party_code_match = re.search(r'\(([DIR])\)|^([DIR])$|\b([DIR])\b', text_lower)
    if party_code_match:
        code = party_code_match.group(1) or party_code_match.group(2) or party_code_match.group(3)
        if code == 'd':
            return 'Democrat'
        elif code == 'r':
            return 'Republican'
        elif code == 'i':
            return 'Independent'
    
    return None


def extract_state_from_text(text: Optional[str]) -> Optional[str]:
    """Extract 2-letter state code from text like 'Richard Blumenthal Democrat Senate CT'.
    
    Returns uppercase 2-letter state code (e.g., 'CT', 'CA', 'NY') or None if not found.
    """
    if not text:
        return None
    
    # Look for 2-letter uppercase state codes (common US state abbreviations)
    # Pattern: word boundary, 2 uppercase letters, word boundary or end of string
    state_match = re.search(r'\b([A-Z]{2})\b(?:\s|$)', str(text))
    if state_match:
        state_code = state_match.group(1).upper()
        # Validate it's a valid US state code (basic check - 2 letters)
        if len(state_code) == 2 and state_code.isalpha():
            return state_code
    
    return None


def extract_owner_from_text(text: Optional[str]) -> Optional[str]:
    """Extract owner from text like '... Spouse sell ...' or '... Joint buy ...'.
    
    Returns normalized owner name: 'Self', 'Spouse', 'Joint', 'Child', 'Undisclosed', or None if not found.
    """
    if not text:
        return None
    
    text_lower = str(text).lower().strip()
    
    # Check for owner types (order matters - check more specific first)
    if 'spouse' in text_lower:
        return 'Spouse'
    elif 'joint' in text_lower:
        return 'Joint'
    elif 'child' in text_lower or 'dependent' in text_lower:
        return 'Child'  # Note: schema uses 'Child' but source might say 'Dependent'
    elif 'undisclosed' in text_lower or 'not-disclosed' in text_lower or 'not disclosed' in text_lower:
        return 'Undisclosed'
    elif 'self' in text_lower:
        return 'Self'
    
    return None


def normalize_politician_name(name: str) -> str:
    """
    Normalize politician name to match official records better.
    Handles nicknames (Rafael -> Ted, Ladda -> Tammy).

    Keep Jr/Sr/II/III/IV suffixes — stripping them breaks lookups like Thomas Kean Jr.
    """
    if not name:
        return name

    name = re.sub(r"\s+", " ", str(name).strip())
        
    # Specific known override map (Safer than broad nickname mapping)
    full_name_overrides = {
        'rafael cruz': 'Ted Cruz',
        'ladda duckworth': 'Tammy Duckworth',
        'james banks': 'Jim Banks',
        'thomas cole': 'Tom Cole',
        'edward case': 'Ed Case',
        'suzanne lee': 'Susie Lee',
        'william hagerty': 'Bill Hagerty',
        'richard larsen': 'Rick Larsen',
        'stephen cohen': 'Steve Cohen',
        'richard scott': 'Rick Scott',
        'gregory landsman': 'Greg Landsman',
        'gregory stanton': 'Greg Stanton',
        'dan sullivan': 'Daniel Sullivan', # Correction: DB has Daniel Sullivan? No, wait.
                                          # Let's check matching report.
                                          # Report said: Daniel Sullivan -> Dan Sullivan.
                                          # So DB has Dan Sullivan. So Input "Daniel Sullivan" -> Target "Dan Sullivan".
                                          # Wait, report said:
                                          # TMP ("Daniel Sullivan") -> Real ("Dan Sullivan")
                                          # So we need "Daniel Sullivan" to map to "Dan Sullivan"
        'daniel sullivan': 'Dan Sullivan',
        'jacklyn rosen': 'Jacky Rosen',
        'james justice ii': 'James C. Justice',
        'robert aderholt': 'Robert B. Aderholt',
        'susan lofgren': 'Zoe Lofgren',
        
        # Additional mappings verified in Phase 2
        'jamin raskin': 'Jamie Raskin',
        'stephen cohen': 'Steve Cohen',
        'chuck fleischmann': 'Charles J. "Chuck" Fleischmann',
        'bob latta': 'Robert E. Latta',
        'peter sessions': 'Pete Sessions',
        'george kelly': 'Mike Kelly',
        'john williams': 'Roger Williams', 
        'james scott': 'Austin Scott',
        'william steube': 'W. Gregory Steube',
        'rebecca sherrill': 'Mikie Sherrill',
        'james hill': 'French Hill',
        'john ricketts': 'Pete Ricketts',
        'thomas carper': 'Tom Carper',
        'douglas lamborn': 'Doug Lamborn',
        'jeffrey duncan': 'Jeff Duncan',
        'james vance': 'J. D. Vance',
        'mark green': 'Mark E. Green',
        'john knott': 'Ted Budd',
        'ronald wyden': 'Ron Wyden',
        'marco rubio': 'Marco A. Rubio',
        'michael burgess': 'Michael C. Burgess',
        'david trone': 'David J. Trone',
        'earl blumenauer': 'Earl Blumenauer',
        'kathy manning': 'Kathy E. Manning',
        'michael garcia': 'Mike Garcia',
        'valerie hoyle': 'Valerie P. Hoyle',
        'john delaney': 'John K. Delaney',
        'garret graves': 'Garret N. Graves',
        'william keating': 'William R. Keating',
        'thomas suozzi': 'Tom Suozzi',
        'rick allen': 'Rick W. Allen',
        'neal dunn': 'Neal P. Dunn'
    }
    
    lower_name = name.lower().strip()
    if lower_name in full_name_overrides:
        return full_name_overrides[lower_name]
        
    return name

# Map of Name -> Metadata for known historical/missing politicians
# These are people who are not in legislators-current.yaml (retired/resigned)
# but appear in trade data. We explicitly map them to their correct Bioguide ID
# to avoid creating "TMP" records.
KNOWN_HISTORICAL_MAP = {
    'earl blumenauer': {'bioguide': 'B001227', 'party': 'Democrat', 'state': 'OR', 'chamber': 'House'},
    'marco rubio': {'bioguide': 'R000595', 'party': 'Republican', 'state': 'FL', 'chamber': 'Senate'},
    'mark green': {'bioguide': 'G000590', 'party': 'Republican', 'state': 'TN', 'chamber': 'House'},
    'mark e. green': {'bioguide': 'G000590', 'party': 'Republican', 'state': 'TN', 'chamber': 'House'},
    'michael burgess': {'bioguide': 'B001248', 'party': 'Republican', 'state': 'TX', 'chamber': 'House'},
    'thomas carper': {'bioguide': 'C000174', 'party': 'Democrat', 'state': 'DE', 'chamber': 'Senate'},
    'tom carper': {'bioguide': 'C000174', 'party': 'Democrat', 'state': 'DE', 'chamber': 'Senate'},
    'kathy manning': {'bioguide': 'M001222', 'party': 'Democrat', 'state': 'NC', 'chamber': 'House'},
    'gilbert cisneros': {'bioguide': 'C001124', 'party': 'Democrat', 'state': 'CA', 'chamber': 'House'},
    'valerie hoyle': {'bioguide': 'H001091', 'party': 'Democrat', 'state': 'OR', 'chamber': 'House'},
    'douglas lamborn': {'bioguide': 'L000564', 'party': 'Republican', 'state': 'CO', 'chamber': 'House'},
    'doug lamborn': {'bioguide': 'L000564', 'party': 'Republican', 'state': 'CO', 'chamber': 'House'},
    'david trone': {'bioguide': 'T000486', 'party': 'Democrat', 'state': 'MD', 'chamber': 'House'},
    'mike garcia': {'bioguide': 'G000593', 'party': 'Republican', 'state': 'CA', 'chamber': 'House'},
    'michael garcia': {'bioguide': 'G000593', 'party': 'Republican', 'state': 'CA', 'chamber': 'House'},
    'terri sewell': {'bioguide': 'S001185', 'party': 'Democrat', 'state': 'AL', 'chamber': 'House'},
    'terrycina sewell': {'bioguide': 'S001185', 'party': 'Democrat', 'state': 'AL', 'chamber': 'House'},
    'garret graves': {'bioguide': 'G000577', 'party': 'Republican', 'state': 'LA', 'chamber': 'House'},
    'peter stauber': {'bioguide': 'S001212', 'party': 'Republican', 'state': 'MN', 'chamber': 'House'},
    'jd vance': {'bioguide': 'V000137', 'party': 'Republican', 'state': 'OH', 'chamber': 'Senate'},
    'j. d. vance': {'bioguide': 'V000137', 'party': 'Republican', 'state': 'OH', 'chamber': 'Senate'},
    'james vance': {'bioguide': 'V000137', 'party': 'Republican', 'state': 'OH', 'chamber': 'Senate'},
    'bob latta': {'bioguide': 'L000566', 'party': 'Republican', 'state': 'OH', 'chamber': 'House'},
    'robert e. latta': {'bioguide': 'L000566', 'party': 'Republican', 'state': 'OH', 'chamber': 'House'},
    'john delaney': {'bioguide': 'D000620', 'party': 'Democrat', 'state': 'MD', 'chamber': 'House'},
    'mark warner': {'bioguide': 'W000805', 'party': 'Democrat', 'state': 'VA', 'chamber': 'Senate'}, # Just to be safe
    'tammy duckworth': {'bioguide': 'D000622', 'party': 'Democrat', 'state': 'IL', 'chamber': 'Senate'}
}


def map_trade_to_schema(trade_data: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Map scraped trade data to congress_trades schema"""
    try:
        # Extract politician info
        politician = trade_data.get('politician')
        if not isinstance(politician, dict) or not politician:
            # Fallback: Treat trade_data as politician object (sometimes keys are at top level)
            politician = trade_data
            logger.debug(f"Politician object empty or unresolved, falling back to top-level trade data. Keys: {list(trade_data.keys())}")
        
        # Build politician name
        first_name = str(politician.get('firstName') or '').strip()
        last_name = str(politician.get('lastName') or '').strip()
        if not first_name and not last_name:
            return None
        
        politician_name = f"{first_name} {last_name}".strip()
        if not politician_name:
            return None
            
        # Normalize name (handle nicknames/aliases)
        politician_name = normalize_politician_name(politician_name)

        # Preserve bioguide ID from payload if present (e.g. "_politicianId": "J000309")
        bioguide_id = politician.get('_politicianId') or trade_data.get('_politicianId')
        if bioguide_id:
            bioguide_id = str(bioguide_id).strip().upper() or None
        
        # Get chamber
        chamber = normalize_chamber(politician.get('chamber') or trade_data.get('chamber'))
        if not chamber:
            # Try to infer from party info or default
            chamber = 'House'  # Default, will be updated if better info available
        
        # Extract party affiliation - try multiple sources
        party = None
        
        # 1. Try JSON fields in politician object (primary method)
        party = (politician.get('party') or 
                politician.get('partyAffiliation') or 
                politician.get('politicalParty') or
                politician.get('partyName') or
                politician.get('partyCode') or
                politician.get('partyLabel'))
        
        # 2. Try top-level fields in trade_data
        if not party:
            party = (trade_data.get('party') or
                    trade_data.get('partyAffiliation') or
                    trade_data.get('politicalParty'))
        
        # 3. Try extracting from chamber/office field (may contain "(D-CA)" pattern)
        if not party:
            chamber_text = politician.get('chamber') or politician.get('office') or trade_data.get('chamber') or trade_data.get('office')
            if chamber_text:
                # Look for patterns like "(D-CA)", "(R-TX)", "(I-VT)"
                party_code_match = re.search(r'\(([DIR])-', str(chamber_text), re.IGNORECASE)
                if party_code_match:
                    code = party_code_match.group(1).upper()
                    if code == 'D':
                        party = 'Democrat'
                    elif code == 'R':
                        party = 'Republican'
                    elif code == 'I':
                        party = 'Independent'
        
        # 4. Normalize party value if found in JSON
        if party:
            party = str(party).strip()
            # Normalize to standard values
            party_lower = party.lower()
            if 'republican' in party_lower or party_lower == 'r':
                party = 'Republican'
            elif 'democrat' in party_lower or party_lower == 'd':
                party = 'Democrat'
            elif 'independent' in party_lower or party_lower == 'i':
                party = 'Independent'
            elif party_lower in ('other', 'none', 'n/a', 'na', 'unknown', 'unaffiliated'):
                # Map "other" and similar values to Independent (e.g., Angus King)
                party = 'Independent'
            else:
                party = None  # Don't store if not standard value
        
        # 5. Fallback: Try extracting from text fields (politician name, chamber, state combined)
        if not party:
            # Try extracting from politician name field (may contain full info)
            politician_name_text = politician.get('name') or politician.get('fullName') or politician_name
            if politician_name_text:
                party = extract_party_from_text(politician_name_text)
            
            # Try extracting from chamber field (may contain "Democrat House" or "Republican Senate")
            if not party:
                chamber_text = politician.get('chamber') or trade_data.get('chamber')
                if chamber_text:
                    party = extract_party_from_text(str(chamber_text))
            
            # Try extracting from combined text (name + chamber + state)
            # Note: state may not be extracted yet, so we'll get it from politician object
            if not party:
                # Build combined text from available fields
                combined_text_parts = []
                if politician_name:
                    combined_text_parts.append(politician_name)
                if chamber:
                    combined_text_parts.append(chamber)
                # Get state from politician object (before it's extracted below)
                state_from_obj = politician.get('state') or politician.get('stateCode') or politician.get('stateAbbreviation')
                if state_from_obj:
                    combined_text_parts.append(str(state_from_obj).strip().upper()[:2])
                
                # Also check if there's a display field that might have the full string
                display_text = (politician.get('displayName') or 
                               politician.get('display') or
                               trade_data.get('politicianDisplay'))
                if display_text:
                    combined_text_parts.insert(0, str(display_text))
                
                if combined_text_parts:
                    combined_text = ' '.join(combined_text_parts)
                    party = extract_party_from_text(combined_text)
        
        # Extract state code
        state = (politician.get('_stateId') or              # ← FIX 1: Add _stateId (actual field name from source)
                 politician.get('state') or 
                 politician.get('stateCode') or 
                 politician.get('stateAbbreviation'))
        if state:
            state = str(state).strip().upper()[:2]  # Ensure 2-letter uppercase code
            # Validate it looks like a state code (2 letters)
            if not state or len(state) != 2 or not state.isalpha():
                state = None
        
        # Try extracting state from text fields if not found in JSON
        if not state:
            # Try from politician name/display fields (may contain "Name Party Chamber State")
            politician_name_text = politician.get('name') or politician.get('fullName') or politician_name
            if politician_name_text:
                state = extract_state_from_text(politician_name_text)
            
            # Try from chamber/display fields
            if not state:
                display_text = (politician.get('displayName') or 
                               politician.get('display') or
                               trade_data.get('politicianDisplay'))
                if display_text:
                    state = extract_state_from_text(str(display_text))
            
            # Try from combined text (name + chamber + state)
            if not state:
                combined_text_parts = []
                if politician_name:
                    combined_text_parts.append(politician_name)
                if chamber:
                    combined_text_parts.append(chamber)
                if combined_text_parts:
                    combined_text = ' '.join(combined_text_parts)
                    state = extract_state_from_text(combined_text)
        
        # If state not in scraped data, try to look it up from politicians table
        # (populated by seed_committees.py which has state from YAML data)
        if not state:
            # Ensure cache is pre-loaded (one-time bulk query)
            preload_politician_states()
            
            # Check cache
            if politician_name in _POLITICIAN_STATE_CACHE:
                state = _POLITICIAN_STATE_CACHE[politician_name]
                logger.debug(f"Found state '{state}' for {politician_name} in cache")
            else:
                # Cache miss - politician not in database
                try:
                    _POLITICIAN_STATE_CACHE[politician_name] = None  # Cache negative result
                    state = None
                except Exception as e:
                    logger.debug(f"Could not lookup state for {politician_name}: {e}")
                    state = None
        
        if not state:
            # logger.debug(f"STATE MISSING for {politician_name}. Politician keys: {list(politician.keys())}")
            if '_stateId' in politician:
                # logger.debug(f"   _stateId value: {politician.get('_stateId')}")
                pass # suppress debug

        # FIX 2: Also check top level for _stateId (sometimes not nested)
        if not state:
            state = trade_data.get('_stateId') or trade_data.get('state')
            if state:
                state = str(state).strip().upper()[:2]
                # Validate it looks like a state code (2 letters)
                if not state or len(state) != 2 or not state.isalpha():
                    state = None
        
        # Extract issuer/ticker
        issuer = trade_data.get('issuer')
        if not isinstance(issuer, dict):
            issuer = {}
        ticker = clean_ticker(issuer)
        if not ticker:
            return None
        
        # Parse dates
        tx_date_str = trade_data.get('txDate')
        pub_date_str = trade_data.get('pubDate')
        
        if not tx_date_str:
            return None
        
        # Parse transaction date (can be "2025-12-01" or ISO format)
        try:
            if 'T' in tx_date_str:
                tx_date = datetime.fromisoformat(tx_date_str.replace('Z', '+00:00')).date()
            else:
                tx_date = datetime.strptime(tx_date_str[:10], "%Y-%m-%d").date()
        except (ValueError, TypeError):
            return None
        
        # Parse disclosure date
        if pub_date_str:
            try:
                if 'T' in pub_date_str:
                    disclosure_date = datetime.fromisoformat(pub_date_str.replace('Z', '+00:00')).date()
                else:
                    disclosure_date = datetime.strptime(pub_date_str[:10], "%Y-%m-%d").date()
            except (ValueError, TypeError):
                disclosure_date = tx_date
        else:
            disclosure_date = tx_date
        
        # Get transaction type
        tx_type = normalize_transaction_type(trade_data.get('txType'))
        if not tx_type:
            return None
        
        # Get amount/value
        value = trade_data.get('value') or trade_data.get('txSize') or ''
        if value:
            # Convert numeric value to range string if needed
            if isinstance(value, (int, float)):
                if value < 1000:
                    amount = f"$1 - $1,000"
                elif value < 15000:
                    amount = f"$1,001 - $15,000"
                elif value < 50000:
                    amount = f"$15,001 - $50,000"
                elif value < 100000:
                    amount = f"$50,001 - $100,000"
                elif value < 250000:
                    amount = f"$100,001 - $250,000"
                elif value < 500000:
                    amount = f"$250,001 - $500,000"
                elif value < 1000000:
                    amount = f"$500,001 - $1,000,000"
                else:
                    amount = f"Over $1,000,000"
            else:
                amount = str(value).strip()
        else:
            amount = ''
        
        # Extract company name (cleaned)
        issuer_name = str(issuer.get('issuerName') or '').strip()
        # Clean company name
        if issuer_name:
            issuer_name = re.sub(r'\s*\([A-Z]+\)\s*', '', issuer_name).strip()
            # Remove "N/A" or "Unknown"
            if issuer_name.upper() in ['N/A', 'UNKNOWN', '']:
                issuer_name = None
        else:
            issuer_name = None
        
        # Extract price
        price = trade_data.get('price')
        if price is not None:
            try:
                price = float(price)
            except (ValueError, TypeError):
                price = None
        
        # Asset type defaults to Stock
        asset_type = 'Stock'
        
        # Extract tooltip/description for notes
        # Source may have various description fields
        tooltip = None
        for field in ['tooltip', 'description', 'txDescription', 'comment']:
            if field in trade_data and trade_data[field]:
                tooltip = str(trade_data[field]).strip()
                if tooltip:
                    break
        
        # Build notes from available context
        if tooltip:
            notes = tooltip
        else:
            notes = f"Imported from public records (scraped)"
        
        # Extract owner (Self, Spouse, Dependent, Joint, Undisclosed)
        from web_dashboard.utils.congress_trade_normalize import (
            normalize_amount,
            normalize_owner,
        )

        owner = trade_data.get('owner') or trade_data.get('assetOwner') or trade_data.get('ownerType')
        if owner:
            owner = str(owner).strip()
        else:
            owner = None
        
        # Try extracting owner from text fields if not found in JSON
        if not owner:
            # Check if there's a display/description field that might contain owner info
            display_text = (trade_data.get('display') or 
                           trade_data.get('description') or
                           trade_data.get('tooltip') or
                           trade_data.get('txDescription'))
            if display_text:
                owner = extract_owner_from_text(str(display_text))
            
            # Try from notes/tooltip fields
            if not owner:
                tooltip = trade_data.get('tooltip') or trade_data.get('comment')
                if tooltip:
                    owner = extract_owner_from_text(str(tooltip))

        owner = normalize_owner(owner)
        amount = normalize_amount(amount)
        
        # Extract representative (may differ from politician for spousal trades)
        representative = trade_data.get('representative') or trade_data.get('repName') or trade_data.get('representativeName')
        if representative:
            representative = str(representative).strip()
        else:
            representative = None
        
        # Try extracting representative from text fields if not found in JSON
        # Note: Representative might not always be visible in main table view
        if not representative:
            # Check display/description fields
            display_text = (trade_data.get('display') or 
                           trade_data.get('description') or
                           trade_data.get('tooltip'))
            if display_text:
                # Representative name might be in format like "John Smith (Spouse of Jane Smith)"
                # or "Representative: John Smith"
                rep_match = re.search(r'(?:representative|rep)[:\s]+([A-Z][a-z]+(?:\s+[A-Z][a-z]+)+)', 
                                     str(display_text), re.IGNORECASE)
                if rep_match:
                    representative = rep_match.group(1).strip()
                # Also check for pattern like "(Spouse of ...)" or "Spouse: ..."
                spouse_match = re.search(r'(?:spouse\s+of|spouse:)\s+([A-Z][a-z]+(?:\s+[A-Z][a-z]+)+)', 
                                        str(display_text), re.IGNORECASE)
                if spouse_match:
                    representative = spouse_match.group(1).strip()
        
        # Build record for congress_trades table
        return {
            'ticker': ticker,
            'company_name': issuer_name,  # Added for securities table upsert
            'politician': politician_name,
            'bioguide_id': bioguide_id,  # Popped before DB upsert; used for exact lookup
            'chamber': chamber,
            'party': party,
            'state': state,
            'owner': owner,
            'transaction_date': tx_date.isoformat(),
            'disclosure_date': disclosure_date.isoformat(),
            'type': tx_type,
            'amount': amount,
            'price': price,
            'asset_type': asset_type,
            'conflict_score': None,
            'notes': notes
        }
    
    except Exception as e:
        logger.debug(f"Error mapping trade data: {e}, data: {trade_data}")
        return None


# A page with no Next.js data is not "end of data": it is a 429 / Cloudflare / error
# shell (2026-11-03: a ~7KB "Too Many Requests" page ended a backfill as "success").
# Retry it after these waits, then give up loudly.
BLOCKED_PAGE_BACKOFF_S = (60, 180, 600)
# Late filers can make a whole page old (page 27 on 2026-11-03 was all 2024 trades), so
# one old page is not proof we've gone back far enough.
CUTOFF_STOP_CONSECUTIVE_PAGES = 3
# Hard stop when months_back is set: stop after N consecutive pages with zero in-window trades.
NO_IN_WINDOW_STOP_CONSECUTIVE_PAGES = 25
# Sub-page size used to recover a top-level page that capitoltrades served without its table.
SUBPAGE_RECOVERY_SIZE = 25
# capitoltrades renders the trade table client-side ("Loading trades..."). Without a
# wait, FlareSolverr returned the page before the table about half the time
# (0/6 pages vs 6/6 with a 5 s wait, probed 2026-12-17).
FLARESOLVERR_WAIT_SECONDS = float(os.getenv("CONGRESS_FLARESOLVERR_WAIT_SECONDS", "5"))
# Stop loudly if N consecutive top-level pages arrive without a trade table.
TABLELESS_STOP_CONSECUTIVE_PAGES = 3


class ParserBrokenError(RuntimeError):
    """Raised when a page yields >=5 trades and >50% fail to map."""


def is_non_equity_trade(trade_data: Dict[str, Any]) -> bool:
    """True when a parsed trade row has an issuer dict but no resolvable US equity ticker
    (e.g. US Treasury bills/notes, municipal bonds, N/A ticker)."""
    if not isinstance(trade_data, dict):
        return False
    issuer = trade_data.get('issuer')
    if not isinstance(issuer, dict) or not issuer:
        return False
    if not (issuer.get('issuerName') or issuer.get('issuerTicker') or issuer.get('ticker')):
        return False
    return clean_ticker(issuer) is None


def is_tableless_page(html: Optional[str]) -> bool:
    """True when ``html`` is a rendered HTML page that contains no ``/trades/`` table rows."""
    if not html:
        return False
    lower = html.lower()
    return ("<html" in lower or "<body" in lower) and not has_trade_rows(html)


def subpage_range_for_page(
    page: int,
    page_size: int,
    sub_size: int = SUBPAGE_RECOVERY_SIZE,
) -> List[int]:
    """Return the 1-based ``sub_size`` page numbers covering top-level ``page`` of ``page_size``."""
    start_sub = ((page - 1) * page_size) // sub_size + 1
    end_sub = max(start_sub, (page * page_size) // sub_size)
    return list(range(start_sub, end_sub + 1))


def _extract_page_trades(
    html: str,
    calibration: Optional[DateCalibration],
    allow_flight_fallback: bool,
) -> List[Dict[str, Any]]:
    """Invoke ``extract_trade_data_from_html`` while staying compatible with test monkeypatches."""
    if extract_trade_data_from_html is _DEFAULT_EXTRACT_TRADE_DATA:
        return extract_trade_data_from_html(
            html,
            calibration=calibration,
            allow_flight_fallback=allow_flight_fallback,
        )
    if calibration is not None:
        return extract_trade_data_from_html(html, calibration=calibration)
    return extract_trade_data_from_html(html)


def check_page_mapping_health(page: int, extracted_count: int, unmapped_count: int) -> None:
    """Fail loudly when a page's trades overwhelmingly fail to map."""
    if extracted_count >= 5 and unmapped_count * 2 > extracted_count:
        raise ParserBrokenError(
            f"parser broken: page {page}, {unmapped_count} of {extracted_count} trades unmappable"
        )


def check_page_pagination_health(page: int, trades: List[Dict[str, Any]], seen_tx_ids: set) -> None:
    """Fail loudly when every trade ID on a page was already seen earlier in this run."""
    page_tx_ids = [t.get('_txId') for t in trades if t.get('_txId') is not None]
    if not page_tx_ids:
        return
    if seen_tx_ids and all(tid in seen_tx_ids for tid in page_tx_ids):
        raise ParserBrokenError(f"pagination broken: page {page} repeats earlier trades")
    seen_tx_ids.update(page_tx_ids)


def page_has_next_data(html: Optional[str]) -> bool:
    """True when the HTML carries either the trade table or the Next.js payload."""
    return bool(html) and ("__next_f.push" in html or has_trade_rows(html))


def parse_iso_date(value: Any) -> Optional[date]:
    """Parse a date or ``YYYY-MM-DD`` string. Anything else is None."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value).strip()
    if not text:
        return None
    try:
        return datetime.strptime(text[:10], "%Y-%m-%d").date()
    except ValueError:
        return None


def disclosure_window_bounds(
    *,
    disclosure_from: Optional[date] = None,
    disclosure_to: Optional[date] = None,
    disclosure_days_back: Optional[int] = None,
    today: Optional[date] = None,
) -> tuple[Optional[date], Optional[date]]:
    """Inclusive disclosure-date window. ``days_back`` fills the start when omitted."""
    start = disclosure_from
    if start is None and disclosure_days_back is not None:
        start = (today or datetime.now().date()) - timedelta(days=int(disclosure_days_back))
    if start is not None and disclosure_to is not None and start > disclosure_to:
        raise ValueError(f"disclosure window start {start} is after end {disclosure_to}")
    return start, disclosure_to


def in_disclosure_window(
    disclosure: Optional[date],
    start: Optional[date],
    end: Optional[date],
) -> bool:
    """True when ``disclosure`` is inside the inclusive window.

    A missing date is outside. ``None`` start or end is unbounded on that side.
    """
    if disclosure is None:
        return False
    if start is not None and disclosure < start:
        return False
    if end is not None and disclosure > end:
        return False
    return True


def resolve_dry_run(*, dry_run_flag: bool, apply_flag: bool, window_requested: bool) -> bool:
    """Disclosure-window runs dry-run unless ``--apply`` is passed.

    ``--months-back`` without a disclosure window still writes, matching the
    historical seeder. ``--dry-run`` forces a no-write run either way.
    """
    if apply_flag and dry_run_flag:
        raise ValueError("pass only one of --apply and --dry-run")
    if dry_run_flag:
        return True
    if apply_flag:
        return False
    if window_requested:
        return True
    return False


def reached_cutoff(newest_on_page: Any, cutoff_date: Optional[datetime]) -> bool:
    """True when every trade on the page is older than the cutoff (see the page loop)."""
    if cutoff_date is None or newest_on_page is None:
        return False
    return newest_on_page < cutoff_date.date()


def seed_congress_trades(
    months_back: Optional[int] = None,
    page_size: int = 100,
    max_pages: Optional[int] = None,
    start_page: int = 1,
    skip_recent: bool = False,
    disclosure_from: Optional[date] = None,
    disclosure_to: Optional[date] = None,
    disclosure_days_back: Optional[int] = None,
    dry_run: bool = False,
) -> Optional[bool]:
    """Main seeder function - scrapes historical data from source"""
    print("=" * 70)
    print("CONGRESS TRADES HISTORY SEEDER")
    print("=" * 70)
    print()
    
    fetch_client = get_web_fetch_client()
    flaresolverr_available = fetch_client.check_health()
    if flaresolverr_available:
        print(f"✅ FlareSolverr available at {fetch_client.flaresolverr_url}")
    else:
        print(f"⚠️  FlareSolverr not available at {fetch_client.flaresolverr_url}")
        print("   Will attempt direct requests (may be blocked by Cloudflare)")
    
    # Initialize Supabase client
    try:
        from supabase_client import SupabaseClient
        client = SupabaseClient(use_service_role=True)
        print("✅ Connected to Supabase")
    except Exception as e:
        print(f"❌ Failed to connect to Supabase: {e}")
        return
    
    # Check for most recent trade in database (only if skip_recent is enabled)
    most_recent_trade_date = None
    if skip_recent:
        try:
            result = client.supabase.table("congress_trades_enriched")\
                .select("transaction_date")\
                .order("transaction_date", desc=True)\
                .limit(1)\
                .execute()
            
            if result.data and result.data[0].get('transaction_date'):
                most_recent_trade_date = datetime.strptime(result.data[0]['transaction_date'], "%Y-%m-%d").date()
                print(f"📊 Found existing trades in database. Most recent: {most_recent_trade_date}")
                print(f"   ⚠️  SKIP RECENT MODE: Will skip trades on or after this date (importing older trades only).")
        except Exception as e:
            logger.debug(f"Could not check existing trades: {e}")
            print(f"   (Could not check existing trades - will import all)")
    else:
        print(f"📊 Processing all trades (existing records will be updated via upsert if they match)")
    
    # Calculate cutoff date (only if months_back is specified).
    # This cutoff is on transaction_date. It cannot refill a disclosure gap:
    # pages are ordered by disclosure date, and filings lag the trade by ~24 days
    # (p95 ~41). After an outage, those disclosures age out of a 30-day
    # transaction window and are dropped. Pass a disclosure window instead.
    cutoff_date = None
    if months_back is not None:
        cutoff_date = datetime.now() - timedelta(days=months_back * 30)
        print(f"📉 Starting Data Scrape (Target: Trades after {cutoff_date.date()})...")
    else:
        print(f"📉 Starting Data Scrape (No date limit - importing all available trades)...")

    disc_from, disc_to = disclosure_window_bounds(
        disclosure_from=disclosure_from,
        disclosure_to=disclosure_to,
        disclosure_days_back=disclosure_days_back,
    )
    use_disclosure_window = disc_from is not None or disc_to is not None
    if use_disclosure_window:
        mode = "DRY RUN" if dry_run else "APPLY"
        print(
            f"📅 Disclosure window ({mode}): {disc_from or 'earliest'} .. {disc_to or 'latest'}"
        )
        print("   Keeping rows by disclosure_date, including older transaction dates.")
    print(f"   Using page size: {page_size}")
    if start_page > 1:
        print(f"   ⚠️  Starting from page {start_page}")
    if max_pages:
        print(f"   ⚠️  TEST MODE: Limited to {max_pages} pages")
    print()
    
    page = start_page
    blocked_retries = 0
    old_pages_in_a_row = 0
    no_in_window_pages_in_a_row = 0
    tableless_pages_in_a_row = 0
    seen_tx_ids: set = set()
    date_calibration: Optional[DateCalibration] = None
    incomplete_reason: Optional[str] = None
    pages_processed = 0
    pages_skipped = 0
    total_extracted = 0
    total_mapped = 0
    total_added = 0
    total_skipped = 0
    total_skipped_non_equity = 0
    total_skipped_unmapped = 0
    total_skipped_no_politician = 0
    unmatched_politicians: List[str] = []
    unmatched_politicians_seen = set()
    total_errors = 0

    def _fetch_html(target_url: str) -> Optional[str]:
        fetched = (
            fetch_page_via_flaresolverr(target_url, wait_seconds=FLARESOLVERR_WAIT_SECONDS)
            if flaresolverr_available else None
        )
        if not fetched:
            fetched = fetch_page_direct(target_url)
        return fetched
    
    while True:
        try:
            print(f"   Fetching Page {page}...")
            
            # Build URL with pagination
            url = f"{BASE_URL}?pageSize={page_size}&page={page}"
            
            # Fetch page content
            html = _fetch_html(url)
            
            if not page_has_next_data(html):
                # Failed fetch, 429, or a Cloudflare/error shell -- never "end of data".
                if blocked_retries < len(BLOCKED_PAGE_BACKOFF_S):
                    wait_s = BLOCKED_PAGE_BACKOFF_S[blocked_retries]
                    blocked_retries += 1
                    print(
                        f"⏳ Page {page} blocked or empty shell ({len(html or '')} bytes); "
                        f"retry {blocked_retries}/{len(BLOCKED_PAGE_BACKOFF_S)} in {wait_s}s"
                    )
                    time.sleep(wait_s)
                    continue
                incomplete_reason = f"page {page} still blocked after {blocked_retries} retries"
                print(f"❌ {incomplete_reason}. Resume with --start-page {page}.")
                break
            blocked_retries = 0

            # Calibrate table date shift & browser TZ once per run on the first table page
            if date_calibration is None and has_trade_rows(html):
                date_calibration = calibrate_table_dates(html)

            # Extract trade data (never use flight widget fallback on page > 1)
            allow_flight_fb = (page == 1)
            trades = _extract_page_trades(html, date_calibration, allow_flight_fallback=allow_flight_fb)

            # A table-less page (not a block shell) is a bad page, not end-of-data.
            # Retry once, then recover its range via pageSize=25 sub-pages.
            if not trades and is_tableless_page(html):
                logger.info(
                    "Page %d: no trade table found (not a block shell); retrying once...",
                    page,
                )
                retry_html = _fetch_html(url)
                if page_has_next_data(retry_html) and has_trade_rows(retry_html):
                    if date_calibration is None:
                        date_calibration = calibrate_table_dates(retry_html)
                    trades = _extract_page_trades(
                        retry_html, date_calibration, allow_flight_fallback=False
                    )

                if trades:
                    tableless_pages_in_a_row = 0
                else:
                    tableless_pages_in_a_row += 1
                    if tableless_pages_in_a_row >= TABLELESS_STOP_CONSECUTIVE_PAGES:
                        raise ParserBrokenError(
                            f"parser broken: {tableless_pages_in_a_row} consecutive pages "
                            f"without trade table (ending at page {page})"
                        )
                    sub_pages = subpage_range_for_page(page, page_size, SUBPAGE_RECOVERY_SIZE)
                    logger.warning(
                        "Page %d: still no table after retry; recovering with %d-row sub-pages %s",
                        page,
                        SUBPAGE_RECOVERY_SIZE,
                        sub_pages,
                    )
                    recovered: List[Dict[str, Any]] = []
                    recovered_ids = set()
                    for sub_p in sub_pages:
                        sub_url = f"{BASE_URL}?pageSize={SUBPAGE_RECOVERY_SIZE}&page={sub_p}"
                        sub_html = _fetch_html(sub_url)
                        if not page_has_next_data(sub_html) or is_tableless_page(sub_html):
                            pages_skipped += 1
                            logger.warning(
                                "page %d (%d-row sub-page %d): no table, skipped",
                                page,
                                SUBPAGE_RECOVERY_SIZE,
                                sub_p,
                            )
                            continue
                        if date_calibration is None and has_trade_rows(sub_html):
                            date_calibration = calibrate_table_dates(sub_html)
                        sub_trades = _extract_page_trades(
                            sub_html, date_calibration, allow_flight_fallback=False
                        )
                        if not sub_trades:
                            pages_skipped += 1
                            logger.warning(
                                "page %d (%d-row sub-page %d): no table, skipped",
                                page,
                                SUBPAGE_RECOVERY_SIZE,
                                sub_p,
                            )
                            continue
                        for st in sub_trades:
                            tid = st.get('_txId')
                            if tid is not None and tid in recovered_ids:
                                continue
                            if tid is not None:
                                recovered_ids.add(tid)
                            recovered.append(st)
                    trades = recovered
                    if not trades:
                        if max_pages and page >= max_pages:
                            print(f"🛑 Reached max pages limit ({max_pages}). Stopping.")
                            break
                        page += 1
                        time.sleep(2)
                        continue
            elif trades:
                tableless_pages_in_a_row = 0

            if not trades:
                print(f"✅ No more trades found on page {page} (reached end of data).")
                break

            check_page_pagination_health(page, trades, seen_tx_ids)

            pages_processed += 1
            page_extracted = len(trades)
            total_extracted += page_extracted
            
            # Process the trades
            page_records = []
            page_mapped = 0
            page_non_equity = 0
            page_unmapped = 0
            page_in_window = 0
            oldest_on_page = None
            newest_on_page = None
            oldest_disclosure_on_page = None
            newest_disclosure_on_page = None
            
            for trade in trades:
                try:
                    # Map to schema
                    mapped_record = map_trade_to_schema(trade)
                    if not mapped_record:
                        total_skipped += 1
                        if is_non_equity_trade(trade):
                            page_non_equity += 1
                            total_skipped_non_equity += 1
                        else:
                            page_unmapped += 1
                            total_skipped_unmapped += 1
                        continue
                    page_mapped += 1
                    total_mapped += 1
                    
                    # Check transaction date
                    tx_date = datetime.strptime(mapped_record['transaction_date'], "%Y-%m-%d").date()
                    if oldest_on_page is None or tx_date < oldest_on_page:
                        oldest_on_page = tx_date
                    if newest_on_page is None or tx_date > newest_on_page:
                        newest_on_page = tx_date
                    disc_date = parse_iso_date(mapped_record.get("disclosure_date"))
                    if disc_date is not None:
                        if (
                            newest_disclosure_on_page is None
                            or disc_date > newest_disclosure_on_page
                        ):
                            newest_disclosure_on_page = disc_date
                        if (
                            oldest_disclosure_on_page is None
                            or disc_date < oldest_disclosure_on_page
                        ):
                            oldest_disclosure_on_page = disc_date
                    
                    # Skip if skip_recent is enabled and this trade is on or after the most recent trade
                    # This allows continuing where we left off when importing historical data
                    if skip_recent and most_recent_trade_date and tx_date >= most_recent_trade_date:
                        total_skipped += 1
                        continue
                    
                    # Disclosure window keeps late filings whose transaction_date is
                    # already outside months_back. Otherwise keep the transaction cutoff.
                    if use_disclosure_window:
                        keep = in_disclosure_window(disc_date, disc_from, disc_to)
                    else:
                        keep = cutoff_date is None or tx_date >= cutoff_date.date()
                    if keep:
                        page_in_window += 1
                        page_records.append(mapped_record)
                
                except Exception as e:
                    page_unmapped += 1
                    total_skipped_unmapped += 1
                    total_errors += 1
                    logger.debug(f"Error processing trade: {e}")
                    continue

            logger.info(
                "Page %d: extracted=%d, mapped=%d, non_equity=%d, unmapped=%d, in_window=%d",
                page,
                page_extracted,
                page_mapped,
                page_non_equity,
                page_unmapped,
                page_in_window,
            )
            # Exclude legitimate non-equity rows (bonds/treasuries/N/A) from the >50% check
            check_page_mapping_health(page, page_extracted - page_non_equity, page_unmapped)
            
            # Deduplicate records within the batch by unique key
            # (politician_id, ticker, transaction_date, amount, type, owner)
            from web_dashboard.utils.congress_trade_normalize import (
                CONGRESS_TRADE_UPSERT_ON_CONFLICT,
                congress_trade_dedupe_key,
            )
            from web_dashboard.utils.politician_mapping import lookup_politician_metadata

            seen_keys = set()
            unique_records = []
            securities_to_upsert = {}  # Map ticker -> company_name
            skipped_no_politician = 0

            for record in page_records:
                politician_name = record.pop("politician", None)
                bioguide_id = record.pop("bioguide_id", None)
                company_name = record.pop("company_name", None)
                ticker = record.get("ticker") or ""

                if company_name and ticker and ticker not in securities_to_upsert:
                    securities_to_upsert[ticker] = company_name

                if not politician_name and not bioguide_id:
                    skipped_no_politician += 1
                    continue

                politician_meta = lookup_politician_metadata(
                    client, politician_name or "", bioguide_id=bioguide_id
                )
                if not politician_meta:
                    skipped_no_politician += 1
                    unmatched_label = politician_name or str(bioguide_id)
                    if unmatched_label and unmatched_label not in unmatched_politicians_seen:
                        unmatched_politicians_seen.add(unmatched_label)
                        unmatched_politicians.append(unmatched_label)
                    logger.debug(
                        "Skipping scraped trade %s (bioguide=%s) / %s (politician not in database)",
                        politician_name,
                        bioguide_id,
                        ticker,
                    )
                    continue

                record["politician_id"] = politician_meta["politician_id"]
                # Prefer DB metadata when present
                if politician_meta.get("party"):
                    record["party"] = politician_meta["party"]
                if politician_meta.get("state"):
                    record["state"] = politician_meta["state"]
                if politician_meta.get("chamber"):
                    record["chamber"] = politician_meta["chamber"]

                key = congress_trade_dedupe_key(
                    record["politician_id"],
                    record["ticker"],
                    record["transaction_date"],
                    record.get("amount", ""),
                    record.get("type", ""),
                    record.get("owner", "Unknown"),
                )
                if key in seen_keys:
                    continue
                seen_keys.add(key)
                unique_records.append(record)

            page_records = unique_records
            total_skipped_no_politician += skipped_no_politician
            if skipped_no_politician:
                logger.info(
                    "Page %d: skipped %d trades (politician not in DB)",
                    page,
                    skipped_no_politician,
                )
                print(f"   ⚠️  Skipped {skipped_no_politician} trades (politician not in DB)")

            # Upsert securities (Company Names)
            if securities_to_upsert and not dry_run:
                try:
                    securities_data = [
                        {'ticker': t, 'company_name': n} 
                        for t, n in securities_to_upsert.items()
                    ]
                    # We only want to update company_name if it's currently null? 
                    # Or just overwrite? Since we cleaned it, overwrite is probably fine 
                    # and keeps it up to date with official records.
                    # Supabase upsert requires specifying the on_conflict column
                    client.supabase.table("securities").upsert(
                        securities_data,
                        on_conflict="ticker"
                    ).execute()
                    print(f"   ✓ Updated {len(securities_data)} securities metadata")
                except Exception as e:
                    logger.warning(f"   ⚠️  Error updating securities metadata: {e}")

            # Insert records in batch
            if page_records:
                date_range = f"(Oldest: {oldest_on_page}"
                if newest_on_page and newest_on_page != oldest_on_page:
                    date_range += f", Newest: {newest_on_page}"
                date_range += ")"
                if dry_run:
                    page_added = len(page_records)
                    total_added += page_added
                    print(f"   DRY RUN would upsert {page_added} trades. {date_range}")
                else:
                    try:
                        result = client.supabase.table("congress_trades")\
                            .upsert(
                                page_records,
                                on_conflict=CONGRESS_TRADE_UPSERT_ON_CONFLICT
                            )\
                            .execute()
                        
                        page_added = len(page_records)
                        total_added += page_added
                        print(f"   ✅ Saved {page_added} trades. {date_range}")
                        
                    except Exception as e:
                        total_errors += len(page_records)
                        print(f"   ⚠️  Error inserting batch: {e}")
            else:
                # No new records on this page - might be all duplicates
                if newest_on_page and most_recent_trade_date and newest_on_page >= most_recent_trade_date:
                    print(f"   ⏭️  Page {page}: All trades already imported (newest: {newest_on_page} >= {most_recent_trade_date})")
            
            # Stop once a whole page is before the cutoff. Pages are ordered by
            # *disclosure*, not transaction date, and late filers disclose trades from
            # months or years back -- so stopping on the oldest trade on a page ended an
            # 11-month backfill after ~3 pages (2026-11-03). Use the newest instead.
            # A disclosure-date window must stop on disclosure date too: stopping on
            # transaction date halts inside a missed disclosure range (the Nov 2026
            # gap, where months_back=1 had already aged the filings out).
            # A page with zero mapped trades (newest is None) must NOT reset the counter.
            if use_disclosure_window and disc_from is not None:
                stop_newest = newest_disclosure_on_page
                stop_cutoff = datetime.combine(disc_from, datetime.min.time())
            else:
                stop_newest = newest_on_page
                stop_cutoff = cutoff_date
            if stop_newest is not None:
                if reached_cutoff(stop_newest, stop_cutoff):
                    old_pages_in_a_row += 1
                    if old_pages_in_a_row >= CUTOFF_STOP_CONSECUTIVE_PAGES:
                        print(
                            f"🛑 {old_pages_in_a_row} pages in a row before cutoff "
                            f"(newest {stop_newest}). Stopping."
                        )
                        break
                    print(f"   Page {page} entirely before cutoff (late filings?); continuing.")
                else:
                    old_pages_in_a_row = 0

            # Pages entirely newer than --disclosure-to are not "no in-window" pages.
            # Counting them would hard-stop before the window when the end date is
            # in the past and recent pages come first.
            page_is_after_window = (
                use_disclosure_window
                and disc_to is not None
                and oldest_disclosure_on_page is not None
                and oldest_disclosure_on_page > disc_to
            )
            # Hard stop when a window is set: 25 consecutive pages with no in-window trade.
            if (cutoff_date is not None or use_disclosure_window) and not page_is_after_window:
                if page_in_window == 0:
                    no_in_window_pages_in_a_row += 1
                    if no_in_window_pages_in_a_row >= NO_IN_WINDOW_STOP_CONSECUTIVE_PAGES:
                        bound = disc_from if use_disclosure_window else cutoff_date.date()
                        print(
                            f"🛑 {no_in_window_pages_in_a_row} consecutive pages with no in-window "
                            f"trade (window start {bound}). Stopping."
                        )
                        break
                else:
                    no_in_window_pages_in_a_row = 0
            
            # Note: We don't stop when we reach older trades - we want to import historical data
            # The script will continue until it reaches the end of available data
            
            # Check if we've reached max pages (for testing)
            if max_pages and page >= max_pages:
                print(f"🛑 Reached max pages limit ({max_pages}). Stopping.")
                break
            
            # Move to next page
            page += 1
            
            # Be polite - add delay between requests
            time.sleep(2)
        
        except ParserBrokenError as e:
            print(f"❌ {e}")
            logger.error("%s", e)
            raise
        except requests.exceptions.RequestException as e:
            print(f"❌ Network error: {e}")
            break
        except Exception as e:
            print(f"❌ Critical error: {e}")
            logger.exception("Critical error in seeder")
            break
    
    # Quarantine known-bad disclosures (fingerprint registry; fresh-DB safe)
    if dry_run:
        print("DRY RUN: skipped database upserts and quality overrides")
    else:
        try:
            from utils.congress_trade_quality import apply_trade_quality_overrides

            quality_stats = apply_trade_quality_overrides(client)
            print(f"Quality overrides: {quality_stats}")
        except Exception as quality_err:
            logger.warning("Congress trade quality overrides failed: %s", quality_err)
            print(f"⚠️  Quality overrides failed: {quality_err}")

    unmatched_suffix = ""
    if unmatched_politicians:
        sample = ", ".join(unmatched_politicians[:10])
        unmatched_suffix = f", unmatched({len(unmatched_politicians)})=[{sample}]"
    summary_prefix = "DRY RUN " if dry_run else ""
    summary_line = (
        f"{summary_prefix}SUMMARY: pages={pages_processed}, pages_skipped={pages_skipped}, "
        f"extracted={total_extracted}, mapped={total_mapped}, upserted={total_added}, "
        f"skipped_non_equity={total_skipped_non_equity}, "
        f"skipped_unmapped={total_skipped_unmapped}, "
        f"skipped_no_politician={total_skipped_no_politician}"
        f"{unmatched_suffix}"
    )

    print()
    print("=" * 70)
    print("✅ SEEDING COMPLETE")
    print("=" * 70)
    print(f"Total trades upserted (new or updated): {total_added:,}")
    print(f"Total skipped: {total_skipped:,}")
    print(f"Total errors: {total_errors:,}")
    print(summary_line)
    if incomplete_reason:
        print(f"⚠️  INCOMPLETE: {incomplete_reason}")
    print()
    return incomplete_reason is None


def _parse_cli_date(value: str) -> date:
    try:
        return datetime.strptime(value, "%Y-%m-%d").date()
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"expected YYYY-MM-DD, got {value!r}") from exc


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description='Import historical congressional trades')
    parser.add_argument(
        '--months-back',
        type=int,
        default=None,
        help='Number of months back to import (default: None = import all available trades)'
    )
    parser.add_argument(
        '--page-size',
        type=int,
        default=100,
        help='Number of trades per page (default: 100, max recommended: 200)'
    )
    parser.add_argument(
        '--max-pages',
        type=int,
        default=None,
        help='Maximum number of pages to process (for testing, default: unlimited)'
    )
    parser.add_argument(
        '--start-page',
        type=int,
        default=1,
        help='Page number to start from (default: 1)'
    )
    parser.add_argument(
        '--skip-recent',
        action='store_true',
        help='Skip trades on or after the most recent trade date (useful for continuing historical import where you left off)'
    )
    parser.add_argument(
        '--disclosure-from',
        type=_parse_cli_date,
        default=None,
        help=(
            'Inclusive disclosure-date start (YYYY-MM-DD). '
            'Keeps older transaction dates disclosed in the window. Dry-run unless --apply.'
        ),
    )
    parser.add_argument(
        '--disclosure-to',
        type=_parse_cli_date,
        default=None,
        help='Inclusive disclosure-date end (YYYY-MM-DD). Omit to include every newer disclosure.',
    )
    parser.add_argument(
        '--disclosure-days-back',
        type=int,
        default=None,
        help=(
            'Disclosure-date lookback in days (today minus N). '
            'Ignored when --disclosure-from is set. Dry-run unless --apply.'
        ),
    )
    parser.add_argument(
        '--dry-run',
        action='store_true',
        help='Count without writing. Default when a disclosure window is set.',
    )
    parser.add_argument(
        '--apply',
        action='store_true',
        help='Write disclosure-window upserts. Required for that window to touch the database.',
    )

    args = parser.parse_args()
    window_requested = (
        args.disclosure_from is not None
        or args.disclosure_to is not None
        or args.disclosure_days_back is not None
    )
    try:
        dry_run = resolve_dry_run(
            dry_run_flag=args.dry_run,
            apply_flag=args.apply,
            window_requested=window_requested,
        )
    except ValueError as exc:
        parser.error(str(exc))
    try:
        ok = seed_congress_trades(
            months_back=args.months_back,
            page_size=args.page_size,
            max_pages=args.max_pages,
            start_page=args.start_page,
            skip_recent=args.skip_recent,
            disclosure_from=args.disclosure_from,
            disclosure_to=args.disclosure_to,
            disclosure_days_back=args.disclosure_days_back,
            dry_run=dry_run,
        )
    except ParserBrokenError:
        sys.exit(1)
    # Non-zero so scrape_congress_trades_job reports failure instead of "success"
    # when the source blocked us mid-run.
    sys.exit(1 if ok is False else 0)
