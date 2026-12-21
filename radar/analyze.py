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
def search(q):
    """Tìm mã theo tên công ty trên Yahoo Finance (cổ phiếu / ETF)."""
    try:
        import yfinance as yf
        hits = [h for h in yf.Search(q, max_results=5).quotes if h.get("quoteType") in ("EQUITY", "ETF")]
        if hits:
            return hits[0]["symbol"]
    except Exception as e:
        print("search lỗi:", e)
    return None


def resolve(q):
    """'1605' → 1605.T · 'nvda' → NVDA · 'INPEX'/'国際石油' → tìm theo tên."""
    q = q.strip()
    if re.fullmatch(r"\d{3}[0-9A-Za-z]", q):
        return q.upper() + ".T"
    if re.fullmatch(r"\d{3}[0-9A-Za-z]\.T", q, re.I):
        return q[:-2].upper() + ".T"
    ql = q.lower()
    for c, n in NAMES.items():  # tên trong watchlist: khớp nguyên tên trước
        if ql == n.lower() or ql == c.lower():
            return c
    if len(q) >= 2:
        for c, n in NAMES.items():  # rồi tới khớp một phần tên
            if ql in n.lower():
                return c
    if re.fullmatch(r"[A-Za-z][A-Za-z.\-]{0,5}", q):
        return q.upper()  # nếu không có giá (vd. 'TOYOTA' không phải mã) → run() tự tìm theo tên
    return search(q)


INFO_KEYS = ("shortName", "longName", "sector", "industry", "trailingPE", "forwardPE",
             "priceToBook", "dividendYield", "dividendRate", "marketCap", "currency")
FRESH_DAYS = 7  # PER/PBR/cổ tức cũ hơn 7 ngày thì tải lại (ngành thì giữ lâu dài)


def info_of(code, cache, fresh=False):
    """Thông tin công ty. fresh=True: dùng cho mã đang hiển thị → tải lại nếu số liệu định giá đã cũ."""
    old = cache.get(code)
    today = dt.date.today()
    if old is not None:
        try:
            age = (today - dt.date.fromisoformat(old.get("_d", "2000-01-01"))).days
        except ValueError:
            age = 9999
        if not fresh or age < FRESH_DAYS:
            return old
    try:
        import yfinance as yf
        i = yf.Ticker(code).info or {}
    except Exception as e:
        print("info lỗi:", code, e)
        i = {}
    keep = {k: i.get(k) for k in INFO_KEYS}
    if not any(keep.values()):  # tải lỗi → giữ bản cũ nếu có, không ghi đè bằng ô trống
        return old or keep
    keep["_d"] = today.isoformat()
    cache[code] = keep
    return keep


def div_yield(inf, close):
    """Tỷ suất cổ tức %. Ưu tiên cổ tức/năm ÷ giá hiện tại; yfinance mới trả dividendYield sẵn theo %."""
    rate = inf.get("dividendRate")
    if rate and close:
        return rate / close * 100
    return inf.get("dividendYield")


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


def pct(x):
    return "-" if x is None or pd.isna(x) else f"{x:+.1f}%"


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
    dy = div_yield(inf, a["close"])
    if dy:
        val.append(f"Cổ tức {dy:.2f}%")
    if val:
        out.append("💴 " + " · ".join(val) + (f" (cập nhật {inf['_d'][8:10]}/{inf['_d'][5:7]})" if inf.get("_d") else ""))
    out.append(f"📈 1 tháng {pct(a['r1m'])} · 3 tháng {pct(a['r3m'])}")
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


def table(rows, title="⚖️ SO SÁNH", main=None):
    """So sánh nhiều mã: mỗi mã 2 dòng, số nào cũng có nhãn (dễ đọc trên điện thoại)."""
    out = ["", title]
    for a, inf in sorted(rows, key=lambda x: -x[0]["score"]):
        c = a["code"]
        star = "★ " if c == main else "• "
        out.append(f"{star}{c.replace('.T', '')} {name_of(c, inf)[:12]} — {a['score']} điểm "
                   f"({M.STATE_VI.get(a['state'], a['state'])})")
        bits = [f"1 tháng {pct(a['r1m'])}", f"3 tháng {pct(a['r3m'])}",
                f"RCI9 {a['rci9']:+.0f}", f"cách MA25 {a['ma25gap']:+.1f}%"]
        if inf.get("trailingPE"):
            bits.append(f"PER {inf['trailingPE']:.0f}")
        if inf.get("priceToBook"):
            bits.append(f"PBR {inf['priceToBook']:.1f}")
        out.append("   " + " · ".join(bits))
    best = max(rows, key=lambda x: x[0]["score"])[0]
    out.append(f"→ Điểm kỹ thuật cao nhất: {best['code'].replace('.T', '')} "
               f"({M.STATE_VI.get(best['state'], best['state'])})")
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


# trang hồ sơ cổ phiếu (giá, ưu đãi cổ đông...) không phải tin tức
PROFILE = re.compile(r"[\[［]\s*[0-9０-９]{3}[0-9A-Z０-９Ａ-Ｚ]\s*[\]］]|株主優待など|の株価・|株価・株主優待|株価情報|銘柄ページ|企業情報")


def _key(t):
    import unicodedata
    return re.sub(r"\W+", "", unicodedata.normalize("NFKC", t)).lower()


def _same_story(a, b):
    """Cùng 1 tin nếu ≥ 60% cặp ký tự liền nhau trùng nhau (sau khi chuẩn hoá chữ toàn/bán giác)."""
    ka, kb = _key(a), _key(b)
    ga, gb = {ka[i:i + 2] for i in range(len(ka) - 1)}, {kb[i:i + 2] for i in range(len(kb) - 1)}
    return bool(ga and gb) and len(ga & gb) / min(len(ga), len(gb)) >= 0.6


def translate_retry(titles):
    """Dịch sang tiếng Việt. Google đôi khi chặn tạm (429) → chờ rồi thử lại tối đa 2 lần."""
    import time
    for wait in (0, 6, 15):
        if wait:
            time.sleep(wait)
            B._TR_BLOCKED = False  # cho phép thử lại trong lượt /a này
        vi = B.translate_mixed(titles)
        if any(v != t for v, t in zip(vi, titles)):
            return vi, True
    return titles, False


def news_lines(code, inf, n=3):
    terms = CFG.get("news_terms", {}).get(code) or [NAMES.get(code) or inf.get("shortName") or code.replace(".T", "")]
    if code.endswith(".T"):
        import watcher as W
        allg = [g for g in B.fetch_news(terms[0], 72) if not W.NOISE_JA.search(g[1]) and not PROFILE.search(g[1])]
        got = [g for g in allg if W.TRUSTED_JA_BIZ.search(g[2] or "")] or [g for g in allg if W.IMPACT.search(g[1])]
    else:
        got = B.fetch_news(B.en_query(terms, days=3), 72, lang="en", trusted_only=True)
    seen, uniq = set(), []
    for g in got:  # bỏ tin trùng (cùng tiêu đề từ nhiều nguồn)
        k = _key(g[1])
        if k in seen or any(_same_story(g[1], u[1]) for u in uniq):
            continue
        seen.add(k)
        uniq.append(g)
    got = uniq[:n]
    if not got:
        return []
    vi, ok = translate_retry([t for _, t, _ in got])
    head = "📰 Tin gần đây:" if ok else "📰 Tin gần đây (chưa dịch được lúc này, để nguyên bản gốc):"
    return ["", head] + [f"• {v} ({s}, {w.astimezone(B.JST):%d/%m})" for (w, _, s), v in zip(got, vi)]


def run(text):
    """Trả về danh sách tin nhắn (thường chỉ 1 tin; M.send tự cắt nếu quá dài)."""
    args = [x for x in re.split(r"[\s,、]+", text.strip()) if x and not x.startswith("/") and x.lower() not in ("vs", "và")]
    if not args:
        return ["Cách dùng:\n/a 1605 → phân tích + so với mã cùng ngành\n/a 1605 1662 5020 → so sánh các mã\n/a NVDA · /a INPEX"]
    try:
        cache = json.loads(SECTOR_FILE.read_text())
    except Exception:
        cache = {}
    single = len(args) == 1
    asked, bad = [], []  # asked: [(câu gõ, mã)]
    for q in args[:6]:
        c = resolve(q)
        (asked.append((q, c)) if c else bad.append(q))
    head = ["❓ Không tìm thấy mã: " + ", ".join(bad)] if bad else []
    if not asked:
        return ["\n".join(head + ["Thử gõ mã số (vd. /a 1605) hoặc mã Mỹ (vd. /a NVDA)."])]

    idx_t = ["^N225", "^GSPC"]
    data = M.fetch_all(sorted({c for _, c in asked} | set(idx_t)), period="5y")
    # chữ cái không ra giá (vd. 'TOYOTA', 'INPEX' khi không có trong watchlist) → tìm theo tên công ty
    for i, (q, c) in enumerate(asked):
        if c not in data and not c.endswith(".T") and q.isascii():
            c2 = search(q)
            if c2 and c2 != c:
                asked[i] = (q, c2)
                data.update(M.fetch_all([c2], period="5y"))
    # mã chính vẫn rớt (Yahoo đôi khi lỗi tạm) → chờ 5 giây, tải lại 1 lần
    miss = [c for _, c in asked if c not in data]
    if miss:
        import time
        time.sleep(5)
        data.update(M.fetch_all(miss, period="5y"))

    codes = [c for _, c in asked]
    infos = {c: info_of(c, cache, fresh=True) for c in codes}
    res, skipped = [], []
    for c in codes:
        a = analyze(c, data, data.get("^N225" if c.endswith(".T") else "^GSPC"))
        (res.append((a, infos[c])) if a else skipped.append(c))

    if single and not res:  # mã chính không có giá → báo rõ 1 tin, không đưa mã khác lên thay
        c = codes[0]
        why = "mã mới lên sàn (cần ít nhất ~6 tháng giá)" if c in data else "chưa tải được giá từ Yahoo Finance, thử lại sau vài phút"
        return ["\n".join(head + [f"⚠️ {c.replace('.T', '')}: {why}."])]

    out = list(head)
    if single:
        main_a, main_i = res[0]
        out += detail(main_a, main_i)
        # so với mã cùng ngành trong watchlist
        pc = peers(main_a["code"], main_i, cache)
        if pc:
            pdata = M.fetch_all(sorted(set(pc)), period="5y")
            idx = data.get("^N225" if main_a["code"].endswith(".T") else "^GSPC")
            for c in pc:
                a = analyze(c, pdata, idx)
                (res.append((a, info_of(c, cache, fresh=True))) if a else skipped.append(c))
    if len(res) > 1:
        out += table(res, "⚖️ SO VỚI MÃ CÙNG NGÀNH (trong watchlist)" if single else "⚖️ SO SÁNH",
                     main=res[0][0]["code"] if single else None)
    if skipped:
        out.append("(Bỏ qua vì thiếu dữ liệu giá: " + ", ".join(c.replace(".T", "") for c in skipped) + ")")
    if single:
        try:
            out += news_lines(res[0][0]["code"], res[0][1])
        except Exception as e:  # tin tức lỗi không được làm hỏng cả bản phân tích
            print("tin tức lỗi:", e)
    out.append("\n(Phân tích tự động, chỉ để tham khảo, không phải lời khuyên đầu tư.)")
    try:
        SECTOR_FILE.write_text(json.dumps(cache, ensure_ascii=False, indent=1))
    except Exception:
        pass
    return ["\n".join(out)]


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
