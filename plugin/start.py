# plugin/start.py — /start, /help (Zoya font + blockquote), help categories
import asyncio
import html
import inspect

from pyrogram import Client, filters
from pyrogram.types import InlineKeyboardMarkup

import config
import database
import state
from core import bot
from helpers.buttons import btn
from helpers.filters import cmd
from helpers.fonts import fmt_uptime, sc
import time


def C(c, args="", desc=""):
    a = f" <code>{html.escape(args)}</code>" if args else ""
    return f"• <code>{c}</code>{a} — {sc(desc)}"


PAGES = {
    "play": (
        "<emoji id=5870921127685001066>▶️</emoji>",
        "playback commands",
        [
            C("/play", "[song name / url]", "play and stream audio in group voice chat."),
            C("/vplay", "[video name / url]", "play and stream hd video in group video chat."),
            C("/playforce", "[song name / url]", "play audio immediately, bypassing the queue."),
            C("/vplayforce", "[video name / url]", "play video immediately, bypassing the queue."),
            C("/autoplay", "[on / off]", "open autoplay settings (enable / disable buttons), or turn it on / off directly."),
            C("/recommend", "", "get 6 song picks based on the current song (3 same vibe, 3 fresh) and add them to the queue with a tap."),
        ],
        "tip: reply directly to any audio or video file with /play! only the person who used /recommend can choose from its buttons.",
    ),
    "ctl": (
        "<emoji id=6030483861425627285>⏭</emoji>",
        "playback controls",
        [
            C("/pause", "", "pause the current playing stream in voice chat."),
            C("/resume", "", "resume the paused stream in voice chat."),
            C("/skip", "", "skip the currently playing track to the next queued song."),
            C("/stop", "", "stop playing music completely and clear the queue."),
            C("/seek", "[seconds]", "jump forward in the ongoing stream by seconds."),
            C("/seekback", "[seconds]", "rewind backward in the ongoing stream by seconds."),
            C("/loop", "[1-10]", "repeat the currently playing song multiple times."),
            C("/shuffle", "", "randomly shuffle the order of all queued songs."),
        ],
        "",
    ),
    "pl": (
        "<emoji id=5989975649740134220>🎼</emoji>",
        "playlist & queue",
        [
            C("/player", "", "show interactive music player controls in chat (also /np)."),
            C("/queue", "", "display the currently playing song and all upcoming tracks."),
            C("/myplaylists", "", "view all your personal saved playlists."),
            C("/createplaylist", "[name]", "create a brand new personal playlist."),
            C("/addtoplaylist", "[id]", "save the currently playing song to a playlist."),
            C("/deleteplaylist", "[id]", "permanently delete a saved playlist."),
            C("/play", "playlist-[id]", "play all songs from your playlist sequentially."),
        ],
        "",
    ),
    "adm": (
        "<emoji id=5992600330024521485>🛡</emoji>",
        "admin commands",
        [
            C("/settings", "", "open group settings for play mode, clean commands and thumbnail (also /setting)."),
            C("/auth", "[username / id]", "allow a member to use admin music controls without admin rights."),
            C("/unauth", "[username / id]", "remove authorized member status from a user."),
            C("/authlist", "", "view the complete list of authorized members in this group."),
            C("/reload", "", "refresh admin list and bot permissions cache."),
        ],
        "",
    ),
    "gen": (
        "<emoji id=6030425381150924712>🧭</emoji>",
        "general commands",
        [
            C("/ping", "", "check bot response speed, ping latency, and server uptime."),
            C("/stats", "", "view bot system status, cpu and ram usage, and active streams."),
            C("/start", "", "start the bot or check if the bot is active and working."),
            C("/help", "", "open this interactive help and commands menu."),
        ],
        "",
    ),
    "tools": (
        "<emoji id=6030425381150924712>🧭</emoji>",
        "tools",
        [
            C("/song", "[name / link]", "download a song as an audio file (youtube / spotify link or song name). /gana also works."),
            C("/chatonly", "[on / off]", "admins only. when on, music play is disabled and the group is used for chat only."),
        ],
        "",
    ),
    "vcl": (
        "<emoji id=5992366082508198347>🎙</emoji>",
        "vc logger",
        [
            C("/vclogger", "", "open vc logger settings (enable / disable buttons)."),
            C("/vclogger", "[on / off]", "turn the vc logger on or off directly."),
            C("/vclog", "", "short form of /vclogger."),
        ],
        "when on, the bot posts a #joinedvc log in the group each time someone joins the voice chat. the assistant must be in the group.",
    ),
}


def page_text(key: str) -> str:
    icon, title, lines, tip = PAGES[key]
    out = f"{icon} <u>{sc(title)}:</u>\n\n<blockquote expandable>" + "\n".join(lines) + "</blockquote>"
    if tip:
        out += f"\n\n<emoji id=5870609858520158157>ℹ️</emoji> <i>{sc(tip)}</i>"
    return out


def help_main_text() -> str:
    return (
        f"<emoji id=5204374651823738834>❔</emoji> <u>{sc('help and commands')}:</u>\n\n"
        f"{sc('tap any category below to explore available commands and features.')}\n\n"
        f"<emoji id=5870609858520158157>ℹ️</emoji> <i>{sc('all commands can be used with / or .')}</i>"
    )


def help_main_kb(back_to_start: bool = True):
    rows = [
        [btn("playback", "help:play", style="success"), btn("controls", "help:ctl", style="success")],
        [btn("playlists", "help:pl", style="success"), btn("admins", "help:adm", style="success")],
        [btn("general", "help:gen", style="success"), btn("vc logger", "help:vcl", style="success")],
        [btn("tools", "help:tools", style="success")],
    ]
    if back_to_start:
        rows.append([btn("back", "start:back"), btn("close", "x", style="danger")])
    else:
        rows.append([btn("close", "x", style="danger")])
    return InlineKeyboardMarkup(rows)


def bot_name() -> str:
    """Bot ka asli naam (jo profile me hai) usi font me jisme baaki message hai."""
    try:
        n = (bot.me.first_name or "Zoya").strip()
    except Exception:
        n = "Zoya"
    return html.escape(sc(n.lower()))


def start_text(name_html: str) -> str:
    return (
        f"<blockquote><emoji id=5145750530076706012>✨</emoji> <b>{sc('hey')}</b> {name_html} !\n"
        f"{sc('your vibes seem so fine today')}</blockquote>\n"
        f"<blockquote><emoji id=4963511421280192936>🎧</emoji> <b>{sc('this is')}</b> <b>{bot_name()}</b>\n"
        f"<emoji id=5404372350877588524>▶️</emoji> {sc('powerful music bot • high-quality audio & video')}\n"
        f"<emoji id=5404372350877588524>▶️</emoji> {sc('for guidance, tap on help and fly with me,')} "
        f'<a href="https://t.me/+t_iO1kGiMswzOTk1">{sc("haven gc")}</a></blockquote>'
    )


def start_kb():
    me = bot.me.username
    rows = [
        [btn("add me to your group", url=f"https://t.me/{me}?startgroup=true&admin=invite_users+delete_messages+manage_video_chats", style="success")],
        [btn("help and commands", "help:main", style="primary")],
    ]
    r = []
    if config.SUPPORT_CHAT:
        r.append(btn("support", url=config.SUPPORT_CHAT, style="danger"))
    r.append(btn("developer", url=f"https://t.me/{config.OWNER_USERNAME}", style="danger"))
    rows.append(r)
    return InlineKeyboardMarkup(rows)


async def _edit(cq, text, kb):
    m = cq.message
    try:
        if m.photo:
            await m.edit_caption(text, reply_markup=kb)
        else:
            await m.edit_text(text, reply_markup=kb)
    except Exception:
        pass


FLAME_EFFECT = 5104841245755180586  # 🔥 message effect (sirf private chat me chalta hai)


async def send_with_flame(method, *args, **kwargs):
    """Message 🔥 effect ke saath bhejo; effect fail ho to bina effect ke bhej do."""
    params = inspect.signature(method).parameters
    # Kurigram ke versions me parameter ka naam alag hai
    key = next((k for k in ("effect_id", "message_effect_id") if k in params), None)
    if key:
        try:
            return await method(*args, **kwargs, **{key: FLAME_EFFECT})
        except Exception as e:
            print(f"[start] flame effect failed: {type(e).__name__}: {e}")
    else:
        print("[start] is Kurigram version me message effect support nahi hai")
    return await method(*args, **kwargs)


@Client.on_message(cmd("start"))
async def start_cmd(client, message):
    user = message.from_user
    if message.chat.type.name == "PRIVATE" and len(message.command) > 1 and message.command[1] == "help":
        # group ke "help" / "open in dm" button se aaye -> seedha help panel
        if user:
            await database.add_served_user(user.id)
        try:
            return await message.reply_photo(config.START_IMG, caption=help_main_text(), reply_markup=help_main_kb(True))
        except Exception:
            return await message.reply_text(help_main_text(), reply_markup=help_main_kb(True))
    if message.chat.type.name == "PRIVATE":
        try:
            await message.react("🍓", big=True)  # /start pe bada strawberry reaction
        except Exception:
            pass
        try:  # "starting..." dikhao, thodi der baad hata ke asli start message bhejo
            tmp = await message.reply_text(sc("starting..."))
            await asyncio.sleep(1.3)
            await tmp.delete()
        except Exception:
            pass
        if user:
            await database.add_served_user(user.id)
        name = f'<a href="tg://user?id={user.id}">{html.escape(user.first_name or "User")}</a>' if user else ""
        # "starting..." ke baad wala message /start pe reply nahi hoga (plain send)
        try:
            await send_with_flame(client.send_photo, message.chat.id, config.START_IMG, caption=start_text(name), reply_markup=start_kb())
        except Exception:
            await send_with_flame(client.send_message, message.chat.id, start_text(name), reply_markup=start_kb())
    else:
        await database.add_served_chat(message.chat.id)
        up = fmt_uptime(time.time() - state.START_TIME)
        kb = InlineKeyboardMarkup([[btn("open in dm", url=f"https://t.me/{bot.me.username}?start=help", style="primary")]])
        await message.reply_text(
            f"<emoji id=5145750530076706012>✨</emoji> <b>{bot_name()}</b> {sc('is alive and ready to play music!')}\n<emoji id=5253726351495558490>⏱</emoji> {sc('uptime')}: <code>{up}</code>",
            reply_markup=kb,
        )


@Client.on_message(cmd("help"))
async def help_cmd(client, message):
    if message.chat.type.name == "PRIVATE" and message.from_user:
        await database.add_served_user(message.from_user.id)
    if message.chat.type.name != "PRIVATE":
        # group me poora help panel nahi, sirf chhota note + blue button (DM me help panel khulta hai)
        kb = InlineKeyboardMarkup([[btn("help", url=f"https://t.me/{bot.me.username}?start=help", style="primary")]])
        return await message.reply_text(f"{sc('need help? open my dm to see all commands.')}", reply_markup=kb)
    try:
        await message.reply_photo(config.START_IMG, caption=help_main_text(), reply_markup=help_main_kb(True))
    except Exception:
        await message.reply_text(help_main_text(), reply_markup=help_main_kb(True))


@Client.on_callback_query(filters.regex(r"^help:(\w+)$"))
async def help_cb(client, cq):
    key = cq.matches[0].group(1)
    back = cq.message.chat.type.name == "PRIVATE"
    if key == "main":
        await _edit(cq, help_main_text(), help_main_kb(back))
    elif key in PAGES:
        await _edit(cq, page_text(key), InlineKeyboardMarkup([[btn("back", "help:main"), btn("close", "x", style="danger")]]))
    await cq.answer()


@Client.on_callback_query(filters.regex(r"^start:back$"))
async def start_back(client, cq):
    u = cq.from_user
    name = f'<a href="tg://user?id={u.id}">{html.escape(u.first_name or "User")}</a>'
    await _edit(cq, start_text(name), start_kb())
    await cq.answer()


@Client.on_callback_query(filters.regex(r"^x$"))
async def close_cb(client, cq):
    try:
        await cq.message.delete()
    except Exception:
        await cq.answer()
