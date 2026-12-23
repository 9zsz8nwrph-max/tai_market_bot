"""Bản tin theo giờ: trước mở cửa Nhật (08:15), nghỉ trưa Nhật (11:35), trước mở cửa Mỹ (22:50/21:50).
Chỉ để tham khảo — không tạo tín hiệu mua/bán, không đặt lệnh."""
import datetime as dt, json, pathlib, re
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime
import pandas as pd

JST = dt.timezone(dt.timedelta(hours=9))
HERE = pathlib.Path(__file__).parent

MACRO = {"^DJI": "Dow Jones", "^GSPC": "S&P 500", "^IXIC": "Nasdaq", "^SOX": "Bán dẫn Mỹ (SOX)", "JPY=X": "Đô/Yên",
         "CL=F": "Dầu WTI", "BZ=F": "Dầu Brent", "GC=F": "Vàng", "NIY=F": "HĐ tương lai Nikkei",
         "ES=F": "HĐ tương lai S&P 500", "NQ=F": "HĐ tương lai Nasdaq", "^N225": "Nikkei 225"}
# chuỗi tác động: biến động lớn ở thị trường gốc -> nhóm mã Nhật thường bị ảnh hưởng
CASCADE = [("^SOX", 2.0, "Bán dẫn Mỹ", ["8035.T", "6857.T", "285A.T", "3436.T", "4063.T"]),
           ("CL=F", 2.0, "Giá dầu", ["1605.T", "1662.T", "5020.T", "5019.T", "5021.T"]),
           ("JPY=X", 0.5, "Đô/Yên", ["7203.T", "7267.T", "6902.T", "7261.T"])]


def chg(df):
    if df is None or len(df) < 2:
        return None, None
    return df.close.iloc[-1], (df.close.iloc[-1] / df.close.iloc[-2] - 1) * 100


def arrow(p):
    return "🟢" if p is not None and p > 0.3 else "🔴" if p is not None and p < -0.3 else "⚪"


def line(name, df, nd=2):
    px, p = chg(df)
    return f"{arrow(p)} {name}: {px:,.{nd}f} ({p:+.1f}%)" if px is not None else f"⚪ {name}: -"


# ---------- dịch tiêu đề sang tiếng Việt (Google Translate web, miễn phí; lỗi thì giữ nguyên bản gốc) ----------
_TR_BLOCKED = False  # Google chặn (429) → bỏ dịch trong phần còn lại của lần chạy, không gọi dồn thêm


def _mymemory(t, src):
    """Dịch dự phòng qua MyMemory (miễn phí) khi Google chặn máy chủ GitHub (429)."""
    import requests
    r = requests.get("https://api.mymemory.translated.net/get", params={"q": t[:450], "langpair": f"{src}|vi"}, timeout=15)
    r.raise_for_status()
    j = r.json()
    out = (j.get("responseData") or {}).get("translatedText") or ""
    if j.get("responseStatus") not in (200, "200") or not out or "MYMEMORY WARNING" in out.upper():
        raise RuntimeError(str(j.get("responseDetails"))[:80])
    return out.strip()


def _fallback_vi(titles, src):
    """Google lỗi → dịch từng tiêu đề qua MyMemory; tiêu đề nào vẫn lỗi thì giữ nguyên bản gốc."""
    out, fails = [], 0
    for t in titles:
        if fails >= 3:  # MyMemory cũng hết hạn mức → thôi, giữ bản gốc
            out.append(t)
            continue
        try:
            out.append(_mymemory(t, src) or t)
        except Exception as e:
            fails += 1
            print("dịch dự phòng lỗi:", str(e)[:80])
            out.append(t)
    return out


def translate_vi(titles, src="ja"):
    global _TR_BLOCKED
    if not titles:
        return titles
    if _TR_BLOCKED:
        return _fallback_vi(titles, src)
    import requests, time
    joined = "\n".join(titles)
    for attempt in range(2):  # 429 thường hết sau vài giây → thử lại 1 lần
        try:
            r = requests.get("https://translate.googleapis.com/translate_a/single",
                             params={"client": "gtx", "sl": src, "tl": "vi", "dt": "t", "q": joined}, timeout=15)
            if r.status_code == 429 and attempt == 0:
                time.sleep(5)
                continue
            r.raise_for_status()
            out = "".join(seg[0] for seg in r.json()[0] if seg and seg[0]).split("\n")
            return [o.strip() or t for o, t in zip(out, titles)] if len(out) == len(titles) else _fallback_vi(titles, src)
        except Exception as e:
            if getattr(getattr(e, "response", None), "status_code", None) == 429:
                _TR_BLOCKED = True
                print("dịch lỗi: Google chặn tạm (429) → chuyển sang MyMemory cho phần còn lại của lượt này")
            else:
                print("dịch lỗi:", str(e)[:120])
            return _fallback_vi(titles, src)
    return _fallback_vi(titles, src)


# ---------- tin tức: Google News RSS (miễn phí, không cần khóa API) ----------
JUNK = re.compile(r"株価・株式情報|株価/株式情報|株式情報|株価チャート|掲示板|銘柄情報|株価予想|\[[A-Z]{1,5}\]|みんかぶ（株価|会社概要")
GLOSSARY = [("Nikkei trung bình", "Nikkei 225"), ("Trung bình Nikkei", "Nikkei 225"), ("trung bình Nikkei", "Nikkei 225"),
            ("Chỉ số trung bình chứng khoán Nikkei", "Nikkei 225"), ("Chứng khoán Tokyo", "Sàn Tokyo")]


def _norm(t):
    return re.sub(r"[\s、。,.・:：!！?？「」『』（）()【】\[\]〜~|｜-]", "", t)


def _similar(a, b):
    """Giống nhau nếu chung nhiều cặp ký tự liền nhau, hoặc chung các con số quan trọng (vd 60454)."""
    na, nb = _norm(a), _norm(b)
    ga, gb = {na[i:i + 2] for i in range(len(na) - 1)}, {nb[i:i + 2] for i in range(len(nb) - 1)}
    if ga and gb and len(ga & gb) / min(len(ga), len(gb)) >= 0.5:
        return True
    nums = lambda x: {n.replace(",", "") for n in re.findall(r"\d[\d,]{3,}(?:\.\d+)?", x)}
    return bool(nums(a) & nums(b))


# Báo chính thống tiếng Anh + trang tin chính thức của công ty / hãng phát hành thông cáo.
# Chỉ giữ tin có nguồn thuộc danh sách này (kiểm tra theo tên miền của nguồn, không tin vào tiêu đề).
TRUSTED_EN = {
    "reuters.com": "Reuters", "bloomberg.com": "Bloomberg", "cnbc.com": "CNBC", "wsj.com": "WSJ", "ft.com": "Financial Times",
    "apnews.com": "AP", "marketwatch.com": "MarketWatch", "barrons.com": "Barron's", "nytimes.com": "New York Times",
    "asia.nikkei.com": "Nikkei Asia", "axios.com": "Axios", "theinformation.com": "The Information",
    "techcrunch.com": "TechCrunch", "theverge.com": "The Verge", "arstechnica.com": "Ars Technica",
    "finance.yahoo.com": "Yahoo Finance", "investors.com": "IBD", "fortune.com": "Fortune", "forbes.com": "Forbes",
    "businessinsider.com": "Business Insider", "spacenews.com": "SpaceNews", "electrek.co": "Electrek",
    # thông cáo chính thức
    "businesswire.com": "Business Wire", "prnewswire.com": "PR Newswire", "globenewswire.com": "GlobeNewswire",
    "nvidianews.nvidia.com": "NVIDIA (chính thức)", "blogs.nvidia.com": "NVIDIA (chính thức)", "ir.amd.com": "AMD (chính thức)",
    "amd.com": "AMD (chính thức)", "spacex.com": "SpaceX (chính thức)", "anthropic.com": "Anthropic (chính thức)",
    "waymo.com": "Waymo (chính thức)", "blog.google": "Google (chính thức)", "abc.xyz": "Alphabet (chính thức)",
    "aboutamazon.com": "Amazon (chính thức)", "about.fb.com": "Meta (chính thức)", "apple.com": "Apple (chính thức)",
    "tesla.com": "Tesla (chính thức)", "intel.com": "Intel (chính thức)", "rocketlabusa.com": "Rocket Lab (chính thức)",
}
# site: để Google News trả về đúng các nguồn trên (rút gọn, tránh câu tìm quá dài)
EN_SITES = ["reuters.com", "bloomberg.com", "cnbc.com", "wsj.com", "ft.com", "apnews.com", "marketwatch.com",
            "barrons.com", "techcrunch.com", "theverge.com", "finance.yahoo.com", "businesswire.com",
            "prnewswire.com", "globenewswire.com", "axios.com", "asia.nikkei.com"]


# báo/đài chính thống tiếng Nhật (Google News bản Nhật chỉ cho tên nguồn) — dùng cho tin vĩ mô
TRUSTED_JA = re.compile(r"日本経済新聞|日経|ロイター|Reuters|ブルームバーグ|Bloomberg|NHK|時事|共同通信|朝日新聞|読売新聞|毎日新聞|"
                        r"産経|TBS|テレ朝|テレビ朝日|日テレ|FNN|フジ|東洋経済|ダイヤモンド|株探|かぶたん|QUICK|四季報|CNN|AFP|"
                        r"ウォール・ストリート・ジャーナル|WSJ|Forbes|東京新聞|中日新聞|北海道新聞|ニッポン放送")


def trusted_ja(src):
    return bool(TRUSTED_JA.search(src or ""))


def _domain(u):
    import urllib.parse
    h = urllib.parse.urlparse(u or "").netloc.lower()
    return h[4:] if h.startswith("www.") else h


def trusted_name(src_url):
    """Tên nguồn nếu thuộc danh sách chính thống, ngược lại None."""
    d = _domain(src_url)
    for k, v in TRUSTED_EN.items():
        if d == k or d.endswith("." + k):
            return v
    return None


# thông tin phụ của mỗi tin (giờ đăng, các báo khác cùng đưa tin) — để ghi "(Reuters, WSJ, Bloomberg)" và giờ ET/JST
META = {}
_ALIAS = {"The Wall Street Journal": "WSJ", "Bloomberg.com": "Bloomberg", "Associated Press": "AP", "AP News": "AP",
          "Financial Times": "Financial Times", "Yahoo Finance": "Yahoo Finance", "CNBC": "CNBC", "Reuters": "Reuters"}


def _related_sources(desc):
    """Google News gắn danh sách các báo cùng đưa tin trong <description> (thẻ <font>)."""
    names = re.findall(r"<font[^>]*>([^<]+)</font>", desc or "")
    out = []
    for n in names:
        n = _ALIAS.get(n.strip(), n.strip())
        if n and n not in out:
            out.append(n)
    return out


def sources_of(title, first):
    """Nguồn chính + tối đa 2 báo uy tín khác cùng đưa tin."""
    m = META.get(title, {})
    trusted = set(TRUSTED_EN.values()) | set(_ALIAS.values()) | {"NHK", "日本経済新聞", "日経", "ロイター", "Bloomberg"}
    rest = [n for n in m.get("srcs", []) if n != first and n in trusted]
    return ", ".join(([first] if first else []) + rest[:2])


def when_text(title):
    """Giờ đăng: '05:12 JST (15:12 ET)'."""
    w = META.get(title, {}).get("when")
    if not w:
        return ""
    from zoneinfo import ZoneInfo
    j, e = w.astimezone(JST), w.astimezone(ZoneInfo("America/New_York"))
    return f"{j:%H:%M} JST {j.day}/{j.month} ({e:%H:%M} ET)"


_NEWS_FAILS = 0
NEWS_FAIL_LIMIT = 3


def fetch_news(q, hours, fetch=None, lang="ja", trusted_only=False):
    """Google News RSS. lang="ja": bản Nhật (như cũ). lang="en": bản Mỹ tiếng Anh.
    trusted_only: chỉ giữ tin từ TRUSTED_EN."""
    import urllib.parse
    if fetch is None:
        import requests
        fetch = lambda u: requests.get(u, timeout=15, headers={"User-Agent": "Mozilla/5.0"}).text
    loc = "&hl=ja&gl=JP&ceid=JP:ja" if lang == "ja" else "&hl=en-US&gl=US&ceid=US:en"
    url = "https://news.google.com/rss/search?q=" + urllib.parse.quote(q) + loc
    cutoff = dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=hours)
    import time
    global _NEWS_FAILS
    if _NEWS_FAILS >= NEWS_FAIL_LIMIT:  # Google News đang chặn → bỏ qua, lượt sau quét lại (đã có chống trùng)
        return []
    root = None
    for attempt in range(2):  # Google đôi khi chặn tạm khi gọi dồn dập → nghỉ rồi thử lại 1 lần
        time.sleep(0.4 if attempt == 0 else 3)
        try:
            root = ET.fromstring(fetch(url))
            break
        except Exception as e:
            err = e
    if root is None:
        _NEWS_FAILS += 1
        print("news lỗi:", q[:60], str(err)[:80])
        if _NEWS_FAILS == NEWS_FAIL_LIMIT:
            print(f"news: {NEWS_FAIL_LIMIT} lỗi liên tiếp → Google News đang chặn, dừng tìm tin trong lượt này")
        return []
    _NEWS_FAILS = 0
    out = []
    for it in root.iter("item"):
        title = (it.findtext("title") or "").strip()
        s = it.find("source")
        src = ((s.text if s is not None else "") or "").strip()
        if trusted_only:
            src = trusted_name(s.get("url") if s is not None else "")
            if not src:
                continue
        try:
            when = parsedate_to_datetime(it.findtext("pubDate"))
        except Exception:
            continue
        title = re.sub(r"\s+-\s+[^-]+$", "", title)
        if when >= cutoff and not JUNK.search(title) and len(_norm(title)) >= 12:
            m = META.setdefault(title, {"when": when, "srcs": []})
            m["srcs"] += [x for x in _related_sources(it.findtext("description")) if x not in m["srcs"]]
            out.append((when, title, src))
    return sorted(out, reverse=True)


def en_query(terms, days=1):
    """Câu tìm tiếng Anh: (A OR B) (site:reuters.com OR ...) when:1d"""
    t = " OR ".join(f'"{x}"' if " " in x else x for x in terms)
    s = " OR ".join("site:" + x for x in EN_SITES)
    return f"({t}) ({s}) when:{days}d"


def _is_ja(t):
    return bool(re.search(r"[぀-ヿ一-鿿]", t))


def translate_mixed(titles):
    """Dịch danh sách lẫn tiếng Nhật + tiếng Anh: tách theo ngôn ngữ, dịch mỗi nhóm 1 lần, giữ thứ tự."""
    idx = {"ja": [i for i, t in enumerate(titles) if _is_ja(t)], "en": [i for i, t in enumerate(titles) if not _is_ja(t)]}
    out = list(titles)
    for lang, ids in idx.items():
        if ids:
            for i, v in zip(ids, translate_vi([titles[i] for i in ids], src=lang)):
                out[i] = v
    for a_, b_ in GLOSSARY:
        out = [v.replace(a_, b_) for v in out]
    return out


def news_sections(sections, hours=12, fetch=None):
    """sections: [(tiêu đề nhóm, [truy vấn...], số tin tối đa)]. Lọc trùng trên TOÀN bản tin, dịch 1 lần."""
    picked, seen = [], []
    for head, queries, k in sections:
        got = []
        for q in queries:
            for _, title, src in fetch_news(q, hours, fetch):
                if len(got) >= k:
                    break
                if any(_similar(title, t) for t in seen):
                    continue
                seen.append(title)
                got.append((title, src))
        if got:
            picked.append((head, got))
    flat = [t for _, g in picked for t, _ in g]
    vi = translate_vi(flat)
    for a_, b_ in GLOSSARY:
        vi = [v.replace(a_, b_) for v in vi]
    lines, i = [], 0
    for head, g in picked:
        lines.append(head)
        for _, src in g:
            lines.append(f"• {vi[i]}" + (f" ({src})" if src else ""))
            i += 1
    return lines


WORLD = [("🛢 Trung Đông:", ["中東 情勢", "イラン", "原油 中東"], 2),
         ("🇰🇷 Hàn Quốc:", ["韓国株 KOSPI", "韓国 経済"], 1),
         ("🇨🇳 Trung Quốc / 🇪🇺 Châu Âu:", ["中国株 上海総合", "欧州株"], 2)]


def news(queries, hours=14, per_query=2, total=6, fetch=None):
    """Tương thích cũ: 1 nhóm duy nhất."""
    return [l for l in news_sections([("", queries, total)], hours, fetch) if l]


def watch_today(state, wl, keys=("WATCH", "BOTTOM FORMING", "EARLY ENTRY", "CONFIRMED ENTRY", "BREAKOUT")):
    names = {t: n for m in wl.values() for t, n in m.items()}
    picks = [(v.get("score", 0), t) for t, v in state.items() if v.get("state") in keys and t in names]
    pats = [t for t, v in state.items() if t in names and any(k.startswith("PATTERN") for k in v.get("alerted", {}))]
    return [f"{t.replace('.T', '')} {names[t]} ({state[t]['score']}đ)" for _, t in sorted(picks, reverse=True)[:5]], \
           [f"{t.replace('.T', '')} {names[t]}" for t in pats[:5]]


def holdings_block(cfg, data, codes, when="hôm nay"):
    out = []
    for c in codes:
        p, df = cfg["positions"][c], data.get(c)
        px, d = chg(df)
        if px is None:
            continue
        nd = 0 if c.endswith(".T") else 2
        cur = "¥" if c.endswith(".T") else "$"
        pl = (px / p["avg"] - 1) * 100
        nm = next((w[c] for w in cfg["watchlist"].values() if c in w), "")
        out.append(f"{arrow(d)} {c.replace('.T', '')} {nm}: {cur}{px:,.{nd}f} ({d:+.1f}% {when}) | {'lời' if pl >= 0 else 'lỗ'} {abs(pl):.1f}% so với giá vốn")
    return out


def premarket_jp(cfg, data, state, news_fn=news_sections):
    out = ["☀️ TRƯỚC GIỜ MỞ CỬA NHẬT (9:00)", "", "🌎 Đêm qua:"]
    out += [line(MACRO[t], data.get(t), 0 if t == "NIY=F" else 2) for t in ("^GSPC", "^IXIC", "^SOX", "JPY=X", "CL=F", "BZ=F", "GC=F")]
    fut, n225 = data.get("NIY=F"), data.get("^N225")
    if fut is not None and n225 is not None and len(n225):
        gap = (fut.close.iloc[-1] / n225.close.iloc[-1] - 1) * 100
        out.append(f"📍 HĐ tương lai Nikkei {fut.close.iloc[-1]:,.0f} so với đóng cửa hôm qua {n225.close.iloc[-1]:,.0f} → dự kiến mở cửa {'TĂNG' if gap > 0.3 else 'GIẢM' if gap < -0.3 else 'đi ngang'} ~{gap:+.1f}%")
    casc = []
    for t, th, label, codes in CASCADE:
        _, p = chg(data.get(t))
        if p is not None and abs(p) >= th:
            nm = {c: n for m in cfg["watchlist"].values() for c, n in m.items()}
            who = ", ".join(nm.get(c, c) for c in codes if c in nm)
            note = " (yên yếu đi)" if t == "JPY=X" and p > 0 else " (yên mạnh lên)" if t == "JPY=X" else ""
            casc.append(f"{label} {p:+.1f}%{note} → {'dễ TĂNG' if p > 0 else 'dễ GIẢM'}: {who}")
    if casc:
        out += ["", "🔗 Tác động lên mã Nhật:"] + ["• " + x for x in casc]
    held = [c for c in cfg["positions"] if c.endswith(".T")]
    hb = holdings_block(cfg, data, held, when="phiên hôm qua")
    if hb:
        out += ["", "📌 Mã đang giữ (giá đóng cửa hôm qua):"] + hb
    picks, pats = watch_today(state, {"JP": cfg["watchlist"]["JP"]})
    if picks or pats:
        out += ["", "👀 Đáng chú ý hôm nay:"] + ["• " + x for x in picks] + ["⭐ " + x + " (mô hình đẹp)" for x in pats]
    nw = news_fn([("🇯🇵 Nhật:", ["東京株式 見通し 寄り付き", "日経平均 きょう"], 2),
                  ("🇺🇸 Mỹ:", ["NYダウ 終値", "米国株 ナスダック"], 2)] + WORLD, hours=14)
    if nw:
        out += ["", "📰 Tin đáng chú ý:"] + nw
    out.append("\n(Dự kiến dựa trên HĐ tương lai và phiên Mỹ đêm qua, có thể khác giá mở cửa thật.)")
    return "\n".join(out)


def midday_jp(cfg, data, news_fn=news_sections, hourly=None):
    out = ["🍱 TỔNG KẾT PHIÊN SÁNG NHẬT (tạm tính)", ""]
    out.append(line("Nikkei 225", data.get("^N225"), 0))
    out.append(line("Đô/Yên", data.get("JPY=X")))
    out += ["", "🇺🇸 Mỹ đêm qua (giá đóng cửa so với phiên trước):"]
    out += [line(MACRO[t], data.get(t)) for t in ("^DJI", "^GSPC", "^IXIC", "^SOX")]
    out += ["🇺🇸 Hợp đồng tương lai Mỹ lúc này (so với lúc Mỹ đóng cửa):"]
    out += [line(MACRO[t], data.get(t)) for t in ("ES=F", "NQ=F")]
    held = [c for c in cfg["positions"] if c.endswith(".T")]
    hb = holdings_block(cfg, data, held)
    if hb:
        out += ["", "📌 Mã đang giữ:"] + hb
    moves = []
    for c, n in cfg["watchlist"]["JP"].items():
        px, p = chg(data.get(c))
        if p is not None and abs(p) >= 3 and c not in held:
            moves.append((p, c, n, px))
    moves.sort(reverse=True)
    if moves:
        out += ["", "⚡ Biến động mạnh (±3%):"]
        out += [f"{arrow(p)} {c.replace('.T', '')} {n}: ¥{px:,.0f} ({p:+.1f}%)" for p, c, n, px in (moves[:4] + moves[-4:] if len(moves) > 8 else moves)]
    if hourly:
        out += ["", "⏱ Phiên sáng theo 1時間足 (tham khảo, KHÔNG tính vào điểm 100):"] + hourly
        out.append("  (Phiên sáng chỉ ~2,5 nến giờ, nến 11:00–11:30 là nửa nến; giá trễ ~20 phút; nến giờ nhiễu hơn nến ngày.)")
    names = [cfg["watchlist"]["JP"][c] for c in held if c in cfg["watchlist"]["JP"]]
    nw = news_fn([("🇯🇵 Nhật (phiên sáng):", ["日経平均 前場", "東証 前引け"], 2),
                  ("🇺🇸 Mỹ:", ["米国株 先物", "NYダウ"], 1)] + WORLD, hours=8)
    out += ["", "📰 Tin tức:"] + (nw or ["• (Chưa tìm thấy tin mới)"])
    out.append("\n(Tin tức dịch tự động, có thể chưa sát nghĩa. Giá trễ ~20 phút. Chỉ để tham khảo.)")
    return "\n".join(out)


def premarket_us(cfg, data, state, news_fn=news_sections):
    out = ["🌙 TRƯỚC GIỜ MỞ CỬA MỸ", ""]
    out += [line(MACRO[t], data.get(t), 0 if t in ("^N225",) else 2) for t in ("ES=F", "NQ=F", "^N225", "JPY=X", "CL=F", "BZ=F", "GC=F")]
    held = [c for c in cfg["positions"] if not c.endswith(".T")]
    hb = holdings_block(cfg, data, held, when="phiên trước")
    if hb:
        out += ["", "📌 Mã Mỹ đang giữ (giá đóng cửa gần nhất):"] + hb
    picks, pats = watch_today(state, {"US": cfg["watchlist"]["US"], "CMDTY": cfg["watchlist"]["CMDTY"]})
    if picks or pats:
        out += ["", "👀 Đáng chú ý:"] + ["• " + x for x in picks] + ["⭐ " + x + " (mô hình đẹp)" for x in pats]
    nw = news_fn([("🇺🇸 Mỹ:", ["米国株 見通し", "NYダウ 先物"], 2),
                  ("🇯🇵 Nhật (phiên hôm nay):", ["日経平均 大引け"], 1)] + WORLD, hours=12)
    if nw:
        out += ["", "📰 Tin đáng chú ý:"] + nw
    return "\n".join(out)
