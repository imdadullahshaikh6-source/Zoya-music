# plugin/chatonly.py — /chatonly on|off : music play band, sirf chat (admins only)
from pyrogram import Client, filters
from pyrogram.types import InlineKeyboardMarkup

import database
import state
from helpers import perms
from helpers.buttons import btn
from helpers.filters import cmd
from helpers.fonts import sc

ICON = "<emoji id=6264646101173805576>💬</emoji>"


def _msg(text: str) -> str:
    return f"{ICON} {sc(text)}"


def _close_kb():
    return InlineKeyboardMarkup([[btn("close", "x", style="danger")]])


async def blocked_by_chatonly(client, message, cdata: dict) -> bool:
    """Chat only on ho to reply bhej ke True return karta hai."""
    if not cdata.get("chatonly"):
        return False
    if await perms.message_is_admin(client, message):
        text = "chat only mode is on. turn it off with /chatonly off, then play."
    else:
        text = "chat only mode is on. ask an admin to turn it off, then you can play."
    await message.reply_text(_msg(text), reply_markup=_close_kb())
    return True


@Client.on_message(cmd("chatonly") & filters.group)
async def chatonly_cmd(client, message):
    chat_id = message.chat.id
    if not await perms.message_is_admin(client, message):
        return await message.reply_text(_msg("only admins can use this command."), reply_markup=_close_kb())

    arg = message.command[1].lower() if len(message.command) > 1 else ""
    if arg not in ("on", "off"):
        status = "on" if (await database.get_chat(chat_id)).get("chatonly") else "off"
        return await message.reply_text(
            _msg(f"chat only mode is {status}. use /chatonly on or /chatonly off."), reply_markup=_close_kb())

    if arg == "on" and state.get(chat_id).active:
        return await message.reply_text(
            _msg("music is playing right now. stop it with /stop first, then use /chatonly on."), reply_markup=_close_kb())

    await database.set_chat(chat_id, chatonly=(arg == "on"))
    text = ("chat only mode enabled. music play is now disabled in this group." if arg == "on"
            else "chat only mode disabled. you can play music again.")
    await message.reply_text(_msg(text), reply_markup=_close_kb())
