import csv
import json
import os
import re
import sys
import time
from pathlib import Path

from config import Config, Logger
from browser import init_browser, load_cookies, save_cookies
from tiktok_client import TikTokClient
from friends_manager import load_friends, save_friends

CONFIG_FILE = Config.BASE_DIR / "config.json"


def load_config():
    """Tải cấu hình từ config.json hoặc mặc định từ Config."""
    default_config = {
        "message": Config.RAW_MESSAGE or "🔥",
        "delay_seconds": int(Config.DELAY_MIN) if Config.DELAY_MIN else 3,
        "headless": Config.HEADLESS
    }
    if CONFIG_FILE.exists():
        try:
            with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                default_config.update(data)
        except Exception:
            pass
    return default_config


def save_config(config):
    """Lưu cấu hình vào config.json."""
    with open(CONFIG_FILE, "w", encoding="utf-8") as f:
        json.dump(config, f, indent=4, ensure_ascii=False)


def render_message_template(template: str, friend: dict = None) -> str:
    """Thay thế các thẻ template thời gian và thông tin bạn bè."""
    if not template:
        return "🔥"

    now = time.localtime()
    friend = friend or {}
    nick = friend.get("nickname") or friend.get("username") or ""
    uname = friend.get("username") or ""

    tags = {
        "{time}": time.strftime("%H:%M:%S", now),
        "{date}": time.strftime("%d/%m/%Y", now),
        "{datetime}": time.strftime("%H:%M:%S %d/%m/%Y", now),
        "{hour}": time.strftime("%H", now),
        "{minute}": time.strftime("%M", now),
        "{second}": time.strftime("%S", now),
        "{nickname}": nick,
        "{username}": "@" + uname.lstrip("@"),
    }

    result = template
    for tag, val in tags.items():
        result = result.replace(tag, str(val))
    return result


def login_with_cookies(browser, wait, cookie_file="cookies.json", log_cb=print):
    """Nạp cookies vào trình duyệt và xác thực."""
    log_cb("[1/2] Đang nạp cookies vào trình duyệt...")
    target_path = Config.BASE_DIR / cookie_file
    if not target_path.exists():
        raise FileNotFoundError(
            f"Không tìm thấy file '{cookie_file}'. Vui lòng quét mã QR hoặc cập nhật cookies trước."
        )

    ok = load_cookies(browser, target_path)
    if not ok:
        raise RuntimeError("Không thể nạp cookies vào phiên trình duyệt.")
    log_cb("[2/2] Nạp cookies thành công!")


def scan_friends(browser, wait, log_cb=print, should_stop=None):
    """Quét bạn bè từ hộp thư TikTok bằng TikTokClient."""
    log_cb("Đang mở hộp thư TikTok để quét bạn bè...")
    client = TikTokClient(browser, wait)
    if not client.ensure_authenticated():
        log_cb("[Lỗi] Chưa xác thực được phiên đăng nhập. Vui lòng kiểm tra cookies.")
        return load_friends()

    log_cb("Đang quét danh sách cuộc trò chuyện...")
    client.scan_all_friends(scroll_rounds=4, streak_only=False)
    updated = load_friends()
    log_cb(f"[Hoàn tất] Đã cập nhật {len(updated)} bạn bè vào hệ thống.")
    return updated


def send_messages_to_selected(browser, wait, message=None, delay_sec=3, log_cb=print, should_stop=None):
    """
    Gửi tin nhắn duy trì streak cho những bạn bè có 'enabled' == True.
    Sử dụng TikTokClient đảm bảo gõ phím chuẩn Unicode emoji, xử lý Draft.js và lưu lịch sử.
    """
    config = load_config()
    msg_template = message or config.get("message", "🔥")

    all_friends = load_friends()
    selected_targets = [f for f in all_friends if f.get("enabled", True)]

    if not selected_targets:
        log_cb("[Thông báo] Không có bạn bè nào được chọn để gửi tin nhắn.")
        return

    log_cb(f"Bắt đầu gửi tin nhắn cho {len(selected_targets)} bạn bè đã được chọn...")
    log_cb(f"Nội dung mẫu: \"{msg_template}\" | Giãn cách: {delay_sec}s")

    client = TikTokClient(browser, wait)
    if not client.ensure_authenticated():
        log_cb("[Lỗi] Chưa đăng nhập TikTok. Vui lòng cập nhật cookies trước!")
        return

    sent_count = 0
    for idx, friend in enumerate(selected_targets, 1):
        if should_stop and should_stop():
            log_cb("[Dừng] Đã dừng tiến trình theo yêu cầu.")
            break

        username = friend["username"]
        nickname = friend.get("nickname", username)

        # Check if already sent today
        if client.history.has_sent_today(username):
            log_cb(f"[{idx}/{len(selected_targets)}] ⏭️ Bỏ qua {nickname} (@{username}) (Đã gửi hôm nay)")
            friend["status"] = "Đã gửi hôm nay"
            save_friends(all_friends)
            continue

        actual_msg = render_message_template(msg_template, friend)
        log_cb(f"[{idx}/{len(selected_targets)}] 📤 Đang gửi cho {nickname} (@{username}): \"{actual_msg}\"")

        ok = client.send_streak_message(
            username=username,
            custom_message=actual_msg,
            force=True
        )

        if ok:
            sent_count += 1
            current_time = time.strftime("%H:%M:%S %d/%m")
            friend["status"] = f"Đã gửi ({current_time})"
            save_friends(all_friends)
            log_cb(f"   [Thành công] Đã gửi tới @{username}! Nghỉ {delay_sec}s...")
        else:
            friend["status"] = "Thất bại"
            save_friends(all_friends)
            log_cb(f"   [Thất bại] Không thể gửi cho @{username}")

        if idx < len(selected_targets):
            time.sleep(delay_sec)

    log_cb(f"[Hoàn thành] Đã gửi tin nhắn cho {sent_count}/{len(selected_targets)} bạn bè được chọn.")
