import argparse
from browser import init_browser
from config import Config, Logger
from tiktok_client import TikTokClient


def main():
    parser = argparse.ArgumentParser(description="Quét danh sách bạn bè từ hộp thư TikTok và xuất ra friends.csv")
    parser.add_argument("--headless", action="store_true", default=Config.HEADLESS, help="Chạy ngầm không hiện cửa sổ")
    parser.add_argument("--scrolls", type=int, default=3, help="Số lần cuộn danh sách hội thoại để tải thêm bạn bè")
    parser.add_argument("--output", type=str, default=str(Config.FRIENDS_CSV), help="Đường dẫn file CSV xuất danh sách")
    parser.add_argument("--all", dest="streak_only", action="store_false", default=True, help="Quét tất cả bạn bè (thay vì chỉ lọc người đang giữ chuỗi)")
    args = parser.parse_args()

    Logger.banner()
    Logger.info("=== QUÉT DANH SÁCH BẠN BÈ TIKTOK (LỌC STREAK) ===")

    driver, wait = init_browser(headless=args.headless, use_profile=True)
    client = TikTokClient(driver, wait)

    try:
        if not client.ensure_authenticated():
            Logger.error("Vui lòng đăng nhập trước bằng lệnh 'python login.py'!")
            return

        friends = client.scan_all_friends(
            scroll_rounds=args.scrolls,
            output_csv=args.output,
            streak_only=args.streak_only
        )
        Logger.success(f"Hoàn thành! Tìm thấy tổng cộng {len(friends)} bạn bè.")

    except KeyboardInterrupt:
        Logger.warning("Đã dừng bởi người dùng.")
    except Exception as e:
        Logger.error(f"Lỗi trong quá trình quét: {e}")
    finally:
        Logger.info("Đang đóng trình duyệt...")
        try:
            driver.quit()
        except Exception:
            pass


if __name__ == "__main__":
    main()
