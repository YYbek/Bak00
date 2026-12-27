"""
IVASMS OTP → Telegram
أي كود يوصل للحساب ينرسل للكروب
تفعيل: /otp داخل الكروب (البوت مشرف)
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
import sys

import httpx
import aiosqlite
from aiohttp import web
from telegram import Update
from telegram.ext import Application, CommandHandler, ContextTypes

API_KEY = os.getenv("IVASMS_API_KEY", "sk_live_uuhU1k7wYqQe2lLIzkETvo1hAi2SwB6Oe1oLzM7M")
API_URL = "https://www.ivasms.com/api/v1"
BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "8801775480:AAHLUBkxcEXSarYknH5srRTg4WKXH3L8R4I")
POLL_SEC = int(os.getenv("POLL_SEC", "5"))
PORT = int(os.getenv("PORT", "8080"))
DB_PATH = os.getenv("DB_PATH", "data.db")

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s",
    stream=sys.stdout,
)
log = logging.getLogger("otp")


async def db_init():
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("CREATE TABLE IF NOT EXISTS cfg (k TEXT PRIMARY KEY, v TEXT)")
        await db.execute("CREATE TABLE IF NOT EXISTS seen (id TEXT PRIMARY KEY)")
        await db.commit()
    log.info("DB ready")


async def get_chat():
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute("SELECT v FROM cfg WHERE k='chat'") as c:
            row = await c.fetchone()
            return row[0] if row else None


async def set_chat(cid: str):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("INSERT OR REPLACE INTO cfg(k,v) VALUES('chat',?)", (str(cid),))
        await db.commit()
    log.info("Chat saved: %s", cid)


async def is_seen(mid: str) -> bool:
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute("SELECT 1 FROM seen WHERE id=?", (mid,)) as c:
            return await c.fetchone() is not None


async def mark_seen(mid: str):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("INSERT OR IGNORE INTO seen(id) VALUES(?)", (mid,))
        await db.commit()


async def fetch_messages(limit: int = 30) -> list:
    headers = {"Authorization": f"Bearer {API_KEY}", "Accept": "application/json"}
    try:
        async with httpx.AsyncClient(timeout=25) as client:
            r = await client.get(
                f"{API_URL}/messages",
                headers=headers,
                params={"per_page": limit},
            )
            if r.status_code != 200:
                log.error("API %s: %s", r.status_code, r.text[:200])
                return []
            return (r.json()).get("data") or []
    except Exception as e:
        log.error("API error: %s", e)
        return []


def extract_otp(text: str):
    if not text:
        return None
    m = re.search(
        r"(?:code|otp|verification|رمز|كود|votre code)[^\d]{0,30}(\d{4,8})",
        text,
        re.I,
    )
    if m:
        return m.group(1)
    m = re.search(r"\b(\d{4,8})\b", text)
    return m.group(1) if m else None


def format_msg(m: dict) -> str:
    number = m.get("number", "?")
    source = m.get("source", "?")
    text = m.get("message", "")
    code = extract_otp(text)
    lines = [
        "━━━━━━━━━━━━━━",
        f"📱 <b>رقم:</b> <code>{number}</code>",
        f"🏷 <b>من:</b> {source}",
    ]
    if code:
        lines.append(f"🔑 <b>الكود:</b> <code>{code}</code>")
    lines.append(f"💬 <code>{text}</code>")
    lines.append(f"🕐 {m.get('received_at', '')}")
    lines.append("━━━━━━━━━━━━━━")
    return "\n".join(lines)


def msg_id(m: dict) -> str:
    return f"{m.get('number')}_{m.get('received_at')}_{str(m.get('message', ''))[:30]}"


async def cmd_otp(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat = update.effective_chat
    if not chat:
        return
    await set_chat(str(chat.id))
    await update.message.reply_text(
        f"✅ <b>تم تفعيل الكروب</b>\n"
        f"Chat ID: <code>{chat.id}</code>\n\n"
        f"أي OTP يوصل لـ IVASMS راح ينرسل هنا.",
        parse_mode="HTML",
    )
    msgs = await fetch_messages(5)
    if not msgs:
        await update.message.reply_text("ماكو رسائل حالياً. أول كود يوصل يظهر هنا.")
        return
    await update.message.reply_text(f"📬 آخر {len(msgs)} رسالة:")
    for m in msgs:
        await mark_seen(msg_id(m))
        try:
            await update.message.reply_text(format_msg(m), parse_mode="HTML")
        except Exception as e:
            log.error("reply: %s", e)
        await asyncio.sleep(0.35)


async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    cid = await get_chat()
    status = f"✅ مفعّل" if cid else "❌ مو مفعّل — أرسل /otp بالكروب"
    await update.message.reply_text(
        "🚀 <b>IVASMS OTP Bot</b>\n\n"
        "1. ارفع البوت مشرف بالكروب\n"
        "2. أرسل <code>/otp</code> داخل الكروب\n\n"
        f"الحالة: {status}",
        parse_mode="HTML",
    )


async def cmd_test(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msgs = await fetch_messages(3)
    if not msgs:
        await update.message.reply_text("ماكو رسائل على الحساب.")
        return
    for m in msgs:
        await update.message.reply_text(format_msg(m), parse_mode="HTML")
        await asyncio.sleep(0.3)


async def poll_loop(app: Application):
    log.info("Poller ON every %ss", POLL_SEC)
    while True:
        try:
            chat_id = await get_chat()
            if not chat_id:
                await asyncio.sleep(POLL_SEC)
                continue
            messages = await fetch_messages(40)
            for m in reversed(messages):
                mid = msg_id(m)
                if await is_seen(mid):
                    continue
                await mark_seen(mid)
                try:
                    await app.bot.send_message(
                        chat_id=chat_id,
                        text=format_msg(m),
                        parse_mode="HTML",
                    )
                    log.info("SENT %s | %s", m.get("number"), m.get("source"))
                except Exception as e:
                    log.error("send fail: %s", e)
                await asyncio.sleep(0.25)
        except asyncio.CancelledError:
            break
        except Exception as e:
            log.error("poll error: %s", e)
        await asyncio.sleep(POLL_SEC)


async def handle_root(request):
    cid = await get_chat()
    return web.json_response({"status": "ok", "chat_id": cid, "activated": bool(cid)})


async def handle_health(request):
    return web.json_response({"status": "healthy"})


async def main():
    await db_init()

    application = (
        Application.builder()
        .token(BOT_TOKEN)
        .connect_timeout(30)
        .read_timeout(30)
        .write_timeout(30)
        .build()
    )
    application.add_handler(CommandHandler("start", cmd_start))
    application.add_handler(CommandHandler("otp", cmd_otp))
    application.add_handler(CommandHandler("test", cmd_test))

    aio = web.Application()
    aio.router.add_get("/", handle_root)
    aio.router.add_get("/health", handle_health)
    runner = web.AppRunner(aio)
    await runner.setup()
    site = web.TCPSite(runner, "0.0.0.0", PORT)
    await site.start()
    log.info("HTTP on 0.0.0.0:%s", PORT)

    await application.initialize()
    await application.start()
    await application.updater.start_polling(drop_pending_updates=True)
    log.info("Telegram polling started")

    poll_task = asyncio.create_task(poll_loop(application))
    log.info("=== READY === send /otp in group")

    try:
        while True:
            await asyncio.sleep(3600)
    except asyncio.CancelledError:
        pass
    finally:
        poll_task.cancel()
        try:
            await poll_task
        except asyncio.CancelledError:
            pass
        await application.updater.stop()
        await application.stop()
        await application.shutdown()
        await runner.cleanup()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        log.info("bye")
