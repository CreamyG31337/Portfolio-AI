"""How big must a signal be before these tests can see it? Run from this folder after make_sp500.py.

    python power_check.py

1. The real 12-1 momentum spread on S&P 500 members, 2019-2026: its month-to-month noise sets the smallest
   effect that reaches t = 2.
2. A planted signal built from the FUTURE return plus noise, at several strengths: if the bench could not find
   a signal it is handed, no result from it would mean anything. This one checks the bench itself.
"""
import os
import sys

import numpy as np
import pandas as pd

from momentum_study import panel, sp500_mask
from make_data import DATA

m = pd.read_csv(os.path.join(DATA, "sp500_members.csv")).dropna(subset=["data_from"])
mom, fwd = panel(sorted(set(m["ticker"])))
member = sp500_mask(mom.index, mom.columns)
rng = np.random.default_rng(7)

def spreads(sig, lo, hi):
    days = sig.index[(sig.index >= lo) & (sig.index < hi)]
    firsts = [d for i, d in enumerate(days) if i == 0 or d.month != days[i-1].month]
    out = []
    for d in firsts:
        s, f = sig.loc[d], fwd.loc[d]
        ok = s.notna() & f.notna() & member.loc[d]
        if ok.sum() < 20:
            continue
        s, f = s[ok], f[ok]
        q = s.rank(pct=True)
        out.append(f[q > .8].mean() - f[q <= .2].mean())
    return np.array(out)

real = spreads(mom.where(member), "2019-01-01", "2027-01-01")
se = real.std(ddof=1) / np.sqrt(len(real))
print(f"S&P 500 holdout: {len(real)} months, monthly top-bottom sd {real.std()*100:.2f}%, needs ~{2*se*100:.2f}%/month ({2*se*1200:.1f}%/yr) for t=2")
print("\nplanted signal (cheats: built from the future return, plus noise)")
for k in (40, 80, 160, 320):
    noise = pd.DataFrame(rng.standard_normal(fwd.shape), index=fwd.index, columns=fwd.columns)
    fake = fwd + noise * fwd.std().median() * k / 10
    x = spreads(fake.where(member), "2019-01-01", "2027-01-01")
    t = x.mean() / (x.std(ddof=1) / np.sqrt(len(x)))
    print(f"  noise x{k/10:5.1f}: true top-bottom {x.mean()*1200:+6.1f}%/yr   t {t:+5.1f}")
