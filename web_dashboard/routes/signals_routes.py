#!/usr/bin/env python3
"""
Signals Routes
==============

Flask routes for the Technical Signals dashboard page.
Provides signal analysis for individual tickers and watchlist overview.
"""

from flask import Blueprint, render_template, request, jsonify
import logging
from datetime import datetime, timezone, timedelta
from typing import List, Dict, Optional, Any
import sys
from pathlib import Path
import json

# Add parent directory to path to allow importing from root
sys.path.append(str(Path(__file__).parent.parent))

from auth import require_auth
from supabase_client import SupabaseClient
from flask_auth_utils import get_user_email_flask, get_supabase_access_token
from flask_cache_utils import cache_data
from cache_version import get_cache_version
from auth import is_admin
from market_data.data_fetcher import MarketDataFetcher
from web_dashboard.signals.signal_engine import SignalEngine
from web_dashboard.watchlist_access import get_active_watchlist_rows

logger = logging.getLogger('signals')

signals_bp = Blueprint('signals', __name__)

def get_supabase_client():
    """Get Supabase client with role-based access. Per request: never share one between users."""
    try:
        # Admins use service_role to see all funds
        if is_admin():
            return SupabaseClient(use_service_role=True)
        
        # Regular users use their token to respect RLS
        user_token = get_supabase_access_token()
        if user_token:
            return SupabaseClient(user_token=user_token)
        else:
            logger.error("No user token available for non-admin user")
            return None
    except Exception as e:
        logger.error(f"Failed to initialize SupabaseClient: {e}")
        return None

# Cached helper functions
@cache_data(ttl=300, skip_cache_if=lambda signals: not signals, user_scoped=True)
def get_cached_watchlist_signals(
    _supabase_client,
    refresh_key: int = 0,
    _cache_version: str = ""
) -> List[Dict[str, Any]]:
    """Get signals for all watchlist tickers (cached)"""
    try:
        # Get watchlist from watched_tickers table
        watchlist = []
        if _supabase_client:
            try:
                rows = get_active_watchlist_rows(_supabase_client)
                for item in rows:
                    ticker = item.get('ticker', '').upper().strip()
                    if ticker:
                        watchlist.append({
                            'ticker': ticker,
                            'priority_tier': item.get('priority_tier', 'C'),
                            'created_at': item.get('created_at')
                        })
            except Exception as e:
                logger.warning(f"Error fetching watchlist: {e}")
        
        # Batch fetch logo URLs for all tickers (caching-friendly pattern)
        logo_urls_map = {}
        try:
            from web_dashboard.utils.logo_utils import get_ticker_logo_urls
            unique_tickers_list = [item.get('ticker') for item in watchlist if item.get('ticker')]
            if unique_tickers_list:
                logo_urls_map = get_ticker_logo_urls(unique_tickers_list)
        except Exception as e:
            logger.warning(f"Error fetching logo URLs: {e}")

        # Batch fetch company names for all tickers
        company_names_map = {}
        if _supabase_client and unique_tickers_list:
            try:
                for i in range(0, len(unique_tickers_list), 50):
                    ticker_batch = unique_tickers_list[i:i + 50]
                    result = _supabase_client.supabase.table("securities")\
                        .select("ticker, company_name")\
                        .in_("ticker", ticker_batch)\
                        .execute()

                    if result.data:
                        for item in result.data:
                            ticker_key = item.get('ticker', '').upper()
                            company_name = item.get('company_name', '')
                            if company_name and company_name.strip() and company_name != 'Unknown':
                                company_names_map[ticker_key] = company_name.strip()
            except Exception as e:
                logger.warning(f"Error fetching company names: {e}")
        
        # Get latest signals for each ticker from database (batch query)
        signal_engine = SignalEngine()
        data_fetcher = MarketDataFetcher()
        results = []

        tickers = [item.get('ticker') for item in watchlist if item.get('ticker')]
        latest_by_ticker: Dict[str, Dict[str, Any]] = {}
        if tickers:
            try:
                from supabase_pagination import fetch_all_rows

                for i in range(0, len(tickers), 100):
                    batch = tickers[i:i + 100]
                    rows = fetch_all_rows(
                        _supabase_client,
                        "signal_analysis",
                        "*",
                        order="analysis_date",
                        order_desc=True,
                        order_secondary="id",
                        order_secondary_desc=True,
                        apply_query=lambda q, b=batch: q.in_("ticker", b),
                    )
                    for row in rows:
                        row_ticker = row.get("ticker")
                        if row_ticker and row_ticker not in latest_by_ticker:
                            latest_by_ticker[row_ticker] = row
            except Exception as e:
                logger.warning(f"Error fetching signal_analysis batch: {e}")
        
        for ticker_data in watchlist:
            ticker = ticker_data.get('ticker')
            if not ticker:
                continue
            
            try:
                signal = latest_by_ticker.get(ticker.upper())
                if signal:
                    # Use cached signal from database
                    explanation = signal.get('explanation')
                    mom_sig = signal.get('momentum_signal') or {}
                    fund_sig = signal.get('fundamental_signal') or {}
                    results.append({
                        'ticker': ticker,
                        'company_name': company_names_map.get(ticker.upper()),
                        '_logo_url': logo_urls_map.get(ticker),
                        'overall_signal': signal.get('overall_signal', 'HOLD'),
                        'confidence': signal.get('confidence_score', 0.0),
                        'fear_level': signal.get('fear_risk_signal', {}).get('fear_level', 'LOW') if isinstance(signal.get('fear_risk_signal'), dict) else 'LOW',
                        'risk_score': signal.get('fear_risk_signal', {}).get('risk_score', 0.0) if isinstance(signal.get('fear_risk_signal'), dict) else 0.0,
                        'trend': signal.get('structure_signal', {}).get('trend', 'NEUTRAL') if isinstance(signal.get('structure_signal'), dict) else 'NEUTRAL',
                        'momentum_bias': mom_sig.get('bias', 'NEUTRAL') if isinstance(mom_sig, dict) else 'NEUTRAL',
                        'momentum_score': mom_sig.get('composite_score', 0.5) if isinstance(mom_sig, dict) else 0.5,
                        'fundamental_quality': fund_sig.get('quality', 'UNKNOWN') if isinstance(fund_sig, dict) else 'UNKNOWN',
                        'fundamental_score': fund_sig.get('composite_score', 0.5) if isinstance(fund_sig, dict) else 0.5,
                        'analysis_date': signal.get('analysis_date'),
                        'explanation': explanation,
                        'analyzed': bool(explanation),
                        'cached': True
                    })
                else:
                    # Calculate on the fly if not in database
                    price_data = data_fetcher.fetch_price_data(ticker, period="6mo")
                    if not price_data.df.empty:
                        # Fetch fundamentals from securities table if available
                        fly_fundamentals = None
                        if _supabase_client:
                            try:
                                sec_row = _supabase_client.supabase.table("securities") \
                                    .select("*") \
                                    .eq("ticker", ticker.upper()) \
                                    .execute()
                                if sec_row.data:
                                    fly_fundamentals = sec_row.data[0]
                                from web_dashboard.signals.etf_lookthrough_loader import (
                                    resolve_signal_fundamentals,
                                )
                                fly_fundamentals = resolve_signal_fundamentals(
                                    ticker.upper(),
                                    fly_fundamentals,
                                    _supabase_client,
                                )
                            except Exception:
                                pass
                        signals = signal_engine.evaluate(
                            ticker, price_data.df, fundamentals=fly_fundamentals
                        )
                        mom = signals.get('momentum', {})
                        fund = signals.get('fundamental', {})
                        results.append({
                            'ticker': ticker,
                            'company_name': company_names_map.get(ticker.upper()),
                            '_logo_url': logo_urls_map.get(ticker),
                            'overall_signal': signals.get('overall_signal', 'HOLD'),
                            'confidence': signals.get('confidence', 0.0),
                            'fear_level': signals.get('fear_risk', {}).get('fear_level', 'LOW'),
                            'risk_score': signals.get('fear_risk', {}).get('risk_score', 0.0),
                            'trend': signals.get('structure', {}).get('trend', 'NEUTRAL'),
                            'momentum_bias': mom.get('bias', 'NEUTRAL'),
                            'momentum_score': mom.get('composite_score', 0.5),
                            'fundamental_quality': fund.get('quality', 'UNKNOWN'),
                            'fundamental_score': fund.get('composite_score', 0.5),
                            'analysis_date': signals.get('analysis_date'),
                            'explanation': None,
                            'analyzed': False,
                            'cached': False
                        })
            except Exception as e:
                logger.warning(f"Error processing {ticker}: {e}")
                continue
        
        return results
    except Exception as e:
        logger.error(f"Error fetching watchlist signals: {e}", exc_info=True)
        return []


# ============================================================================
# Page Routes
# ============================================================================

@signals_bp.route('/signals')
@require_auth
def signals_page():
    """Technical Signals overview page"""
    try:
        user_email = get_user_email_flask()
        
        # Get navigation context
        from app import get_navigation_context
        nav_context = get_navigation_context(current_page='signals')
        
        # Get newest signal timestamp for display
        supabase_client = get_supabase_client()
        newest_timestamp = "N/A"
        if supabase_client:
            try:
                result = supabase_client.supabase.table("signal_analysis")\
                    .select("analysis_date")\
                    .order("analysis_date", desc=True)\
                    .limit(1)\
                    .execute()
                if result.data and len(result.data) > 0:
                    newest_timestamp = result.data[0].get('analysis_date', 'N/A')
            except Exception:
                pass
        
        return render_template('signals.html',
                             user_email=user_email,
                             newest_timestamp=newest_timestamp,
                             **nav_context)
    except Exception as e:
        logger.error(f"Error rendering signals page: {e}", exc_info=True)
        return jsonify({"error": "Failed to load signals page"}), 500


# ============================================================================
# API Routes
# ============================================================================

def _is_signal_fresh(analysis_date_str: str) -> bool:
    """Check if a stored signal analysis is still fresh.
    
    Signals are considered fresh if analyzed after the last market close.
    For simplicity, consider signals less than 6 hours old as fresh during market hours,
    or from the same trading day after hours.
    """
    try:
        # Parse the stored analysis date
        if analysis_date_str.endswith('Z'):
            analysis_date_str = analysis_date_str[:-1] + '+00:00'
        analysis_date = datetime.fromisoformat(analysis_date_str)
        if analysis_date.tzinfo is None:
            analysis_date = analysis_date.replace(tzinfo=timezone.utc)
        
        now = datetime.now(timezone.utc)
        age = now - analysis_date
        
        # If analyzed within the last 6 hours, consider fresh
        if age < timedelta(hours=6):
            return True
        
        # If analyzed today and it's after market close (after 21:00 UTC / 4pm ET), still fresh
        if analysis_date.date() == now.date() and now.hour >= 21:
            return True
            
        return False
    except Exception as e:
        logger.warning(f"Error checking signal freshness: {e}")
        return False


@signals_bp.route('/api/signals/analyze/<ticker>')
@require_auth
def api_analyze_ticker(ticker: str):
    """Analyze a single ticker and return signals.
    
    First checks for a recent stored analysis. If one exists and is fresh
    (from the current trading session), returns it immediately.
    Otherwise generates fresh signals, stores them, and returns.
    """
    try:
        ticker = ticker.upper().strip()
        include_ai = request.args.get('include_ai', '0') == '1'
        force_refresh = request.args.get('force', '0') == '1'
        model = request.args.get('model', '').strip() or None

        supabase_client = get_supabase_client()
        
        # Check for recent stored analysis (unless force refresh requested)
        if not force_refresh and supabase_client:
            try:
                result = supabase_client.supabase.table("signal_analysis")\
                    .select("*")\
                    .eq("ticker", ticker)\
                    .order("analysis_date", desc=True)\
                    .limit(1)\
                    .execute()
                
                if result.data and len(result.data) > 0:
                    stored = result.data[0]
                    analysis_date = stored.get('analysis_date', '')
                    
                    if _is_signal_fresh(analysis_date):
                        # Return stored analysis
                        signals = {
                            'ticker': ticker,
                            'analysis_date': analysis_date,
                            'structure': stored.get('structure_signal', {}),
                            'timing': stored.get('timing_signal', {}),
                            'fear_risk': stored.get('fear_risk_signal', {}),
                            'momentum': stored.get('momentum_signal', {}),
                            'fundamental': stored.get('fundamental_signal', {}),
                            'overall_signal': stored.get('overall_signal', 'HOLD'),
                            'confidence': stored.get('confidence_score', 0.0),
                            'explanation': stored.get('explanation'),
                            'from_cache': True
                        }
                        
                        # If AI explanation requested but not in cache, generate it now
                        if include_ai and not signals.get('explanation'):
                            try:
                                from web_dashboard.signals.ai_explainer import generate_signal_explanation
                                # Build state for richer prompt (best-effort)
                                _ts = None
                                try:
                                    from web_dashboard.ticker_state import build_ticker_state
                                    _pg = None
                                    try:
                                        from postgres_client import PostgresClient
                                        _pg = PostgresClient()
                                    except Exception:
                                        pass
                                    _ts = build_ticker_state(ticker, supabase_client, postgres_client=_pg)
                                except Exception:
                                    pass
                                explanation = generate_signal_explanation(
                                    ticker, signals, model=model, ticker_state=_ts
                                )
                                if explanation:
                                    signals['explanation'] = explanation
                                    # Update the cached record with the new explanation
                                    supabase_client.supabase.table("signal_analysis").update({
                                        'explanation': explanation
                                    }).eq("ticker", ticker).eq("analysis_date", analysis_date).execute()
                                    logger.debug(f"Generated AI explanation for cached signals of {ticker}")
                            except Exception as ai_err:
                                logger.warning(f"Failed to generate AI explanation for cached {ticker}: {ai_err}")
                        
                        logger.debug(f"Returning cached signal analysis for {ticker}")
                        return jsonify({
                            'success': True,
                            'data': signals
                        })
            except Exception as e:
                logger.warning(f"Error checking stored signals for {ticker}: {e}")
        
        # Fetch price data and generate fresh analysis
        data_fetcher = MarketDataFetcher()
        price_data = data_fetcher.fetch_price_data(ticker, period="6mo")
        
        if price_data.df.empty:
            return jsonify({
                'success': False,
                'error': f'No price data available for {ticker}'
            }), 404
        
        # Fetch fundamentals for this ticker (if available); ETF → look-through
        fundamentals = None
        if supabase_client:
            try:
                sec_result = supabase_client.supabase.table("securities") \
                    .select("*") \
                    .eq("ticker", ticker) \
                    .execute()
                if sec_result.data:
                    fundamentals = sec_result.data[0]
                from web_dashboard.signals.etf_lookthrough_loader import (
                    resolve_signal_fundamentals,
                )
                fundamentals = resolve_signal_fundamentals(
                    ticker, fundamentals, supabase_client
                )
            except Exception as fund_err:
                logger.debug(f"No fundamentals for {ticker}: {fund_err}")

        # Generate signals
        signal_engine = SignalEngine()
        signals = signal_engine.evaluate(
            ticker, price_data.df, fundamentals=fundamentals
        )
        analysis_date = datetime.now(timezone.utc)
        signals['analysis_date'] = analysis_date.isoformat()

        # Build cross-source ticker state (best-effort)
        ticker_state = None
        if include_ai and supabase_client:
            try:
                from web_dashboard.ticker_state import build_ticker_state
                pg_client = None
                try:
                    from postgres_client import PostgresClient
                    pg_client = PostgresClient()
                except Exception:
                    pass
                ticker_state = build_ticker_state(
                    ticker, supabase_client, postgres_client=pg_client
                )
            except Exception as state_err:
                logger.debug(f"Could not build ticker state for {ticker}: {state_err}")

        # Optional AI explanation (on-demand)
        explanation = None
        if include_ai:
            from web_dashboard.signals.ai_explainer import generate_signal_explanation
            explanation = generate_signal_explanation(
                ticker, signals, model=model, ticker_state=ticker_state
            )
            if explanation:
                signals['explanation'] = explanation
        
        # Store the analysis in database
        if supabase_client:
            try:
                supabase_client.supabase.table("signal_analysis").upsert({
                    'ticker': ticker,
                    'analysis_date': analysis_date.isoformat(),
                    'structure_signal': signals.get('structure', {}),
                    'timing_signal': signals.get('timing', {}),
                    'fear_risk_signal': signals.get('fear_risk', {}),
                    'momentum_signal': signals.get('momentum', {}),
                    'fundamental_signal': signals.get('fundamental', {}),
                    'overall_signal': signals.get('overall_signal', 'HOLD'),
                    'confidence_score': signals.get('confidence', 0.0),
                    'explanation': explanation
                }, on_conflict='ticker,analysis_date').execute()
                logger.debug(f"Stored signal analysis for {ticker}")
            except Exception as e:
                # Log but don't fail - still return the analysis
                logger.warning(f"Failed to store signal analysis for {ticker}: {e}")

        # Store ticker state snapshot (best-effort, non-blocking)
        if ticker_state and supabase_client:
            try:
                from web_dashboard.ticker_state import summarize_ticker_state
                summary = summarize_ticker_state(ticker_state)
                supabase_client.supabase.table("ticker_state_snapshots").upsert({
                    'ticker': ticker,
                    'snapshot_date': analysis_date.isoformat(),
                    'state': ticker_state,
                    'summary': summary,
                }, on_conflict='ticker,snapshot_date').execute()
                logger.debug(f"Stored ticker state snapshot for {ticker}")
            except Exception as snap_err:
                logger.warning(f"Failed to store state snapshot for {ticker}: {snap_err}")
        
        signals['from_cache'] = False
        return jsonify({
            'success': True,
            'data': signals
        })
    except Exception as e:
        logger.error(f"Error analyzing ticker {ticker}: {e}", exc_info=True)
        return jsonify({
            'success': False,
            'error': str(e)
        }), 500


@signals_bp.route('/api/signals/watchlist')
@require_auth
def api_watchlist_signals():
    """Get signals for all watchlist tickers"""
    try:
        refresh_key = int(request.args.get('refresh_key', 0))
        cache_version = get_cache_version()
        
        supabase_client = get_supabase_client()
        if not supabase_client:
            return jsonify({
                'success': False,
                'error': 'Database connection unavailable'
            }), 503
        
        signals = get_cached_watchlist_signals(
            supabase_client,
            refresh_key,
            cache_version
        )
        
        # Calculate summary metrics
        total = len(signals)
        buy_count = len([s for s in signals if s.get('overall_signal') == 'BUY'])
        sell_count = len([s for s in signals if s.get('overall_signal') == 'SELL'])
        hold_count = len([s for s in signals if s.get('overall_signal') == 'HOLD'])
        watch_count = len([s for s in signals if s.get('overall_signal') == 'WATCH'])
        
        fear_low = len([s for s in signals if s.get('fear_level') == 'LOW'])
        fear_moderate = len([s for s in signals if s.get('fear_level') == 'MODERATE'])
        fear_high = len([s for s in signals if s.get('fear_level') == 'HIGH'])
        fear_extreme = len([s for s in signals if s.get('fear_level') == 'EXTREME'])
        
        return jsonify({
            'success': True,
            'data': signals,
            'summary': {
                'total': total,
                'buy': buy_count,
                'sell': sell_count,
                'hold': hold_count,
                'watch': watch_count,
                'fear_low': fear_low,
                'fear_moderate': fear_moderate,
                'fear_high': fear_high,
                'fear_extreme': fear_extreme
            }
        })
    except Exception as e:
        logger.error(f"Error fetching watchlist signals: {e}", exc_info=True)
        return jsonify({
            'success': False,
            'error': str(e)
        }), 500


@signals_bp.route('/api/signals/ai-summary')
@require_auth
def api_signals_ai_summary():
    """Return cached tier-1 AI summary for the signals overview screen."""
    try:
        from postgres_client import PostgresClient
        from ui_ai_summary_scopes import make_global_scope_key
        from ui_ai_summary_service import fetch_ui_summary_row

        row = fetch_ui_summary_row(PostgresClient(), "signals.overview", make_global_scope_key("ALL"))
        if not row:
            return jsonify({"summary": None, "hint": "No cached summary yet. Run ui_ai_summaries job."})

        payload = dict(row)
        sj = payload.get("summary_json")
        if isinstance(sj, str):
            try:
                sj = json.loads(sj)
            except json.JSONDecodeError:
                sj = {}
        if not isinstance(sj, dict):
            sj = {}
        payload["summary_json"] = sj
        payload["headline"] = sj.get("headline")
        payload["narrative"] = sj.get("narrative")
        payload["bullets"] = sj.get("bullets")
        if payload.get("updated_at") and hasattr(payload["updated_at"], "isoformat"):
            payload["updated_at"] = payload["updated_at"].isoformat()
        return jsonify({"summary": payload})
    except Exception as e:
        logger.error("Error fetching signals ai summary: %s", e, exc_info=True)
        return jsonify({"summary": None, "error": str(e)}), 500


@signals_bp.route('/api/signals/fear_risk/<ticker>')
@require_auth
def api_fear_risk(ticker: str):
    """Get fear/risk indicators for a ticker"""
    try:
        ticker = ticker.upper().strip()
        
        # Fetch price data
        data_fetcher = MarketDataFetcher()
        price_data = data_fetcher.fetch_price_data(ticker, period="6mo")
        
        if price_data.df.empty:
            return jsonify({
                'success': False,
                'error': f'No price data available for {ticker}'
            }), 404
        
        # Generate fear/risk signal only
        from web_dashboard.signals.fear_risk_signal import FearRiskSignal
        fear_risk_signal = FearRiskSignal()
        fear_risk = fear_risk_signal.evaluate(price_data.df)
        
        return jsonify({
            'success': True,
            'data': fear_risk
        })
    except Exception as e:
        logger.error(f"Error calculating fear/risk for {ticker}: {e}", exc_info=True)
        return jsonify({
            'success': False,
            'error': str(e)
        }), 500


@signals_bp.route('/api/signals/history/<ticker>')
@require_auth
def api_signal_history(ticker: str):
    """Get historical signal analysis for a ticker"""
    try:
        ticker = ticker.upper().strip()
        limit = int(request.args.get('limit', 30))
        
        supabase_client = get_supabase_client()
        if not supabase_client:
            return jsonify({
                'success': False,
                'error': 'Database connection unavailable'
            }), 503
        
        result = supabase_client.supabase.table("signal_analysis")\
            .select("*")\
            .eq("ticker", ticker)\
            .order("analysis_date", desc=True)\
            .limit(limit)\
            .execute()
        
        return jsonify({
            'success': True,
            'data': result.data if result.data else []
        })
    except Exception as e:
        logger.error(f"Error fetching signal history for {ticker}: {e}", exc_info=True)
        return jsonify({
            'success': False,
            'error': str(e)
        }), 500
