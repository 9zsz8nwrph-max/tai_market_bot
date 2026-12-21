// Cloudflare Worker: nhận lệnh Telegram cho bot radar → bấm chạy GitHub Actions (analyze-on-demand).
// (v1.1 — triển khai tự động từ GitHub qua Workers Builds)
// Biến bí mật cần đặt trong Worker (Settings → Variables and Secrets):
//   TG_TOKEN        token bot radar (@tai_market_bot)
//   GH_TOKEN        GitHub fine-grained token, chỉ repo tai_market_bot, quyền Contents: Read and write
//   CHAT_ID         chat ID Telegram của anh (để trống lúc đầu: bot sẽ tự báo ID khi anh nhắn)
//   WEBHOOK_SECRET  chuỗi bí mật bất kỳ (chống người lạ gọi vào Worker)
//   NEWS_TG_TOKEN   (tuỳ chọn) token bot tin tức (@Tai_news_radar_bot): gõ nhầm /a bên đó vẫn được chuyển sang bot radar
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
           NEWS_TG_TOKEN: t(env.NEWS_TG_TOKEN) };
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
      if (!msg || !msg.text || String(msg.chat.id) !== String(env.CHAT_ID)) return new Response("ok");
      const text = msg.text.trim();
      if (IS_A.test(text)) {
        const st = await dispatchAnalyze(env, text, String(msg.chat.id));
        await tg(env, "sendMessage", { chat_id: msg.chat.id, text: st === 204
          ? "↪️ Lệnh /a chạy ở tai Market Bot. Mình đã chuyển sang đó, kết quả sẽ gửi bên tai Market Bot sau khoảng 1 phút."
          : `⚠️ Lệnh /a chạy ở tai Market Bot, nhưng chưa chuyển được (GitHub mã ${st}). Bạn gõ lại bên tai Market Bot nhé.` },
          env.NEWS_TG_TOKEN);
      } else if (text.startsWith("/")) {
        await tg(env, "sendMessage", { chat_id: msg.chat.id,
          text: "Bot này chỉ gửi tin tức. Lệnh phân tích (/a 1605, /a NVDA…) dùng ở tai Market Bot." }, env.NEWS_TG_TOKEN);
      }
      return new Response("ok");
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
