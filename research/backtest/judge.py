#!/usr/bin/env python3
# Vendored from github.com/Revelio-Trading/ai-trading-contest (MIT, see LICENSE in this folder), v1.0.
# Local change: NaT given an explicit ns unit (NumPy 2.5 deprecation). Nothing else changed.
"""
judge.py: the backtest program of the AI strategy contest.

The four AIs tested their strategies with this file, and the final ranking was made with it too.
It needs Python 3 with numpy and pandas (tested with Python 3.13).

HOW TO USE IT (from a terminal, in the folder of this file)

    python judge.py info
        Shows the price files it finds in the data folder, and the trading costs.

    python judge.py run strategies/grok.py
        Backtests one strategy file from the first bar of the data. It prints the result, saves it in
        the results folder and adds a line to judge_log.csv.

    python judge.py run strategies/grok.py --from 2021-01-01
        The same, with a new account on that date. The bars before it are history only.
        The unseen years of the contest were run this way.

    python judge.py check strategies/grok.py
        Looks for a strategy that uses future bars, or that gives different orders on the same data.
        It also checks that the strategy can run from a new account in the middle of the history.

HOW IT WORKS
  The judge replays the market bar by bar. Every time a bar closes, it calls the strategy's function
  on_bar(ctx). Through ctx the strategy sees only the bars that have already closed, and it answers
  with orders. An order is filled on a later bar, never on a bar the strategy has already seen.

THE RULES (the same for every strategy)

  The account
  - It starts with 10,000 US dollars.
  - A strategy gives the size of a trade as a percentage of the account value at the moment the order
    is filled: either the value of the trade (100 = the whole account, 300 = three times the account),
    or the loss it plans at the stop loss price, before commission and financing. If the price jumps
    over the stop loss, the loss can be bigger.
  - Leverage limit 1:30: all open trades together can be worth at most 30 times the account. An order
    that would pass the limit is made smaller. (A price move after the entry can still push it higher.)
  - If the account value falls to zero, the account is dead. It cannot go below zero.

  Orders and prices
  - Every order is a market order. It is filled at the open of the next bar. Example with 5-minute
    bars: the strategy decides when the 9:25 bar closes, and the order is filled at the open of the
    9:30 bar. There are no limit orders, no stop orders to enter a trade and no take-profit orders.
  - The prices in the data are bid prices. A buy is filled at the bid plus the spread, a sell at the
    bid. So every trade pays the spread once.
  - A stop loss is filled at its price when a later bar reaches it. If a bar opens beyond the stop
    loss, it is filled at that open.
  - When trades are closed and opened at the same moment, the exits are done first. The size of a new
    trade is worked out from the account value at that moment.
  - A strategy can read several markets and timeframes, but it can trade a market only on the fastest
    timeframe it reads, and only if that market's bars line up with the other bars it reads and with
    17:00 New York. If a strategy sends an order in a market it cannot trade, the judge stops and
    says why.

  Costs (the numbers are in data/markets.csv)
  - Commission: in US dollars per lot, charged once when the trade is opened, for the opening and
    the closing together. In forex one lot is 100,000 units.
  - Overnight financing: charged at 17:00 New York on every weekday a trade is held. It is a fixed
    percentage of the value of the trade, the same for buys and shorts. One weekday counts three
    times, to cover the weekend: Wednesday for forex, gold and silver, Friday for the other markets.

  The result
  - The account value is recorded every day at 17:00 New York, open trades included, and once more
    at the last bar of the data. The max drawdown is measured on those values.
  - Score = Calmar ratio = yearly return (compounded) / max drawdown. A strategy that does not make
    money has a score of 0.
  - A strategy needs at least 10 trades a year on average to be ranked.
"""
import argparse
import csv
import hashlib
import importlib.util
import json
import math
import os
import sys
import time as _time
from datetime import datetime, timezone

import numpy as np
import pandas as pd

VERSION = "1.0"                # the version on GitHub
START_CASH = 10_000.0          # every account starts with this many US dollars
MAX_LEVERAGE = 30.0            # all open trades together: at most 30 times the account
MIN_TRADES_PER_YEAR = 10       # below this average a strategy is not ranked
NY = "America/New_York"        # the trading day ends at 17:00 New York
# The timeframes the judge knows, and their length in minutes.
TF_MINUTES = {"M1": 1, "M5": 5, "M15": 15, "M30": 30, "H1": 60, "H4": 240, "D1": 1440}
# Lengths of time in nanoseconds. The judge counts time in nanoseconds since 1 January 1970.
MIN_NS = 60_000_000_000
DAY_NS = 1440 * MIN_NS
YEAR_NS = 365.25 * DAY_NS
LOG_FILE = "judge_log.csv"     # every run adds one line to this file


# --------------------------------------------------------------------------------------------- data

def _ns(x):
    """Turns dates and times (read as UTC) into plain numbers: nanoseconds since 1 January 1970.
    It gives the same kind of number on every pandas version."""
    t = pd.to_datetime(x, utc=True)
    if not isinstance(t, pd.DatetimeIndex):
        t = pd.DatetimeIndex(t)
    try:
        t = t.as_unit("ns")
    except AttributeError:          # pandas 1.x is always nanoseconds
        pass
    return np.asarray(t.tz_localize(None).asi8, dtype="int64")


def _ts(ns):
    """The opposite of _ns: a number of nanoseconds -> a date and time in UTC."""
    return pd.Timestamp(int(ns), tz="UTC")


def _read_table(base):
    """Opens a data file, saved as .csv or as .parquet. None if there is no such file."""
    if os.path.exists(base + ".csv"):
        return pd.read_csv(base + ".csv")
    if os.path.exists(base + ".parquet"):
        return pd.read_parquet(base + ".parquet")
    return None


def _daily_marks(first, last):
    """Every 17:00 New York from `first` to `last`. At these moments the judge charges the overnight financing
    and writes down the account value of the day."""
    d0 = _ts(first).tz_convert(NY).normalize().tz_localize(None) - pd.Timedelta(days=1)
    d1 = _ts(last).tz_convert(NY).normalize().tz_localize(None) + pd.Timedelta(days=1)
    wall = pd.date_range(d0, d1, freq="D") + pd.Timedelta(hours=17)
    # ambiguous= and nonexistent= say what to do on the two days a year when New York changes its clock.
    marks = _ns(wall.tz_localize(NY, ambiguous=np.ones(len(wall), dtype=bool),
                                 nonexistent="shift_forward").tz_convert("UTC"))
    return marks[(marks >= first) & (marks <= last)]


def _close_times(t, tf):
    """The moment each bar closes. A bar of up to one hour closes a fixed number of minutes after it opens.
    4-hour and daily bars follow the New York clock: a daily bar runs from 17:00 to 17:00 New York."""
    if tf in ("H4", "D1"):
        step = pd.Timedelta(days=1) if tf == "D1" else pd.Timedelta(hours=4)
        wall = pd.DatetimeIndex(t.view("datetime64[ns]"), tz="UTC").tz_convert(NY).tz_localize(None) + step
        return _ns(wall.tz_localize(NY, ambiguous=np.ones(len(wall), dtype=bool),
                                    nonexistent="shift_forward").tz_convert("UTC"))
    return t + TF_MINUTES[tf] * MIN_NS


class Feed:
    """The bars of one market on one timeframe, for example the 5-minute bars of EURUSD.
    The time of a bar is the moment it OPENS, in UTC. A strategy can read the bars but not change them."""

    def __init__(self, market, tf, df, end_ns=None):
        need = ["time", "open", "high", "low", "close"]
        miss = [c for c in need if c not in df.columns]
        if miss:
            raise ValueError(f"{market}_{tf}: missing column(s) {miss}")
        t = _ns(df["time"])
        t_close = _close_times(t, tf)
        keep = np.ones(len(t), dtype=bool) if end_ns is None else t_close <= end_ns     # only bars closed by then
        self.market, self.tf = market, tf
        self.t, self.t_close = t[keep], t_close[keep]
        if len(self.t) == 0:
            raise ValueError(f"{market}_{tf}: no bars")
        if np.any(np.diff(self.t) <= 0):
            raise ValueError(f"{market}_{tf}: bar times must be increasing with no duplicates")
        # How the future is kept away from a strategy: the real bars are stored in private arrays (their names
        # start with _). The arrays a strategy can read (open, high, ...) start empty, and a bar is copied into
        # them only when it has closed. So a bar that has not closed yet is simply not there.
        size = len(self.t)
        for c in ("open", "high", "low", "close", "volume"):
            a = df[c].to_numpy(dtype="float64")[keep] if c in df.columns else np.zeros(size)
            setattr(self, "_" + c, np.ascontiguousarray(a))
            setattr(self, c, np.full(size, np.nan))
        self._time = self.t.view("datetime64[ns]")
        self.time = np.full(size, np.datetime64("NaT", "ns"), dtype="datetime64[ns]")
        self.n = 0            # how many bars have closed so far
        self.fresh = False    # did a bar of this feed close at the current moment
        self._view = None
        self._view_n = -1

    def reveal(self, a, b):
        """The bars from number a up to b-1 have closed: copy them where the strategy can read them."""
        self.time[a:b] = self._time[a:b]
        self.open[a:b] = self._open[a:b]
        self.high[a:b] = self._high[a:b]
        self.low[a:b] = self._low[a:b]
        self.close[a:b] = self._close[a:b]
        self.volume[a:b] = self._volume[a:b]


class Bars:
    """What a strategy gets from ctx.bars(...): every bar of one market and timeframe that has closed so far,
    the oldest first. b.close[-1] is the close of the bar that just closed. len(b) is the number of bars."""
    __slots__ = ("time", "open", "high", "low", "close", "volume")

    def __init__(self, f, n):
        for name in self.__slots__:
            v = getattr(f, name)[:n]
            v.setflags(write=False)
            setattr(self, name, v)

    def __len__(self):
        return len(self.close)

    def frame(self, n=None):
        """The last n bars (or all) as a pandas DataFrame. Slower than the arrays."""
        s = slice(None) if n is None else slice(-n, None)
        return pd.DataFrame({"open": self.open[s], "high": self.high[s], "low": self.low[s],
                             "close": self.close[s], "volume": self.volume[s]}, index=pd.DatetimeIndex(self.time[s], name="time"))


WEEKDAYS = ["mon", "tue", "wed", "thu", "fri"]


class Market:
    """One market: its costs from markets.csv, its open trades and its waiting orders."""
    __slots__ = ("code", "quote", "spread_fixed", "spread_pct", "comm", "comm_unit", "fin_long", "fin_short", "triple",
                 "ex", "last", "trades", "orders", "no_trade")

    def __init__(self, code, row):
        g = lambda k: float(row.get(k, 0) or 0)
        self.code = code
        self.quote = str(row.get("quote", "USD") or "USD").upper()
        self.spread_fixed = g("spread_fixed")                       # the spread as a price difference
        self.spread_pct = g("spread_pct") / 100.0                   # the spread as a percentage of the price
        self.comm = g("commission_pct") / 100.0                     # commission in % of the trade value, whole trade
        # Commission per lot. lot_size is the number of units in one lot. A market with no commission per lot has
        # lot_size 0 in markets.csv, and then its commission per unit is 0.
        lot = g("lot_size")
        self.comm_unit = g("commission_usd_per_lot") / lot if lot > 0 else 0.0      # US dollars per unit, whole trade
        self.fin_long = g("financing_long_pct_per_day") / 100.0     # financing: % of the trade value a day, + is a cost
        self.fin_short = g("financing_short_pct_per_day") / 100.0
        day = str(row.get("triple_day", "") or "Fri").strip().lower()[:3]   # the weekday that is charged three times
        if day == "nan":
            day = "fri"
        if day not in WEEKDAYS:
            raise ValueError(f"{code}: triple_day must be one of Mon Tue Wed Thu Fri, not {row.get('triple_day')!r}")
        self.triple = WEEKDAYS.index(day)
        self.ex = None        # the bars its orders are filled on: its fastest timeframe in the strategy's DATA
        self.last = None      # the last known bid price
        self.trades = []
        self.orders = []


def load_markets(data_dir):
    """Reads markets.csv: one line per market, with its costs."""
    path = os.path.join(data_dir, "markets.csv")
    if not os.path.exists(path):
        raise FileNotFoundError(f"{path} not found (it holds the costs of every market)")
    df = pd.read_csv(path)
    return {str(r["market"]).upper(): r for r in df.to_dict("records")}


# ------------------------------------------------------------------------------------ trades, orders

class Trade:
    """One trade, open or closed. side is +1 for a buy (long) and -1 for a short.
    entry and exit are the prices it was really filled at, spread included."""
    __slots__ = ("id", "market", "side", "units", "entry", "entry_ns", "stop", "tag", "exit", "exit_ns",
                 "reason", "commission", "financing", "gross", "cut", "_close_at")

    @property
    def is_long(self):
        return self.side > 0

    @property
    def entry_time(self):
        return _ts(self.entry_ns)

    def __repr__(self):
        return (f"Trade({self.id} {'long' if self.side > 0 else 'short'} {self.market} units={self.units:.6g} "
                f"entry={self.entry:.6g} stop={self.stop})")


class Order:
    """A market order that waits for the next bar's open."""
    __slots__ = ("id", "market", "side", "risk_pct", "size_pct", "stop", "tag", "t", "expire")

    def __repr__(self):
        return f"Order({self.id} {'buy' if self.side > 0 else 'sell'} {self.market})"


def _r(x):
    """Rounds a number to 10 digits for the list of orders. None stays None."""
    return None if x is None else float(f"{float(x):.10g}")


# -------------------------------------------------------------------------------------- the context

class Ctx:
    """What a strategy gets in on_bar(ctx): the bars, the account, the open trades, and the ways to send orders.
    Everything in it is known at the current moment. Nothing comes from the future."""

    def __init__(self, eng):
        self._e = eng
        self.state = {}       # the strategy's own memory, kept from one call to the next

    @property
    def now(self):
        """The current moment (UTC). A bar has just closed."""
        return _ts(self._e.now)

    @property
    def equity(self):
        """Account value in US dollars, open trades included."""
        return self._e._equity()

    @property
    def balance(self):
        """Account value without the open trades."""
        return self._e.balance

    def bars(self, market, timeframe):
        """Every closed bar of one market and timeframe listed in the strategy's DATA, as numpy arrays:
        .time .open .high .low .close .volume"""
        f = self._e.feeds.get((market, timeframe))
        if f is None:
            raise KeyError(f"({market!r}, {timeframe!r}) is not in DATA")
        if f._view_n != f.n:
            f._view, f._view_n = Bars(f, f.n), f.n
        return f._view

    def new_bar(self, market, timeframe):
        """True when a bar of this market and timeframe has just closed."""
        return self._e.feeds[(market, timeframe)].fresh

    def price(self, market):
        """Last known bid price of a market (None before its first bar)."""
        return self._e.mk[market].last

    def positions(self, market=None):
        """Open trades (all, or of one market)."""
        e = self._e
        if market is not None:
            return list(e.mk[market].trades)
        return [t for m in e.mlist for t in m.trades]

    def orders(self, market=None):
        """Orders still waiting (all, or of one market)."""
        e = self._e
        if market is not None:
            return list(e.mk[market].orders)
        return [o for m in e.mlist for o in m.orders]

    def buy(self, market, risk_pct=None, size_pct=None, stop=None, expire_bars=None, tag="", **other):
        """Open a long trade (a buy) with a market order. It is filled at the open of the next bar.
        The size: give ONE of these two
            risk_pct  - the percentage of the account the trade plans to lose if the stop loss is hit (needs stop=)
            size_pct  - the value of the trade as a percentage of the account (100 = the whole account,
                        300 = three times the account)
        stop= is the price of the stop loss. With size_pct it can be left out.
        expire_bars= cancels an order that is still waiting after that many bars. It counts the time of the bars,
        so a missing bar is not waited for."""
        return self._e._order(+1, market, risk_pct, size_pct, stop, expire_bars, tag, other)

    def sell(self, market, risk_pct=None, size_pct=None, stop=None, expire_bars=None, tag="", **other):
        """Open a short trade. Same arguments as buy()."""
        return self._e._order(-1, market, risk_pct, size_pct, stop, expire_bars, tag, other)

    def close(self, what=None):
        """Close at the next bar's open: one Trade, every trade of a market ("EURUSD"), or everything (no argument)."""
        e = self._e
        trades = [what] if isinstance(what, Trade) else self.positions(what)
        for t in trades:
            if t._close_at is None and t.exit_ns is None:
                t._close_at = e.now
                e.order_log.append((e.now, "close", t.market, t.id))

    def cancel(self, what=None):
        """Cancel waiting orders: one Order, every order of a market, or all of them."""
        e = self._e
        for o in ([what] if isinstance(what, Order) else self.orders(what)):
            m = e.mk[o.market]
            if o in m.orders:
                m.orders.remove(o)
                e.order_log.append((e.now, "cancel", o.market, o.id))


# --------------------------------------------------------------------------------------- the engine

class Engine:
    """One backtest: it loads the strategy and its data, replays the bars, fills the orders and keeps the account."""

    def __init__(self, strategy_path, data_dir="data", end=None, start=None):
        self.path = strategy_path
        self.mod = _load_strategy(strategy_path)
        self.data_dir = data_dir
        end_ns = None if end is None else int(_ns([end])[0])
        self.start_ns = None if start is None else int(_ns([start])[0])
        self.late_start = False
        specs = load_markets(data_dir)
        data = getattr(self.mod, "DATA", None)
        if not data:
            raise ValueError('the strategy file needs DATA, for example DATA = [("EURUSD", "H1")]')
        self.feeds, self.mk = {}, {}
        for item in data:
            market, tf = str(item[0]).upper(), str(item[1]).upper()
            if tf not in TF_MINUTES:
                raise ValueError(f"unknown timeframe {tf!r}; use one of {list(TF_MINUTES)}")
            if market not in specs:
                raise ValueError(f"{market} is not in markets.csv")
            df = _read_table(os.path.join(data_dir, f"{market}_{tf}"))
            if df is None:
                raise FileNotFoundError(f"no data file {market}_{tf}.csv in {data_dir!r}; ask for it or pick another feed")
            self.feeds[(market, tf)] = Feed(market, tf, df, end_ns)
            if market not in self.mk:
                self.mk[market] = Market(market, specs[market])
        self.mlist = list(self.mk.values())
        self.feed_list = list(self.feeds.values())
        for m in self.mlist:
            m.ex = min((f for f in self.feed_list if f.market == m.code), key=lambda f: TF_MINUTES[f.tf])
        self.fast = min(TF_MINUTES[f.tf] for f in self.feed_list)      # the strategy's fastest timeframe (minutes)
        # Which markets can be traded. The strategy is called every time a bar closes, in any of its markets and
        # timeframes, and the financing is charged at 17:00 New York. Neither may happen in the middle of a bar of
        # a market that is traded, because the judge works through such a bar from its open to its close in one
        # step. So a market can be traded only on the strategy's fastest timeframe, and only if its bars line up.
        calls = np.unique(np.concatenate([f.t_close for f in self.feed_list]))
        moments = np.union1d(calls, _daily_marks(int(min(f.t[0] for f in self.feed_list)), int(calls[-1])))
        for m in self.mlist:
            inside = (np.searchsorted(moments, m.ex.t_close, side="left")
                      - np.searchsorted(moments, m.ex.t, side="right"))
            if TF_MINUTES[m.ex.tf] != self.fast:
                m.no_trade = f"DATA has it on {m.ex.tf} only, and orders need the strategy's fastest timeframe"
            elif (inside > 0).any():
                bar = _ts(m.ex.t[int(np.argmax(inside > 0))])
                m.no_trade = ("its bars do not line up: a bar of another feed closes, or it is 17:00 New York, "
                              f"inside its bar of {bar:%Y-%m-%d %H:%M}")
            else:
                m.no_trade = None
        self.fx_from = None
        if any(m.quote != "USD" for m in self.mlist):
            fx = _read_table(os.path.join(data_dir, "fx_daily"))
            if fx is None:
                raise FileNotFoundError("fx_daily.csv not found (needed for markets not priced in US dollars)")
            self.fx_from = _ns(fx["date"]) + DAY_NS          # the rate of a day is used from the next day on (UTC)
            self.fx_cols = {c.upper(): fx[c].to_numpy(dtype="float64") for c in fx.columns if c != "date"}
            for m in self.mlist:
                if m.quote != "USD" and m.quote not in self.fx_cols:
                    raise ValueError(f"fx_daily.csv has no column {m.quote} (needed for {m.code})")
        self._fx_day, self._fx_row = None, {}
        self.balance = START_CASH
        self.now = 0
        self.dead = False
        self.dead_ns = None
        self.next_id = 1
        self.closed = []
        self.order_log = []
        self.rejected = []
        self.n_cut = 0
        self.mark_t, self.mark_eq = [], []
        self.ctx = Ctx(self)

    # ---- helpers
    def _q(self, m):
        """How many US dollars one unit of the market's price currency is worth (1 for a market priced in dollars).
        The rate of the day before is used, from fx_daily.csv."""
        if m.quote == "USD":
            return 1.0
        day = self.now // DAY_NS
        if day != self._fx_day:
            i = int(np.searchsorted(self.fx_from, self.now, side="right")) - 1
            if i < 0:                                  # a missing rate is never replaced by a later one
                raise ValueError(f"fx_daily.csv has no value yet on {_ts(self.now):%Y-%m-%d}: it starts too late")
            self._fx_row = {c: float(a[i]) for c, a in self.fx_cols.items()}
            self._fx_day = day
        rate = self._fx_row[m.quote]
        if not 0.0 < rate < math.inf:
            raise ValueError(f"fx_daily.csv has no usable {m.quote} value for {_ts(self.now):%Y-%m-%d}")
        return rate

    def _equity(self):
        """The account value now: the balance plus the result of every open trade at the last known price."""
        eq = self.balance
        for m in self.mlist:
            if m.trades:
                q = self._q(m)
                bid = m.last
                ask = bid + m.spread_fixed + m.spread_pct * bid
                for t in m.trades:
                    eq += t.units * ((bid - t.entry) if t.side > 0 else (t.entry - ask)) * q
        return eq

    def _order(self, side, market, risk_pct, size_pct, stop, expire_bars, tag, other):
        """Checks an order sent by the strategy and puts it in the waiting list of its market."""
        if other:
            raise ValueError(f"not supported: {', '.join(sorted(other))}. Every order is a market order, and stop= "
                             "is the only price it can carry")
        if market not in self.mk:
            raise ValueError(f"{market!r} is not in DATA")
        if (risk_pct is None) == (size_pct is None):
            raise ValueError("give exactly one of risk_pct= or size_pct=")
        if risk_pct is not None and stop is None:
            raise ValueError("risk_pct= needs stop= (use size_pct= for a trade without a stop loss)")
        size = risk_pct if risk_pct is not None else size_pct
        for name, v in (("size", size), ("stop", stop)):
            number = isinstance(v, (int, float, np.floating, np.integer)) and math.isfinite(v) and v > 0
            if v is not None and not number:
                raise ValueError(f"{name} must be a positive number, got {v!r}")
        m = self.mk[market]
        if m.no_trade:
            raise ValueError(f"{market} can be read but not traded: {m.no_trade}")
        o = Order()
        o.id, self.next_id = self.next_id, self.next_id + 1
        o.market, o.side = market, side
        o.risk_pct = None if risk_pct is None else float(risk_pct)
        o.size_pct = None if size_pct is None else float(size_pct)
        o.stop = None if stop is None else float(stop)
        o.tag, o.t = str(tag), self.now
        o.expire = None if expire_bars is None else self.now + int(expire_bars) * TF_MINUTES[m.ex.tf] * MIN_NS
        m.orders.append(o)
        self.order_log.append((self.now, "buy" if side > 0 else "sell", market, _r(o.risk_pct), _r(o.size_pct),
                               _r(o.stop), expire_bars))
        return o

    def _open(self, m, od, px, t):
        """Fills a waiting order at the price px and opens the trade: it works out the size, applies the 1:30
        leverage limit and charges the commission."""
        eq = self._equity()
        if eq <= 0:
            return None
        q = self._q(m)
        if od.risk_pct is not None:
            dist = (px - od.stop) * od.side
            if dist <= 0:
                self.rejected.append((t, m.code, od.id, "the stop loss is on the wrong side of the fill price"))
                return None
            units = eq * od.risk_pct / 100.0 / (dist * q)
        else:
            units = eq * od.size_pct / 100.0 / (px * q)
        # The leverage limit: add up the value of the trades that are already open, and see how much room is left.
        gross = 0.0
        for mm in self.mlist:
            if mm.trades:
                qq = self._q(mm)
                for tr in mm.trades:
                    gross += tr.units * mm.last * qq
        room = MAX_LEVERAGE * eq - gross
        bid = (px - m.spread_fixed) / (1.0 + m.spread_pct) if od.side > 0 else px
        cost = (m.spread_fixed + m.spread_pct * bid) * q + px * q * m.comm + m.comm_unit     # entry costs of one unit
        most = room / (bid * q + MAX_LEVERAGE * cost)          # the cap must still hold after the entry costs are paid
        cut = units > most
        if cut:
            if most <= 0:
                self.rejected.append((t, m.code, od.id, "leverage cap 1:30 already reached"))
                return None
            units = most
            self.n_cut += 1
        value = units * px * q
        tr = Trade()
        tr.id, tr.market, tr.side, tr.units = od.id, m.code, od.side, units
        tr.entry, tr.entry_ns, tr.stop, tr.tag = px, t, od.stop, od.tag
        tr.exit = tr.exit_ns = tr.reason = None
        tr.commission = value * m.comm + units * m.comm_unit
        tr.financing = 0.0
        tr.gross = 0.0
        tr.cut = cut
        tr._close_at = None
        self.balance -= tr.commission
        m.trades.append(tr)
        return tr

    def _close(self, m, tr, px, t, reason):
        """Closes a trade at the price px: its result goes to the balance, and the trade goes to the closed list."""
        tr.gross = tr.side * tr.units * (px - tr.entry) * self._q(m)
        self.balance += tr.gross
        tr.exit, tr.exit_ns, tr.reason = px, t, reason
        m.trades.remove(tr)
        self.closed.append(tr)

    def _die(self, t):
        """The account value reached zero: everything is closed and the account stays at zero."""
        self.dead, self.dead_ns = True, t
        for m in self.mlist:
            for tr in m.trades[:]:
                ask = m.last + m.spread_fixed + m.spread_pct * m.last
                self._close(m, tr, m.last if tr.side > 0 else ask, t, "account dead")
            m.orders.clear()
        self.balance = 0.0

    def _sim(self, m, o, h, l, c, t, part=None):
        """Applies one bar of a market (open o, high h, low l, close c, opening time t) to its trades and orders.
        A bar is applied in three parts, in this order:
            "exits"    at the open: the trades the strategy asked to close, and stop losses the open has jumped over
            "entries"  at the open: the waiting orders are filled
            "rest"     stop losses reached later in the bar, then the close of the bar
        part=None applies all three."""
        sp = m.spread_fixed + m.spread_pct * o                  # the spread at the open
        if part is None or part == "exits":
            m.last = o                                 # from here on the account is valued at this open
            if m.trades:
                for tr in m.trades[:]:
                    if tr._close_at is not None and tr._close_at <= t:
                        self._close(m, tr, o if tr.side > 0 else o + sp, t, "strategy")
                    elif tr.stop is not None and (o <= tr.stop if tr.side > 0 else o + sp >= tr.stop):
                        self._close(m, tr, o if tr.side > 0 else o + sp, t, "stop")
                if self._equity() <= 0:                # a jump over a stop loss can cost more than the account holds
                    self._die(t)
        if part is None or part == "entries":
            for od in m.orders[:]:
                if od.t > t:
                    continue
                m.orders.remove(od)
                if od.expire is None or t < od.expire:
                    self._open(m, od, o + sp if od.side > 0 else o, t)
        if part == "exits" or part == "entries" or self.dead:
            return
        ah = h + m.spread_fixed + m.spread_pct * h              # the ask at the high of the bar
        for tr in m.trades[:]:
            if tr.stop is not None and (l <= tr.stop if tr.side > 0 else ah >= tr.stop):
                self._close(m, tr, min(tr.stop, o) if tr.side > 0 else max(tr.stop, o + sp), t, "stop")
        m.last = c
        # Was the account wiped out inside this bar? The trades of this market are valued together at one price:
        # the low or the high of the bar, whichever is worse for them as a whole.
        lowest = self._equity()
        if m.trades:
            lean = sum(tr.units * (1.0 if tr.side > 0 else -(1.0 + m.spread_pct)) for tr in m.trades)
            lowest += min((l - c) * lean, (h - c) * lean) * self._q(m)
        if lowest <= 0:
            self._die(t)

    def _bar(self, m, j, part=None):
        """Applies bar number j of a market. A market with no trade and no order only gets its last price updated."""
        ex = m.ex
        if not (m.trades or m.orders):
            if part != "entries":
                m.last = float(ex._open[j] if part == "exits" else ex._close[j])
            return
        self._sim(m, float(ex._open[j]), float(ex._high[j]), float(ex._low[j]), float(ex._close[j]), int(ex.t[j]),
                  part)

    def _mark(self, t):
        """17:00 New York: charge the financing of the day, record the account value.
        Financing is charged on weekdays. One weekday counts three times, to cover the weekend."""
        self.now = t                                   # currencies are converted at the rate known at this moment
        wd = None
        for m in self.mlist:
            if m.trades and (m.fin_long or m.fin_short):
                if wd is None:
                    wd = _ts(t).tz_convert(NY).weekday()
                if wd >= 5:
                    break
                k = 3.0 if wd == m.triple else 1.0
                q = self._q(m)
                for tr in m.trades:
                    cost = k * tr.units * m.last * q * (m.fin_long if tr.side > 0 else m.fin_short)
                    tr.financing += cost
                    self.balance -= cost
        eq = self._equity()
        if eq <= 0 and not self.dead:
            self._die(t)
            eq = 0.0
        self.mark_t.append(t)
        self.mark_eq.append(eq)

    # ---- the replay
    def run(self):
        """The replay. It goes through every moment at which a bar closes, in order of time. At each moment: the
        bars that end now are applied to the trades and orders, those bars become visible to the strategy, the daily
        accounts are done if it is 17:00 New York, and then the strategy is called."""
        feeds = self.feed_list
        ev = np.unique(np.concatenate([f.t_close for f in feeds]))
        done = [np.searchsorted(f.t_close, ev, side="right") for f in feeds]
        pairs = [(m, done[feeds.index(m.ex)]) for m in self.mlist]
        i0, first = 0, int(ev[0])
        if self.start_ns is not None and self.start_ns > ev[0]:
            # A start in the middle of the data: a new account on that date, with no trades and no orders.
            # Bars that closed before it are history. They are there from the first call, so indicators are ready.
            i0 = int(np.searchsorted(ev, self.start_ns, side="left"))
            if i0 >= len(ev):
                raise ValueError("no bars on or after the start date")
            for k, f in enumerate(feeds):
                f.n = int(done[k][i0 - 1])
                f.reveal(0, f.n)
            for m in self.mlist:
                if m.ex.n:
                    m.last = float(m.ex._close[m.ex.n - 1])
            first = self.start_ns
            self.late_start = True
        marks = _daily_marks(first, int(ev[-1]))
        nm, mi, nf = len(marks), 0, len(feeds)
        self.t0, self.t1 = first, int(ev[-1])
        self.now = self.t0
        ctx = self.ctx
        if hasattr(self.mod, "start"):
            self.mod.start(ctx)
        on_bar = self.mod.on_bar
        try:
            for i in range(i0, len(ev)):
                T = int(ev[i])
                while mi < nm and marks[mi] < T:       # daily marks that fall before this moment
                    self._mark(int(marks[mi]))
                    mi += 1
                self.now = T
                batch = [(m, j) for m, dn in pairs for j in range(m.ex.n, int(dn[i]))]
                if len(batch) > 1 and len({m.code for m, j in batch}) == len(batch):
                    # Several markets have a bar that ends now. What happens at the opens comes first, for all of
                    # them: every market is valued at its open, then exits, then entries. So an order filled at an
                    # open is sized on what the account was worth at the opens, and nothing that happened later in
                    # another market's bar is in that number.
                    for m, j in batch:
                        m.last = float(m.ex._open[j])
                    for part in ("exits", "entries"):
                        for m, j in batch:
                            self._bar(m, j, part)
                    for m, j in batch:
                        self._bar(m, j, "rest")
                        if self.dead:
                            break
                else:
                    for m, j in batch:
                        self._bar(m, j)
                        if self.dead:
                            break
                for k in range(nf):
                    f = feeds[k]
                    n_new = int(done[k][i])
                    if n_new > f.n:
                        f.reveal(f.n, n_new)
                        f.fresh = True
                        f.n = n_new
                    else:
                        f.fresh = False
                while mi < nm and marks[mi] <= T:
                    self._mark(int(marks[mi]))
                    mi += 1
                if self.dead:
                    break
                for m in self.mlist:                   # an order whose time is up is no longer waiting
                    if m.orders:
                        m.orders[:] = [od for od in m.orders if od.expire is None or od.expire > T]
                on_bar(ctx)
        except Exception as e:
            raise RuntimeError(f"the strategy failed at {_ts(self.now)}: {type(e).__name__}: {e}") from e
        while mi < nm:                                 # only after a dead account: the curve stays at zero
            self.mark_t.append(int(marks[mi]))
            self.mark_eq.append(0.0)
            mi += 1
        if not self.mark_t or self.mark_t[-1] < self.t1:
            self.mark_t.append(self.t1)
            self.mark_eq.append(0.0 if self.dead else self._equity())
        return self

    def all_trades(self):
        """Every trade of the run, closed or still open, in the order they were opened."""
        out = list(self.closed)
        for m in self.mlist:
            out.extend(m.trades)
        return sorted(out, key=lambda t: (t.entry_ns, t.id))


def _load_strategy(path):
    """Loads a strategy file as Python code. It must have a function on_bar(ctx)."""
    if not os.path.exists(path):
        raise FileNotFoundError(path)
    spec = importlib.util.spec_from_file_location(f"strategy_{abs(hash(path))}_{_time.perf_counter_ns()}", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    if not callable(getattr(mod, "on_bar", None)):
        raise ValueError("the strategy file needs a function on_bar(ctx)")
    return mod


# ------------------------------------------------------------------------------------------- scores

def measure(t, eq):
    """The numbers of a result. t: the times in nanoseconds, eq: the account value at each of them. The first
    point is the start. It gives the total return, the yearly return (CAGR), the max drawdown, the Calmar ratio
    and the score."""
    t = np.asarray(t, dtype="float64")
    eq = np.asarray(eq, dtype="float64")
    years = (t[-1] - t[0]) / YEAR_NS
    total = eq[-1] / eq[0] - 1.0
    if eq[-1] <= 0:
        cagr = -1.0
    elif years > 0:
        cagr = (eq[-1] / eq[0]) ** (1.0 / years) - 1.0
    else:
        cagr = 0.0
    peak = np.maximum.accumulate(eq)
    dd = float(((peak - eq) / peak).max())
    calmar = cagr / dd if dd > 0 else (float("inf") if cagr > 0 else 0.0)
    # A strategy that loses money has no meaningful Calmar: its score is 0 and it ranks below every winner, smaller loss first.
    score = calmar if cagr > 0 else 0.0
    return {"years": years, "end_value": float(eq[-1]), "total_return": total, "cagr": cagr, "max_drawdown": dd,
            "calmar": calmar, "score": score}


def score_report(eng):
    """The result of a run: the numbers of the whole period, and the numbers after each year, counted from the start."""
    start = eng.t0                                     # the first bar, or the start date of a late start
    t = np.concatenate([[start], np.array(eng.mark_t, dtype="int64")])
    eq = np.concatenate([[START_CASH], np.array(eng.mark_eq, dtype="float64")])
    trades = eng.all_trades()
    entry = np.array([tr.entry_ns for tr in trades], dtype="int64")
    total = measure(t, eq)
    total["trades"] = int(len(entry))
    total["trades_per_year"] = len(entry) / total["years"] if total["years"] > 0 else 0.0
    total["ranked"] = bool(total["trades_per_year"] >= MIN_TRADES_PER_YEAR)
    years = pd.DatetimeIndex(t.view("datetime64[ns]")).year.to_numpy()
    rows = []
    for y in sorted(set(years.tolist())):
        last = int(np.nonzero(years == y)[0][-1])
        if last == 0:
            continue
        r = measure(t[:last + 1], eq[:last + 1])
        r["year"] = int(y)
        r["trades"] = int((entry <= t[last]).sum())
        rows.append(r)
    return {"overall": total, "by_year": rows, "t": t, "eq": eq}


def _pct(x, plus=False):
    """A number as a percentage with one decimal, for printing."""
    return f"{x * 100:+.1f}%" if plus else f"{x * 100:.1f}%"


def _num(x):
    """A number with two decimals, for printing."""
    if x is None:
        return "none"
    return "inf" if math.isinf(x) else f"{x:.2f}"


def print_report(eng, rep, name):
    """Prints the result of a run on the screen."""
    o = rep["overall"]
    feeds = ", ".join(f"{f.market} {f.tf}" for f in eng.feed_list)
    print(f"Strategy : {name}")
    print(f"Data     : {feeds}   {_ts(rep['t'][0]).date()} -> {_ts(rep['t'][-1]).date()}")
    if eng.late_start:
        print(f"Start    : a new account on {_ts(eng.t0).date()}: ${START_CASH:,.0f}, no open trades, earlier bars are history")
    print(f"Result   : ${START_CASH:,.0f} -> ${o['end_value']:,.0f}   return {_pct(o['total_return'], True)}   "
          f"CAGR {_pct(o['cagr'], True)}   max drawdown {_pct(o['max_drawdown'])}   Calmar {_num(o['calmar'])}")
    note = ""
    if o["cagr"] <= 0:
        note = "   (not profitable: score 0, ranked below every profitable strategy)"
    print(f"SCORE    : {_num(o['score'])}{note}")
    rk = "" if o["ranked"] else f"   NOT RANKED: fewer than {MIN_TRADES_PER_YEAR} trades a year"
    print(f"Trades   : {o['trades']}  ({o['trades_per_year']:.1f} a year){rk}")
    if eng.dead:
        print(f"ACCOUNT DEAD on {_ts(eng.dead_ns).date()}: the account value reached zero.")
    if eng.n_cut:
        print(f"Note     : {eng.n_cut} order(s) were cut down by the 1:30 leverage cap.")
    if eng.rejected:
        print(f"Note     : {len(eng.rejected)} order(s) were rejected, first: {eng.rejected[0][3]} ({_ts(eng.rejected[0][0])})")
    print("After each year, counted from the start:")
    print("  year    account      CAGR   max DD   Calmar    score   trades")
    for r in rep["by_year"]:
        print(f"  {r['year']}  {r['end_value']:>10,.0f}  {_pct(r['cagr'], True):>8}  {_pct(r['max_drawdown']):>7}  "
              f"{_num(r['calmar']):>7}  {_num(r['score']):>7}  {r['trades']:>7}")


def save_results(eng, rep, name, out_dir, file_hash):
    """Saves the result of a run in three files: equity_daily.csv, trades.csv and summary.json."""
    os.makedirs(out_dir, exist_ok=True)
    with open(os.path.join(out_dir, "equity_daily.csv"), "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["time_utc", "account_value"])
        for t, e in zip(rep["t"], rep["eq"]):
            w.writerow([_ts(t).strftime("%Y-%m-%d %H:%M"), f"{e:.2f}"])
    with open(os.path.join(out_dir, "trades.csv"), "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["id", "market", "side", "units", "entry_time_utc", "entry_price", "exit_time_utc", "exit_price", "reason",
                    "stop", "price_result_usd", "commission_usd", "financing_usd", "net_result_usd",
                    "cut_by_leverage_cap", "tag"])
        for tr in eng.all_trades():
            gross = tr.gross
            if tr.exit_ns is None:
                m = eng.mk[tr.market]
                ask = m.last + m.spread_fixed + m.spread_pct * m.last
                gross = tr.units * ((m.last - tr.entry) if tr.side > 0 else (tr.entry - ask)) * eng._q(m)
            w.writerow([tr.id, tr.market, "long" if tr.side > 0 else "short", f"{tr.units:.6f}",
                        _ts(tr.entry_ns).strftime("%Y-%m-%d %H:%M"), f"{tr.entry:.8g}",
                        "" if tr.exit_ns is None else _ts(tr.exit_ns).strftime("%Y-%m-%d %H:%M"),
                        "" if tr.exit is None else f"{tr.exit:.8g}", tr.reason or "open at the end",
                        "" if tr.stop is None else f"{tr.stop:.8g}",
                        f"{gross:.2f}", f"{tr.commission:.2f}", f"{tr.financing:.2f}",
                        f"{gross - tr.commission - tr.financing:.2f}", int(tr.cut), tr.tag])
    summary = {"judge_version": VERSION, "strategy": name, "file": os.path.basename(eng.path), "file_sha1": file_hash,
               "feeds": [f"{f.market}_{f.tf}" for f in eng.feed_list],
               "account_started": _ts(eng.t0).strftime("%Y-%m-%d %H:%M"), "late_start": eng.late_start,
               "account_dead": eng.dead,
               "orders_cut_by_leverage_cap": eng.n_cut, "orders_rejected": len(eng.rejected),
               "overall": rep["overall"], "by_year": rep["by_year"]}
    with open(os.path.join(out_dir, "summary.json"), "w") as fh:
        json.dump(summary, fh, indent=1)


def _sha1(path):
    """The fingerprint (SHA-1) of a file. It changes when a single letter of the file changes."""
    with open(path, "rb") as fh:
        return hashlib.sha1(fh.read()).hexdigest()


def append_log(kind, eng, rep, file_hash, seconds, extra=""):
    """Adds one line to judge_log.csv for every run, so the number of test runs can be seen.
    Each line carries a fingerprint that is linked to the line before it."""
    prev, n = "start", 0
    if os.path.exists(LOG_FILE):
        with open(LOG_FILE, newline="") as fh:
            rows = list(csv.reader(fh))
        if len(rows) > 1:
            prev, n = rows[-1][-1], len(rows) - 1
    o = rep["overall"] if rep else {}
    row = [n + 1, datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"), kind, os.path.basename(eng.path), file_hash[:12],
           " ".join(f"{f.market}_{f.tf}" for f in eng.feed_list),
           str(_ts(rep["t"][0]).date()) if rep else "", str(_ts(rep["t"][-1]).date()) if rep else "",
           o.get("trades", ""), f"{o['cagr'] * 100:.2f}" if rep else "", f"{o['max_drawdown'] * 100:.2f}" if rep else "",
           _num(o["calmar"]) if rep else "", _num(o["score"]) if rep else "", f"{seconds:.1f}", extra]
    row.append(hashlib.sha1((prev + "|" + "|".join(map(str, row))).encode()).hexdigest()[:16])
    new = not os.path.exists(LOG_FILE)
    with open(LOG_FILE, "a", newline="") as fh:
        w = csv.writer(fh)
        if new:
            w.writerow(["run", "utc_time", "kind", "strategy_file", "file_sha1", "feeds", "first_day", "last_day", "trades",
                        "cagr_pct", "max_dd_pct", "calmar", "score", "seconds", "note", "chain"])
        w.writerow(row)


# ----------------------------------------------------------------------------------------- commands

def cmd_run(a):
    """The command "run": backtest a strategy, print the result, save it and add a line to the log."""
    t0 = _time.time()
    eng = Engine(a.strategy, a.data, end=a.to, start=a.start).run()
    rep = score_report(eng)
    name = getattr(eng.mod, "NAME", os.path.basename(a.strategy))
    h = _sha1(a.strategy)
    print_report(eng, rep, name)
    out = os.path.join(a.out, os.path.splitext(os.path.basename(a.strategy))[0])
    save_results(eng, rep, name, out, h)
    secs = _time.time() - t0
    if not a.no_log:
        append_log("run", eng, rep, h, secs, f"from {a.start}" if eng.late_start else "")
    print(f"Files    : {out}{os.sep}summary.json, equity_daily.csv, trades.csv   ({secs:.0f} s)")
    return eng, rep


# I added this check to highlight parts of a strategy that I want to check myself.
# These words are not banned. I just want to understand why the strategy needs to read files.
SUSPECT = ["open(", "read_csv", "read_parquet", "import os", "from os", "glob", "pathlib", "requests", "urllib", "socket",
           "subprocess", ".base", "ctx._", "._e", "shift(-", "datetime.now", "time.time", "import random", "random.", "__import__", "eval(",
           "exec(", "import judge", "from judge"]


def _run_on_cut_copy(strategy, data_dir, feeds, cut):
    """Rerun the strategy in an empty folder that holds only the bars that open before the cut.
    Of those, the judge uses the bars that have closed by the cut."""
    import shutil
    import tempfile
    cut_txt = _ts(cut).strftime("%Y-%m-%d %H:%M:%S")
    tmp = tempfile.mkdtemp(prefix="judge_cut_")
    here = os.getcwd()
    try:
        dd = os.path.join(tmp, os.path.basename(os.path.normpath(data_dir)) or "data")
        os.makedirs(dd)
        shutil.copy(os.path.join(data_dir, "markets.csv"), dd)
        fx = _read_table(os.path.join(data_dir, "fx_daily"))
        if fx is not None:
            fx[_ns(fx["date"]) + DAY_NS <= cut].to_csv(os.path.join(dd, "fx_daily.csv"), index=False)
        names = [f"{f.market}_{f.tf}" for f in feeds]
        for name in dict.fromkeys(names):
            df = _read_table(os.path.join(data_dir, name))
            df[_ns(df["time"]) < cut].to_csv(os.path.join(dd, name + ".csv"), index=False)
        os.chdir(tmp)
        return Engine(os.path.abspath(strategy) if os.path.isabs(strategy) else os.path.join(here, strategy), dd,
                      end=cut_txt).run()
    finally:
        os.chdir(here)
        shutil.rmtree(tmp, ignore_errors=True)


def cmd_check(a):
    """The command "check". First test: the strategy is run again on data that stops at three dates. Before each
    date its orders must be the same as in the full run. If they are not, it reads future bars, or it gives
    different answers on the same data. Second test: it must be able to run from a new account in the middle of
    the history."""
    t0 = _time.time()
    with open(a.strategy, encoding="utf-8", errors="replace") as fh:
        src = fh.read()
    found = [s for s in SUSPECT if s in src]
    if found:
        print("To look at by hand (may be harmless):", ", ".join(found))
    full = Engine(a.strategy, a.data, end=a.to).run()
    log = full.order_log
    span = full.t1 - full.t0
    seed = int(_sha1(a.strategy)[:6], 16) / float(0xFFFFFF)
    ok = True
    cuts = []
    first = max(int(f.t_close[0]) for f in full.feed_list)      # from here on every feed has a closed bar
    for frac in (0.40, 0.62, 0.84):
        cut = int(first + (full.t1 - first) * (frac + 0.1 * seed))
        part = _run_on_cut_copy(a.strategy, a.data, full.feed_list, cut)
        want = [x for x in log if x[0] < cut]
        got = [x for x in part.order_log if x[0] < cut]
        cuts.append(str(_ts(cut).date()))
        if want != got:
            ok = False
            k = next((i for i, (x, y) in enumerate(zip(want, got)) if x != y), min(len(want), len(got)))
            x = want[k] if k < len(want) else None
            y = got[k] if k < len(got) else None
            print(f"FAIL  data cut at {_ts(cut).date()}: order number {k + 1} is different.")
            print(f"      with all the data : {None if x is None else (str(_ts(x[0])),) + tuple(x[1:])}")
            print(f"      with the data cut : {None if y is None else (str(_ts(y[0])),) + tuple(y[1:])}")
            print("      The strategy reads bars from the future, or it gives different answers on the same data.")
    print(f"{'PASS' if ok else 'FAIL'}  future-bar check, data cut at {', '.join(cuts)}: "
          f"{len(log)} orders in the full run")
    # The final run starts a new account in the middle of the history (earlier bars are there, nothing else is).
    # A strategy that only gets going from the first bar of the data would never trade there.
    late = _ts(int(full.t0 + span * 0.55)).normalize()
    day = late.strftime("%Y-%m-%d")
    n_full = sum(1 for tr in full.all_trades() if tr.entry_ns >= late.value)
    try:
        n_late = len(Engine(a.strategy, a.data, end=a.to, start=day).run().all_trades())
    except Exception as e:  # noqa: BLE001
        n_late = None
        ok = False
        print(f"FAIL  late-start check: with a new account on {day} the strategy failed: {e}")
    if n_late is not None:
        if n_late == 0 and n_full >= 5:
            ok = False
            print(f"FAIL  late-start check: with a new account on {day} the strategy never trades "
                  f"(the full run has {n_full} trades after that date).")
            print("      The final run starts like this. Work from ctx.bars, or prepare your values in start(ctx).")
        else:
            print(f"PASS  late-start check, new account on {day}: {n_late} trades "
                  f"(the full run has {n_full} after that date)")
    secs = _time.time() - t0
    print(f"{'PASS' if ok else 'FAIL'}  ({secs:.0f} s)")
    if not a.no_log:
        append_log("check", full, score_report(full), _sha1(a.strategy), secs, "PASS" if ok else "FAIL")
    return ok


def cmd_info(a):
    """The command "info": lists the price files in the data folder and the costs of every market."""
    specs = load_markets(a.data)
    files = []
    for f in sorted(os.listdir(a.data)):
        stem, ext = os.path.splitext(f)
        parts = stem.split("_")
        if ext in (".csv", ".parquet") and len(parts) == 2 and parts[1] in TF_MINUTES:
            files.append(f)
    print(f"judge.py {VERSION}   start ${START_CASH:,.0f}   leverage cap 1:{MAX_LEVERAGE:.0f}   "
          f"at least {MIN_TRADES_PER_YEAR} trades a year")
    print("Data files:")
    for f in files:
        df = _read_table(os.path.join(a.data, f.rsplit(".", 1)[0]))
        print(f"  {f:22s} {len(df):>9,} bars   {df['time'].iloc[0]} -> {df['time'].iloc[-1]}")
    print("Costs (markets.csv): spread as a price amount or as % of the price; commission in US dollars per lot for the")
    print("whole round trip; financing in % of the trade value per day (long / short), charged on weekdays at 17:00")
    print("New York, three times on the day shown.")
    for code, r in specs.items():
        g = lambda k: float(r.get(k, 0) or 0)
        spread = f"{g('spread_fixed'):g}" if g("spread_fixed") else f"{g('spread_pct'):g}% of price"
        com = "none"
        if g("commission_usd_per_lot") and g("lot_size"):
            com = f"${g('commission_usd_per_lot'):g} per lot of {g('lot_size'):,.0f}"
        elif g("commission_pct"):
            com = f"{g('commission_pct'):g}% of trade value"
        print(f"  {code:8s} quote {str(r.get('quote', 'USD')):3s}  spread {spread:18s}  commission {com:24s}  "
              f"financing {g('financing_long_pct_per_day'):g}% / {g('financing_short_pct_per_day'):g}% a day, "
              f"x3 on {str(r.get('triple_day', 'Fri') or 'Fri')[:3]}")


def main(argv=None):
    """Reads the command typed in the terminal and runs it."""
    p = argparse.ArgumentParser(description="The backtest program of the AI strategy contest.")
    sub = p.add_subparsers(dest="cmd", required=True)
    for name in ("run", "check"):
        s = sub.add_parser(name)
        s.add_argument("strategy")
        s.add_argument("--data", default="data")
        s.add_argument("--to", default=None, help="use only the bars that have closed by this date (YYYY-MM-DD)")
        s.add_argument("--no-log", action="store_true")
        if name == "run":
            s.add_argument("--from", dest="start", default=None,
                           help="start a new account on this date (YYYY-MM-DD); earlier bars are history only")
            s.add_argument("--out", default="results")
    s = sub.add_parser("info")
    s.add_argument("--data", default="data")
    a = p.parse_args(argv)
    if a.cmd == "run":
        cmd_run(a)
    elif a.cmd == "check":
        sys.exit(0 if cmd_check(a) else 1)
    else:
        cmd_info(a)


if __name__ == "__main__":
    main()
