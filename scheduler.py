import argparse
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

from config import Config, Logger


def run_streak_job(headless=True):
    """Execute main.py job."""
    Logger.info(f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] Đang kích hoạt tiến trình gửi Streak...")
    cmd = [sys.executable, str(Config.BASE_DIR / "main.py")]
    if headless:
        cmd.append("--headless")
    else:
        cmd.append("--no-headless")

    try:
        subprocess.run(cmd, check=False)
    except Exception as e:
        Logger.error(f"Lỗi khi thực thi tiến trình streak: {e}")


def main():
    parser = argparse.ArgumentParser(description="Bộ lập lịch tự động chạy TikTok Streak hàng ngày")
    parser.add_argument("--time", type=str, default="08:00", help="Giờ gửi mỗi ngày theo định dạng HH:MM (ví dụ: 08:30 hoặc 20:00)")
    parser.add_argument("--headless", action="store_true", default=True, help="Chạy ngầm ẩn cửa sổ")
    parser.add_argument("--no-headless", dest="headless", action="store_false", help="Hiện cửa sổ trình duyệt")
    parser.add_argument("--run-now", action="store_true", help="Chạy ngay 1 lần khi khởi động trước khi vào lịch trình")
    args = parser.parse_args()

    Logger.banner()
    Logger.info(f"=== BỘ ĐẶT LỊCH TỰ ĐỘNG (CHẠY MỖI NGÀY LÚC {args.time}) ===")

    if args.run_now:
        Logger.info("Thực thi ngay lần đầu tiên theo cờ --run-now...")
        run_streak_job(headless=args.headless)

    Logger.info(f"Đang chờ đến {args.time} mỗi ngày để chạy...")

    last_run_date = datetime.now().strftime("%Y-%m-%d") if args.run_now else None

    while True:
        try:
            now = datetime.now()
            current_date = now.strftime("%Y-%m-%d")

            target_h, target_m = map(int, args.time.split(":"))
            now_minutes = now.hour * 60 + now.minute
            target_minutes = target_h * 60 + target_m

            if 0 <= (now_minutes - target_minutes) <= 1 and last_run_date != current_date:
                Logger.info(f"Đến giờ hẹn ({args.time})! Đang bắt đầu gửi Streak...")
                run_streak_job(headless=args.headless)
                last_run_date = current_date
                Logger.info("Đã xong! Tiếp tục đợi ngày tiếp theo...")

            time.sleep(30)  # Check every 30 seconds
        except KeyboardInterrupt:
            Logger.warning("Đã dừng bộ lập lịch.")
            break
        except Exception as e:
            Logger.error(f"Lỗi scheduler: {e}")
            time.sleep(60)


if __name__ == "__main__":
    main()
