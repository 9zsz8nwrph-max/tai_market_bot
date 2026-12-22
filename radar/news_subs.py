"""Bot tin tức cho bạn bè (tiếng Nhật): mỗi người nhận phần chung (TEXT_JA) + danh mục riêng của họ.
Danh sách bạn bè và mã của họ nằm trong Cloudflare KV, đọc qua Worker GET /subs (header x-key).
Không đọc hay gửi watchlist / vị thế của anh Tài. Chỉ để tham khảo, không phải lời khuyên đầu tư.

Biến môi trường: SUBS_URL, SUBS_KEY, NEWS_TELEGRAM_TOKEN, TEXT_JA (tuỳ chọn), DRY_RUN=1 (in ra, không gửi).
"""
import datetime as dt, json, os, sys, time, urllib.request

import briefing as B

JST = dt.timezone(dt.timedelta(hours=9))
DISCLAIMER = "（自動配信・参考情報です。投資助言ではありません。）"
NEWS_PER_TICKER = 2
NEWS_HOURS = 24


def get_users(url, key):
    req = urllib.request.Request(url, headers={"x-key": key, "user-agent": "tai-news-subs"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.load(r).get("users", [])


def price(code):
    """(giá cuối, % so với phiên trước) — None nếu không lấy được."""
    try:
        import yfinance as yf
        d = yf.Ticker(code).history(period="7d", interval="1d", auto_adjust=False)
        c = d["Close"].dropna()
        if len(c) < 2:
            return None
        return float(c.iloc[-1]), float(c.iloc[-1] / c.iloc[-2] - 1) * 100
    except Exception as e:
        print("giá lỗi:", code, str(e)[:80])
        return None


def news(code, name):
    """Tiêu đề tin tiếng Nhật (Google News JP) trong 24 giờ qua."""
    num = code.replace(".T", "")
    q = f"{name} {num}" if code.endswith(".T") and name else (name or num)
    if not code.endswith(".T") and not name:
        q = f"{num} 株"
    seen, out = set(), []
    for _, title, src in B.fetch_news(q, NEWS_HOURS):
        k = B._norm(title)
        if k in seen:
            continue
        seen.add(k)
        out.append(f"   ・{title}" + (f"（{src}）" if src else ""))
        if len(out) >= NEWS_PER_TICKER:
            break
    return out


def fmt_price(code, p):
    if p is None:
        return "—"
    v, pct = p
    a = "🟢" if pct > 0.3 else "🔴" if pct < -0.3 else "⚪"
    nd = 0 if code.endswith(".T") and v >= 1000 else 2
    return f"{a} {v:,.{nd}f}（{pct:+.2f}%）"


def personal(tickers, cache):
    now = dt.datetime.now(JST)
    lines = [f"📋 あなたのウォッチリスト（{now:%m/%d %H:%M} JST）"]
    for t in tickers:
        code, name = t["c"], t.get("n") or ""
        if code not in cache:
            cache[code] = (price(code), news(code, name))
        p, nw = cache[code]
        label = code.replace(".T", "") + (f" {name}" if name else "")
        lines.append(f"▶ {label}: {fmt_price(code, p)}")
        lines += nw or ["   ・新しいニュースなし"]
    return "\n".join(lines)


def split(text, limit=3900):
    parts, cur = [], ""
    for line in text.split("\n"):
        if len(cur) + len(line) + 1 > limit:
            parts.append(cur)
            cur = ""
        cur += line + "\n"
    parts.append(cur)
    return [p for p in parts if p.strip()]


def send(tok, chat, text):
    for p in split(text):
        req = urllib.request.Request(f"https://api.telegram.org/bot{tok}/sendMessage",
                                     data=json.dumps({"chat_id": chat, "text": p}).encode(),
                                     headers={"content-type": "application/json"})
        urllib.request.urlopen(req, timeout=20)
        time.sleep(0.1)


def main():
    url, key = os.getenv("SUBS_URL", "").strip(), os.getenv("SUBS_KEY", "").strip()
    tok = os.getenv("NEWS_TELEGRAM_TOKEN", "").strip()
    common = os.getenv("TEXT_JA", "").strip()
    dry = os.getenv("DRY_RUN") == "1"
    if not url or not key or (not tok and not dry):
        print("Chưa cấu hình SUBS_URL / SUBS_KEY / NEWS_TELEGRAM_TOKEN → bỏ qua phần bạn bè.")
        return 0
    users = get_users(url, key)
    print("Số bạn bè:", len(users))
    cache, fails = {}, 0
    for u in users:
        body = "\n\n".join(x for x in [common, personal(u["tickers"], cache), DISCLAIMER if not common else ""] if x)
        if dry:
            print(f"--- {u['chat']} ---\n{body}")
            continue
        try:
            send(tok, u["chat"], body)
            print("đã gửi:", u["chat"])
        except Exception as e:  # ví dụ họ đã chặn bot → bỏ qua người đó, gửi tiếp người khác
            fails += 1
            print("gửi lỗi:", u["chat"], str(e)[:100])
    return 1 if users and fails == len(users) else 0


if __name__ == "__main__":
    sys.exit(main())
