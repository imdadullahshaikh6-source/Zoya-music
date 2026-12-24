# helpers/assistant.py — assistant (userbot) ko group me bulana
import asyncio
import html
import os
import time
import traceback
from datetime import datetime, timedelta

import pyrogram.errors as _pe
from pyrogram.enums import ChatMemberStatus
from pyrogram.errors import (
    ChatAdminRequired,
    InviteHashExpired,
    InviteRequestSent,
    UserAlreadyParticipant,
    UserNotParticipant,
)
from pyrogram.types import InlineKeyboardMarkup

import config
import state
from core import bot, call_py, pool
from helpers.buttons import btn
from helpers.fonts import sc
from helpers.strings import t

_joined = set()

# ───────────────────────── idle auto-leave ─────────────────────────
# Group me ASSISTANT_IDLE_MIN minute tak koi song na chale (VC dead) to assistant group chhod deta hai (load kam).
# Agla /play aate hi ensure() assistant ko wapas invite karke join karwa deta hai.
# .env me ASSISTANT_IDLE_MIN=30 (default 30). 0 = kabhi nahi nikalega.
# VC LOGGER ON wale groups se assistant KABHI nahi nikalta (logger tabhi chalta hai jab assistant group me ho).
IDLE_SECONDS = max(config._int("ASSISTANT_IDLE_MIN", 30), 0) * 60
CHECK_EVERY = 30

# VC logger on wale groups (plugin/vclogger.py bharta hai). In groups se assistant idle me bhi nahi nikalta.
# (Purana tareeka wapas chahiye to .env me VCLOG_KEEP_ASSISTANT=0.)
LOGGER_CHATS: set = set()
KEEP_FOR_LOGGER = os.environ.get("VCLOG_KEEP_ASSISTANT", "1").strip().lower() in ("1", "true", "yes")

# ───────────────────────── load alert (owner DM) ─────────────────────────
# Ek assistant itne groups tak (default 50). Naya group sabse kam load wale assistant ko milta hai.
# SAARE assistants limit tak bhar jayein to owner ko DM aata hai (button se naya assistant jod sakte ho).
# Limit badalni ho to .env me ASSISTANT_LOAD_LIMIT=50  (0 = limit/alert band).
LOAD_LIMIT = config._int("ASSISTANT_LOAD_LIMIT", 50)
ALERT_EVERY = 12 * 3600   # limit ke upar rehne par itne seconds baad dobara yaad dilata hai
_alert_on = False
_alert_ts = 0.0

_last_active: dict = {}   # chat_id -> last time music chala / assistant use hua
_locks: dict = {}         # chat_id -> Lock (join aur leave ek saath na ho)
_primary: dict = {}       # chat_id -> admin ka primary (direct) invite link, cache
_watcher = None


def _lock(chat_id: int) -> asyncio.Lock:
    return _locks.setdefault(chat_id, asyncio.Lock())


def _cl(chat_id: int):
    """Is group ke assistant ka pyrogram client."""
    return pool.client_for(chat_id)


def slot_load(idx: int) -> int:
    """Is assistant (slot) ke abhi kitne groups me hone ka hisaab."""
    return sum(1 for c in _joined if pool.idx_for(c) == idx)


def _has_room(slot) -> bool:
    return LOAD_LIMIT <= 0 or slot_load(slot.idx) < LOAD_LIMIT


def pick_slot(chat_id: int):
    """Is group ke liye assistant chuno: pehle wala (agar jagah hai), warna sabse kam load wala jisme jagah ho."""
    alive = pool.alive_slots()
    if not alive:
        return pool.primary
    cur = pool.get(pool.idx_for(chat_id))
    if cur is not None and cur.alive and _has_room(cur):
        return cur
    free = [s for s in alive if _has_room(s)] or alive   # sab bhare hon to bhi service band nahi karte
    return min(free, key=lambda s: (slot_load(s.idx), s.idx))


def _set_assign(chat_id: int, slot):
    if pool.idx_for(chat_id) == slot.idx:
        return
    if slot.idx == 0:
        pool.assign.pop(chat_id, None)
    else:
        pool.assign[chat_id] = slot.idx
    try:
        import database
        _bg(database.assign_del(chat_id) if slot.idx == 0 else database.assign_set(chat_id, slot.idx))
    except Exception:
        pass


def touch(chat_id: int):
    """Idle-clock reset (play start / stream end par)."""
    _last_active[chat_id] = time.time()


def forget(chat_id: int):
    _joined.discard(chat_id)
    _last_active.pop(chat_id, None)


async def _leave(chat_id: int):
    async with _lock(chat_id):
        # lock milne tak koi /play aa gaya ho to chhodna nahi hai
        if state.get(chat_id).active or time.time() - _last_active.get(chat_id, 0) < IDLE_SECONDS:
            return
        try:
            await call_py.leave_call(chat_id)
        except Exception:
            pass
        try:
            await _cl(chat_id).leave_chat(chat_id)
        except UserNotParticipant:
            pass
        except Exception as e:
            print(f"[assistant] idle leave failed in {chat_id}: {e!r} - retry later")
            _last_active[chat_id] = time.time()
            return
        _joined.discard(chat_id)
        _last_active.pop(chat_id, None)
        print(f"[assistant] left idle chat {chat_id}")


async def _sweep_existing():
    """Restart ke baad: assistants jin served groups me pehle se hain, unhe bhi idle-clock par daalo."""
    try:
        import database
        served = set(await database.all_chats(include_inactive=True))
    except Exception as e:
        print(f"[assistant] startup sweep skipped: {e!r}")
        return
    for slot in pool.alive_slots():
        try:
            async for d in slot.client.get_dialogs():
                cid = d.chat.id
                if cid in served and cid not in _joined and pool.idx_for(cid) == slot.idx:
                    _joined.add(cid)
                    _last_active.setdefault(cid, time.time())
        except Exception as e:
            print(f"[assistant] startup sweep skipped for assistant {slot.label}: {e!r}")


def _slot_name(slot) -> str:
    try:
        return html.escape(slot.client.me.first_name or "assistant")
    except Exception:
        return "assistant"


def load_report() -> str:
    """Har assistant ka load, ek-ek line me (alert aur /assistants dono me kaam aata hai)."""
    lines = []
    for s in pool.slots:
        n = slot_load(s.idx)
        st = "" if s.alive else " <emoji id=6264646101173805576>❌</emoji>"
        lim = f"/{LOAD_LIMIT}" if LOAD_LIMIT > 0 else ""
        lines.append(f"{s.label} <b>{_slot_name(s)}</b>{st}: <code>{n}{lim}</code>")
    return "\n".join(lines)


async def _check_load():
    """SAARE assistants limit tak bhar jayein to owner ke DM me alert + 'add assistant' button
    (bot ko owner ne pehle se start kiya hona chahiye)."""
    global _alert_on, _alert_ts
    if LOAD_LIMIT <= 0 or not config.OWNER_ID:
        return
    alive = pool.alive_slots()
    if any(slot_load(s.idx) < int(LOAD_LIMIT * 0.9) for s in alive):
        _alert_on = False  # jagah ban gayi, agli baar phir alert aayega
        return
    if any(_has_room(s) for s in alive):
        return
    if _alert_on and time.time() - _alert_ts < ALERT_EVERY:
        return
    streams = sum(1 for c in list(_joined) if state.get(c).active)
    text = (
        f"<emoji id=6032599579495505044>⚠️</emoji> <b>{sc('assistant load alert')}</b>\n\n"
        f"{load_report()}\n"
        f"{sc('active streams')}: <code>{streams}</code>\n\n"
        f"{sc('all assistants are full. add a new assistant (no restart needed).')}"
    )
    kb = InlineKeyboardMarkup([[btn("add new assistant", "asst:add", style="success")]])
    try:
        await bot.send_message(config.OWNER_ID, text, reply_markup=kb)
        _alert_on = True
        _alert_ts = time.time()
    except Exception as e:
        print(f"[assistant] load alert DM failed: {e!r}")


async def notify_boot_issues():
    """Startup par koi extra assistant start nahi hua to owner ko ek DM."""
    bad = [s for s in pool.slots if not s.alive]
    if not bad or not config.OWNER_ID:
        return
    txt = f"<emoji id=6032599579495505044>⚠️</emoji> <b>{sc('assistant failed to start')}</b>\n\n" + "\n".join(
        f"{s.label}: <code>{html.escape(s.error or 'unknown error')}</code>" for s in bad
    )
    try:
        await bot.send_message(config.OWNER_ID, txt)
    except Exception as e:
        print(f"[assistant] boot-issue DM failed: {e!r}")


async def _idle_loop():
    await _sweep_existing()
    while True:
        await asyncio.sleep(CHECK_EVERY)
        now = time.time()
        try:
            await _check_load()
        except Exception as e:
            print(f"[assistant] load check error: {e!r}")
        for chat_id in list(_joined):
            try:
                if KEEP_FOR_LOGGER and chat_id in LOGGER_CHATS:
                    _last_active[chat_id] = now
                    continue
                if state.get(chat_id).active:
                    _last_active[chat_id] = now
                    continue
                if IDLE_SECONDS > 0 and now - _last_active.setdefault(chat_id, now) >= IDLE_SECONDS:
                    await _leave(chat_id)
            except Exception as e:
                print(f"[assistant] idle check error {chat_id}: {e!r}")


def start_watcher():
    """main.py se (ya pehle /play par) ek baar chalta hai, dobara call karne par kuch nahi karta."""
    global _watcher, _recon
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    if _watcher is None or _watcher.done():
        _watcher = loop.create_task(_idle_loop())
    if _recon is None or _recon.done():
        _recon = loop.create_task(_recon_loop())


# in errors ka matlab: assistant is chat me pakka nahi hai
_NOT_IN = tuple(
    getattr(_pe, n) for n in ("UserNotParticipant", "ChannelPrivate", "ChannelInvalid", "PeerIdInvalid") if hasattr(_pe, n)
)


async def membership(chat_id: int):
    """Assistant ki taraf se asli check. True = member, False = member nahi, None = pata nahi chala (API error)."""
    try:
        m = await _cl(chat_id).get_chat_member(chat_id, "me")
        return m.status not in (ChatMemberStatus.LEFT, ChatMemberStatus.BANNED)
    except _NOT_IN:
        return False
    except Exception as e:
        print(f"[assistant] membership check inconclusive in {chat_id}: {e!r}")
        return None


# ───────────────────────── bot nikala gaya -> assistant bhi nikle ─────────────────────────
# Bot ko group se kick/ban/remove kiya jaye to assistant bhi us group ko chhod deta hai (bekaar load na bane).
# Do raaste: (1) turant — plugin/events.py ka chat_member handler on_bot_removed() bulata hai,
#            (2) backup — har RECHECK_EVERY sec me _recon_loop har joined group me bot ka membership dekhta hai
#                (bot band tha / update miss ho gaya to bhi cleanup ho jata hai). Leave tabhi jab 2 baar lagataar pakka "bot nahi hai".
_BOT_GONE = tuple(getattr(_pe, n) for n in ("UserNotParticipant", "ChannelPrivate") if hasattr(_pe, n))
RECHECK_EVERY = 600
_strikes: dict = {}      # chat_id -> lagataar kitni baar pakka pata chala ki bot group me nahi hai
_removing: set = set()   # jin groups ka cleanup abhi chal raha hai
_recon = None


async def bot_membership(chat_id: int):
    """BOT ki taraf se check. True = bot member hai, False = pakka nahi hai, None = pata nahi chala (API error, kuch mat karo)."""
    try:
        m = await bot.get_chat_member(chat_id, "me")
        return m.status not in (ChatMemberStatus.LEFT, ChatMemberStatus.BANNED)
    except _BOT_GONE:
        return False
    except Exception as e:
        print(f"[assistant] bot membership check inconclusive in {chat_id}: {e!r}")
        return None


async def on_bot_removed(chat_id: int, why: str = "kicked"):
    """Bot group se nikal gaya: stream band, VC se bahar, assistant group se leave, saara cache saaf."""
    if chat_id in _removing:
        return
    _removing.add(chat_id)
    try:
        await asyncio.sleep(2)  # turant wapas add ho gaya ho to chhedna nahi
        if await bot_membership(chat_id) is True:
            _strikes.pop(chat_id, None)
            print(f"[assistant] bot is back in {chat_id}, assistant stays")
            return
        try:  # bot sach me nikal chuka hai: stats/broadcast me ye group ginti se hata do
            import database
            await database.chat_set_inactive(chat_id)
        except Exception as e:
            print(f"[assistant] chat_set_inactive failed for {chat_id}: {e!r}")
        async with _lock(chat_id):
            try:
                from helpers import player
                await asyncio.wait_for(player.finish(chat_id, ""), 25)  # stream/queue/state saaf
            except Exception:
                pass
            try:
                await asyncio.wait_for(call_py.leave_call(chat_id), 15)
            except Exception:
                pass
            left = False
            for _ in range(3):
                try:
                    await _cl(chat_id).leave_chat(chat_id)
                    left = True
                    break
                except UserNotParticipant:
                    left = True
                    break
                except _pe.FloodWait as e:
                    await asyncio.sleep(min(int(getattr(e, "value", 5) or 5), 30) + 1)
                except Exception as e:
                    print(f"[assistant] leave after bot removal failed in {chat_id}: {e!r}")
                    await asyncio.sleep(2)
            if not left:
                print(f"[assistant] could not leave {chat_id} yet - recon loop will retry")
                return
            forget(chat_id)
            _primary.pop(chat_id, None)
            _strikes.pop(chat_id, None)
            LOGGER_CHATS.discard(chat_id)
            if pool.assign.pop(chat_id, None) is not None:  # group-assistant mapping bhi hata do
                try:
                    import database
                    _bg(database.assign_del(chat_id))
                except Exception:
                    pass
            try:
                from helpers import perms
                perms.reload(chat_id)
            except Exception:
                pass
            print(f"[assistant] bot removed from {chat_id} ({why}) -> assistant left too")
    except Exception as e:
        print(f"[assistant] on_bot_removed error {chat_id}: {e!r}")
    finally:
        _removing.discard(chat_id)


async def _recon_loop():
    await asyncio.sleep(120)  # startup ke baad thoda ruko
    while True:
        for chat_id in list(_joined):
            try:
                if chat_id in _removing:
                    continue
                r = await bot_membership(chat_id)
                if r is False:
                    _strikes[chat_id] = _strikes.get(chat_id, 0) + 1
                    if _strikes[chat_id] >= 2:
                        await on_bot_removed(chat_id, "recheck")
                else:
                    _strikes.pop(chat_id, None)  # True ya None -> koi action nahi
            except Exception as e:
                print(f"[assistant] recon error {chat_id}: {e!r}")
            await asyncio.sleep(0.5)  # flood se bachne ke liye dheere dheere
        await asyncio.sleep(RECHECK_EVERY)


async def _primary_link(client, chat_id: int, fresh: bool = False):
    """Bot (admin) ka primary/direct invite link. Naya link NAHI banta, kuch revoke nahi hota.
    (export_chat_invite_link use nahi karte: wo purana primary link revoke kar deta hai.)"""
    if not fresh and chat_id in _primary:
        return _primary[chat_id]
    try:
        chat = await client.get_chat(chat_id)
        link = getattr(chat, "invite_link", None)
        if link:
            _primary[chat_id] = link
            return link
    except Exception as e:
        print(f"[assistant] primary link nahi mila in {chat_id}: {e!r}")
    return None


async def _make_link(client, chat_id: int, fresh: bool = False):
    """Pehle admin ka direct (primary) link; na mile tabhi naya single-use link banata hai.
    Return: (link, temp) — temp=True matlab naya bana tha, join ke baad revoke karna hai."""
    link = await _primary_link(client, chat_id, fresh)
    if link:
        return link, False
    try:
        l = await client.create_chat_invite_link(
            chat_id,
            name="Zoya assistant",
            expire_date=datetime.utcnow() + timedelta(minutes=10),
            member_limit=1,
        )
        return l.invite_link, True
    except ChatAdminRequired:
        raise
    except Exception as e:
        print(f"[assistant] create_chat_invite_link failed: {e!r} — export_chat_invite_link try kar raha hoon")
        return await client.export_chat_invite_link(chat_id), False


async def _approve_pending(client, chat_id: int, user_id: int):
    """Assistant ki pending join request bot se approve karo (bot ko 'invite users' admin haq chahiye).
    Request server pe register hone me 1-2s lag sakte hain, isliye 3 koshish. Return: None = approve ho gayi, warna error text."""
    err = None
    for i in range(3):
        try:
            await client.approve_chat_join_request(chat_id, user_id)
            print(f"[assistant] join request approve ho gayi in {chat_id}")
            return None
        except UserAlreadyParticipant:
            return None
        except Exception as e:
            err = f"{type(e).__name__}: {str(e)[:120]}"
            print(f"[assistant] approve attempt {i + 1} failed in {chat_id}: {err}")
            if type(e).__name__ in ("ChatAdminRequired", "UserNotParticipant", "ChannelPrivate", "ChatWriteForbidden"):
                break  # haq hi nahi -> dobara try bekaar
            await asyncio.sleep(1.2)
    return err


def _pending_text(me, err) -> str:
    who = f"@{html.escape(me.username or str(me.id))}"
    txt = sc("the assistant's join request is pending.") + "\n" + sc("approve it manually in 'join requests':") + f" {who}\n"
    txt += sc("or give me admin with 'add members / invite users' permission so i can approve it myself.")
    if err:
        txt += f"\n<code>{html.escape(err)}</code>"
    return txt


def _bg(coro):
    """Fire-and-forget (error kabhi bahar nahi aata, play ko nahi rokta)."""
    async def _run():
        try:
            await coro
        except Exception:
            pass
    try:
        asyncio.get_running_loop().create_task(_run())
    except RuntimeError:
        coro.close()


async def ensure(client, chat, status_msg):
    """(ok, text, markup). status_msg par 'Inviting assistant' dikhata hai.
    Assistant group me nahi hai (idle me nikal gaya tha) to wapas invite karke join karwata hai."""
    start_watcher()
    # Tez raasta: abhi is group me gaana/call chal raha hai (assistant pakka andar hai) -> koi API call nahi.
    # (Kicked hua to start_track ka retry membership check karke dobara invite kar deta hai.)
    if chat.id in _joined and state.get(chat.id).active:
        touch(chat.id)
        return True, "", None
    t0 = time.monotonic()
    async with _lock(chat.id):
        res = await _ensure(client, chat, status_msg)
        if res[0]:
            touch(chat.id)
        print(f"[assistant] ensure chat={chat.id} ok={res[0]} {time.monotonic() - t0:.2f}s")
        return res


async def _ensure(client, chat, status_msg):
    chat_id = chat.id

    # 1) pehle se member? (har baar asli check, 1 hi API call; common raasta yahin khatam)
    cur = pool.slot_for(chat_id)
    if cur.alive:
        mem = await membership(chat_id)
        if mem is True:
            _joined.add(chat_id)
            return True, "", None
        if mem is None and chat_id in _joined:
            return True, "", None  # check fail hua (API issue), pehle ka pata hai ki member tha
    _joined.discard(chat_id)  # group me nahi hai -> invite karna padega

    # is group ke liye assistant chuno (pehle wala agar jagah hai, warna sabse kam load wala)
    slot = pick_slot(chat_id)
    _set_assign(chat_id, slot)
    me = slot.client.me

    # "hold on" sirf dikhane ke liye hai, uska intezaar nahi karte
    _bg(status_msg.edit_text(await t(chat_id, "hold_on", bot=bot.me.first_name)))

    # 2) banned? + invite link, dono ek saath.
    # Link PUBLIC group me bhi pehle: "approve new members" on ho to username se join sirf *request* banata hai,
    # jabki admin ka banaya link seedha join karata hai (private group wala wahi tareeka).
    ban_task = asyncio.ensure_future(client.get_chat_member(chat_id, me.id))
    link_task = asyncio.ensure_future(_make_link(client, chat_id))
    try:
        member = await ban_task
        if member.status == ChatMemberStatus.BANNED:
            link_task.cancel()
            return False, banned_text(me), banned_markup()
    except Exception:
        pass  # bot admin nahi / status nahi mila -> aage badho

    # 3) join
    last_err = None
    for attempt in range(2):
        link = None
        temp = False
        try:
            try:
                if link_task is not None:
                    link, temp = await link_task  # pehli koshish me already ban chuka hota hai
                    link_task = None
                else:
                    # retry: cached primary link expire/revoke ho gaya ho to fresh lo
                    link, temp = await _make_link(client, chat_id, fresh=True)
                target = link
            except ChatAdminRequired:
                if not chat.username:
                    raise
                target = chat.username  # bot ke paas link banane ka haq nahi -> username se (approval group me request banegi)
                print(f"[assistant] bot link nahi bana sakta in {chat_id} -> username se join")
            pending = False
            try:
                await slot.client.join_chat(target)
            except InviteRequestSent:
                pending = True
            except UserAlreadyParticipant:
                pass
            if pending or await membership(chat_id) is False:
                # join request pending hai (ya join ke turant baad abhi dikha nahi) -> bot se approve karne ki koshish
                approve_err = await _approve_pending(client, chat_id, me.id)
                if await membership(chat_id) is False:
                    for _ in range(3):
                        await asyncio.sleep(1)
                        if await membership(chat_id) is not False:
                            break
                    else:
                        if pending or approve_err:
                            return False, _pending_text(me, approve_err), None
                        raise RuntimeError("join went through but the assistant is still not in the group")
            _joined.add(chat_id)
            if link and temp:  # primary link kabhi revoke nahi karna
                _bg(client.revoke_chat_invite_link(chat_id, link))  # revoke ka intezaar nahi
            return True, "", None
        except ChatAdminRequired:
            return False, sc("make me admin with 'invite users via link' permission, or add the assistant manually:") + f" @{html.escape(me.username or str(me.id))}", None
        except InviteHashExpired as e:
            last_err = e
            _primary.pop(chat_id, None)
            print(f"[assistant] invite hash expired (attempt {attempt + 1}), retrying")
            await asyncio.sleep(1)
            continue
        except Exception as e:
            traceback.print_exc()
            return False, sc("failed to add assistant:") + f" <code>{html.escape(str(e))}</code>\n" + sc("add the assistant manually:") + f" @{html.escape(me.username or str(me.id))}", None

    print(f"[assistant] join failed: {last_err!r}")
    return False, sc("could not add the assistant automatically. please add it to the group manually:") + f" @{html.escape(me.username or str(me.id))}", None


def banned_text(me) -> str:
    return (
        f"{sc('assistant is banned in this chat.')}\n"
        f"{sc('id')}: <code>{me.id}</code>\n"
        f"{sc('name')}: <code>{html.escape(me.first_name or '')}</code>\n"
        f"{sc('please unban the assistant and try again.')}"
    )


def banned_markup():
    return InlineKeyboardMarkup([[btn("unban assistant", "unban_assistant", style="danger")]])
