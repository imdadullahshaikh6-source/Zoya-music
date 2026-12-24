# helpers/recommend.py — /recommend: current gaane ke hisaab se 6 gaane (3 same vibe + 3 fresh)
#
# Flow:
#   /recommend  -> "finding 6 recommendations..." message (close button ke saath)
#               -> wahi message edit hoke list + buttons ban jata hai (2 buttons ek line me)
#   same vibe  (blue)  : current gaane ka mood match + same artist ko bonus
#   fresh      (green) : mood ulta nahi, par alag artist / adjacent genre; storage channel me jo gaane nahi
#                        hain unko bonus (autoplay jaisa) taaki storage bhi badhe
#   Gaane autopick.py ke filters se guzarte hain: junk / duplicate / bahut lamba-chhota => skip.
#   Sirf wahi banda pick kar sakta hai jisne /recommend chalaya (plugin/recommend.py me check hota hai).
import asyncio
import copy
import random
import time
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set, Tuple

from pyrogram.types import InlineKeyboardMarkup

import config
import state
from core import bot
from helpers import autopick, player
from helpers.buttons import btn
from helpers.fonts import fmt_time, sc
from state import Track

SAME_N = 3          # same genre / vibe
FRESH_N = 3         # fresh / adjacent genre
TOTAL = SAME_N + FRESH_N
TTL = 600           # itne second baad message apne aap hat jata hai
COOLDOWN = 10       # ek chat me do /recommend ke beech kam se kam itne second
CHAN_CAP = 2        # ek hi channel / artist ke 6 me se zyada se zyada itne gaane
LABEL_MAX = 22      # button ke text ki max lambai


@dataclass
class Session:
    owner_id: int
    owner_html: str
    msg_id: int = 0
    base_title: str = ""
    choices: List[Track] = field(default_factory=list)
    same_n: int = 0
    added: Set[int] = field(default_factory=set)
    seen: Set[str] = field(default_factory=set)   # pehle dikhaye gaane (New 6 Picks me repeat na ho)
    busy: bool = True
    ts: float = field(default_factory=time.time)


sessions: Dict[int, Session] = {}   # chat_id -> Session
last_run: Dict[int, float] = {}     # chat_id -> last /recommend ka time
_tasks: set = set()


# ───────────────────────── gaane chunna ─────────────────────────
def _to_track(c: dict) -> Track:
    vid = c["id"]
    return Track(
        title=c.get("title") or "Unknown",
        duration=int(c.get("duration") or 0),
        thumb=f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg",
        webpage=f"https://www.youtube.com/watch?v={vid}",
        vid=vid,
        channel=c.get("channel") or "",
        video=False,
    )


def _take(ranked: list, n: int, toks: list, chans: dict, cap: int) -> list:
    """ranked list me se n gaane: same gaane ka doosra upload nahi, aur ek channel se cap se zyada nahi."""
    out = []
    for c in ranked:
        if len(out) >= n:
            break
        tk = autopick.tokens(c["title"], c["channel"])
        if any(autopick.same_song(tk, old) for old in toks):
            continue
        ch = (c["channel"] or "").lower()
        if ch and chans.get(ch, 0) >= cap:
            continue
        out.append(c)
        toks.append(tk)
        chans[ch] = chans.get(ch, 0) + 1
    return out


async def curate(chat_id: int, exclude: set) -> Optional[Tuple[List[Track], int]]:
    """Returns (tracks, same_count) ya None. Pehle same_count gaane 'same vibe' ke hain, baaki 'fresh'."""
    st = state.get(chat_id)
    cur = st.current
    if cur is None:
        return None

    skip = set(exclude) | set(st.history or ()) | {q.vid for q in st.queue if q.vid}
    if cur.vid:
        skip.add(cur.vid)
    extra = [autopick.tokens(q.title) for q in st.queue]
    extra.append(autopick.tokens(cur.title, cur.channel))  # abhi wala gaana bhi repeat na ho

    try:
        cands = await autopick._candidates(cur)
    except Exception as e:
        print(f"[recommend] candidates failed: {e!r}")
        cands = []

    def usable(lst):
        seen_ids, out = set(), []
        for c in lst:
            if c["id"] in skip or c["id"] in seen_ids:
                continue
            if autopick._ok(chat_id, extra, c["title"], c["channel"], c["duration"]):
                seen_ids.add(c["id"])
                out.append(c)
        return out

    pool = usable(cands)
    if len(pool) < TOTAL + 3:  # kam pade to same artist ki search se bharo
        q = (cur.channel or "").strip() or " ".join(autopick.tokens(cur.title)[:3])
        if q:
            try:
                more = await asyncio.wait_for(asyncio.to_thread(autopick._flat, f"ytsearch20:{q} songs", 20), 15)
                pool = usable(cands + more)
            except Exception as e:
                print(f"[recommend] artist search failed: {e!r}")
    if not pool:
        return None

    cur_mood = autopick.mood(cur.title, cur.channel)
    cur_chan = (cur.channel or "").lower()
    cached = await autopick._cached_ids([c["id"] for c in pool])
    pos = {c["id"]: i for i, c in enumerate(pool)}

    def mood_pts(c, good, bad):
        m = autopick.mood(c["title"], c["channel"])
        if cur_mood and m:
            return good if m == cur_mood else -bad
        return 0.0

    def same_score(c):
        s = -0.1 * pos[c["id"]] + random.uniform(0, 0.4) + mood_pts(c, 3, 4)
        if cur_chan and c["channel"] and c["channel"].lower() == cur_chan:
            s += 1.5
        if c["id"] in cached:
            s += 0.3
        return s

    toks: list = []
    chans: dict = {}
    same = _take(sorted(pool, key=same_score, reverse=True), SAME_N, toks, chans, CHAN_CAP)
    taken = {c["id"] for c in same}
    same_chans = {(c["channel"] or "").lower() for c in same}

    def fresh_score(c):
        ch = (c["channel"] or "").lower()
        s = 0.05 * min(pos[c["id"]], 30) + random.uniform(0, 0.8) + mood_pts(c, 1, 4)
        if c["id"] not in cached:
            s += autopick.NEW_BONUS
        if ch and ch != cur_chan:
            s += 1.5
        if ch and ch not in same_chans:
            s += 1.0
        return s

    rest = [c for c in pool if c["id"] not in taken]
    need = TOTAL - len(same)
    fresh = _take(sorted(rest, key=fresh_score, reverse=True), need, toks, chans, CHAN_CAP)
    if len(same) + len(fresh) < TOTAL:  # abhi bhi kam: channel cap hata ke bharo
        left = [c for c in rest if c not in fresh]
        fresh += _take(sorted(left, key=fresh_score, reverse=True), TOTAL - len(same) - len(fresh), toks, chans, 99)

    picks = same + fresh
    if not picks:
        return None
    print(f"[recommend] chat={chat_id} mood={cur_mood} pool={len(pool)} same={len(same)} fresh={len(fresh)}")
    return [_to_track(c) for c in picks], len(same)


# ───────────────────────── message + buttons ─────────────────────────
def loading_text() -> str:
    return (
        f"<emoji id=5292226786229236118>✨</emoji> <b>{sc('finding 6 recommendations')}</b>\n"
        f"{sc('curating 3 same-genre and 3 fresh-genre tracks...')}"
    )


def loading_kb(chat_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[btn("close", f"rc:close:{chat_id}", style="danger")]])


def error_kb(chat_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [btn(f"new {TOTAL} picks", f"rc:new:{chat_id}", style="primary")],
            [btn("close", f"rc:close:{chat_id}", style="danger")],
        ]
    )


def _line(i: int, tr: Track) -> str:
    dur = fmt_time(tr.duration) if tr.duration else "--"
    return f"{i + 1}. {player.esc(player.short_title(tr.title))} ({dur})"


def render(sess: Session) -> str:
    n = len(sess.choices)
    same = [_line(i, tr) for i, tr in enumerate(sess.choices[: sess.same_n])]
    fresh = [_line(i, tr) for i, tr in enumerate(sess.choices) if i >= sess.same_n]
    body = f"<emoji id=5292226786229236118>✨</emoji> <b>{sc('curated')} {n} {sc('tracks')}</b>"
    if same:
        body += f"\n<emoji id=5260424249914435335>🎶</emoji> <b>{sc('same genre / vibe')}</b>\n" + "\n".join(same)
    if fresh:
        body += f"\n\n<emoji id=5334665104677941170>🔥</emoji> <b>{sc('fresh / adjacent genre')}</b>\n" + "\n".join(fresh)
    return (
        f"<emoji id=5292226786229236118>✨</emoji> <b>{sc('recommendations')}</b>\n"
        f"{sc('based on')} <b>{player.esc(player.short_title(sess.base_title))}</b>\n"
        f"{sc('requested by')} {sess.owner_html} - {sc('pick a track to add it.')}\n\n"
        f"<blockquote>{body}</blockquote>"
    )


def keyboard(chat_id: int, sess: Session) -> InlineKeyboardMarkup:
    btns = []
    for i, tr in enumerate(sess.choices):
        if i in sess.added:
            btns.append(btn(f"{i + 1}. added", "rc:noop"))
            continue
        label = f"{i + 1}. {player.short_title(tr.title)}"
        if len(label) > LABEL_MAX:
            label = label[: LABEL_MAX - 1].rstrip() + "…"
        btns.append(btn(label, f"rc:pick:{chat_id}:{i}", style="primary" if i < sess.same_n else "success", raw=True))
    rows = [btns[i : i + 2] for i in range(0, len(btns), 2)]  # ek line me 2 gaane
    last = []
    left = len(sess.choices) - len(sess.added)
    if left > 0:
        last.append(btn(f"add all {left}", f"rc:all:{chat_id}", style="success"))
    last.append(btn(f"new {TOTAL} picks", f"rc:new:{chat_id}", style="primary"))
    rows.append(last)
    rows.append([btn("close", f"rc:close:{chat_id}", style="danger")])
    return InlineKeyboardMarkup(rows)


async def _edit(chat_id: int, sess: Session, text: str, kb) -> None:
    try:
        await bot.edit_message_text(chat_id, sess.msg_id, text, reply_markup=kb, **player.NOPREV)
    except Exception as e:
        print(f"[recommend] edit failed: {e!r}")


async def update_keyboard(chat_id: int, sess: Session) -> None:
    try:
        await bot.edit_message_reply_markup(chat_id, sess.msg_id, keyboard(chat_id, sess))
    except Exception as e:
        print(f"[recommend] keyboard edit failed: {e!r}")


async def delete_message(chat_id: int, msg_id: int) -> None:
    try:
        await bot.delete_messages(chat_id, msg_id)
    except Exception:
        pass


def _schedule_expiry(chat_id: int, sess: Session) -> None:
    async def _job():
        await asyncio.sleep(TTL)
        if sessions.get(chat_id) is sess and not sess.busy and time.time() - sess.ts >= TTL - 1:
            sessions.pop(chat_id, None)
            await delete_message(chat_id, sess.msg_id)

    task = asyncio.ensure_future(_job())
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


async def run(chat_id: int, sess: Session) -> None:
    """Loading message ko result me badalta hai. Chalte waqt sess.busy=True (buttons ignore hote hain)."""
    sess.busy = True
    try:
        st = state.get(chat_id)
        if not st.active:
            from helpers.strings import t

            sessions.pop(chat_id, None)
            return await _edit(chat_id, sess, await t(chat_id, "nothing"), loading_kb(chat_id))
        sess.base_title = st.current.title
        try:
            res = await asyncio.wait_for(curate(chat_id, sess.seen), 70)
        except Exception as e:
            print(f"[recommend] curate failed: {e!r}")
            res = None
        if sessions.get(chat_id) is not sess:  # beech me close / naya /recommend ho gaya
            return
        if not res:
            return await _edit(
                chat_id, sess, f"<emoji id=6264646101173805576>❌</emoji> {sc('could not find good recommendations right now. try again in a bit.')}", error_kb(chat_id)
            )
        tracks, same_n = res
        sess.choices, sess.same_n, sess.added = tracks, same_n, set()
        sess.seen |= {x.vid for x in tracks}
        if len(sess.seen) > 80:
            sess.seen = {x.vid for x in tracks}
        sess.ts = time.time()
        await _edit(chat_id, sess, render(sess), keyboard(chat_id, sess))
        _schedule_expiry(chat_id, sess)
    finally:
        sess.busy = False


# ───────────────────────── queue me daalna ─────────────────────────
def enqueue(chat_id: int, track: Track, user) -> Tuple[str, Optional[Track], int]:
    """Returns (status, track, position). status: ok | idle | dup | full"""
    st = state.get(chat_id)
    if not st.active:
        return "idle", None, 0
    if (st.current and st.current.vid == track.vid) or any(q.vid == track.vid for q in st.queue):
        return "dup", None, 0
    if len(st.queue) >= config.QUEUE_LIMIT:
        return "full", None, 0
    tr = copy.copy(track)
    tr.requester = player.mention(user)
    tr.requester_id = user.id if user else 0
    st.queue.append(tr)
    player._warm_api([tr])
    return "ok", tr, len(st.queue)


async def announce_added(chat_id: int, tr: Track, pos: int) -> None:
    """/play jaisa 'added to queue' message + play now button."""
    from helpers.strings import t

    kb = InlineKeyboardMarkup([[btn("play now", f"pl:now:{chat_id}:{player.register_queued(tr)}", style="primary")]])
    text = await t(
        chat_id,
        "added",
        pos=pos,
        title=player.link_title(tr),
        dur=fmt_time(tr.duration) if tr.duration else "--",
        user=tr.requester,
    )
    try:
        await bot.send_message(chat_id, text, reply_markup=kb, **player.NOPREV)
    except Exception as e:
        print(f"[recommend] announce failed: {e!r}")
