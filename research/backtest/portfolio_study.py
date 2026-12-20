"""What the current portfolios are actually exposed to, and how the real holdings have done.

    ../../venv/Scripts/python.exe portfolio_study.py            (from this folder; --refresh re-downloads prices,
                                                                 --skip-timing skips the judge.py runs)

Reads the live holdings and daily position history from Supabase (read-only), downloads prices from
yfinance into data/portfolio/, and writes results/portfolio_study.txt and .json. Four parts:

1. Stress replay. Today's weights, held through past sell-offs (2018 Q4, 2020 crash, 2022 bear market,
   2025 tariff drop), against SPY, QQQ and XIC in Canadian dollars. Hindsight barely touches this: it
   measures how the mix swings, not whether it was a good pick.
2. Concentration. Over the last two years: how many independent bets the holdings amount to, which groups
   move together, and which holdings carry most of the risk.
3. Real track record. A time-weighted return of the holdings each fund actually held each day, from the
   daily position records, against SPY, QQQ and XIC over the same days. Contributions and withdrawals do
   not move it. Price-only on both sides (dividends left out of both), cash left out.
4. Timing rules on today's holdings, through judge.py from 2021: buy and hold vs a 200-day trend filter vs
   the Turtle breakout. Hindsight inflates all three equally (they are today's picks), so only the gaps
   between them mean anything.

Missing numbers stay missing: a holding with no price history is listed, not filled in.
"""
import argparse
import json
import math
import os
import subprocess
import sys
from datetime import date

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
PDATA = os.path.join(HERE, "data", "portfolio")
RESULTS = os.path.join(HERE, "results")
STRAT = os.path.join(HERE, "strategies")

PRICE_START = "2015-01-01"
BENCH = ["SPY", "QQQ", "XIC.TO"]
FX = "CAD=X"  # Canadian dollars per US dollar

# Peak-to-trough of SPY in each sell-off.
STRESS = [
    ("2018 Q4 sell-off", "2018-09-20", "2018-12-24"),
    ("2020 COVID crash", "2020-02-19", "2020-03-23"),
    ("2022 bear market", "2022-01-03", "2022-10-12"),
    ("2025 tariff drop", "2025-02-19", "2025-04-08"),
]
CONC_DAYS = 504          # two years of trading days
CLUSTER_CORR = 0.5       # holdings in one group have an average pairwise correlation of at least this
TIMING_FROM = "2021-01-01"
SPLIT_JUMP = math.log(1.4)
SPLIT_KEEP = math.log(1.15)
GLITCH = 0.75            # a one-day move over 75% that is not a split is treated as a bad price


# ---------------------------------------------------------------- database

def _conn():
    import psycopg2
    from dotenv import dotenv_values
    env = dotenv_values(os.path.join(ROOT, "web_dashboard", ".env"))
    c = psycopg2.connect(env["SUPABASE_DATABASE_URL"])
    c.set_session(readonly=True)
    return c


def load_holdings(conn):
    q = """select fund, ticker, currency, sector, market_value::float mv
           from latest_positions where shares > 0 and market_value > 0"""
    return pd.read_sql(q, conn)


def load_history(conn):
    q = """select distinct on (fund, ticker, currency, date_only) fund, ticker, currency, date_only as d,
                  shares::float shares, price::float price, coalesce(exchange_rate, 1)::float fx
           from portfolio_positions where shares > 0 and price > 0
           order by fund, ticker, currency, date_only, updated_at desc nulls last"""
    df = pd.read_sql(q, conn)
    df["d"] = pd.to_datetime(df["d"])
    return df


# ---------------------------------------------------------------- prices

def yahoo_candidates(ticker, currency):
    t = ticker.upper().strip()
    out = []
    m = pd.Series([t]).str.extract(r"^([A-Z0-9]+)\.([A-Z])(?:\.(TO|V|NE))?$").iloc[0]
    if isinstance(m[0], str) and t.rsplit(".", 1)[1] not in ("V", "NE", "CN"):
        base = f"{m[0]}-{m[1]}"
        out += [f"{base}.{m[2]}"] if isinstance(m[2], str) else []
        out += [f"{base}.TO", base] if currency == "CAD" else [base]
    if "." in t and t.rsplit(".", 1)[1] in ("TO", "V", "NE", "CN"):
        out.append(t)
    elif currency == "CAD":
        out += [f"{t}.TO", f"{t}.NE", f"{t}.V", t]
    else:
        out.append(t)
    seen = []
    for s in out:
        if s not in seen:
            seen.append(s)
    return seen


def _download(symbols):
    import yfinance as yf
    df = yf.download(symbols, start=PRICE_START, auto_adjust=False, progress=False, group_by="ticker",
                     threads=True)
    out = {}
    for s in symbols:
        try:
            sub = df[s] if isinstance(df.columns, pd.MultiIndex) else df
        except KeyError:
            continue
        sub = sub.dropna(subset=["Close"])
        if len(sub) > 20:
            out[s] = sub
    return out


def fetch_prices(holdings, refresh):
    """Return (adjusted OHLCV per symbol, raw close frame, adjusted close frame, "TICKER|CUR" -> symbol).

    Keyed by ticker and currency: CRWD in USD is the US stock, CRWD in CAD is the Canadian CDR.
    """
    os.makedirs(PDATA, exist_ok=True)
    cache = os.path.join(PDATA, "prices.pkl")
    pairs = holdings[["ticker", "currency"]].drop_duplicates()
    if os.path.exists(cache) and not refresh:
        bars, symbol_of = pd.read_pickle(cache)
        if set(pairs.ticker + "|" + pairs.currency) <= set(symbol_of):
            return _frames(bars, symbol_of)
    symbol_of, bars = {}, {}
    cands = {f"{r.ticker}|{r.currency}": yahoo_candidates(r.ticker, r.currency) for r in pairs.itertuples()}
    tried = 0
    while True:
        want = {t: c[tried] for t, c in cands.items() if t not in symbol_of and len(c) > tried}
        if not want:
            break
        got = _download(sorted(set(want.values())))
        for t, s in want.items():
            if s in got:
                symbol_of[t], bars[s] = s, got[s]
        tried += 1
    for s, sub in _download(BENCH + [FX]).items():
        bars[s] = sub
    for t in cands:
        symbol_of.setdefault(t, None)
    pd.to_pickle((bars, symbol_of), cache)
    return _frames(bars, symbol_of)


def _frames(bars, symbol_of):
    raw = pd.DataFrame({s: b["Close"] for s, b in bars.items()})
    adj = pd.DataFrame({s: b["Adj Close"] for s, b in bars.items()})
    for f in (raw, adj):
        f.index = pd.DatetimeIndex(f.index).tz_localize(None).normalize()
    return bars, raw.sort_index(), adj.sort_index(), symbol_of


def to_cad(frame, symbols_usd):
    fx = frame[FX].ffill()
    out = frame.copy()
    for s in symbols_usd:
        if s in out:
            out[s] = out[s] * fx
    return out


# ---------------------------------------------------------------- 1. stress replay

def fixed_weight_returns(rets, weights):
    """Daily return of fixed weights, rebalanced daily, over the holdings that have a price that day."""
    w = pd.Series(weights)
    r = rets[w.index]
    have = r.notna()
    wt = have.mul(w, axis=1)
    tot = wt.sum(axis=1)
    port = (r.fillna(0) * wt).sum(axis=1) / tot.replace(0, np.nan)
    return port, tot


def window_stats(port, start, end):
    p = port.loc[start:end].iloc[1:]
    path = (1 + p.fillna(0)).cumprod()
    peak = path.cummax().clip(lower=1)
    return {"return": float(path.iloc[-1] - 1), "max_drawdown": float((1 - path / peak).max())}


def stress(rets_cad, weights_by_fund):
    rows = []
    bench_rets = {b: rets_cad[b] for b in BENCH}
    for name, start, end in STRESS:
        row = {"window": name, "from": start, "to": end}
        for fund, w in weights_by_fund.items():
            port, cov = fixed_weight_returns(rets_cad, w)
            row[fund] = window_stats(port, start, end)
            c = cov.loc[start:end].iloc[1:]
            row[fund]["coverage"] = float(c[c > 0].median()) if (c > 0).any() else 0.0
        for b, r in bench_rets.items():
            row[b] = window_stats(r, start, end)
        rows.append(row)
    return rows


def risk_profile(rets_cad, w):
    port, _ = fixed_weight_returns(rets_cad, w)
    last = port.iloc[-CONC_DAYS:]
    spy = rets_cad["SPY"].reindex(last.index)
    qqq = rets_cad["QQQ"].reindex(last.index)
    beta = float(last.cov(spy) / spy.var())
    return {"annual_vol": float(last.std() * math.sqrt(252)),
            "spy_annual_vol": float(spy.std() * math.sqrt(252)),
            "beta_vs_spy": beta, "corr_spy": float(last.corr(spy)), "corr_qqq": float(last.corr(qqq)),
            "worst_day": float(last.min()), "worst_day_date": str(last.idxmin().date())}


# ---------------------------------------------------------------- 2. concentration

def _sector(sector_of, s):
    v = sector_of.get(s)
    return v if isinstance(v, str) and v.strip() else "ETF/other"


def concentration(rets_cad, w, sector_of):
    from scipy.cluster.hierarchy import fcluster, linkage
    from scipy.spatial.distance import squareform

    r = rets_cad.iloc[-CONC_DAYS:]
    keep = [s for s in w if r[s].notna().mean() >= 0.9]
    dropped = sorted(set(w) - set(keep))
    wv = pd.Series({s: w[s] for s in keep})
    wv = wv / wv.sum()
    r = r[keep].fillna(0)
    cov = r.cov().values * 252
    vols = np.sqrt(np.diag(cov))
    wa = wv.values
    var_p = float(wa @ cov @ wa)
    rc = wa * (cov @ wa) / var_p                      # each holding's share of portfolio variance
    corr = r.corr().to_numpy(copy=True)
    np.fill_diagonal(corr, 1.0)
    dist = squareform(np.clip(1 - corr, 0, 2), checks=False)
    labels = fcluster(linkage(dist, "average"), t=1 - CLUSTER_CORR, criterion="distance")
    groups = []
    for g in np.unique(labels):
        idx = np.where(labels == g)[0]
        if len(idx) < 2:
            continue
        sub = corr[np.ix_(idx, idx)]
        names = [keep[i] for i in sorted(idx, key=lambda i: -wa[i])]
        sectors = pd.Series([_sector(sector_of, n) for n in names]).value_counts()
        groups.append({"size": len(idx), "weight": float(wa[idx].sum()), "risk_share": float(rc[idx].sum()),
                       "avg_corr": float(sub[np.triu_indices(len(idx), 1)].mean()),
                       "top": names[:8], "main_sector": sectors.index[0]})
    groups.sort(key=lambda g: -g["risk_share"])
    top_risk = sorted(zip(keep, wa, rc, strict=True), key=lambda x: -x[2])[:10]
    sectors = (pd.Series({s: _sector(sector_of, s) for s in w}).to_frame("sector")
               .assign(w=pd.Series(w)).groupby("sector").w.sum().sort_values(ascending=False))
    return {"holdings": len(w), "measured": len(keep), "not_measured": dropped,
            "naive_effective_n": float(1 / (wa ** 2).sum()),
            "independent_bets": float((wa @ vols) ** 2 / var_p),
            "first_factor_share": float(np.linalg.eigvalsh(np.corrcoef(r.T.values))[-1] / len(keep)),
            "groups": groups,
            "top_risk": [{"symbol": s, "weight": float(x), "risk_share": float(y)} for s, x, y in top_risk],
            "sectors": {k: float(v) for k, v in sectors.items()}}


# ---------------------------------------------------------------- 3. real track record

def holdings_twr(hist):
    """Daily return of what a fund held, from consecutive daily position records, in base currency (CAD)."""
    h = hist.sort_values(["fund", "ticker", "currency", "d"]).copy()
    h["val"] = h.shares * h.price * h.fx
    g = h.groupby(["fund", "ticker", "currency"])
    h["prev_d"] = g.d.shift()
    h["prev_val"] = g.val.shift()
    h["prev_px"] = (g.price.shift() * g.fx.shift())
    h["prev_sh"] = g.shares.shift()
    dates = np.sort(h.d.unique())
    prev_of = dict(zip(dates[1:], dates[:-1], strict=True))
    h = h[h.prev_d.notna() & (h.prev_d == h.d.map(prev_of))]
    px_ratio = h.price * h.fx / h.prev_px
    sh_ratio = h.shares / h.prev_sh
    split = (np.abs(np.log(px_ratio)) > SPLIT_JUMP) & (np.abs(np.log(px_ratio * sh_ratio)) < SPLIT_KEEP)
    r = np.where(split, h.val / h.prev_val, px_ratio) - 1
    h = h.assign(r=r, split=split)
    glitch = h[(~h.split) & (np.abs(h.r) > GLITCH)]
    h = h[~((~h.split) & (np.abs(h.r) > GLITCH))]
    daily = h.groupby("d").apply(lambda x: (x.r * x.prev_val).sum() / x.prev_val.sum(), include_groups=False)
    return daily.sort_index(), int(split.sum()), glitch[["fund", "ticker", "d", "r"]]


def track_record(hist_all, raw_cad):
    out = {}
    funds = sorted(hist_all.fund.unique())
    for fund in funds + ["All funds"]:
        h = hist_all if fund == "All funds" else hist_all[hist_all.fund == fund]
        # All funds: each fund's positions stay separate, so one fund's bad price cannot leak into another's.
        daily, nsplit, glitch = holdings_twr(h)
        # Benchmark return over the same day pairs (a gap of several days is one step on both sides).
        b_idx = raw_cad[BENCH].ffill()
        steps = pd.Series(daily.index)
        prev = steps.shift()
        b = pd.DataFrame({k: (b_idx[k].asof(steps).values / b_idx[k].asof(prev.fillna(steps.iloc[0])).values - 1)
                          for k in BENCH}, index=daily.index)
        b.iloc[0] = 0.0
        years = (daily.index[-1] - daily.index[0]).days / 365.25
        res = {"from": str(daily.index[0].date()), "to": str(daily.index[-1].date()), "years": years,
               "splits_handled": nsplit, "bad_prices_dropped": len(glitch),
               "bad_price_examples": [f"{r.fund}: {r.ticker} {r.d.date()} {r.r:+.0%}" for r in glitch.head(5).itertuples()]}
        for name, ser in [("holdings", daily)] + [(k, b[k]) for k in BENCH]:
            path = (1 + ser.fillna(0)).cumprod()
            res[name] = {"total": float(path.iloc[-1] - 1),
                         "annual": float(path.iloc[-1] ** (1 / years) - 1) if years > 0.25 else None,
                         "max_drawdown": float((1 - path / path.cummax()).max()),
                         "by_year": {int(y): float((1 + s.fillna(0)).prod() - 1)
                                     for y, s in ser.groupby(ser.index.year)}}
        out[fund] = res
    return out


# ---------------------------------------------------------------- 4. timing rules via judge.py

STRAT_TEMPLATES = {
    "hold": ("from sigma_core import build_hold\n\nNAME, DATA, on_bar = build_hold({m}, "
             "\"Portfolio: hold today's holdings\")\n"),
    "trend200": ("from trend_core import build_trend\n\nNAME, DATA, on_bar = build_trend({m}, "
                 "\"Portfolio: 200-day trend filter\")\n"),
    "turtle": ("from turtle_core import build\n\nNAME, DATA, on_bar = build({m}, "
               "\"Portfolio: Turtle breakout\")\n"),
}


def timing(bars, symbols):
    import make_data
    start = pd.Timestamp(TIMING_FROM) - pd.Timedelta(days=400)
    ok = [s for s in symbols if s in bars and bars[s].index.min().tz_localize(None) <= start]
    make_data.DATA = PDATA
    rows = []
    for s in ok + ["SPY", "QQQ"]:
        b = bars[s]
        k = b["Adj Close"] / b["Close"]
        df = pd.DataFrame({"open": b["Open"] * k, "high": b["High"] * k, "low": b["Low"] * k,
                           "close": b["Adj Close"], "volume": b["Volume"]})
        make_data.write_feed(s, df)
        rows.append({"market": s, "name": s, "group": "stock", "quote": "USD", "spread_fixed": 0.0,
                     "spread_pct": make_data.SPREAD_PCT, "commission_usd_per_lot": 0.0, "lot_size": 0,
                     "financing_long_pct_per_day": 0.0, "financing_short_pct_per_day": 0.0,
                     "triple_day": "Fri"})
    pd.DataFrame(rows).to_csv(os.path.join(PDATA, "markets.csv"), index=False)
    os.makedirs(STRAT, exist_ok=True)
    res = {"from": TIMING_FROM, "stocks": len(ok), "left_out_too_new": len(set(symbols) - set(ok))}
    runs = dict(STRAT_TEMPLATES)
    runs["hold_spy"] = STRAT_TEMPLATES["hold"].replace("today's holdings", "SPY")
    runs["hold_qqq"] = STRAT_TEMPLATES["hold"].replace("today's holdings", "QQQ")
    for key, tmpl in runs.items():
        m = '["SPY"]' if key == "hold_spy" else '["QQQ"]' if key == "hold_qqq" else repr(ok)
        path = os.path.join(STRAT, f"portfolio_{key}.py")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(f'"""Generated by portfolio_study.py."""\n{tmpl.format(m=m)}')
        cmd = [sys.executable, os.path.join(HERE, "judge.py"), "run", path, "--from", TIMING_FROM,
               "--data", PDATA, "--out", RESULTS, "--no-log"]
        p = subprocess.run(cmd, cwd=HERE, capture_output=True, text=True)
        folder = next((os.path.join(RESULTS, d) for d in sorted(os.listdir(RESULTS), key=lambda d: -os.path.getmtime(
            os.path.join(RESULTS, d))) if os.path.isfile(os.path.join(RESULTS, d, "summary.json"))), None)
        if p.returncode != 0 or folder is None:
            res[key] = {"error": (p.stderr or p.stdout)[-400:]}
            continue
        with open(os.path.join(folder, "summary.json"), encoding="utf-8") as fh:
            s = json.load(fh)
        o = s["overall"]
        res[key] = {"cagr": o["cagr"], "max_drawdown": o["max_drawdown"], "trades": o["trades"],
                    "result_folder": os.path.basename(folder),
                    "by_year": {r["year"]: r["total_return"] for r in s["by_year"]}}
    return res


# ---------------------------------------------------------------- report

def pct(x, sign=True):
    if x is None or (isinstance(x, float) and math.isnan(x)):
        return "n/a"
    return f"{x:+.1%}" if sign else f"{x:.1%}"


def report(out):
    L = [f"Portfolio study, {out['as_of']}. Prices in Canadian dollars. Research only, not advice.", ""]
    L.append("== Holdings")
    for f, v in out["funds"].items():
        L.append(f"  {f}: {v['holdings']} holdings, C${v['value_cad']:,.0f}; no price history: "
                 f"{', '.join(v['no_prices']) or 'none'}")
    L += ["", "== 1. Stress replay: today's weights held through past sell-offs (return over the window)",
          "   coverage = share of today's weight that existed and had prices then; the rest is left out"]
    cols = list(out["funds"]) + BENCH
    L.append("  " + "window".ljust(20) + "".join(c[:16].rjust(17) for c in cols))
    for r in out["stress"]:
        cells = []
        for c in cols:
            v = r[c]
            cov = f" ({v['coverage']:.0%})" if "coverage" in v else ""
            cells.append(f"{pct(v['return'])}{cov}".rjust(17))
        L.append("  " + r["window"].ljust(20) + "".join(cells))
    L += ["", "   Last two years, today's weights:"]
    for f, v in out["risk"].items():
        L.append(f"  {f}: volatility {pct(v['annual_vol'], False)}/yr (SPY {pct(v['spy_annual_vol'], False)}), "
                 f"beta vs SPY {v['beta_vs_spy']:.2f}, corr SPY {v['corr_spy']:.2f} / QQQ {v['corr_qqq']:.2f}, "
                 f"worst day {pct(v['worst_day'])} ({v['worst_day_date']})")
    L += ["", "== 2. Concentration (all funds combined, last two years)"]
    c = out["concentration"]
    L.append(f"  {c['holdings']} holdings ({c['measured']} with two years of prices). By weight they act like "
             f"{c['naive_effective_n']:.0f} equal positions; after correlation, like {c['independent_bets']:.1f} "
             f"independent bets. One common factor explains {c['first_factor_share']:.0%} of the movement.")
    L.append(f"  Groups that move together (average correlation >= {CLUSTER_CORR}):")
    for g in c["groups"][:8]:
        L.append(f"    {g['size']:3d} holdings, {pct(g['weight'], False)} of money, {pct(g['risk_share'], False)} "
                 f"of risk, corr {g['avg_corr']:.2f}, mostly {g['main_sector']}: {', '.join(g['top'])}")
    L.append("  Largest risk carriers: " + ", ".join(
        f"{t['symbol']} {pct(t['risk_share'], False)} of risk on {pct(t['weight'], False)} of money"
        for t in c["top_risk"][:6]))
    L.append("  Sectors by money: " + ", ".join(f"{k} {pct(v, False)}" for k, v in list(c["sectors"].items())[:8]))
    L += ["", "== 3. Real track record: what the held stocks returned each day, chained (price only, no cash,",
          "   no dividends on either side; deposits and withdrawals do not affect it)"]
    for f, v in out["track_record"].items():
        h = v["holdings"]
        L.append(f"  {f} ({v['from']} to {v['to']}, {v['years']:.1f} yrs): holdings {pct(h['total'])}"
                 f" ({pct(h['annual'])}/yr, max DD {pct(h['max_drawdown'], False)})  |  "
                 + "  ".join(f"{b} {pct(v[b]['total'])} ({pct(v[b]['annual'])}/yr)" for b in BENCH))
        years = sorted(h["by_year"])
        L.append("     by year, holdings minus SPY: " + "  ".join(
            f"{y} {pct(h['by_year'][y] - v['SPY']['by_year'].get(y, float('nan')))}" for y in years))
        if v["bad_prices_dropped"]:
            L.append(f"     {v['bad_prices_dropped']} position-days with a >75% one-day jump were dropped as bad "
                     f"prices, e.g. {'; '.join(v['bad_price_examples'])}")
    t = out.get("timing")
    if t:
        L += ["", f"== 4. Timing rules on today's holdings, judge.py from {t['from']} ({t['stocks']} stocks old enough,"
              f" {t['left_out_too_new']} too new). Local-currency prices.",
              "   Every line here uses today's picks, so all are flattered; compare them with each other."]
        for k in ["hold", "trend200", "turtle", "hold_spy", "hold_qqq"]:
            v = t.get(k, {})
            if "error" in v:
                L.append(f"  {k:9s} failed: {v['error'][-200:]}")
            elif v:
                L.append(f"  {k:9s} {pct(v['cagr'])}/yr, max drawdown {pct(v['max_drawdown'], False)}, "
                         f"{v['trades']} trades")
    return "\n".join(L) + "\n"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--refresh", action="store_true")
    ap.add_argument("--skip-timing", action="store_true")
    a = ap.parse_args()

    conn = _conn()
    holdings = load_holdings(conn)
    hist = load_history(conn)
    conn.close()

    bars, raw, adj, symbol_of = fetch_prices(holdings, a.refresh)
    holdings["symbol"] = (holdings.ticker + "|" + holdings.currency).map(symbol_of)
    usd_syms = set(holdings.loc[holdings.currency == "USD", "symbol"].dropna()) | {"SPY", "QQQ"}
    usdcad = float(raw[FX].dropna().iloc[-1])
    holdings["value_cad"] = np.where(holdings.currency == "USD", holdings.mv * usdcad, holdings.mv)
    raw_cad, adj_cad = to_cad(raw, usd_syms), to_cad(adj, usd_syms)
    rets_cad = adj_cad.pct_change(fill_method=None)

    priced = holdings.dropna(subset=["symbol"])
    weights = {}
    for fund, g in list(priced.groupby("fund")) + [("All funds", priced)]:
        w = g.groupby("symbol").value_cad.sum()
        weights[fund] = (w / w.sum()).to_dict()
    sector_of = priced.drop_duplicates("symbol").set_index("symbol").sector.to_dict()

    out = {"as_of": str(date.today()), "usdcad": usdcad, "funds": {}}
    for fund, g in holdings.groupby("fund"):
        out["funds"][fund] = {"holdings": len(g), "value_cad": float(g.value_cad.sum()),
                              "no_prices": sorted(g.loc[g.symbol.isna(), "ticker"])}
    out["stress"] = stress(rets_cad, weights)
    out["risk"] = {f: risk_profile(rets_cad, w) for f, w in weights.items()}
    out["concentration"] = concentration(rets_cad, weights["All funds"], sector_of)
    out["track_record"] = track_record(hist, raw_cad)
    if not a.skip_timing:
        out["timing"] = timing(bars, sorted(set(priced.symbol)))

    os.makedirs(RESULTS, exist_ok=True)
    with open(os.path.join(RESULTS, "portfolio_study.json"), "w", encoding="utf-8") as fh:
        json.dump(out, fh, indent=1, default=str)
    text = report(out)
    with open(os.path.join(RESULTS, "portfolio_study.txt"), "w", encoding="utf-8") as fh:
        fh.write(text)
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
