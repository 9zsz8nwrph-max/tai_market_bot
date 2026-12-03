// Cloudflare Worker: nhận lệnh Telegram cho bot radar → bấm chạy GitHub Actions (analyze-on-demand).
// (v1.0 — triển khai tự động từ GitHub qua Workers Builds)
// Biến bí mật cần đặt trong Worker (Settings → Variables and Secrets):
//   TG_TOKEN        token bot radar (@tai_market_bot)
//   GH_TOKEN        GitHub fine-grained token, chỉ repo tai_market_bot, quyền Contents: Read and write
//   CHAT_ID         chat ID Telegram của anh (để trống lúc đầu: bot sẽ tự báo ID khi anh nhắn)
//   WEBHOOK_SECRET  chuỗi bí mật bất kỳ (chống người lạ gọi vào Worker)
// Sau khi deploy: mở  https://<tên-worker>.<tài-khoản>.workers.dev/setup?key=<WEBHOOK_SECRET>  1 lần.

const REPO = "9zsz8nwrph-max/tai_market_bot";

async function tg(env, method, body) {
  return fetch(`https://api.telegram.org/bot${env.TG_TOKEN}/${method}`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify(body),
  });
}

// Bỏ dấu cách / xuống dòng thừa khi dán giá trị trên điện thoại
function clean(env) {
  const t = (v) => (v || "").toString().trim();
  return { TG_TOKEN: t(env.TG_TOKEN), GH_TOKEN: t(env.GH_TOKEN), CHAT_ID: t(env.CHAT_ID), WEBHOOK_SECRET: t(env.WEBHOOK_SECRET) };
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

    if (/^\/(a|analyze)(@\w+)?(\s|$)/i.test(text)) {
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
      const ok = r.status === 204;
      await tg(env, "sendMessage", {
        chat_id: chat,
        text: ok ? `⏳ Đang phân tích: ${text.replace(/^\/\w+(@\w+)?\s*/, "")} (khoảng 1 phút)…`
                 : `⚠️ Không gọi được GitHub (mã ${r.status}). Kiểm tra GH_TOKEN.`,
      });
    } else if (/^\/(start|help)/i.test(text)) {
      await tg(env, "sendMessage", {
        chat_id: chat,
        text: "Lệnh:\n/a 1605 → phân tích + so với mã cùng ngành\n/a 1605 1662 5020 → so sánh các mã\n/a NVDA · /a INPEX · /a トヨタ",
      });
    }
    return new Response("ok");
  },
};
