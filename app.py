import asyncio
import hashlib
import hmac
import html
import json
import os
import time
from pathlib import Path
from typing import Optional
from urllib.parse import parse_qsl, urlsplit

import aiohttp
from aiohttp import web
from pymongo import MongoClient

BASE_DIR = Path(__file__).resolve().parent
BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
WEBAPP_URL = (
    os.getenv("WEBAPP_URL", "").strip()
    or "https://website12-18821bf95883.herokuapp.com"
)
MONGO_URI = os.getenv("MONGO_URI", "").strip()
OWNER_RAW = os.getenv("OWNER_ID", "").strip()
OWNER_ID = int(OWNER_RAW) if OWNER_RAW.isdigit() else 0
PORT = int(os.getenv("PORT", "8080"))

RAW_ORIGIN = os.getenv("FRONTEND_ORIGIN", "https://sksahnawaj11-art.github.io").strip()
_parsed_origin = urlsplit(RAW_ORIGIN)
if _parsed_origin.scheme and _parsed_origin.netloc:
    ALLOWED_ORIGIN = f"{_parsed_origin.scheme}://{_parsed_origin.netloc}"
else:
    ALLOWED_ORIGIN = "https://sksahnawaj11-art.github.io"

if not BOT_TOKEN:
    raise RuntimeError("Set BOT_TOKEN in Heroku Config Vars.")

API_BASE = f"https://api.telegram.org/bot{BOT_TOKEN}"


def verify_init_data(init_data: str, bot_token: str, max_age: int = 3600) -> Optional[dict]:
    if not init_data or not bot_token:
        return None

    parsed = dict(parse_qsl(init_data, keep_blank_values=True))
    received_hash = parsed.pop("hash", None)
    if not received_hash:
        return None

    data_check_string = "\n".join(
        f"{k}={v}" for k, v in sorted(parsed.items(), key=lambda x: x[0])
    )
    secret_key = hmac.new(b"WebAppData", bot_token.encode("utf-8"), hashlib.sha256).digest()
    calculated_hash = hmac.new(
        secret_key, data_check_string.encode("utf-8"), hashlib.sha256
    ).hexdigest()

    if not hmac.compare_digest(calculated_hash, received_hash):
        return None

    try:
        auth_date = int(parsed.get("auth_date", "0"))
    except ValueError:
        return None

    now = int(time.time())
    if now - auth_date > max_age or auth_date > now + 60:
        return None

    user_raw = parsed.get("user")
    if not user_raw:
        return None

    try:
        user = json.loads(user_raw)
    except json.JSONDecodeError:
        return None

    if "id" not in user:
        return None

    return user


def save_user_sync(col, mem_set, user):
    uid = int(user["id"])
    if col is not None:
        col.update_one(
            {"user_id": uid},
            {
                "$set": {
                    "user_id": uid,
                    "first_name": user.get("first_name", ""),
                    "username": user.get("username", ""),
                    "verified_at": int(time.time()),
                }
            },
            upsert=True,
        )
    else:
        mem_set.add(uid)


def count_users_sync(col, mem_set):
    if col is not None:
        return col.count_documents({})
    return len(mem_set)


async def send_message(session, chat_id, text, reply_markup=None):
    payload = {"chat_id": chat_id, "text": text, "parse_mode": "HTML"}
    if reply_markup:
        payload["reply_markup"] = reply_markup
    try:
        async with session.post(f"{API_BASE}/sendMessage", json=payload) as resp:
            if resp.status != 200:
                body = await resp.text()
                print(f"sendMessage failed ({resp.status}): {body[:200]}")
    except Exception as e:
        print(f"sendMessage error: {e}")


async def set_menu_button(session):
    if not WEBAPP_URL.startswith("https://"):
        return
    payload = {
        "menu_button": {
            "type": "web_app",
            "text": "✅ I'M NOT A ROBOT ✅",
            "web_app": {"url": WEBAPP_URL},
        }
    }
    try:
        async with session.post(f"{API_BASE}/setChatMenuButton", json=payload) as resp:
            if resp.status != 200:
                body = await resp.text()
                print(f"setChatMenuButton failed ({resp.status}): {body[:200]}")
    except Exception as e:
        print(f"setChatMenuButton error: {e}")


async def handle_update(app, update):
    msg = update.get("message")
    if not msg:
        return
    chat_id = msg.get("chat", {}).get("id")
    from_user = msg.get("from", {})
    uid = from_user.get("id")
    text = (msg.get("text") or "").strip()
    if not chat_id or not text:
        return

    cmd = text.split()[0].split("@")[0].lower()
    if cmd == "/start":
        name = html.escape(from_user.get("first_name") or "User")
        if not WEBAPP_URL.startswith("https://"):
            await send_message(
                app["http"],
                chat_id,
                f"Hello <b>{name}</b>\n\nWEBAPP_URL mein valid https:// link daalo.",
            )
            return

        await send_message(app["http"], chat_id, "👋")
        await asyncio.sleep(0.25)

        welcome_text = (
            f"Hello <b>{name}</b> 👋\n"
            "       <b>To gain access τo τhe files compleτely\n"
            "free of charge, do τhe following 💦:</b>\n\n"
            "<blockquote><b>👇 Coηƒirm τhaτ you are ηoτ a roboτ.</b></blockquote>"
        )
        await send_message(app["http"], chat_id, welcome_text)
        await asyncio.sleep(0.25)

        await send_message(app["http"], chat_id, "👇")
    elif cmd == "/stats" and OWNER_ID and uid == OWNER_ID:
        total = await asyncio.to_thread(
            count_users_sync, app["col"], app["verified_mem"]
        )
        await send_message(app["http"], chat_id, f"Total verified users: <b>{total}</b>")


async def poll_updates(app):
    session = app["http"]
    try:
        async with session.get(f"{API_BASE}/deleteWebhook"):
            pass
    except Exception as e:
        print(f"deleteWebhook warning: {e}")

    offset = 0
    timeout = aiohttp.ClientTimeout(total=35)
    while True:
        try:
            async with session.get(
                f"{API_BASE}/getUpdates",
                params={"offset": offset, "timeout": 25},
                timeout=timeout,
            ) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    for upd in data.get("result", []):
                        offset = upd["update_id"] + 1
                        await handle_update(app, upd)
                else:
                    body = await resp.text()
                    print(f"getUpdates ({resp.status}): {body[:150]}")
                    await asyncio.sleep(3)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            print(f"poll error: {e}")
            await asyncio.sleep(3)


@web.middleware
async def cors_middleware(request, handler):
    headers = {
        "Access-Control-Allow-Origin": ALLOWED_ORIGIN,
        "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
        "Access-Control-Allow-Headers": "Content-Type",
    }
    if request.method == "OPTIONS":
        return web.Response(status=204, headers=headers)
    try:
        resp = await handler(request)
    except web.HTTPException as ex:
        ex.headers.update(headers)
        raise
    resp.headers.update(headers)
    return resp


async def handle_index(request):
    return web.FileResponse(BASE_DIR / "index.html")


async def handle_health(request):
    return web.json_response({"ok": True})


async def handle_verify(request):
    try:
        body = await request.json()
    except Exception:
        return web.json_response({"ok": False, "error": "Invalid JSON"}, status=400)

    user = verify_init_data(body.get("initData", ""), BOT_TOKEN)
    if not user:
        return web.json_response(
            {"ok": False, "error": "Verification failed"}, status=401
        )

    try:
        await asyncio.to_thread(
            save_user_sync, request.app["col"], request.app["verified_mem"], user
        )
    except Exception as e:
        print(f"DB save error: {e}")
        return web.json_response({"ok": False, "error": "Database error"}, status=500)

    name = html.escape(user.get("first_name") or "User")
    await send_message(
        request.app["http"],
        user["id"],
        f"Verification complete, <b>{name}</b>.\nAb aap bot use kar sakte hain.",
    )
    return web.json_response({"ok": True, "user_id": user["id"]})


async def on_startup(app):
    app["http"] = aiohttp.ClientSession()
    app["verified_mem"] = set()
    app["mongo_client"] = None
    app["col"] = None

    if MONGO_URI:
        try:
            client = MongoClient(MONGO_URI, serverSelectionTimeoutMS=5000)
            col = client["verify_miniapp"]["users"]
            await asyncio.to_thread(col.create_index, "user_id", unique=True)
            app["mongo_client"] = client
            app["col"] = col
            print("MongoDB connected.")
        except Exception as e:
            print(f"MongoDB init failed, using memory: {e}")

    await set_menu_button(app["http"])
    app["poll_task"] = asyncio.create_task(poll_updates(app))


async def on_cleanup(app):
    task = app.get("poll_task")
    if task:
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
    if app.get("http"):
        await app["http"].close()
    if app.get("mongo_client"):
        app["mongo_client"].close()


def create_app():
    app = web.Application(middlewares=[cors_middleware])
    app.router.add_get("/", handle_index)
    app.router.add_get("/health", handle_health)
    app.router.add_post("/api/verify", handle_verify)
    app.on_startup.append(on_startup)
    app.on_cleanup.append(on_cleanup)
    return app


if __name__ == "__main__":
    web.run_app(create_app(), host="0.0.0.0", port=PORT)
