import time

from pyrogram import Client, filters

from helpers.filters import cmd
from helpers.fonts import sc
from helpers.player import handle_play

COOLDOWN = 4  # second, har user ke liye
_last: dict = {}  # user id -> aakhri /play ka time
_warned: set = set()


async def _too_fast(message) -> bool:
    uid = message.from_user.id if message.from_user else message.chat.id
    now = time.monotonic()
    wait = COOLDOWN - (now - _last.get(uid, -COOLDOWN))
    if wait > 0:
        if uid not in _warned:  # ek hi baar batao, warna reply bhi spam ban jayega
            _warned.add(uid)
            await message.reply_text(sc(f"slow down, try again in {int(wait) + 1} seconds."))
        return True
    _last[uid] = now
    _warned.discard(uid)
    return False


@Client.on_message(cmd(["play", "vplay"]) & filters.group)
async def play_cmd(client, message):
    if await _too_fast(message):
        return
    await handle_play(client, message, video=message.command[0].lower() == "vplay", force=False)


@Client.on_message(cmd(["playforce", "vplayforce"]) & filters.group)
async def playforce_cmd(client, message):
    if await _too_fast(message):
        return
    await handle_play(client, message, video=message.command[0].lower() == "vplayforce", force=True)
