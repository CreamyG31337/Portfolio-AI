"""
Politician Name Mapping and Resolution
=======================================

Centralized mapping logic for resolving politician names to canonical identities.
Handles name variations, aliases, and nicknames.

This module is used by:
- Scraper staging ingestion
- Promotion scripts (staging -> production)
- Data cleanup/sync utilities

Usage:
    from utils.politician_mapping import resolve_politician_name, get_or_create_politician
    
    canonical_name = resolve_politician_name("Addison McConnell")  # Returns "Mitch McConnell"
    politician_id = get_or_create_politician(client, "Charles Roy")  # Returns ID for "Chip Roy"
"""

import re
from typing import Any, Dict, List, Optional, Tuple
from weakref import WeakKeyDictionary
from supabase_client import SupabaseClient

_NAME_SUFFIXES = {"jr", "sr", "ii", "iii", "iv", "v"}
_QUOTED_NICKNAME_RE = re.compile(r'"[^"]*"|“[^”]*”|\([^)]*\)|(?<!\w)\'[^\']*\'(?!\w)')
_PUNCT_RE = re.compile(r"[^\w\s]")
_POLITICIANS_CACHE: "WeakKeyDictionary[Any, List[Dict[str, Any]]]" = WeakKeyDictionary()

# Canonical mapping: Trade Name -> (Canonical Name, Bioguide ID)
# This is the single source of truth for politician name resolution
POLITICIAN_ALIASES = {
    # Known aliases (legal names vs. common names)
    "Addison McConnell": ("Mitch McConnell", "M000355"),
    "Charles Roy": ("Chip Roy", "R000614"),
    "Clifford Franklin": ("Scott Franklin", "F000472"),
    "Charles Fleischmann": ("Chuck Fleischmann", "F000459"),
    "Christine Smith": ("Tina Smith", "S001203"),
    "Richard Allen": ("Rick Allen", "A000372"),
    "Rohit Khanna": ("Ro Khanna", "K000389"),
    "Thomas Tuberville": ("Tommy Tuberville", "T000278"),
    "Daniel Newhouse": ("Dan Newhouse", "N000189"),
    "Gerald Connolly": ("Gerry Connolly", "C001078"),
    "Robert Latta": ("Bob Latta", "L000566"),
    "Jacob Auchincloss": ("Jake Auchincloss", "A000370"),
    "Lucia McBath": ("Lucy McBath", "M001208"),
    "Lucia Kay McBath": ("Lucy McBath", "M001208"),
    "Lucia Kay Ms McBath": ("Lucy McBath", "M001208"),  # as sent by the FMP feed

    # Kean: prefer clerk/bioguide form (has committee assignments); collapse TMP duplicate name
    "Thomas Kean Jr": ("Thomas H. Kean, Jr.", "K000398"),
    "Thomas Kean": ("Thomas H. Kean, Jr.", "K000398"),
    "Thomas H. Kean Jr": ("Thomas H. Kean, Jr.", "K000398"),
    "Thomas H. Kean Jr.": ("Thomas H. Kean, Jr.", "K000398"),
    "Thomas H. Kean, Jr": ("Thomas H. Kean, Jr.", "K000398"),
    "Thomas H. Kean, Jr.": ("Thomas H. Kean, Jr.", "K000398"),
    "Daniel Crenshaw": ("Dan Crenshaw", "C001120"),
    "Dan Crenshaw": ("Dan Crenshaw", "C001120"),
    
    # Middle initial variations
    "Deborah Ross": ("Deborah K. Ross", "R000305"),
    "Gary Peters": ("Gary C. Peters", "P000595"),
    "Katie Britt": ("Katie Boyd Britt", "B001319"),
    
    # New members (as of late 2024)
    "Anthony Wied": ("Tony Wied", "W000829"),
    "Rob Bresnahan": ("Robert P. Bresnahan Jr.", "B001327"),
    "Robert Bresnahan": ("Robert P. Bresnahan Jr.", "B001327"),
    "David Taylor": ("David J. Taylor", "T000490"),
    "John McGuire": ("John McGuire III", "M001239"),
    
    # Nickname mappings (FMP API uses short names)
    "Tim Moore": ("Timothy Moore", "M001232"),
    "Tim Burchett": ("Timothy Burchett", "B001309"),
    "Tim Kaine": ("Timothy Kaine", "K000384"),
    "Tim Scott": ("Timothy Scott", "S001184"),
    "Tim Walberg": ("Timothy Walberg", "W000798"),
    "Tim Sheehy": ("Timothy Sheehy", "S001234"),  # New senator (may need update)
    
    # Self-mapping for consistency (canonical name -> itself)
    # These are already in correct form but included for lookup
    "Angus King": ("Angus King", "K000383"),
    "Abigail Spanberger": ("Abigail Spanberger", "S001209"),
    "Adam Schiff": ("Adam Schiff", "S001150"),
    "Andrew Garbarino": ("Andrew Garbarino", "G000597"),
    "Blake Moore": ("Blake Moore", "M001213"),
    "Brian Mast": ("Brian Mast", "M001199"),
    "Carol Miller": ("Carol Miller", "M001205"),
}


def resolve_politician_name(trade_name: str) -> Tuple[str, Optional[str]]:
    """
    Resolve a politician name from trades to its canonical form.
    
    Args:
        trade_name: Name as it appears in trade data (may be alias)
        
    Returns:
        Tuple of (canonical_name, bioguide_id)
        If no mapping exists, returns (trade_name, None)
        
    Examples:
        >>> resolve_politician_name("Addison McConnell")
        ("Mitch McConnell", "M000355")
        
        >>> resolve_politician_name("Nancy Pelosi")
        ("Nancy Pelosi", None)  # No alias, passes through
    """
    if not trade_name:
        return ("", None)
    cleaned = " ".join(str(trade_name).split())
    if cleaned in POLITICIAN_ALIASES:
        return POLITICIAN_ALIASES[cleaned]
    # Case-insensitive alias fallback (FMP/scraper casing varies)
    lower_map = {alias.lower(): value for alias, value in POLITICIAN_ALIASES.items()}
    if cleaned.lower() in lower_map:
        return lower_map[cleaned.lower()]
    return (cleaned, None)


def get_or_create_politician(
    client: SupabaseClient,
    trade_name: str,
    party: Optional[str] = None,
    state: Optional[str] = None,
    chamber: Optional[str] = 'House',  # Default to House
    create_if_missing: bool = False
) -> Optional[int]:
    """
    Get politician ID from database, optionally creating if missing.
    
    Args:
        client: Supabase client instance
        trade_name: Name as it appears in trade data
        party: Political party (for creation)
        state: State code (for creation)
        chamber: Chamber (House/Senate) (for creation)
        create_if_missing: If True, insert new politician if not found
        
    Returns:
        Politician ID (integer) or None if not found and create_if_missing=False
        
    Raises:
        ValueError: If politician needs creation but party/state missing
    """
    # Resolve to canonical name
    canonical_name, bioguide_id = resolve_politician_name(trade_name)
    
    # Look up by canonical name
    result = client.supabase.table('politicians')\
        .select('id')\
        .eq('name', canonical_name)\
        .limit(1)\
        .execute()
    
    if result.data:
        return result.data[0]['id']
    
    # Try looking up by Bioguide ID if we have one (in case name varies)
    if bioguide_id:
        result = client.supabase.table('politicians')\
            .select('id')\
            .eq('bioguide_id', bioguide_id)\
            .limit(1)\
            .execute()
        if result.data:
            return result.data[0]['id']
    
    # Not found - should we create?
    if not create_if_missing:
        return None
    
    # Validate required fields
    if not party or not state:
        raise ValueError(
            f"Cannot create politician '{canonical_name}' without party and state. "
            f"Provided: party={party}, state={state}"
        )
    
    # Generate bioguide if not in alias map
    if not bioguide_id:
        import random
        import string
        suffix = ''.join(random.choices(string.digits, k=6))
        bioguide_id = f"TMP{suffix}"
    
    # Insert new politician
    insert_result = client.supabase.table('politicians').insert({
        'name': canonical_name,
        'bioguide_id': bioguide_id,
        'party': party,
        'state': state,
        'chamber': chamber
    }).execute()
    
    if insert_result.data:
        return insert_result.data[0]['id']
    
    return None


def normalize_politician_first_last(name: str) -> Optional[Tuple[str, str]]:
    """Normalize a politician name to ``(first, last)`` for fuzzy fallback matching.

    Lower-cases, drops nickname parts in quotes or parentheses
    (e.g. ``Charles J. "Chuck" Fleischmann``), strips punctuation and quotes,
    drops trailing suffixes (Jr, Sr, II, III, IV, V) and single-letter middle
    initials, then returns ``(first_token, last_token)``.
    """
    if not name or not isinstance(name, str):
        return None

    # Drop parenthetical and quoted nicknames before stripping punctuation
    cleaned = _QUOTED_NICKNAME_RE.sub(" ", name)
    cleaned = cleaned.lower()
    # Replace hyphens with spaces so hyphenated names split cleanly, drop other punctuation
    cleaned = cleaned.replace("-", " ")
    cleaned = _PUNCT_RE.sub("", cleaned)

    tokens = [tok for tok in cleaned.split() if tok]
    while len(tokens) > 2 and tokens[-1] in _NAME_SUFFIXES:
        tokens.pop()
    # Also strip suffix if only 2 tokens remain? No, "Jr" wouldn't be a last name if 3+ tokens,
    # and if 2 tokens like "John Jr" we shouldn't treat "Jr" as last name anyway.
    while tokens and tokens[-1] in _NAME_SUFFIXES:
        tokens.pop()

    if len(tokens) < 2:
        return None

    # Drop single-letter middle initials (strictly between first and last)
    first = tokens[0]
    last = tokens[-1]
    middle = [tok for tok in tokens[1:-1] if len(tok) > 1]
    _ = middle  # first + last comparison per normalized fallback spec
    return (first, last)


def _format_politician_meta(politician: Dict[str, Any]) -> Dict[str, Any]:
    return {
        'politician_id': politician['id'],
        'name': politician['name'],
        'party': politician.get('party'),
        'state': politician.get('state'),
        'chamber': politician.get('chamber'),
    }


def match_politician_by_normalized_name(
    trade_name: str,
    db_politicians: List[Dict[str, Any]],
) -> Optional[Dict[str, Any]]:
    """Return metadata if *exactly one* DB politician matches ``trade_name`` by (first, last).

    If zero or multiple DB politicians match, return None (never guess).
    """
    target = normalize_politician_first_last(trade_name)
    if not target:
        return None

    matches = [
        row
        for row in db_politicians
        if normalize_politician_first_last(row.get('name', '')) == target
    ]
    if len(matches) == 1:
        return _format_politician_meta(matches[0])
    return None


def _get_all_politicians(client: SupabaseClient) -> List[Dict[str, Any]]:
    """Fetch and cache the politicians table per client instance for normalized fallback."""
    try:
        cached = _POLITICIANS_CACHE.get(client)
        if cached is not None:
            return cached
    except TypeError:
        cached = None

    from supabase_pagination import fetch_all_rows

    rows = fetch_all_rows(
        client,
        'politicians',
        'id, name, party, state, chamber',
        order='id',
    )
    try:
        _POLITICIANS_CACHE[client] = rows
    except TypeError:
        pass
    return rows


def lookup_politician_metadata(
    client: SupabaseClient,
    trade_name: str,
    bioguide_id: Optional[str] = None,
) -> Optional[dict]:
    """
    Look up politician metadata (party, state, canonical name) from the database.
    
    This is used by scrapers to enrich trade data with proper metadata.
    
    Args:
        client: Supabase client instance
        trade_name: Name as it appears in trade data
        bioguide_id: Optional bioguide ID from payload (e.g. ``"J000309"``);
            checked first for an exact match when provided.
        
    Returns:
        Dictionary with keys: name, party, state, chamber, politician_id
        Or None if politician not found
    """
    # 1. Prefer exact bioguide_id match from payload when provided
    payload_bioguide = str(bioguide_id).strip().upper() if bioguide_id else None
    if payload_bioguide:
        result = client.supabase.table('politicians')\
            .select('id, name, party, state, chamber')\
            .eq('bioguide_id', payload_bioguide)\
            .limit(1)\
            .execute()
        if result.data:
            return _format_politician_meta(result.data[0])

    # 2. Resolve to canonical name first
    canonical_name, alias_bioguide = resolve_politician_name(trade_name)
    
    # Look up by canonical name
    if canonical_name:
        result = client.supabase.table('politicians')\
            .select('id, name, party, state, chamber')\
            .eq('name', canonical_name)\
            .limit(1)\
            .execute()
        if result.data:
            return _format_politician_meta(result.data[0])
    
    # 3. Try by alias bioguide ID if we have one (and haven't already tried it)
    if alias_bioguide and alias_bioguide.upper() != payload_bioguide:
        result = client.supabase.table('politicians')\
            .select('id, name, party, state, chamber')\
            .eq('bioguide_id', alias_bioguide)\
            .limit(1)\
            .execute()
        if result.data:
            return _format_politician_meta(result.data[0])

    # 4. Normalized first+last fallback (handles middle initials, nicknames, suffixes)
    all_politicians = _get_all_politicians(client)
    if all_politicians:
        match = match_politician_by_normalized_name(canonical_name, all_politicians)
        if match is None and trade_name and trade_name != canonical_name:
            match = match_politician_by_normalized_name(trade_name, all_politicians)
        if match is not None:
            return match
    
    # Not found - return None (caller can decide to skip; never create rows here)
    return None


def update_trade_politician_names(client: SupabaseClient, dry_run: bool = True) -> Dict[str, int]:
    """
    Update all trade records to use canonical politician names.
    
    This is a maintenance utility to normalize existing data.
    
    Args:
        client: Supabase client instance
        dry_run: If True, only report changes without updating
        
    Returns:
        Dictionary mapping alias -> count of trades updated
    """
    results = {}
    
    for alias, (canonical, _) in POLITICIAN_ALIASES.items():
        # Skip self-mappings (where alias == canonical)
        if alias == canonical:
            continue
            
        # Count trades with this alias
        count_result = client.supabase.table('congress_trades')\
            .select('id', count='exact')\
            .eq('politician', alias)\
            .execute()
        
        count = count_result.count if hasattr(count_result, 'count') else len(count_result.data)
        
        if count > 0:
            results[alias] = count
            
            if not dry_run:
                # Update to canonical name
                client.supabase.table('congress_trades')\
                    .update({'politician': canonical})\
                    .eq('politician', alias)\
                    .execute()
    
    return results
