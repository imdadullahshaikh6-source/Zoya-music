# plugin/recommend.py — /recommend (current gaane jaise 6 gaane, buttons se queue me add)
# Sirf wahi user buttons daba sakta hai jisne /recommend chalaya (admin / auth ko koi special haq nahi).
import time

from pyrogram import Client, filters

import config
import state
from helpers import player
from helpers import recommend as rc
from helpers.filters import cmd
from helpers.fonts import sc
from helpers.strings import t

NOT_OWNER = "Only the person who used /recommend can choose from these."
EXPIRED = "These recommendations expired. Run /recommend again."


@Client.on_message(cmd(["recommend", "recommendations"]) & filters.group)
async def recommend_cmd(client, message):
    chat_id = message.chat.id
    user = message.from_user
    if not user:
        return await message.reply_text(
            sc("anonymous admins can't use this. switch off anonymous mode and try again."), reply_markup=player.CLOSE_KB
        )
    if not state.get(chat_id).active:
        return await message.reply_text(await t(chat_id, "nothing"), reply_markup=player.CLOSE_KB)

    old = rc.sessions.get(chat_id)
    if old and old.busy:
        return await message.reply_text(sc("still curating, hold on a moment..."), reply_markup=player.CLOSE_KB)
    wait = rc.COOLDOWN - (time.time() - rc.last_run.get(chat_id, 0.0))
    if wait > 0:
        return await message.reply_text(sc(f"please wait {int(wait) + 1}s before asking again."), reply_markup=player.CLOSE_KB)
    rc.last_run[chat_id] = time.time()

    if old:  # purana recommendation message hata do
        rc.sessions.pop(chat_id, None)
        await rc.delete_message(chat_id, old.msg_id)

    msg = await message.reply_text(rc.loading_text(), reply_markup=rc.loading_kb(chat_id), **player.NOPREV)
    sess = rc.Session(owner_id=user.id, owner_html=player.mention(user), msg_id=msg.id)
    rc.sessions[chat_id] = sess
    await rc.run(chat_id, sess)


@Client.on_callback_query(filters.regex(r"^rc:noop$"))
async def rc_noop(client, cq):
    await cq.answer()  # "added" button sirf dikhne ke liye hai


@Client.on_callback_query(filters.regex(r"^rc:(pick|all|new|close):(-?\d+)(?::(\d+))?$"))
async def rc_buttons(client, cq):
    action = cq.matches[0].group(1)
    chat_id = int(cq.matches[0].group(2))
    idx = cq.matches[0].group(3)
    user = cq.from_user
    msg = cq.message

    sess = rc.sessions.get(chat_id)
    if sess is None or msg is None or msg.id != sess.msg_id:
        try:
            await msg.delete()
        except Exception:
            pass
        return await cq.answer(EXPIRED, show_alert=True)
    if user.id != sess.owner_id:
        return await cq.answer(NOT_OWNER, show_alert=True)

    if action == "close":
        rc.sessions.pop(chat_id, None)
        try:
            await msg.delete()
        except Exception:
            pass
        return await cq.answer()
    if sess.busy:
        return await cq.answer("Still curating, please wait...")

    if action == "new":
        await cq.answer("Finding new picks...")
        rc.last_run[chat_id] = time.time()
        try:
            await msg.edit_text(rc.loading_text(), reply_markup=rc.loading_kb(chat_id), **player.NOPREV)
        except Exception:
            pass
        return await rc.run(chat_id, sess)

    if action == "pick":
        i = int(idx) if idx is not None else -1
        if not 0 <= i < len(sess.choices):
            return await cq.answer(EXPIRED, show_alert=True)
        if i in sess.added:
            return await cq.answer("Already added.")
        status, tr, pos = rc.enqueue(chat_id, sess.choices[i], user)
        if status == "idle":
            return await cq.answer("Nothing is playing right now. Start a song with /play first.", show_alert=True)
        if status == "full":
            return await cq.answer(f"Queue is full ({config.QUEUE_LIMIT} tracks).", show_alert=True)
        sess.added.add(i)
        await rc.update_keyboard(chat_id, sess)
        if status == "dup":
            return await cq.answer("This song is already in the queue.")
        await cq.answer("Added to queue")
        return await rc.announce_added(chat_id, tr, pos)

    if action == "all":
        count, blocked = 0, None
        for i in range(len(sess.choices)):
            if i in sess.added:
                continue
            status, tr, pos = rc.enqueue(chat_id, sess.choices[i], user)
            if status == "ok":
                sess.added.add(i)
                count += 1
            elif status == "dup":
                sess.added.add(i)
            else:  # idle / full
                blocked = status
                break
        await rc.update_keyboard(chat_id, sess)
        if count == 0:
            if blocked == "full":
                return await cq.answer(f"Queue is full ({config.QUEUE_LIMIT} tracks).", show_alert=True)
            if blocked == "idle":
                return await cq.answer("Nothing is playing right now. Start a song with /play first.", show_alert=True)
            return await cq.answer("These songs are already in the queue.")
        await cq.answer(f"Added {count} tracks")
        try:
            await client.send_message(chat_id, await t(chat_id, "added_many", n=count), reply_markup=player.CLOSE_KB)
        except Exception:
            pass
        if blocked == "full":
            try:
                await client.send_message(
                    chat_id, await t(chat_id, "queue_full", limit=config.QUEUE_LIMIT), reply_markup=player.CLOSE_KB
                )
            except Exception:
                pass
