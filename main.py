import argparse
import csv
import json
import time
from pathlib import Path

from browser import init_browser
from config import Config, Logger, get_vn_now
from friends_manager import get_active_usernames
from tiktok_client import TikTokClient


def load_targets_from_file(custom_path):
    """Load usernames from a CSV (Username[/Enabled]) or JSON friend list."""
    path = Path(custom_path)
    targets = []
    if path.suffix.lower() == ".json":
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            data = data.get("friends") or data.get("targets") or []
        for item in data if isinstance(data, list) else []:
            if isinstance(item, str):
                u, enabled = item, True
            elif isinstance(item, dict):
                u = str(item.get("username", ""))
                enabled = bool(item.get("enabled", True))
            else:
                continue
            u = u.strip().lstrip("@")
            if u and enabled:
                targets.append(u)
        return targets

    with open(path, "r", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for row in reader:
            u = (row.get("Username") or "").strip().lstrip("@")
            if not u or u.startswith("#"):
                continue
            enabled_val = str(row.get("Enabled", "True")).strip().lower()
            if enabled_val in ("false", "0", "no", "off"):
                continue
            targets.append(u)
    return targets


def parse_args():
    parser = argparse.ArgumentParser(
        description="🔥 TikTok Streak Auto - Tự động gửi tin nhắn duy trì chuỗi Streak hàng ngày 🔥"
    )
    parser.add_argument("--headless", action="store_true", default=Config.HEADLESS, help="Chạy ẩn danh/không hiện cửa sổ")
    parser.add_argument("--no-headless", dest="headless", action="store_false", help="Hiện cửa sổ trình duyệt khi chạy")
    parser.add_argument("--dry-run", action="store_true", default=Config.DRY_RUN, help="Chạy thử nghiệm, không gửi tin nhắn thật")
    parser.add_argument("--force", action="store_true", help="Bắt buộc gửi lại ngay cả khi hôm nay đã gửi")
    parser.add_argument("--user", type=str, default=None, help="Chỉ gửi tin nhắn tới một username cụ thể (ví dụ: --user vanhh_1)")
    parser.add_argument("--message", type=str, default=None, help="Nội dung tin nhắn tùy chỉnh (phân cách bởi | để random)")
    parser.add_argument("--file", type=str, default=None, help="Đường dẫn tới file CSV/JSON danh sách bạn bè tùy chỉnh")
    parser.add_argument("--delay-min", type=float, default=Config.DELAY_MIN, help="Thời gian nghỉ tối thiểu giữa 2 người (giây)")
    parser.add_argument("--delay-max", type=float, default=Config.DELAY_MAX, help="Thời gian nghỉ tối đa giữa 2 người (giây)")
    return parser.parse_args()


def main():
    args = parse_args()
    Logger.banner()

    # Determine targets
    if args.user:
        targets = [args.user.strip().lstrip("@")]
        Logger.info(f"Chế độ mục tiêu đơn: Gửi tới @{targets[0]}")
    elif args.file:
        custom_path = Path(args.file)
        if not custom_path.exists():
            Logger.error(f"File tùy chỉnh '{args.file}' không tồn tại!")
            return
        targets = []
        try:
            targets = load_targets_from_file(custom_path)
        except Exception as e:
            Logger.error(f"Lỗi khi đọc file '{args.file}': {e}")
            return
        Logger.info(f"Đã tải {len(targets)} bạn bè từ file tùy chỉnh '{custom_path.name}'")
    else:
        targets = get_active_usernames()
        if not targets:
            Logger.warning("Danh sách bạn bè đang trống hoặc chưa bật ai!")
            Logger.info("Gợi ý: Hãy chạy 'python scan_friends.py' để tự động quét bạn bè từ hộp thư hoặc dùng Telegram bot /add.")
            return
        Logger.info(f"Đã tải {len(targets)} bạn bè được bật (enabled) từ hệ thống quản lý bạn bè.")

    if args.dry_run:
        Logger.warning("⚠️  Đang chạy ở chế độ DRY-RUN (Chỉ kiểm tra, KHÔNG gửi tin nhắn thật) ⚠️")

    # Initialize Browser and TikTokClient
    driver, wait = init_browser(headless=args.headless, use_profile=True)
    client = TikTokClient(driver, wait)

    success_count = 0
    skipped_count = 0
    failed_count = 0

    try:
        # Check authentication
        if not client.ensure_authenticated():
            Logger.error("Chưa đăng nhập! Vui lòng chạy 'python login.py' để đăng nhập lưu cookie trước.")
            try:
                from telegram_bot import send_telegram_message
                send_telegram_message(
                    "⚠️ <b>Không gửi được streak hôm nay</b>\n"
                    "Phiên đăng nhập TikTok không còn hiệu lực.\n"
                    "Mở bot và dùng <code>/login</code> để quét mã QR đăng nhập lại."
                )
            except Exception:
                pass
            return

        details = []
        total = len(targets)
        for idx, username in enumerate(targets, 1):
            Logger.info(f"\n--- [{idx}/{total}] Đang xử lý: @{username} ---")

            # Check if already sent today
            if not args.force and client.history.has_sent_today(username):
                Logger.info(f"⏭️ Bỏ qua @{username} (Đã gửi streak hôm nay)")
                skipped_count += 1
                details.append((username, "skipped", None))
                continue

            # Send streak message
            ok = client.send_streak_message(
                username=username,
                custom_message=args.message,
                dry_run=args.dry_run,
                force=args.force,
            )

            if ok:
                success_count += 1
                now_str = get_vn_now().strftime("%H:%M")
                details.append((username, "success", now_str))
            else:
                failed_count += 1
                details.append((username, "failed", None))

            # Sleep randomized delay between targets
            if idx < total:
                delay = Config.get_random_delay(args.delay_min, args.delay_max)
                Logger.info(f"⏳ Nghỉ ngẫu nhiên {delay}s trước khi gửi tiếp...")
                time.sleep(delay)

        # Summary
        print("\n" + "=" * 50)
        Logger.info("📊 TỔNG KẾT KẾT QUẢ GỬI STREAK:")
        Logger.success(f"  • Thành công: {success_count}")
        Logger.info(f"  • Bỏ qua (Đã gửi hôm nay): {skipped_count}")
        if failed_count > 0:
            Logger.error(f"  • Thất bại: {failed_count}")
        print("=" * 50 + "\n")

        # Send Telegram notification if configured
        try:
            from telegram_bot import send_streak_report
            send_streak_report(total, success_count, skipped_count, failed_count, details)
        except Exception as te:
            Logger.warning(f"Không thể gửi báo cáo Telegram: {te}")

    except KeyboardInterrupt:
        Logger.warning("\nQuá trình đã bị ngắt bởi người dùng.")
    except Exception as e:
        Logger.error(f"Đã xảy ra lỗi không mong muốn: {e}")
    finally:
        Logger.info("Đang dọn dẹp và đóng trình duyệt...")
        try:
            driver.quit()
        except Exception:
            pass


if __name__ == "__main__":
    main()
