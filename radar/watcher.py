"""Theo dõi trong phiên (30 phút/lần): giá chạm điểm mua / cắt lỗ / biến động mạnh, và tin tức ảnh hưởng giá.
Chỉ báo động, không đặt lệnh."""
import datetime as dt, re
import briefing as B

IMPACT = re.compile(r"決算|上方修正|下方修正|増配|減配|無配|自社株買い|TOB|買収|合併|提携|資本業務|不祥事|行政処分|業務停止|"
                    r"リコール|特別損失|減損|ストップ高|ストップ安|急騰|急落|格上げ|格下げ|目標株価|株式分割|公募|増資|上場廃止|"
                    r"監理|粉飾|訴訟|事故|火災|停止|"
                    r"協業|発表|新製品|投入|パートナーシップ|共同開発|出資|受注|契約|新サービス|量産|承認|認可|撤退|売却")
# tin tiếng Anh: hợp tác, ra mắt, thương vụ, kết quả kinh doanh, nâng/hạ hạng, pháp lý, biến động mạnh...
EN_IMPACT = re.compile(r"partner|team(?:s|ed)? up|collaborat|alliance|joint venture|\bdeal\b|agreement|contract|acquir|acquisition|"
                       r"merger|merge|buyout|takeover|stake|invest|launch|unveil|announc|introduc|debut|roll(?:s|ed)? out|"
                       r"earnings|results|revenue|guidance|forecast|outlook|beats?|miss(?:es)?|profit|"
                       r"upgrade|downgrade|price target|layoff|job cuts|recall|probe|investigat|lawsuit|\bsues?\b|antitrust|"
                       r"\bfine[sd]?\b|\bban\b|export|tariff|sanction|\bIPO\b|split|buyback|dividend|\bCEO\b|resign|steps? down|"
                       r"halt|outage|surge|soar|jump|plunge|tumble|slump|sink|record|approv|FDA|SEC|DOJ|FTC|"
                       r"\btaps?\b|picks?\b|select|\bsigns?\b|\binks?\b|\bwins?\b|expand|strategic|multi-?year|supply", re.I)
# tin "nặng" được ưu tiên khi 1 mã có nhiều tin
EN_STRONG = re.compile(r"partner|team(?:s|ed)? up|collaborat|alliance|joint venture|\bdeal\b|agreement|acquir|merger|takeover|"
                       r"launch|unveil|strategic|multi-?year|\btaps?\b|earnings|guidance|upgrade|downgrade|probe|investigat|"
                       r"\bban\b|export|tariff|sanction|antitrust|lawsuit|recall|layoff|\bIPO\b", re.I)
MACRO_Q = ["イラン 攻撃", "ホルムズ海峡", "中東 停戦", "日銀 利上げ", "FRB 利下げ 決定", "米 関税 発表", "原油 急騰", "原油 急落",
           "米雇用統計", "米CPI", "円相場 急", "為替介入", "中国 台湾", "ロシア ウクライナ", "北朝鮮 ミサイル", "半導体 規制", "日経平均 急落", "日経平均 急騰"]
MACRO_HIT = re.compile(r"攻撃|空爆|停戦|合意|決定|利上げ|利下げ|発表|制裁|急騰|急落|暴落|ショック|封鎖|介入|発射|規制|上回|下回|予想")
MACRO_Q_EN = [["Federal Reserve", "Fed rate"], ["Bank of Japan"], ["OPEC"], ["Iran", "Strait of Hormuz"], ["tariff", "tariffs"],
              ["jobs report", "payrolls"], ["CPI", "inflation"], ["Treasury yields"], ["China", "Taiwan"], ["Russia", "Ukraine"],
              ["chip export", "export controls"], ["oil prices"], ["Wall Street", "S&P 500"]]
MACRO_HIT_EN = re.compile(r"strike|attack|ceasefire|truce|deal|decid|decision|hike|cut|raise|announc|sanction|surge|soar|"
                          r"plunge|crash|tumble|blockade|clos|record|jump|slump|sink|rall|beat|miss|hotter|cooler|tighten|"
                          r"invad|missile|ban|curb|restrict", re.I)


_STOP = {"the", "a", "an", "to", "of", "in", "on", "for", "and", "with", "as", "its", "it", "is", "at", "by", "from",
         "after", "says", "said", "stock", "stocks", "shares", "new", "into", "over", "how", "why", "what", "this", "that"}


def _words(t):
    return {w for w in re.findall(r"[a-z0-9]+", t.lower()) if w not in _STOP and len(w) > 2}


def _same_story(a, b):
    """Tiếng Anh: chung ≥50% từ quan trọng (vd 2 bài khác báo cùng 1 sự kiện)."""
    wa, wb = _words(a), _words(b)
    if len(wa) < 3 or len(wb) < 3:
        return False
    ov = len(wa & wb) / min(len(wa), len(wb))
    caps = lambda t: set(re.findall(r"\b[A-Z][A-Za-z]{2,}\b", t)) - {"The", "And", "For", "With", "After", "How", "Why", "What"}
    return ov >= 0.5 or (len(caps(a) & caps(b)) >= 2 and ov >= 0.3)  # chung ≥2 tên riêng (vd Cerebras + Nvidia)


def _seen(meta, title):
    lst = meta.setdefault("news_seen", [])
    if any(B._similar(title, t) or (not B._is_ja(title) and _same_story(title, t)) for t in lst):
        return True
    lst.append(title)
    del lst[:-600]
    return False


def price_alerts(cfg, state, data, market, today):
    meta = state.setdefault("_meta", {})
    done = meta.setdefault("intraday", {})
    for k in [k for k in done if k != str(today)]:
        del done[k]
    fired = done.setdefault(str(today), [])
    names = {c: n for m in cfg["watchlist"].values() for c, n in m.items()}
    codes = [c for c in names if (c.endswith(".T")) == (market == "JP")]
    out = []
    for c in codes:
        df = data.get(c)
        if df is None or len(df) < 2 or df.index[-1].date() != today:
            continue
        L, P = df.iloc[-1], df.iloc[-2]
        px, chg = L.close, (L.close / P.close - 1) * 100
        held, st = c in cfg["positions"], state.get(c, {})
        nd, cur = (0, "¥") if c.endswith(".T") else (2, "$")
        tag = f"{c.replace('.T', '')} {names[c]}"

        def fire(key, msg, ring=False):
            if f"{c}:{key}" not in fired:
                fired.append(f"{c}:{key}")
                out.append((msg, ring))

        if held:
            p = cfg["positions"][c]
            pl = (px / p["avg"] - 1) * 100
            hold = f"\n📌 Đang giữ {p['shares']} cp, giá vốn {p['avg']:,.{nd}f} → {'lời' if pl >= 0 else 'lỗ'} {abs(pl):.1f}%"
            if st.get("hold_sl") and L.low <= st["hold_sl"]:
                fire("sl", f"🛑 CHẠM MỨC CẮT LỖ | {tag}\nGiá {cur}{px:,.{nd}f} đã xuống dưới mức cắt lỗ {st['hold_sl']:,.{nd}f} (đáy vùng hỗ trợ)."
                     + hold + "\nCân nhắc giảm vị thế theo kế hoạch của anh.", ring=True)
            for lv in (6, 3):
                if abs(chg) >= lv:
                    fire(f"move{lv}{'+' if chg > 0 else '-'}", f"{'🚀' if chg > 0 else '⚠️'} MÃ ĐANG GIỮ {'TĂNG' if chg > 0 else 'GIẢM'} MẠNH | {tag}\n"
                         f"Giá {cur}{px:,.{nd}f} ({chg:+.1f}% so với hôm qua)" + hold)
                    break
        plan = st.get("plan")
        if plan and (today - dt.date.fromisoformat(plan["date"])).days <= 7:
            if plan["t"] == "B" and L.low <= plan["entry"]:
                fire("entryB", f"🎯 GIÁ ĐÃ VỀ ĐIỂM MUA | {tag}\nTrong phiên giá đã chạm mức chờ mua {plan['entry']:,.{nd}f} (bot gợi ý ngày {plan['date']}). Giá hiện tại {cur}{px:,.{nd}f}.\n"
                     f"Cắt lỗ nếu dưới {plan['sl']:,.{nd}f} · Chốt lời {plan['tp1']:,.{nd}f}\nKiểm tra lại tin tức trước khi vào lệnh.")
            if plan["t"] == "C" and L.high >= plan["entry"]:
                back = " ⚠️ nhưng đã quay xuống lại, chưa giữ được" if px < plan["entry"] else ""
                fire("entryC", f"🎯 GIÁ ĐÃ VƯỢT ĐIỂM MUA | {tag}\nTrong phiên giá đã vượt {plan['entry']:,.{nd}f} (điểm mua chờ xác nhận ngày {plan['date']}). Giá hiện tại {cur}{px:,.{nd}f}{back}.\n"
                     f"Chỉ nên vào nếu giữ được trên mức này và khối lượng lớn. Cắt lỗ {plan['sl']:,.{nd}f} · Chốt lời {plan['tp1']:,.{nd}f}")
    return out


def tdnet(codes, fetch=None, hours=3):
    """適時開示 (công bố thông tin bắt buộc của công ty Nhật) qua API miễn phí không chính thức của TDnet."""
    out = []
    if fetch is None:
        import requests
        fetch = lambda u: requests.get(u, timeout=15).json()
    for c in codes:
        try:
            items = fetch(f"https://webapi.yanoshin.jp/webapi/tdnet/list/{c.replace('.T', '')}.json?limit=5").get("items", [])
        except Exception as e:
            print("tdnet lỗi:", c, e)
            continue
        for it in items:
            t = it.get("Tdnet", {})
            try:
                when = dt.datetime.strptime(t["pubdate"], "%Y-%m-%d %H:%M:%S").replace(tzinfo=B.JST)
            except Exception:
                continue
            if dt.datetime.now(B.JST) - when <= dt.timedelta(hours=hours):
                out.append((c, t.get("title", ""), t.get("document_url", ""), when))
    return out


# ---------- mức cảnh báo 1–5 (chấm theo quy tắc, chưa dùng AI) ----------
LV5 = re.compile(r"TOB|買収(?:へ|を発表|提案)|上場廃止|粉飾|業務停止|下方修正|上方修正|ストップ高|ストップ安|経営破綻|"
                 r"takeover|to acquire|buyout|merger agreement|bankrupt|delist|halt|export (?:ban|curb|control)|"
                 r"\bban(?:s|ned)?\b|fraud|plunge|crash|ceasefire|strike on|attack|blockade|(?:raises|cuts|hikes) rates|"
                 r"利上げ(?:を)?決定|利下げ(?:を)?決定|攻撃|空爆|封鎖|停戦|機雷", re.I)
LV4 = re.compile(r"決算|増配|減配|無配|自社株買い|資本業務|提携|格上げ|格下げ|行政処分|リコール|特別損失|減損|増資|急騰|急落|"
                 r"earnings|guidance|forecast|results|acquir|acquisition|merger|partner|team(?:s|ed)? up|alliance|"
                 r"strategic|multi-?year|\bmerge|upgrade|downgrade|probe|investigat|antitrust|lawsuit|\bsues?\b|"
                 r"tariff|sanction|surge|soar|tumble|slump|layoff|job cuts|\bIPO\b|適時開示", re.I)
LV3 = re.compile(r"協業|共同開発|出資|受注|契約|株式分割|目標株価|\\bdeal\\b|launch|unveil|contract|agreement|\btaps?\b|\bsigns?\b|"
                 r"\binks?\b|price target|\bCEO\b|resign|steps? down|split|buyback|dividend|recall|stake|invest|"
                 r"jump|record|approv|FDA|outage", re.I)
LV2 = re.compile(r"発表|新製品|投入|新サービス|上昇|下落|announc|introduc|expand|roll(?:s|ed)? out|debut|select|picks?\b|\b(?:rise|fall|gain|drop|climb|slide)s?\b", re.I)


ROUTINE = re.compile(r"取得状況|経過|進捗|訂正|一部変更|定款|役員人事|招集|コーポレート・ガバナンス")
SPECULATIVE = re.compile(r"\?|？|可能性|見通し|予想|か$|専門家|could|might|may |would|analyst says|expects?|sees\b", re.I)


# tin vĩ mô chỉ giữ mức cao khi dính tới thị trường (dầu, lãi suất, tỷ giá, thuế quan, chip, chứng khoán...)
MARKET_LINK = re.compile(r"原油|石油|ホルムズ|金利|利上げ|利下げ|日銀|FRB|円|為替|関税|半導体|株|日経|OPEC|"
                         r"oil|crude|Hormuz|rate|Fed|yen|dollar|tariff|chip|semiconductor|stock|market|yield|inflation|"
                         r"Nvidia|export|sanction|gold|silver|金価格|金相場|OPEC|Brent|WTI", re.I)


def level(title, held=False, n_src=1, macro=False):
    """1 = nhẹ … 5 = rất nặng. Mã đang giữ +1, ≥3 báo lớn cùng đưa tin +1.
    Tin vĩ mô / tin mang tính dự đoán −1. Công bố định kỳ (tiến độ mua lại cp...) tối đa 2."""
    lv = 5 if LV5.search(title) else 4 if LV4.search(title) else 3 if LV3.search(title) else 2 if LV2.search(title) else 1
    lv += held + (n_src >= 3) - bool(SPECULATIVE.search(title)) - (macro and not MARKET_LINK.search(title)) * 3
    if ROUTINE.search(title):
        lv = min(lv, 2)
    return max(1, min(5, lv))


LABEL_MIN = 3  # tin mã: từ mức 3 mới gắn nhãn 🚨 (tin thường không gắn) · tin vĩ mô: từ mức 4


def badge(lv):
    return f"🚨 Cảnh báo {lv}/5 " + "🟥" * lv + "⬜" * (5 - lv)


def tdnet_recent(codes, fetch=None, hours=3):
    """1 lần gọi: toàn bộ công bố gần đây trên TDnet, lọc theo danh sách mã (cả watchlist Nhật)."""
    if fetch is None:
        import requests
        fetch = lambda u: requests.get(u, timeout=20).json()
    want = {c.replace(".T", ""): c for c in codes}
    try:
        items = fetch("https://webapi.yanoshin.jp/webapi/tdnet/list/recent.json?limit=500").get("items", [])
    except Exception as e:
        print("tdnet recent lỗi:", e)
        return None
    out = []
    for it in items:
        t = it.get("Tdnet", {})
        code = str(t.get("company_code", ""))[:4]
        if code not in want:
            continue
        try:
            when = dt.datetime.strptime(t["pubdate"], "%Y-%m-%d %H:%M:%S").replace(tzinfo=B.JST)
        except Exception:
            continue
        if dt.datetime.now(B.JST) - when <= dt.timedelta(hours=hours):
            out.append((want[code], t.get("title", ""), t.get("document_url", ""), when))
    return out


JA_SUFFIX = re.compile(r"(ホールディングス|ＨＤ|HD|グループ本社|グループ|株式会社|工業|製作所)$")


def ja_terms(name):
    """Tên tìm tin cho mã Nhật: tên đầy đủ + tên rút gọn (bỏ 'ホールディングス', 'グループ'...)."""
    t = [name]
    short = JA_SUFFIX.sub("", name)
    if short != name and len(short) >= 2:
        t.append(short)
    return t


# tin "đời thường" trùng tên công ty (bóng chày Rakuten Eagles, áo thun Yamaha...) → bỏ
NOISE_JA = re.compile(r"選手|投手|捕手|球団|契約更改|ＦＡ|FA権|プロ野球|イーグルス|ジャイアンツ|ファイターズ|試合|優勝|監督|"
                      r"ライブ|コンサート|グッズ|Tシャツ|ＴＳ|キャンペーン|プレゼント|セール|レシピ|新色|発売記念|イベント開催")
# báo kinh tế / tài chính Nhật được chấp nhận cho tin mã Nhật ngoài danh mục đang giữ
TRUSTED_JA_BIZ = re.compile(r"日本経済新聞|日経|ロイター|Reuters|ブルームバーグ|Bloomberg|株探|かぶたん|QUICK|時事|共同通信|東洋経済|"
                            r"ダイヤモンド|四季報|みんかぶ|トレーダーズ|モーニングスター|フィスコ|NHK|産経|日刊工業|ITmedia|Impress|ZDNET")


def _batches(xs, n):
    return [xs[i:i + n] for i in range(0, len(xs), n)]


def _mentions(title, terms):
    return any(re.search(r"(?<![A-Za-z])" + re.escape(t) + r"(?![A-Za-z])", title, re.I) for t in terms)


def news_alerts(cfg, state, market, news_fetch=None, tdnet_fetch=None, hours=12, tdnet_hours=3, macro=True, catchup=False):
    """Tin ảnh hưởng giá cho 1 thị trường. Nhìn lại `hours` giờ; tin đã báo thì không báo lại (news_seen).
    - Mã đang giữ / đang có kế hoạch mua: mỗi tin 1 tin nhắn, có chuông.
    - Mã Mỹ khác trong danh sách theo dõi: gom thành 1 bản tin, không chuông.
    Trả về (tin cho bot tin tức, tin cho bot radar). Mỗi tin có nhãn 🚨 1–5.
    Mã Mỹ lấy tin tiếng Anh từ báo chính thống (Reuters, Bloomberg, CNBC...) + thông cáo chính thức.
    catchup=True: chạy ngoài phiên (06:30, 08:15...) để bắt tin ra lúc bot không quét → gắn nhãn "Báo bù"."""
    meta = state.setdefault("_meta", {})
    names = {c: n for m in cfg["watchlist"].values() for c, n in m.items()}
    is_mk = lambda c: (c.endswith(".T")) == (market == "JP")
    focus = [c for c in cfg["positions"]] + [c for c, v in state.items() if c in names and v.get("plan")]
    focus = [c for c in dict.fromkeys(focus) if is_mk(c) and c in names]
    terms = {c: t for c, t in cfg.get("news_terms", {}).items() if not c.startswith("_") and c in names}
    hits, digest = [], []  # (code, title, src, url)
    if market == "JP":
        # 1) mã đang giữ / có kế hoạch: tìm riêng từng mã, tối đa 3 tin
        for c in focus[:20]:
            k = 3
            for _, title, src in B.fetch_news(names[c], hours, news_fetch):
                if k and IMPACT.search(title) and not NOISE_JA.search(title) and not _seen(meta, title):
                    hits.append((c, title, src, None))
                    k -= 1
        # 2) cả watchlist Nhật: gom 6 tên / 1 câu tìm, gắn tin về đúng mã theo tên
        rest = [c for c in names if c.endswith(".T") and c not in focus]
        tm = {c: ja_terms(names[c]) for c in rest}
        per = {}
        for grp in _batches(rest, 6):
            q = " OR ".join(f'"{tm[c][-1]}"' for c in grp)
            for _, title, src in B.fetch_news(q, hours, news_fetch):
                c = next((c for c in grp if any(t in title for t in tm[c])), None)
                if not c or per.get(c, 0) >= 2 or not TRUSTED_JA_BIZ.search(src or "") or NOISE_JA.search(title):
                    continue
                if IMPACT.search(title) and not _seen(meta, title):
                    digest.append((c, title, src, None))
                    per[c] = per.get(c, 0) + 1
        # 3) công bố chính thức TDnet: 1 lần gọi cho cả watchlist (lỗi thì quay về cách cũ cho mã đang giữ)
        jp_codes = [c for c in names if c.endswith(".T")]
        td = tdnet_recent(jp_codes, None, tdnet_hours) if tdnet_fetch is None else None
        if td is None:
            td = tdnet([c for c in focus if c.endswith(".T")], tdnet_fetch, tdnet_hours)
        for c, title, url, _ in td:
            if not _seen(meta, title):
                (hits if c in focus else digest).append((c, "【適時開示】" + title, "TDnet", url))
    else:
        order = [c for c in focus if c in terms] + [c for c in terms if c not in focus and is_mk(c)]
        for c in order:
            k = 5 if c in focus else 2
            got = B.fetch_news(B.en_query(terms[c]), hours, news_fetch, lang="en", trusted_only=True)
            got = [g for g in got if _mentions(g[1], terms[c]) and EN_IMPACT.search(g[1])]
            got.sort(key=lambda g: (bool(EN_STRONG.search(g[1])), g[0]), reverse=True)  # tin nặng trước, rồi mới nhất
            for _, title, src in got:
                if k == 0:
                    break
                if _seen(meta, title):
                    continue
                (hits if c in focus else digest).append((c, title, src, None))
                k -= 1
    mac = []
    if macro:
        qs = [(q, "ja") for q in MACRO_Q] if market == "JP" else [(q, "en") for q in MACRO_Q_EN]
        for q, lang in qs:
            got = [g for g in B.fetch_news(q, min(hours, 6), news_fetch) if B.trusted_ja(g[2])] if lang == "ja" else \
                B.fetch_news(B.en_query(q), min(hours, 6), news_fetch, lang="en", trusted_only=True)
            for _, title, src in got:
                if (MACRO_HIT if lang == "ja" else MACRO_HIT_EN).search(title) and not _seen(meta, title):
                    mac.append((title, src))
                    break
            if len(mac) >= 6:
                break
    digest = digest[:15]
    vi = B.translate_mixed([h[1] for h in hits] + [d[1] for d in digest] + [m[0] for m in mac])
    short = lambda c: c.replace(".T", "")
    others = lambda c, title: [short(o) for o, t in terms.items() if o != c and _mentions(title, t)] if not c.endswith(".T") else []
    bu = "📣 Báo bù — " if catchup else ""
    info = lambda title, src: " · ".join(x for x in (B.when_text(title), B.sources_of(title, src)) if x)
    nsrc = lambda title, src: len([x for x in B.sources_of(title, src).split(", ") if x])
    min_lv = cfg.get("main_bot_min_level", LABEL_MIN)
    news, main = [], []  # news: bot tin tức nhận tất cả · main: bot radar chỉ nhận tin có nhãn 🚨
    for (c, title, src, url), v in zip(hits, vi):
        held = "📌 mã đang giữ" if c in cfg["positions"] else "🎯 mã đang có kế hoạch mua"
        lv = level(title, c in cfg["positions"], nsrc(title, src))
        rel = others(c, title)
        txt = ((f"{badge(lv)}\n" if lv >= LABEL_MIN else "") + f"{bu}📰 {short(c)} {names[c]} ({held})\n• {v}\n🕒 {info(title, src)}"
               + (f"\n🔗 Liên quan: {', '.join(rel)}" if rel else "") + (f"\n{url}" if url else ""))
        news.append((txt, lv >= 3))
        if lv >= max(min_lv, LABEL_MIN):
            main.append((txt, lv >= 3))
    vi = vi[len(hits):]
    rel = lambda c, t: (f" (+ {', '.join(others(c, t))})" if others(c, t) else "")
    items = [(level(t, False, nsrc(t, src)), f"{short(c)}{(' ' + names[c]) if c.endswith('.T') else ''}{rel(c, t)}: {v}", t, src) for (c, t, src, _), v in zip(digest, vi)]
    vi = vi[len(digest):]
    mitems = [(level(t, False, nsrc(t, src), macro=True), v, t, src) for v, (t, src) in zip(vi, mac)]
    for head, its in ((("🗞 TIN MÃ NHẬT TRONG DANH SÁCH THEO DÕI" if market == "JP" else "🗞 TIN MÃ MỸ TRONG DANH SÁCH THEO DÕI"), items), ("🌍 TIN VĨ MÔ ĐÁNG CHÚ Ý", mitems)):
        its = sorted(its, key=lambda x: -x[0])
        need = LABEL_MIN + (head.startswith("🌍"))
        fmt = lambda x: (f"🚨{x[0]} " if x[0] >= need else "") + f"• {x[1]}\n   🕒 {info(x[2], x[3])}"
        if its:
            news.append((f"{bu}{head}\n" + "\n".join(fmt(x) for x in its), False))
        top = [x for x in its if x[0] >= max(min_lv, need)]
        if top:
            main.append((f"{bu}{head}\n" + "\n".join(fmt(x) for x in top), False))
    return news, main


# ---------- 🌐 tin thế giới 24/7: kinh tế, chính trị, xung đột, dầu, vàng, cổ phiếu ----------
WORLD = [
    ("💵 Kinh tế", [["Federal Reserve", "Powell"], ["ECB", "Lagarde"], ["Bank of Japan", "Ueda"], ["China economy", "PBOC"],
                   ["inflation", "CPI"], ["jobs report", "unemployment"], ["GDP", "recession"]],
     ["日銀", "FRB", "米雇用統計", "中国経済"],
     r"rate|inflation|CPI|jobs|payroll|GDP|recession|growth|stimulus|yield|bond|currency|yen|dollar|利上げ|利下げ|物価|雇用|景気|金利"),
    ("🏛 Chính trị", [["tariff", "trade war"], ["sanctions"], ["election"], ["White House", "Trump"], ["Xi Jinping", "Beijing"]],
     ["関税", "制裁", "首相"],
     r"tariff|trade|sanction|election|vote|summit|talks|deal|\bban\b|policy|executive order|veto|impeach|関税|制裁|選挙|会談|合意|政権"),
    ("⚔️ Xung đột", [["Iran", "Israel"], ["Strait of Hormuz", "Red Sea", "Houthi"], ["Ukraine", "Russia"],
                    ["Taiwan", "South China Sea"], ["North Korea"]],
     ["イラン", "ホルムズ", "ウクライナ", "台湾", "北朝鮮"],
     r"attack|strike|missile|drone|war|troops|ceasefire|truce|invasion|blockade|navy|killed|escalat|攻撃|ミサイル|停戦|侵攻|軍|空爆"),
    ("🛢 Dầu", [["oil prices", "crude"], ["OPEC"], ["Brent", "WTI"], ["LNG", "natural gas"]],
     ["原油", "OPEC", "LNG"],
     r"oil|crude|OPEC|Brent|WTI|barrel|output|supply|inventor|LNG|gas|原油|減産|増産|在庫"),
    ("🥇 Vàng", [["gold prices", "gold"], ["silver"], ["central bank gold"]],
     ["金価格", "金相場"],
     r"gold|silver|bullion|precious|金価格|金相場|金先物"),
    ("📈 Cổ phiếu", [["Wall Street", "S&P 500", "Nasdaq"], ["Nikkei", "Tokyo stocks"], ["European stocks", "STOXX"],
                    ["China stocks", "Hang Seng"], ["shares surge", "shares plunge"]],
     ["日経平均", "東証", "NYダウ"],
     r"stock|share|index|S&P|Nasdaq|Dow|Nikkei|STOXX|Hang Seng|rally|slump|record|sell-?off|surge|plunge|株|日経|ダウ|上昇|下落"),
]


def world_alerts(cfg, state, news_fetch=None, hours=3, per_cat=3):
    """Quét tin thế giới theo 6 nhóm. Trả về (tin thường gộp 1 bản, tin 🚨5 gửi riêng có chuông)."""
    meta = state.setdefault("_meta", {})
    groups, urgent = [], []
    for head, en_qs, ja_qs, hit in WORLD:
        rx = re.compile(hit, re.I)
        got = []
        for q in en_qs:
            got += B.fetch_news(B.en_query(q), hours, news_fetch, lang="en", trusted_only=True)
        for q in ja_qs:
            got += [g for g in B.fetch_news(q, hours, news_fetch) if B.trusted_ja(g[2])]
        got.sort(key=lambda g: g[0], reverse=True)
        items = []
        for _, title, src in got:
            if len(items) >= per_cat:
                break
            if rx.search(title) and not NOISE_JA.search(title) and not _seen(meta, title):
                items.append((title, src))
        if items:
            groups.append((head, items))
    flat = [t for _, its in groups for t, _ in its]
    if not flat:
        return []
    vi = iter(B.translate_mixed(flat))
    info = lambda title, src: " · ".join(x for x in (B.when_text(title), B.sources_of(title, src)) if x)
    lines, msgs = ["🌐 TIN THẾ GIỚI"], []
    for head, its in groups:
        lines.append(f"\n{head}")
        for title, src in its:
            v = next(vi)
            lv = level(title, False, len([x for x in B.sources_of(title, src).split(", ") if x]), macro=True)
            tag = f"🚨{lv} " if lv >= 4 else ""
            lines.append(f"{tag}• {v}\n   🕒 {info(title, src)}")
            if lv >= 5:
                msgs.append((f"{badge(lv)}\n🌐 {head}\n• {v}\n🕒 {info(title, src)}", True))
    msgs.insert(0, ("\n".join(lines), False))
    return msgs
