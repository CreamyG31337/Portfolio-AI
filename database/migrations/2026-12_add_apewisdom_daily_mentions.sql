-- Migration: Add apewisdom_daily_mentions table for ApeWisdom stock-subreddit snapshots
-- Date: 2026-12-17
-- Database: Research Postgres (NOT Supabase)

CREATE TABLE IF NOT EXISTS apewisdom_daily_mentions (
    snapshot_date DATE NOT NULL,
    ticker VARCHAR(20) NOT NULL,
    name TEXT,
    rank INT,
    mentions INT,
    upvotes INT,
    rank_24h_ago INT,
    mentions_24h_ago INT,
    filter VARCHAR(20) NOT NULL DEFAULT 'all-stocks',
    fetched_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (snapshot_date, filter, ticker)
);

CREATE INDEX IF NOT EXISTS idx_apewisdom_daily_mentions_ticker_date
    ON apewisdom_daily_mentions (ticker, snapshot_date);

COMMENT ON TABLE apewisdom_daily_mentions IS
    'Daily snapshot of stock-subreddit mention counts. Data: ApeWisdom (https://apewisdom.io).';
