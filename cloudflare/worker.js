// Cloudflare Worker: nhận lệnh Telegram cho bot radar → bấm chạy GitHub Actions (analyze-on-demand).
// (v1.1 — triển khai tự động từ GitHub qua Workers Builds)
// Biến bí mật cần đặt trong Worker (Settings → Variables and Secrets):
//   TG_TOKEN        token bot radar (@tai_market_bot)
//   GH_TOKEN        GitHub fine-grained token, chỉ repo tai_market_bot, quyền Contents: Read and write
//   CHAT_ID         chat ID Telegram của anh (để trống lúc đầu: bot sẽ tự báo ID khi anh nhắn)
//   WEBHOOK_SECRET  chuỗi bí mật bất kỳ (chống người lạ gọi vào Worker)
//   NEWS_TG_TOKEN   (tuỳ chọn) token bot tin tức (@Tai_news_radar_bot): gõ nhầm /a bên đó vẫn được chuyển sang bot radar
// KV "SUBS" (wrangler.toml): bạn bè dùng bot tin tức. Họ nhắn /start → anh duyệt bằng /approve <id> → họ tự /add /remove mã.
//   GitHub Actions (report.yml) đọc danh sách qua GET /subs (header x-key = WEBHOOK_SECRET).
// Sau khi deploy: mở  https://<tên-worker>.<tài-khoản>.workers.dev/setup?key=<WEBHOOK_SECRET>  1 lần.
// Bot tin tức: thêm NEWS_TG_TOKEN rồi mở  .../setup-news?key=<WEBHOOK_SECRET>  1 lần.
// Canh gác (cron trong wrangler.toml): radar không chạy thành công > 3 giờ trong ngày thường → báo 1 dòng.

const REPO = "9zsz8nwrph-max/tai_market_bot";

async function tg(env, method, body, token) {
  return fetch(`https://api.telegram.org/bot${token || env.TG_TOKEN}/${method}`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify(body),
  });
}

// Bỏ dấu cách / xuống dòng thừa khi dán giá trị trên điện thoại
function clean(env) {
  const t = (v) => (v || "").toString().trim();
  return { TG_TOKEN: t(env.TG_TOKEN), GH_TOKEN: t(env.GH_TOKEN), CHAT_ID: t(env.CHAT_ID), WEBHOOK_SECRET: t(env.WEBHOOK_SECRET),
           NEWS_TG_TOKEN: t(env.NEWS_TG_TOKEN), SUBS: env.SUBS };
}

// ---------- Bạn bè dùng bot tin tức (tiếng Nhật) ----------
const MAX_TICKERS = 20;
const JA_HELP = "📰 ニュースBotの使い方\n" +
  "/add 7203 → 銘柄を追加（複数可: /add 7203 6758 NVDA）\n" +
  "/add 7203 トヨタ → 名前付きで追加（ニュース検索に使います）\n" +
  "/remove 7203 → 削除\n/list → 登録銘柄の一覧\n/stop → 配信停止\n" +
  "配信は毎日 朝・昼・夜の3回です（参考情報であり投資助言ではありません）。";

// 7203 / 7203.T / 285A → 東証コード; NVDA, BRK-B → 米国株
function normTicker(tok) {
  const t = tok.toUpperCase().replace(/[．。]/g, ".");
  if (/^\d{3}[0-9A-Z](\.T)?$/.test(t)) return t.endsWith(".T") ? t : t + ".T";
  if (/^[A-Z][A-Z0-9\-]{0,7}$/.test(t)) return t;
  return null;
}

// "/add 7203 トヨタ 6758 NVDA" → [{c:"7203.T", n:"トヨタ"}, {c:"6758.T"}, {c:"NVDA"}]
function parseTickers(args) {
  const out = [];
  for (const tok of args) {
    const c = normTicker(tok);
    if (c) out.push({ c });
    else if (out.length && !out[out.length - 1].n) out[out.length - 1].n = tok.slice(0, 30);
  }
  return out;
}

async function getUser(env, chat) {
  const v = await env.SUBS.get("u:" + chat);
  return v ? JSON.parse(v) : null;
}
const putUser = (env, chat, u) => env.SUBS.put("u:" + chat, JSON.stringify(u));

async function listUsers(env) {
  const out = [];
  let cursor;
  do {
    const r = await env.SUBS.list({ prefix: "u:", cursor });
    for (const k of r.keys) {
      const v = await env.SUBS.get(k.name);
      if (v) out.push({ chat: k.name.slice(2), ...JSON.parse(v) });
    }
    cursor = r.list_complete ? null : r.cursor;
  } while (cursor);
  return out;
}

// Lệnh của anh (chủ bot) trong bot tin tức
async function ownerCmd(env, text) {
  const [cmd, arg] = text.split(/\s+/);
  if (/^\/users/i.test(cmd)) {
    const us = await listUsers(env);
    if (!us.length) return "Chưa có ai đăng ký.";
    return us.map((u) => `${u.status === "active" ? "✅" : "⏳"} ${u.name} (${u.chat}): ` +
      (u.tickers.map((t) => t.c.replace(".T", "")).join(", ") || "chưa có mã")).join("\n");
  }
  if (!arg) return `Cần ID: ${cmd} 123456789`;
  const u = await getUser(env, arg);
  if (!u) return `Không thấy người dùng ${arg}.`;
  if (/^\/approve/i.test(cmd)) {
    u.status = "active";
    await putUser(env, arg, u);
    await tg(env, "sendMessage", { chat_id: arg, text: "✅ 登録が承認されました！\n\n" + JA_HELP }, env.NEWS_TG_TOKEN);
    return `Đã duyệt ${u.name} (${arg}).`;
  }
  if (/^\/kick/i.test(cmd)) {
    await env.SUBS.delete("u:" + arg);
    return `Đã xoá ${u.name} (${arg}).`;
  }
  return null;
}

// Tin nhắn từ người khác (bạn bè) gửi bot tin tức
async function friendMsg(env, msg) {
  const chat = String(msg.chat.id);
  const reply = (text) => tg(env, "sendMessage", { chat_id: chat, text }, env.NEWS_TG_TOKEN);
  const [cmd, ...args] = msg.text.trim().split(/\s+/);
  let u = await getUser(env, chat);

  if (!u) {
    if (!/^\/start/i.test(cmd)) return;
    const name = [msg.from?.first_name, msg.from?.last_name].filter(Boolean).join(" ") || msg.from?.username || "?";
    await putUser(env, chat, { name: name.slice(0, 40), status: "pending", tickers: [], since: Date.now() });
    await reply("登録リクエストを送りました。承認されるまで少しお待ちください。");
    await tg(env, "sendMessage", { chat_id: env.CHAT_ID,
      text: `👋 ${name}${msg.from?.username ? " (@" + msg.from.username + ")" : ""} muốn dùng bot tin tức.\nDuyệt: /approve ${chat}\nTừ chối: /kick ${chat}` },
      env.NEWS_TG_TOKEN);
    return;
  }
  if (u.status !== "active") return reply("承認待ちです。もう少しお待ちください。");

  if (/^\/(start|help)/i.test(cmd)) return reply(JA_HELP);
  if (/^\/list/i.test(cmd)) {
    return reply(u.tickers.length
      ? "📋 登録銘柄（" + u.tickers.length + "/" + MAX_TICKERS + "）\n" + u.tickers.map((t) => `・${t.c.replace(".T", "")}${t.n ? " " + t.n : ""}`).join("\n")
      : "まだ銘柄がありません。/add 7203 のように追加してください。");
  }
  if (/^\/add/i.test(cmd)) {
    const add = parseTickers(args);
    if (!add.length) return reply("銘柄コードが読めませんでした。例: /add 7203 6758 NVDA");
    for (const t of add) {
      const i = u.tickers.findIndex((x) => x.c === t.c);
      if (i >= 0) { if (t.n) u.tickers[i].n = t.n; }
      else if (u.tickers.length < MAX_TICKERS) u.tickers.push(t);
    }
    await putUser(env, chat, u);
    return reply(`追加しました（${u.tickers.length}/${MAX_TICKERS}）: ` + add.map((t) => t.c.replace(".T", "")).join(", "));
  }
  if (/^\/(remove|del)/i.test(cmd)) {
    const rm = parseTickers(args).map((t) => t.c);
    u.tickers = u.tickers.filter((t) => !rm.includes(t.c));
    await putUser(env, chat, u);
    return reply("削除しました。/list で確認できます。");
  }
  if (/^\/stop/i.test(cmd)) {
    await env.SUBS.delete("u:" + chat);
    return reply("配信を停止しました。再開するときは /start を送ってください。");
  }
  return reply(JA_HELP);
}

const IS_A = /^\/(a|analyze)(@\w+)?(\s|$)/i;

// Bấm chạy GitHub Actions analyze-on-demand → kết quả về bot radar
async function dispatchAnalyze(env, text, chat) {
  const r = await fetch(`https://api.github.com/repos/${REPO}/dispatches`, {
    method: "POST",
    headers: {
      authorization: `Bearer ${env.GH_TOKEN}`,
      accept: "application/vnd.github+json",
      "user-agent": "tai-radar-worker",
      "content-type": "application/json",
    },
    body: JSON.stringify({ event_type: "analyze", client_payload: { text, chat_id: chat } }),
  });
  return r.status;
}

// Canh gác: lần chạy thành công gần nhất của radar.yml. Repo công khai → đọc được cả khi token không có quyền Actions.
async function lastRadarRun(env) {
  const url = `https://api.github.com/repos/${REPO}/actions/workflows/radar.yml/runs?status=success&per_page=1`;
  const h = { accept: "application/vnd.github+json", "user-agent": "tai-radar-worker" };
  let r = await fetch(url, { headers: { ...h, authorization: `Bearer ${env.GH_TOKEN}` } });
  if (!r.ok) r = await fetch(url, { headers: h });
  if (!r.ok) return { err: r.status };
  const j = await r.json();
  const run = (j.workflow_runs || [])[0];
  return run ? { at: new Date(run.updated_at || run.created_at) } : { err: "no-run" };
}

async function watchdog(env, now = new Date()) {
  const jst = new Date(now.getTime() + 9 * 3600e3);
  const wd = jst.getUTCDay(), hr = jst.getUTCHours();
  if (wd === 0 || wd === 6 || hr < 10 || hr > 23) return "ngoài giờ canh";
  const last = await lastRadarRun(env);
  if (last.err) return `không đọc được GitHub (${last.err})`;
  const hours = (now - last.at) / 3600e3;
  // chỉ báo đúng 1 lần mỗi đợt im lặng: lúc vừa vượt 3 giờ (cron chạy mỗi giờ)
  if (hours >= 3 && hours < 4) {
    const t = new Date(last.at.getTime() + 9 * 3600e3);
    const hhmm = `${String(t.getUTCHours()).padStart(2, "0")}:${String(t.getUTCMinutes()).padStart(2, "0")}`;
    await tg(env, "sendMessage", { chat_id: env.CHAT_ID,
      text: `⚠️ Bot radar im lặng hơn 3 giờ (lần chạy được gần nhất ${hhmm} JST). Có thể GitHub Actions đang trễ hoặc lỗi.` });
    return "đã báo";
  }
  return hours >= 4 ? `im ${hours.toFixed(1)} giờ (đã báo lúc vượt 3 giờ)` : `ổn (${hours.toFixed(1)} giờ)`;
}

export default {
  async fetch(req, rawEnv) {
    const env = clean(rawEnv);
    const url = new URL(req.url);

    // 1 lần: đăng ký webhook cho bot radar
    if (url.pathname === "/setup") {
      const key = (url.searchParams.get("key") || "").trim();
      if (!env.WEBHOOK_SECRET) return new Response("Chưa có WEBHOOK_SECRET trong Worker", { status: 403 });
      if (key !== env.WEBHOOK_SECRET)
        return new Response(`sai key (Worker đang lưu ${env.WEBHOOK_SECRET.length} ký tự, bắt đầu "${env.WEBHOOK_SECRET.slice(0, 3)}")`, {
          status: 403, headers: { "content-type": "text/plain; charset=utf-8" } });
      const r = await tg(env, "setWebhook", {
        url: `${url.origin}/hook`,
        secret_token: env.WEBHOOK_SECRET,
        allowed_updates: ["message"],
      });
      return new Response("Kết quả: " + (await r.text()), { headers: { "content-type": "text/plain; charset=utf-8" } });
    }

    // 1 lần: webhook cho bot tin tức (để gõ nhầm /a bên đó vẫn chạy được)
    if (url.pathname === "/setup-news") {
      const key = (url.searchParams.get("key") || "").trim();
      if (!env.WEBHOOK_SECRET || key !== env.WEBHOOK_SECRET) return new Response("sai key", { status: 403 });
      if (!env.NEWS_TG_TOKEN) return new Response("Chưa có NEWS_TG_TOKEN trong Worker", { status: 400,
        headers: { "content-type": "text/plain; charset=utf-8" } });
      const r = await tg(env, "setWebhook", { url: `${url.origin}/hook-news`, secret_token: env.WEBHOOK_SECRET,
        allowed_updates: ["message"] }, env.NEWS_TG_TOKEN);
      return new Response("Kết quả: " + (await r.text()), { headers: { "content-type": "text/plain; charset=utf-8" } });
    }

    if (url.pathname === "/hook-news" && req.method === "POST") {
      if (req.headers.get("X-Telegram-Bot-Api-Secret-Token") !== env.WEBHOOK_SECRET) return new Response("no", { status: 403 });
      const up = await req.json().catch(() => ({}));
      const msg = up.message;
      if (!msg || !msg.text) return new Response("ok");
      if (String(msg.chat.id) !== String(env.CHAT_ID)) {  // bạn bè: chỉ chat riêng, chỉ khi đã có KV
        if (env.SUBS && msg.chat.type === "private") await friendMsg(env, msg);
        return new Response("ok");
      }
      const text = msg.text.trim();
      const oc = env.SUBS && /^\/(approve|kick|users)\b/i.test(text) ? await ownerCmd(env, text) : null;
      if (oc) {
        await tg(env, "sendMessage", { chat_id: msg.chat.id, text: oc }, env.NEWS_TG_TOKEN);
      } else if (IS_A.test(text)) {
        const st = await dispatchAnalyze(env, text, String(msg.chat.id));
        await tg(env, "sendMessage", { chat_id: msg.chat.id, text: st === 204
          ? "↪️ Lệnh /a chạy ở tai Market Bot. Mình đã chuyển sang đó, kết quả sẽ gửi bên tai Market Bot sau khoảng 1 phút."
          : `⚠️ Lệnh /a chạy ở tai Market Bot, nhưng chưa chuyển được (GitHub mã ${st}). Bạn gõ lại bên tai Market Bot nhé.` },
          env.NEWS_TG_TOKEN);
      } else if (text.startsWith("/")) {
        await tg(env, "sendMessage", { chat_id: msg.chat.id,
          text: "Bot này chỉ gửi tin tức. Lệnh phân tích (/a 1605, /a NVDA…) dùng ở tai Market Bot.\n" +
            "Quản lý bạn bè: /users · /approve <id> · /kick <id>" }, env.NEWS_TG_TOKEN);
      }
      return new Response("ok");
    }

    // GitHub Actions đọc danh sách bạn bè đã duyệt (chỉ mã theo dõi, không có gì khác)
    if (url.pathname === "/subs") {
      if (!env.WEBHOOK_SECRET || req.headers.get("x-key") !== env.WEBHOOK_SECRET) return new Response("no", { status: 403 });
      if (!env.SUBS) return Response.json({ users: [] });
      const us = (await listUsers(env)).filter((u) => u.status === "active" && u.tickers.length);
      return Response.json({ users: us.map((u) => ({ chat: u.chat, tickers: u.tickers })) });
    }

    if (url.pathname === "/watchdog") {  // kiểm tra tay: .../watchdog?key=<WEBHOOK_SECRET>
      if ((url.searchParams.get("key") || "").trim() !== env.WEBHOOK_SECRET) return new Response("sai key", { status: 403 });
      return new Response("Canh gác: " + (await watchdog(env)), { headers: { "content-type": "text/plain; charset=utf-8" } });
    }

    if (url.pathname !== "/hook" || req.method !== "POST") return new Response("ok");
    if (req.headers.get("X-Telegram-Bot-Api-Secret-Token") !== env.WEBHOOK_SECRET) return new Response("no", { status: 403 });

    const up = await req.json().catch(() => ({}));
    const msg = up.message;
    if (!msg || !msg.text) return new Response("ok");
    const chat = String(msg.chat.id);
    const text = msg.text.trim();

    if (!env.CHAT_ID) {
      await tg(env, "sendMessage", { chat_id: chat, text: `Chat ID của anh: ${chat}\nHãy đặt CHAT_ID = ${chat} trong Worker.` });
      return new Response("ok");
    }
    if (chat !== String(env.CHAT_ID)) return new Response("ok"); // người lạ: im lặng

    if (IS_A.test(text)) {
      const status = await dispatchAnalyze(env, text, chat);
      const ok = status === 204;
      await tg(env, "sendMessage", {
        chat_id: chat,
        text: ok ? `⏳ Đang phân tích: ${text.replace(/^\/\w+(@\w+)?\s*/, "")} (khoảng 1 phút)…`
                 : `⚠️ Không gọi được GitHub (mã ${status}). Kiểm tra GH_TOKEN.`,
      });
    } else if (/^\/(start|help)/i.test(text)) {
      await tg(env, "sendMessage", {
        chat_id: chat,
        text: "Lệnh:\n/a 1605 → phân tích + so với mã cùng ngành\n/a 1605 1662 5020 → so sánh các mã\n/a NVDA · /a INPEX · /a トヨタ",
      });
    }
    return new Response("ok");
  },

  async scheduled(event, rawEnv, ctx) {
    const env = clean(rawEnv);
    ctx.waitUntil(watchdog(env).then((r) => console.log("canh gác:", r)));
  },
};
