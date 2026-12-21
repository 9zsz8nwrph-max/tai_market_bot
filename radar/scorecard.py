"""Chấm điểm tín hiệu thật đã gửi + backtest 2 năm. Chỉ để đánh giá, không đặt lệnh."""
import datetime as dt
import pandas as pd


def meta(state):
    return state.setdefault("_meta", {})


def simulate(bars, kind, entry, sl, tp1, max_fill=5, max_hold=20):
    """bars: các nến SAU ngày tín hiệu. kind: A (vào ngay), B (chờ hồi về entry), C (chờ vượt entry).
    Trả về (trạng thái, R) — R = lời/lỗ tính theo số lần rủi ro. Cùng nến chạm cả SL và TP -> tính lỗ (thận trọng)."""
    r = entry - sl
    if r <= 0:
        return "invalid", 0.0
    filled_at = 0 if kind == "A" else None
    for i, (_, b) in enumerate(bars.iterrows()):
        if filled_at is None:
            if i >= max_fill:
                return "not_filled", 0.0
            if (kind == "B" and b.low <= entry) or (kind == "C" and b.high >= entry):
                filled_at = i
            else:
                continue
        if b.low <= sl:
            return "loss", -1.0
        if b.high >= tp1:
            return "win", (tp1 - entry) / r
        if i - filled_at >= max_hold:
            return "expired", (b.close - entry) / r
    return ("open", 0.0) if filled_at is not None or len(bars) < max_fill else ("not_filled", 0.0)


def record(state, code, label, plan, day):
    sig = meta(state).setdefault("signals", [])
    for s in sig[-200:]:
        if s["code"] == code and s["label"] == label and (dt.date.fromisoformat(day) - dt.date.fromisoformat(s["date"])).days < 5:
            return
    sig.append({"code": code, "label": label, "date": day, "kind": plan["name"][0], "entry": round(plan["entry"], 2),
                "sl": round(plan["sl"], 2), "tp1": round(plan["tp1"], 2), "status": "open", "R": 0.0})
    del sig[:-500]


def evaluate(state, data):
    for s in meta(state).get("signals", []):
        if s["status"] != "open" or s["code"] not in data:
            continue
        df = data[s["code"]]
        bars = df[df.index.date > dt.date.fromisoformat(s["date"])]
        st, R = simulate(bars, s["kind"], s["entry"], s["sl"], s["tp1"])
        if st != "open":
            s.update(status=st, R=round(R, 2), closed=str(dt.date.today()))


def _stats(rows):
    done = [r for r in rows if r[0] in ("win", "loss", "expired")]
    if not done:
        return None
    wins = sum(1 for r in done if r[0] == "win")
    return len(done), wins / len(done) * 100, sum(r[1] for r in done) / len(done)


# ---------- backtest: chạy lại quy tắc trên lịch sử, không nhìn trước tương lai ----------
def regime_series(idx):
    c = idx.close
    ma25, ma75 = c.rolling(25).mean(), c.rolling(75).mean()
    up = ma25 > ma25.shift(5)
    out = pd.Series("YELLOW", index=c.index)
    out[(c > ma75) & up] = "GREEN"
    out[(c < ma75) & ~up] = "RED"
    return out


def backtest(cfg, data, I, E, markets=("JP", "US"), step=1, cooldown=5):
    res = {}
    for m in markets:
        mk = cfg["markets"][m]
        reg = regime_series(data[mk["index"]]) if mk["index"] in data else None
        for code in cfg["watchlist"][m]:
            d0 = data.get(code)
            if d0 is None or len(d0) < 300:
                continue
            d = I.add_all(d0, cfg)
            last = {}
            for t in range(250, len(d) - 21, step):
                dd = d.iloc[:t + 1]
                if dd.iloc[-1][["MA75", "RCI26", "ATR", "VR"]].isna().any():
                    continue
                rg = reg.asof(dd.index[-1]) if reg is not None else "YELLOW"
                st = E.structure(dd, cfg)
                total, _, _ = E.score(dd, st, rg if isinstance(rg, str) else "YELLOW", cfg)
                rk = E.risk(dd, st, cfg, mk)
                new, _ = E.setup(dd, st, total, rk, cfg, "NORMAL")
                labels = [new] if new in ("BOTTOM FORMING", "EARLY ENTRY", "CONFIRMED ENTRY", "BREAKOUT") else []
                pat = E.pattern(dd, st, cfg)
                if pat:
                    labels.append(f"PATTERN {pat['grade']}")
                for lab in labels:
                    if t - last.get(lab, -99) < cooldown:
                        continue
                    pl = E.entry_plan(dd, st, cfg, mk, pat if lab.startswith("PATTERN") else None)
                    rec = next((p for p in pl["plans"] if pl["rec"] and p["name"].startswith(pl["rec"])), None)
                    if not rec:
                        continue
                    last[lab] = t
                    out = simulate(d.iloc[t + 1:t + 27], rec["name"][0], rec["entry"], rec["sl"], rec["tp1"])
                    res.setdefault(lab, []).append(out)
    return {k: _stats(v) for k, v in res.items()}


LABEL_VI = {"PATTERN A": "⭐⭐ Mô hình đẹp A", "PATTERN B": "⭐ Mô hình đẹp B", "BOTTOM FORMING": "🌱 Đang tạo đáy",
            "EARLY ENTRY": "🟡 Có thể mua sớm", "CONFIRMED ENTRY": "🟢 Tín hiệu mua rõ", "BREAKOUT": "🚀 Vượt đỉnh"}


def followup(state, data, today=None):
    """Cảnh báo đảo chiều đã gửi: giá sau 5 và 20 phiên so với giá lúc báo (đúng = giá cao hơn)."""
    today = today or dt.date.today()
    rows = []
    for s in meta(state).get("signals", []):
        day = dt.date.fromisoformat(s["date"])
        if not 5 <= (today - day).days <= 40 or s["code"] not in data:
            continue
        df = data[s["code"]]
        base = df[df.index.date <= day]
        after = df[df.index.date > day]
        if base.empty or len(after) < 5:
            continue
        c0 = base.close.iloc[-1]
        r5 = (after.close.iloc[4] / c0 - 1) * 100
        r20 = (after.close.iloc[19] / c0 - 1) * 100 if len(after) >= 20 else None
        rows.append({"code": s["code"], "label": s["label"], "date": s["date"], "r5": r5, "r20": r20,
                     "new5": (today - day).days <= 12, "new20": r20 is not None and len(after) < 25})
    return rows


def followup_lines(rows):
    if not rows:
        return []
    out = ["", "🎯 CẢNH BÁO ĐẢO CHIỀU: ĐÚNG HAY SAI? (đúng = giá cao hơn lúc báo)"]
    for key, n, flag in (("r5", 5, "new5"), ("r20", 20, "new20")):
        sel = [r for r in rows if r[flag] and r[key] is not None]
        if not sel:
            continue
        ok = sum(1 for r in sel if r[key] > 0)
        out.append(f"Sau {n} phiên ({len(sel)} cảnh báo): đúng {ok}/{len(sel)}, TB {sum(r[key] for r in sel) / len(sel):+.1f}%")
        for r in sel[:8]:
            out.append(f"  {'✅' if r[key] > 0 else '❌'} {r['code'].replace('.T', '')} {LABEL_VI.get(r['label'], r['label'])} "
                       f"({r['date'][8:10]}/{r['date'][5:7]}): {r[key]:+.1f}%")
    allr = [r for r in rows if r["r5"] is not None]
    if allr:
        out.append(f"40 ngày gần đây: sau 5 phiên đúng {sum(r['r5'] > 0 for r in allr)}/{len(allr)}"
                   + (lambda x: f" · sau 20 phiên đúng {sum(r['r20'] > 0 for r in x)}/{len(x)}" if x else "")(
                       [r for r in allr if r["r20"] is not None]))
    return out


def weekly_text(state, bt, follow=None):
    sig = meta(state).get("signals", [])
    today = dt.date.today()
    week = [s for s in sig if s.get("closed") and (today - dt.date.fromisoformat(s["closed"])).days <= 7]
    out = ["📊 TỔNG KẾT TUẦN — ĐỘ CHÍNH XÁC CỦA BOT", ""]
    out.append(f"🔎 Tín hiệu thật đã kết thúc trong tuần: {len(week)}")
    for s in week:
        icon = {"win": "✅", "loss": "❌", "expired": "⌛", "not_filled": "⏸"}.get(s["status"], "•")
        out.append(f"{icon} {s['code'].replace('.T', '')} {LABEL_VI.get(s['label'], s['label'])}: "
                   + ({"win": "chạm chốt lời", "loss": "chạm cắt lỗ", "expired": "hết 20 phiên", "not_filled": "giá không về điểm mua"}[s["status"]])
                   + (f" ({s['R']:+.1f}R)" if s["status"] in ("win", "loss", "expired") else ""))
    allrows = {}
    for s in sig:
        allrows.setdefault(s["label"], []).append((s["status"], s["R"]))
    out += ["", "📈 Từ trước tới nay (tín hiệu thật):"]
    any_ = False
    for lab, rows in allrows.items():
        st = _stats(rows)
        if st:
            any_ = True
            out.append(f"• {LABEL_VI.get(lab, lab)}: {st[0]} lần · chạm chốt lời {st[1]:.0f}% · lời TB {st[2]:+.2f}R")
    if not any_:
        out.append("• Chưa đủ tín hiệu đã kết thúc để chấm điểm")
    out.append(f"• Đang theo dõi: {sum(1 for s in sig if s['status'] == 'open')} tín hiệu chưa kết thúc")
    if bt:
        out += ["", "🧪 Kiểm tra lịch sử 2 năm (113 mã, giả lập theo đúng quy tắc của bot):"]
        for lab in LABEL_VI:
            st = bt.get(lab)
            if st:
                verdict = "tốt 👍" if st[2] > 0.2 else "tạm được" if st[2] > 0 else "chưa hiệu quả 👎"
                out.append(f"• {LABEL_VI[lab]}: {st[0]} lần · chạm chốt lời {st[1]:.0f}% · lời TB {st[2]:+.2f}R → {verdict}")
    out += followup_lines(follow or [])
    out += ["", "R = lời/lỗ tính theo số lần rủi ro (−1R = mất đúng mức cắt lỗ; +2R = lời gấp đôi rủi ro).",
            "Kết quả quá khứ không đảm bảo tương lai."]
    return "\n".join(out)
