import csv
import html
import re
from datetime import datetime, timezone, timedelta, date
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
import requests

from config import Config, Logger
import friends_manager

VN_TZ = timezone(timedelta(hours=7))


def _e(value):
    """Escape dynamic text for Telegram HTML parse mode."""
    return html.escape(str(value or ""), quote=False)


def get_vn_now():
    """Return current datetime in Vietnam timezone (UTC+7)."""
    return datetime.now(VN_TZ)


def get_telegram_config():
    """Retrieve Telegram Bot Token and Chat ID from Config or environment."""
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    return token, chat_id


def send_telegram_message(text, chat_id=None, parse_mode="HTML"):
    """Send a message to Telegram Chat."""
    token, env_chat_id = get_telegram_config()
    target_chat = chat_id or env_chat_id
    if not token or not target_chat:
        return False

    url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload = {
        "chat_id": target_chat,
        "text": text,
        "parse_mode": parse_mode,
        "disable_web_page_preview": True,
    }
    try:
        resp = requests.post(url, json=payload, timeout=10)
        return resp.status_code == 200
    except Exception as e:
        Logger.warning(f"Không thể gửi thông báo Telegram: {e}")
        return False


def send_telegram_photo(photo_path, caption=None, chat_id=None, parse_mode="HTML"):
    """Send a local image file (e.g. the TikTok login QR) to Telegram."""
    token, env_chat_id = get_telegram_config()
    target_chat = chat_id or env_chat_id
    if not token or not target_chat:
        return False

    url = f"https://api.telegram.org/bot{token}/sendPhoto"
    data = {"chat_id": target_chat, "parse_mode": parse_mode}
    if caption:
        data["caption"] = caption[:1024]
    try:
        with open(photo_path, "rb") as fh:
            resp = requests.post(
                url,
                data=data,
                files={"photo": (Path(photo_path).name, fh, "image/png")},
                timeout=30,
            )
        return resp.status_code == 200
    except Exception as e:
        Logger.warning(f"Không thể gửi ảnh Telegram: {e}")
        return False


def send_streak_report(total, success_count, skipped_count, failed_count, details=None):
    """Send daily streak completion report to Telegram in Vietnam Time."""
    token, chat_id = get_telegram_config()
    if not token or not chat_id:
        return

    vn_now = get_vn_now()
    today_str = vn_now.strftime("%d/%m/%Y")
    now_time = vn_now.strftime("%H:%M")

    # Status icon
    if failed_count == 0:
        header_icon = "✅"
        status_text = "HOÀN TOÀN THÀNH CÔNG"
    else:
        header_icon = "⚠️"
        status_text = f"CÓ {failed_count} NGƯỜI THẤT BẠI"

    msg = [
        f"{header_icon} <b>TIKTOK STREAK BÁO CÁO ({today_str} - {now_time})</b>",
        f"<b>Trạng thái:</b> {status_text}",
        "─" * 28,
        f"• Tổng số bạn bè: <b>{total}</b>",
        f"• Đã gửi thành công: <b>{success_count}</b> 🔥",
        f"• Bỏ qua (Đã gửi trước đó): <b>{skipped_count}</b>",
        f"• Thất bại: <b>{failed_count}</b>",
    ]

    if details:
        msg.append("\n<b>👥 Chi tiết từng bạn bè:</b>")
        for u, st, t in details:
            icon = "✅" if st == "success" else ("⏭️" if st == "skipped" else "❌")
            time_str = f"({t})" if t else ""
            msg.append(f" {icon} @{_e(u)} {time_str}")

    # Check disk space (works on both Windows and Linux)
    try:
        total_b, used_b, free_b = shutil.disk_usage(str(Config.BASE_DIR))
        free_mb = round(free_b / (1024 * 1024))
        total_mb = round(total_b / (1024 * 1024))
        msg.append(f"\n💾 <b>Ổ đĩa:</b> Trống {free_mb}MB / {total_mb}MB")
    except Exception:
        pass

    msg.append(f"⏰ <i>Lịch tự động chạy tiếp theo: {_e(os.getenv('DAILY_TIME', '06:00'))} hằng ngày.</i>")
    send_telegram_message("\n".join(msg))


class TelegramBotManager:
    """Lightweight Telegram long-polling bot daemon for managing TikTok Streak."""

    def __init__(self):
        self.token, self.chat_id = get_telegram_config()
        self.last_update_id = 0
        self.is_running_streak = False
        self.login_running = False
        self._streak_proc = None
        self.stop_event = threading.Event()
        self._code_event = threading.Event()
        self._code_value = None
        self._awaiting_code = False
        self._method_event = threading.Event()
        self._method_value = None
        self._method_labels = []
        self._awaiting_method = False

    def is_busy(self):
        return self.is_running_streak or self.login_running

    def is_configured(self):
        return bool(self.token)

    def is_authorized(self, sender_chat_id):
        if not self.chat_id:
            return True
        return str(sender_chat_id) == str(self.chat_id)

    def save_chat_id_to_env(self, chat_id):
        """Save chat_id to .env and os.environ."""
        self.chat_id = str(chat_id)
        os.environ["TELEGRAM_CHAT_ID"] = str(chat_id)
        env_file = Config.BASE_DIR / ".env"
        if not env_file.exists():
            return
        try:
            content = env_file.read_text(encoding="utf-8")
            if "TELEGRAM_CHAT_ID=" in content:
                import re
                content = re.sub(r'TELEGRAM_CHAT_ID=.*', f'TELEGRAM_CHAT_ID="{chat_id}"', content)
            else:
                content += f'\nTELEGRAM_CHAT_ID="{chat_id}"\n'
            env_file.write_text(content, encoding="utf-8")
            Logger.success(f"Đã lưu TELEGRAM_CHAT_ID={chat_id} vào .env")
        except Exception as e:
            Logger.warning(f"Lỗi khi lưu CHAT_ID vào .env: {e}")

    def get_status_text(self):
        vn_now = get_vn_now()
        today_key = vn_now.strftime("%Y-%m-%d")
        today_display = vn_now.strftime("%d/%m/%Y")
        now_time = vn_now.strftime("%H:%M")
        history_file = Config.HISTORY_FILE
        today_history = {}
        if history_file.exists():
            try:
                with open(history_file, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    today_history = data.get(today_key, {})
            except Exception:
                pass

        # Load friends from unified friends manager
        friends = friends_manager.load_friends()

        text = [
            f"📊 <b>TRẠNG THÁI TIKTOK STREAK ({today_display} - {now_time})</b>\n",
            f"👥 <b>Danh sách bạn bè ({len(friends)}):</b>",
        ]

        sent_count = 0
        for item in friends:
            u = item["username"]
            h = today_history.get(u.lower().lstrip("@"))
            enabled_badge = "" if item.get("enabled", True) else " (Đang tắt)"
            if h and h.get("status") == "success":
                if item.get("enabled", True):
                    sent_count += 1
                t = h.get('time', '')
                time_label = f"Đã gửi lúc {t}" if t else "Đã gửi"
                text.append(f"  ✅ @{_e(u)}{enabled_badge} ({time_label})")
            else:
                text.append(f"  ⏳ @{_e(u)}{enabled_badge} (Chưa gửi)")

        active_count = len([f for f in friends if f.get("enabled", True)])
        text.append(f"\n<b>Tiến độ:</b> {sent_count}/{active_count} bạn bè đang bật")

        # System info
        try:
            total_b, used_b, free_b = shutil.disk_usage(str(Config.BASE_DIR))
            free_mb = round(free_b / (1024 * 1024))
            total_mb = round(total_b / (1024 * 1024))
            text.append(f"💾 <b>Dung lượng đĩa:</b> {free_mb}MB trống / {total_mb}MB")
        except Exception:
            pass

        # Cookie / phiên đăng nhập
        try:
            cf = Config.COOKIES_FILE
            if cf.exists() and cf.stat().st_size > 50:
                age_h = (time.time() - cf.stat().st_mtime) / 3600
                text.append(f"🍪 <b>Cookie:</b> có (lưu {age_h:.0f} giờ trước)")
            else:
                text.append("🍪 <b>Cookie:</b> chưa có — dùng /login để quét QR")
        except Exception:
            pass

        try:
            res = subprocess.run(["systemctl", "is-active", "tiktok-streak.timer"], capture_output=True, text=True)
            timer_status = res.stdout.strip()
            if timer_status:
                daily_time = os.getenv("DAILY_TIME", "06:00")
                text.append(f"⏰ <b>Systemd Timer:</b> {timer_status.upper()} (Chạy tự động {_e(daily_time)} hằng ngày)")
        except Exception:
            pass

        return "\n".join(text)

    def handle_command(self, chat_id, text):
        def reply(msg_text):
            return send_telegram_message(msg_text, chat_id=chat_id)

        cmd_parts = text.strip().split()
        if not cmd_parts:
            return

        cmd = cmd_parts[0].lower().split("@")[0]  # remove @botname if any
        args = cmd_parts[1:]

        # Lần đầu trò chuyện: tự lưu chat_id để bot gửi báo cáo/QR về đúng chat
        if not self.chat_id:
            self.save_chat_id_to_env(chat_id)

        # Nếu đang chờ chọn phương thức xác minh: nhận số thứ tự / tên phương thức
        if self._awaiting_method and text.strip() and not text.strip().startswith("/"):
            raw = text.strip()
            n = len(self._method_labels or [])
            idx = None
            m = re.fullmatch(r"(\d{1,2})", raw)
            if m:
                idx = int(m.group(1)) - 1
            else:
                low = raw.lower()
                for i, label in enumerate(self._method_labels or []):
                    if low in label.lower() or label.lower() in low:
                        idx = i
                        break
            if idx is not None and 0 <= idx < n:
                self._method_value = idx
                self._method_event.set()
                self._awaiting_method = False
                reply(f"✅ Đã chọn: <b>{_e(self._method_labels[idx][:60])}</b>")
            else:
                reply(
                    "⚠️ Mình chưa hiểu lựa chọn này.\n"
                    "Gõ <b>số thứ tự</b> (1, 2, 3...) của phương thức bạn muốn dùng."
                )
            return

        # Nếu đang chờ mã xác minh 2 bước: nhận dãy số thay vì coi là lệnh
        if self._awaiting_code and text.strip():
            m = re.fullmatch(r"(\d[\d\s-]{2,10}\d)", text.strip())
            if m:
                self._code_value = "".join(ch for ch in text if ch.isdigit())
                self._code_event.set()
                reply("✅ Đã nhận mã xác minh, đang gửi lên TikTok...")
                return

        if cmd in ["/start", "/help", "/trogiup"]:
            if not self.chat_id:
                self.save_chat_id_to_env(chat_id)
            reply(
                "🔥 <b>AJI STREAK BOT - MENU ĐIỀU KHIỂN</b>\n\n"
                "<b>🔐 ĐĂNG NHẬP & PHIÊN:</b>\n"
                "• <code>/login</code> (hoặc <code>/qr</code>) : Lấy mã QR TikTok, quét bằng điện thoại\n"
                "• Khi TikTok hỏi xác minh: bot gửi danh sách, bạn gõ <b>số thứ tự</b> để chọn\n"
                "• <code>/stop</code> (hoặc <code>/dung</code>) : Dừng tác vụ đang chạy\n\n"
                "<b>⚡ ĐIỀU KHIỂN STREAK:</b>\n"
                "• <code>/status</code> : Xem tình trạng gửi streak hôm nay\n"
                "• <code>/run</code> (hoặc <code>/chay</code>) : Gửi Streak ngay lập tức\n"
                "• <code>/scan</code> (hoặc <code>/quet</code>) : Quét lại bạn bè từ hộp thư\n\n"
                "<b>📋 QUẢN LÝ BẠN BÈ:</b>\n"
                "• <code>/friends</code> (hoặc <code>/ds</code>) : Xem danh sách bạn bè\n"
                "• <code>/add &lt;username&gt;</code> (hoặc <code>/them</code>) : Thêm bạn mới\n"
                "• <code>/edit &lt;cu&gt; &lt;moi&gt;</code> (hoặc <code>/sua</code>) : Sửa tên bạn bè\n"
                "• <code>/toggle &lt;username&gt;</code> : Bật/tắt gửi cho một bạn\n"
                "• <code>/remove &lt;username&gt;</code> (hoặc <code>/xoa</code>) : Xóa bạn khỏi danh sách"
            )

        elif cmd in ["/login", "/qr", "/dangnhap"]:
            if self.is_busy():
                reply("⚠️ Bot đang chạy tác vụ khác, đợi xong rồi thử lại nhé!")
                return
            self.stop_event.clear()
            reply(
                "🔐 <b>Bắt đầu đăng nhập TikTok bằng QR</b>\n"
                "Mình sẽ gửi mã QR ngay sau đây. Mở app TikTok → hồ sơ → ☰ → "
                "<b>Quét mã QR</b> để đăng nhập.\n"
                "<i>Bot giữ nguyên một mã, chỉ gửi mã mới khi mã hết hạn. "
                "Sau khi quét, bot sẽ hỏi bạn chọn phương thức xác minh.</i>"
            )
            threading.Thread(target=self._login_task, args=(chat_id,), daemon=True).start()

        elif cmd in ["/stop", "/dung", "/huy"]:
            self.stop_event.set()
            proc = self._streak_proc
            if proc is not None and proc.poll() is None:
                try:
                    proc.terminate()
                except Exception:
                    pass
            reply("🛑 Đã gửi tín hiệu dừng tác vụ đang chạy.")

        elif cmd in ["/status", "/check", "/trangthai"]:
            status_text = self.get_status_text()
            reply(status_text)

        elif cmd in ["/friends", "/ds", "/danhsach"]:
            friends = friends_manager.load_friends()
            msg = [
                f"📋 <b>Danh sách bạn bè ({len(friends)} người):</b>\n",
            ]
            for idx, item in enumerate(friends, 1):
                u = item["username"]
                nick = item.get("nickname", u)
                display = f"@{_e(u)}" if nick == u else f"{_e(nick)} (@{_e(u)})"
                status = "🟢" if item.get("enabled", True) else "🔴 (Tắt)"
                msg.append(f"  {idx}. {status} {display}")
            msg.append("\n<i>💡 Thao tác nhanh:</i>")
            msg.append("• <code>/add &lt;user&gt;</code> để thêm")
            msg.append("• <code>/edit &lt;cũ&gt; &lt;mới&gt;</code> để sửa")
            msg.append("• <code>/remove &lt;user&gt;</code> để xóa")
            reply("\n".join(msg))

        elif cmd in ["/add", "/them"]:
            if not args:
                reply("❌ Vui lòng nhập username cần thêm:\nVí dụ: <code>/add vanhh_1</code>")
                return
            new_user = args[0].strip()
            nickname = args[1].strip() if len(args) > 1 else None
            ok, message = friends_manager.add_friend(new_user, nickname)
            if ok:
                reply(f"✅ {_e(message)} thành công (đồng bộ cả .json và .csv)!")
            else:
                reply(f"⚠️ {_e(message)}!")

        elif cmd in ["/edit", "/sua", "/update"]:
            if len(args) < 2:
                reply("❌ Cú pháp: <code>/edit username_cu username_moi</code>\nVí dụ: <code>/edit linh_chi linh_chi.02</code>")
                return
            old_user = args[0].strip()
            new_user = args[1].strip()
            new_nick = args[2].strip() if len(args) > 2 else None
            ok, message = friends_manager.update_friend(old_user, new_user, new_nick)
            if ok:
                reply(f"✏️ {_e(message)} thành công!")
            else:
                reply(f"❌ {_e(message)}!")

        elif cmd in ["/toggle", "/bat", "/tat"]:
            if not args:
                reply("❌ Vui lòng nhập username cần bật/tắt:\nVí dụ: <code>/toggle vanhh_1</code>")
                return
            ok, message, _ = friends_manager.toggle_friend(args[0])
            reply(("✅ " if ok else "❌ ") + _e(message))

        elif cmd in ["/remove", "/xoa", "/delete"]:
            if not args:
                reply("❌ Vui lòng nhập username cần xóa:\nVí dụ: <code>/remove vanhh_1</code>")
                return
            target_user = args[0].strip()
            ok, message = friends_manager.remove_friend(target_user)
            if ok:
                reply(f"🗑️ {_e(message)}!")
            else:
                reply(f"❌ {_e(message)}!")

        elif cmd in ["/run", "/send", "/chay"]:
            if self.is_busy():
                reply("⚠️ Bot đang bận tác vụ khác (gửi streak hoặc đăng nhập). Đợi xong nhé!")
                return

            self.is_running_streak = True
            self.stop_event.clear()
            reply("🚀 <b>Đang kích hoạt bot gửi Streak ngầm...</b>\n<i>Vui lòng đợi 1-3 phút để nhận báo cáo kết quả!</i>")

            def run_task():
                try:
                    cmd_line = [sys.executable, str(Config.BASE_DIR / "main.py"), "--headless"]
                    self._streak_proc = subprocess.Popen(cmd_line, cwd=str(Config.BASE_DIR))
                    self._streak_proc.wait(timeout=1800)
                except subprocess.TimeoutExpired:
                    try:
                        self._streak_proc.kill()
                    except Exception:
                        pass
                    reply("⏱️ Tác vụ gửi streak quá 30 phút, đã dừng.")
                except Exception as e:
                    reply(f"❌ Lỗi khi thực thi lệnh run: {e}")
                finally:
                    self._streak_proc = None
                    self.is_running_streak = False

            threading.Thread(target=run_task, daemon=True).start()

        elif cmd in ["/scan", "/quet"]:
            if self.is_busy():
                reply("⚠️ Bot đang bận tác vụ khác, đợi xong nhé!")
                return
            self.is_running_streak = True
            reply("🔎 Đang quét danh sách bạn bè từ hộp thư TikTok...")

            def scan_task():
                try:
                    cmd_line = [sys.executable, str(Config.BASE_DIR / "scan_friends.py"), "--headless"]
                    res = subprocess.run(
                        cmd_line, cwd=str(Config.BASE_DIR), timeout=600,
                        capture_output=True, text=True,
                    )
                    tail = (res.stdout or res.stderr or "").strip().splitlines()[-3:]
                    reply("✅ Quét xong.\n<pre>" + _e("\n".join(tail)[-1500:]) + "</pre>")
                except Exception as e:
                    reply(f"❌ Lỗi khi quét bạn bè: {_e(e)}")
                finally:
                    self.is_running_streak = False

            threading.Thread(target=scan_task, daemon=True).start()

    def _provide_method(self, labels, timeout=300):
        """Gửi danh sách phương thức xác minh và chờ người dùng chọn số thứ tự."""
        self._method_labels = list(labels or [])
        self._method_event.clear()
        self._method_value = None
        self._awaiting_method = True

        lines = ["🔐 <b>Chọn phương thức xác minh</b>",
                 "TikTok đưa ra các lựa chọn sau:", ""]
        for i, label in enumerate(self._method_labels, 1):
            lines.append(f"{i}. {_e(label)}")
        lines += ["",
                  "Gõ <b>số thứ tự</b> vào chat này (ví dụ <code>2</code>).",
                  "<i>Không trả lời trong 5 phút, bot sẽ tự chọn.</i>"]
        send_telegram_message("\n".join(lines), chat_id=self.chat_id)

        got = self._method_event.wait(timeout)
        self._awaiting_method = False
        if not got:
            return None
        return self._method_value

    def _provide_code(self, timeout=240):
        """Chờ người dùng gửi mã xác minh 2 bước qua Telegram."""
        self._awaiting_code = True
        self._code_event.clear()
        self._code_value = None
        send_telegram_message(
            "🔢 <b>Nhập mã xác minh 2 bước</b>\n"
            "Gõ mã (4-8 số) vào chat này — mình sẽ tự điền vào trình duyệt.\n"
            "<i>Có 4 phút để nhập.</i>",
            chat_id=self.chat_id,
        )
        got = self._code_event.wait(timeout)
        self._awaiting_code = False
        if not got:
            return None
        return self._code_value

    def _login_task(self, chat_id):
        """Chạy luồng đăng nhập QR trong thread riêng (bot vẫn nhận lệnh khác)."""
        from qr_login import qr_login_flow

        self.login_running = True
        try:
            ok, message = qr_login_flow(
                send_photo=lambda path, caption: send_telegram_photo(
                    path, caption, chat_id=chat_id
                ),
                notify=lambda text: send_telegram_message(text, chat_id=chat_id),
                stop_event=self.stop_event,
                code_provider=self._provide_code,
                method_provider=self._provide_method,
            )
            icon = "✅" if ok else "⚠️"
            extra = ""
            if ok:
                extra = (
                    "\n\nBây giờ bạn có thể dùng <code>/run</code> để gửi streak, "
                    "hoặc <code>/scan</code> để quét lại bạn bè."
                )
            send_telegram_message(
                f"{icon} <b>KẾT QUẢ ĐĂNG NHẬP TIKTOK</b>\n{message}{extra}",
                chat_id=chat_id,
            )
        except Exception as e:
            send_telegram_message(f"❌ Lỗi đăng nhập QR: {e}", chat_id=chat_id)
        finally:
            self.login_running = False
            self.stop_event.clear()

    def register_commands(self):
        """Đăng ký menu lệnh hiển thị trong Telegram."""
        if not self.token:
            return
        commands = [
            {"command": "login", "description": "Đăng nhập TikTok bằng mã QR"},
            {"command": "status", "description": "Trạng thái streak hôm nay"},
            {"command": "run", "description": "Gửi streak ngay"},
            {"command": "stop", "description": "Dừng tác vụ đang chạy"},
            {"command": "friends", "description": "Danh sách bạn bè"},
            {"command": "add", "description": "Thêm bạn: /add username"},
            {"command": "edit", "description": "Sửa bạn: /edit cũ mới"},
            {"command": "toggle", "description": "Bật/tắt bạn: /toggle username"},
            {"command": "remove", "description": "Xoá bạn: /remove username"},
            {"command": "scan", "description": "Quét lại bạn bè từ TikTok"},
            {"command": "help", "description": "Hướng dẫn sử dụng"},
        ]
        try:
            requests.post(
                f"https://api.telegram.org/bot{self.token}/setMyCommands",
                json={"commands": commands},
                timeout=15,
            )
        except Exception:
            pass

    def start_polling(self):
        """Poll Telegram updates via long polling."""
        if not self.token:
            Logger.warning("Chưa cấu hình TELEGRAM_BOT_TOKEN trong .env. Telegram Bot chưa khởi chạy.")
            return

        Logger.success("🤖 Telegram Bot Manager đang hoạt động...")
        self.register_commands()
        base_url = f"https://api.telegram.org/bot{self.token}"

        while True:
            try:
                resp = requests.get(
                    f"{base_url}/getUpdates",
                    params={"offset": self.last_update_id + 1, "timeout": 30},
                    timeout=35,
                )
                if resp.status_code == 200:
                    data = resp.json()
                    for update in data.get("result", []):
                        self.last_update_id = update["update_id"]
                        msg = update.get("message")
                        if not msg or "text" not in msg:
                            continue

                        sender_chat_id = msg["chat"]["id"]
                        text = msg["text"]

                        if not self.is_authorized(sender_chat_id):
                            Logger.warning(f"Bỏ qua lệnh từ chat lạ {sender_chat_id}")
                            continue

                        Logger.info(f"Nhận lệnh từ chat {sender_chat_id}: {text[:60]}")
                        try:
                            self.handle_command(sender_chat_id, text)
                        except Exception as e:
                            Logger.error(f"Lỗi xử lý lệnh '{text[:30]}': {e}")
            except Exception as e:
                Logger.warning(f"Lỗi vòng lặp Telegram: {e}")
                time.sleep(5)


if __name__ == "__main__":
    bot = TelegramBotManager()
    bot.start_polling()
