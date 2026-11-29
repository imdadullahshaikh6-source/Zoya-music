# plugin/events.py — stream end / voice chat closed / kicked events (py-tgcalls)
import asyncio

from pyrogram import Client
from pyrogram.enums import ChatMemberStatus
from pytgcalls import filters as fl

from core import call_py
from helpers import assistant, player

try:
    from pytgcalls.types import ChatUpdate
except Exception:  # pragma: no cover
    ChatUpdate = None


def _stream_end_filter():
    f = fl.stream_end
    try:
        import inspect
        if inspect.isfunction(f) or inspect.isclass(f):
            return f()
    except Exception:
        pass
    return f


@call_py.on_update(_stream_end_filter())
async def _stream_end(_, update):
    try:
        await player.on_stream_end(update.chat_id)
    except Exception as e:
        print(f"stream_end error: {e}")


def _status_mask(names):
    mask = None
    for n in names:
        v = getattr(ChatUpdate.Status, n, None)
        if v is not None:
            mask = v if mask is None else mask | v
    return mask


if ChatUpdate is not None:
    _closed = _status_mask(["CLOSED_VOICE_CHAT", "DISCARDED_CALL"])
    _kicked = _status_mask(["KICKED", "LEFT_KICKED"])
    _left = _status_mask(["LEFT_CALL"])

    if _closed is not None:
        @call_py.on_update(fl.chat_update(_closed))
        async def _closed_vc(_, update):
            await player.on_call_closed(update.chat_id, "ended_closed")

    if _kicked is not None:
        @call_py.on_update(fl.chat_update(_kicked))
        async def _kicked_vc(_, update):
            await player.on_call_closed(update.chat_id, "ended_kick")

    if _left is not None:
        @call_py.on_update(fl.chat_update(_left))
        async def _left_vc(_, update):
            await player.on_call_closed(update.chat_id, "ended_left")


# ───────── bot ko group se nikala gaya -> assistant bhi us group se leave ─────────
@Client.on_chat_member_updated()
async def _bot_removed(client, upd):
    try:
        chat = upd.chat
        if not chat or chat.id >= 0:  # sirf group/supergroup
            return
        me = client.me.id
        old, new = upd.old_chat_member, upd.new_chat_member
        removed = False
        if new is not None and new.user and new.user.id == me:
            removed = new.status in (ChatMemberStatus.LEFT, ChatMemberStatus.BANNED)
        elif new is None and old is not None and old.user and old.user.id == me:
            removed = True  # participant record hi hat gaya (left/kicked)
        if removed:
            asyncio.get_running_loop().create_task(assistant.on_bot_removed(chat.id, "kicked/left"))
    except Exception as e:
        print(f"bot_removed handler error: {e}")
