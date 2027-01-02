# main.py
import asyncio
import os
import threading
from concurrent.futures import ThreadPoolExecutor

from flask import Flask
from pyrogram import idle
from pyrogram.types import (
    BotCommand,
    BotCommandScopeAllChatAdministrators,
    BotCommandScopeAllGroupChats,
    BotCommandScopeChat,
    BotCommandScopeDefault,
)

import config
import database
import state
import core
from core import bot, call_py, pool, userbot
from helpers import assistant, channel, janitor

print("🚀 main.py started...")

app = Flask(__name__)


@app.route("/")
def home():
    return "Zoya Music Bot is running! 🎵"


def run_flask():
    port = int(os.environ.get("PORT", config.PORT))
    app.run(host="0.0.0.0", port=port)


# ───────────────────────── Telegram "/" menu ─────────────────────────
# Bot khud se menu nahi banata: BotFather me /setcommands karo ya yahan se set_bot_commands call karo.
DM_COMMANDS = [
    ("start", "Start the bot"),
    ("help", "Show all commands"),
    ("song", "Download a song (name / link)"),
    ("ping", "Check bot speed"),
    ("stats", "Bot statistics"),
    ("myplaylists", "Your saved playlists"),
    ("createplaylist", "Create a new playlist"),
    ("deleteplaylist", "Delete a playlist"),
]

GROUP_COMMANDS = [
    ("play", "Play a song (name / link)"),
    ("vplay", "Play a video"),
    ("playforce", "Play now, skipping the queue"),
    ("vplayforce", "Play a video now, skipping the queue"),
    ("pause", "Pause the stream"),
    ("resume", "Resume the stream"),
    ("skip", "Skip to the next track"),
    ("stop", "Stop and clear the queue"),
    ("seek", "Seek forward"),
    ("seekback", "Seek backward"),
    ("loop", "Repeat the current track"),
    ("shuffle", "Shuffle the queue"),
    ("autoplay", "Autoplay related songs (on / off)"),
    ("recommend", "Get 6 song recommendations"),
    ("queue", "Show the queue"),
    ("player", "Show the player"),
    ("myplaylists", "Your saved playlists"),
    ("createplaylist", "Create a new playlist"),
    ("addtoplaylist", "Save the current track to a playlist (id / name)"),
    ("deleteplaylist", "Delete a playlist (id / name)"),
    ("song", "Download a song (name / link)"),
    ("ping", "Check bot speed"),
    ("help", "Show all commands"),
]

ADMIN_COMMANDS = GROUP_COMMANDS + [
    ("settings", "Group settings (play mode, thumbnail...)"),
    ("auth", "Authorize a user to control playback"),
    ("unauth", "Remove an authorized user"),
    ("authlist", "List authorized users"),
    ("reload", "Refresh admin list and assistant"),
    ("chatonly", "Chat only mode, disable music play (on / off)"),
    ("reboot", "Fresh start for this chat (admins)"),
]

OWNER_COMMANDS = DM_COMMANDS + [
    ("addsudo", "Add a sudo user"),
    ("delsudo", "Remove a sudo user"),
    ("sudolist", "List sudo users"),
    ("broadcast", "Broadcast a message"),
    ("restart", "Restart the bot"),
    ("diag", "Lag diagnostics (owner)"),
    ("addassistant", "Add a new assistant account"),
    ("assistants", "Assistants and their load"),
    ("setsupport", "Change the support link"),
]


def _cmds(items):
    return [BotCommand(c, d) for c, d in items]


async def setup_commands():
    """Telegram ke '/' menu me commands dikhane ke liye."""
    jobs = [
        ("DM", DM_COMMANDS, BotCommandScopeDefault()),
        ("groups", GROUP_COMMANDS, BotCommandScopeAllGroupChats()),
        ("group admins", ADMIN_COMMANDS, BotCommandScopeAllChatAdministrators()),
    ]
    if config.OWNER_ID:
        jobs.append(("owner DM", OWNER_COMMANDS, BotCommandScopeChat(config.OWNER_ID)))
    for name, items, scope in jobs:
        try:
            await bot.set_bot_commands(_cmds(items), scope=scope)
            print(f"✅ Menu commands set: {name} ({len(items)})")
        except Exception as e:
            print(f"⚠️ Menu commands ({name}) set nahi hue: {e!r}")


async def start_bot():
    # search/download/thumbnail ke threads (default sirf CPU+4 hote hain)
    asyncio.get_running_loop().set_default_executor(ThreadPoolExecutor(max_workers=64))
    threading.Thread(target=run_flask, daemon=True).start()

    janitor.start()  # 6 ghante se purani files ki auto safai
    database.connect()
    try:
        for uid in await database.sudo_load():
            state.SUDOERS.add(uid)
    except Exception as e:
        print(f"⚠️ sudo load error: {e}")

    # /setsupport se badla hua link (restart ke baad bhi wahi rahe)
    try:
        saved = await database.setting_get("support_chat")
        if saved is not None:
            config.SUPPORT_CHAT = saved
    except Exception as e:
        print(f"⚠️ saved support link load error: {e}")

    await bot.start()
    print(f"✅ Bot started: @{bot.me.username}")

    # OWNER_ID me @username ho to numeric ID resolve karo
    if not config.OWNER_ID and config.OWNER_USERNAME:
        try:
            config.OWNER_ID = (await bot.get_users(config.OWNER_USERNAME)).id
            print(f"✅ Owner resolved: {config.OWNER_ID}")
        except Exception as e:
            print(f"⚠️ Owner resolve nahi hua ({e}) — OWNER_ID numeric dalo")

    await setup_commands()

    await userbot.start()
    print(f"✅ Assistant started: {userbot.me.first_name} ({userbot.me.id})")

    await call_py.start()
    print("✅ PyTgCalls started")
    await core.load_extra_assistants()  # /addassistant se jude assistants (DB se) bhi start karo
    await channel.init()  # storage channel cache (fail ho to bot normal chalega)
    assistant.start_watcher()  # idle group se assistant nikalne + load alert wala loop
    asyncio.create_task(assistant.notify_boot_issues())
    print("🎵 Zoya Music Bot fully operational!")

    await idle()
    await bot.stop()
    await userbot.stop()
    await pool.stop_all()


def _get_loop():
    """Python 3.12 me purana loop (jo pyrogram ne import pe pakda ho), 3.14 me (jahan get_event_loop error deta hai) naya loop."""
    try:
        return asyncio.get_event_loop()
    except RuntimeError:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        return loop


if __name__ == "__main__":
    loop = _get_loop()
    loop.run_until_complete(start_bot())
