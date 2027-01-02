# core.py
import inspect
import traceback

import pyrogram.errors
import pyrogram.raw.types
import pyrogram.raw.functions.phone

# --- MONKEY PATCH: Pyrogram(kurigram) + PyTgCalls compatibility ---
if not hasattr(pyrogram.errors, "GroupcallForbidden"):
    pyrogram.errors.GroupcallForbidden = type("GroupcallForbidden", (Exception,), {})
if not hasattr(pyrogram.errors, "GroupcallInvalid"):
    pyrogram.errors.GroupcallInvalid = type("GroupcallInvalid", (Exception,), {})

if not hasattr(pyrogram.raw.types, "InputGroupCallSlug"):
    class InputGroupCallSlug:
        def __init__(self, slug=None):
            self.slug = slug
    pyrogram.raw.types.InputGroupCallSlug = InputGroupCallSlug

if not hasattr(pyrogram.raw.types, "PhoneCallDiscardReasonMigrateConferenceCall"):
    class PhoneCallDiscardReasonMigrateConferenceCall:
        pass
    pyrogram.raw.types.PhoneCallDiscardReasonMigrateConferenceCall = PhoneCallDiscardReasonMigrateConferenceCall

if not hasattr(pyrogram.raw.functions.phone, "CreateConferenceCall"):
    class CreateConferenceCall:
        def __init__(self, call=None, join_as=None, invite_hash=None, public_key=None):
            self.call = call
            self.join_as = join_as
            self.invite_hash = invite_hash
            self.public_key = public_key
    pyrogram.raw.functions.phone.CreateConferenceCall = CreateConferenceCall

if not hasattr(pyrogram.raw.functions.phone, "GetGroupCallChainBlocks"):
    class GetGroupCallChainBlocks:
        def __init__(self, call=None, sub_peer=None, offset=0, limit=1000):
            self.call = call
            self.sub_peer = sub_peer
            self.offset = offset
            self.limit = limit
    pyrogram.raw.functions.phone.GetGroupCallChainBlocks = GetGroupCallChainBlocks
# --- END MONKEY PATCH ---

from pyrogram import Client
from pyrogram.enums import ParseMode
from pytgcalls import PyTgCalls

import config

# Bot client — saare plugins plugin/ folder se load hote hain
bot = Client(
    "ZoyaMusicBot",
    api_id=config.API_ID,
    api_hash=config.API_HASH,
    bot_token=config.BOT_TOKEN,
    parse_mode=ParseMode.HTML,
    plugins=dict(root="plugin"),
    workers=100,  # slow /play ke peeche /skip, /ping line me na phasein
)

# Assistant #1 (userbot) — voice chat me yahi stream karta hai (.env ka STRING_SESSION)
userbot = Client(
    "ZoyaUserbot",
    api_id=config.API_ID,
    api_hash=config.API_HASH,
    session_string=config.STRING_SESSION,
    parse_mode=ParseMode.HTML,
)

_calls0 = PyTgCalls(userbot)


# ═════════════════════════ multi-assistant pool ═════════════════════════
# Assistant #1 upar wala `userbot` hai. Aur assistants bot ke DM me /addassistant se jodte hain (session DB me save
# hota hai) aur bot ke chalte-chalte live start ho jate hain — restart ki zarurat nahi.
# Har group ka ek hi assistant hota hai (pool.assign: chat_id -> slot idx). Mapping na ho to assistant #1.
class Slot:
    def __init__(self, idx, client, calls, alive=True):
        self.idx = idx            # 0 = pehla assistant (.env), 1.. = DM se jode hue
        self.client = client      # pyrogram Client (userbot)
        self.calls = calls        # PyTgCalls
        self.alive = alive        # False = start nahi hua / session kharab
        self.error = ""

    @property
    def label(self) -> str:
        return f"#{self.idx + 1}"


class _Pool:
    def __init__(self):
        self.slots = []
        self.assign = {}          # chat_id -> slot idx (sirf jab idx != 0 ho, ya DB se load hua ho)
        self._cbs = []            # naya slot judne par chalne wale callbacks (handlers lagane ke liye)

    def add(self, slot):
        self.slots = [s for s in self.slots if s.idx != slot.idx] + [slot]
        self.slots.sort(key=lambda s: s.idx)
        for cb in list(self._cbs):
            try:
                cb(slot)
            except Exception:
                traceback.print_exc()

    def on_slot_added(self, cb):
        """cb(slot): abhi ke har slot par aur aage judne wale har naye slot par (start hone se PEHLE) chalega."""
        self._cbs.append(cb)
        for s in list(self.slots):
            try:
                cb(s)
            except Exception:
                traceback.print_exc()

    @property
    def primary(self):
        return self.slots[0]

    def get(self, idx):
        for s in self.slots:
            if s.idx == idx:
                return s
        return None

    def idx_for(self, chat_id) -> int:
        return self.assign.get(chat_id, 0)

    def slot_for(self, chat_id):
        return self.get(self.idx_for(chat_id)) or self.slots[0]

    def client_for(self, chat_id):
        return self.slot_for(chat_id).client

    def calls_for(self, chat_id):
        return self.slot_for(chat_id).calls

    def alive_slots(self):
        return [s for s in self.slots if s.alive]

    async def stop_all(self):
        for s in list(self.slots):
            try:
                if s.idx != 0 and s.alive:
                    await s.client.stop()
            except Exception:
                pass


class _CallRouter:
    """Purane `call_py` jaisa hi dikhta hai (player/admin/events code ko chhedna nahi pada),
    par har call chat_id dekh ke us group ke assistant ke PyTgCalls ko bhejta hai."""

    def __init__(self, pool):
        self._pool = pool
        self._handlers = []

    def _calls(self, chat_id):
        return self._pool.calls_for(chat_id)

    async def play(self, chat_id, *a, **kw):
        return await self._calls(chat_id).play(chat_id, *a, **kw)

    async def leave_call(self, chat_id, *a, **kw):
        return await self._calls(chat_id).leave_call(chat_id, *a, **kw)

    async def pause(self, chat_id, *a, **kw):
        return await self._calls(chat_id).pause(chat_id, *a, **kw)

    async def resume(self, chat_id, *a, **kw):
        return await self._calls(chat_id).resume(chat_id, *a, **kw)

    def on_update(self, flt=None):
        """@call_py.on_update(filter) — handler har assistant (abhi ke aur aage ke) par lag jata hai."""
        def deco(func):
            self._handlers.append((flt, func))
            for s in list(self._pool.slots):
                self._attach_one(s, flt, func)
            return func
        return deco

    @staticmethod
    def _attach_one(slot, flt, func):
        try:
            (slot.calls.on_update(flt) if flt is not None else slot.calls.on_update())(func)
        except Exception:
            traceback.print_exc()

    def attach_all(self, slot):
        for flt, func in list(self._handlers):
            self._attach_one(slot, flt, func)

    async def start(self):
        """Sirf assistant #1 (baaki start_slot() se start hote hain)."""
        await self._pool.primary.calls.start()

    @property
    def ping(self):
        return self._pool.primary.calls.ping

    def __getattr__(self, name):
        # baaki sab (jaise played_time) — chat_id pehla argument ho to us group ke assistant ko bhejo
        if name.startswith("_"):
            raise AttributeError(name)
        base = getattr(self._pool.primary.calls, name)
        if not inspect.iscoroutinefunction(base):
            return base

        async def _w(*a, **kw):
            target = self._pool.calls_for(a[0]) if a and isinstance(a[0], int) else self._pool.primary.calls
            return await getattr(target, name)(*a, **kw)
        return _w


pool = _Pool()
call_py = _CallRouter(pool)
pool.add(Slot(0, userbot, _calls0, True))


async def start_slot(doc) -> "Slot":
    """DB ke doc se ek extra assistant start karo (bot chalte-chalte). Fail ho to slot.alive=False (bot nahi girta)."""
    idx = int(doc["_id"])
    client = Client(
        f"ZoyaAssistant{idx}",
        api_id=int(doc.get("api_id") or config.API_ID),
        api_hash=doc.get("api_hash") or config.API_HASH,
        session_string=doc["session"],
        in_memory=True,
        parse_mode=ParseMode.HTML,
    )
    calls = PyTgCalls(client)
    slot = Slot(idx, client, calls, alive=False)
    pool.add(slot)            # vclogger wagairah ke raw handlers yahin lagte hain
    call_py.attach_all(slot)  # stream-end / call-closed handlers
    try:
        await client.start()
        await calls.start()
        slot.alive = True
        print(f"✅ Assistant {slot.label} started: {client.me.first_name} ({client.me.id})")
    except Exception as e:
        slot.error = f"{type(e).__name__}: {str(e)[:150]}"
        print(f"⚠️ Assistant {slot.label} start nahi hua: {slot.error}")
        try:
            await client.stop()
        except Exception:
            pass
    return slot


async def load_extra_assistants():
    """Startup par: DB me jitne extra assistants save hain sab start karo + group->assistant mapping load karo."""
    import database
    try:
        for k, v in (await database.assign_all()).items():
            pool.assign[int(k)] = int(v)
    except Exception as e:
        print(f"⚠️ assistant map load error: {e!r}")
    try:
        docs = await database.assist_all()
    except Exception as e:
        print(f"⚠️ assistants load error: {e!r}")
        docs = []
    for d in sorted(docs, key=lambda x: int(x["_id"])):
        await start_slot(d)
    print(f"✅ Assistants ready: {len(pool.alive_slots())}/{len(pool.slots)}")
