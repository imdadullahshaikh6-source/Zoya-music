# plugin/song.py — /song <naam ya link> : gaana audio file ke roop me bhejta hai
import asyncio
import html
import os
import re
import shutil
import tempfile

from pyrogram import Client

import config
from helpers import channel, player, spotify, ytapi, ytdl
from helpers.filters import cmd
from helpers.fonts import sc

MAX_MIN = int(os.getenv("SONG_LIMIT_MIN", "20"))
_slots = asyncio.Semaphore(3)  # ek saath itne hi download, taaki VC streaming na atke
_busy_users: set = set()
_tasks: set = set()  # task ka reference rakhna zaroori hai


async def _get_file(track) -> str:
    """Pehle cache/storage channel, phir API, aakhir me yt-dlp."""
    if await channel.try_cache(track):
        return track.stream_url
    path = None
    if ytapi.enabled() and ytapi.is_video_id(track.vid) and ytdl.YT_RE.search(track.webpage or ""):
        try:
            path = await asyncio.wait_for(
                ytapi.download("audio", track.vid, config.DOWNLOAD_DIR, track.duration), 150)
        except Exception as e:
            print(f"[song] api fail ({e!r}) -> yt-dlp")
    if not path or not os.path.isfile(path):
        path = await asyncio.wait_for(asyncio.to_thread(player._dl_sync, track), 300)
    track.stream_url, track.local = path, True
    channel.schedule_upload(track)  # storage me bhi save, agli baar turant milega
    return path


async def _to_m4a(path: str, folder: str, name: str) -> str:
    """Telegram music player ke liye m4a. Convert na ho to jo file hai wahi."""
    ext = os.path.splitext(path)[1].lower()
    out = os.path.join(folder, name + (ext if ext in (".m4a", ".mp3") else ".m4a"))
    if ext in (".m4a", ".mp3"):
        shutil.copy(path, out)
        return out
    proc = await asyncio.create_subprocess_exec(
        "ffmpeg", "-y", "-v", "error", "-i", path, "-vn", "-c:a", "aac", "-b:a", "128k", out)
    if await asyncio.wait_for(proc.wait(), 300) != 0:
        out = os.path.join(folder, name + ext)
        shutil.copy(path, out)
    return out


@Client.on_message(cmd(["song", "gana"]))
async def song(client, message):
    parts = (message.text or "").split(maxsplit=1)
    if len(parts) < 2:
        return await message.reply_text(sc("usage:") + " <code>/song [name or link]</code>")
    query = parts[1].strip()
    if ytdl.URL_RE.match(query):
        if not (ytdl.YT_RE.search(query) or spotify.is_spotify(query)):
            return await message.reply_text(sc("only youtube and spotify links are supported."))
        if "/playlist" in query or "/album" in query:
            return await message.reply_text(sc("send a single song, not a playlist."))

    uid = message.from_user.id if message.from_user else message.chat.id
    if uid in _busy_users:
        return await message.reply_text(sc("your previous song is still downloading."))
    _busy_users.add(uid)
    task = asyncio.create_task(_send_song(message, query))
    _tasks.add(task)
    task.add_done_callback(lambda t: (_tasks.discard(t), _busy_users.discard(uid)))


async def _send_song(message, query: str):
    msg = await message.reply_text(sc("searching..."))
    try:
        async with _slots:
            if spotify.is_spotify(query):
                query = (await spotify.resolve(query, limit=1))[0]
            track = await asyncio.wait_for(ytdl.get_track(query, False), 90)
            if not track.duration or track.duration > MAX_MIN * 60:
                return await msg.edit_text(sc(f"only songs up to {MAX_MIN} minutes are allowed."))
            await msg.edit_text(sc("downloading..."))
            path = await _get_file(track)
            with tempfile.TemporaryDirectory() as folder:
                name = re.sub(r'[\\/:*?"<>|]+', " ", track.title).strip()[:60] or "song"
                audio = await _to_m4a(path, folder, name)
                await message.reply_audio(
                    audio, title=track.title, performer=track.channel or None,
                    duration=track.duration, caption=f"<b>{html.escape(track.title)}</b>")
        await msg.delete()
    except Exception as e:
        print(f"[song] error: {e!r}")
        try:
            await msg.edit_text(sc("could not download this song. try again or use another name."))
        except Exception:
            pass
