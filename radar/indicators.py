"""Indicator engine — Japan Stock Reversal Radar V1 (Phase 1).
All indicators use only past/current bars (no look-ahead)."""
import numpy as np
import pandas as pd


def rci(close: pd.Series, n: int) -> pd.Series:
    """RCI (Rank Correlation Index), -100..+100.
    Date rank: newest bar = 1. Price rank: highest price = 1 (ties averaged)."""
    date_rank = np.arange(n, 0, -1, dtype=float)  # oldest..newest -> n..1
    denom = n * (n * n - 1)

    def _calc(w):
        price_rank = pd.Series(w).rank(ascending=False, method="average").to_numpy()
        d2 = ((date_rank - price_rank) ** 2).sum()
        return (1 - 6 * d2 / denom) * 100

    return close.rolling(n).apply(_calc, raw=True)


def wilder(s: pd.Series, n: int) -> pd.Series:
    return s.ewm(alpha=1 / n, adjust=False).mean()


def atr(df: pd.DataFrame, n: int = 14) -> pd.Series:
    pc = df.close.shift(1)
    tr = pd.concat([df.high - df.low, (df.high - pc).abs(), (df.low - pc).abs()], axis=1).max(axis=1)
    return wilder(tr, n)


def dmi(df: pd.DataFrame, n: int = 14):
    up, dn = df.high.diff(), -df.low.diff()
    plus_dm = np.where((up > dn) & (up > 0), up, 0.0)
    minus_dm = np.where((dn > up) & (dn > 0), dn, 0.0)
    a = atr(df, n)
    pdi = 100 * wilder(pd.Series(plus_dm, index=df.index), n) / a
    mdi = 100 * wilder(pd.Series(minus_dm, index=df.index), n) / a
    dx = 100 * (pdi - mdi).abs() / (pdi + mdi).replace(0, np.nan)
    return pdi, mdi, wilder(dx.fillna(0), n)


def add_all(df: pd.DataFrame, cfg: dict) -> pd.DataFrame:
    d = df.copy()
    for n in (5, 25, 75, 100, 200):
        d[f"MA{n}"] = d.close.rolling(n).mean()
    pc = cfg.get("pattern", {})
    for n in sorted({9, 13, 26, pc.get("rci_short", 9), pc.get("rci_long", 26)}):
        d[f"RCI{n}"] = rci(d.close, n)
    d["PDI"], d["MDI"], d["ADX"] = dmi(d, 14)
    d["ATR"] = atr(d, 14)
    m, s = d.close.rolling(20).mean(), d.close.rolling(20).std(ddof=0)
    d["BB_MID"], d["BB_UP"], d["BB_LO"] = m, m + 2 * s, m - 2 * s
    d["BB_W"] = (d.BB_UP - d.BB_LO) / m
    # percentile of current band width vs last N bars (0..100)
    look = cfg.get("bb_width_lookback", 120)
    d["BB_W_PCT"] = d.BB_W.rolling(look).apply(lambda w: (w[:-1] < w[-1]).mean() * 100, raw=True)
    d["VMA20"] = d.volume.rolling(20).mean().shift(1)  # average of previous 20 sessions
    d["VR"] = d.volume / d.VMA20
    d["MA_GAP"] = (d.MA5 - d.MA25).abs() / d.close * 100
    d["VALUE"] = d.close * d.volume
    return d
