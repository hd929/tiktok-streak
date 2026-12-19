import csv
import io
import json
import os
import re
import tempfile
import threading
from datetime import datetime, timezone, timedelta
from pathlib import Path
from config import Config, Logger

_LOCK = threading.Lock()
FRIENDS_JSON = Config.BASE_DIR / "friends.json"
FRIENDS_CSV = Config.BASE_DIR / "friends.csv"
USERNAME_RE = re.compile(r"^[A-Za-z0-9._]{1,64}$")


def is_valid_username(username):
    """TikTok usernames: letters, digits, underscore and dot."""
    return bool(USERNAME_RE.match(username or ""))


def atomic_write_text(path, text, encoding="utf-8"):
    """Write a file in the same directory, then replace atomically."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding=encoding, newline="") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, path)
    except Exception:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise


def _load_from_json():
    if not FRIENDS_JSON.exists():
        return []
    friends = []
    try:
        with open(FRIENDS_JSON, "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception as e:
        Logger.warning(f"Không thể đọc '{FRIENDS_JSON.name}': {e}")
        return []
    if not isinstance(data, list):
        return []
    for item in data:
        if not isinstance(item, dict):
            continue
        u = str(item.get("username", "")).strip().lstrip("@")
        if not u:
            continue
        friends.append({
            "username": u,
            "nickname": str(item.get("nickname") or u).strip(),
            "enabled": bool(item.get("enabled", True)),
            "status": str(item.get("status", "Chưa gửi")),
        })
    return friends


def _load_from_csv():
    if not FRIENDS_CSV.exists():
        return []
    friends = []
    try:
        with open(FRIENDS_CSV, "r", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            for row in reader:
                u = (row.get("Username") or "").strip().lstrip("@")
                if not u or u.startswith("#"):
                    continue
                nick = (row.get("Nickname") or u).strip()
                enabled_val = str(row.get("Enabled", "True")).strip().lower()
                enabled = enabled_val not in ["false", "0", "no", "off"]
                status = (row.get("Status") or "Chưa gửi").strip()
                friends.append({
                    "username": u,
                    "nickname": nick or u,
                    "enabled": enabled,
                    "status": status or "Chưa gửi",
                })
    except Exception as e:
        Logger.warning(f"Không thể đọc '{FRIENDS_CSV.name}': {e}")
        return []
    return friends


def load_friends():
    """
    Load friends list from friends.json (or fallback to friends.csv).
    Always returns a list of dicts:
    [{'username': str, 'nickname': str, 'enabled': bool, 'status': str}]
    """
    with _LOCK:
        friends = _load_from_json()
        if friends:
            return friends
        return _load_from_csv()


def _normalize(friends):
    cleaned = []
    seen = set()
    for item in friends or []:
        if not isinstance(item, dict):
            continue
        u = str(item.get("username", "")).strip().lstrip("@")
        if not u or u.lower() in seen:
            continue
        seen.add(u.lower())
        cleaned.append({
            "username": u,
            "nickname": str(item.get("nickname") or u).strip(),
            "enabled": bool(item.get("enabled", True)),
            "status": str(item.get("status", "Chưa gửi")),
        })
    return cleaned


def save_friends(friends):
    """Save friends to BOTH friends.json and friends.csv atomically."""
    cleaned = _normalize(friends)
    with _LOCK:
        try:
            atomic_write_text(FRIENDS_JSON, json.dumps(cleaned, indent=4, ensure_ascii=False))
        except Exception as e:
            Logger.error(f"Lỗi khi lưu '{FRIENDS_JSON.name}': {e}")

        try:
            rows = ["Username,Nickname,Enabled,Status"]
            for item in cleaned:
                rows.append(_csv_row([
                    item["username"],
                    item["nickname"],
                    item["enabled"],
                    item["status"],
                ]))
            atomic_write_text(FRIENDS_CSV, "\n".join(rows) + "\n")
        except Exception as e:
            Logger.error(f"Lỗi khi lưu '{FRIENDS_CSV.name}': {e}")

    return cleaned


def _csv_row(values):
    buf = io.StringIO()
    csv.writer(buf, lineterminator="").writerow(values)
    return buf.getvalue()


def get_active_usernames():
    """Return list of enabled usernames for streak sending."""
    friends = load_friends()
    return [f["username"] for f in friends if f.get("enabled", True)]


def add_friend(username, nickname=None):
    """Add a new friend. Returns (success: bool, message: str)."""
    u_clean = (username or "").strip().lstrip("@")
    if not is_valid_username(u_clean):
        return False, "Username không hợp lệ (chỉ cho phép chữ, số, dấu _ và .)"
    friends = load_friends()
    for f in friends:
        if f["username"].lower() == u_clean.lower():
            return False, f"@{u_clean} đã có sẵn trong danh sách"
    friends.append({
        "username": u_clean,
        "nickname": (nickname or u_clean).strip() or u_clean,
        "enabled": True,
        "status": "Chưa gửi",
    })
    save_friends(friends)
    return True, f"Đã thêm @{u_clean} vào danh sách"


def update_friend(old_username, new_username, new_nickname=None):
    """Update a friend's username and nickname. Returns (success: bool, message: str)."""
    old_clean = (old_username or "").strip().lstrip("@")
    new_clean = (new_username or "").strip().lstrip("@")
    if not is_valid_username(old_clean) or not is_valid_username(new_clean):
        return False, "Username không hợp lệ"
    friends = load_friends()
    found = None
    for f in friends:
        if f["username"].lower() == old_clean.lower():
            found = f
            break
    if not found:
        return False, f"Không tìm thấy @{old_clean} trong danh sách"
    if new_clean.lower() != old_clean.lower():
        if any(f is not found and f["username"].lower() == new_clean.lower() for f in friends):
            return False, f"@{new_clean} đã có trong danh sách"
    found["username"] = new_clean
    if new_nickname:
        found["nickname"] = new_nickname.strip()
    elif found.get("nickname") == old_clean:
        found["nickname"] = new_clean
    save_friends(friends)
    return True, f"Đã sửa @{old_clean} thành @{new_clean}"


def toggle_friend(username):
    """Toggle a friend's enabled flag. Returns (success, message, new_state)."""
    u_clean = (username or "").strip().lstrip("@")
    if not u_clean:
        return False, "Username không hợp lệ", None
    friends = load_friends()
    for f in friends:
        if f["username"].lower() == u_clean.lower():
            f["enabled"] = not f.get("enabled", True)
            save_friends(friends)
            state = "bật" if f["enabled"] else "tắt"
            return True, f"Đã {state} @{f['username']}", f["enabled"]
    return False, f"Không tìm thấy @{u_clean} trong danh sách", None


def remove_friend(username):
    """Remove a friend by username. Returns (success: bool, message: str)."""
    u_clean = (username or "").strip().lstrip("@")
    if not u_clean:
        return False, "Username không hợp lệ"
    friends = load_friends()
    initial_len = len(friends)
    friends = [f for f in friends if f["username"].lower() != u_clean.lower()]
    if len(friends) == initial_len:
        return False, f"Không tìm thấy @{u_clean} trong danh sách"
    save_friends(friends)
    return True, f"Đã xóa @{u_clean} khỏi danh sách"


def merge_scanned_friends(existing_friends, scanned_usernames):
    """
    Merge scanned usernames into the existing friend list without touching
    existing per-friend settings (especially `enabled`). Returns the new list.
    """
    merged = _normalize(existing_friends)
    by_lower = {f["username"].lower(): f for f in merged}
    for username in scanned_usernames or []:
        u = str(username or "").strip().lstrip("@")
        if not u or u.lower() in by_lower:
            continue
        item = {
            "username": u,
            "nickname": u,
            "enabled": True,
            "status": "Chưa gửi",
        }
        merged.append(item)
        by_lower[u.lower()] = item
    return merged
