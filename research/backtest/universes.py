"""Point-in-time stock universes for the backtests in this folder.

Each list is roughly the 50 largest US-listed companies by market cap at the date in its name,
written down from what was known on that date, losers included. A universe built from today's
largest companies would only contain the winners (survivorship bias).

Known gaps, because yfinance has no prices for delisted tickers:
  U2010: EMC (bought by Dell in 2016) is missing.
  U2015: CELG (bought by BMY in 2019) and AGN (bought by AbbVie in 2020) are missing. Both were
         taken over at a premium, so leaving them out slightly understates a buy-the-dip result.
  U2015: WBA (taken private in 2025 at a fraction of its 2015 price) is missing. It is exactly the
         kind of falling knife a buy-the-dip rule buys, so leaving it out flatters the result.
Renamed tickers use today's symbol: UTX -> RTX, KFT -> MDLZ, FB -> META.
"""

U2010 = [
    "XOM", "AAPL", "MSFT", "BRK-B", "GE", "WMT", "GOOGL", "CVX", "IBM", "PG",
    "JNJ", "T", "WFC", "JPM", "KO", "ORCL", "PFE", "C", "BAC", "INTC",
    "MRK", "HPQ", "PM", "CSCO", "PEP", "VZ", "SLB", "COP", "QCOM", "ABT",
    "MCD", "AMZN", "OXY", "DIS", "HD", "RTX", "MO", "UPS", "CMCSA", "BA",
    "AMGN", "MMM", "MDLZ", "USB", "V", "GS", "CAT", "FCX", "UNP",
]

U2015 = [
    "AAPL", "GOOGL", "MSFT", "BRK-B", "XOM", "AMZN", "META", "GE", "JNJ", "WFC",
    "JPM", "T", "PG", "WMT", "VZ", "PFE", "KO", "CVX", "ORCL", "DIS",
    "INTC", "BAC", "HD", "MRK", "PEP", "CMCSA", "CSCO", "PM", "V", "C",
    "IBM", "AMGN", "GILD", "MO", "MA", "UNH", "MDT", "MMM", "BMY", "QCOM",
    "ABBV", "SLB", "UPS", "MCD", "BA", "KHC", "CVS", "NKE", "SBUX", "LLY",
]

# The ten largest at each date: the video buys these at -3 sigma, the rest only at -4 sigma.
TOP10_2010 = ["XOM", "AAPL", "MSFT", "BRK-B", "GE", "WMT", "GOOGL", "CVX", "IBM", "PG"]
TOP10_2015 = ["AAPL", "GOOGL", "MSFT", "BRK-B", "XOM", "AMZN", "META", "GE", "JNJ", "WFC"]

UNIVERSES = {"U2010": (U2010, TOP10_2010), "U2015": (U2015, TOP10_2015)}
BENCHMARKS = ["SPY", "QQQ"]
