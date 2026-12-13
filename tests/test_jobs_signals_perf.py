"""Performance changes in jobs_signals (all I/O mocked; nothing touches prod).

Covers:
1. signal_scan_job passes the scan-wide ``lookthrough_pg`` to
   ``build_ticker_state`` instead of opening a PostgresClient per AI candidate.
2. ``_prefetch_price_frames`` batches yf.download (MultiIndex and flat
   single-ticker shapes), skips per-ticker-only (CAD, no suffix) tickers,
   and signal_scan_job falls back to ``fetch_price_data`` for misses while
   sleeping only for those per-ticker fetches.
3. fundamentals_refresh_job batches securities writes, grouped by exact key
   set so untouched columns are never sent as None.
"""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import numpy as np
import pandas as pd
import pytest

from web_dashboard.scheduler import jobs_signals

_FIELDS = ['Open', 'High', 'Low', 'Close', 'Volume', 'Dividends', 'Stock Splits']


def _ohlcv(n: int = 5, base: float = 10.0) -> pd.DataFrame:
    idx = pd.date_range('2026-06-01', periods=n, freq='D')
    close = np.arange(n, dtype=float) + base
    return pd.DataFrame(
        {
            'Open': close, 'High': close + 1, 'Low': close - 1, 'Close': close,
            'Volume': np.full(n, 1000.0), 'Dividends': 0.0, 'Stock Splits': 0.0,
        },
        index=idx,
    )


def _multi(frames: dict[str, pd.DataFrame]) -> pd.DataFrame:
    """Shape of yf.download(..., group_by='ticker'): (ticker, field) columns."""
    return pd.concat(frames, axis=1)


class _Fetcher:
    """Stand-in for MarketDataFetcher: records the calls the helper makes."""

    def __init__(self, currency=None, overrides=None):
        self._portfolio_currency_cache = currency or {}
        if overrides is not None:
            self._fundamentals_overrides = overrides
        self.normalized = []

    def _weekend_safe_range(self, period, start, end):
        assert period == '6mo' and start is None and end is None
        return pd.Timestamp('2026-06-01'), pd.Timestamp('2026-12-14')

    def _yahoo_ohlcv_frame(self, df):
        self.normalized.append(list(df.columns))
        return df[['Open', 'High', 'Low', 'Close', 'Volume']].copy()


# ---------------------------------------------------------------------------
# 2. Batch price prefetch helper
# ---------------------------------------------------------------------------

def test_prefetch_batches_and_extracts_multiindex_frames():
    fetcher = _Fetcher()
    tickers = [f'T{i}' for i in range(5)]
    calls = []

    def fake_download(symbols, **kwargs):
        calls.append((list(symbols), kwargs))
        # T3 is missing from Yahoo's answer entirely
        return _multi({s: _ohlcv() for s in symbols if s != 'T3'})

    with patch('yfinance.download', side_effect=fake_download), \
         patch('time.sleep') as sleep_mock:
        frames = jobs_signals._prefetch_price_frames(fetcher, tickers, batch_size=2)

    assert [c[0] for c in calls] == [['T0', 'T1'], ['T2', 'T3'], ['T4']]
    kwargs = calls[0][1]
    assert kwargs['group_by'] == 'ticker'
    assert kwargs['auto_adjust'] is True  # Ticker.history() default
    assert kwargs['start'] == pd.Timestamp('2026-06-01')
    assert kwargs['end'] == pd.Timestamp('2026-12-14')
    # one pause between batches, none per ticker
    assert sleep_mock.call_count == 2
    assert set(frames) == {'T0', 'T1', 'T2', 'T4'}
    assert list(frames['T0'].columns) == ['Open', 'High', 'Low', 'Close', 'Volume']
    assert len(frames['T0']) == 5


def test_prefetch_drops_all_nan_rows_and_empty_tickers():
    fetcher = _Fetcher()
    a = _ohlcv(5)
    b = _ohlcv(5)
    b.loc[b.index[2], ['Open', 'High', 'Low', 'Close', 'Volume']] = np.nan  # holiday row
    c = _ohlcv(5)
    c[['Open', 'High', 'Low', 'Close', 'Volume']] = np.nan  # no data at all
    raw = _multi({'A': a, 'B': b, 'C': c})

    with patch('yfinance.download', return_value=raw), patch('time.sleep'):
        frames = jobs_signals._prefetch_price_frames(fetcher, ['A', 'B', 'C'])

    assert set(frames) == {'A', 'B'}
    assert len(frames['B']) == 4
    assert not frames['B']['Close'].isna().any()


def test_prefetch_single_ticker_flat_and_multiindex_shapes():
    for raw in (_ohlcv(3), _multi({'SOLO': _ohlcv(3)})):
        fetcher = _Fetcher()
        with patch('yfinance.download', return_value=raw), patch('time.sleep'):
            frames = jobs_signals._prefetch_price_frames(fetcher, ['SOLO'])
        assert list(frames) == ['SOLO']
        assert len(frames['SOLO']) == 3


def test_prefetch_price_level_first_multiindex():
    """Without group_by Yahoo puts the field on level 0; still extracted."""
    raw = _multi({'X': _ohlcv(3), 'Y': _ohlcv(3)}).swaplevel(axis=1)
    with patch('yfinance.download', return_value=raw), patch('time.sleep'):
        frames = jobs_signals._prefetch_price_frames(_Fetcher(), ['X', 'Y'])
    assert set(frames) == {'X', 'Y'}


def test_prefetch_maps_share_class_symbols_back():
    calls = []

    def fake_download(symbols, **kwargs):
        calls.append(list(symbols))
        return _multi({s: _ohlcv() for s in symbols})

    with patch('yfinance.download', side_effect=fake_download), patch('time.sleep'):
        frames = jobs_signals._prefetch_price_frames(_Fetcher(), ['BRK.B', 'TECK.B.TO'])

    assert calls == [['BRK-B', 'TECK-B.TO']]
    assert set(frames) == {'BRK.B', 'TECK.B.TO'}


def test_prefetch_skips_tickers_fetch_price_data_treats_as_canadian():
    fetcher = _Fetcher(
        currency={'CADCO': 'CAD', 'USDCO': 'USD'},
        overrides={'MAPLE': {'country': 'Canada'}},
    )
    calls = []

    def fake_download(symbols, **kwargs):
        calls.append(list(symbols))
        return _multi({s: _ohlcv() for s in symbols})

    with patch('yfinance.download', side_effect=fake_download), patch('time.sleep'):
        frames = jobs_signals._prefetch_price_frames(
            fetcher, ['CADCO', 'USDCO', 'MAPLE', 'SHOP.TO', 'PLAIN']
        )

    assert calls == [['USDCO', 'SHOP.TO', 'PLAIN']]
    assert set(frames) == {'USDCO', 'SHOP.TO', 'PLAIN'}


def test_prefetch_download_error_returns_partial_results():
    def fake_download(symbols, **kwargs):
        if 'B1' in symbols:
            raise RuntimeError('yahoo hiccup')
        return _multi({s: _ohlcv() for s in symbols})

    with patch('yfinance.download', side_effect=fake_download), patch('time.sleep'):
        frames = jobs_signals._prefetch_price_frames(
            _Fetcher(), ['A1', 'A2', 'B1', 'B2'], batch_size=2
        )
    assert set(frames) == {'A1', 'A2'}


# ---------------------------------------------------------------------------
# 1 + 2. signal_scan_job: client reuse and batch/fallback wiring
# ---------------------------------------------------------------------------

def _run_signal_scan(watchlist, prefetched, signals):
    sb = MagicMock()
    fetcher = MagicMock()
    fetcher.fetch_price_data.side_effect = lambda t, period: SimpleNamespace(
        df=_ohlcv() if t != 'DEAD' else pd.DataFrame()
    )
    engine = MagicMock()
    engine.evaluate.side_effect = lambda t, df, fundamentals=None: signals
    pg_instance = MagicMock(name='lookthrough_pg')
    pg_cls = MagicMock(return_value=pg_instance)
    build_state = MagicMock(return_value={'k': 'v'})

    with patch('supabase_client.SupabaseClient', return_value=sb), \
         patch('market_data.data_fetcher.MarketDataFetcher', return_value=fetcher), \
         patch('web_dashboard.signals.signal_engine.SignalEngine', return_value=engine), \
         patch('postgres_client.PostgresClient', new=pg_cls), \
         patch('web_dashboard.signals.etf_lookthrough_loader.resolve_signal_fundamentals',
               return_value=None), \
         patch('web_dashboard.ticker_state.build_ticker_state', new=build_state), \
         patch('web_dashboard.ticker_state.summarize_ticker_state', return_value='s'), \
         patch('web_dashboard.signals.ai_explainer.generate_signal_explanation',
               return_value='why'), \
         patch.object(jobs_signals, 'get_active_watchlist_rows', return_value=watchlist), \
         patch.object(jobs_signals, '_resolve_global_alert_policy',
                      return_value={'min_confidence': 0.72, 'fear_levels': ['HIGH']}), \
         patch.object(jobs_signals, '_prefetch_price_frames',
                      return_value=prefetched) as prefetch_mock, \
         patch.object(jobs_signals, 'log_job_execution'), \
         patch('utils.job_tracking.get_running_ai_job', return_value=None), \
         patch('utils.job_tracking.mark_job_started'), \
         patch('utils.job_tracking.mark_job_completed') as completed_mock, \
         patch('utils.job_tracking.mark_job_failed'), \
         patch('time.sleep') as sleep_mock:
        jobs_signals.signal_scan_job()

    return SimpleNamespace(
        fetcher=fetcher, engine=engine, pg_cls=pg_cls, pg_instance=pg_instance,
        build_state=build_state, prefetch=prefetch_mock, sleep=sleep_mock,
        completed=completed_mock,
    )


_BUY = {
    'overall_signal': 'BUY', 'confidence': 0.9,
    'fear_risk': {'fear_level': 'LOW'},
}


def test_signal_scan_reuses_lookthrough_pg_for_ticker_state():
    watchlist = [{'ticker': t} for t in ('AAA', 'BBB', 'CCC')]
    prefetched = {t: _ohlcv() for t in ('AAA', 'BBB', 'CCC')}

    res = _run_signal_scan(watchlist, prefetched, _BUY)

    assert res.pg_cls.call_count == 1  # only the scan-wide client
    assert res.build_state.call_count == 3
    for call in res.build_state.call_args_list:
        assert call.kwargs['postgres_client'] is res.pg_instance


def test_signal_scan_uses_batch_frames_and_falls_back_for_misses():
    watchlist = [{'ticker': t} for t in ('HIT1', 'MISS', 'HIT2', 'DEAD')]
    hit1, hit2 = _ohlcv(base=1.0), _ohlcv(base=2.0)
    hold = {'overall_signal': 'HOLD', 'confidence': 0.1, 'fear_risk': {'fear_level': 'LOW'}}

    res = _run_signal_scan(watchlist, {'HIT1': hit1, 'HIT2': hit2}, hold)

    assert res.prefetch.call_args.args[1] == ['HIT1', 'MISS', 'HIT2', 'DEAD']
    fetched = [c.args[0] for c in res.fetcher.fetch_price_data.call_args_list]
    assert fetched == ['MISS', 'DEAD']
    assert all(c.kwargs['period'] == '6mo' for c in res.fetcher.fetch_price_data.call_args_list)
    evaluated = {c.args[0]: c.args[1] for c in res.engine.evaluate.call_args_list}
    assert set(evaluated) == {'HIT1', 'MISS', 'HIT2'}  # DEAD had no data
    assert evaluated['HIT1'] is hit1 and evaluated['HIT2'] is hit2
    # 0.5 s pause only after the per-ticker fetch that produced signals (MISS)
    assert [c.args[0] for c in res.sleep.call_args_list] == [0.5]
    assert '1 errors' in res.completed.call_args.kwargs['message']


# ---------------------------------------------------------------------------
# 3. fundamentals_refresh_job securities batching
# ---------------------------------------------------------------------------

class _RecordingTable:
    """Records every securities write call; select returns existing rows."""

    def __init__(self, rows, fail_tickers=()):
        self.rows = {r['ticker']: r for r in rows}
        self.fail_tickers = set(fail_tickers)
        self.writes = []  # (method, payload, kwargs)
        self._chunk = None
        self._pending = None

    def select(self, _cols):
        return self

    def in_(self, _col, chunk):
        self._chunk = list(chunk)
        return self

    def upsert(self, payload, **kwargs):
        self._pending = ('upsert', payload, kwargs)
        return self

    def update(self, payload):
        self._pending = ('update', payload, {})
        return self

    def eq(self, *_a):
        return self

    def execute(self):
        if self._chunk is not None:
            chunk, self._chunk = self._chunk, None
            return MagicMock(data=[self.rows[t] for t in chunk if t in self.rows])
        pending, self._pending = self._pending, None
        if pending:
            self.writes.append(pending)
            payload = pending[1] if isinstance(pending[1], list) else [pending[1]]
            if any(r.get('ticker') in self.fail_tickers for r in payload):
                raise RuntimeError('PGRST boom')
        return MagicMock(data=[])


def _run_refresh(securities_rows, infos, holdings=None, fail_tickers=()):
    table = _RecordingTable(securities_rows, fail_tickers)
    skips = MagicMock()
    skips.select.return_value.in_.return_value.execute.return_value = MagicMock(data=[])

    def route(name):
        if name == 'securities':
            return table
        if name == 'fundamentals_fetch_skips':
            return skips
        return MagicMock()

    sb = MagicMock()
    sb.supabase.table.side_effect = route
    pg = MagicMock()
    pg.execute_query.return_value = holdings or []
    watchlist = [{'ticker': r['ticker']} for r in securities_rows]

    with patch('supabase_client.SupabaseClient', return_value=sb), \
         patch('postgres_client.PostgresClient', return_value=pg), \
         patch('yfinance.Ticker', side_effect=lambda t: MagicMock(info=infos.get(t, {}))), \
         patch.object(jobs_signals, 'get_active_watchlist_rows', return_value=watchlist), \
         patch.object(jobs_signals, 'log_job_execution'), \
         patch('utils.job_tracking.mark_job_started'), \
         patch('utils.job_tracking.mark_job_completed') as completed_mock, \
         patch('utils.job_tracking.mark_job_failed'), \
         patch('time.sleep'):
        jobs_signals.fundamentals_refresh_job()

    return table, skips, completed_mock.call_args.kwargs.get('message', '')


def _empty_row(ticker):
    return {'ticker': ticker, 'forward_pe': None, 'price_to_book': None,
            'return_on_equity': None, 'net_margin': None, 'revenue_growth': None,
            'current_ratio': None, 'debt_to_equity': None}


def test_refresh_batches_updates_grouped_by_key_set():
    rows = [_empty_row(t) for t in ('A1', 'A2', 'B1')]
    infos = {
        'A1': {'quoteType': 'EQUITY', 'forwardPE': 10.0},
        'A2': {'quoteType': 'EQUITY', 'forwardPE': 12.0},
        'B1': {'quoteType': 'EQUITY', 'forwardPE': 9.0, 'priceToBook': 1.5},
    }

    table, _, message = _run_refresh(rows, infos)

    assert all(method == 'upsert' for method, _, _ in table.writes)
    assert len(table.writes) == 2  # one request per key set, not per ticker
    for _, payload, kwargs in table.writes:
        assert kwargs == {'on_conflict': 'ticker'}
        assert len({tuple(sorted(r)) for r in payload}) == 1
        for r in payload:
            assert None not in r.values()  # untouched columns never nulled
    by_ticker = {r['ticker']: r for _, p, _ in table.writes for r in p}
    assert by_ticker['A1'] == {'ticker': 'A1', 'forward_pe': 10.0}
    assert by_ticker['B1'] == {'ticker': 'B1', 'forward_pe': 9.0, 'price_to_book': 1.5}
    assert 'watchlist 3 updated' in message


def test_refresh_batches_etf_inserts_with_updates():
    holdings = [
        {'etf_ticker': 'ETF', 'holding_ticker': 'NEWCO', 'holding_name': 'New Co',
         'weight_percent': 3.0},
        {'etf_ticker': 'ETF', 'holding_ticker': 'NEW2', 'holding_name': 'New Two',
         'weight_percent': 2.0},
    ]
    infos = {
        'WL1': {'quoteType': 'EQUITY', 'forwardPE': 10.0},
        'NEWCO': {'quoteType': 'EQUITY', 'longName': 'New Co Inc', 'forwardPE': 15.0},
        'NEW2': {'quoteType': 'EQUITY', 'shortName': 'New Two', 'forwardPE': 16.0},
    }

    table, _, message = _run_refresh([_empty_row('WL1')], infos, holdings=holdings)

    payloads = [p for _, p, _ in table.writes]
    assert len(payloads) == 2
    inserts = next(p for p in payloads if any(r['ticker'] == 'NEWCO' for r in p))
    assert inserts == [
        {'ticker': 'NEWCO', 'company_name': 'New Co Inc', 'forward_pe': 15.0},
        {'ticker': 'NEW2', 'company_name': 'New Two', 'forward_pe': 16.0},
    ]
    assert 'ETF holdings 0 updated, 2 inserted' in message


def test_refresh_failed_chunk_retries_rows_and_counts_errors():
    rows = [_empty_row(t) for t in ('OK1', 'BAD', 'OK2')]
    infos = {t: {'quoteType': 'EQUITY', 'forwardPE': 10.0} for t in ('OK1', 'BAD', 'OK2')}

    table, _, message = _run_refresh(rows, infos, fail_tickers={'BAD'})

    sizes = [len(p) for _, p, _ in table.writes]
    assert sizes == [3, 1, 1, 1]  # batch fails, then row-by-row retry
    assert 'watchlist 2 updated, 0 skipped, 1 errors' in message


@pytest.mark.parametrize('n', [450])
def test_refresh_chunks_large_batches(n):
    tickers = [f'T{i:03d}' for i in range(n)]
    rows = [_empty_row(t) for t in tickers]
    infos = {t: {'quoteType': 'EQUITY', 'forwardPE': 1.0} for t in tickers}
    with patch.object(jobs_signals, '_FUNDAMENTALS_MAX_PER_RUN', n):
        table, _, _ = _run_refresh(rows, infos)
    assert [len(p) for _, p, _ in table.writes] == [200, 200, 50]
