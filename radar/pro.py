"""Phần nâng cao cho lệnh /a (góc nhìn nhà giao dịch):
1. Đồng thuận 日足 / 週足 / 月足      5. (kịch bản: xem analyze.outlook — dùng các điểm cộng/trừ ở đây)
2. Sức mạnh tương đối so với thị trường và ngành
3. Xác nhận bằng khối lượng            6. Lịch sự kiện: ngày 決算, ngày 権利落ち
4. Rủi ro theo biến động (ATR)         7. Yếu tố vĩ mô của ngành + độ nhạy (beta)
8. Kiểm chứng điểm radar bằng dữ liệu 2 năm (đọc từ score_stats.json do backtest.py tạo)
Chỉ để tham khảo — không phải lời khuyên đầu tư."""
import datetime as dt
import json
import pathlib

import numpy as np
import pandas as pd

HERE = pathlib.Path(__file__).parent
STATS_FILE = HERE / "score_stats.json"

# ---------- thước đo thị trường và ngành ----------
BENCH = {"JP": ("1306.T", "TOPIX (ETF 1306)"), "US": ("SPY", "S&P 500 (SPY)")}

# Ngành Mỹ: quỹ SPDR theo ngành của Yahoo Finance
US_SECTOR = {"Technology": "XLK", "Energy": "XLE", "Financial Services": "XLF", "Healthcare": "XLV",
             "Industrials": "XLI", "Consumer Cyclical": "XLY", "Consumer Defensive": "XLP", "Utilities": "XLU",
             "Real Estate": "XLRE", "Basic Materials": "XLB", "Communication Services": "XLC"}

# Ngành Nhật: quỹ NEXT FUNDS TOPIX-17 (1617–1633). Khớp theo industry trước, rồi theo sector.
JP_IND = [
    (("Oil & Gas", "Coal", "Uranium"), "1618.T", "エネルギー資源"),
    (("Engineering & Construction", "Residential Construction", "Building Materials", "Building Products"), "1619.T", "建設・資材"),
    (("Chemicals", "Specialty Chemicals", "Paper", "Textile"), "1620.T", "素材・化学"),
    (("Drug Manufacturers", "Biotechnology", "Medical"), "1621.T", "医薬品"),
    (("Auto", "Recreational Vehicles", "Aerospace"), "1622.T", "自動車・輸送機"),
    (("Steel", "Copper", "Aluminum", "Industrial Metals", "Metal Fabrication", "Gold", "Silver"), "1623.T", "鉄鋼・非鉄"),
    (("Machinery", "Farm & Heavy", "Tools"), "1624.T", "機械"),
    (("Semiconductor", "Electronic", "Scientific", "Consumer Electronics", "Communication Equipment", "Computer Hardware"), "1625.T", "電機・精密"),
    (("Software", "Internet", "Telecom", "Information Technology", "Advertising", "Electronic Gaming", "Entertainment", "Staffing", "Leisure"), "1626.T", "情報通信・サービス"),
    (("Utilities",), "1627.T", "電力・ガス"),
    (("Railroads", "Trucking", "Marine", "Airlines", "Integrated Freight", "Airports"), "1628.T", "運輸・物流"),
    (("Conglomerates", "Industrial Distribution", "Trading"), "1629.T", "商社・卸売"),
    (("Retail", "Department Stores", "Discount Stores", "Restaurants", "Grocery", "Apparel Retail"), "1630.T", "小売"),
    (("Banks",), "1631.T", "銀行"),
    (("Capital Markets", "Insurance", "Credit Services", "Financial Conglomerates", "Asset Management"), "1632.T", "金融(除く銀行)"),
    (("Real Estate",), "1633.T", "不動産"),
    (("Packaged Foods", "Beverages", "Confectioners", "Food", "Farm Products", "Tobacco"), "1617.T", "食品"),
]
JP_SECTOR = {"Energy": ("1618.T", "エネルギー資源"), "Basic Materials": ("1620.T", "素材・化学"),
             "Healthcare": ("1621.T", "医薬品"), "Technology": ("1625.T", "電機・精密"),
             "Communication Services": ("1626.T", "情報通信・サービス"), "Utilities": ("1627.T", "電力・ガス"),
             "Real Estate": ("1633.T", "不動産"), "Consumer Defensive": ("1617.T", "食品"),
             "Industrials": ("1624.T", "機械"), "Financial Services": ("1632.T", "金融(除く銀行)"),
             "Consumer Cyclical": ("1630.T", "小売")}


def sector_bench(code, inf):
    """(mã quỹ ngành, tên hiển thị) hoặc None."""
    ind, sec = inf.get("industry") or "", inf.get("sector") or ""
    if code.endswith(".T"):
        for keys, etf, name in JP_IND:
            if any(k.lower() in ind.lower() for k in keys):
                return etf, f"ngành {name} (ETF {etf[:4]})"
        if sec in JP_SECTOR:
            etf, name = JP_SECTOR[sec]
            return etf, f"ngành {name} (ETF {etf[:4]})"
        return None
    etf = US_SECTOR.get(sec)
    return (etf, f"ngành {sec} ({etf})") if etf else None


# ---------- yếu tố vĩ mô theo ngành ----------
FACTOR_NAMES = {"CL=F": "WTI", "BZ=F": "Brent", "JPY=X": "USD/JPY", "HG=F": "Đồng", "GC=F": "Vàng", "^TNX": "Lợi suất Mỹ 10 năm"}


def macro_factors(code, inf):
    ind, sec = (inf.get("industry") or ""), (inf.get("sector") or "")
    f = []
    if sec == "Energy" or "Oil" in ind:
        f += ["CL=F", "BZ=F"]
    if sec == "Basic Materials" or any(k in ind for k in ("Copper", "Metals", "Steel", "Aluminum")):
        f += ["HG=F"]
    if "Gold" in ind or "Silver" in ind:
        f += ["GC=F"]
    if sec == "Financial Services":
        f += ["^TNX"]
    if code.endswith(".T"):
        f += ["JPY=X"]
    return f[:3]


def needed_tickers(code, inf):
    mkt = "JP" if code.endswith(".T") else "US"
    t = [BENCH[mkt][0]]
    sb = sector_bench(code, inf)
    if sb:
        t.append(sb[0])
    return t + macro_factors(code, inf)


# ---------- 1. đồng thuận khung thời gian ----------
def _resample(d0, rule):
    return d0.resample(rule).agg({"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"}).dropna()


def _trend(c, fast, slow):
    """+1 tăng / -1 giảm / 0 đi ngang: giá so với MA chậm và hướng MA nhanh."""
    if len(c) < slow + 3:
        return None
    f, s = c.rolling(fast).mean(), c.rolling(slow).mean()
    up = f.iloc[-1] > f.iloc[-2]
    if c.iloc[-1] > s.iloc[-1] and up:
        return 1
    if c.iloc[-1] < s.iloc[-1] and not up:
        return -1
    return 0


def consensus(d0):
    t = {"日足": _trend(d0.close, 5, 25), "週足": _trend(_resample(d0, "W-FRI").close, 13, 26),
         "月足": _trend(_resample(d0, "ME").close, 6, 12)}
    vals = [v for v in t.values() if v is not None]
    s = sum(vals)
    if len(vals) == 3 and s == 3:
        label = "MẠNH tăng (cả 3 khung cùng tăng)"
    elif len(vals) == 3 and s == -3:
        label = "MẠNH giảm (cả 3 khung cùng giảm)"
    elif s > 0:
        label = "nghiêng tăng"
    elif s < 0:
        label = "nghiêng giảm"
    else:
        label = "chưa thống nhất"
    return {"tf": t, "sum": s, "label": label}


# ---------- 2. sức mạnh tương đối ----------
def _ret(c, n):
    return (c.iloc[-1] / c.iloc[-1 - n] - 1) * 100 if len(c) > n else None


def rel_strength(d0, bench, sector):
    """Chênh lệch % so với thị trường / ngành trong 1 tháng (21 phiên) và 3 tháng (63 phiên)."""
    out = {}
    for key, ref in (("mkt", bench), ("sec", sector)):
        if ref is None or len(ref) < 70:
            continue
        a = d0.close.reindex(ref.index).ffill().dropna()
        r = ref.close.reindex(a.index)
        out[key] = {n: (_ret(a, k) - _ret(r, k)) if _ret(a, k) is not None and _ret(r, k) is not None else None
                    for n, k in (("1m", 21), ("3m", 63))}
    return out


# ---------- 3. khối lượng ----------
def volume_check(d):
    """So khối lượng hôm nay với trung bình 20 phiên trước. Trả về (điểm cộng/trừ, mô tả)."""
    L, P = d.iloc[-1], d.iloc[-2]
    vr = L.VR if pd.notna(L.VR) else None
    if vr is None:
        return 0, None, None
    up = L.close > P.close
    if up and vr >= 1.5:
        return 5, vr, f"giá tăng kèm khối lượng {vr:.1f}× trung bình 20 phiên → tín hiệu đáng tin hơn (+5)"
    if up and vr < 0.8:
        return -5, vr, f"giá tăng nhưng khối lượng chỉ {vr:.1f}× trung bình → tín hiệu yếu (−5)"
    if not up and vr >= 1.5:
        return -5, vr, f"giá giảm kèm khối lượng lớn {vr:.1f}× → áp lực bán (−5)"
    return 0, vr, f"khối lượng {vr:.1f}× trung bình 20 phiên (bình thường)"


# ---------- 4. rủi ro theo biến động ----------
def vol_risk(d, st):
    L = d.iloc[-1]
    c, atr_ = L.close, L.ATR
    sup, res = st.get("support"), st.get("resistance")
    if sup and 0 < c - sup <= 3 * atr_:
        stop, how = sup - 0.3 * atr_, "dưới hỗ trợ gần − 0.3 ATR"
    else:
        stop, how = c - 1.5 * atr_, "giá − 1.5 ATR"
    target = res if res and res > c else c + 2 * atr_
    rr = (target - c) / (c - stop) if c > stop else None
    return {"atr_pct": atr_ / c * 100, "stop": stop, "stop_how": how, "target": target,
            "target_how": "kháng cự gần" if res and res > c else "giá + 2 ATR", "rr": rr}


# ---------- 6. lịch sự kiện ----------
def _as_date(x):
    if x is None:
        return None
    if isinstance(x, (list, tuple)):
        x = x[0] if x else None
    try:
        if isinstance(x, (int, float)) and not pd.isna(x):
            return dt.datetime.fromtimestamp(x, dt.timezone.utc).date()
        return pd.Timestamp(x).date()
    except Exception:
        return None


def events(code, inf=None):
    """Ngày 決算 và ngày 権利落ち sắp tới (Yahoo Finance). Không có thì bỏ trống, không đoán."""
    out = {}
    try:
        import yfinance as yf
        cal = yf.Ticker(code).calendar or {}
        if isinstance(cal, pd.DataFrame):  # yfinance bản cũ
            cal = {k: v.iloc[0] for k, v in cal.T.items()} if not cal.empty else {}
        out["earn"] = _as_date(cal.get("Earnings Date"))
        out["exdiv"] = _as_date(cal.get("Ex-Dividend Date"))
    except Exception as e:
        print("lịch sự kiện lỗi:", code, str(e)[:80])
    if not out.get("exdiv") and inf:
        out["exdiv"] = _as_date(inf.get("exDividendDate"))
    today = dt.date.today()
    return {k: v for k, v in out.items() if v and v >= today - dt.timedelta(days=1)}


# ---------- 7. độ nhạy với yếu tố vĩ mô ----------
def macro_beta(d0, fdata):
    """Beta theo lợi suất tuần 2 năm: cổ phiếu đổi bao nhiêu % khi yếu tố đổi 1%."""
    out = []
    sw = _resample(d0, "W-FRI").close.pct_change()
    for t, f in fdata.items():
        if f is None or len(f) < 120:
            continue
        fw = _resample(f, "W-FRI").close
        fr = fw.diff() / 100 * 100 if t == "^TNX" else fw.pct_change()  # lợi suất: đổi theo điểm %
        j = pd.concat([sw, fr], axis=1, keys=["s", "f"]).dropna().tail(104)
        if len(j) < 40 or j.f.var() == 0:
            continue
        beta = float(np.cov(j.s, j.f)[0, 1] / j.f.var())
        corr = float(j.s.corr(j.f))
        chg = (fw.iloc[-1] - fw.iloc[-5]) if t == "^TNX" else (fw.iloc[-1] / fw.iloc[-5] - 1) * 100
        out.append({"t": t, "name": FACTOR_NAMES.get(t, t), "beta": beta, "corr": corr, "chg1m": chg, "pts": t == "^TNX"})
    return out


# ---------- 8. kiểm chứng điểm radar ----------
def score_bucket(s):
    return "80-100" if s >= 80 else "60-79" if s >= 60 else "40-59" if s >= 40 else "20-39" if s >= 20 else "0-19"


def stats_for(score, mkt):
    try:
        st = json.loads(STATS_FILE.read_text())
    except Exception:
        return None
    b = st.get("markets", {}).get(mkt, {}).get(score_bucket(score))
    if not b or b.get("n", 0) < 30:
        return {"updated": st.get("updated"), "bucket": score_bucket(score), "few": True, **(b or {})}
    return {"updated": st.get("updated"), "bucket": score_bucket(score), "horizon": st.get("horizon", 20),
            "base": st.get("markets", {}).get(mkt, {}).get("ALL"), **b}


# ---------- tin nhắn ----------
def _p(x):
    return "-" if x is None or pd.isna(x) else f"{x:+.1f}%"


def lines(p, mk, code):
    nd, cur = mk["nd"], mk["cur"]
    f = lambda x: "-" if x is None or pd.isna(x) else f"{x:,.{nd}f}"
    arrow = {1: "↗ tăng", -1: "↘ giảm", 0: "→ ngang", None: "thiếu dữ liệu"}
    out = ["", "🧭 GÓC NHÌN CHUYÊN SÂU"]
    c = p["cons"]
    out.append("Đồng thuận khung: " + " · ".join(f"{k} {arrow[v]}" for k, v in c["tf"].items()) + f" → {c['label']}")
    rs = p["rs"]
    if rs:
        parts = []
        if "mkt" in rs:
            parts.append(f"so {p['bench_name']}: 1T {_p(rs['mkt']['1m'])}, 3T {_p(rs['mkt']['3m'])}")
        if "sec" in rs:
            parts.append(f"so {p['sec_name']}: 1T {_p(rs['sec']['1m'])}, 3T {_p(rs['sec']['3m'])}")
        out.append("Sức mạnh tương đối (+ = mạnh hơn): " + " · ".join(parts))
    if p["vol_txt"]:
        out.append("Khối lượng: " + p["vol_txt"])
    vr = p["risk"]
    rr = f" · lời/lỗ {vr['rr']:.1f}" if vr["rr"] else ""
    out.append(f"Biến động: ATR {vr['atr_pct']:.1f}%/ngày · cắt lỗ gợi ý {cur}{f(vr['stop'])} ({vr['stop_how']}) "
               f"· mục tiêu {f(vr['target'])} ({vr['target_how']}){rr}")
    ev = p["ev"]
    evs = []
    if ev.get("earn"):
        evs.append(f"決算 {ev['earn']:%d/%m} (còn {(ev['earn'] - dt.date.today()).days} ngày)")
    if ev.get("exdiv"):
        evs.append(f"権利落ち {ev['exdiv']:%d/%m}")
    out.append("Lịch: " + (" · ".join(evs) if evs else "Yahoo chưa có ngày 決算/権利落ち sắp tới"))
    if p["macro"]:
        bits = [f"{m['name']} {m['chg1m']:+.2f} điểm/1T (beta {m['beta']:+.2f})" if m["pts"]
                else f"{m['name']} {m['chg1m']:+.1f}%/1T (beta {m['beta']:+.2f})" for m in p["macro"]]
        out.append("Vĩ mô: " + " · ".join(bits) + " — beta: yếu tố đổi 1% thì mã đổi ~beta%")
    s = p["stats"]
    if s is None:
        out.append("Kiểm chứng điểm: chưa có số liệu (cần chạy backtest).")
    elif s.get("few"):
        out.append(f"Kiểm chứng điểm {s['bucket']}: chưa đủ mẫu (n={s.get('n', 0)}).")
    else:
        base = s.get("base") or {}
        out.append(f"Kiểm chứng 2 năm (cả watchlist, cập nhật {s['updated']}): điểm {s['bucket']} → sau {s['horizon']} phiên "
                   f"tăng {s['win']:.0f}% số lần, trung bình {s['avg']:+.1f}% (n={s['n']})"
                   + (f"; mọi ngày: {base['win']:.0f}%, {base['avg']:+.1f}%" if base else ""))
    return out


def build(code, inf, d0, d, st, data, score):
    """Gom tất cả. data: dict giá đã tải (gồm thước đo, quỹ ngành, yếu tố vĩ mô)."""
    mkt = "JP" if code.endswith(".T") else "US"
    bt, bname = BENCH[mkt]
    sb = sector_bench(code, inf)
    cons = consensus(d0)
    rs = rel_strength(d0, data.get(bt), data.get(sb[0]) if sb else None)
    vpts, _, vtxt = volume_check(d)
    p = {"cons": cons, "rs": rs, "bench_name": bname, "sec_name": sb[1] if sb else "ngành",
         "vol_pts": vpts, "vol_txt": vtxt, "risk": vol_risk(d, st), "ev": events(code, inf),
         "macro": macro_beta(d0, {t: data.get(t) for t in macro_factors(code, inf)}),
         "stats": stats_for(score, mkt)}
    # điểm cộng/trừ cho 3 kịch bản (analyze.outlook)
    extra = []
    if cons["sum"] == 3:
        extra.append((1.0, "cả 3 khung cùng tăng"))
    elif cons["sum"] == -3:
        extra.append((-1.0, "cả 3 khung cùng giảm"))
    m1 = (rs.get("mkt") or {}).get("1m")
    if m1 is not None and abs(m1) >= 3:
        extra.append((0.5 if m1 > 0 else -0.5, f"{'mạnh' if m1 > 0 else 'yếu'} hơn thị trường {abs(m1):.0f}% trong 1 tháng"))
    if vpts:
        extra.append((0.5 if vpts > 0 else -0.5, "khối lượng " + ("xác nhận" if vpts > 0 else "không ủng hộ")))
    p["extra"] = extra
    return p
