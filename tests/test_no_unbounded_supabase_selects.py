"""Static guard against unbounded Supabase/PostgREST .select()...execute() chains.

Supabase REST (PostgREST) silently caps responses at 1,000 rows regardless of
``.limit()`` or ``.range()`` size. Any full-table or large filtered read in
production code must use ``web_dashboard.supabase_pagination.fetch_all_rows``
(ordered by a unique column / tie-breaker) or explicit ``.range()`` / ``.limit()``
/ ``.single()`` / ``.maybe_single()`` / ``count=..., head=True``.

If this test fails on a new query:
  1. If the table/filter can exceed 1,000 rows, switch to ``fetch_all_rows``
     with ``order="id"`` (or ``order=<col>, order_secondary="id"``).
  2. If it is genuinely bounded (PK lookup, small config table, narrow window),
     add ``"<rel_path>:<func>": "<one-line reason>"`` to ``ALLOWLIST`` below.

One-off CLI/diagnostic directories (``scripts/``, ``web_dashboard/scripts/``,
``web_dashboard/debug/``, ``web_dashboard/test_files/``,
``web_dashboard/examples/``) are excluded here; see the audit report for them.
Scripts that production runs are listed in ``PRODUCTION_SCRIPTS`` and are checked.
"""

from __future__ import annotations

import ast
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]

SKIP_DIRS = {
    "venv",
    ".venv",
    "node_modules",
    "__pycache__",
    ".git",
    "archive",
    "deprecated",
    "backups",
    "graphify-out",
    "dist",
    "build",
}

EXCLUDED_PREFIXES = (
    "web_dashboard/scripts/",
    "web_dashboard/debug/",
    "web_dashboard/test_files/",
    "web_dashboard/examples/",
    "scripts/",
)

# Files under EXCLUDED_PREFIXES that the scheduler or the web app runs in production.
PRODUCTION_SCRIPTS = {
    "web_dashboard/scripts/analyze_congress_trades_batch.py",
    "web_dashboard/scripts/backfill_congress_sessions.py",
    "web_dashboard/scripts/seed_congress_trades.py",
}

EXCLUDED_FILES = {
    "migrate_to_relational.py",
    "simple_verify.py",
    "test_auth_header.py",
    "web_dashboard/supabase_pagination.py",
}

# Explicit allowlist of SAFE unbounded .select()...execute() chains in runtime
# code, keyed by "<repo-relative-path>:<qualname>".
ALLOWLIST: dict[str, str] = {
    "data/repositories/supabase_repository.py:SupabaseRepository.ensure_ticker_in_securities": 'PK lookup on `securities` by single ticker (<=1 row)',
    "trading_script.py:run_portfolio_workflow": 'Fund contributions (small table; filters: eq(fund))',
    "utils/job_tracking.py:add_to_retry_queue": 'Small active retry queue `job_retry_queue` (filters: eq(entity_id), eq(entity_type), eq(job_name), eq(target_date), in_(status))',
    "utils/job_tracking.py:cleanup_stale_running_jobs": 'Currently running/recent `job_executions` (filters: eq(status), lt(started_at))',
    "utils/job_tracking.py:get_incomplete_jobs": 'Narrowly scoped `job_executions` status check (filters: eq(job_name), gte(target_date), in_(status))',
    "utils/job_tracking.py:get_running_ai_job": 'Currently running/recent `job_executions` (filters: eq(status), in_(job_name))',
    "utils/job_tracking.py:is_job_completed": 'Currently running/recent `job_executions` (filters: eq(fund_name), eq(job_name), eq(status), eq(target_date), or_(fund_name.is.null,fund_name.eq.))',
    "utils/job_tracking.py:mark_retrying": 'Small active retry queue `job_retry_queue` (filters: eq(entity_id), eq(entity_type), eq(job_name), eq(status), eq(target_date))',
    "web_dashboard/_check_si_november.py:show_november": 'One-off dev/setup/migration script (benchmark_data, filters: eq(ticker), gte(date), lte(date))',
    "web_dashboard/action_queue_service.py:_resolve_dashboard_alert_policy": 'Small config table `funds` (~dozens of rows; filters: none)',
    "web_dashboard/action_queue_service.py:build_action_queue_items": 'Chunked/bounded `.in_(ticker)` lookup on `securities` PK (<<1,000)',
    "web_dashboard/admin_utils.py:get_cached_contributors": 'Small table `contributors` (fund investors/contributors; filters: none)',
    "web_dashboard/advise_stance_service.py:get_supported_funds": 'Small config table `funds` (~dozens of rows; filters: eq(is_production))',
    "web_dashboard/ai_assistant_candidates.py:_sectors_for_tickers": 'Chunked/bounded `.in_(ticker)` lookup on `securities` PK (<<1,000)',
    "web_dashboard/ai_assistant_tools.py:_sectors_for_tickers": 'Chunked/bounded `.in_(ticker)` lookup on `securities` PK (<<1,000)',
    "web_dashboard/ai_skip_list_manager.py:AISkipListManager.clear_entries_matching": 'Small metadata table `ai_analysis_skip_list` (filters: ilike(reason))',
    "web_dashboard/ai_skip_list_manager.py:AISkipListManager.get_skip_list": 'Small metadata table `ai_analysis_skip_list` (filters: none)',
    "web_dashboard/ai_skip_list_manager.py:AISkipListManager.record_failure": 'Small metadata table `ai_analysis_skip_list` (filters: eq(ticker))',
    "web_dashboard/ai_skip_list_manager.py:AISkipListManager.should_skip": 'Small metadata table `ai_analysis_skip_list` (filters: eq(ticker))',
    "web_dashboard/app.py:api_analyze_congress_trades": 'Bounded `.in_(id)` lookup on `congress_trades_enriched` (filters: in_(id))',
    "web_dashboard/app.py:api_congress_trades_preview_context": 'Bounded `.in_(id)` lookup on `congress_trades_enriched` (filters: in_(id))',
    "web_dashboard/app.py:api_contributors": 'Small table `contributor_ownership` (fund investors/contributors; filters: eq(fund))',
    "web_dashboard/app.py:get_company_names_map_cached.fetch_batch": 'Chunked/bounded `.in_(ticker)` lookup on `securities` PK (<<1,000)',
    "web_dashboard/app.py:logs_debug": 'Small user-metadata table `user_profiles` (filters: eq(user_id))',
    "web_dashboard/backfill_preconverted_values.py:backfill_preconverted_values": 'One-off setup/migration script (portfolio_positions); count-only query',
    "web_dashboard/check_contributors.py:check_chimera_contributors": 'One-off dev/setup/migration script (contributor_ownership/fund_contributions, filters: eq(fund))',
    "web_dashboard/clear_old_analysis.py:main": 'One-off script (congress_trades); uses only the exact count',
    "web_dashboard/confluence_service.py:_production_fund_names": 'Small config table `funds` (~dozens of rows; filters: eq(is_production))',
    "web_dashboard/etf_group_analysis.py:ETFGroupAnalysisService.get_etf_metadata": 'PK lookup on `securities` by single ticker (<=1 row)',
    "web_dashboard/flask_data_utils.py:get_fund_thesis_data_flask": 'Small table `fund_thesis_with_pillars` (at most 1 thesis per fund; filters: eq(fund))',
    "web_dashboard/flask_data_utils.py:get_individual_holdings_performance_flask": 'Chunked/bounded `.in_(ticker)` lookup on `securities` PK (<<1,000)',
    "web_dashboard/flask_data_utils.py:get_investor_count_flask": 'Small table `fund_contributor_summary` (fund investors/contributors; filters: eq(fund))',
    "web_dashboard/meta_analysis_service.py:TickerMetaAnalysisService._production_held_tickers": 'Small config table `funds` (~dozens of rows; filters: eq(is_production))',
    "web_dashboard/migrate.py:main": 'One-off dev/setup/migration script (cash_balances, filters: none)',
    "web_dashboard/migrate_thesis_to_supabase.py:migrate_thesis_to_supabase": 'One-off dev/setup/migration script (fund_thesis, filters: eq(fund))',
    "web_dashboard/migrate_thesis_to_supabase.py:verify_migration": 'One-off dev/setup/migration script (fund_thesis, filters: none)',
    "web_dashboard/outbound_newsletter_pipeline.py:list_due_subscriptions": 'Small user-metadata table `user_newsletter_subscriptions` (filters: eq(cadence), eq(is_active), eq(newsletter_type_id))',
    "web_dashboard/portfolio_metrics.py:get_user_investment_metrics": 'Bounded read on contributor_access/contributors (filters: eq(user_id), in_(id))',
    "web_dashboard/portfolio_summary_math.py:query_latest_fx_rates": '30-day window of `exchange_rates` for a few currencies (<<1,000)',
    "web_dashboard/research_domain_health.py:DomainHealthTracker.get_unhealthy_domains": 'Small domain-health table `research_domain_health` (filters: gte(consecutive_failures))',
    "web_dashboard/research_domain_health.py:DomainHealthTracker.record_failure": 'Small domain-health table `research_domain_health` (filters: eq(domain))',
    "web_dashboard/research_domain_health.py:DomainHealthTracker.record_success": 'Small domain-health table `research_domain_health` (filters: eq(domain))',
    "web_dashboard/research_domain_health.py:DomainHealthTracker.should_auto_blacklist": 'Small domain-health table `research_domain_health` (filters: eq(domain))',
    "web_dashboard/routes/admin_routes.py:api_add_contribution": 'Bounded read on contributors/funds (filters: eq(email), eq(id), eq(name))',
    "web_dashboard/routes/admin_routes.py:api_admin_contributor_access": 'Small table `contributor_access` (fund investors/contributors; filters: none)',
    "web_dashboard/routes/admin_routes.py:api_admin_contributor_contributions": 'Bounded read on contributors/fund_contributions (filters: eq(contributor), eq(contributor_id), eq(id))',
    "web_dashboard/routes/admin_routes.py:api_admin_merge_contributors": 'Small table `contributors` (fund investors/contributors; filters: eq(id))',
    "web_dashboard/routes/admin_routes.py:api_admin_update_contributor": 'Small table `contributors` (fund investors/contributors; filters: eq(id))',
    "web_dashboard/routes/admin_routes.py:api_delete_trade": 'PK lookup on `trade_log` by single id (<=1 row)',
    "web_dashboard/routes/admin_routes.py:api_get_ai_settings": 'Small config table `system_settings` (filters: none)',
    "web_dashboard/routes/admin_routes.py:api_get_blacklist": 'Small domain-health table `research_domain_health` (filters: eq(auto_blacklisted))',
    "web_dashboard/routes/admin_routes.py:api_get_contributions": 'Fund contributions (small table; filters: eq(contribution_type), eq(fund), ilike(contributor))',
    "web_dashboard/routes/admin_routes.py:api_scheduler_ai_activity": 'Currently running/recent `job_executions` (filters: eq(status), in_(job_name))',
    "web_dashboard/routes/admin_routes.py:api_update_security_metadata": 'PK lookup on `securities` by single ticker (<=1 row)',
    "web_dashboard/routes/admin_routes.py:api_update_trade": 'PK lookup on `trade_log` by single id (<=1 row)',
    "web_dashboard/routes/admin_routes.py:remove_closed_position_from_watchlist": 'Active watchlist rows per fund/ticker (<<1,000; filters: eq(is_active), eq(ticker))',
    "web_dashboard/routes/dashboard_routes.py:get_movers_data": 'Chunked/bounded `.in_(ticker)` lookup on `securities` PK (<<1,000)',
    "web_dashboard/routes/etf_routes.py:_load_symbol_aliases": 'Small metadata table `ticker_symbol_aliases` (filters: in_(ticker))',
    "web_dashboard/routes/etf_routes.py:check_etf_ownership": 'Current snapshot view `latest_positions` (1 row per held ticker; filters: eq(ticker), gt(shares))',
    "web_dashboard/routes/etf_routes.py:get_all_holdings": 'Current snapshot view `latest_positions` (1 row per held ticker; filters: eq(fund), gt(shares), in_(fund))',
    "web_dashboard/routes/etf_routes.py:get_available_etfs": 'Chunked/bounded `.in_(ticker)` lookup on `securities` PK (<<1,000)',
    "web_dashboard/routes/etf_routes.py:get_holdings_changes": 'Single-date `portfolio_positions` snapshot (filters: eq(date), eq(fund), gt(shares), in_(fund))',
    "web_dashboard/routes/fund_routes.py:create_fund": 'Small config table `funds` (~dozens of rows; filters: eq(name))',
    "web_dashboard/routes/fund_routes.py:get_fund_cash_balances": 'Bounded read on cash_balances/funds (filters: eq(fund), eq(name))',
    "web_dashboard/routes/fund_routes.py:put_fund_cash_balances": 'Small config table `funds` (~dozens of rows; filters: eq(name))',
    "web_dashboard/routes/fund_routes.py:refresh_ticker_metadata": 'PK lookup on `securities` by single ticker (<=1 row)',
    "web_dashboard/routes/fund_routes.py:rename_fund": 'Small config table `funds` (~dozens of rows; filters: eq(name))',
    "web_dashboard/routes/fund_routes.py:wipe_fund_data": 'Small config table `funds` (~dozens of rows; filters: eq(name))',
    "web_dashboard/routes/research_routes.py:reanalyze_article_flask": 'Bounded read on funds/latest_positions (filters: eq(is_production), in_(fund))',
    "web_dashboard/routes/signals_routes.py:api_analyze_ticker": 'PK lookup on `securities` by single ticker (<=1 row)',
    "web_dashboard/routes/signals_routes.py:get_cached_watchlist_signals": 'PK lookup on `securities` by single ticker (<=1 row)',
    "web_dashboard/routes/social_sentiment_routes.py:api_latest_sentiment": 'Chunked/bounded `.in_(ticker)` lookup on `securities` PK (<<1,000)',
    "web_dashboard/scheduler/ai_task_workers.py:_production_holdings_tickers": 'Bounded read on funds/latest_positions (filters: eq(is_production), in_(fund))',
    "web_dashboard/scheduler/backfill.py:startup_backfill_check": 'Small config table `funds` (~dozens of rows; filters: eq(is_production))',
    "web_dashboard/scheduler/backfill.py:startup_performance_metrics_backfill": 'Bounded read on funds/performance_metrics (filters: eq(fund), eq(is_production), gte(date))',
    "web_dashboard/scheduler/jobs.py:cleanup_test_funds_job": 'Small table `fund_thesis` (at most 1 thesis per fund; filters: eq(fund))',
    "web_dashboard/scheduler/jobs_daily_backup.py:_list_active_funds": 'Small config table `funds` (~dozens of rows; filters: eq(is_production))',
    "web_dashboard/scheduler/jobs_dashboard_research.py:action_queue_ai_review_job": 'Small config table `funds` (~dozens of rows; filters: eq(is_production))',
    "web_dashboard/scheduler/jobs_dilution_watch.py:_production_fund_names": 'Small config table `funds` (~dozens of rows; filters: eq(is_production))',
    "web_dashboard/scheduler/jobs_dividends.py:get_fund_type": 'Small config table `funds` (~dozens of rows; filters: eq(name))',
    "web_dashboard/scheduler/jobs_dividends.py:load_funds_metadata": 'Small config table `funds` (~dozens of rows; filters: none)',
    "web_dashboard/scheduler/jobs_etf_analysis.py:etf_group_analysis_job": 'Currently running/recent `job_executions` (filters: eq(job_name), eq(status))',
    "web_dashboard/scheduler/jobs_metrics.py:_process_performance_metrics_for_date": 'Bounded `performance_metrics` window (<=90 days/fund or single date; filters: eq(date), in_(fund))',
    "web_dashboard/scheduler/jobs_portfolio.py:_ensure_securities_exist": 'Chunked/bounded `.in_(ticker)` lookup on `securities` PK (<<1,000)',
    "web_dashboard/scheduler/jobs_portfolio.py:backfill_portfolio_prices_range": 'Small config table `funds` (~dozens of rows; filters: eq(is_production))',
    "web_dashboard/scheduler/jobs_portfolio.py:update_portfolio_prices_job": 'Small config table `funds` (~dozens of rows; filters: eq(is_production))',
    "web_dashboard/scheduler/jobs_research.py:ticker_research_job": 'Bounded read on funds/latest_positions/securities (filters: eq(is_production), in_(fund), in_(ticker))',
    "web_dashboard/scheduler/jobs_retry.py:process_retry_queue_job": 'Currently running/recent `job_executions` (filters: eq(status), in_(job_name))',
    "web_dashboard/scheduler/jobs_sec_filings.py:_production_fund_names": 'Small config table `funds` (~dozens of rows; filters: eq(is_production))',
    "web_dashboard/scheduler/jobs_sector_meta_analysis.py:sector_meta_analysis_job": 'Currently running/recent `job_executions` (filters: eq(job_name), eq(status))',
    "web_dashboard/scheduler/jobs_signals.py:_find_fundamental_gaps": 'Chunked/bounded `.in_(ticker)` lookup on `securities` PK (<<1,000)',
    "web_dashboard/scheduler/jobs_signals.py:_load_fetch_skips": 'Small metadata table `fundamentals_fetch_skips` (filters: in_(ticker))',
    "web_dashboard/scheduler/jobs_signals.py:_resolve_global_alert_policy": 'Small config table `funds` (~dozens of rows; filters: none)',
    "web_dashboard/scheduler/jobs_signals.py:signal_scan_job": 'Chunked/bounded `.in_(ticker)` lookup on `securities` PK (<<1,000)',
    "web_dashboard/scheduler/jobs_symbol_articles.py:symbol_article_scraper_job": 'Bounded read on funds/latest_positions (filters: eq(is_production), in_(fund))',
    "web_dashboard/scheduler/jobs_ticker_analysis.py:ticker_analysis_job": 'Currently running/recent `job_executions` (filters: eq(job_name), eq(status))',
    "web_dashboard/scheduler/jobs_ticker_meta_analysis.py:ticker_meta_analysis_job": 'Currently running/recent `job_executions` (filters: eq(job_name), eq(status))',
    "web_dashboard/scheduler/jobs_watchdog.py:detect_recent_failed_jobs": 'Bounded read on job_executions/job_retry_queue (filters: eq(entity_id), eq(entity_type), eq(job_name), eq(status), eq(target_date), gte(completed_at), in_(status))',
    "web_dashboard/scheduler/jobs_watchdog.py:detect_stale_running_jobs": 'Currently running/recent `job_executions` (filters: eq(status), lt(started_at))',
    "web_dashboard/scheduler/jobs_watchdog.py:validate_critical_jobs": 'Small config table `funds` (~dozens of rows; filters: eq(is_production))',
    "web_dashboard/scheduler/jobs_yahoo_sedi_insiders.py:_production_fund_names": 'Small config table `funds` (~dozens of rows; filters: eq(is_production))',
    "web_dashboard/scheduler/jobs_yt.py:production_holdings": 'Bounded read on funds/latest_positions (filters: eq(is_production), in_(fund))',
    "web_dashboard/scheduler/jobs_yt_sweep.py:holdings_rows": 'Bounded read on funds/latest_positions/securities (filters: eq(is_production), in_(fund), in_(ticker))',
    "web_dashboard/scheduler/scheduler_core.py:cleanup_stale_running_jobs": 'Currently running/recent `job_executions` (filters: eq(status))',
    "web_dashboard/scheduler/scheduler_core.py:get_all_jobs_status_batched": 'Currently running/recent `job_executions` (filters: eq(status), in_(job_name))',
    "web_dashboard/scheduler/thesis_update_job.py:get_positions_with_metadata": 'Bounded read on portfolio_positions/securities (filters: eq(date), eq(fund), in_(ticker))',
    "web_dashboard/scheduler/thesis_update_job.py:save_thesis": 'Small table `fund_thesis` (at most 1 thesis per fund; filters: eq(fund))',
    "web_dashboard/scheduler/thesis_update_job.py:thesis_update_job": 'Small config table `funds` (~dozens of rows; filters: eq(is_production))',
    "web_dashboard/search_utils.py:get_company_name_from_db": 'PK lookup on `securities` by single ticker (<=1 row)',
    "web_dashboard/settings.py:get_all_system_settings": 'Small config table `system_settings` (filters: none)',
    "web_dashboard/settings.py:get_system_setting": 'Small config table `system_settings` (filters: eq(key))',
    "web_dashboard/setup_admin.py:assign_all_funds": 'One-off dev/setup/migration script (portfolio_positions/user_funds/user_profiles, filters: eq(email), eq(fund_name), eq(user_id))',
    "web_dashboard/setup_admin.py:make_user_admin": 'One-off dev/setup/migration script (user_profiles, filters: eq(email))',
    "web_dashboard/setup_test_accounts.py:get_available_funds": 'One-off dev/setup/migration script (portfolio_positions, filters: none)',
    "web_dashboard/signals/etf_lookthrough_loader.py:_fetch_securities_by_tickers": 'Chunked/bounded `.in_(ticker)` lookup on `securities` PK (<<1,000)',
    "web_dashboard/social_service.py:SocialSentimentService._lookup_company_info": 'PK lookup on `securities` by single ticker (<=1 row)',
    "web_dashboard/split_guard.py:_recorded_ex_dates": 'Small metadata table `corporate_actions` (filters: eq(action_type), eq(fund))',
    "web_dashboard/split_guard.py:main": 'Small config table `funds` (~dozens of rows; filters: none)',
    "web_dashboard/supabase_client.py:SupabaseClient.ensure_ticker_in_securities": 'PK lookup on `securities` by single ticker (<=1 row)',
    "web_dashboard/supabase_client.py:SupabaseClient.get_cash_balances": 'Small table `cash_balances` (<= a few currencies per fund; filters: eq(fund))',
    "web_dashboard/ticker_analysis_service.py:TickerAnalysisService._get_fundamentals": 'PK lookup on `securities` by single ticker (<=1 row)',
    "web_dashboard/ticker_analysis_service.py:TickerAnalysisService.get_tickers_to_analyze": 'Bounded read on ai_analysis_queue/funds (filters: eq(analysis_type), eq(is_production), eq(status), gte(priority))',
    "web_dashboard/ticker_utils.py:_fetch_basic_info": 'PK lookup on `securities` by single ticker (<=1 row)',
    "web_dashboard/ui_ai_summary_service.py:list_production_fund_names": 'Small config table `funds` (~dozens of rows; filters: eq(is_production))',
    "web_dashboard/utils/background_rebuild.py:find_running_rebuild_jobs": 'Currently running/recent `job_executions` (filters: eq(fund_name), eq(job_name), eq(status))',
    "web_dashboard/utils/background_rebuild.py:get_job_status": 'PK lookup on `job_executions` by single id (<=1 row)',
    "web_dashboard/utils/company_description.py:ensure_company_description": 'PK lookup on `securities` by single ticker (<=1 row)',
    "web_dashboard/utils/congress_trade_quality.py:_fetch_candidate_trades": 'Narrowly scoped `congress_trades` duplicate/candidate lookup (filters: eq(politician_id), eq(ticker), eq(transaction_date), eq(type), in_(id))',
    "web_dashboard/utils/congress_trade_quality.py:_resolve_bioguide_map": 'Chunked `.in_(bioguide_id)` lookup on `politicians` unique key',
    "web_dashboard/utils/politician_mapping.py:update_trade_politician_names": 'Count-only query on congress_trades (filters: eq(politician))',
    "web_dashboard/utils/rebuild_from_date.py:_check_job_cancelled": 'PK lookup on `job_executions` by single id (<=1 row)',
    "web_dashboard/utils/rebuild_from_date.py:rebuild_fund_from_date": 'Count-only query on performance_metrics/portfolio_positions (filters: eq(fund), gte(date))',
    "web_dashboard/scripts/analyze_congress_trades_batch.py:_fetch_politician_committees": 'Committee seats of one politician (filters: eq(politician_id))',
    "web_dashboard/scripts/analyze_congress_trades_batch.py:analyze_session": 'Chunked `.in_(id)` lookup on `congress_trades_enriched` (50 per chunk)',
    "web_dashboard/scripts/analyze_congress_trades_batch.py:get_trade_context": 'PK lookup on `securities` by single ticker (<=1 row)',
    "web_dashboard/scripts/analyze_congress_trades_batch.py:prefetch_securities_batch": 'Chunked `.in_(ticker)` lookup on `securities` PK (50 per chunk)',
    "web_dashboard/utils/session_manager.py:get_session_trades": 'Bounded `.in_(id)` lookup on `congress_trades_enriched` (filters: in_(id))',
    "web_dashboard/watchlist_access.py:_batch_queue_status": 'Active pending/leased queue items (deduped or priority>=1000; filters: eq(analysis_type), eq(status), in_(analysis_type), in_(status), in_(target_key))',
    "web_dashboard/watchlist_access.py:get_active_watchlist_rows": 'Active watchlist rows per fund/ticker (<<1,000; filters: eq(fund), eq(is_active))',
    "web_dashboard/watchlist_access.py:list_watchlist_for_fund": 'Active watchlist rows per fund/ticker (<<1,000; filters: eq(fund), eq(is_active))',
}


def _iter_runtime_files() -> list[Path]:
    files: list[Path] = []
    for p in sorted(REPO_ROOT.glob("*.py")):
        rel = p.relative_to(REPO_ROOT).as_posix()
        if rel not in EXCLUDED_FILES:
            files.append(p)
    for top in ("web_dashboard", "utils", "data", "portfolio", "financial"):
        root = REPO_ROOT / top
        if not root.exists():
            continue
        for p in sorted(root.rglob("*.py")):
            if any(part in SKIP_DIRS for part in p.parts):
                continue
            rel = p.relative_to(REPO_ROOT).as_posix()
            if rel in EXCLUDED_FILES:
                continue
            if rel.startswith(EXCLUDED_PREFIXES) and rel not in PRODUCTION_SCRIPTS:
                continue
            files.append(p)
    return files


def _skip_not(node: ast.expr) -> ast.expr:
    """Step over ``.not_``: a property inside a query chain, not a call."""
    if isinstance(node, ast.Attribute) and node.attr == "not_":
        return node.value
    return node


def _extract_chain(call_node: ast.Call) -> list[tuple[str, ast.Call]]:
    chain: list[tuple[str, ast.Call]] = []
    cur: ast.expr = call_node
    while isinstance(cur, ast.Call) and isinstance(cur.func, ast.Attribute):
        chain.append((cur.func.attr, cur))
        cur = _skip_not(cur.func.value)
    chain.reverse()
    return chain


def _const_str(node: ast.expr | None) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


def _base_var(node: ast.expr) -> str | None:
    cur = node
    while isinstance(cur, ast.Call) and isinstance(cur.func, ast.Attribute):
        cur = _skip_not(cur.func.value)
    return cur.id if isinstance(cur, ast.Name) else None


def _chain_info(chain: list[tuple[str, ast.Call]]) -> dict:
    info: dict = {
        "methods": [m for m, _ in chain],
        "table": None,
        "has_select": False,
        "has_table": False,
        "has_write": False,
        "has_bound": False,
        "has_count": False,
        "has_head": False,
        "limit_val": None,
    }
    for m, c in chain:
        if m in ("table", "from_"):
            info["has_table"] = True
            if c.args:
                info["table"] = _const_str(c.args[0]) or ast.unparse(c.args[0])
        elif m in ("insert", "upsert", "update", "delete", "rpc"):
            info["has_write"] = True
        elif m == "select":
            info["has_select"] = True
            for kw in c.keywords:
                if kw.arg == "count" and not (
                    isinstance(kw.value, ast.Constant) and kw.value.value is None
                ):
                    info["has_count"] = True
                if kw.arg == "head" and isinstance(kw.value, ast.Constant) and kw.value.value is True:
                    info["has_head"] = True
        elif m in ("range", "single", "maybe_single"):
            info["has_bound"] = True
        elif m == "limit":
            info["has_bound"] = True
            if c.args and isinstance(c.args[0], ast.Constant) and isinstance(c.args[0].value, int):
                info["limit_val"] = c.args[0].value
    return info


def _merge(prev: dict, info: dict) -> dict:
    merged = dict(prev)
    if info["table"]:
        merged["table"] = info["table"]
    for flag in ("has_select", "has_table", "has_write", "has_bound", "has_count", "has_head"):
        merged[flag] = prev[flag] or info[flag]
    if info["limit_val"] is not None:
        merged["limit_val"] = info["limit_val"]
    return merged


def _scan_repo() -> tuple[list[tuple[str, int, str | None]], list[tuple[str, int, str | None, int]]]:
    """Return (unbounded_selects, limits_over_1000)."""
    unbounded: list[tuple[str, int, str | None]] = []
    over_limit: list[tuple[str, int, str | None, int]] = []

    for path in _iter_runtime_files():
        rel = path.relative_to(REPO_ROOT).as_posix()
        src = path.read_text(encoding="utf-8", errors="replace")
        tree = ast.parse(src, filename=str(path))

        class _Visitor(ast.NodeVisitor):
            def __init__(self) -> None:
                self.scope: list[str] = []
                self.env_stack: list[dict[str, dict]] = [{}]

            def _key(self) -> str:
                func = ".".join(self.scope) if self.scope else "<module>"
                return f"{rel}:{func}"

            def visit_ClassDef(self, node: ast.ClassDef) -> None:
                self.scope.append(node.name)
                self.generic_visit(node)
                self.scope.pop()

            def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
                self.scope.append(node.name)
                self.env_stack.append({})
                self.generic_visit(node)
                self.env_stack.pop()
                self.scope.pop()

            visit_AsyncFunctionDef = visit_FunctionDef

            def visit_Assign(self, node: ast.Assign) -> None:
                if (
                    isinstance(node.value, ast.Call)
                    and len(node.targets) == 1
                    and isinstance(node.targets[0], ast.Name)
                ):
                    info = _chain_info(_extract_chain(node.value))
                    base = _base_var(node.value)
                    env = self.env_stack[-1]
                    if base and base in env:
                        merged = _merge(env[base], info)
                    elif info["has_table"] and info["has_select"] and not info["has_write"]:
                        merged = info
                    else:
                        merged = None
                    if merged is not None and "execute" not in info["methods"]:
                        env[node.targets[0].id] = merged
                self.generic_visit(node)

            def visit_Call(self, node: ast.Call) -> None:
                if isinstance(node.func, ast.Attribute) and node.func.attr == "execute":
                    info = _chain_info(_extract_chain(node))
                    base = _base_var(node)
                    env = self.env_stack[-1]
                    if base and base in env:
                        info = _merge(env[base], info)
                    if info["has_table"] and info["has_select"] and not info["has_write"]:
                        if info["limit_val"] is not None and info["limit_val"] > 1000:
                            over_limit.append((self._key(), node.lineno, info["table"], info["limit_val"]))
                        if not info["has_bound"] and not (info["has_count"] and info["has_head"]):
                            unbounded.append((self._key(), node.lineno, info["table"]))
                self.generic_visit(node)

        _Visitor().visit(tree)

    return unbounded, over_limit


def test_no_unbounded_supabase_selects() -> None:
    unbounded, over_limit = _scan_repo()

    violations = [
        f"  {key} (line {line}, table={table})"
        for key, line, table in unbounded
        if key not in ALLOWLIST
    ]
    assert not violations, (
        "Found unbounded Supabase .select()...execute() queries (PostgREST caps at 1,000 rows).\n"
        "Use web_dashboard.supabase_pagination.fetch_all_rows with a unique order column,\n"
        "or add a justified entry to ALLOWLIST if the result set is strictly < 1,000 rows:\n"
        + "\n".join(violations)
    )

    limit_violations = [
        f"  {key} (line {line}, table={table}, limit={lim})"
        for key, line, table, lim in over_limit
    ]
    assert not limit_violations, (
        "Found Supabase .limit(N) with N > 1000 (PostgREST silently caps at 1,000 rows).\n"
        "Use fetch_all_rows instead:\n" + "\n".join(limit_violations)
    )


def test_unbounded_select_allowlist_has_no_stale_entries() -> None:
    unbounded, _ = _scan_repo()
    seen_keys = {key for key, _, _ in unbounded}
    stale = sorted(set(ALLOWLIST) - seen_keys)
    assert not stale, (
        "Remove stale entries from ALLOWLIST in tests/test_no_unbounded_supabase_selects.py:\n"
        + "\n".join(f"  {k}" for k in stale)
    )


# Provably tiny tables/views (<< 1,000 rows) where unordered fetch_all_rows
# cannot cross a page boundary.
SMALL_TABLES_ORDER_OPTIONAL: set[str] = {
    "funds",
    "cash_balances",
    "watched_tickers_v2",
    "latest_positions",
    "system_settings",
    "fund_thesis",
    "fund_thesis_pillars",
    "contributors",
    "contributor_access",
    "user_profiles",
    "user_funds",
    "ai_analysis_skip_list",
    "research_domain_health",
}


def test_fetch_all_rows_specifies_order_for_large_tables() -> None:
    """Range paging without ORDER BY can skip or duplicate rows at page boundaries."""
    violations: list[str] = []
    for path in _iter_runtime_files():
        rel = path.relative_to(REPO_ROOT).as_posix()
        src = path.read_text(encoding="utf-8", errors="replace")
        tree = ast.parse(src, filename=str(path))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            is_far = (isinstance(node.func, ast.Name) and node.func.id == "fetch_all_rows") or (
                isinstance(node.func, ast.Attribute) and node.func.attr == "fetch_all_rows"
            )
            if not is_far:
                continue
            table = _const_str(node.args[1]) if len(node.args) > 1 else None
            has_order = False
            for kw in node.keywords:
                if kw.arg == "table":
                    table = _const_str(kw.value) or ast.unparse(kw.value)
                elif kw.arg == "order" and not (
                    isinstance(kw.value, ast.Constant) and kw.value.value is None
                ):
                    has_order = True
            if not has_order and (table is None or table not in SMALL_TABLES_ORDER_OPTIONAL):
                violations.append(f"  {rel}:{node.lineno} (table={table})")
    assert not violations, (
        "Found fetch_all_rows() calls without order= on non-tiny tables.\n"
        "Pass order='id' (or order=<col>, order_secondary='id') for stable pagination:\n"
        + "\n".join(violations)
    )


def test_chain_walk_sees_queries_that_use_not() -> None:
    call = ast.parse('c.table("t").select("id").not_.is_("x", "null").execute()', mode="eval").body
    assert isinstance(call, ast.Call)
    info = _chain_info(_extract_chain(call))
    assert info["table"] == "t"
    assert info["has_select"]
    assert not info["has_bound"]
