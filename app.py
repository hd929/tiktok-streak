import os
import sys
import json
import time
import socket
import argparse
import threading
import webbrowser
from urllib.parse import urlparse, parse_qs
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)
os.chdir(BASE_DIR)

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

from config import Config
from dashboard_utils import (
    load_config,
    save_config,
    load_friends,
    save_friends,
    init_browser,
    login_with_cookies,
    save_cookies,
    scan_friends,
    send_messages_to_selected
)
from friends_manager import add_friend as add_friend_validated, toggle_friend

# ----------------- BIẾN TOÀN CỤC & NHẬT KÝ -----------------
LOG_BUFFER = []
LOG_LOCK = threading.Lock()
TASK_LOCK = threading.Lock()
CURRENT_TASK = {"name": "", "is_running": False}
STOP_EVENT = threading.Event()
TASK_THREAD = None


def add_log(message):
    timestamp = time.strftime("[%H:%M:%S]")
    line = f"{timestamp} {message}"
    print(line)
    with LOG_LOCK:
        LOG_BUFFER.append(line)
        if len(LOG_BUFFER) > 600:
            LOG_BUFFER.pop(0)


def get_logs(since_index=0):
    with LOG_LOCK:
        if since_index < len(LOG_BUFFER):
            return LOG_BUFFER[since_index:], len(LOG_BUFFER)
        return [], len(LOG_BUFFER)


def clear_logs():
    with LOG_LOCK:
        LOG_BUFFER.clear()


# ----------------- TÁC VỤ NỀN (BACKGROUND THREADS) -----------------

def run_background_task(task_name, target_func):
    global TASK_THREAD
    with TASK_LOCK:
        if CURRENT_TASK["is_running"]:
            return False, "Đang có tác vụ khác đang chạy!"

        STOP_EVENT.clear()
        CURRENT_TASK["name"] = task_name
        CURRENT_TASK["is_running"] = True

        def wrapper():
            try:
                target_func()
            except Exception as e:
                add_log(f"[Lỗi]: {e}")
            finally:
                CURRENT_TASK["name"] = ""
                CURRENT_TASK["is_running"] = False
                add_log(f"[Hoàn thành] Tác vụ '{task_name}' đã kết thúc.")

        TASK_THREAD = threading.Thread(target=wrapper, daemon=True)
        TASK_THREAD.start()
        return True, "Đã khởi chạy tác vụ."


def task_scan_friends():
    add_log("Bắt đầu quét danh sách bạn bè từ TikTok...")
    cfg = load_config()
    is_headless = cfg.get("headless", True)
    browser = None
    try:
        browser, wait = init_browser(headless=is_headless)
        login_with_cookies(browser, wait, log_cb=add_log)
        scan_friends(browser, wait, log_cb=add_log, should_stop=lambda: STOP_EVENT.is_set())
    finally:
        if browser:
            browser.quit()


def task_send_messages():
    add_log("Bắt đầu gửi tin nhắn duy trì streak cho bạn bè được chọn...")
    cfg = load_config()
    is_headless = cfg.get("headless", True)
    msg = cfg.get("message", "Streak")
    delay = cfg.get("delay_seconds", 3)
    browser = None
    try:
        browser, wait = init_browser(headless=is_headless)
        login_with_cookies(browser, wait, log_cb=add_log)
        send_messages_to_selected(
            browser, wait,
            message=msg,
            delay_sec=delay,
            log_cb=add_log,
            should_stop=lambda: STOP_EVENT.is_set()
        )
    finally:
        if browser:
            browser.quit()


def task_login_and_save_cookies():
    add_log("Đang mở trình duyệt Chrome để đăng nhập TikTok...")
    browser = None
    try:
        browser, wait = init_browser(headless=False)
        browser.get("https://www.tiktok.com/login/qrcode")
        add_log("Chrome đã mở. Hãy quét mã QR trên điện thoại hoặc đăng nhập.")
        add_log("Hệ thống sẽ tự động lưu cookies sau khi bạn đăng nhập thành công...")

        logged_in = False
        start_time = time.time()
        while time.time() - start_time < 180:
            if STOP_EVENT.is_set():
                add_log("Đã hủy quá trình đăng nhập.")
                return
            try:
                _ = browser.current_url
                cookies = browser.get_cookies() or []
                has_session = any(c and c.get("name") in ["sessionid", "sessionid_ss", "sid_tt"] for c in cookies)
                if has_session:
                    logged_in = True
                    break
            except Exception:
                add_log("Cửa sổ trình duyệt đã bị đóng.")
                break
            time.sleep(2)

        if logged_in:
            time.sleep(2)
            save_cookies(browser, Config.COOKIES_FILE)
            add_log("[Thành công] Đã lưu cookies vào file 'cookies.json'!")
        else:
            add_log("[Thông báo] Quá trình đăng nhập đã dừng hoặc chưa hoàn tất.")
    except Exception as e:
        add_log(f"[Lỗi]: {e}")
    finally:
        if browser:
            try:
                browser.quit()
            except Exception:
                pass


def reset_all_data():
    """Xóa toàn bộ dữ liệu bạn bè, cookies, cấu hình để đưa tool về trạng thái trắng."""
    # 1. Xóa danh sách bạn bè
    save_friends([])

    # 2. Xóa cookies
    try:
        if Config.COOKIES_FILE.exists():
            Config.COOKIES_FILE.unlink()
    except Exception:
        try:
            Config.COOKIES_FILE.write_text("[]", encoding="utf-8")
        except Exception:
            pass

    # 3. Đưa cấu hình về mặc định
    default_cfg = {
        "message": "Streak",
        "delay_seconds": 3,
        "headless": True
    }
    save_config(default_cfg)

    # 4. Xóa nhật ký
    clear_logs()
    add_log("[Hệ thống] Đã xóa toàn bộ dữ liệu. Công cụ đã trở về trạng thái ban đầu.")


# ----------------- HTTP REQUEST HANDLER -----------------

class DashboardHandler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        # Tắt log mặc định của HTTP server để console sạch sẽ
        pass

    def send_json(self, data, status_code=200):
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status_code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def read_json_body(self):
        try:
            length = int(self.headers.get("Content-Length", 0) or 0)
        except ValueError:
            raise ValueError("Content-Length không hợp lệ")
        if length <= 0:
            return {}
        if length > 1_000_000:
            raise ValueError("Body quá lớn")
        raw = self.rfile.read(length).decode("utf-8")
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise ValueError("Body phải là JSON object")
        return data

    def send_bad_request(self, message):
        self.send_json({"success": False, "error": message}, 400)

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path

        if path in ["/", "/index.html"]:
            html_path = os.path.join(os.path.dirname(__file__), "web", "index.html")
            if os.path.exists(html_path):
                with open(html_path, "rb") as f:
                    content = f.read()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(content)))
                self.end_headers()
                self.wfile.write(content)
            else:
                self.send_error(404, "Không tìm thấy file web/index.html")
            return

        # API: Status
        if path == "/api/status":
            cookies_file = Config.COOKIES_FILE
            has_cookies = cookies_file.exists() and cookies_file.stat().st_size > 50
            cookies_count = 0
            if has_cookies:
                try:
                    with open(cookies_file, "r", encoding="utf-8") as f:
                        cookies_count = len(json.load(f))
                except Exception:
                    pass

            self.send_json({
                "has_cookies": has_cookies,
                "cookies_count": cookies_count,
                "is_running": CURRENT_TASK["is_running"],
                "task_name": CURRENT_TASK["name"]
            })
            return

        # API: Config
        if path == "/api/config":
            self.send_json(load_config())
            return

        # API: Friends list
        if path == "/api/friends":
            self.send_json(load_friends())
            return

        # API: Logs
        if path == "/api/logs":
            query = parse_qs(parsed.query)
            since = int(query.get("since", [0])[0])
            logs, next_idx = get_logs(since)
            self.send_json({"logs": logs, "next_index": next_idx})
            return

        self.send_error(404, "Not Found")

    def do_POST(self):
        parsed = urlparse(self.path)
        path = parsed.path

        try:
            self._handle_post(path)
        except json.JSONDecodeError:
            self.send_bad_request("JSON không hợp lệ")
        except ValueError as e:
            self.send_bad_request(str(e))
        except Exception as e:
            add_log(f"[Lỗi HTTP] {self.command} {path}: {e}")
            self.send_json({"success": False, "error": "Lỗi xử lý yêu cầu"}, 500)

    def _handle_post(self, path):
        # API: Save Config
        if path == "/api/config":
            data = self.read_json_body()
            cfg = load_config()
            if "message" in data:
                msg = str(data["message"] or "").strip()
                if not msg:
                    raise ValueError("Nội dung tin nhắn không được để trống")
                cfg["message"] = msg[:500]
            if "delay_seconds" in data:
                try:
                    delay = int(float(data["delay_seconds"]))
                except (TypeError, ValueError):
                    raise ValueError("Giãn cách phải là số")
                cfg["delay_seconds"] = max(1, min(600, delay))
            if "headless" in data:
                cfg["headless"] = bool(data["headless"])
            save_config(cfg)
            add_log("[Cấu hình] Đã cập nhật cài đặt.")
            self.send_json({"success": True})
            return

        # API: Toggle Friend Enabled
        if path == "/api/friends/toggle":
            data = self.read_json_body()
            username = str(data.get("username", "")).strip().lstrip("@").lower()
            if not username:
                raise ValueError("Thiếu username")
            ok, message, _ = toggle_friend(username)
            self.send_json({"success": ok, "error": None if ok else message})
            return

        # API: Select All / Deselect All
        if path == "/api/friends/select-all":
            data = self.read_json_body()
            state = bool(data.get("state", True))
            friends = load_friends()
            for f in friends:
                f["enabled"] = state
            save_friends(friends)
            add_log(f"Đã {'chọn tất cả' if state else 'bỏ chọn tất cả'} bạn bè.")
            self.send_json({"success": True})
            return

        # API: Add Friend
        if path == "/api/friends/add":
            data = self.read_json_body()
            u = str(data.get("username", "")).strip().lstrip("@")
            nick = str(data.get("nickname", "")).strip() or u
            if not u:
                self.send_bad_request("Username không hợp lệ")
                return
            ok, message = add_friend_validated(u, nick)
            if not ok:
                self.send_bad_request(message)
                return
            add_log(f"Đã thêm bạn bè thủ công: {nick} (@{u})")
            self.send_json({"success": True})
            return

        # API: Delete Friend
        if path == "/api/friends/delete":
            data = self.read_json_body()
            username = str(data.get("username", "")).strip().lstrip("@").lower()
            if not username:
                raise ValueError("Thiếu username")
            friends = load_friends()
            friends = [f for f in friends if f.get("username", "").lower() != username]
            save_friends(friends)
            add_log(f"Đã xóa bạn bè: @{username}")
            self.send_json({"success": True})
            return

        # API: Clear Logs
        if path == "/api/logs/clear":
            clear_logs()
            self.send_json({"success": True})
            return

        # API: Start Scan
        if path == "/api/scan":
            ok, msg = run_background_task("Quét bạn bè từ TikTok", task_scan_friends)
            self.send_json({"success": ok, "message": msg})
            return

        # API: Start Send
        if path == "/api/send":
            friends = load_friends()
            selected = [f for f in friends if f.get("enabled", True)]
            if not selected:
                self.send_json({"success": False, "error": "Không có bạn bè nào được chọn để gửi tin nhắn!"})
                return
            ok, msg = run_background_task("Gửi tin nhắn Streak", task_send_messages)
            self.send_json({"success": ok, "message": msg})
            return

        # API: Stop Task
        if path == "/api/stop":
            STOP_EVENT.set()
            add_log("[Yêu cầu] Đang gửi tín hiệu dừng tác vụ...")
            self.send_json({"success": True})
            return

        # API: Login & Save Cookies
        if path == "/api/login-cookies":
            ok, msg = run_background_task("Đăng nhập TikTok", task_login_and_save_cookies)
            self.send_json({"success": ok, "message": msg})
            return

        # API: Reset All Data
        if path == "/api/reset-data":
            if CURRENT_TASK["is_running"]:
                self.send_json({"success": False, "error": "Không thể xóa dữ liệu khi đang có tác vụ chạy!"}, 400)
                return
            reset_all_data()
            self.send_json({"success": True})
            return

        self.send_error(404, "Not Found")


# ----------------- HÀM KHỞI TẠO VÀ CHẠY SERVER -----------------

def find_free_port(start_port=5000):
    for port in range(start_port, start_port + 30):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            if s.connect_ex(("127.0.0.1", port)) != 0:
                return port
    return start_port


def main():
    parser = argparse.ArgumentParser(description="TikTok Streak Manager - local web dashboard")
    parser.add_argument("--port", type=int, default=None, help="Cổng HTTP (mặc định tự chọn từ 5000)")
    parser.add_argument("--no-browser", action="store_true", help="Không tự động mở trình duyệt")
    args = parser.parse_args()

    port = args.port or find_free_port(5000)
    server_address = ("127.0.0.1", port)
    httpd = ThreadingHTTPServer(server_address, DashboardHandler)

    url = f"http://localhost:{port}"
    print("=" * 65)
    print(" TIKTOK STREAK MANAGER - LOCAL WEB DASHBOARD (SHADCN LIGHT)")
    print("=" * 65)
    print(f"-> Máy chủ local đang chạy tại: {url}")
    if not args.no_browser:
        print("-> Đang tự động mở trình duyệt...")
    print("-> Nhấn Ctrl + C để dừng máy chủ bất cứ lúc nào.")
    print("-" * 65)

    add_log(f"Máy chủ cục bộ đã khởi động tại {url}")

    # Tự động mở Chrome hoặc trình duyệt mặc định (trừ khi --no-browser)
    if not args.no_browser:
        threading.Thread(target=lambda: (time.sleep(0.8), webbrowser.open(url)), daemon=True).start()

    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nĐang tắt máy chủ...")
    finally:
        httpd.server_close()
        print("Máy chủ đã dừng.")


if __name__ == "__main__":
    main()
