#!/usr/bin/env python3
"""
ETF Group Analysis Service
==========================

Analyzes ETF holdings changes as a group for one date.
Generates research articles with AI analysis.
"""

import json
import re
import logging
from typing import List, Dict, Optional, Any
from collections.abc import Sequence
from datetime import datetime, timezone

from etf_article_sector_infer import resolve_sector_for_etf_analysis_article
from supabase_client import SupabaseClient
from ollama_client import OllamaClient, collect_with_summary_model_chain
from research_repository import ResearchRepository
from settings import get_summarizing_model

# ETF Names (copied from scheduler.jobs_etf_watchtower to avoid circular import)
ETF_NAMES = {
    "ARKK": "ARK Innovation ETF",
    "ARKQ": "ARK Autonomous Technology & Robotics ETF",
    "ARKW": "ARK Next Generation Internet ETF",
    "ARKG": "ARK Genomic Revolution ETF",
    "ARKF": "ARK Fintech Innovation ETF",
    "ARKX": "ARK Space Exploration & Innovation ETF",
    "IZRL": "ARK Israel Innovative Technology ETF",
    "PRNT": "The 3D Printing ETF",
    "IVV": "iShares Core S&P 500 ETF",
    "IWM": "iShares Russell 2000 ETF",
    "IWC": "iShares Micro-Cap ETF",
    "IWO": "iShares Russell 2000 Growth ETF",
}

logger = logging.getLogger(__name__)

# Helper to extract JSON from text (handles models that return extra text)
def extract_json(text: str) -> Optional[Dict[str, Any]]:
    """Extract first JSON block found in text using regex."""
    try:
        # First, try direct parse
        return json.loads(text.strip())
    except json.JSONDecodeError:
        try:
            # Find the first { and last }
            match = re.search(r'\{.*\}', text, re.DOTALL)
            if match:
                return json.loads(match.group(0))
        except:
            pass
    return None

class ETFGroupAnalysisService:
    """Analyze ETF holdings changes as a group for one date."""
    
    MAX_CHANGES_PER_PROMPT = 200  # Limit context size
    
    def __init__(self, ollama: OllamaClient, supabase: SupabaseClient, repo: ResearchRepository):
        """Initialize ETF group analysis service.
        
        Args:
            ollama: Ollama client for LLM analysis
            supabase: Supabase client for querying changes
            repo: Research repository for saving articles
        """
        self.ollama = ollama
        self.supabase = supabase
        self.repo = repo
    
    def get_changes_for_date(self, etf_ticker: str, date: datetime) -> List[Dict]:
        """Query Research DB ``etf_detected_changes`` for a specific ETF/date.

        Detected changes are written to Research Postgres by ETF Watchtower.
        """
        date_str = date.strftime("%Y-%m-%d")
        try:
            rows = self.repo.client.execute_query(
                """
                SELECT
                    date,
                    etf_ticker,
                    holding_ticker,
                    kind,
                    action,
                    shares_before,
                    shares_after,
                    share_change,
                    percent_change,
                    residual_shares,
                    residual_pct,
                    flow_pct,
                    is_active_fund
                FROM etf_detected_changes
                WHERE etf_ticker = %s AND date = %s
                ORDER BY ABS(COALESCE(residual_shares, share_change)) DESC
                """,
                (etf_ticker.upper(), date_str),
            )
            return list(rows or [])
        except Exception as e:
            logger.error("Error querying ETF changes for %s on %s: %s", etf_ticker, date_str, e)
            return []
    
    def format_changes_for_llm(self, changes: List[Dict]) -> str:
        """Format changes as a table for LLM input.
        
        Args:
            changes: List of change dictionaries
            
        Returns:
            Formatted string table
        """
        if not changes:
            return "No changes found."
        
        # Sort by absolute residual_shares (falling back to share_change) descending and truncate
        sorted_changes = sorted(
            changes,
            key=lambda x: abs(
                float(x.get('residual_shares') if x.get('residual_shares') is not None else x.get('share_change', 0))
            ),
            reverse=True,
        )
        truncated = sorted_changes[:self.MAX_CHANGES_PER_PROMPT]

        first = changes[0]
        flow_pct = float(first.get('flow_pct') or 0.0)
        is_active_fund = first.get('is_active_fund')

        lines = [
            f"Fund flow today: {flow_pct:+.2f}% (all holdings scaled by this; rows show changes beyond it)"
        ]
        if is_active_fund is False:
            lines.append("Index fund: rows show index additions and removals.")
        lines.append("")
        lines.append("| Ticker | Kind | Action | Shares Changed | % Change | Residual % |")
        lines.append("|--------|------|--------|----------------|----------|------------|")
        for c in truncated:
            ticker = c.get('holding_ticker', 'N/A')
            kind = c.get('kind', 'residual')
            action = c.get('action', 'N/A')
            share_change = float(c.get('share_change') or 0)
            percent_change = float(c.get('percent_change') or 0)
            residual_pct = float(
                c.get('residual_pct') if c.get('residual_pct') is not None else percent_change
            )
            lines.append(
                f"| {ticker} | {kind} | {action} | {share_change:,.0f} | {percent_change:.1f}% | {residual_pct:+.1f}% |"
            )
        
        if len(changes) > len(truncated):
            lines.append(f"\n*({len(changes) - len(truncated)} smaller changes omitted)*")
        
        return "\n".join(lines)
    
    def get_etf_metadata(self, etf_ticker: str) -> Optional[str]:
        """Get security metadata (description) from securities table.
        
        Note: description column stores ETF fund descriptions for ETFs
        and company business descriptions for stocks.
        
        Args:
            etf_ticker: ETF ticker symbol
            
        Returns:
            Fund description text (for ETFs) or company description (for stocks), or None
        """
        try:
            result = self.supabase.supabase.table('securities') \
                .select('description') \
                .eq('ticker', etf_ticker.upper()) \
                .execute()
            
            if result.data and result.data[0].get('description'):
                return result.data[0].get('description')
            return None
        except Exception as e:
            logger.warning(f"Error fetching ETF metadata for {etf_ticker}: {e}")
            return None
    
    def analyze_group(
        self,
        etf_ticker: str,
        date: datetime,
        *,
        model_override: str | None = None,
        model_chain_override: Sequence[str] | None = None,
    ) -> Optional[Dict]:
        """Analyze all changes for an ETF on a date.

        Args:
            etf_ticker: ETF ticker symbol
            date: Date to analyze
            model_override: Pin the requested model for this call (queue-bound
                workers pass the backend-bound model here).
            model_chain_override: Pin the fallback chain to a single model so
                cross-backend fallback happens via re-leasing the queue task,
                not inline. Default ``None`` preserves the legacy multi-model
                fallback used by the inline scheduler path. Matches the Q4a /
                Q4b extensions on ``TickerMetaAnalysisService.run_meta_analysis``
                / ``SectorMetaAnalysisService.run_sector_meta``.

        Returns:
            Analysis dictionary with sentiment, themes, etc., or None if no changes
        """
        changes = self.get_changes_for_date(etf_ticker, date)
        if not changes:
            logger.info(f"No changes found for {etf_ticker} on {date.strftime('%Y-%m-%d')}")
            return None
        
        logger.info(f"Analyzing {len(changes)} changes for {etf_ticker} on {date.strftime('%Y-%m-%d')}")
        
        # Format changes for LLM
        changes_table = self.format_changes_for_llm(changes)
        
        # Get ETF metadata
        description = self.get_etf_metadata(etf_ticker)
        
        # Format metadata for prompt (preserve line breaks)
        etf_context = ""
        if description:
            etf_context = "\n\n## ETF Fund Information\n"
            etf_context += f"{description}\n"
        else:
            logger.warning(f"ETF metadata missing for {etf_ticker}; using fallback description.")
            etf_context = "\n\n## ETF Fund Information\nNo description available.\n"
        
        # Get prompt from ai_prompts
        try:
            from ai_prompts import ETF_GROUP_ANALYSIS_PROMPT
            prompt = ETF_GROUP_ANALYSIS_PROMPT.format(
                etf_ticker=etf_ticker,
                etf_name=ETF_NAMES.get(etf_ticker, etf_ticker),
                date=date.strftime('%Y-%m-%d'),
                change_count=len(changes),
                changes_table=changes_table,
                etf_context=etf_context
            )
            try:
                from skill_loader import build_enhanced_prompt

                prompt_context = f"{changes_table}\n\n{etf_context}"
                prompt = build_enhanced_prompt(
                    prompt,
                    prompt_context,
                    "etf_analysis",
                    article_type="ETF Analysis",
                )
            except Exception as exc:
                logger.warning("Skill injection failed for ETF analysis prompt (falling back to base): %s", exc)
        except ImportError:
            logger.error("ETF_GROUP_ANALYSIS_PROMPT not found in ai_prompts.py")
            return None
        
        # Analyze with LLM
        model = (model_override or "").strip() or get_summarizing_model()
        system_prompt = "You are a financial analyst. Return ONLY valid JSON with the exact fields specified."

        try:
            full_response, model = collect_with_summary_model_chain(
                self.ollama,
                prompt=prompt,
                requested_model=model,
                stream=True,
                system_prompt=system_prompt,
                json_mode=True,
                temperature=0.1,
                response_ok=lambda s: extract_json(s) is not None,
                function_name="etf_group_analysis",
                audit_extra={"tickers_extracted": [etf_ticker]},
                model_chain_override=model_chain_override,
            )
            if not full_response:
                logger.error("ETF group LLM failed on all summarization models for %s", etf_ticker)
                return None

            response = extract_json(full_response)
            if not response:
                logger.error(f"Failed to parse JSON response for {etf_ticker}")
                return None

            hold_tickers = [c.get("holding_ticker") for c in changes[:10] if c.get("holding_ticker")]
            article_row = {
                "tickers": hold_tickers,
                "url": f"etf-analysis://{etf_ticker}/{date.strftime('%Y-%m-%d')}",
            }
            inferred_sector, sector_src = resolve_sector_for_etf_analysis_article(
                self.repo.client, self.supabase, article_row
            )

            # Save as research article
            article_id = self.repo.save_article(
                title=f"{etf_ticker} Holdings Analysis - {date.strftime('%Y-%m-%d')}",
                url=f"etf-analysis://{etf_ticker}/{date.strftime('%Y-%m-%d')}",  # Unique URL
                content=response.get('analysis', ''),
                summary=response.get('summary', ''),
                source="ETF AI Analysis",
                article_type="ETF Analysis",
                tickers=hold_tickers,
                sector=inferred_sector,
                sentiment=response.get('sentiment'),
                sentiment_score=response.get('sentiment_score'),
                published_at=date.replace(tzinfo=timezone.utc)
            )
            
            if article_id:
                logger.info(
                    "Saved ETF analysis article for %s on %s (sector=%r, sector_src=%s)",
                    etf_ticker,
                    date.strftime("%Y-%m-%d"),
                    inferred_sector,
                    sector_src,
                )
            else:
                logger.warning(f"Failed to save article for {etf_ticker}")
            
            return response
            
        except Exception as e:
            logger.error(f"Error analyzing ETF group {etf_ticker} on {date.strftime('%Y-%m-%d')}: {e}", exc_info=True)
            return None
