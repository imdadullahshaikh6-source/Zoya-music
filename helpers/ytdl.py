# helpers/ytdl.py — YouTube / link resolver (yt-dlp, blocking calls thread me chalte hain)
import asyncio
import os
import re
import shutil
import time
from typing import List, Optional

import yt_dlp

import config
from state import Track

YT_RE = re.compile(r"(youtube\.com|youtu\.be|music\.youtube\.com)", re.I)
URL_RE = re.compile(r"^https?://", re.I)

AUDIO_FMT = "bestaudio/best"
VIDEO_FMT = "bestvideo[height<=720]+bestaudio/best[height<=720]/best"
STALE_AFTER = 1200  # stream url 20 min baad dubara resolve


def _opts(use_cookies: bool = True, **extra):
    o = {
        "socket_timeout": 20,
        "retries": 3,
        "fragment_retries": 3,
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "nocheckcertificate": True,
        "geo_bypass": True,
        "skip_download": True,
    }
    if use_cookies and config.COOKIES_FILE and os.path.isfile(config.COOKIES_FILE):
        o["cookiefile"] = config.COOKIES_FILE
    # naya yt-dlp YouTube ke liye JS runtime (deno/node) maangta hai, warna formats nahi milte
    for rt in ("deno", "node", "bun"):
        if shutil.which(rt):
            o["js_runtimes"] = {rt: {}}
            o["remote_components"] = ["ejs:github"]
            break
    o.update(extra)
    return o


def _formats(info: dict, video: bool):
    """(video/main url, audio url, headers)"""
    if video:
        rf = info.get("requested_formats") or []
        vf = next((f for f in rf if f.get("vcodec") not in (None, "none")), None)
        af = next(
            (f for f in rf if f.get("vcodec") in (None, "none") and f.get("acodec") not in (None, "none")),
            None,
        )
        if vf and af:
            return vf["url"], af["url"], vf.get("http_headers")
    return info.get("url"), None, info.get("http_headers")


def _fill(track: Track, info: dict, video: bool) -> Track:
    url, audio, headers = _formats(info, video)
    if not url:
        raise RuntimeError("stream url nahi mila")
    track.title = info.get("title") or track.title
    track.duration = int(info.get("duration") or track.duration or 0)
    track.thumb = info.get("thumbnail") or track.thumb
    track.webpage = info.get("webpage_url") or track.webpage
    track.vid = info.get("id") or track.vid
    track.channel = info.get("uploader") or info.get("channel") or track.channel
    track.stream_url, track.audio_url, track.headers = url, audio, headers
    track.video = video
    track.resolved_at = time.time()
    return track


def _has_cookies() -> bool:
    return bool(config.COOKIES_FILE and os.path.isfile(config.COOKIES_FILE))


def _run(target: str, video: bool, fmt: Optional[str] = None, **extra) -> dict:
    fmt = fmt or (VIDEO_FMT if video else AUDIO_FMT)
    with yt_dlp.YoutubeDL(_opts(format=fmt, **extra)) as ydl:
        return ydl.extract_info(target, download=False)


# (extractor_args, format) combos — ek fail ho to agla try hota hai.
# NOTE: default player_js_variant ("main") me solver crash ho raha tha
# (a.addOnDisposeCallback is not a function), isliye tv/es6/phone variants pehle try hote hain.
def _attempts(video: bool):
    main = VIDEO_FMT if video else AUDIO_FMT
    loose = "best[height<=720]/best" if video else "bestaudio/best"

    def yt(variant=None, clients=None):
        d = {}
        if variant:
            d["player_js_variant"] = [variant]
        if clients:
            d["player_client"] = list(clients)
        return {"extractor_args": {"youtube": d}}

    # Naye yt-dlp me tv/es6/phone variants KeyError dete hain (har attempt ~1.7s barbaad) aur default variant chal jata hai.
    # Isliye default pehle (audio me wahi combo jo live logs me chala), baaki sirf fallback. Video me AV1 se bachne ke liye
    # strict format pehle.
    first = [({}, main), ({}, loose)] if video else [({}, loose), ({}, main)]
    allx = first + [
        (yt("tv"), main),
        (yt("es6"), main),
        (yt("phone"), loose),
        (yt("tv", ("tv", "web_safari")), main),
        (yt("tv", ("android_vr",)), loose),
    ]
    out = []
    for a in allx:  # audio me main == loose hota hai -> same attempt do baar nahi
        if a not in out:
            out.append(a)
    return out


# Jo attempt (index) pichli baar chala wahi agli baar sabse pehle try hota hai: kal YouTube/yt-dlp badle to bot khud
# naya chalne wala combo dhundh ke usi pe tik jata hai, har play pe 5-6 fail attempts ka time nahi lagta.
_last_ok = {False: 0, True: 0}


def _search_entry(q: str) -> dict:
    """Search ko ek hi baar karo; pehla result (id, title, duration, channel...) lautao."""
    # Search ko login cookies ki zarurat nahi -> pehle bina cookies (account par kam bojh, cookies kam marti hain).
    # Fail ho tabhi cookies ke saath dobara.
    try:
        with yt_dlp.YoutubeDL(_opts(use_cookies=False, extract_flat=True)) as ydl:
            info = ydl.extract_info(f"ytsearch1:{q}", download=False)
    except Exception as e:
        print(f"[ytdl] search bina cookies fail ({str(e)[:100]}) -> cookies ke saath")
        with yt_dlp.YoutubeDL(_opts(extract_flat=True)) as ydl:
            info = ydl.extract_info(f"ytsearch1:{q}", download=False)
    entries = [e for e in (info.get("entries") or []) if e]
    if not entries:
        raise RuntimeError("koi result nahi mila")
    return entries[0]


def _entry_url(e: dict) -> str:
    u = e.get("url") or ""
    if u.startswith("http"):
        return u
    return f"https://www.youtube.com/watch?v={e.get('id')}"


def _search_url(q: str) -> str:
    """Search ko ek hi baar karo, phir seedha video URL pe retry chalao."""
    return _entry_url(_search_entry(q))


def _extract(target: str, video: bool) -> dict:
    if not URL_RE.match(target):
        target = _search_url(target)

    last = None
    atts = _attempts(video)
    start = _last_ok.get(video, 0)
    order = ([start] if 0 <= start < len(atts) else []) + [i for i in range(len(atts)) if i != start]
    for i in order:
        extra, fmt = atts[i]
        try:
            info = _run(target, video, fmt=fmt, **extra)
            if _last_ok.get(video) != i:
                print(f"[ytdl] attempt {i + 1} chala -> ab ye sabse pehle try hoga")
            _last_ok[video] = i
            break
        except Exception as e:
            last = e
            print(f"[ytdl] attempt {i + 1} fail: {str(e)[:150]}")
    else:
        if last and "Sign in" in str(last) and not _has_cookies():
            print("[ytdl] bot-check: cookies.txt daalo (COOKIES_FILE)")
        raise last

    if info and "entries" in info:
        entries = [e for e in info["entries"] if e]
        if not entries:
            raise RuntimeError("koi result nahi mila")
        info = entries[0]
    if not info:
        raise RuntimeError("koi result nahi mila")
    return info


# ───────────────────────── fast path (cached gaane: poori extraction skip) ─────────────────────────
# Gaana storage cache me hai to uska stream URL bekaar hai (file cache se aati hai). Isliye:
#   * search ka result (title/duration/channel/thumb) seedha use karo,
#   * ya DB ke song record (title/duration) se Track banao,
#   * naam -> video id yaad rakho (query cache) taaki wahi naam dobara aaye to search bhi na ho.
# Kuch bhi kam pad jaye (duration nahi, DB me nahi...) to purana poora rasta chalta hai — koi gaana fail nahi hota.
_VID_RE = re.compile(r"(?:v=|youtu\.be/|shorts/|embed/)([A-Za-z0-9_-]{11})")
_QMEM: dict = {}
_QMEM_MAX = 3000
_QTTL = 30 * 86400


def _qkey(q: str) -> str:
    return re.sub(r"\s+", " ", (q or "").lower().strip())[:200]


def _thumb_of(e: dict, vid: str) -> str:
    th = e.get("thumbnails") or []
    if th:
        best = max(th, key=lambda x: (x.get("height") or 0) * (x.get("width") or 0) or (x.get("height") or 0))
        if best.get("url"):
            return best["url"]
    return e.get("thumbnail") or f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg"


def _meta_from_entry(e: dict) -> Optional[dict]:
    vid = str(e.get("id") or "")
    if not re.fullmatch(r"[A-Za-z0-9_-]{11}", vid):
        return None
    dur = int(e.get("duration") or 0)
    title = e.get("title") or ""
    if not dur or not title:
        return None
    return {
        "vid": vid, "title": title, "duration": dur,
        "channel": e.get("channel") or e.get("uploader") or "",
        "thumb": _thumb_of(e, vid), "ts": int(time.time()),
    }


async def _qget(key: str) -> Optional[dict]:
    import database
    d = _QMEM.get(key)
    if d is None:
        try:
            d = await database.qcache_get(key)
        except Exception:
            d = None
        if d:
            _QMEM[key] = d
    if d and time.time() - d.get("ts", 0) < _QTTL:
        return d
    return None


async def _qput(key: str, meta: dict):
    import database
    _QMEM[key] = meta
    while len(_QMEM) > _QMEM_MAX:
        _QMEM.pop(next(iter(_QMEM)))
    try:
        await database.qcache_put(key, meta)
    except Exception as e:
        print(f"[ytdl] query cache save fail: {e!r}")


def _track_from_meta(query: str, m: dict) -> Track:
    return Track(
        query=query, title=m["title"], duration=int(m["duration"]), thumb=m.get("thumb") or "",
        webpage=f"https://www.youtube.com/watch?v={m['vid']}", vid=m["vid"], channel=m.get("channel") or "",
        video=False, resolved_at=0.0,
    )


async def _fast_track(query: str) -> Optional[Track]:
    """Audio ke liye: cached gaana ho to bina yt-dlp extraction ke Track. Warna None (purana raasta)."""
    import database
    t0 = time.monotonic()
    vm = _VID_RE.search(query) if URL_RE.match(query) else None
    if URL_RE.match(query) and not (vm and YT_RE.search(query)):
        return None  # YouTube video-link nahi -> purana raasta

    meta = None
    src = "link"
    if vm:
        vid = vm.group(1)
        rec = await database.song_get(vid)
        if rec and rec.get("title") and rec.get("duration"):
            meta = {"vid": vid, "title": rec["title"], "duration": int(rec["duration"]), "channel": "",
                    "thumb": f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg"}
            print(f"[ytdl] fast path ({src}) {vid} in {time.monotonic() - t0:.2f}s")
            return _track_from_meta(query, meta)
        return None
    # text query
    key = _qkey(query)
    meta = await _qget(key)
    src = "query-cache"
    if not meta:
        src = "search"
        e = await asyncio.to_thread(_search_entry, query)
        meta = _meta_from_entry(e)
        if not meta:
            return None  # duration/title nahi mila -> purana raasta (extraction)
        await _qput(key, meta)
    rec = await database.song_get(meta["vid"])
    if rec:  # cached gaana: extraction nahi chahiye
        print(f"[ytdl] fast path ({src}) {meta['vid']} cached in {time.monotonic() - t0:.2f}s")
        return _track_from_meta(query, meta)
    # cached nahi: search ho chuka (ya yaad hai) -> seedha video URL pe extraction, dobara search nahi
    return Track(query=query, webpage=f"https://www.youtube.com/watch?v={meta['vid']}", vid=meta["vid"], video=False)


async def get_track(query: str, video: bool = False) -> Track:
    if not video:
        try:
            ft = await _fast_track(query)
        except Exception as e:
            print(f"[ytdl] fast path fail ({type(e).__name__}: {str(e)[:100]}) -> normal extraction")
            ft = None
        if ft is not None and ft.title != "Unknown":
            return ft
        if ft is not None:  # sirf URL mila (cached nahi) -> us URL pe extraction
            info = await asyncio.to_thread(_extract, ft.webpage, False)
            return _fill(Track(query=query), info, False)
    info = await asyncio.to_thread(_extract, query, video)
    return _fill(Track(query=query), info, video)


async def ensure_stream(track: Track):
    """Play karne se pehle stream url fresh karo (lazy / expired tracks)."""
    if track.local:
        return
    if track.stream_url and time.time() - track.resolved_at < STALE_AFTER:
        return
    target = track.webpage or track.query or track.title
    info = await asyncio.to_thread(_extract, target, track.video)
    _fill(track, info, track.video)


def _flat_playlist(url: str, limit: int) -> List[dict]:
    with yt_dlp.YoutubeDL(_opts(noplaylist=False, extract_flat="in_playlist", playlistend=limit)) as ydl:
        info = ydl.extract_info(url, download=False)
    return [e for e in (info.get("entries") or []) if e]


async def get_playlist(url: str, video: bool, limit: int) -> List[Track]:
    entries = await asyncio.to_thread(_flat_playlist, url, limit)
    out = []
    for e in entries:
        vid = e.get("id") or ""
        out.append(
            Track(
                title=e.get("title") or "Unknown",
                duration=int(e.get("duration") or 0),
                webpage=e.get("url") if str(e.get("url", "")).startswith("http") else f"https://www.youtube.com/watch?v={vid}",
                vid=vid,
                video=video,
                thumb=f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg" if vid else "",
            )
        )
    return out


def _search_flat(q: str, n: int) -> List[dict]:
    try:
        with yt_dlp.YoutubeDL(_opts(use_cookies=False, extract_flat=True)) as ydl:
            info = ydl.extract_info(f"ytsearch{n}:{q}", download=False)
    except Exception:
        with yt_dlp.YoutubeDL(_opts(extract_flat=True)) as ydl:
            info = ydl.extract_info(f"ytsearch{n}:{q}", download=False)
    return [e for e in (info.get("entries") or []) if e]


async def related(track: Track, exclude: set) -> Optional[Track]:
    """Autoplay: current song se milta-julta next track."""
    q = f"{track.channel} {track.title}".strip()
    try:
        entries = await asyncio.to_thread(_search_flat, q, 10)
    except Exception:
        return None
    for e in entries:
        vid = e.get("id")
        if vid and vid not in exclude and vid != track.vid:
            return Track(
                title=e.get("title") or "Unknown",
                duration=int(e.get("duration") or 0),
                webpage=f"https://www.youtube.com/watch?v={vid}",
                vid=vid,
                video=track.video,
                thumb=f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg",
            )
    return None
