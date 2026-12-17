-- Table: etf_detected_changes
-- Flow-adjusted ETF holding changes detected by ETF Watchtower (single source of truth
-- for AI group analysis, queue discovery, and chat context).
CREATE TABLE IF NOT EXISTS etf_detected_changes (
    date DATE NOT NULL,
    etf_ticker TEXT NOT NULL,
    holding_ticker TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('new', 'removed', 'residual')),
    action TEXT NOT NULL CHECK (action IN ('BUY', 'SELL')),
    shares_before NUMERIC,
    shares_after NUMERIC,
    share_change NUMERIC,
    percent_change NUMERIC,
    residual_shares NUMERIC,
    residual_pct NUMERIC,
    flow_pct NUMERIC,
    is_active_fund BOOLEAN NOT NULL,
    created_at TIMESTAMPTZ DEFAULT now(),
    PRIMARY KEY (date, etf_ticker, holding_ticker)
);

CREATE INDEX IF NOT EXISTS idx_etf_detected_changes_holding_date
    ON etf_detected_changes (holding_ticker, date);
