# database.py — MongoDB (motor). Mongo na ho to in-memory fallback (restart par data jayega).
import time
import secrets
from typing import List, Optional

import config

_client = None
_db = None

# in-memory fallback
_mem = {"chats": {}, "users": {}, "sudo": set(), "playlists": {}}
_chat_cache = {}


def connect():
    global _client, _db
    if not config.MONGO_DB_URI:
        print("⚠️ MONGO_DB_URI missing — in-memory DB use ho raha hai")
        return False
    from motor.motor_asyncio import AsyncIOMotorClient
    _client = AsyncIOMotorClient(config.MONGO_DB_URI, serverSelectionTimeoutMS=8000)
    _db = _client.ZoyaMusic
    return True


def ok() -> bool:
    return _db is not None


async def ping_ms() -> Optional[float]:
    if not ok():
        return None
    t = time.perf_counter()
    try:
        await _client.admin.command("ping")
    except Exception:
        return None
    return (time.perf_counter() - t) * 1000


# ───────────────────────── chats ─────────────────────────
DEFAULT_CHAT = {"play_mode": "everyone", "auth": [], "clean": False, "thumb": True, "vclog": False}


async def get_chat(chat_id: int) -> dict:
    if chat_id in _chat_cache:
        return _chat_cache[chat_id]
    doc = None
    if ok():
        doc = await _db.chats.find_one({"_id": chat_id})
    else:
        doc = _mem["chats"].get(chat_id)
    data = dict(DEFAULT_CHAT)
    data["auth"] = []
    if doc:
        data.update({k: v for k, v in doc.items() if k != "_id"})
    _chat_cache[chat_id] = data
    return data


async def set_chat(chat_id: int, **kw):
    data = await get_chat(chat_id)
    data.update(kw)
    if ok():
        await _db.chats.update_one({"_id": chat_id}, {"$set": kw}, upsert=True)
    else:
        _mem["chats"][chat_id] = data


async def add_served_chat(chat_id: int):
    if chat_id in _chat_cache:
        return
    await get_chat(chat_id)
    if ok():
        await _db.chats.update_one({"_id": chat_id}, {"$setOnInsert": {"served": True}}, upsert=True)
    else:
        _mem["chats"].setdefault(chat_id, dict(_chat_cache[chat_id]))


async def add_served_user(user_id: int):
    if ok():
        await _db.users.update_one({"_id": user_id}, {"$setOnInsert": {"t": time.time()}}, upsert=True)
    else:
        _mem["users"][user_id] = True


async def all_chats() -> List[int]:
    if ok():
        return [d["_id"] async for d in _db.chats.find({}, {"_id": 1}) if d["_id"] < 0]
    return [c for c in _mem["chats"] if c < 0]


async def vclog_chats() -> List[int]:
    """Jin groups me VC logger on hai (startup par load hota hai)."""
    if ok():
        return [d["_id"] async for d in _db.chats.find({"vclog": True}, {"_id": 1}) if d["_id"] < 0]
    return [c for c, d in _mem["chats"].items() if c < 0 and d.get("vclog")]


async def all_users() -> List[int]:
    if ok():
        return [d["_id"] async for d in _db.users.find({}, {"_id": 1})]
    return list(_mem["users"])


async def counts():
    if ok():
        chats = await _db.chats.count_documents({"_id": {"$lt": 0}})
        users = await _db.users.count_documents({})
        return chats, users
    return len([c for c in _mem["chats"] if c < 0]), len(_mem["users"])


# ───────────────────────── auth users ─────────────────────────
async def auth_add(chat_id: int, user_id: int):
    data = await get_chat(chat_id)
    if user_id not in data["auth"]:
        data["auth"].append(user_id)
        await set_chat(chat_id, auth=data["auth"])


async def auth_remove(chat_id: int, user_id: int) -> bool:
    data = await get_chat(chat_id)
    if user_id in data["auth"]:
        data["auth"].remove(user_id)
        await set_chat(chat_id, auth=data["auth"])
        return True
    return False


async def auth_list(chat_id: int) -> List[int]:
    return list((await get_chat(chat_id))["auth"])


async def is_auth(chat_id: int, user_id: int) -> bool:
    return user_id in (await get_chat(chat_id))["auth"]


# ───────────────────────── sudo ─────────────────────────
async def sudo_load() -> List[int]:
    if ok():
        return [d["_id"] async for d in _db.sudo.find({})]
    return list(_mem["sudo"])


async def sudo_add(uid: int):
    if ok():
        await _db.sudo.update_one({"_id": uid}, {"$set": {"t": time.time()}}, upsert=True)
    else:
        _mem["sudo"].add(uid)


async def sudo_del(uid: int):
    if ok():
        await _db.sudo.delete_one({"_id": uid})
    else:
        _mem["sudo"].discard(uid)


# ───────────────────────── playlists ─────────────────────────
MAX_PLAYLISTS = 10
MAX_PL_TRACKS = 100


async def pl_list(user_id: int) -> List[dict]:
    if ok():
        return [d async for d in _db.playlists.find({"user_id": user_id})]
    return [p for p in _mem["playlists"].values() if p["user_id"] == user_id]


PL_ID_MAX = 9999  # ID 0001 se 9999 tak, phir wapas 0001


async def _next_pl_seq() -> int:
    """Poore bot ka ek global counter (atomic). 1..9999 me ghoomta hai."""
    if ok():
        d = await _db.counters.find_one_and_update(
            {"_id": "playlist"}, {"$inc": {"n": 1}}, upsert=True, return_document=True
        )
        n = d["n"]
    else:
        n = _mem.get("pl_counter", 0) + 1
        _mem["pl_counter"] = n
    return (n - 1) % PL_ID_MAX + 1


async def pl_create(user_id: int, name: str) -> Optional[dict]:
    if len(await pl_list(user_id)) >= MAX_PLAYLISTS:
        return None
    # 9999 ke baad wrap hone par agar ID kisi purani playlist ke paas hai to use skip karke agla khali lo
    for _ in range(PL_ID_MAX):
        pid = f"{await _next_pl_seq():04d}"
        doc = {"_id": pid, "user_id": user_id, "name": name[:40], "tracks": []}
        if ok():
            try:
                await _db.playlists.insert_one(doc)
            except Exception as e:
                if "duplicate key" in str(e).lower() or "E11000" in str(e):
                    continue
                raise
        else:
            if pid in _mem["playlists"]:
                continue
            _mem["playlists"][pid] = doc
        return doc
    return None


async def pl_get(pid: str) -> Optional[dict]:
    if ok():
        return await _db.playlists.find_one({"_id": pid})
    return _mem["playlists"].get(pid)


async def pl_find(user_id: int, key: str) -> Optional[dict]:
    """ID ya naam se SIRF us user ki apni playlist dhoondho (naam case-insensitive). Dusre ki playlist kabhi nahi."""
    key = key.strip()
    if not key:
        return None
    doc = await pl_get(key)
    if doc and doc["user_id"] == user_id:
        return doc
    for p in await pl_list(user_id):
        if p["name"].strip().lower() == key.lower():
            return p
    return None


async def pl_delete(pid: str, user_id: int) -> bool:
    doc = await pl_get(pid)
    if not doc or doc["user_id"] != user_id:
        return False
    if ok():
        await _db.playlists.delete_one({"_id": pid})
    else:
        _mem["playlists"].pop(pid, None)
    return True


async def pl_add_track(pid: str, user_id: int, track: dict) -> str:
    doc = await pl_get(pid)
    if not doc or doc["user_id"] != user_id:
        return "notfound"
    if len(doc["tracks"]) >= MAX_PL_TRACKS:
        return "full"
    if any(t["webpage"] == track["webpage"] for t in doc["tracks"]):
        return "dup"
    if ok():
        await _db.playlists.update_one({"_id": pid}, {"$push": {"tracks": track}})
    else:
        doc["tracks"].append(track)
    return "ok"


# ───────────────────────── song cache (storage channel) ─────────────────────────
# _id = YouTube video id, fields: msg_id (storage channel message), title, duration, ext, size
async def song_get(vid: str) -> Optional[dict]:
    if ok():
        return await _db.songs.find_one({"_id": vid})
    return _mem.setdefault("songs", {}).get(vid)


async def song_put(vid: str, **data):
    data["ts"] = int(time.time())
    if ok():
        await _db.songs.update_one({"_id": vid}, {"$set": data}, upsert=True)
    else:
        _mem.setdefault("songs", {})[vid] = {"_id": vid, **data}


async def song_del(vid: str):
    if ok():
        await _db.songs.delete_one({"_id": vid})
    else:
        _mem.setdefault("songs", {}).pop(vid, None)


async def song_count() -> int:
    if ok():
        return await _db.songs.count_documents({})
    return len(_mem.setdefault("songs", {}))


async def song_ids(ids: List[str]) -> set:
    """Diye gaye video ids me se jo storage channel me pehle se hain unka set."""
    ids = [i for i in ids if i]
    if not ids:
        return set()
    if ok():
        return {d["_id"] async for d in _db.songs.find({"_id": {"$in": ids}}, {"_id": 1})}
    songs = _mem.setdefault("songs", {})
    return {i for i in ids if i in songs}


# ───────────────────────── extra assistants (multi-assistant) ─────────────────────────
# assistants: _id = slot number (1, 2, 3...), session / api_id / api_hash / user_id / name / username
# assistant_map: _id = chat_id, idx = us group ka assistant (sirf extra assistants ke groups save hote hain)
async def assist_all() -> List[dict]:
    if ok():
        return [d async for d in _db.assistants.find({})]
    return list(_mem.setdefault("assistants", {}).values())


async def assist_save(doc: dict):
    if ok():
        await _db.assistants.replace_one({"_id": doc["_id"]}, doc, upsert=True)
    else:
        _mem.setdefault("assistants", {})[doc["_id"]] = doc


async def assist_next_id() -> int:
    ids = [int(d["_id"]) for d in await assist_all()]
    return (max(ids) + 1) if ids else 1


async def assist_delete(idx: int):
    if ok():
        await _db.assistants.delete_one({"_id": idx})
    else:
        _mem.setdefault("assistants", {}).pop(idx, None)


async def assign_all() -> dict:
    if ok():
        return {d["_id"]: d["idx"] async for d in _db.assistant_map.find({})}
    return dict(_mem.setdefault("assistant_map", {}))


async def assign_set(chat_id: int, idx: int):
    if ok():
        await _db.assistant_map.update_one({"_id": chat_id}, {"$set": {"idx": idx}}, upsert=True)
    else:
        _mem.setdefault("assistant_map", {})[chat_id] = idx


async def assign_del(chat_id: int):
    if ok():
        await _db.assistant_map.delete_one({"_id": chat_id})
    else:
        _mem.setdefault("assistant_map", {}).pop(chat_id, None)


# ───────────────────────── small settings (owner commands) ─────────────────────────
async def setting_get(key: str, default=None):
    if ok():
        d = await _db.settings.find_one({"_id": key})
        return d["v"] if d and "v" in d else default
    return _mem.setdefault("settings", {}).get(key, default)


async def setting_set(key: str, value):
    if ok():
        await _db.settings.update_one({"_id": key}, {"$set": {"v": value}}, upsert=True)
    else:
        _mem.setdefault("settings", {})[key] = value


# ───────────────────────── query cache (naam -> video id + title/duration) ─────────────────────────
async def qcache_get(key: str) -> Optional[dict]:
    if ok():
        doc = await _db.qcache.find_one({"_id": key})
    else:
        doc = _mem.setdefault("qcache", {}).get(key)
    if not doc:
        return None
    return {k: v for k, v in doc.items() if k != "_id"}


async def qcache_put(key: str, meta: dict):
    if ok():
        await _db.qcache.update_one({"_id": key}, {"$set": meta}, upsert=True)
    else:
        _mem.setdefault("qcache", {})[key] = dict(meta)
