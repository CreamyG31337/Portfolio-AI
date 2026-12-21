## 2026-01-16 - Global Polling Anti-Pattern
**Learning:** Found aggressive global polling (5s interval) in `_scripts_content.html` for scheduler status. This runs on every page extending `base.html`, regardless of tab visibility or user role.
**Action:** When implementing polling in this codebase, always:
1. Use reasonable interval based on use case (5s for admin-critical, 30s+ for non-critical).
2. Wrap in `!document.hidden` check to pause in background tabs.
3. Add `visibilitychange` listener for immediate resume when tab becomes visible.

## 2026-02-14 - Historical Snapshot Query Optimization
**Learning:** The `_get_positions_as_of_date_flask_cached` function was fetching all historical data (`.lte("date", as_of_str)`) and filtering in Python, causing O(N*T) data transfer where T is history length. Supabase/Postgres scans were inefficient for large datasets.
**Action:** For "as of date" queries on snapshot tables:
1. First find the *latest specific date* using `.select("date").lte(...).order("date", desc=True).limit(1)`.
2. Then fetch rows for that *exact* date using `.eq("date", found_date)`.
3. This reduces fetch volume from "All History" to "Single Snapshot" (O(1) relative to history).

## 2026-02-23 - Ticker Fetch Optimization & Pagination
**Learning:** `get_all_unique_tickers` was fetching only the first 1000 rows of large tables (e.g. `congress_trades`) due to missing pagination, resulting in incorrect/incomplete data. It was also unnecessarily scanning large historical tables for tickers.
**Action:**
1. When fetching "all" items from Supabase, ALWAYS use a pagination loop with `.range(offset, offset + limit)` to bypass the 1000-row default limit.
2. For aggregate lists (like tickers), prioritize master metadata tables (e.g. `securities`) over scanning large transaction logs.

## 2024-05-18 - Pandas JSON Normalization Anti-Pattern
**Learning:** Found that `pd.json_normalize` on a column of dictionaries (`df['securities']`) is significantly slower than doing list comprehensions over the column data (`df['securities'].tolist()`) and extracting properties with `.get()`. This added unnecessary overhead during dashboard metric calculations for things like `get_current_positions_flask`.
**Action:** When flattening a known set of keys from a Series of dicts in Pandas, prefer converting the Series to a list and using a list comprehension instead of `pd.json_normalize`. E.g. `col_list = df['dict_col'].tolist(); df['key'] = [s.get('key') if isinstance(s, dict) else None for s in col_list]`.

## 2024-05-19 - O(M*N) Nested Loop Anti-Pattern in CSV Reconciliation
**Learning:** In `CSVRepository.update_daily_portfolio_snapshot`, finding an updated position for each row involved looping over `snapshot.positions` resulting in an O(M*N) nested loop complexity. When dealing with CSV updates or iterating over DataFrames, linear searches inside loops cause severe performance degradation for larger portfolios.
**Action:** When performing ticker-based lookups within loops, always pre-build a dictionary mapping (e.g., `snapshot_positions_by_ticker = {pos.ticker: pos for pos in snapshot.positions}`) to reduce complexity to O(M+N).

## YYYY-MM-DD - Fetch Distinct Values Without Data Transfer
**Learning:** Found that `get_all_unique_tickers` was performing a full row extraction from 4 large tables using `.execute()` to collect unique tickers, downloading hundreds of megabytes of redundant data over the network only to extract a small set of distinct strings. Also, `.execute()` is limited to 1000 rows without pagination.
**Action:** Use `fetch_unique_column_values_parallel` (which tries an RPC call for O(1) fetch and falls back to chunked, paginated selection) to significantly reduce memory footprint and network transfer when extracting a set of unique column values across large tables.

## 2025-03-05 - O(N) Ticker Lookup Anti-Pattern in PortfolioSnapshot
**Learning:** `PortfolioSnapshot` relied on an $O(N)$ linear list traversal in its `get_position_by_ticker` method. In highly active scenarios involving loops parsing CSV records or rebuilding historical portfolios, repeated calls scale to $O(N^2)$, causing significant CPU overhead for large portfolios.
**Action:** Always wrap data models representing collections with internal dictionary caches to provide $O(1)$ access. Added `_positions_by_ticker` via `__post_init__` to `PortfolioSnapshot`, keeping it cleanly synced during `add_position` and `remove_position` mutations while offering an explicit fallback for deserialization pipelines that bypass the constructor.## 2024-05-01 - Pandas Iteration Bottleneck
**Learning:** `df.iterrows()` is a significant performance bottleneck in large data processing pipelines within scheduler jobs (e.g., `jobs_etf_watchtower.py`, `jobs_portfolio.py`). It instantiates a Pandas Series object for every row, making it notoriously slow (O(n) with high overhead).
**Action:** Replace `df.iterrows()` with vectorized operations (e.g., `.abs().round().tolist()`, boolean vectorization `.all()`) wherever possible. When iteration is absolutely necessary, prefer `.to_dict('records')` (for bulk dictionary creation) or `.itertuples(index=False)` (which yields standard Python tuples and avoids the high overhead of Series instantiation).

## 2026-05-09 - Pandas DataFrame Iteration Bottleneck
**Learning:** The `.iterrows()` method is a significant performance bottleneck in Pandas when iterating over rows, as it yields a `pd.Series` object for every row, incurring heavy object instantiation overhead (O(n) overhead).
**Action:** Replace `.iterrows()` with `.to_dict('records')` when iteration logic expects dictionary-like access. This converts the dataframe to native Python dictionaries upfront, preserving structure while increasing iteration speed by 10x-100x and casting numpy datatypes directly to Python natives for safer serialization.

## 2024-05-18 - Pandas iterrows in render loops (historical)
**Learning:** `iterrows()` in display/chart loops (`chart_utils.py`, etc.) is slow — prefer vectorized ops or `.itertuples()`.
**Action:** Replace `iterrows()` with `itertuples(index=False)` and use `getattr(row, 'colname')` for row access. This yields standard Python namedtuples, avoiding the Series instantiation overhead and providing a 10-100x speedup for dashboard rendering loops.

## 2024-05-18 - Pandas iterrows Timezone Overhead
**Learning:** In `Scripts and CSV Files/Generate_Graph.py`, modifying timestamps via `.iterrows()` loop using `datetime.timedelta` took significant O(N) execution overhead because of Pandas instantiating Series objects for every row, and running timezone assignments row-by-row in python space.
**Action:** When adjusting datetime columns by hours or constant offsets across entire DataFrames, entirely skip iterative loops and use `.dt.normalize() + pd.Timedelta(hours=X)` for massive 10-100x vectorization speedups.

## 2026-06-10 - Optimize iterrows bottlenecks in Generate_Graph
**Learning:** `df.iterrows()` inside `Generate_Graph.py` was being used incorrectly both for finding valid real prices and for converting to a dictionary, which incurred massive O(N) overheads due to instantiating Pandas Series objects. A quick vectorized check (`.abs()` and `.any()`) and `.to_dict('records')` conversion provide >90x speedup.
**Action:** Replace `df.iterrows()` iterative checks with `.any()` boolean checks where possible. Use `.to_dict('records')` if an exact dictionary loop is needed instead of `row.to_dict()`.

## 2026-06-22 - Pandas df.apply with axis=1 in routes
**Learning:** Using df.apply(..., axis=1) is notoriously slow (O(n) overhead) in Flask routes like dashboard_routes.py and etf_routes.py. It is a major bottleneck on large DataFrames compared to numpy vectorized alternatives.
**Action:** Replaced df.apply(..., axis=1) with vectorized conditional logic using numpy.where and numpy.select, improving iteration speed by 8x-80x.

## 2026-06-22 - np.where with pandas division and zero denominators
**Learning:** When vectorizing `DataFrame.apply()` using `np.where` and pandas division, pandas evaluates `A / B` for all rows before `np.where` applies its mask. If `B` can be zero, this floods logs with `RuntimeWarning: divide by zero encountered in divide` even when the result is masked.
**Action:** Use safe division by replacing zeros with `np.nan` before dividing: `df['A'].divide(df['B'].replace(0, np.nan))`.

## 2026-06-23 - Pandas df.apply with Decimal conversion
**Learning:** Using `df['col'].apply(lambda x: Decimal(str(float(x) * rate)))` is extremely slow due to Python object instantiation overhead per row. Even for type conversions, vectorizing operations in pandas and numpy before object creation is much faster.
**Action:** Replace `df.apply` with vectorized math and type conversions: `(df['col'].astype(float) * rate).astype(str).apply(Decimal)`. This performs the math at C-speed before finally casting to `Decimal` in Python space. For conditional replacements with `Decimal`, use list comprehensions over a vectorized `.round().fillna()` series, which bypasses Pandas' slow `apply` method overhead entirely.
## 2026-07-10 - Vectorized sector name normalization
**Learning:** Per-row `.apply(normalize_sector_name)` for a small fixed synonym map is unnecessary Python overhead in chart aggregation.
**Action:** Pre-strip the series, `.str.lower().map(dict)`, then `.fillna(stripped)` so unmapped values keep their original spelling. Restore NaN/empty from the original column after `astype(str)`.

## 2026-07-10 - CSVRepository timezone strip without strftime apply
**Learning:** `parsed_dates.apply(lambda x: x.strftime(...))` is a slow way to drop tz while keeping wall-clock time; mixed-offset Series also break naive vectorized tz ops.
**Action:** Use a list comprehension with `d.replace(tzinfo=None)` then `pd.to_datetime(...)`, and re-localize from the first parsed tz (same contract as before).

## 2026-07-10 - Vectorized ISO date strings in price history API
**Learning:** Row-wise `.apply(lambda x: x.isoformat())` in `/api/ticker/.../history` is pure formatting overhead.
**Action:** `series.astype(str).str.replace(' ', 'T', n=1)` produces ISO-like strings without per-row Python calls.

## 2026-07-20 - Pandas .apply() vs List Comprehensions for Type Conversions & Object Arrays
**Learning:** In pandas, `.apply()` on object/string/datetime columns incurs a massive O(N) overhead due to instantiating a Series object and calling python-space functions per row. A fast python list comprehension over a native list (e.g., `df['col'].tolist()`) is often 50x to 100x faster for things like parsing custom datetime strings, formatting to CSV strings, or casting floats to Decimals.
**Action:** Replace `df['col'].apply(custom_func)` with `[custom_func(x) for x in df['col'].tolist()]` when dealing with scalar conversions or object arrays that cannot be natively vectorized in C (e.g. returning timezone-aware objects, Decimals, or parsing non-standard strings).
## 2026-07-25 - Pandas .apply() vs List Comprehensions for is_stock_ticker and normalize_holding_ticker
**Learning:** In `jobs_etf_watchtower.py`, using `df['ticker'].apply(normalize_holding_ticker)` and `df[df['ticker'].apply(is_stock_ticker)]` is significantly slower than using list comprehensions. `df['ticker'].apply` has a high overhead because it creates a new Pandas Series for each row. Using `np.array([is_stock_ticker(x) for x in df['ticker'].tolist()], dtype=bool)` provides a 2x-4x speedup for boolean filtering, and `[normalize_holding_ticker(x) for x in df['ticker'].tolist()]` gives a ~20% speedup for string transformations.
**Action:** Replace `df['col'].apply(custom_func)` with `np.array([custom_func(x) for x in df['col'].tolist()], dtype=bool)` for boolean filtering and `[custom_func(x) for x in df['col'].tolist()]` for column assignment, bypassing the slow Pandas `apply` method overhead.

## 2025-05-15 - Unbounded Supabase Query in jobs_dividends.py
**Learning:** Supabase caps unbounded queries at 1000 rows. `processed_res = client.supabase.table("dividend_log").select(...).execute()` was vulnerable to silently missing past dividend records, risking duplicate entries.
**Action:** Replaced `.execute()` with `fetch_all_rows` from `supabase_pagination` for pulling all records.

## 2026-07-26 - Batch ETF Metadata Upserts
**Learning:** Per-row `.upsert().execute()` inside a loop (like `upsert_etf_metadata` inside `etf_watchtower_job`) can cause excessive network round-trips to PostgREST, thrashing the database connection.
**Action:** Removed the per-ETF `upsert().execute()` from inside the loop, accumulated successfully processed ETFs into a list (`successful_etfs`), and passed them to a modified `upsert_etf_metadata` function that performs a single batch upsert using `.upsert(records).execute()` at the end of the job.

## 2026-09-29 - fetch_all_rows needs a unique sort order
**Learning:** `fetch_all_rows` pages with LIMIT/OFFSET. Ordering by a non-unique column (`trade_log.date`) or not ordering at all lets rows be skipped or repeated at page boundaries, so a "fix" for the 1000-row cap can still corrupt position rebuilds or make the dividends job re-book a dividend it already paid.
**Action:** Always pass `order=` plus `order_secondary="id"` (or `order="id"` when order doesn't matter). Every table here has an `id` primary key. TODO: other scheduler reads may still use unbounded `.execute()` — convert them the same way, one job per PR, with a test asserting the order kwargs.

## 2026-09-29 - Do not batch the dividends job writes (PR #572 rejected)
**Learning:** Batching `trade_log` then `dividend_log` inserts in `process_dividends_job` means a failed second insert leaves DRIP trades with no dividend_log row; the next run doesn't see them as processed and books them again. It also dropped the "cash credit failure doesn't abort the log" guard. The job handles a handful of events a day, so the round-trips don't matter.
**Action:** Keep per-event writes in money-moving jobs. Only batch where a partial failure is harmless (e.g. idempotent metadata upserts).

## 2026-09-29 - Keep PRs to the change
**Learning:** PRs #581 and #591 shipped scratch files (`replace.py`, `plan.md`, `debug.py`), and #581 mixed a real fix with whole-file reformatting and typing churn, which made review harder and got it rejected.
**Action:** Delete scratch scripts before committing, and never reformat lines you didn't need to touch.
## 2024-05-18 - Database Pattern (fetch_all_rows Filtering)
**Learning:** When using the `fetch_all_rows` PostgREST pagination helper, the `filters` argument must be a sequence of 3-element tuples formatted exactly as `(column_name, operator, value)` (e.g., `filters=[("fund", "eq", fund_name)]`). Providing a 2-element tuple will cause a sequence unpacking error.
**Action:** Always provide the operator string (like `"eq"`, `"gte"`, etc.) explicitly as the middle element when passing `filters` to `fetch_all_rows`.

## 2026-10-19 - [Batch N+1 Postgres and Supabase Updates]
**Learning:** Found N+1 database queries in `analyze_congress_trades_batch.py` that were bottlenecking the background scheduler. Both local postgres (`execute_update`) and remote Supabase (`.execute()`) were being called individually for each trade in a session. Furthermore, when creating test mocks for Supabase `.update().in_().execute()`, missing methods on the mock like `.in_()` can crash unit tests.
**Action:** Replaced per-row postgres updates with batched `execute_many` passing a list of tuples, and changed the Supabase sync helper to chunked `.in_("id", chunk).execute()` updates. Ensure any test mocks checking Supabase builder chains include the `.in_()` method.

## 2025-02-23 - [Batching PostgREST operations in SocialService]
**Learning:** Found a hot path in `web_dashboard/social_service.py` where a nested loop iteratively called `postgres.execute_update` for every extracted social post (and then once more per metric) over potentially thousands of rows, causing a massive N+1 bottleneck.
**Action:** Always replace per-row `postgres.execute_update` inside iterative extraction loops with a single, aggregated `postgres.execute_many` call to improve efficiency and eliminate N+1 latency.

## 2026-12-21 - Batching must keep per-row error handling (PRs #659, #675, #679, #682 rejected)
**Learning:** All four replaced per-row writes with one batch and lost the per-row `try/except`, so one bad row drops every other row.
- `sec_filings_job` (#682): a filing that always fails would block all new filings for that ticker on every run.
- `apply_trade_quality_overrides` (#679): it created the corrected sibling *before* marking the bad trade as garbage. If the sibling fails, the bad trade stays visible. Mark first, then link.
- `request_manual_ticker_analysis` (#679): it added tickers to `legacy_added` before the insert, so a failed insert was reported as a success.
- `_persist_extracted_tickers` (#659, #675): #659 lost every ticker on one failure. #675 had a fallback, but the test fake has no `execute_many`, so the tests only ever ran the fallback.
Also, psycopg2's `executemany` still sends one statement per row; it only saves the connection and commit overhead.
**Action:** Leave small per-row writes alone. If a batch is worth it, fall back to per-row writes on failure and test both paths. Check open PRs first: #659 and #675 were the same fix, as were #657, #676, #677, #678 and #681.
