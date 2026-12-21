"""Japan/US Stock Reversal Radar — V1 Phase 1. Monitoring only: NEVER places orders.
python main.py scan JP      -> quét mã Nhật (15:50 JST)
python main.py scan US      -> quét mã Mỹ + vàng/bạc (07:30 JST, sau khi Mỹ đóng cửa)
python main.py summary      -> báo cáo tổng hợp + danh mục đang giữ (20:00 JST)
thêm --offline data.pkl để thử không cần mạng"""
import datetime as dt, json, os, pathlib, sys
import pandas as pd
import indicators as I
import engine as E
import scorecard as SC

HERE = pathlib.Path(__file__).parent
import private as P
CFG = json.loads((HERE / "config.json").read_text(encoding="utf-8"))
CFG["positions"] = P.load_positions(CFG.get("positions", {}))  # danh mục thật nằm trong positions.sealed
NAMES_ALL = {c: n for m in CFG["watchlist"].values() for c, n in m.items()} | {"^N225": "Nikkei 225"}
STATE_FILE = HERE / "state.json"
JST = dt.timezone(dt.timedelta(hours=9))
OFFLINE = "--offline" in sys.argv
ALERT_STATES = {"WATCH": "👀 BOTTOM WATCH", "BOTTOM FORMING": "🌱 BOTTOM FORMING",
                "EARLY ENTRY": "🟡 EARLY ENTRY", "CONFIRMED ENTRY": "🟢 CONFIRMED ENTRY",
                "BREAKOUT": "🚀 BREAKOUT", "EXIT WATCH": "⚠️ EXIT WATCH",
                "EXIT RISK": "🛑 EXIT RISK", "TAKE PROFIT": "💰 TAKE PROFIT"}
ENTRY_STATES = ("EARLY ENTRY", "CONFIRMED ENTRY", "BREAKOUT")


def market_of(code):
    return next(m for m, wl in CFG["watchlist"].items() if code in wl)


# ---------- data_provider ----------
def fetch_all(tickers, period="2y"):
    """Giá ngày, ĐÃ điều chỉnh theo chia tách và cổ tức (auto_adjust) để MA/RCI không nhảy sai quanh ngày 権利落ち."""
    import yfinance as yf
    tickers = list(tickers)
    raw = yf.download(tickers, period=period, interval="1d", auto_adjust=True,
                      group_by="ticker", threads=True, progress=False)
    out = _parse(raw, tickers, quiet=True)
    # tải song song đôi khi rớt mã ("database is locked") → tải lại từng mã bị thiếu, tuần tự
    miss = [t for t in tickers if t not in out]
    for t in miss:
        try:
            one = yf.download([t], period=period, interval="1d", auto_adjust=True,
                              group_by="ticker", threads=False, progress=False)
            out.update(_parse(one, [t]))
        except Exception as e:
            print(f"{t}: không có dữ liệu ({str(e)[:80]})")
    if miss:
        print(f"tải lại {len(miss)} mã bị rớt: {', '.join(miss)} → còn thiếu: {', '.join(t for t in miss if t not in out) or 'không'}")
    return out


def _parse(raw, tickers, quiet=False):
    out = {}
    for t in tickers:
        try:
            df = raw[t] if t in getattr(raw.columns, "levels", [[]])[0] else raw
            df = df.rename(columns=str.lower)[["open", "high", "low", "close", "volume"]].dropna(subset=["close"])
            df.index = pd.to_datetime(df.index).tz_localize(None)
            # Chỉ số (^), tỷ giá (=X), hợp đồng tương lai (=F) thường báo khối lượng = 0 trong phiên:
            # KHÔNG được lọc theo khối lượng, nếu không sẽ mất nến hôm nay (lỗi Nikkei 01/12)
            if t.startswith("^") or t.endswith("=X") or t.endswith("=F"):
                out[t] = df.fillna({"volume": 0})
            else:
                out[t] = df[df.volume.fillna(1) > 0]  # chỉ bỏ ngày không giao dịch (volume = 0)
            if out[t].empty:
                del out[t]
        except Exception as e:
            if not quiet:
                print(f"{t}: không có dữ liệu ({e})")
    return out


# ---------- market regime ----------
def session_open(code, now=None):
    """Sàn của mã đang trong giờ giao dịch? (Nhật 9:00–15:30 JST, Mỹ 9:30–16:00 giờ New York; không xét ngày lễ)"""
    from zoneinfo import ZoneInfo
    if code.endswith(".T"):
        t = (now or dt.datetime.now(JST)).astimezone(JST)
        return t.weekday() < 5 and dt.time(9, 0) <= t.time() < dt.time(15, 30)
    t = (now or dt.datetime.now(JST)).astimezone(ZoneInfo("America/New_York"))
    return t.weekday() < 5 and dt.time(9, 30) <= t.time() < dt.time(16, 0)


def closed_bars(code, d0, now=None):
    """Bỏ nến hôm nay nếu phiên chưa đóng cửa → điểm radar chỉ tính trên nến ngày đã xong.
    Trả về (dữ liệu nến đã đóng, nến hôm nay đang chạy hoặc None)."""
    if d0 is None or len(d0) < 2 or not session_open(code, now):
        return d0, None
    from zoneinfo import ZoneInfo
    tz = JST if code.endswith(".T") else ZoneInfo("America/New_York")
    today = (now or dt.datetime.now(JST)).astimezone(tz).date()
    if d0.index[-1].date() == today:
        return d0.iloc[:-1], d0.iloc[-1]
    return d0, None


def hourly_morning(codes, daily):
    """Lớp 'phiên sáng' theo nến giờ (1時間足) cho bản tin nghỉ trưa. KHÔNG đưa vào điểm 100.
    daily: {mã: dữ liệu ngày} để so với hướng của nến ngày đã đóng."""
    import yfinance as yf
    out = []
    try:
        raw = yf.download(list(codes), period="10d", interval="60m", auto_adjust=True, group_by="ticker",
                          threads=False, progress=False)
    except Exception as e:
        print("1時間足 lỗi:", str(e)[:80]); return out
    hp = _parse(raw, list(codes), quiet=True)
    for c in codes:
        h, d = hp.get(c), daily.get(c)
        if h is None or len(h) < 12:
            continue
        h = h.copy(); h.index = pd.to_datetime(h.index)
        c_ = h.close
        r9 = I.rci(c_, 9)
        ma5 = c_.rolling(5).mean()
        up_h = r9.iloc[-1] > r9.iloc[-2]
        above = c_.iloc[-1] > ma5.iloc[-1]
        hdir = 1 if (up_h and above) else -1 if (not up_h and not above) else 0
        ddir = 0
        if d is not None and len(d) > 30:
            dc, _ = closed_bars(c, d, dt.datetime.now(JST).replace(hour=12, minute=0))
            m5, m25 = dc.close.rolling(5).mean(), dc.close.rolling(25).mean()
            ddir = 1 if dc.close.iloc[-1] > m25.iloc[-1] and m5.iloc[-1] > m5.iloc[-2] else \
                -1 if dc.close.iloc[-1] < m25.iloc[-1] and m5.iloc[-1] < m5.iloc[-2] else 0
        verdict = "xác nhận hướng nến ngày" if hdir and hdir == ddir else "đi ngược hướng nến ngày" if hdir and ddir and hdir != ddir \
            else "chưa rõ"
        name = NAMES_ALL.get(c, c.replace(".T", ""))
        out.append(f"• {name}: RCI9 (giờ) {r9.iloc[-1]:+.0f}{'↗' if up_h else '↘'} · giá {'trên' if above else 'dưới'} MA5 giờ → {verdict}")
    return out


def regime(idx):
    if idx is None or len(idx) < 80:
        return "YELLOW"
    c = idx.close
    ma25, ma75 = c.rolling(25).mean(), c.rolling(75).mean()
    up25 = ma25.iloc[-1] > ma25.iloc[-6]
    if c.iloc[-1] > ma75.iloc[-1] and up25:
        return "GREEN"
    if c.iloc[-1] < ma75.iloc[-1] and not up25:
        return "RED"
    return "YELLOW"


def weekly_weak(data, market):
    """Bộ lọc thị trường chung: chỉ số (Nhật: Nikkei hoặc TOPIX; Mỹ: S&P 500) đóng cửa 週足 dưới MA13
    → trả về tên chỉ số yếu (để hạ điểm tín hiệu mua), không yếu thì None."""
    names = {"^N225": "Nikkei", "1306.T": "TOPIX", "^GSPC": "S&P 500"}
    for t in (("^N225", "1306.T") if market == "JP" else ("^GSPC",) if market == "US" else ()):
        d = data.get(t)
        if d is None or len(d) < 80:
            continue
        w = d.close.resample("W-FRI").last().dropna()
        if len(w) >= 14 and w.iloc[-1] < w.rolling(13).mean().iloc[-1]:
            return names[t]
    return None


WEAK_PENALTY = 10  # điểm trừ cho tín hiệu mua khi thị trường chung yếu


# ---------- database ----------
def load_state():
    return P.load_state(STATE_FILE)


def save_state(s):
    P.save_state(s, STATE_FILE)


# ---------- telegram ----------
SENT = {"ok": 0, "fail": 0}  # đếm tin đã gửi (log chỉ in số, không in nội dung)
NIGHT = False  # tin ban đêm gửi im lặng (không chuông)


def redact(text):
    """Log của repo công khai ai cũng xem được → che dòng có số cp / giá vốn / lời lỗ của danh mục."""
    import re
    keys = ("giá vốn", "Đang giữ", "đang giữ", "cp,", " cp ", "so với giá vốn")
    return "\n".join(re.sub(r"\d[\d,.]*", "•", l) if any(k in l for k in keys) else l for l in text.split("\n"))


def news_bot_ready():
    return bool(os.getenv("NEWS_TELEGRAM_TOKEN", "").strip())


def send(text, ring=False, bot="main"):
    """bot="main": bot radar · bot="news": bot tin tức riêng (NEWS_TELEGRAM_TOKEN; chat mặc định = chat của bot radar)."""
    if bot == "news":
        tok = os.getenv("NEWS_TELEGRAM_TOKEN", "").strip()
        chat = (os.getenv("NEWS_TELEGRAM_CHAT_ID", "") or os.getenv("TELEGRAM_CHAT_ID", "")).strip()
    else:
        tok, chat = os.getenv("TELEGRAM_TOKEN", "").strip(), os.getenv("TELEGRAM_CHAT_ID", "").strip()
    if not tok or not chat:
        print(f"[{'BOT TIN TỨC' if bot == 'news' else 'BOT RADAR'}]\n" + redact(text), "\n" + "-" * 40)
        return
    import requests
    for i in range(0, len(text), 3900):
        r = requests.post(f"https://api.telegram.org/bot{tok}/sendMessage",
                          data={"chat_id": chat, "text": text[i:i + 3900],
                                "disable_notification": "true" if (NIGHT and not ring) else "false"}, timeout=30)
        if not r.ok:
            SENT["fail"] += 1
            print("Telegram lỗi:", r.status_code, r.text)
        else:
            SENT["ok"] += 1


def fmt(x, nd=0):
    return "-" if x is None or pd.isna(x) else f"{x:,.{nd}f}"


def short(code):
    return code.replace(".T", "")


def pos_line(code, close, mk):
    p = CFG["positions"].get(code)
    if not p:
        return None
    pl = (close / p["avg"] - 1) * 100
    amt = (close - p["avg"]) * p["shares"]
    sign = "+" if amt >= 0 else "-"
    return f"📌 Đang giữ {p['shares']} cp @ {mk['cur']}{fmt(p['avg'], mk['nd'])} → {pl:+.1f}% ({sign}{mk['cur']}{abs(amt):,.{mk['nd']}f})"


def alert_text(kind, code, name, d, st, total, pts, why, warn, rk, reg, mk):
    L, nd, cur = d.iloc[-1], mk["nd"], mk["cur"]
    lines = [f"{ALERT_STATES.get(kind, kind)} | {short(code)} {name}",
             f"Giá: {cur}{fmt(L.close, nd)}  |  Điểm: {total}/100 ({E.level(total)})",
             f"RCI 9/13/26: {fmt(L.RCI9)} / {fmt(L.RCI13)} / {fmt(L.RCI26)}",
             f"MA5/25/75: {fmt(L.MA5, nd)} / {fmt(L.MA25, nd)} / {fmt(L.MA75, nd)}  (gap {L.MA_GAP:.1f}%)",
             f"Volume Ratio: {L.VR:.2f}x  |  +DI {L.PDI:.0f} / -DI {L.MDI:.0f} / ADX {L.ADX:.0f}",
             f"Hỗ trợ: {fmt(st['support'], nd)}  |  Kháng cự: {fmt(st['resistance'], nd)}"]
    pl = pos_line(code, L.close, mk)
    if pl: lines.insert(1, pl)
    if rk:
        if kind not in ENTRY_STATES:
            lines.append("(Mức giá dưới chỉ để tham khảo — CHƯA phải tín hiệu vào)")
        lines += [f"Vùng vào: {fmt(rk['entry_lo'], nd)}–{fmt(rk['entry_hi'], nd)}  |  SL: {fmt(rk['sl'], nd)}",
                  f"TP1: {fmt(rk['tp1'], nd)}  |  TP2: {fmt(rk['tp2'], nd)}  |  R/R: {rk['rr']:.1f}",
                  f"Khối lượng gợi ý (rủi ro {cur}{mk['risk_capital']:,}): {rk['shares']} cp"]
    lines.append(f"Thị trường ({mk['index_name']}): {reg}")
    lines.append("Điểm nhóm: " + ", ".join(f"{k} {v}" for k, v in pts.items()))
    lines.append("Lý do:\n- " + "\n- ".join(why[:8]))
    if warn:
        lines.append("Rủi ro:\n- " + "\n- ".join(warn))
    lines.append("(Điểm ≠ xác suất thắng. Không phải lời khuyên đầu tư.)")
    return "\n".join(lines)


def pattern_text(code, name, d, pat, total, reg, mk):
    L, nd, cur = d.iloc[-1], mk["nd"], mk["cur"]
    star = "⭐⭐" if pat["grade"] == "A" else "⭐"
    lines = [f"{star} MÔ HÌNH ĐẸP {pat['grade']} — {pat['status']} | {short(code)} {name}",
             f"Giá: {cur}{fmt(L.close, nd)}  |  Điểm radar: {total}/100  |  Thị trường: {reg}",
             f"MA5/25/75/200: {fmt(L.MA5, nd)} / {fmt(L.MA25, nd)} / {fmt(L.MA75, nd)} / {fmt(L.MA200, nd)}",
             "- " + "\n- ".join(pat["parts"]),
             f"SL tham khảo: {fmt(pat['sl'], nd)}  |  TP1: {fmt(pat['tp1'], nd)}  |  R/R: {pat['rr']:.1f}"]
    pl = pos_line(code, L.close, mk)
    if pl: lines.insert(1, pl)
    if pat["rr"] < CFG["pattern"]["min_rr"]:
        lines.append(f"⚠️ R/R thấp hơn {CFG['pattern']['min_rr']}: cân nhắc chờ giá tốt hơn")
    lines.append("(Mô hình ≠ chắc chắn tăng. Không phải lời khuyên đầu tư.)")
    return "\n".join(lines)


def exit_text(code, name, d, level_, reasons, mk):
    L = d.iloc[-1]
    head = "🛑 MÃ ĐANG GIỮ — RỦI RO THOÁT" if level_ == "EXIT RISK" else "⚠️ MÃ ĐANG GIỮ — THEO DÕI THOÁT"
    return "\n".join([f"{head} | {short(code)} {name}",
                      f"Giá: {mk['cur']}{fmt(L.close, mk['nd'])}", pos_line(code, L.close, mk),
                      "- " + "\n- ".join(reasons), "(Chỉ là cảnh báo kỹ thuật, quyết định là của anh.)"])


def plan_text(pl, mk):
    cur = mk["cur"]
    out = ["", "🎯 KẾ HOẠCH VÀO LỆNH"]
    for p in pl["plans"]:
        mark = "👉 " if pl["rec"] and p["name"].startswith(pl["rec"]) else "   "
        ok = "" if p["ok"] else "  ✖ không đạt"
        out.append(f"{mark}{p['name']}: {p['how']}{ok}")
        out.append(f"   Vào {cur}{fmt(p['entry'], mk['nd'])} | SL {fmt(p['sl'], mk['nd'])} (−{p['risk_pct']:.1f}%) | "
                   f"TP1 {fmt(p['tp1'], mk['nd'])} | TP2 {fmt(p['tp2'], mk['nd'])} | R/R {p['rr']:.1f}")
        out.append(f"   Khối lượng: {p['shares']} cp → rủi ro {cur}{p['risk_amt']:,.{mk['nd']}f}"
                   + (f" ⚠️ vượt mức rủi ro {cur}{mk['risk_capital']:,}" if p["over"] else ""))
        out.append(f"   ↳ {p['cond']}")
    out.append(f"Đề xuất: {pl['rec'] or '—'} — {pl['why']}")
    out.append("Quản lý: chốt 50% ở TP1, dời SL về giá vào, phần còn lại giữ tới TP2 hoặc khi đóng cửa dưới MA5.")
    out.append("Trước khi vào: kiểm tra lịch 決算/cổ tức trong 1–2 tuần tới.")
    return "\n".join(out)


def earnings_note(code, state):
    """Ngày công bố kết quả kinh doanh (決算) sắp tới, lưu đệm 3 ngày. Trả về chuỗi cảnh báo nếu trong 14 ngày."""
    if OFFLINE and not hasattr(sys, "_earn_mock"):
        return ""
    meta = state.setdefault("_meta", {}).setdefault("earn", {})
    today = dt.date.today()
    e = meta.get(code)
    if not e or (today - dt.date.fromisoformat(e["chk"])).days >= 3:
        d_ = ""
        try:
            import yfinance as yf
            cal = yf.Ticker(code).calendar
            ed = cal.get("Earnings Date") if isinstance(cal, dict) else None
            if ed:
                d_ = str(min(x for x in ed if x >= today)) if any(x >= today for x in ed) else ""
        except Exception as ex:
            print("earnings lỗi:", code, ex)
        e = meta[code] = {"d": d_, "chk": str(today)}
    if e["d"]:
        left = (dt.date.fromisoformat(e["d"]) - today).days
        if 0 <= left <= 14:
            return f"⚠️ Công bố KQKD (決算) ngày {e['d'][5:].replace('-', '/')} — còn {left} ngày, giá dễ biến động mạnh"
    return ""


def range_bar(lo, hi, x, cells=8):
    if lo is None or hi is None or hi <= lo:
        return None
    k = max(0, min(cells, round((x - lo) / (hi - lo) * cells)))
    return "▕" + "■" * k + "□" * (cells - k) + "▏"


STATE_VI = {"NORMAL": "Bình thường", "PRE-WATCH": "Bắt đầu đáng chú ý", "WATCH": "Đáng theo dõi",
            "BOTTOM FORMING": "Đang tạo đáy", "EARLY ENTRY": "Có thể mua sớm", "CONFIRMED ENTRY": "Tín hiệu mua rõ",
            "BREAKOUT": "Vượt đỉnh", "EXIT WATCH": "Cẩn thận, đang yếu đi", "EXIT RISK": "Nên cân nhắc bán",
            "TAKE PROFIT": "Đã chạm mục tiêu lời"}
REG_VI = {"GREEN": "Tốt 🟢", "YELLOW": "Trung lập 🟡", "RED": "Xấu 🔴"}


def momentum_vi(r, up):
    if pd.isna(r): return "-"
    zone = ("bị bán quá mạnh (vùng đáy)" if r <= -80 else "yếu" if r <= -50 else "trung tính" if r < 50
            else "mạnh" if r < 80 else "mua quá mạnh (vùng đỉnh)")
    if up:
        trend = "đang hồi lên ↗" if r < 0 else "đang mạnh thêm ↗"
    else:
        trend = "bắt đầu hạ nhiệt ↘" if r >= 50 else "đang yếu đi ↘"
    return f"{zone}, {trend}"


def position_vi(lo, hi, x):
    k = (x - lo) / (hi - lo)
    return "gần đáy vùng → mua rủi ro thấp" if k < 0.35 else "giữa vùng" if k < 0.65 else "gần đỉnh vùng → dễ bị chặn lại"


def plan_vi(rec, close, nd, cur):
    dist = (rec["entry"] / close - 1) * 100
    how = {"A": f"mua quanh giá hiện tại {cur}{fmt(rec['entry'], nd)}",
           "B": f"đặt lệnh chờ mua ở {cur}{fmt(rec['entry'], nd)} (thấp hơn {abs(dist):.1f}%)",
           "C": f"chờ giá vượt {cur}{fmt(rec['entry'], nd)} (cao hơn {abs(dist):.1f}%) rồi mới mua"}[rec["name"][0]]
    return [f"   👉 Gợi ý: {how}",
            f"      Cắt lỗ nếu dưới {fmt(rec['sl'], nd)} · Chốt lời {fmt(rec['tp1'], nd)} · Lời tiềm năng gấp {rec['rr']:.1f} lần lỗ"]


def summary_lines(i, s, code, name, stt, info, mk):
    nd, cur = mk["nd"], mk["cur"]
    out = [f"{i}. {short(code)} {name} — {cur}{fmt(info['close'], nd)} ({info['chg']:+.1f}%)",
           f"   Điểm {s}/100 · {STATE_VI.get(stt, stt)}",
           f"   Đà ngắn hạn: {momentum_vi(info['rci9'], info['rci9_up'])}",
           f"   Xu hướng ~1 tháng: {'đang đi lên ↑' if info['ma25_up'] else 'đang đi xuống ↓'}"]
    bar = range_bar(info["sup"], info["res"], info["close"])
    if bar:
        out.append(f"   Vùng giá: đáy {fmt(info['sup'], nd)} {bar} đỉnh {fmt(info['res'], nd)} → {position_vi(info['sup'], info['res'], info['close'])}")
    if info["pat"]:
        out.append(f"   ⭐ Mô hình đẹp hạng {info['pat']['grade']} ({'đã xác nhận' if info['pat']['status'] == 'XÁC NHẬN' else 'đang hình thành'})")
    pl = info["plan"]
    rec = next((p for p in pl["plans"] if pl["rec"] and p["name"].startswith(pl["rec"])), None)
    out += plan_vi(rec, info["close"], nd, cur) if rec else ["   ⏳ Chưa có điểm mua hợp lý — lời tiềm năng chưa đủ lớn so với rủi ro"]
    if info.get("earn"):
        out.append("   " + info["earn"])
    return out


def _old_summary_lines(i, s, code, name, stt, info, mk):
    nd, cur = mk["nd"], mk["cur"]
    arrow = "↗" if info["rci9_up"] else "↘"
    out = [f"{i}. {short(code)} {name}  {cur}{fmt(info['close'], nd)} ({info['chg']:+.1f}%)",
           f"   {s}đ {stt} | RCI9 {fmt(info['rci9'])}{arrow} | MA25 {fmt(info['ma25'], nd)}{'↑' if info['ma25_up'] else '↓'}"]
    bar = range_bar(info["sup"], info["res"], info["close"])
    if bar:
        out.append(f"   HT {fmt(info['sup'], nd)} {bar} KC {fmt(info['res'], nd)}")
    elif info["sup"]:
        out.append(f"   Hỗ trợ gần nhất {fmt(info['sup'], nd)} (chưa có kháng cự phía trên)")
    if info["pat"]:
        out.append(f"   ⭐ Mô hình đẹp {info['pat']['grade']} — {info['pat']['status']}")
    pl = info["plan"]
    rec = next((p for p in pl["plans"] if pl["rec"] and p["name"].startswith(pl["rec"])), None)
    if rec:
        dist = (rec["entry"] / info["close"] - 1) * 100
        out.append(f"   👉 Vào {rec['name'][0]} {fmt(rec['entry'], nd)} ({dist:+.1f}%) · SL {fmt(rec['sl'], nd)} · TP1 {fmt(rec['tp1'], nd)} · R/R {rec['rr']:.1f}")
    else:
        out.append("   ⏳ Chưa có điểm vào hợp lý (R/R chưa đạt) — chỉ theo dõi")
    return out


# ---------- pipeline ----------
def passes_filters(code, d, mk):
    f = mk["filters"]
    held = code in CFG["positions"]
    min_bars = CFG["positions_min_bars"] if held else f["min_bars"]
    if len(d) < min_bars:
        return False, f"chỉ có {len(d)} phiên (< {min_bars})"
    if held or code.endswith("=F"):
        return True, ""
    t = d.tail(20)
    if d.close.iloc[-1] < f["min_price"]: return False, "giá thấp"
    if t.volume.mean() < f["min_avg_volume"]: return False, "thanh khoản thấp"
    if (t.close * t.volume).mean() < f["min_avg_value_yen"]: return False, "giá trị giao dịch thấp"
    return True, ""


def recently(alerted, key, day):
    last = alerted.get(key)
    return bool(last and (day - dt.date.fromisoformat(last)).days < CFG.get("alert_cooldown_days", 7))


def analyze_one(code, name, d0, reg, mk, state, mode, weak=None):
    d = I.add_all(d0, CFG)
    need = ["MA5", "MA25", "MA75", "RCI9", "RCI13", "RCI26", "PDI", "MDI", "ADX", "ATR", "VR"]
    if d.iloc[-1][need].isna().any():
        print(f"{code}: thiếu dữ liệu chỉ báo, bỏ qua")
        return None
    st = E.structure(d, CFG)
    total, pts, why = E.score(d, st, reg, CFG)
    if weak:  # thị trường chung dưới MA13 週足: bắt đáy dễ sai → hạ điểm
        total = max(0, total - WEAK_PENALTY)
    rk = E.risk(d, st, CFG, mk)
    prev = state.get(code, {})
    ps = prev.get("state", "NORMAL")
    new, warn = E.setup(d, st, total, rk, CFG, ps)
    if weak:
        warn.insert(0, f"{weak} 週足 dưới MA13 → đã hạ {WEAK_PENALTY} điểm tín hiệu mua")
    if code in CFG["leveraged"]:
        warn.append("ETF đòn bẩy 3x: biến động gấp ~3 lần, hao mòn khi đi ngang")
    L, day = d.iloc[-1], d.iloc[-1].name.date()
    if ps in ENTRY_STATES + ("EXIT WATCH",) and prev.get("sl"):
        if L.low <= prev["sl"]:
            new = "EXIT RISK"; warn.insert(0, f"Chạm Stop Loss {fmt(prev['sl'], mk['nd'])}")
        elif L.high >= prev.get("tp1", 1e18) and not prev.get("tp1_hit"):
            new = "TAKE PROFIT"
    rec = {"state": new, "score": total, "date": str(day)}
    if new in ENTRY_STATES and rk and ps not in ENTRY_STATES:
        rec.update(sl=round(rk["sl"], 2), tp1=round(rk["tp1"], 2), entry=round(L.close, 2))
    elif ps in ENTRY_STATES + ("EXIT WATCH", "TAKE PROFIT") and new in ENTRY_STATES + ("EXIT WATCH", "TAKE PROFIT"):
        rec.update({k: prev[k] for k in ("sl", "tp1", "entry") if k in prev})
        rec["tp1_hit"] = prev.get("tp1_hit") or new == "TAKE PROFIT"
    alerted = dict(prev.get("alerted", {}))
    rec["alerted"] = alerted
    pat = None
    last = prev.get("last_alert")  # {"date", "score"} của lần cảnh báo gần nhất của mã này
    if last:
        rec["last_alert"] = last
    quiet = bool(last) and (d.index.date > dt.date.fromisoformat(last["date"])).sum() < CFG.get("quiet_sessions", 3) \
        and abs(total - last.get("score", total)) < CFG.get("quiet_break_score", 15)
    if mode == "scan":
        changed = new != ps and new in ALERT_STATES and not (recently(alerted, new, day) and new not in ("EXIT RISK", "TAKE PROFIT"))
        jump = new == ps and new in ALERT_STATES and abs(total - prev.get("score", 0)) >= CFG["score_change_alert"]
        if quiet and new not in ("EXIT RISK", "TAKE PROFIT") and (changed or jump):
            print(f"{code}: đã cảnh báo {last['date']}, im {CFG.get('quiet_sessions', 3)} phiên (điểm {last['score']}→{total})")
            changed = jump = False
        if changed or jump:
            txt = alert_text(new, code, name, d, st, total, pts, why, warn, rk, reg, mk)
            if new in ENTRY_STATES + ("BOTTOM FORMING", "WATCH"):
                plx = E.entry_plan(d, st, CFG, mk)
                txt += plan_text(plx, mk)
                rp = next((p for p in plx["plans"] if plx["rec"] and p["name"].startswith(plx["rec"])), None)
                if rp and new in ENTRY_STATES + ("BOTTOM FORMING",):
                    SC.record(state, code, new, rp, str(day))
            send(txt)
            alerted[new] = str(day)
            rec["last_alert"] = {"date": str(day), "score": total}
        pat = E.pattern(d, st, CFG) if new not in ("EXIT RISK", "EXIT WATCH") else None
        if pat:
            key = f"PATTERN {pat['grade']} {pat['status']}"
            if not recently(alerted, key, day) and not quiet:
                plx = E.entry_plan(d, st, CFG, mk, pat)
                send(pattern_text(code, name, d, pat, total, reg, mk) + plan_text(plx, mk))
                rp = next((p for p in plx["plans"] if plx["rec"] and p["name"].startswith(plx["rec"])), None)
                if rp:
                    SC.record(state, code, f"PATTERN {pat['grade']}", rp, str(day))
                alerted[key] = str(day)
                rec["last_alert"] = {"date": str(day), "score": total}
        if code in CFG["positions"]:
            ex = E.exit_check(d, st, CFG)
            if ex and not recently(alerted, "HELD " + ex[0], day):
                send(exit_text(code, name, d, ex[0], ex[1], mk), ring=ex[0] == "EXIT RISK")
                alerted["HELD " + ex[0]] = str(day)
    P = d.iloc[-2]
    pat_s = pat if mode == "scan" else (E.pattern(d, st, CFG) if new not in ("EXIT RISK", "EXIT WATCH") else None)
    plan_full = E.entry_plan(d, st, CFG, mk, pat_s)
    rp = next((p for p in plan_full["plans"] if plan_full["rec"] and p["name"].startswith(plan_full["rec"])), None)
    if rp and rp["name"][0] in "BC" and (total >= 40 or pat_s):
        rec["plan"] = {"t": rp["name"][0], "entry": rp["entry"], "sl": rp["sl"], "tp1": rp["tp1"], "date": str(day)}
    if code in CFG["positions"] and st["support"]:
        rec["hold_sl"] = round(st["support"] - 0.3 * L.ATR, 2)
    state[code] = rec
    info = {"close": L.close, "chg": (L.close / P.close - 1) * 100, "sup": st["support"], "res": st["resistance"],
            "ma25": L.MA25, "ma25_up": bool(d.MA25.iloc[-1] > d.MA25.iloc[-6]), "rci9": L.RCI9,
            "rci9_up": bool(L.RCI9 > P.RCI9), "pat": pat_s, "plan": plan_full}
    return total, new, info


def run(mode, markets, data, send_summary=False):
    state = load_state()
    today = dt.datetime.now(JST).date()
    summary = []
    for m in markets:
        mk = CFG["markets"][m]
        idx = data.get(mk["index"]) if mk["index"] else None
        reg = regime(idx)
        weak = weekly_weak(data, m)
        if weak:
            print(f"{m}: {weak} 週足 dưới MA13 → hạ {WEAK_PENALTY} điểm tín hiệu mua")
        if mode == "scan" and idx is not None and not OFFLINE:
            lag = (today - idx.index[-1].date()).days
            if lag > (0 if m == "JP" else 1):
                print(f"{m}: hôm nay không có phiên mới (sàn nghỉ), bỏ qua.")
                continue
        rows = []
        for code, name in CFG["watchlist"][m].items():
            d0 = data.get(code)
            if d0 is None or d0.empty:
                print(f"{code}: không có dữ liệu"); continue
            if (today - d0.index[-1].date()).days > 7 and not OFFLINE:
                print(f"{code}: dữ liệu cũ ({d0.index[-1].date()}), bỏ qua"); continue
            ok, why = passes_filters(code, d0, mk)
            if not ok:
                print(f"{code}: bỏ qua — {why}"); continue
            r = analyze_one(code, name, d0, reg, mk, state, mode, weak)
            if r:
                rows.append((r[0], code, name, r[1], r[2]))
        summary.append((m, mk, reg, rows))
    if mode == "scan":
        SC.evaluate(state, data)
    if mode == "summary" or send_summary:
        title = {"JP": "🔔 SAU GIỜ ĐÓNG CỬA NHẬT", "US": "🌅 SAU GIỜ ĐÓNG CỬA MỸ"}.get(markets[0], "📋 BÁO CÁO TỔNG HỢP")
        out = [f"{title} — {today}"]
        for m, mk, reg, rows in summary:
            rows.sort(key=lambda r: r[0], reverse=True)
            out.append(f"\n【{m}】 Thị trường chung ({mk['index_name']}): {REG_VI.get(reg, reg)} — đã quét {len(rows)} mã")
            for i, (s, c, n, stt, info) in enumerate(rows[:CFG['summary_top']]):
                info["earn"] = earnings_note(c, state)
                out += summary_lines(i + 1, s, c, n, stt, info, mk)
        held = [(m, mk, r) for m, mk, reg, rows in summary for r in rows if r[1] in CFG["positions"]]
        if held:
            out.append("\n📌 DANH MỤC ĐANG GIỮ")
            for m, mk, (s, c, n, stt, info) in held:
                p, close, nd = CFG["positions"][c], info["close"], mk["nd"]
                bar = range_bar(info["sup"], info["res"], close)
                out.append(f"- {short(c)} {n}: {mk['cur']}{fmt(close, nd)} | giá vốn {fmt(p['avg'], nd)} → {'lời' if close >= p['avg'] else 'lỗ'} {abs(close/p['avg']-1)*100:.1f}%")
                out.append(f"   Tình trạng: {STATE_VI.get(stt, stt)} · Đà ngắn hạn: {momentum_vi(info['rci9'], info['rci9_up'])}")
                if bar:
                    out.append(f"   Vùng giá: đáy {fmt(info['sup'], nd)} {bar} đỉnh {fmt(info['res'], nd)} → {position_vi(info['sup'], info['res'], close)}")
                en = earnings_note(c, state)
                if en:
                    out.append("   " + en)
        out.append("\n(Điểm cao = nhiều dấu hiệu tốt cùng lúc, KHÔNG phải xác suất thắng. Không phải lời khuyên đầu tư.)")
        send("\n".join(out))
    save_state(state)


def push_news(markets, catchup=False, tdnet_hours=3, news_only=False, world=False):
    """Tin ảnh hưởng giá + vĩ mô cho các thị trường (có chống báo trùng). Dùng cả trong phiên và các bản tin ngoài giờ."""
    import watcher as W
    state = load_state()
    if world:  # 🌐 tin thế giới (kinh tế, chính trị, xung đột, dầu, vàng, cổ phiếu) — chỉ ở lượt quét tin :25/:55
        try:
            for msg, ring in W.world_alerts(CFG, state):
                send(msg, ring=ring, bot="news" if news_bot_ready() else "main")
        except Exception as e:
            print("tin thế giới lỗi:", e)
    for m in markets:
        try:
            news, main = W.news_alerts(CFG, state, m, catchup=catchup, tdnet_hours=tdnet_hours, macro=False)
            if news_bot_ready() or not os.getenv("TELEGRAM_TOKEN"):  # có bot tin tức (hoặc đang chạy thử): gửi cả 2 bot
                for msg, ring in news:
                    send(msg, ring=ring, bot="news")
                for msg, ring in ([] if news_only else main):
                    send(msg, ring=ring)
            else:  # chưa tạo bot tin tức: gửi tất cả vào bot radar như trước
                for msg, ring in news:
                    send(msg, ring=ring)
        except Exception as e:
            print("tin tức lỗi:", m, e)
    save_state(state)


def market_open(market, now):
    if market == "JP":
        return not jp_holiday(now.date()) and dt.time(9, 0) <= now.time() <= dt.time(15, 40)
    from zoneinfo import ZoneInfo
    ny = now.astimezone(ZoneInfo("America/New_York"))
    return not us_holiday(ny.date()) and dt.time(9, 30) <= ny.time() <= dt.time(16, 10)


def us_is_dst():
    from zoneinfo import ZoneInfo
    return bool(dt.datetime.now(ZoneInfo("America/New_York")).dst())


def jp_holiday(day):
    import jpholiday
    return day.weekday() >= 5 or jpholiday.is_holiday(day) or (day.month, day.day) in ((12, 31), (1, 1), (1, 2), (1, 3))


def us_holiday(day):
    import holidays
    return day.weekday() >= 5 or day in holidays.financial_holidays("NYSE", years=day.year)


def load(tickers):
    if OFFLINE:
        return pd.read_pickle(sys.argv[sys.argv.index("--offline") + 1])
    return fetch_all(sorted(set(tickers)))


# ---------- mốc chính + chạy bù ----------
# GitHub hay trễ/bỏ lịch cron (đo 04/12: bỏ ~60%, trễ tới 1–2 giờ). Mỗi lượt watch / news gap kiểm tra:
# mốc chính nào đã quá giờ (+ CATCHUP_GRACE phút) mà hôm nay chưa chạy → chạy bù ngay.
# Lượt cron thật đến muộn sau đó sẽ thấy "đã chạy" và bỏ qua → không gửi trùng.
CATCHUP_GRACE = 20  # phút


def key_slots(now):
    """[(mode, slot, giờ hẹn, hạn chót chạy bù, có phiên không)] của ngày JST hiện tại."""
    day, wd = now.date(), now.weekday()
    at = lambda h, m: dt.datetime.combine(day, dt.time(h, m), JST)
    season = "summer" if us_is_dst() else "winter"
    us_shift = 1 if season == "summer" else 0  # mùa hè Mỹ: các mốc Mỹ sớm hơn 1 giờ
    jp_ok = not jp_holiday(day)
    return [
        ("brief", "jp-pre", at(8, 15), at(10, 0), jp_ok),
        ("brief", "jp-mid", at(11, 35), at(13, 0), jp_ok),
        ("close", "JP", at(16, 0), at(21, 0), jp_ok),
        ("brief", f"us-pre-{season}", at(22 - us_shift, 50), at(23, 59), wd <= 4 and not us_holiday(day)),
        ("close", f"us-close-{season}", at(6 - us_shift, 30), at(11, 0),
         1 <= wd <= 5 and not us_holiday(day - dt.timedelta(days=1))),
    ]


def slot_key(mode, slot):
    return f"{mode} {slot.replace('-winter', '').replace('-summer', '')}"


def slot_day(slot, now):
    """Ngày của mốc. Bản tin trước giờ Mỹ (22:50) mà cron trễ qua nửa đêm vẫn tính cho hôm trước."""
    return (now - dt.timedelta(days=1)).date() if slot.startswith("us-pre") and now.hour < 12 else now.date()


def slot_done(mode, slot, now):
    return load_state().get("_meta", {}).get("slots", {}).get(slot_key(mode, slot)) == str(slot_day(slot, now))


def mark_slot(mode, slot, now):
    if not os.getenv("TELEGRAM_TOKEN", "").strip():  # chạy thử (không gửi) thì không đánh dấu
        return
    s = load_state()
    s.setdefault("_meta", {}).setdefault("slots", {})[slot_key(mode, slot)] = str(slot_day(slot, now))
    save_state(s)


SLOT_VI = {"brief jp-pre": "trước giờ mở cửa Nhật", "brief jp-mid": "nghỉ trưa Nhật", "close JP": "sau giờ đóng cửa Nhật",
           "brief us-pre": "trước giờ mở cửa Mỹ", "close us-close": "sau giờ đóng cửa Mỹ"}


def warn_missed(now, st):
    """Mốc chính đã quá hạn chạy bù mà vẫn chưa gửi → báo 1 dòng (mỗi mốc 1 lần/ngày)."""
    if not os.getenv("TELEGRAM_TOKEN", "").strip():
        return
    warned = st.setdefault("_meta", {}).setdefault("warned", {})
    # mốc hôm nay + bản tin trước giờ Mỹ của tối hôm qua (hạn 23:59, kiểm tra sau nửa đêm)
    cands = key_slots(now) + [x for x in key_slots(now - dt.timedelta(days=1)) if x[1].startswith("us-pre")]
    for mode, slot, due, deadline, open_ in cands:
        k = slot_key(mode, slot)
        day = str(slot_day(slot, now))
        if open_ and deadline < now <= deadline + dt.timedelta(hours=4) and not slot_done(mode, slot, now) \
                and warned.get(k) != day:
            send(f"⚠️ Bản tin {SLOT_VI.get(k, k)} ({due:%H:%M} ngày {slot_day(slot, now):%d/%m}) chưa gửi được. "
                 f"Mình đã thử chạy bù tới {deadline:%H:%M} nhưng không thành. Các báo động khác vẫn chạy.", ring=False)
            warned[k] = day
            save_state(st)


def catch_up(now):
    st = load_state()
    if "slots" not in st.get("_meta", {}):
        # lần đầu có tính năng này: chưa biết hôm nay mốc nào đã chạy → coi các mốc đã qua giờ là xong, tránh gửi trùng
        if os.getenv("TELEGRAM_TOKEN", "").strip():
            st.setdefault("_meta", {})["slots"] = {slot_key(m, s): str(slot_day(s, now))
                                                   for m, s, due, _, _ in key_slots(now) if due <= now}
            save_state(st)
            print("chạy bù: khởi tạo, coi các mốc đã qua hôm nay là đã chạy")
        return
    warn_missed(now, st)
    for mode, slot, due, deadline, open_ in key_slots(now):
        if open_ and due + dt.timedelta(minutes=CATCHUP_GRACE) <= now <= deadline and not slot_done(mode, slot, now):
            print(f"⏪ CHẠY BÙ: {mode} {slot} (hẹn {due:%H:%M}, cron chưa chạy)")
            try:
                dispatch(mode, slot, now, [mode, slot])
            except Exception as e:  # lỗi chạy bù không được làm hỏng lượt watch/news hiện tại
                import traceback
                traceback.print_exc()
                print(f"chạy bù lỗi: {mode} {slot}: {e}")


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--") and not a.endswith(".pkl")]
    mode = args[0] if args else "summary"
    slot = args[1] if len(args) > 1 else ""
    now = dt.datetime.now(JST)
    print(f"▶ MODE={mode} {slot} · {now:%Y-%m-%d %H:%M} JST · sự kiện={os.getenv('GITHUB_EVENT_NAME', 'tay')}")
    if not OFFLINE and (mode == "watch" or (mode == "news" and slot == "gap")):
        catch_up(now)
    dispatch(mode, slot, now, args)
    print(f"■ xong · đã gửi {SENT['ok']} tin" + (f" · lỗi gửi {SENT['fail']}" if SENT["fail"] else ""))


def dispatch(mode, slot, now, args):
    global NIGHT
    import briefing as B
    NIGHT = False
    # mốc chính do cron đến muộn mà đã được chạy bù rồi → bỏ qua để không gửi trùng
    if mode in ("brief", "close") and os.getenv("GITHUB_EVENT_NAME") == "schedule" and not OFFLINE \
            and slot_done(mode, slot, now):
        print(f"{mode} {slot}: hôm nay đã chạy (chạy bù) → bỏ qua."); return
    # mùa hè/đông của Mỹ: mỗi lịch Mỹ có 2 giờ chạy, chỉ giờ đúng mùa mới làm việc
    if slot.endswith("-summer") and not us_is_dst() or slot.endswith("-winter") and us_is_dst():
        print("Không đúng mùa giờ Mỹ, bỏ qua."); return
    if slot.startswith("us"):
        NIGHT = True
    if not OFFLINE:
        # watch JP ngày lễ: không return, để market_open() chuyển sang "chỉ quét tin" (giờ news gap không chạy ban ngày)
        if slot in ("jp-pre", "jp-mid", "JP") and mode != "watch" and jp_holiday(now.date()):
            print("Sàn Nhật nghỉ hôm nay."); return
        us_day = slot_day(slot, now) if slot.startswith("us-pre") else (now - dt.timedelta(days=1)).date()
        if slot.startswith("us") and us_holiday(us_day):
            print("Sàn Mỹ nghỉ."); return
    if mode == "watch":
        import watcher as W
        market = slot.upper()
        if not OFFLINE and not market_open(market, now):
            print(f"{market}: ngoài giờ giao dịch → chỉ quét tin.")
            push_news(["US", "JP"] if market == "US" else ["JP", "US"], world=True)
            return
        NIGHT = market == "US"
        state = load_state()
        codes = [c for m in CFG["watchlist"].values() for c in m if (c.endswith(".T")) == (market == "JP")]
        data = fetch_all(codes, period="5d") if not OFFLINE else load(codes)
        today = data[codes[0]].index[-1].date() if OFFLINE else (now.date() if market == "JP" else
                 now.astimezone(__import__("zoneinfo").ZoneInfo("America/New_York")).date())
        for msg, ring in W.price_alerts(CFG, state, data, market, today):
            send(msg, ring=ring)
        save_state(state)
        # phiên Nhật (ban ngày ở Nhật) quét luôn tin Mỹ để không lọt tin ra ngoài phiên Mỹ
        push_news(["JP", "US"] if market == "JP" else ["US"], world=True)  # tin thế giới: lịch news gap đã thưa lại
        return
    if mode == "analyze":  # chạy tay: python main.py analyze 1605 1662
        import analyze as A
        for m in A.run(" ".join(args[1:])):
            send(m)
        return
    if mode == "news":  # chạy tay: python main.py news [US|JP|resend]  (resend = chỉ gửi bot tin tức)
        if slot == "gap":  # quét tin định kỳ ngoài phiên (chiều tối Nhật, sáng sớm, cuối tuần)
            push_news(["US", "JP"], tdnet_hours=3, world=True)
            return
        push_news([slot.upper()] if slot in ("us", "jp", "US", "JP") else ["US", "JP"], catchup=True, tdnet_hours=24,
                  news_only=slot == "resend")
        return
    if mode == "weekly":
        tick = [t for m in ("JP", "US") for t in CFG["watchlist"][m]] + ["^N225", "^GSPC"]
        data = load(tick)
        state = load_state()
        SC.evaluate(state, data)
        bt = SC.backtest(CFG, data, I, E)
        send(SC.weekly_text(state, bt, SC.followup(state, data)))
        save_state(state)
        return
    if mode == "brief":
        if slot == "jp-pre":
            t = ["^GSPC", "^IXIC", "^SOX", "JPY=X", "CL=F", "BZ=F", "GC=F", "NIY=F", "^N225"] + [c for c in CFG["positions"] if c.endswith(".T")]
            send(B.premarket_jp(CFG, load(t), load_state()))
            push_news(["US", "JP"], catchup=True, tdnet_hours=16)  # tin Mỹ sau giờ đóng cửa + công bố của cty Nhật tối qua
        elif slot == "jp-mid":
            dmid = load(["^N225", "JPY=X", "^DJI", "^GSPC", "^IXIC", "^SOX", "ES=F", "NQ=F"] + list(CFG["watchlist"]["JP"]))
            st_ = load_state()
            # 1時間足: Nikkei + mã đang giữ + mã đang có tín hiệu (tối đa 6)
            hc = ["^N225"] + [c for c in CFG["positions"] if c.endswith(".T")]
            hc += [c for c in CFG["watchlist"]["JP"] if isinstance(st_.get(c), dict) and st_[c].get("state") in ALERT_STATES and c not in hc]
            hourly = hourly_morning(hc[:6], dmid) if not OFFLINE else []
            send(B.midday_jp(CFG, dmid, hourly=hourly))
        elif slot.startswith("us-pre"):
            t = ["ES=F", "NQ=F", "^N225", "JPY=X", "CL=F", "BZ=F", "GC=F"] + [c for c in CFG["positions"] if not c.endswith(".T")]
            send(B.premarket_us(CFG, load(t), load_state()))
            push_news(["US", "JP"], catchup=True, tdnet_hours=8)
        mark_slot(mode, slot, now)
        return
    markets = {"JP": ["JP"], "us-close-winter": ["US", "CMDTY"], "us-close-summer": ["US", "CMDTY"]}.get(slot) or \
        ([slot.upper()] if slot else list(CFG["watchlist"]))
    if mode == "scan" and markets == ["US"]:
        markets = ["US", "CMDTY"]
    tickers = [t for m in markets for t in CFG["watchlist"][m]]
    tickers += [CFG["markets"][m]["index"] for m in markets if CFG["markets"][m]["index"]]
    if "JP" in markets:
        tickers.append("1306.T")  # TOPIX (ETF) cho bộ lọc thị trường chung
    data = load(tickers)
    if mode == "close":
        run("scan", markets, data, send_summary=True)
        if "JP" in markets:
            push_news(["JP", "US"])
        else:
            push_news(["US"], catchup=True)  # 06:30: tin ra lúc/sau giờ đóng cửa Mỹ
        if slot in ("JP", "us-close-winter", "us-close-summer"):
            mark_slot(mode, slot, now)
    else:
        run(mode, markets, data)


if __name__ == "__main__":
    main()
