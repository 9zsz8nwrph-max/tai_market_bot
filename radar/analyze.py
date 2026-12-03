"""Phân tích theo yêu cầu qua Telegram (bot radar).
  /a 1605            → phân tích 1 mã + so sánh nhanh với các mã cùng ngành
  /a 1605 1662 5020  → so sánh các mã anh liệt kê
  Nhận cả mã ngoài watchlist (mã Nhật 4 ký tự, mã Mỹ, hoặc tên công ty).
Chỉ để tham khảo — không đặt lệnh, không phải lời khuyên đầu tư."""
import datetime as dt, json, re, sys
import pandas as pd
import main as M
import indicators as I
import engine as E
import briefing as B

CFG = M.CFG
SECTOR_FILE = M.HERE / "sectors.json"
NAMES = {c: n for m in CFG["watchlist"].values() for c, n in m.items()}


# ---------- nhận diện mã ----------
def resolve(q):
    """'1605' → 1605.T · 'nvda' → NVDA · 'INPEX'/'国際石油' → tìm theo tên."""
    q = q.strip()
    if re.fullmatch(r"\d{3}[0-9A-Za-z]", q):
        return q.upper() + ".T"
    if re.fullmatch(r"\d{3}[0-9A-Za-z]\.T", q, re.I):
        return q.upper()
    for c, n in NAMES.items():  # tên trong watchlist
        if q.lower() in n.lower():
            return c
    if re.fullmatch(r"[A-Za-z][A-Za-z.\-]{0,5}", q):
        return q.upper()
    try:
        import yfinance as yf
        hits = [h for h in yf.Search(q, max_results=5).quotes if h.get("quoteType") in ("EQUITY", "ETF")]
        if hits:
            return hits[0]["symbol"]
    except Exception as e:
        print("search lỗi:", e)
    return None


def info_of(code, cache):
    if code in cache:
        return cache[code]
    try:
        import yfinance as yf
        i = yf.Ticker(code).info or {}
    except Exception as e:
        print("info lỗi:", code, e)
        i = {}
    keep = {k: i.get(k) for k in ("shortName", "longName", "sector", "industry", "trailingPE", "forwardPE",
                                   "priceToBook", "dividendYield", "marketCap", "currency")}
    cache[code] = keep
    return keep


def mk_of(code):
    return CFG["markets"]["JP" if code.endswith(".T") else "US"]


# ---------- phân tích 1 mã ----------
def tf_line(label, d, ma_fast, ma_slow):
    """Tóm tắt 1 khung thời gian: giá so với MA, RCI9, hướng."""
    c = d.close
    if len(c) < ma_slow + 2:
        return f"{label}: chưa đủ dữ liệu"
    f, s = c.rolling(ma_fast).mean(), c.rolling(ma_slow).mean()
    r = I.rci(c, 9)
    up = f.iloc[-1] > f.iloc[-2]
    trend = "tăng" if c.iloc[-1] > s.iloc[-1] and up else "giảm" if c.iloc[-1] < s.iloc[-1] and not up else "đi ngang"
    gap = (c.iloc[-1] / s.iloc[-1] - 1) * 100
    rr = r.iloc[-1]
    rdir = "↗" if r.iloc[-1] > r.iloc[-2] else "↘"
    return f"{label}: xu hướng {trend} · cách MA{ma_slow} {gap:+.1f}% · RCI9 {rr:+.0f}{rdir}"


def analyze(code, data, idx):
    d0 = data.get(code)
    if d0 is None or len(d0) < 120:
        return None
    mk = mk_of(code)
    d = I.add_all(d0, CFG)
    st = E.structure(d, CFG)
    reg = M.regime(idx)
    total, pts, why = E.score(d, st, reg, CFG)
    rk = E.risk(d, st, CFG, mk)
    state, warn = E.setup(d, st, total, rk, CFG, "NORMAL")
    plan = E.entry_plan(d, st, CFG, mk)
    w = d0.resample("W-FRI").agg({"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"}).dropna()
    m = d0.resample("ME").agg({"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"}).dropna()
    L = d.iloc[-1]
    ret = lambda n: (d.close.iloc[-1] / d.close.iloc[-1 - n] - 1) * 100 if len(d) > n else None
    return {"code": code, "d": d, "st": st, "score": total, "why": why, "state": state, "warn": warn,
            "plan": plan, "reg": reg, "mk": mk, "close": L.close, "chg": (L.close / d.close.iloc[-2] - 1) * 100,
            "r1m": ret(21), "r3m": ret(63), "rci9": L.RCI9, "ma25gap": (L.close / L.MA25 - 1) * 100,
            "tf": [tf_line("日足", d0, 5, 25), tf_line("週足", w, 13, 26), tf_line("月足", m, 6, 12)]}


def fmt(x, nd):
    return "-" if x is None or pd.isna(x) else f"{x:,.{nd}f}"


def name_of(code, inf):
    return NAMES.get(code) or inf.get("shortName") or inf.get("longName") or code


def detail(a, inf):
    mk, nd, cur, code = a["mk"], a["mk"]["nd"], a["mk"]["cur"], a["code"]
    st = a["st"]
    out = [f"📊 {code.replace('.T', '')} {name_of(code, inf)} — {cur}{fmt(a['close'], nd)} ({a['chg']:+.1f}%)"]
    if inf.get("industry"):
        out.append(f"🏭 Ngành: {inf.get('sector') or ''} / {inf['industry']}")
    out.append(f"Thị trường chung: {M.REG_VI.get(a['reg'], a['reg'])}")
    out += [""] + a["tf"]
    out.append(f"\n⭐ Điểm radar: {a['score']}/100 · Trạng thái: {M.STATE_VI.get(a['state'], a['state'])}")
    if a["why"]:
        out.append("Điểm cộng: " + "; ".join(a["why"][:4]))
    if a["warn"]:
        out.append("⚠️ " + "; ".join(a["warn"][:3]))
    out.append(f"Hỗ trợ {fmt(st['support'], nd)} · Kháng cự {fmt(st['resistance'], nd)}")
    val = []
    if inf.get("trailingPE"): val.append(f"PER {inf['trailingPE']:.1f}")
    if inf.get("priceToBook"): val.append(f"PBR {inf['priceToBook']:.2f}")
    if inf.get("dividendYield"):
        dy = inf["dividendYield"]
        val.append(f"Cổ tức {dy if dy > 1 else dy * 100:.2f}%")
    if val:
        out.append("💴 " + " · ".join(val))
    out.append(f"📈 1 tháng {fmt(a['r1m'], 1)}% · 3 tháng {fmt(a['r3m'], 1)}%")
    pl = a["plan"]
    rp = next((p for p in pl["plans"] if pl["rec"] and p["name"].startswith(pl["rec"])), None)
    if rp:
        out.append(f"\n🎯 Kế hoạch tham khảo ({rp['name']}): vào {cur}{fmt(rp['entry'], nd)} · cắt lỗ {fmt(rp['sl'], nd)} "
                   f"· chốt {fmt(rp['tp1'], nd)} · R/R {rp['rr']:.1f}")
    out.append(f"Nhận định: {pl['why']}")
    if code in CFG["positions"]:
        p = CFG["positions"][code]
        pl_ = (a["close"] / p["avg"] - 1) * 100
        out.append(f"📌 Đang giữ {p['shares']} cp, giá vốn {fmt(p['avg'], nd)} → {'lời' if pl_ >= 0 else 'lỗ'} {abs(pl_):.1f}%")
    return out


def table(rows, title="⚖️ SO SÁNH"):
    """So sánh nhiều mã: điểm, trạng thái, 1T/3T, RCI9, cách MA25, PER/PBR."""
    out = ["", title, "Mã | Điểm | 1T% | 3T% | RCI9 | MA25% | PER | PBR"]
    for a, inf in sorted(rows, key=lambda x: -x[0]["score"]):
        pe = f"{inf['trailingPE']:.0f}" if inf.get("trailingPE") else "-"
        pb = f"{inf['priceToBook']:.1f}" if inf.get("priceToBook") else "-"
        out.append(f"{a['code'].replace('.T', '')} {name_of(a['code'], inf)[:8]} | {a['score']} | {fmt(a['r1m'], 1)} | "
                   f"{fmt(a['r3m'], 1)} | {a['rci9']:+.0f} | {a['ma25gap']:+.1f} | {pe} | {pb}")
    best = max(rows, key=lambda x: x[0]["score"])[0]
    out.append(f"→ Điểm kỹ thuật tốt nhất: {best['code'].replace('.T', '')} ({M.STATE_VI.get(best['state'], best['state'])})")
    return out


def peers(code, inf, cache, k=4):
    """Mã cùng ngành trong watchlist cùng thị trường (theo ngành của Yahoo Finance)."""
    jp = code.endswith(".T")
    pool = [c for c in NAMES if c.endswith(".T") == jp and c != code and not c.startswith("^")]
    same_ind = [c for c in pool if info_of(c, cache).get("industry") and info_of(c, cache)["industry"] == inf.get("industry")]
    if len(same_ind) >= 2:
        return same_ind[:k]
    same_sec = [c for c in pool if info_of(c, cache).get("sector") and info_of(c, cache)["sector"] == inf.get("sector")]
    return (same_ind + [c for c in same_sec if c not in same_ind])[:k]


def news_lines(code, inf, n=3):
    terms = CFG.get("news_terms", {}).get(code) or [NAMES.get(code) or inf.get("shortName") or code.replace(".T", "")]
    if code.endswith(".T"):
        import watcher as W
        allg = [g for g in B.fetch_news(terms[0], 72) if not W.NOISE_JA.search(g[1])]
        got = [g for g in allg if W.TRUSTED_JA_BIZ.search(g[2] or "")] or [g for g in allg if W.IMPACT.search(g[1])]
    else:
        got = B.fetch_news(B.en_query(terms, days=3), 72, lang="en", trusted_only=True)
    got = got[:n]
    if not got:
        return []
    vi = B.translate_mixed([t for _, t, _ in got])
    return ["", "📰 Tin gần đây:"] + [f"• {v} ({s}, {w.astimezone(B.JST):%d/%m})" for (w, _, s), v in zip(got, vi)]


def run(text):
    args = [x for x in re.split(r"[\s,、]+", text.strip()) if x and not x.startswith("/") and x.lower() not in ("vs", "và")]
    if not args:
        return ["Cách dùng:\n/a 1605 → phân tích + so với mã cùng ngành\n/a 1605 1662 5020 → so sánh các mã\n/a NVDA · /a INPEX"]
    codes, bad = [], []
    for q in args[:6]:
        c = resolve(q)
        (codes if c else bad).append(c or q)
    try:
        cache = json.loads(SECTOR_FILE.read_text())
    except Exception:
        cache = {}
    msgs = []
    if bad:
        msgs.append("❓ Không tìm thấy mã: " + ", ".join(bad))
    if not codes:
        return msgs
    infos = {c: info_of(c, cache) for c in codes}
    if len(codes) == 1:
        codes += peers(codes[0], infos[codes[0]], cache)
        infos.update({c: info_of(c, cache) for c in codes})
    idx_t = ["^N225", "^GSPC"]
    data = M.fetch_all(sorted(set(codes + idx_t)), period="5y")
    res = []
    for c in codes:
        idx = data.get("^N225" if c.endswith(".T") else "^GSPC")
        a = analyze(c, data, idx)
        if a:
            res.append((a, infos[c]))
        else:
            msgs.append(f"⚠️ {c}: không đủ dữ liệu giá để phân tích")
    if res:
        main_a, main_i = res[0]
        out = detail(main_a, main_i) if len(args) == 1 else []
        if len(res) > 1:
            out += table(res, "⚖️ SO VỚI MÃ CÙNG NGÀNH (trong watchlist)" if len(args) == 1 else "⚖️ SO SÁNH")
        if len(args) == 1:
            out += news_lines(main_a["code"], main_i)
        out.append("\n(Phân tích tự động, chỉ để tham khảo, không phải lời khuyên đầu tư.)")
        msgs.append("\n".join(out))
    try:
        SECTOR_FILE.write_text(json.dumps(cache, ensure_ascii=False, indent=1))
    except Exception:
        pass
    return msgs


if __name__ == "__main__":
    text = sys.argv[1] if len(sys.argv) > 1 else ""
    chat = sys.argv[2] if len(sys.argv) > 2 else ""
    import os
    if chat and chat.strip() != os.getenv("TELEGRAM_CHAT_ID", "").strip():
        print("Người lạ, bỏ qua."); sys.exit(0)
    try:
        for m in run(text):
            M.send(m)
    except Exception as e:
        import traceback; traceback.print_exc()
        M.send(f"⚠️ Phân tích lỗi: {e}")
