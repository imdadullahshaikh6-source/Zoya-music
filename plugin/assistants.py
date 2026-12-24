# plugin/assistants.py — /addassistant  /assistants   (sirf owner, sirf bot ke DM me)
#
# Naya assistant bot ke DM se hi jud jata hai, restart ki zarurat nahi:
#   1) /addassistant  (ya load-alert ka "add new assistant" button)
#   2) API_ID + API_HASH bhejo (ya `skip` = bot wale hi use karo)
#   3) assistant account ka phone number bhejo (+91...)
#   4) Telegram jo login code bheje woh SPACE/DASH ke saath bhejo:  1 2 3 4 5
#      (seedha 12345 likhoge to Telegram code ko "leak" maan ke login block kar deta hai)
#   5) 2-step password ho to woh bhejo
# Session string DB me save hoti hai, assistant turant live ho jata hai aur restart ke baad bhi apne aap start hota hai.
import asyncio
import html
import re
import time
import traceback

from pyrogram import Client, filters
from pyrogram import errors as pe
from pyrogram.types import InlineKeyboardMarkup, User

import config
import core
import database
import state
from core import pool
from helpers import assistant
from helpers.buttons import btn
from helpers.filters import cmd
from helpers.fonts import sc

FLOW_TTL = 600        # itni der (sec) me jawab na aaye to login flow band
MAX_ASSISTANTS = 10   # pool ki upar ki seema
_flow: dict = {}      # owner_id -> {"step", "t", "client", "api_id", "api_hash", "phone", "hash"}


def _is_owner(uid) -> bool:
    return bool(uid) and uid == config.OWNER_ID


def _err(name: str):
    return getattr(pe, name, ())


async def _close_flow(uid: int):
    f = _flow.pop(uid, None)
    if f and f.get("client"):
        try:
            await f["client"].disconnect()
        except Exception:
            pass


async def _expire(uid: int, f: dict):
    while _flow.get(uid) is f:
        left = f["t"] + FLOW_TTL - time.time()   # har step par f["t"] naya hota hai
        if left <= 0:
            break
        await asyncio.sleep(min(left, 30) + 0.5)
    if _flow.get(uid) is f:
        await _close_flow(uid)
        try:
            await core.bot.send_message(uid, "<emoji id=5253726351495558490>⏱</emoji> " + sc("login timed out. send /addassistant to start again."))
        except Exception:
            pass


async def _begin(client, uid: int):
    await _close_flow(uid)
    if len(pool.slots) >= MAX_ASSISTANTS:
        return await client.send_message(uid, "<emoji id=6264646101173805576>❌</emoji> " + sc(f"maximum {MAX_ASSISTANTS} assistants reached."))
    f = {"step": "api_id", "t": time.time(), "client": None}
    _flow[uid] = f
    asyncio.get_running_loop().create_task(_expire(uid, f))
    await client.send_message(
        uid,
        f"<emoji id=6030454818856771608>➕</emoji> <b>{sc('add new assistant')}</b>\n\n"
        f"{sc('1/3 — send the')} <b>API_ID</b> {sc('of the assistant account,')}\n"
        f"{sc('or send')} <code>skip</code> {sc('to use the same API_ID / API_HASH as this bot.')}\n\n"
        f"<i>{sc('send /cancel to stop.')}</i>",
    )


async def _flow_active(_, __, m):
    return bool(m.from_user) and _is_owner(m.from_user.id) and m.from_user.id in _flow


_flow_filter = filters.create(_flow_active)


@Client.on_message(cmd("addassistant") & filters.private)
async def addassistant_cmd(client, message):
    if not _is_owner(message.from_user and message.from_user.id):
        return await message.reply_text("<emoji id=6264646101173805576>❌</emoji> " + sc("owner only."))
    await _begin(client, message.from_user.id)


@Client.on_callback_query(filters.regex(r"^asst:add$"))
async def addassistant_cb(client, cq):
    if not _is_owner(cq.from_user.id):
        return await cq.answer("Owner only.", show_alert=True)
    await cq.answer()
    await _begin(client, cq.from_user.id)


@Client.on_message(cmd("assistants") & filters.private)
async def assistants_cmd(client, message):
    if not _is_owner(message.from_user and message.from_user.id):
        return await message.reply_text("<emoji id=6264646101173805576>❌</emoji> " + sc("owner only."))
    rows = []
    for s in pool.slots:
        n = assistant.slot_load(s.idx)
        streams = sum(1 for c in list(assistant._joined) if pool.idx_for(c) == s.idx and state.get(c).active)
        try:
            me = s.client.me
            who = f"{html.escape(me.first_name or '')} (<code>{me.id}</code>)" + (f" @{me.username}" if me.username else "")
        except Exception:
            who = "?"
        lim = f"/{assistant.LOAD_LIMIT}" if assistant.LOAD_LIMIT > 0 else ""
        status = "<emoji id=6030331707914198624>✅</emoji>" if s.alive else f"<emoji id=6264646101173805576>❌</emoji> <code>{html.escape(s.error or 'down')}</code>"
        rows.append(
            f"<b>{s.label}</b> {status}\n{who}\n{sc('groups')}: <code>{n}{lim}</code> • {sc('streams')}: <code>{streams}</code>"
        )
    kb = InlineKeyboardMarkup([[btn("add new assistant", "asst:add", style="success")]])
    await message.reply_text(f"<emoji id=4963511421280192936>🎧</emoji> <b>{sc('assistants')}</b>\n\n" + "\n\n".join(rows), reply_markup=kb)


# ───────────────────────── login flow (owner ke jawab) ─────────────────────────
@Client.on_message(filters.private & filters.text & _flow_filter, group=-3)
async def flow_input(client, message):
    uid = message.from_user.id
    f = _flow.get(uid)
    if not f:
        return
    text = (message.text or "").strip()
    first = text.lower().lstrip("/.").split(" ")[0] if text else ""

    if first in ("cancel", "stop", "exit"):
        await _close_flow(uid)
        await message.reply_text("<emoji id=6030331707914198624>✅</emoji> " + sc("cancelled."))
        return message.stop_propagation()
    if first in ("addassistant", "assistants", "start", "help"):
        return  # doosre commands ko chalne do

    if time.time() - f["t"] > FLOW_TTL:
        await _close_flow(uid)
        await message.reply_text("<emoji id=5253726351495558490>⏱</emoji> " + sc("login timed out. send /addassistant to start again."))
        return message.stop_propagation()

    try:
        await _step(client, message, f, uid, text)
    except Exception as e:
        traceback.print_exc()
        await _close_flow(uid)
        await message.reply_text(
            "<emoji id=6264646101173805576>❌</emoji> " + sc("something went wrong:") + f" <code>{html.escape(type(e).__name__)}</code>\n"
            + sc("send /addassistant to start again.")
        )
    message.stop_propagation()


async def _del(message):
    try:
        await message.delete()  # code / password / hash chat me na rahe
    except Exception:
        pass


async def _step(client, message, f, uid, text):
    step = f["step"]

    # 1) API_ID
    if step == "api_id":
        if text.lower() in ("skip", "default", "same"):
            f["api_id"], f["api_hash"] = config.API_ID, config.API_HASH
            f["step"] = "phone"
            return await message.reply_text(_ask_phone())
        if not text.isdigit():
            return await message.reply_text("<emoji id=6264646101173805576>❌</emoji> " + sc("API_ID is only digits. send it again, or send skip."))
        f["api_id"] = int(text)
        f["step"] = "api_hash"
        return await message.reply_text(f"{sc('2/3 — now send the')} <b>API_HASH</b>:")

    # 2) API_HASH
    if step == "api_hash":
        await _del(message)
        if not re.fullmatch(r"[0-9a-fA-F]{32}", text):
            return await message.reply_text("<emoji id=6264646101173805576>❌</emoji> " + sc("API_HASH must be 32 characters (letters/digits). send it again."))
        f["api_hash"] = text
        f["step"] = "phone"
        return await message.reply_text(_ask_phone())

    # 3) phone -> code bhejo
    if step == "phone":
        phone = re.sub(r"[^\d+]", "", text)
        digits = phone.lstrip("+")
        if not (7 <= len(digits) <= 15):
            return await message.reply_text("<emoji id=6264646101173805576>❌</emoji> " + sc("send the phone number with country code, like +919876543210"))
        phone = "+" + digits
        wait = await message.reply_text("<emoji id=5454074580010295588>⏳</emoji> " + sc("sending the login code..."))
        c = Client(f"asst_login_{uid}", api_id=f["api_id"], api_hash=f["api_hash"], in_memory=True)
        try:
            await c.connect()
            sent = await c.send_code(phone)
        except Exception as e:
            try:
                await c.disconnect()
            except Exception:
                pass
            return await wait.edit_text(_login_error(e, retry="phone"))
        f.update(client=c, phone=phone, hash=sent.phone_code_hash, step="code", t=time.time())
        return await wait.edit_text(
            f"<emoji id=5440410042773824003>📩</emoji> {sc('login code sent to')} <code>{phone}</code>\n"
            f"{sc('(check the Telegram app of that account, or SMS)')}\n\n"
            f"{sc('3/3 — send the code')} <b>{sc('with spaces')}</b>, {sc('like')} <code>1 2 3 4 5</code>\n"
            f"<i>{sc('do not send it as 12345 — telegram blocks the login if the code is shared plainly.')}</i>"
        )

    # 4) code
    if step == "code":
        await _del(message)
        code = re.sub(r"\D", "", text)
        if not (4 <= len(code) <= 8):
            return await message.reply_text("<emoji id=6264646101173805576>❌</emoji> " + sc("send the code like: 1 2 3 4 5"))
        c = f["client"]
        try:
            r = await c.sign_in(f["phone"], f["hash"], code)
            if not isinstance(r, User):  # TermsOfService / False = is number par account bana hi nahi
                await _close_flow(uid)
                return await message.reply_text("<emoji id=6264646101173805576>❌</emoji> " + sc("this number has no telegram account yet. create the account first, then try again."))
        except _err("SessionPasswordNeeded"):
            f["step"] = "password"
            f["t"] = time.time()
            return await message.reply_text("<emoji id=5814217418960016000>🔐</emoji> " + sc("this account has 2-step verification. send its password:"))
        except _err("PhoneCodeInvalid"):
            return await message.reply_text("<emoji id=6264646101173805576>❌</emoji> " + sc("wrong code. send it again (with spaces)."))
        except _err("PhoneCodeExpired"):
            await _close_flow(uid)
            return await message.reply_text("<emoji id=6264646101173805576>❌</emoji> " + sc("code expired. send /addassistant to start again."))
        except Exception as e:
            await _close_flow(uid)
            return await message.reply_text(_login_error(e, retry="restart"))
        return await _finish(message, uid, f)

    # 5) 2-step password
    if step == "password":
        await _del(message)
        c = f["client"]
        try:
            await c.check_password(text)
        except _err("PasswordHashInvalid"):
            return await message.reply_text("<emoji id=6264646101173805576>❌</emoji> " + sc("wrong password. send it again."))
        except Exception as e:
            await _close_flow(uid)
            return await message.reply_text(_login_error(e, retry="restart"))
        return await _finish(message, uid, f)


def _ask_phone() -> str:
    return (
        f"{sc('2/3 — send the assistant account phone number with country code,')}\n"
        f"{sc('like')} <code>+919876543210</code>"
    )


def _login_error(e, retry="restart") -> str:
    n = type(e).__name__
    msg = {
        "PhoneNumberInvalid": "that phone number is invalid.",
        "PhoneNumberBanned": "this phone number is banned by telegram.",
        "PhoneNumberFlood": "too many login attempts for this number. try after some time.",
        "PhoneNumberUnoccupied": "this number has no telegram account. create the account first.",
        "ApiIdInvalid": "API_ID / API_HASH combination is wrong.",
        "FloodWait": f"telegram flood-wait: try again after {getattr(e, 'value', '?')} seconds.",
    }.get(n, f"login failed ({n}).")
    tail = "send the number again." if retry == "phone" else "send /addassistant to start again."
    return "<emoji id=6264646101173805576>❌</emoji> " + sc(msg) + " " + sc(tail)


async def _finish(message, uid: int, f: dict):
    c = f["client"]
    wait = await message.reply_text("<emoji id=5454074580010295588>⏳</emoji> " + sc("login done, starting the assistant..."))
    try:
        session = await c.export_session_string()
        me = await c.get_me()
    finally:
        await _close_flow(uid)

    # same account dobara na jude (ya bot ka apna account)
    for s in pool.slots:
        if getattr(s.client.me, "id", None) == me.id:
            return await wait.edit_text("<emoji id=6264646101173805576>❌</emoji> " + sc("this account is already an assistant."))

    idx = await database.assist_next_id()
    doc = {
        "_id": idx,
        "session": session,
        "api_id": f["api_id"],
        "api_hash": f["api_hash"],
        "user_id": me.id,
        "name": me.first_name or "",
        "username": me.username or "",
        "added": int(time.time()),
    }
    await database.assist_save(doc)
    slot = await core.start_slot(doc)
    if not slot.alive:
        await database.assist_delete(idx)
        pool.slots = [s for s in pool.slots if s.idx != idx]
        return await wait.edit_text(
            "<emoji id=6264646101173805576>❌</emoji> " + sc("assistant could not start:") + f" <code>{html.escape(slot.error)}</code>"
        )
    assistant.start_watcher()
    who = f"{html.escape(me.first_name or '')} (<code>{me.id}</code>)" + (f" @{me.username}" if me.username else "")
    await wait.edit_text(
        f"<emoji id=6030331707914198624>✅</emoji> <b>{sc('assistant added')}</b> {slot.label}\n{who}\n\n"
        f"{sc('it is live now — new groups will be given to the assistant with the lowest load.')}\n"
        f"{sc('no restart needed. see /assistants')}"
    )
