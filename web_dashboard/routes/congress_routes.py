"""Politicians ranked by the conflict scores of their trades."""

import logging
from datetime import date, timedelta

from flask import Blueprint, jsonify, request

from auth import is_admin, require_auth
from flask_cache_utils import cache_data

logger = logging.getLogger(__name__)

congress_bp = Blueprint("congress", __name__)

_PERIOD_DAYS = {"1y": 365, "2y": 730, "all": None}


@cache_data(ttl=3600, skip_cache_if=lambda rows: not rows)
def _ranking(_client, since, min_scored):
    from congress_conflict import load_ranking

    return load_ranking(_client, since, min_scored)


@congress_bp.route("/api/congress_trades/politicians")
@require_auth
def api_politician_ranking():
    period = request.args.get("period", "all")
    if period not in _PERIOD_DAYS:
        return jsonify({"error": "Unknown period"}), 400
    min_scored = request.args.get("min_scored", 5, type=int)
    if min_scored not in (1, 5, 10, 25):
        return jsonify({"error": "min_scored must be 1, 5, 10 or 25"}), 400
    try:
        if is_admin():
            from supabase_client import SupabaseClient

            client = SupabaseClient(use_service_role=True)
        else:
            from flask_data_utils import get_supabase_client_flask

            client = get_supabase_client_flask()
        if client is None:
            return jsonify({"error": "Database unavailable"}), 503
        days = _PERIOD_DAYS[period]
        since = (date.today() - timedelta(days=days)).isoformat() if days else None
        return jsonify({"politicians": _ranking(client, since, min_scored)})
    except Exception:
        logger.exception("Could not rank politicians")
        return jsonify({"error": "Could not load the ranking"}), 500
