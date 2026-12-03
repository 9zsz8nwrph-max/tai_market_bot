"""Bot theo doi gia + MA + khoi luong, gui Telegram. KHONG giao dich.
python monitor.py report  -> bao cao day du
python monitor.py alert   -> chi gui khi co tin hieu
Can 2 secret: TELEGRAM_TOKEN, TELEGRAM_CHAT_ID"""
import json, os, sys, pathlib
import pandas as pd

HERE = pathlib.Path(__file__).parent
CFG = json.loads((HERE / "watchlist.json").read_text())


def fetch(ticker):
    import yfinance as yf
    d = yf.Ticker(ticker).history(period="2y", interval="1d", auto_adjust=False)
    d = d.rename(columns=str.lower)[["open", "high", "low", "close", "volume"]]
    d.index = d.index.tz_localize(None)
    return d.dropna()


def weekly(d):
    return d.resample("W-FRI").agg({"open": "first", "high": "max", "low": "min",
                                    "close": "last", "volume": "sum"}).dropna()


def crossed(a, b):
    """+1 = vua cat len, -1 = vua cat xuong, 0 = khong."""
    a, b = a.dropna(), b.dropna()
    if len(a) < 2 or len(b) < 2:
        return 0
    p, c = a.iloc[-2] - b.iloc[-2], a.iloc[-1] - b.iloc[-1]
    return 1 if p <= 0 < c else -1 if p >= 0 > c else 0


def analyze(name, d):
    d = d.copy()
    for n in (5, 25, 75):
        d[f"MA{n}"] = d.close.rolling(n).mean()
    d["V20"] = d.volume.rolling(20).mean().shift(1)
    w = weekly(d)
    for n in (13, 26):
        w[f"MA{n}"] = w.close.rolling(n).mean()
    last, prev, lw = d.iloc[-1], d.iloc[-2], w.iloc[-1]
    chg = (last.close / prev.close - 1) * 100
    vr = last.volume / last.V20 if last.V20 and last.V20 > 0 else 0
    kairi = (last.close / last.MA25 - 1) * 100 if pd.notna(last.MA25) else 0

    sig = []
    if abs(chg) >= CFG["price_change_pct"]:
        sig.append(f"{'📈' if chg > 0 else '📉'} Bien dong manh {chg:+.1f}%")
    if vr >= CFG["volume_ratio"]:
        sig.append(f"🔊 Khoi luong {vr:.1f}x TB20")
    for ma in ("MA25", "MA75"):
        x = crossed(d.close, d[ma])
        if x:
            sig.append(f"{'✅ Gia cat len' if x > 0 else '⚠️ Gia thung'} {ma} (日足)")
    x = crossed(d.MA5, d.MA25)
    if x:
        sig.append("🟡 Golden cross MA5xMA25 (日足)" if x > 0 else "🔴 Dead cross MA5xMA25 (日足)")
    x = crossed(w.MA13, w.MA26)
    if x:
        sig.append("🟡 Golden cross MA13xMA26 (週足)" if x > 0 else "🔴 Dead cross MA13xMA26 (週足)")
    if abs(kairi) >= CFG["kairi_pct"]:
        sig.append(f"{'🔥 Qua mua' if kairi > 0 else '🧊 Qua ban'}: 乖離率 MA25 {kairi:+.1f}%")

    if last.MA5 > last.MA25 > last.MA75:
        order = "MA5 > MA25 > MA75 (xu huong tang)"
    elif last.MA5 < last.MA25 < last.MA75:
        order = "MA5 duoi MA25 duoi MA75 (xu huong giam)"
    else:
        order = "dan xen"
    text = "\n".join([
        f"{name} - {d.index[-1]:%Y-%m-%d}",
        f"Gia: {last.close:,.2f} ({chg:+.2f}%)",
        f"KL: {last.volume:,.0f} ({vr:.2f}x TB20)",
        f"日足 MA5 {last.MA5:,.1f} | MA25 {last.MA25:,.1f} | MA75 {last.MA75:,.1f}",
        f"=> {order}",
        f"乖離率 MA25: {kairi:+.1f}%",
        f"週足 MA13 {lw.MA13:,.1f} | MA26 {lw.MA26:,.1f}",
    ])
    return text, sig, d


def chart(name, d, path):
    import mplfinance as mpf
    d = d.tail(90)
    ap = [mpf.make_addplot(d[m], color=c, width=1.1) for m, c in
          (("MA5", "#e07b00"), ("MA25", "#1f6fd1"), ("MA75", "#7b3fb5")) if d[m].notna().any()]
    mc = mpf.make_marketcolors(up="#d6453d", down="#2a8f5c", inherit=True)
    mpf.plot(d, type="candle", volume=True, addplot=ap,
             style=mpf.make_mpf_style(base_mpf_style="yahoo", marketcolors=mc),
             title=f"{name} Daily (MA5/25/75)", savefig=dict(fname=path, dpi=120), figsize=(9, 6))


def send(text, photo=None):
    tok, chat = os.getenv("TELEGRAM_TOKEN", "").strip(), os.getenv("TELEGRAM_CHAT_ID", "").strip()
    if not tok or not chat:
        print(text)
        return
    import requests
    base = f"https://api.telegram.org/bot{tok}"
    if photo:
        with open(photo, "rb") as f:
            r = requests.post(f"{base}/sendPhoto", data={"chat_id": chat, "caption": text[:1000]},
                              files={"photo": f}, timeout=30)
        if r.ok:
            return
        print("Gui anh loi, chuyen sang gui chu:", r.status_code, r.text)
    r = requests.post(f"{base}/sendMessage", data={"chat_id": chat, "text": text}, timeout=30)
    if not r.ok:
        print("Telegram loi:", r.status_code, r.text)
        sys.exit(1)


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else "report"
    for s in CFG["symbols"]:
        try:
            text, sig, d = analyze(s["name"], fetch(s["ticker"]))
        except Exception as e:
            print(f"{s['ticker']}: loi lay du lieu {e}")
            continue
        if mode == "alert" and not sig:
            continue
        text += "\n\n" + ("\n".join(sig) if sig else "Khong co tin hieu moi.")
        photo = None
        if s["ticker"] in CFG["chart_for"]:
            try:
                photo = str(HERE / f"chart_{s['name']}.png")
                chart(s["name"], d, photo)
            except Exception as e:
                print("Ve chart loi:", e)
                photo = None
        send(("🔔 " if mode == "alert" else "📊 ") + text, photo)


if __name__ == "__main__":
    main()
