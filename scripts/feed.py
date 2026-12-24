"""
feed.py — keep what the hourly alerts send, for the phone app (~/projects/phone_app).

Each item is one JSON line in output/feed/<name>.jsonl: "id", "ts" (UTC), "title",
"url" and any other field. The app only reads these files; nothing in this repo does.
"""

import fcntl
import hashlib
import json
import os
from datetime import datetime, timezone

FEED_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "output", "feed")


def append_feed(name: str, items: list) -> None:
    """Append the items. Never raises: the app must not be able to break the alerts."""
    if not items:
        return
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    try:
        lines = "".join(json.dumps({
            "id": hashlib.sha1((i.get("url") or i["title"]).encode()).hexdigest()[:16], "ts": now,
            **{k: v for k, v in i.items() if v}}, ensure_ascii=False) + "\n" for i in items)
        os.makedirs(FEED_DIR, exist_ok=True)
        with open(os.path.join(FEED_DIR, name + ".jsonl"), "ab") as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            f.write(lines.encode())
    except Exception as e:
        print(f"  WARNING: could not save {name} for the phone app: {e}")
