"""Auto safai: downloads/ aur cache/ me MAX_FILE_AGE_HOURS se purani files delete."""
import os
import shutil
import threading
import time

import config

MAX_AGE = float(os.getenv("MAX_FILE_AGE_HOURS", "6")) * 3600
MIN_FREE = float(os.getenv("JANITOR_MIN_FREE_GB", "10")) * 1024 ** 3
INTERVAL = 15 * 60


def _files():
    """(aakhri baar use hone ka time, path) — sub-folders (.tmp) bhi."""
    for base in (config.DOWNLOAD_DIR, config.CACHE_DIR):
        for root, _, names in os.walk(base):
            for name in names:
                path = os.path.join(root, name)
                try:
                    st = os.stat(path)
                except OSError:
                    continue
                # ctime bhi: kuch downloads ka mtime purani upload date hota hai
                yield max(st.st_mtime, st.st_ctime), path


def _remove(path) -> int:
    try:
        os.remove(path)
        return 1
    except OSError:
        return 0


def clean():
    now, n, rest = time.time(), 0, []
    for used, path in _files():
        if now - used > MAX_AGE:
            n += _remove(path)
        else:
            rest.append((used, path))
    # disk phir bhi bhar rahi ho to sabse purani pehle (10 min se nayi ko mat chhedo)
    for used, path in sorted(rest):
        if not os.path.isdir(config.DOWNLOAD_DIR) or shutil.disk_usage(config.DOWNLOAD_DIR).free >= MIN_FREE:
            break
        if now - used > 600:
            n += _remove(path)
    if n:
        print(f"[janitor] {n} files delete ki")


def _loop():
    while True:
        try:
            clean()
        except Exception as e:
            print(f"[janitor] error: {e!r}")
        time.sleep(INTERVAL)


def start():
    threading.Thread(target=_loop, daemon=True, name="janitor").start()
