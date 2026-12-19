import csv
import json
import os
import threading
from pathlib import Path
from config import Config, Logger

_LOCK = threading.Lock()
FRIENDS_JSON = Config.BASE_DIR / "friends.json"
FRIENDS_CSV = Config.BASE_DIR / "friends.csv"


def load_friends():
    """
    Load friends list from friends.json (or fallback to friends.csv).
    Always returns a list of dicts:
    [{'username': str, 'nickname': str, 'enabled': bool, 'status': str}]
    """
    with _LOCK:
        friends = []

        # 1. Try friends.json
        if FRIENDS_JSON.exists():
            try:
                with open(FRIENDS_JSON, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    if isinstance(data, list):
                        for item in data:
                            u = str(item.get("username", "")).strip().lstrip("@")
                            if not u:
                                continue
                            friends.append({
                                "username": u,
                                "nickname": str(item.get("nickname") or u).strip(),
                                "enabled": bool(item.get("enabled", True)),
                                "status": str(item.get("status", "Chưa gửi"))
                            })
                        if friends:
                            return friends
            except Exception as e:
                Logger.warning(f"Không thể đọc '{FRIENDS_JSON.name}': {e}")

        # 2. Fallback to friends.csv
        if FRIENDS_CSV.exists():
            try:
                with open(FRIENDS_CSV, "r", encoding="utf-8") as f:
                    reader = csv.DictReader(f)
                    for row in reader:
                        u = row.get("Username", "").strip().lstrip("@")
                        if not u or u.startswith("#"):
                            continue
                        nick = row.get("Nickname", u).strip()
                        enabled_val = str(row.get("Enabled", "True")).strip().lower()
                        enabled = enabled_val not in ["false", "0", "no"]
                        status = row.get("Status", "Chưa gửi").strip()
                        friends.append({
                            "username": u,
                            "nickname": nick or u,
                            "enabled": enabled,
                            "status": status or "Chưa gửi"
                        })
            except Exception as e:
                Logger.warning(f"Không thể đọc '{FRIENDS_CSV.name}': {e}")

        return friends


def save_friends(friends):
    """
    Save friends to BOTH friends.json and friends.csv atomically to keep them in sync.
    """
    with _LOCK:
        # Normalize list
        cleaned = []
        seen = set()
        for item in friends:
            u = str(item.get("username", "")).strip().lstrip("@")
            if not u or u.lower() in seen:
                continue
            seen.add(u.lower())
            cleaned.append({
                "username": u,
                "nickname": str(item.get("nickname") or u).strip(),
                "enabled": bool(item.get("enabled", True)),
                "status": str(item.get("status", "Chưa gửi"))
            })

        # 1. Save friends.json
        try:
            with open(FRIENDS_JSON, "w", encoding="utf-8") as f:
                json.dump(cleaned, f, indent=4, ensure_ascii=False)
        except Exception as e:
            Logger.error(f"Lỗi khi lưu '{FRIENDS_JSON.name}': {e}")

        # 2. Sync to friends.csv
        try:
            with open(FRIENDS_CSV, "w", encoding="utf-8", newline="") as f:
                writer = csv.writer(f)
                writer.writerow(["Username", "Nickname", "Enabled", "Status"])
                for item in cleaned:
                    writer.writerow([
                        item["username"],
                        item["nickname"],
                        item["enabled"],
                        item["status"]
                    ])
        except Exception as e:
            Logger.error(f"Lỗi khi lưu '{FRIENDS_CSV.name}': {e}")

        return cleaned


def get_active_usernames():
    """Return list of enabled usernames for streak sending."""
    friends = load_friends()
    return [f["username"] for f in friends if f.get("enabled", True)]


def add_friend(username, nickname=None):
    """Add a new friend. Returns (success: bool, message: str)."""
    u_clean = username.strip().lstrip("@")
    if not u_clean:
        return False, "Username không hợp lệ"
    friends = load_friends()
    for f in friends:
        if f["username"].lower() == u_clean.lower():
            return False, f"@{u_clean} đã có sẵn trong danh sách"
    friends.append({
        "username": u_clean,
        "nickname": (nickname or u_clean).strip(),
        "enabled": True,
        "status": "Chưa gửi"
    })
    save_friends(friends)
    return True, f"Đã thêm @{u_clean} vào danh sách"


def update_friend(old_username, new_username, new_nickname=None):
    """Update a friend's username and nickname. Returns (success: bool, message: str)."""
    old_clean = old_username.strip().lstrip("@")
    new_clean = new_username.strip().lstrip("@")
    if not old_clean or not new_clean:
        return False, "Username không hợp lệ"
    friends = load_friends()
    found = False
    for f in friends:
        if f["username"].lower() == old_clean.lower():
            f["username"] = new_clean
            if new_nickname:
                f["nickname"] = new_nickname.strip()
            found = True
            break
    if not found:
        return False, f"Không tìm thấy @{old_clean} trong danh sách"
    save_friends(friends)
    return True, f"Đã sửa @{old_clean} thành @{new_clean}"


def remove_friend(username):
    """Remove a friend by username. Returns (success: bool, message: str)."""
    u_clean = username.strip().lstrip("@")
    if not u_clean:
        return False, "Username không hợp lệ"
    friends = load_friends()
    initial_len = len(friends)
    friends = [f for f in friends if f["username"].lower() != u_clean.lower()]
    if len(friends) == initial_len:
        return False, f"Không tìm thấy @{u_clean} trong danh sách"
    save_friends(friends)
    return True, f"Đã xóa @{u_clean} khỏi danh sách"
