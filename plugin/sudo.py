# plugin/sudo.py — /addsudo /delsudo /sudolist /broadcast /restart
import asyncio
import html
import os
import sys

from pyrogram import Client
from pyrogram.errors import FloodWait

import config
import database
import state
from helpers import perms
from helpers.filters import cmd
from helpers.fonts import sc


def _owner(message) -> bool:
    return bool(message.from_user) and message.from_user.id == config.OWNER_ID


def _sudo(message) -> bool:
    return bool(message.from_user) and perms.is_sudo(message.from_user.id)


async def _target(client, message):
    r = message.reply_to_message
    if r and r.from_user:
        return r.from_user
    if len(message.command) > 1:
        arg = message.command[1].lstrip("@")
        try:
            return await client.get_users(int(arg) if arg.lstrip("-").isdigit() else arg)
        except Exception:
            return None
    return None


@Client.on_message(cmd("addsudo"))
async def addsudo(client, message):
    if not _owner(message):
        return await message.reply_text("<emoji id=6264646101173805576>❌</emoji> " + sc("owner only."))
    u = await _target(client, message)
    if not u:
        return await message.reply_text(sc("reply to a user, or give a username / id."))
    state.SUDOERS.add(u.id)
    await database.sudo_add(u.id)
    await message.reply_text(f"<emoji id=6030331707914198624>✅</emoji> <a href='tg://user?id={u.id}'>{html.escape(u.first_name or 'User')}</a> {sc('added to sudo users.')}")


@Client.on_message(cmd("delsudo"))
async def delsudo(client, message):
    if not _owner(message):
        return await message.reply_text("<emoji id=6264646101173805576>❌</emoji> " + sc("owner only."))
    u = await _target(client, message)
    if not u:
        return await message.reply_text(sc("reply to a user, or give a username / id."))
    state.SUDOERS.discard(u.id)
    await database.sudo_del(u.id)
    await message.reply_text(f"<emoji id=6030331707914198624>✅</emoji> <a href='tg://user?id={u.id}'>{html.escape(u.first_name or 'User')}</a> {sc('removed from sudo users.')}")


@Client.on_message(cmd("sudolist"))
async def sudolist(client, message):
    if not _sudo(message):
        return await message.reply_text("<emoji id=6264646101173805576>❌</emoji> " + sc("sudo users only."))
    lines = [f"<emoji id=5992130701120507687>⚙️</emoji> <u>{sc('sudo users')}</u>\n", f"<emoji id=5404372350877588524>👑</emoji> {sc('owner')}: <code>{config.OWNER_ID}</code>"]
    for i, uid in enumerate(state.SUDOERS, 1):
        lines.append(f"{i}. <code>{uid}</code>")
    await message.reply_text("\n".join(lines))


# ───────────────────────── broadcast (owner only) ─────────────────────────
# Sirf wahi errors "dead target" maane jaate hain jo Telegram server pakka confirm karta hai.
# PeerIdInvalid / ChannelInvalid jaan-boojh ke nahi hain: wo local peer-cache miss (naya server / session) se bhi aa sakte hain.
_DEAD_ERRORS = {
    "UserIsBlocked",
    "InputUserDeactivated",
    "UserDeactivated",
    "UserDeactivatedBan",
    "ChannelPrivate",
}
_bc_running = False          # ek time pe sirf ek broadcast
_bc_tasks = set()            # background task ka reference (garbage collect na ho)


async def _send_one(client, cid, r, text):
    """Ek target ko bhejo. FloodWait pe ruk ke dobara try (max 5 baar). Return: (ok, exception)."""
    last = None
    for _ in range(5):
        try:
            if r:
                await r.copy(cid)
            else:
                await client.send_message(cid, text)
            return True, None
        except FloodWait as e:
            last = e
            await asyncio.sleep(min(int(e.value), 600) + 1)
        except Exception as e:
            return False, e
    return False, last


async def _run_broadcast(client, status, targets, r, text):
    global _bc_running
    ok = fail = 0
    dead_users, dead_chats = [], []
    try:
        for cid in targets:
            sent, err = await _send_one(client, cid, r, text)
            if sent:
                ok += 1
            else:
                fail += 1
                if err is not None and type(err).__name__ in _DEAD_ERRORS:
                    (dead_users if cid > 0 else dead_chats).append(cid)
            await asyncio.sleep(0.05)
    except Exception as e:
        print(f"[broadcast] loop error: {e!r}")
    finally:
        marked = 0
        if dead_users or dead_chats:
            try:
                await database.mark_inactive(user_ids=dead_users, chat_ids=dead_chats)
                marked = len(dead_users) + len(dead_chats)
            except Exception as e:
                print(f"[broadcast] mark_inactive failed: {e!r}")
        report = (
            f"<emoji id=6030331707914198624>✅</emoji> {sc('broadcast done')}\n\n"
            f"{sc('sent')}: <code>{ok}</code>\n"
            f"{sc('failed')}: <code>{fail}</code>\n"
            f"{sc('marked inactive')}: <code>{marked}</code>"
        )
        try:
            await status.edit_text(report)
        except Exception:
            try:
                await status.reply_text(report)
            except Exception as e:
                print(f"[broadcast] final report send failed: {e!r}")
        _bc_running = False


@Client.on_message(cmd("broadcast"))
async def broadcast(client, message):
    global _bc_running
    if not _owner(message):
        return await message.reply_text("<emoji id=6264646101173805576>❌</emoji> " + sc("owner only."))
    if _bc_running:
        return await message.reply_text("<emoji id=5454074580010295588>⏳</emoji> " + sc("a broadcast is already running. wait for it to finish."))
    args = message.command[1:]
    mode = "all"
    if args and args[0] in ("-users", "-chats", "-all"):
        mode = args[0][1:]
        args = args[1:]
    r = message.reply_to_message
    text = " ".join(args).strip()
    if not r and not text:
        return await message.reply_text(sc("usage:") + " <code>/broadcast [-users / -chats / -all] [text]</code> " + sc("or reply to a message."))

    _bc_running = True   # koi await se pehle lock, taaki do commands ek saath na nikal jayein
    started = False
    try:
        if database.is_down():
            return await message.reply_text("<emoji id=6032599579495505044>⚠️</emoji> " + sc("database is down right now, try again later."))
        targets = []
        if mode in ("users", "all"):
            targets += await database.all_users()
        if mode in ("chats", "all"):
            targets += await database.all_chats()
        targets = list(dict.fromkeys(targets))  # duplicate hatao
        if not targets:
            return await message.reply_text(sc("no active targets found."))
        status = await message.reply_text(f"<emoji id=6030465801088147221>📣</emoji> {sc('broadcasting to')} {len(targets)} {sc('chats...')}")
        task = asyncio.create_task(_run_broadcast(client, status, targets, r, text))
        _bc_tasks.add(task)
        task.add_done_callback(_bc_tasks.discard)
        started = True
    finally:
        if not started:
            _bc_running = False


@Client.on_message(cmd("restart"))
async def restart(client, message):
    if not _owner(message):
        return await message.reply_text("<emoji id=6264646101173805576>❌</emoji> " + sc("owner only."))
    await message.reply_text("<emoji id=6030694512391627606>♻️</emoji> " + sc("restarting..."))
    os.execv(sys.executable, [sys.executable] + sys.argv)
