"""Structure + Score + Setup + Risk engines — Phase 1.
Score is a confluence score, NOT a win probability."""
import numpy as np
import pandas as pd

LEVELS = [(90, "HIGH CONFLUENCE"), (80, "CONFIRMED"), (65, "EARLY ENTRY"),
          (50, "WATCH"), (40, "PRE-WATCH"), (0, "NORMAL")]


# ---------------- structure ----------------
def swings(d: pd.DataFrame, k: int):
    """Confirmed pivots only: pivot at bar i is known at bar i+k (no look-ahead)."""
    hi, lo = d.high.to_numpy(), d.low.to_numpy()
    n, highs, lows = len(d), [], []
    for i in range(k, n - k):
        if hi[i] == hi[i - k:i + k + 1].max():
            highs.append((i, hi[i]))
        if lo[i] == lo[i - k:i + k + 1].min():
            lows.append((i, lo[i]))
    return highs, lows


def structure(d: pd.DataFrame, cfg: dict) -> dict:
    k = cfg["swing_k"]
    highs, lows = swings(d, k)
    n, c = len(d), d.close.iloc[-1]
    look = n - cfg["structure_lookback"]
    lows_r = [x for x in lows if x[0] >= look]
    highs_r = [x for x in highs if x[0] >= look]
    sup = max([p for _, p in lows_r if p < c], default=None)
    res = min([p for _, p in highs_r if p > c], default=None)
    res2 = sorted([p for _, p in highs_r if p > c])
    res2 = res2[1] if len(res2) > 1 else None
    s = {"support": sup, "resistance": res, "resistance2": res2,
         "hl": False, "ll": False, "hh": False, "lh": False,
         "bos": False, "sweep": False, "divergence": False}
    if len(lows_r) >= 2:
        (i1, p1), (i2, p2) = lows_r[-2], lows_r[-1]
        s["hl"], s["ll"] = p2 > p1, p2 < p1
        r1, r2 = d.RCI9.iloc[i1], d.RCI9.iloc[i2]
        s["divergence"] = bool(p2 < p1 and pd.notna(r1) and pd.notna(r2) and r2 > r1)
    if len(highs_r) >= 2:
        s["hh"], s["lh"] = highs_r[-1][1] > highs_r[-2][1], highs_r[-1][1] < highs_r[-2][1]
    if highs_r:
        lvl = highs_r[-1][1]
        s["bos"] = bool(c > lvl and d.close.iloc[-2] <= lvl)
    # liquidity sweep / false breakdown: within last 3 bars price pierced the last swing low
    # that was confirmed BEFORE that bar, then closed back above it
    for j in range(n - 3, n):
        prior = [p for i, p in lows if i + k < j]
        if prior and d.low.iloc[j] < prior[-1] and d.close.iloc[-1] > prior[-1]:
            s["sweep"] = True
            s["sweep_level"] = prior[-1]
    return s


# ---------------- helpers ----------------
def rising(s, bars=1):
    return bool(pd.notna(s.iloc[-1]) and pd.notna(s.iloc[-1 - bars]) and s.iloc[-1] > s.iloc[-1 - bars])


def cross_up(a, b, within=3):
    for j in range(1, within + 1):
        if a.iloc[-j] > b.iloc[-j] and a.iloc[-j - 1] <= b.iloc[-j - 1]:
            return True
    return False


def cross_dn(a, b, within=1):
    for j in range(1, within + 1):
        if a.iloc[-j] < b.iloc[-j] and a.iloc[-j - 1] >= b.iloc[-j - 1]:
            return True
    return False


# ---------------- score (100) ----------------
def score_v1(d: pd.DataFrame, st: dict, regime: str, cfg: dict):
    L, P = d.iloc[-1], d.iloc[-2]
    ob = cfg["rci_oversold"]
    pts, why = {}, []

    def add(group, p, reason, cap):
        cur = pts.get(group, 0)
        gain = min(p, cap - cur)
        if gain > 0:
            pts[group] = cur + gain
            why.append(reason)

    # RCI — 30
    r9min5 = d.RCI9.tail(5).min()
    if L.RCI9 <= ob: add("RCI", 6, f"RCI9 quá bán ({L.RCI9:.0f})", 30)
    if L.RCI26 <= ob: add("RCI", 6, f"RCI26 quá bán ({L.RCI26:.0f})", 30)
    if ((d.RCI9 <= ob) & (d.RCI26 <= ob)).tail(5).any(): add("RCI", 6, "RCI9 & RCI26 cùng ≤ -80 (hội tụ đáy)", 30)
    if r9min5 <= -60 and rising(d.RCI9): add("RCI", 6, "RCI9 quay đầu tăng từ vùng thấp", 30)
    if rising(d.RCI13): add("RCI", 3, "RCI13 tăng", 30)
    if L.RCI26 <= -50 and L.RCI26 >= P.RCI26: add("RCI", 3, "RCI26 ổn định/tăng ở vùng thấp", 30)

    # MA — 20
    ext = (L.close / L.MA25 - 1) * 100
    if d.MA_GAP.iloc[-1] < d.MA_GAP.iloc[-4]: add("MA", 4, f"MA5/MA25 hội tụ (gap {L.MA_GAP:.1f}%)", 20)
    if rising(d.MA5): add("MA", 4, "MA5 dốc lên", 20)
    if cross_up(d.MA5, d.MA25, 3): add("MA", 5, "MA5 cắt lên MA25", 20)
    if L.close > L.MA5: add("MA", 3, "Đóng cửa trên MA5", 20)
    if L.close > L.MA25 and ext < cfg["max_extension_pct"]: add("MA", 2, "Đóng cửa trên MA25", 20)
    if abs(d.MA25.iloc[-1] / d.MA25.iloc[-6] - 1) < 0.005 or rising(d.MA25, 5): add("MA", 2, "MA25 đi ngang/dốc lên", 20)

    # Structure — 15
    atr_ = L.ATR
    if st["support"] and 0 < L.close - st["support"] <= 1.5 * atr_: add("STR", 5, "Giá gần hỗ trợ", 15)
    if st["hl"]: add("STR", 5, "Tạo đáy cao hơn (Higher Low)", 15)
    if st["bos"]: add("STR", 5, "Phá đỉnh swing gần nhất (BOS)", 15)

    # Volume — 10 (high volume alone is NOT bullish: require up close)
    if L.VR >= cfg["breakout_vr"] and L.close > P.close: add("VOL", 5, f"Khối lượng tăng {L.VR:.1f}× khi giá tăng", 10)
    down = d.close.diff() < 0
    if (d.volume[down].tail(3) < d.VMA20[down].tail(3)).all() and down.tail(5).sum() >= 2:
        add("VOL", 5, "Khối lượng giảm trong nhịp điều chỉnh", 10)

    # DMI/ADX — 10
    if L.PDI > L.MDI: add("DMI", 5, "+DI > -DI", 10)
    if L.PDI > L.MDI and L.ADX > 20 and rising(d.ADX): add("DMI", 5, f"ADX tăng ({L.ADX:.0f})", 10)

    # Bollinger — 5
    if (d.close < d.BB_LO).tail(5).any() and L.close > L.BB_LO: add("BB", 3, "Giá quay lại trong Bollinger", 5)
    if pd.notna(L.BB_W_PCT) and L.BB_W_PCT < 20: add("BB", 2, f"Bollinger co hẹp (pct {L.BB_W_PCT:.0f})", 5)

    # Liquidity / divergence — 5
    if st["sweep"]: add("LIQ", 3, "Quét thanh khoản/phá đáy giả", 5)
    if st["divergence"]: add("LIQ", 2, "Phân kỳ tăng giá (RCI9)", 5)

    # Market regime — 5
    add("REG", {"GREEN": 5, "YELLOW": 2, "RED": 0}[regime], f"Thị trường {regime}", 5)

    total = int(sum(pts.values()))
    return total, pts, why


def ext_limit(L, cfg):
    """Giới hạn 'giá xa MA25' theo biến động của chính mã: 4 × ATR%, trong khoảng 5–20%.
    (cfg max_extension_pct chỉ dùng khi thiếu ATR)."""
    if pd.isna(L.ATR) or not L.close:
        return cfg["max_extension_pct"]
    return float(min(20.0, max(5.0, 4 * L.ATR / L.close * 100)))


def adx_factor(L):
    """Chế độ thị trường của mã theo ADX: xu hướng giảm mạnh (ADX>25, -DI>+DI) → tín hiệu đảo chiều kém tin (×0.6);
    ADX 20–25 → ×0.8; ADX<20 (đi ngang) hoặc xu hướng tăng → giữ nguyên."""
    if pd.isna(L.ADX) or L.PDI >= L.MDI:
        return 1.0, None
    if L.ADX > 25:
        return 0.6, f"ADX {L.ADX:.0f} > 25, xu hướng giảm mạnh → hạ 40% điểm đảo chiều"
    if L.ADX >= 20:
        return 0.8, f"ADX {L.ADX:.0f} (20–25) → hạ 20% điểm đảo chiều"
    return 1.0, None


def score(d: pd.DataFrame, st: dict, regime: str, cfg: dict):
    """Điểm radar v2 (0–100), chia 4 nhóm để không đếm trùng 1 tín hiệu:
    XU HƯỚNG 35 (MA, cấu trúc, DMI) · ĐỘNG LƯỢNG 30 (RCI) · BIẾN ĐỘNG 15 (Bollinger, quét đáy) · KHỐI LƯỢNG 15 · thị trường 5.
    Quá bán chỉ được nửa điểm nếu chưa có cú kích hoạt (RCI9 cắt lên khỏi -80 / đóng cửa quay lại trên dải dưới BB).
    Điểm đảo chiều (động lượng + biến động) nhân hệ số ADX. Điểm cao = nhiều dấu hiệu cùng lúc, KHÔNG phải xác suất thắng."""
    if cfg.get("score_version", 2) == 1:
        return score_v1(d, st, regime, cfg)
    L, P = d.iloc[-1], d.iloc[-2]
    ob = cfg["rci_oversold"]
    pts, why = {}, []

    def add(group, p, reason, cap):
        cur = pts.get(group, 0)
        gain = min(p, cap - cur)
        if gain > 0:
            pts[group] = cur + gain
            why.append(reason)

    atr_ = L.ATR
    # ---- ĐỘNG LƯỢNG (RCI) — 30 ----
    trig_rci = bool(((d.RCI9.shift(1) <= ob) & (d.RCI9 > ob)).tail(3).any())   # RCI9 vừa cắt lên khỏi -80
    trig_bb = bool((d.close < d.BB_LO).tail(5).any() and L.close > L.BB_LO and L.close > P.close)
    trigger = trig_rci or trig_bb
    both_low = bool(((d.RCI9 <= ob) & (d.RCI26 <= ob)).tail(5).any())
    any_low = bool(((d.RCI9 <= ob) | (d.RCI26 <= ob)).tail(5).any())
    if any_low:  # 1 trạng thái "quá bán" chỉ tính 1 lần (không cộng RCI9, RCI26 và cả hai)
        base = 12 if both_low else 8
        add("ĐỘNG LƯỢNG", base if trigger else base // 2,
            ("RCI9 & RCI26 cùng quá bán" if both_low else "RCI quá bán") + ("" if trigger else " (chưa có kích hoạt → nửa điểm)"), 30)
    if trig_rci:
        add("ĐỘNG LƯỢNG", 10, "RCI9 vừa cắt lên khỏi -80 (kích hoạt)", 30)
    elif d.RCI9.tail(5).min() <= -60 and rising(d.RCI9):
        add("ĐỘNG LƯỢNG", 5, "RCI9 quay đầu tăng từ vùng thấp", 30)
    if rising(d.RCI13): add("ĐỘNG LƯỢNG", 4, "RCI13 tăng", 30)
    if L.RCI26 <= -50 and L.RCI26 >= P.RCI26: add("ĐỘNG LƯỢNG", 4, "RCI26 ổn định/tăng ở vùng thấp", 30)

    # ---- BIẾN ĐỘNG (Bollinger, quét đáy) — 15 ----
    if trig_bb: add("BIẾN ĐỘNG", 6, "Đóng cửa quay lại trên dải dưới Bollinger (kích hoạt)", 15)
    if pd.notna(L.BB_W_PCT) and L.BB_W_PCT < 20: add("BIẾN ĐỘNG", 3, f"Bollinger co hẹp (pct {L.BB_W_PCT:.0f})", 15)
    if st["sweep"]: add("BIẾN ĐỘNG", 4, "Quét thanh khoản/phá đáy giả", 15)
    if st["divergence"]: add("BIẾN ĐỘNG", 2, "Phân kỳ tăng giá (RCI9)", 15)

    # hệ số ADX cho điểm đảo chiều
    f, note = adx_factor(L)
    if f < 1:
        for g in ("ĐỘNG LƯỢNG", "BIẾN ĐỘNG"):
            if g in pts:
                pts[g] = round(pts[g] * f)
        why.append(note)

    # ---- XU HƯỚNG (MA, cấu trúc, DMI) — 35 ----
    ext = (L.close / L.MA25 - 1) * 100
    gap_tol = max(0.5, 0.5 * atr_ / L.close * 100) if pd.notna(atr_) else 1.0
    if d.MA_GAP.iloc[-1] < d.MA_GAP.iloc[-4]: add("XU HƯỚNG", 3, f"MA5/MA25 hội tụ (gap {L.MA_GAP:.1f}%)", 35)
    if rising(d.MA5): add("XU HƯỚNG", 4, "MA5 dốc lên", 35)
    if cross_up(d.MA5, d.MA25, 3): add("XU HƯỚNG", 6, "MA5 cắt lên MA25", 35)
    elif L.MA_GAP < gap_tol and L.MA5 >= P.MA5: add("XU HƯỚNG", 2, f"MA5 sát MA25 (< {gap_tol:.1f}% theo ATR)", 35)
    if L.close > L.MA5: add("XU HƯỚNG", 3, "Đóng cửa trên MA5", 35)
    if L.close > L.MA25 and ext < ext_limit(L, cfg): add("XU HƯỚNG", 3, "Đóng cửa trên MA25", 35)
    if abs(d.MA25.iloc[-1] / d.MA25.iloc[-6] - 1) < 0.005 or rising(d.MA25, 5): add("XU HƯỚNG", 2, "MA25 đi ngang/dốc lên", 35)
    if st["support"] and 0 < L.close - st["support"] <= 1.5 * atr_: add("XU HƯỚNG", 4, "Giá gần hỗ trợ (≤ 1.5 ATR)", 35)
    if st["hl"]: add("XU HƯỚNG", 5, "Tạo đáy cao hơn (Higher Low)", 35)
    if st["bos"]: add("XU HƯỚNG", 5, "Phá đỉnh swing gần nhất (BOS)", 35)
    if L.PDI > L.MDI: add("XU HƯỚNG", 3, "+DI > -DI", 35)
    if L.PDI > L.MDI and L.ADX > 20 and rising(d.ADX): add("XU HƯỚNG", 2, f"ADX tăng ({L.ADX:.0f})", 35)

    # ---- KHỐI LƯỢNG — 15 ----
    if L.VR >= cfg["breakout_vr"] and L.close > P.close: add("KHỐI LƯỢNG", 8, f"Khối lượng tăng {L.VR:.1f}× khi giá tăng", 15)
    elif L.VR >= 1.2 and L.close > P.close: add("KHỐI LƯỢNG", 4, f"Khối lượng khá ({L.VR:.1f}×) khi giá tăng", 15)
    down = d.close.diff() < 0
    if (d.volume[down].tail(3) < d.VMA20[down].tail(3)).all() and down.tail(5).sum() >= 2:
        add("KHỐI LƯỢNG", 7, "Khối lượng giảm trong nhịp điều chỉnh", 15)

    # ---- thị trường chung — 5 ----
    add("THỊ TRƯỜNG", {"GREEN": 5, "YELLOW": 2, "RED": 0}[regime], f"Thị trường {regime}", 5)

    total = int(min(100, sum(pts.values())))
    return total, pts, why


def level(total):
    return next(name for t, name in LEVELS if total >= t)


# ---------------- risk ----------------
def risk(d, st, cfg, mk):
    L = d.iloc[-1]
    if not st["support"]:
        return None  # no structure-based stop -> no entry
    entry = L.close
    sl = st["support"] - cfg["sl_atr_buffer"] * L.ATR
    r = entry - sl
    if r <= 0 or r / entry * 100 > cfg["max_risk_pct"]:
        return None
    tp1 = st["resistance"] if st["resistance"] and st["resistance"] > entry else entry + 2 * r
    tp2 = max(entry + 3 * r, st["resistance2"] or 0)
    rr = (tp1 - entry) / r
    lot = mk["lot"]
    shares = int(mk["risk_capital"] / r // lot * lot)
    return {"entry_lo": entry - 0.3 * L.ATR, "entry_hi": entry, "sl": sl, "tp1": tp1,
            "tp2": tp2, "rr": rr, "shares": shares}


# ---------------- setup / state ----------------
def setup(d, st, total, rk, cfg, prev_state):
    L, P = d.iloc[-1], d.iloc[-2]
    ob = cfg["rci_oversold"]
    rr_ok = bool(rk and rk["rr"] >= cfg["min_rr"])
    warn = []
    ext = (L.close / L.MA25 - 1) * 100
    lim = ext_limit(L, cfg)
    if ext > lim: warn.append(f"Giá đã xa MA25 +{ext:.1f}% (> {lim:.0f}% theo ATR, dễ vào muộn)")
    if L.MDI > L.PDI and L.ADX > 25 and rising(d.ADX): warn.append("DMI giảm mạnh (-DI>+DI, ADX tăng)")
    if st["ll"]: warn.append("Cấu trúc vẫn Lower Low")
    if L.close < L.MA25: warn.append("Giá dưới MA25: xu hướng chưa xác nhận")
    if pd.notna(L.MA200) and L.close < L.MA200: warn.append("Giá dưới MA200: xu hướng dài hạn giảm")
    if L.VR >= cfg["breakout_vr"] and L.close < P.close: warn.append(f"Phiên giảm với khối lượng lớn ({L.VR:.1f}×)")
    if not rk: warn.append("Không xác định được Stop Loss theo cấu trúc")
    elif not rr_ok: warn.append(f"R/R {rk['rr']:.1f} < {cfg['min_rr']}")

    # Exit logic for stocks already in an entry state
    if prev_state in ("EARLY ENTRY", "CONFIRMED ENTRY", "BREAKOUT", "EXIT WATCH"):
        brk = st["support"] is None or (L.close < (st["support"] or 0) and L.VR >= cfg["breakout_vr"])
        if brk or cross_dn(d.MA5, d.MA25) or (st["ll"] and L.close < L.MA25):
            return "EXIT RISK", warn
        if L.close < L.MA5 or (P.RCI9 > 50 and L.RCI9 < P.RCI9):
            return "EXIT WATCH", warn

    strong_bear = L.MDI > L.PDI and L.ADX > 30 and rising(d.ADX)
    near_sup = bool(st["support"] and 0 < L.close - st["support"] <= 1.5 * L.ATR)

    bb_base = (d.BB_W_PCT.tail(15) < 30).any()
    if (bb_base and st["bos"] and L.VR >= cfg["breakout_vr"] and L.PDI > L.MDI
            and ext < lim and rr_ok):
        return "BREAKOUT", warn
    if (total >= 80 and rising(d.RCI9) and rising(d.RCI13) and L.RCI26 >= P.RCI26
            and (cross_up(d.MA5, d.MA25, 3) or L.MA_GAP < max(0.5, 0.5 * L.ATR / L.close * 100)) and L.close > L.MA5
            and (st["hl"] or st["bos"]) and L.VR >= 1.2 and not strong_bear and rr_ok):
        return "CONFIRMED ENTRY", warn
    if (total >= 65 and d.RCI9.tail(5).min() <= -60 and rising(d.RCI9)
            and (L.RCI26 <= ob or L.RCI26 >= P.RCI26) and near_sup and rr_ok):
        return "EARLY ENTRY", warn
    rci_bottom = ((d.RCI9 <= ob) | (d.RCI26 <= ob)).tail(5).any()
    if total >= 50 and rci_bottom and rising(d.RCI9):
        return "BOTTOM FORMING", warn
    lv = level(total)
    if lv in ("EARLY ENTRY", "CONFIRMED", "HIGH CONFLUENCE"):
        lv = "WATCH"  # high score but entry conditions not met -> never a BUY by score alone
    return lv, warn


# ---------------- "mô hình đẹp" của anh Tài: 押し目買い ----------------
def pattern(d: pd.DataFrame, st: dict, cfg: dict):
    """1) RCI ngắn & RCI dài cùng chạm đáy (<= -80) trong vài phiên gần nhất
       2a) Giá lùi về chạm một MA chính ĐANG DỐC LÊN (MA25/MA75/MA200) và giữ được
       2b) hoặc MA5 và MA25 sắp giao nhau (gap nhỏ, đang thu hẹp) / vừa golden cross
       Bắt buộc có (1) + ít nhất một trong (2a), (2b)."""
    pc = cfg["pattern"]
    L, w = d.iloc[-1], pc["window"]
    rs, rl = d[f"RCI{pc['rci_short']}"], d[f"RCI{pc['rci_long']}"]
    lvl = pc["rci_level"]
    if not (rs.tail(w).min() <= lvl and rl.tail(w).min() <= lvl):
        return None
    turning = rs.iloc[-1] > rs.iloc[-2]
    touched = None
    for ma in pc["trend_mas"]:
        m = d[ma]
        if m.tail(pc["slope_bars"] + 1).isna().any() or not m.iloc[-1] > m.iloc[-1 - pc["slope_bars"]]:
            continue  # MA phải dốc lên = xu hướng tăng
        touch = (d.low.tail(w) <= m.tail(w) * (1 + pc["touch_tol_pct"] / 100)).any()
        hold = L.close >= m.iloc[-1] - pc.get("hold_atr", 1.0) * L.ATR  # cho phép xuyên nhẹ, không được thủng sâu
        if touch and hold:
            touched = ma
            break
    g = d.MA_GAP
    near_cross = (g.iloc[-1] < pc["cross_gap_pct"] and g.iloc[-1] < g.iloc[-4]) or cross_up(d.MA5, d.MA25, 3)
    if not (touched or near_cross):
        return None
    uptrend = pd.notna(L.MA75) and d.MA75.iloc[-1] > d.MA75.iloc[-11] and (pd.isna(L.MA200) or L.close > L.MA200)
    grade = "A" if (touched and uptrend and (near_cross or turning)) else "B"
    sl = min(d.low.tail(w).min(), d[touched].iloc[-1] if touched else 1e18) - 0.3 * L.ATR
    r = L.close - sl
    prior_top = d.high.tail(25).max()  # đỉnh trước nhịp điều chỉnh = mục tiêu hồi phục tự nhiên
    tp1 = prior_top if prior_top > L.close else (L.close + 2 * r if r > 0 else None)
    rr = (tp1 - L.close) / r if r > 0 and tp1 else 0
    parts = [f"RCI{pc['rci_short']} ({rs.tail(w).min():.0f}) & RCI{pc['rci_long']} ({rl.tail(w).min():.0f}) cùng chạm đáy"]
    if touched: parts.append(f"Giá chạm {touched} đang dốc lên và giữ được")
    if near_cross: parts.append(f"MA5/MA25 sắp giao nhau (gap {g.iloc[-1]:.1f}%)")
    parts.append("RCI ngắn đã quay đầu tăng ✅" if turning else "RCI ngắn CHƯA quay đầu — đang hình thành")
    if not uptrend: parts.append("⚠️ Xu hướng lớn chưa rõ tăng (MA75 chưa dốc lên hoặc giá dưới MA200)")
    return {"grade": grade, "status": "XÁC NHẬN" if turning else "ĐANG HÌNH THÀNH", "parts": parts,
            "sl": sl, "tp1": tp1, "rr": rr, "touched": touched}


def exit_check(d, st, cfg):
    """Dành cho mã ĐANG NẮM GIỮ: trả về (mức độ, lý do) hoặc None."""
    L, P = d.iloc[-1], d.iloc[-2]
    risk_, watch = [], []
    if st["support"] and L.close < st["support"] and L.VR >= cfg["breakout_vr"]:
        risk_.append(f"Thủng hỗ trợ {st['support']:,.2f} với khối lượng {L.VR:.1f}×")
    if cross_dn(d.MA5, d.MA25): risk_.append("MA5 cắt xuống MA25 (dead cross)")
    if st["ll"] and L.close < L.MA25: risk_.append("Higher Low bị phá (Lower Low) + dưới MA25")
    if L.MDI > L.PDI and P.MDI <= P.PDI: risk_.append("DMI đảo chiều giảm (-DI cắt lên +DI)")
    if L.close < L.MA5 and P.close >= P.MA5: watch.append("Đóng cửa dưới MA5")
    if P.RCI9 > 50 and L.RCI9 < P.RCI9: watch.append(f"RCI9 quay đầu giảm từ vùng cao ({L.RCI9:.0f})")
    if L.ATR > d.ATR.iloc[-6] * 1.3: watch.append("ATR giãn mạnh (biến động tăng)")
    if risk_:
        return "EXIT RISK", risk_ + watch
    if watch:
        return "EXIT WATCH", watch
    return None


# ---------------- Entry planner: 3 phương án vào lệnh ----------------
def _tick(x, mk):
    return round(x) if mk["nd"] == 0 else round(x, 2)


def entry_plan(d, st, cfg, mk, pat=None):
    """Trả về 3 phương án vào lệnh + phương án đề xuất. Chỉ là kế hoạch, không đặt lệnh.
    A. Vào sớm   : mua quanh giá đóng cửa/giá mở cửa phiên sau
    B. Chờ hồi   : lệnh giới hạn (指値) tại vùng hội tụ hỗ trợ (MA đang dốc lên / hỗ trợ swing)
    C. Xác nhận  : lệnh chờ mua (逆指値) khi vượt đỉnh 3 phiên gần nhất kèm khối lượng"""
    L, atr_ = d.iloc[-1], d.iloc[-1].ATR
    min_rr = cfg.get("plan_min_rr", 1.5)
    swing_low = d.low.tail(cfg["pattern"]["window"]).min()
    base_sl = min(swing_low, st["support"] or swing_low) - 0.3 * atr_
    target1 = max(d.high.tail(25).max(), st["resistance"] or 0)
    # vùng hội tụ cho lệnh chờ: MA dốc lên gần nhất bên dưới giá, hoặc hỗ trợ swing
    cands = []
    for ma in ("MA5", "MA25", "MA75"):
        m = d[ma]
        if pd.notna(m.iloc[-1]) and m.iloc[-1] < L.close and m.iloc[-1] >= m.iloc[-6]:
            cands.append((m.iloc[-1], ma))
    if st["support"] and st["support"] < L.close:
        cands.append((st["support"] + 0.2 * atr_, "hỗ trợ swing"))
    near = max(cands, key=lambda x: x[0]) if cands else (L.close - 0.5 * atr_, "−0.5 ATR")
    trig = d.high.tail(3).max() + 0.1 * atr_

    def mk_plan(name, how, entry, sl, cond):
        r = entry - sl
        if r <= 0:
            return None
        tp1 = target1 if target1 > entry + 0.5 * r else entry + 2 * r
        tp2 = max(entry + 3 * r, (st.get("resistance2") or 0))
        rr = (tp1 - entry) / r
        shares = max(mk["lot"], int(mk["risk_capital"] / r // mk["lot"] * mk["lot"]))
        return {"name": name, "risk_amt": shares * r, "over": shares * r > mk["risk_capital"] * 1.5, "how": how, "entry": _tick(entry, mk), "sl": _tick(sl, mk),
                "tp1": _tick(tp1, mk), "tp2": _tick(tp2, mk), "rr": rr, "risk_pct": r / entry * 100,
                "shares": shares, "ok": rr >= min_rr and r / entry * 100 <= cfg["max_risk_pct"], "cond": cond}

    plans = [p for p in (
        mk_plan("A. Vào sớm", "mua quanh giá hiện tại / mở cửa phiên sau", L.close, base_sl,
                f"Bỏ nếu phiên sau mở cửa gap tăng > {fmt_n(L.close + 0.5 * atr_, mk)} (đuổi giá)"),
        mk_plan("B. Chờ hồi (指値)", f"đặt mua giới hạn tại {near[1]}", min(near[0], L.close), base_sl,
                "Hủy lệnh nếu giá đóng cửa dưới SL trước khi khớp, hoặc sau 5 phiên chưa khớp"),
        mk_plan("C. Xác nhận (逆指値)", "lệnh chờ mua khi vượt đỉnh 3 phiên", trig,
                max(base_sl, L.low - 0.3 * atr_) if trig - L.low > atr_ else base_sl,
                "Chỉ giữ lệnh nếu phiên vượt đỉnh có khối lượng ≥ 1.2× TB20"),
    ) if p]
    # chọn phương án theo bối cảnh
    ext_atr = (L.close - L.MA5) / atr_ if pd.notna(L.MA5) else 0
    forming = pat is not None and pat["status"] == "ĐANG HÌNH THÀNH"
    if forming:
        rec, why = "C", "RCI ngắn chưa quay đầu → chờ giá tự chứng minh rồi mới vào"
    elif pat is not None and pat.get("touched"):
        ma = pat["touched"]
        dist = (L.close - d[ma].iloc[-1]) / atr_
        if dist <= 0.5:
            rec, why = "A", f"mô hình đã xác nhận, giá đang sát {ma} dốc lên → điểm mua đẹp nhất là ngay vùng này"
        else:
            rec, why = "B", f"mô hình đã xác nhận nhưng giá đã bật khỏi {ma} {dist:.1f} ATR → chờ hồi về gần {ma}"
    elif L.close < L.MA25:
        rec, why = "C", "giá còn dưới MA25, chưa có mô hình xác nhận → chờ vượt đỉnh ngắn hạn"
    elif ext_atr > 1.0:
        rec, why = "B", f"giá đã cách MA5 {ext_atr:.1f} ATR → không đuổi, chờ hồi"
    else:
        rec, why = "A", "giá sát hỗ trợ, RCI đã quay đầu → rủi ro thấp nhất khi vào sớm"
    by = {p["name"][0]: p for p in plans}
    if rec in by and not by[rec]["ok"]:
        alt = [p for p in plans if p["ok"]]
        if alt:
            best = max(alt, key=lambda p: p["rr"])
            why += f" — nhưng R/R chưa đạt, chuyển sang {best['name'][:2].strip('.')}"
            rec = best["name"][0]
        else:
            rec, why = None, "chưa phương án nào đạt R/R tối thiểu → CHỈ THEO DÕI, chưa vào"
    return {"plans": plans, "rec": rec, "why": why}


def fmt_n(x, mk):
    return f"{x:,.{mk['nd']}f}"
