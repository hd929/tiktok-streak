import csv
from datetime import datetime, timezone, timedelta, date
import json
import os
import subprocess
import threading
import time
from pathlib import Path
import requests

from config import Config, Logger

VN_TZ = timezone(timedelta(hours=7))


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
            msg.append(f" {icon} @{u} {time_str}")

    # Check disk space on EC2
    try:
        st = os.statvfs("/")
        free_mb = round((st.f_bavail * st.f_frsize) / (1024 * 1024))
        total_mb = round((st.f_blocks * st.f_frsize) / (1024 * 1024))
        msg.append(f"\n💾 <b>Ổ đĩa EC2:</b> Trống {free_mb}MB / {total_mb}MB")
    except Exception:
        pass

    msg.append("⏰ <i>Lịch tự động chạy tiếp theo: 06:00 AM sáng mai.</i>")
    send_telegram_message("\n".join(msg))


class TelegramBotManager:
    """Lightweight Telegram long-polling bot daemon for managing TikTok Streak."""

    def __init__(self):
        self.token, self.chat_id = get_telegram_config()
        self.last_update_id = 0
        self.is_running_streak = False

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

        # Load friends
        friends = []
        if Config.FRIENDS_CSV.exists():
            try:
                with open(Config.FRIENDS_CSV, "r", encoding="utf-8") as f:
                    reader = csv.DictReader(f)
                    for r in reader:
                        u = r.get("Username", "").strip().lstrip("@")
                        if u and not u.startswith("#"):
                            friends.append(u)
            except Exception:
                pass

        text = [
            f"📊 <b>TRẠNG THÁI TIKTOK STREAK ({today_display} - {now_time})</b>\n",
            f"👥 <b>Danh sách bạn bè ({len(friends)}):</b>",
        ]

        sent_count = 0
        for u in friends:
            h = today_history.get(u)
            if h and h.get("status") == "success":
                sent_count += 1
                t = h.get('time', '')
                if t:
                    try:
                        parts = t.split(":")
                        if len(parts) >= 2 and int(parts[0]) < 7:
                            # Convert legacy UTC time to Vietnam time (+7)
                            vn_h = (int(parts[0]) + 7) % 24
                            t_display = f"{vn_h:02d}:{parts[1]}"
                        else:
                            t_display = f"{parts[0]}:{parts[1]}"
                        time_label = f"Đã gửi lúc {t_display}"
                    except Exception:
                        time_label = f"Đã gửi lúc {t}"
                else:
                    time_label = "Đã gửi"
                text.append(f"  ✅ @{u} ({time_label})")
            else:
                text.append(f"  ⏳ @{u} (Chưa gửi)")

        text.append(f"\n<b>Tiến độ:</b> {sent_count}/{len(friends)} bạn bè")

        # Timer & system info
        try:
            st = os.statvfs("/")
            free_mb = round((st.f_bavail * st.f_frsize) / (1024 * 1024))
            total_mb = round((st.f_blocks * st.f_frsize) / (1024 * 1024))
            text.append(f"💾 <b>Dung lượng đĩa:</b> {free_mb}MB trống / {total_mb}MB")
        except Exception:
            pass

        try:
            res = subprocess.run(["systemctl", "is-active", "tiktok-streak.timer"], capture_output=True, text=True)
            timer_status = res.stdout.strip()
            text.append(f"⏰ <b>Systemd Timer:</b> {timer_status.upper()} (Chạy tự động 06:00 AM hàng ngày)")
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

        if cmd in ["/start", "/help", "/trogiup"]:
            if not self.chat_id:
                self.save_chat_id_to_env(chat_id)
            reply(
                "🔥 <b>TIKTOK STREAK MANAGER - MENU ĐIỀU KHIỂN</b>\n\n"
                "<b>📋 LỆNH QUẢN LÝ BẠN BÈ (THÊM / SỬA / XÓA):</b>\n"
                "• <code>/friends</code> (hoặc <code>/ds</code>) : Xem danh sách bạn bè\n"
                "• <code>/add &lt;username&gt;</code> (hoặc <code>/them</code>) : Thêm bạn mới\n"
                "• <code>/edit &lt;cu&gt; &lt;moi&gt;</code> (hoặc <code>/sua</code>) : Sửa tên bạn bè\n"
                "• <code>/remove &lt;username&gt;</code> (hoặc <code>/xoa</code>) : Xóa bạn khỏi danh sách\n\n"
                "<b>⚡ LỆNH HỆ THỐNG:</b>\n"
                "• <code>/status</code> : Xem tình trạng gửi streak hôm nay\n"
                "• <code>/run</code> (hoặc <code>/chay</code>) : Bấm gửi Streak ngay lập tức"
            )

        elif cmd in ["/status", "/check", "/trangthai"]:
            status_text = self.get_status_text()
            reply(status_text)

        elif cmd in ["/friends", "/ds", "/danhsach"]:
            friends = []
            if Config.FRIENDS_CSV.exists():
                with open(Config.FRIENDS_CSV, "r", encoding="utf-8") as f:
                    reader = csv.DictReader(f)
                    for r in reader:
                        u = r.get("Username", "").strip()
                        if u and not u.startswith("#"):
                            friends.append(u)
            msg = [
                f"📋 <b>Danh sách bạn bè ({len(friends)} người):</b>\n",
            ]
            for idx, u in enumerate(friends, 1):
                msg.append(f"  {idx}. @{u.lstrip('@')}")
            msg.append("\n<i>💡 Thao tác nhanh:</i>")
            msg.append("• <code>/add &lt;user&gt;</code> để thêm")
            msg.append("• <code>/edit &lt;cũ&gt; &lt;mới&gt;</code> để sửa")
            msg.append("• <code>/remove &lt;user&gt;</code> để xóa")
            reply("\n".join(msg))

        elif cmd in ["/add", "/them"]:
            if not args:
                reply("❌ Vui lòng nhập username cần thêm:\nVí dụ: <code>/add vanhh_1</code>")
                return
            new_user = args[0].strip().lstrip("@")
            friends = []
            if Config.FRIENDS_CSV.exists():
                with open(Config.FRIENDS_CSV, "r", encoding="utf-8") as f:
                    reader = csv.DictReader(f)
                    for r in reader:
                        u = r.get("Username", "").strip().lstrip("@")
                        if u:
                            friends.append(u)
            if new_user in friends:
                reply(f"⚠️ @{new_user} đã có sẵn trong danh sách rồi!")
                return
            friends.append(new_user)
            with open(Config.FRIENDS_CSV, "w", encoding="utf-8", newline="") as f:
                writer = csv.writer(f)
                writer.writerow(["Username"])
                for u in sorted(friends):
                    writer.writerow([u])
            reply(f"✅ Đã thêm <b>@{new_user}</b> vào danh sách friends.csv thành công!")

        elif cmd in ["/edit", "/sua", "/update"]:
            if len(args) < 2:
                reply("❌ Cú pháp: <code>/edit username_cu username_moi</code>\nVí dụ: <code>/edit linh_chi linh_chi.02</code>")
                return
            old_user = args[0].strip().lstrip("@")
            new_user = args[1].strip().lstrip("@")
            friends = []
            found = False
            if Config.FRIENDS_CSV.exists():
                with open(Config.FRIENDS_CSV, "r", encoding="utf-8") as f:
                    reader = csv.DictReader(f)
                    for r in reader:
                        u = r.get("Username", "").strip().lstrip("@")
                        if u == old_user:
                            friends.append(new_user)
                            found = True
                        elif u:
                            friends.append(u)
            if not found:
                reply(f"❌ Không tìm thấy @{old_user} trong danh sách bạn bè!")
                return
            with open(Config.FRIENDS_CSV, "w", encoding="utf-8", newline="") as f:
                writer = csv.writer(f)
                writer.writerow(["Username"])
                for u in sorted(friends):
                    writer.writerow([u])
            reply(f"✏️ Đã sửa thành công:\n<b>@{old_user}</b> ➔ <b>@{new_user}</b>")

        elif cmd in ["/remove", "/xoa", "/delete"]:
            if not args:
                reply("❌ Vui lòng nhập username cần xóa:\nVí dụ: <code>/remove vanhh_1</code>")
                return
            target_user = args[0].strip().lstrip("@")
            friends = []
            found = False
            if Config.FRIENDS_CSV.exists():
                with open(Config.FRIENDS_CSV, "r", encoding="utf-8") as f:
                    reader = csv.DictReader(f)
                    for r in reader:
                        u = r.get("Username", "").strip().lstrip("@")
                        if u == target_user:
                            found = True
                        elif u:
                            friends.append(u)
            if not found:
                reply(f"❌ Không tìm thấy @{target_user} trong danh sách bạn bè!")
                return
            with open(Config.FRIENDS_CSV, "w", encoding="utf-8", newline="") as f:
                writer = csv.writer(f)
                writer.writerow(["Username"])
                for u in sorted(friends):
                    writer.writerow([u])
            reply(f"🗑️ Đã xóa <b>@{target_user}</b> khỏi danh sách friends.csv!")

        elif cmd in ["/run", "/send", "/chay"]:
            if self.is_running_streak:
                reply("⚠️ Bot đang trong quá trình gửi Streak, vui lòng đợi lượt hiện tại hoàn tất!")
                return

            reply("🚀 <b>Đang kích hoạt bot gửi Streak ngầm...</b>\n<i>Vui lòng đợi 1-3 phút để nhận báo cáo kết quả!</i>")

            def run_task():
                self.is_running_streak = True
                try:
                    python_bin = Config.BASE_DIR / "venv" / "bin" / "python"
                    if not python_bin.exists():
                        python_bin = "python3"
                    cmd_line = [str(python_bin), str(Config.BASE_DIR / "main.py"), "--headless"]
                    subprocess.run(cmd_line, cwd=str(Config.BASE_DIR), timeout=300)
                except Exception as e:
                    reply(f"❌ Lỗi khi thực thi lệnh run: {e}")
                finally:
                    self.is_running_streak = False

            threading.Thread(target=run_task, daemon=True).start()

    def start_polling(self):
        """Poll Telegram updates via long polling."""
        if not self.token:
            Logger.warning("Chưa cấu hình TELEGRAM_BOT_TOKEN trong .env. Telegram Bot chưa khởi chạy.")
            return

        Logger.success("🤖 Telegram Bot Manager đang hoạt động...")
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
                            continue

                        self.handle_command(sender_chat_id, text)
            except Exception as e:
                time.sleep(5)


if __name__ == "__main__":
    bot = TelegramBotManager()
    bot.start_polling()
