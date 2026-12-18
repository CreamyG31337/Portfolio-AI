-- Daily top-50 r/WallStreetBets ticker sentiment from Tradestie (https://tradestie.com).
-- Populated by wsb_sentiment_fetch scheduler job and backfill_wsb_tradestie.py.
CREATE TABLE IF NOT EXISTS wsb_daily_sentiment (
    trade_date DATE NOT NULL,
    ticker VARCHAR(20) NOT NULL,
    rank SMALLINT NOT NULL,
    no_of_comments INT,
    sentiment VARCHAR(10),
    sentiment_score NUMERIC(6,3),
    fetched_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    source VARCHAR(20) NOT NULL DEFAULT 'tradestie',
    PRIMARY KEY (trade_date, ticker)
);

CREATE INDEX IF NOT EXISTS idx_wsb_daily_sentiment_ticker_date
    ON wsb_daily_sentiment (ticker, trade_date);

COMMENT ON TABLE wsb_daily_sentiment IS
    'Daily top-50 r/WallStreetBets ticker sentiment. Data: Tradestie (https://tradestie.com).';
