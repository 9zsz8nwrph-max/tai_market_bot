"""Kiểm chứng điểm radar bằng dữ liệu thật 2 năm (chạy trên GitHub Actions: backtest.yml).
Với mỗi mã trong watchlist và mỗi phiên của 2 năm gần nhất: tính điểm radar như lúc đó (chỉ dùng dữ liệu tới phiên đó),
rồi xem giá 20 phiên sau tăng hay giảm. Gom theo nhóm điểm → score_stats.json (lệnh /a đọc file này).
Chạy:  python backtest.py            (toàn watchlist)
       python backtest.py 1605.T NVDA (vài mã, để thử)"""
import datetime as dt, json, sys, time
import pandas as pd
import main as M
import indicators as I
import engine as E
import pro as PRO

CFG = M.CFG
H = 20          # số phiên nhìn về sau
DAYS = 500      # ~2 năm giao dịch
WIN = 300       # mỗi phiên chỉ xét 300 phiên gần nhất (đủ cho MA200, cấu trúc 120 phiên)


def regime_series(idx):
    """Trạng thái thị trường (GREEN/YELLOW/RED) cho từng ngày, giống M.regime nhưng tính 1 lần."""
    c = idx.close
    ma25, ma75 = c.rolling(25).mean(), c.rolling(75).mean()
    up25 = ma25 > ma25.shift(5)
    r = pd.Series("YELLOW", index=c.index)
    r[(c > ma75) & up25] = "GREEN"
    r[(c < ma75) & ~up25] = "RED"
    return r


def one(code, d0, reg):
    d = I.add_all(d0, CFG)
    n = len(d)
    out = []
    for i in range(max(WIN, n - DAYS - H), n - H):
        s = d.iloc[i - WIN + 1:i + 1]
        st = E.structure(s, CFG)
        rg = reg.asof(s.index[-1]) if len(reg) else "YELLOW"
        total, _, _ = E.score(s, st, rg, CFG)
        old, _, _ = E.score_v1(s, st, rg, CFG)   # điểm cách cũ, để so sánh
        fwd = (d.close.iloc[i + H] / d.close.iloc[i] - 1) * 100
        out.append((total, fwd, old))
    return out


def summarize(rows, col="score"):
    df = pd.DataFrame(rows, columns=["score", "fwd", "old"])
    df["score"] = df[col]
    res = {}
    for b, g in df.groupby(df.score.map(PRO.score_bucket)):
        res[b] = {"n": int(len(g)), "win": float((g.fwd > 0).mean() * 100), "avg": float(g.fwd.mean()),
                  "med": float(g.fwd.median())}
    res["ALL"] = {"n": int(len(df)), "win": float((df.fwd > 0).mean() * 100), "avg": float(df.fwd.mean()),
                  "med": float(df.fwd.median())}
    return res


def main(codes=None):
    t0 = time.time()
    wl = {m: [c for c in CFG["watchlist"].get(m, {}) if not c.startswith("^") and c not in CFG.get("leveraged", [])]
          for m in ("JP", "US")}
    if codes:
        wl = {m: [c for c in codes if (c.endswith(".T")) == (m == "JP")] for m in ("JP", "US")}
    idx = M.fetch_all(["^N225", "^GSPC"], period="5y")
    stats = {"updated": dt.date.today().isoformat(), "horizon": H, "days": DAYS, "markets": {}}
    for m, codes_m in wl.items():
        if not codes_m:
            continue
        reg = regime_series(idx[CFG["markets"][m]["index"]]) if CFG["markets"][m]["index"] in idx else pd.Series(dtype=str)
        data = M.fetch_all(codes_m, period="5y")
        rows = []
        for c in codes_m:
            if c in data and len(data[c]) >= WIN + H + 50:
                try:
                    rows += one(c, data[c], reg)
                except Exception as e:
                    print("bỏ qua", c, e)
        if rows:
            stats["markets"][m] = summarize(rows)
            stats.setdefault("old_v1", {})[m] = summarize(rows, "old")
            print(m, "điểm mới:", json.dumps(stats["markets"][m], ensure_ascii=False))
            print(m, "điểm cũ :", json.dumps(stats["old_v1"][m], ensure_ascii=False))
    print(f"xong sau {time.time() - t0:.0f}s")
    return stats


if __name__ == "__main__":
    st = main(sys.argv[1:] or None)
    if st["markets"]:
        PRO.STATS_FILE.write_text(json.dumps(st, ensure_ascii=False, indent=1))
