# helpers/strings.py — /lang (English + Hinglish). Static text Zoya small-caps font me aata hai.
import re

import database
from helpers.fonts import sc

S = {
    "en": {
        "searching": "<emoji id=5258274739041883702>🔍</emoji> Picking the right track...",
        "hold_on": "<emoji id=5454074580010295588>⏳</emoji> Hold on a moment...\n\n<emoji id=5258093637450866522>🤖</emoji> Inviting {bot} assistant to your chat.",
        "usage_play": "<emoji id=5870609858520158157>ℹ️</emoji> Usage: <code>/play [song title, artist or link]</code>\n\n<emoji id=5989830505615331276>🎵</emoji> Supported Platforms:\nYouTube • Spotify",
        "not_found": "<emoji id=6264646101173805576>❌</emoji> Could not find the track. Try another query.",
        "too_long": "<emoji id=6264646101173805576>❌</emoji> This track is longer than the allowed limit ({mins} min).",
        "admins_only": "<emoji id=6264646101173805576>❌</emoji> Only admins and authorized users can use this command.",
        "no_vc": "<emoji id=6264646101173805576>❌</emoji> No active voice chat found. Start a voice chat / video chat in this group first.",
        "muted": "<emoji id=6264646101173805576>❌</emoji> The assistant is muted in the voice chat. Unmute it and try again.",
        "play_err": "<emoji id=6264646101173805576>❌</emoji> Playback error: {err}",
        "added": "<emoji id=6030331707914198624>✅</emoji> Added to queue at #{pos}\n\nTitle: {title}\nDuration: {dur}\nRequested by: {user}",
        "added_many": "<emoji id=6030331707914198624>✅</emoji> Added {n} tracks to queue.",
        "queue_full": "<emoji id=6264646101173805576>❌</emoji> Queue is full ({limit} tracks).",
        "nothing": "<emoji id=5870609858520158157>ℹ️</emoji> The bot isn't currently streaming on voice chat.",
        "paused": "<emoji id=5870681133502435302>⏸</emoji> Stream paused by {user}.",
        "resumed": "<emoji id=5870921127685001066>▶️</emoji> Stream resumed by {user}.",
        "already_paused": "<emoji id=6264646101173805576>❌</emoji> Stream is already paused.",
        "not_paused": "<emoji id=6264646101173805576>❌</emoji> Stream is not paused.",
        "skipped": "<emoji id=6030483861425627285>⏭</emoji> Skipped by {user}.",
        "stopped": "<emoji id=5778335621491723621>⏹</emoji> Stopped by {user}.",
        "seek_ok": "<emoji id=5775981206319402773>⏩</emoji> Seeked to {pos} by {user}.",
        "seek_bad": "<emoji id=6264646101173805576>❌</emoji> You can't seek that far. Current track length is {dur}.",
        "seek_usage": "<emoji id=6264646101173805576>❌</emoji> Usage: /{cmd} [seconds]",
        "loop_set": "<emoji id=5839200986022812209>🔁</emoji> Current song will repeat {n} more time(s).",
        "loop_off": "<emoji id=5839200986022812209>🔁</emoji> Loop disabled.",
        "loop_usage": "<emoji id=6264646101173805576>❌</emoji> Usage: /loop [1-10] (0 = off)",
        "shuffled": "<emoji id=5974582963692637085>🔀</emoji> Queue shuffled.",
        "shuffle_need": "<emoji id=6264646101173805576>❌</emoji> Need at least 2 songs in the queue to shuffle.",
        "autoplay_on": "<emoji id=4936290451134089314>♾</emoji> Autoplay enabled — I'll find related tracks when the queue ends.",
        "autoplay_off": "<emoji id=4936290451134089314>♾</emoji> Autoplay disabled.",
        "ended_queue": "Queue finished.",
        "ended_stop": "Stopped by {user}.",
        "ended_kick": "I was removed from the voice chat.",
        "ended_closed": "The voice chat was closed.",
        "ended_left": "I left the voice chat because I was muted.",
        "group_only": "<emoji id=6264646101173805576>❌</emoji> This command works only in groups.",
    },
}

_TOKEN = re.compile(r"(\{\w+\}|<[^>]+>)")


async def get_lang(chat_id: int) -> str:
    return "en"  # language option hata diya — sirf English


def render(lang: str, key: str, **kw) -> str:
    text = S.get(lang, S["en"]).get(key) or S["en"][key]
    out = []
    in_code = False
    for part in _TOKEN.split(text):
        if part.startswith("{") and part.endswith("}"):
            out.append(str(kw.get(part[1:-1], "")))
        elif part.startswith("<"):
            in_code = part == "<code>" or (in_code and part != "</code>")
            out.append(part)
        else:
            out.append(part if in_code else sc(part))
    return "".join(out)


async def t(chat_id: int, key: str, **kw) -> str:
    return render(await get_lang(chat_id), key, **kw)
