# plugin/setlinks.py — /setsupport <link>   (sirf owner)
# Support link bina restart ke badalta hai: memory me turant + DB me save (restart ke baad bhi wahi rehta hai).
# /setsupport off  -> support button hata do.
from pyrogram import Client

import config
import database
from helpers.filters import cmd
from helpers.fonts import sc


def _owner(message) -> bool:
    return bool(message.from_user) and message.from_user.id == config.OWNER_ID


def _clean(v: str) -> str:
    v = v.strip()
    if v.startswith("@"):
        return "https://t.me/" + v[1:]
    if v.lower().startswith("t.me/"):
        return "https://" + v
    return v


@Client.on_message(cmd("setsupport"))
async def setsupport(client, message):
    if not _owner(message):
        return await message.reply_text("<emoji id=6264646101173805576>❌</emoji> " + sc("owner only."))
    if len(message.command) < 2:
        now = config.SUPPORT_CHAT or "-"
        return await message.reply_text(
            sc("usage:") + " <code>/setsupport https://t.me/yourgroup</code>\n"
            + sc("remove:") + " <code>/setsupport off</code>\n\n"
            + sc("current:") + f" {now}",
            disable_web_page_preview=True,
        )
    arg = message.command[1].strip()
    if arg.lower() in ("off", "none", "remove", "-"):
        link = ""
    else:
        link = _clean(arg)
        if not link.lower().startswith(("http://", "https://")):
            return await message.reply_text("<emoji id=6264646101173805576>❌</emoji> " + sc("send a proper link, like https://t.me/yourgroup"))
    config.SUPPORT_CHAT = link  # start.py / general.py yahi value padhte hain
    try:
        await database.setting_set("support_chat", link)
    except Exception as e:
        return await message.reply_text("<emoji id=6032599579495505044>⚠️</emoji> " + sc("updated now, but could not save to the database:") + f" <code>{e!r}</code>")
    await message.reply_text("<emoji id=6030331707914198624>✅</emoji> " + sc("support link updated.") if link else "<emoji id=6030331707914198624>✅</emoji> " + sc("support link removed."))
