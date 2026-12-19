import time
from browser import init_browser, save_cookies
from config import Config, Logger
from tiktok_client import TikTokClient


def main():
    Logger.banner()
    Logger.info("=== CÔNG CỤ ĐĂNG NHẬP & LƯU COOKIES TIKTOK ===")
    Logger.info("1. Cửa sổ trình duyệt Chrome sẽ được mở.")
    Logger.info("2. Bạn hãy đăng nhập tài khoản TikTok của mình (quét mã QR / Email / SMS / Google...).")
    Logger.info("3. Hệ thống sẽ tự động phát hiện khi đăng nhập thành công và lưu lại file 'cookies.json'.\n")

    # Always run in visible (non-headless) mode for interactive login
    driver, wait = init_browser(headless=False, use_profile=True)
    client = TikTokClient(driver, wait)

    try:
        driver.get("https://www.tiktok.com/login")
        Logger.info("Đang chờ bạn thực hiện đăng nhập trên trình duyệt...")

        # Polling loop to check if login succeeds
        max_wait_seconds = 300  # 5 minutes
        start_time = time.time()
        logged_in = False

        while time.time() - start_time < max_wait_seconds:
            if client.is_logged_in():
                logged_in = True
                break
            time.sleep(2)

        if logged_in:
            Logger.success("🎉 Phát hiện đăng nhập THÀNH CÔNG!")
            time.sleep(3)
            save_cookies(driver, Config.COOKIES_FILE)
            Logger.success(f"Đã lưu session vào '{Config.COOKIES_FILE.name}' và thư mục profile!")
            Logger.info("Từ bây giờ, bạn có thể chạy 'python main.py' hoặc 'python scan_friends.py' hoàn toàn tự động mà không cần đăng nhập lại!")
        else:
            Logger.warning("Hết thời gian chờ hoặc chưa phát hiện đăng nhập.")
            ans = input("Bạn đã đăng nhập xong trên trình duyệt chưa? (y/n): ").strip().lower()
            if ans in ("y", "yes"):
                save_cookies(driver, Config.COOKIES_FILE)
                Logger.success("Đã lưu cookie theo xác nhận của bạn!")

    except KeyboardInterrupt:
        Logger.warning("Đã hủy bởi người dùng.")
    except Exception as e:
        Logger.error(f"Lỗi: {e}")
    finally:
        Logger.info("Đang đóng trình duyệt...")
        try:
            driver.quit()
        except Exception:
            pass


if __name__ == "__main__":
    main()
