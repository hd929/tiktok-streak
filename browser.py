import json
import os
import socket
import tempfile
import time
from pathlib import Path
from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.support.ui import WebDriverWait

from config import Config, Logger

COOKIE_BOOTSTRAP_URL = "https://www.tiktok.com/robots.txt"


def wait_page_ready(driver, timeout=5.0):
    """
    Block until document is interactive or complete.
    TikTok is a heavy SPA; interactive is sufficient for cookies and DOM operations.
    """
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            state = driver.execute_script("return document.readyState")
        except Exception:
            return False
        if state in ("interactive", "complete"):
            return True
        time.sleep(0.15)
    return False


def _clean_stale_profile_lock(profile_dir):
    """Xoá Singleton* nếu tiến trình Chrome đang giữ lock đã chết.

    Chrome crash (hoặc bị kill) để lại SingletonLock trỏ tới PID không còn
    tồn tại; lần chạy sau Chrome sẽ không khởi động được.
    """
    lock = profile_dir / "SingletonLock"
    try:
        if not lock.is_symlink() and not lock.exists():
            return
        target = lock.resolve().name  # dạng "arc-1800718"
        host, _, pid = target.rpartition("-")
        alive = (
            host == socket.gethostname()
            and pid.isdigit()
            and Path(f"/proc/{pid}").exists()
        )
        if alive:
            return
        for name in ("SingletonLock", "SingletonCookie", "SingletonSocket"):
            try:
                (profile_dir / name).unlink()
            except FileNotFoundError:
                pass
            except Exception:
                pass
        Logger.info("Đã dọn lock profile Chrome cũ (tiến trình đã chết).")
    except Exception:
        pass


def init_browser(headless=None, use_profile=True):
    """
    Initialize an anti-detection Selenium Chrome instance.
    """
    is_headless = Config.HEADLESS if headless is None else headless

    chrome_options = Options()

    # Stealth and anti-detection flags
    chrome_options.add_argument("--disable-blink-features=AutomationControlled")
    chrome_options.add_experimental_option("excludeSwitches", ["enable-automation", "enable-logging"])
    chrome_options.add_experimental_option("useAutomationExtension", False)

    # General browser flags
    chrome_options.add_argument("--disable-notifications")
    chrome_options.add_argument("--disable-infobars")
    chrome_options.add_argument("--no-sandbox")
    chrome_options.add_argument("--disable-dev-shm-usage")
    chrome_options.add_argument("--disable-gpu")
    chrome_options.add_argument("--remote-debugging-pipe")
    chrome_options.add_argument("--window-size=1366,768")

    # Proxy server configuration
    if Config.PROXY_SERVER:
        chrome_options.add_argument(f"--proxy-server={Config.PROXY_SERVER}")
        Logger.info(f"Sử dụng Proxy: {Config.PROXY_SERVER}")

    user_agent = (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/137.0.0.0 Safari/537.36"
    )
    chrome_options.add_argument(f"--user-agent={user_agent}")

    # Headless mode
    if is_headless:
        chrome_options.add_argument("--headless=new")
        Logger.info("Khởi chạy trình duyệt ở chế độ ngầm (Headless)")
    else:
        Logger.info("Khởi chạy trình duyệt ở chế độ hiển thị cửa sổ")

    # Persistent user profile (optional)
    if use_profile and Config.USER_DATA_DIR:
        profile_path = str(Config.USER_DATA_DIR.resolve())
        _clean_stale_profile_lock(Path(profile_path))
        chrome_options.add_argument(f"--user-data-dir={profile_path}")

    try:
        # Initialize Chrome driver
        driver = webdriver.Chrome(options=chrome_options)
    except Exception as e:
        Logger.warning(f"Không thể khởi chạy trực tiếp với Chrome mặc định ({e}). Thử khởi tạo với webdriver_manager...")
        try:
            from webdriver_manager.chrome import ChromeDriverManager
            service = Service(ChromeDriverManager().install())
            driver = webdriver.Chrome(service=service, options=chrome_options)
        except Exception as ex:
            Logger.error(f"Khởi tạo ChromeDriver thất bại: {ex}")
            raise ex

    # Stealth CDP script injection to remove navigator.webdriver
    try:
        driver.execute_cdp_cmd(
            "Page.addScriptToEvaluateOnNewDocument",
            {
                "source": """
                    Object.defineProperty(navigator, 'webdriver', {
                        get: () => undefined
                    });
                    window.chrome = {
                        runtime: {},
                        loadTimes: function() {},
                        csi: function() {},
                        app: {}
                    };
                """
            },
        )
    except Exception:
        pass

    wait = WebDriverWait(driver, 20)
    return driver, wait


def save_cookies(driver, cookies_path=None):
    """Save current browser cookies to a JSON file."""
    path = Path(cookies_path) if cookies_path else Config.COOKIES_FILE
    try:
        cookies = driver.get_cookies()
        if not cookies:
            Logger.warning("Không tìm thấy cookie nào để lưu!")
            return False

        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_path = tempfile.mkstemp(prefix=".cookies.", suffix=".tmp", dir=str(path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(cookies, f, indent=2, ensure_ascii=False)
                f.flush()
                os.fsync(f.fileno())
            os.chmod(tmp_path, 0o600)
            os.replace(tmp_path, path)
        except Exception:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
            raise
        Logger.success(f"Đã lưu {len(cookies)} cookie vào '{path.name}'")
        return True
    except Exception as e:
        Logger.error(f"Lỗi khi lưu cookies: {e}")
        return False


def load_cookies(driver, cookies_path=None, target_domain="https://www.tiktok.com"):
    """
    Load cookies into browser session from JSON file, TIKTOK_SESSION_ID, or raw cookie string.
    """
    path = Path(cookies_path) if cookies_path else Config.COOKIES_FILE
    cookies_to_add = []
    file_has_session = False

    # 1. Load from cookies.json if available
    if path.exists():
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)

            if isinstance(data, list):
                cookies_to_add.extend(data)
                file_has_session = any(
                    c.get("name") in ("sessionid", "sessionid_ss") for c in data if isinstance(c, dict)
                )
            elif isinstance(data, dict):
                for k, v in data.items():
                    cookies_to_add.append({
                        "name": str(k),
                        "value": str(v),
                        "domain": ".tiktok.com",
                        "path": "/",
                    })
                file_has_session = bool({"sessionid", "sessionid_ss"} & set(map(str, data)))
        except Exception as e:
            Logger.warning(f"Không thể đọc '{path.name}': {e}")

    # 2. Add/Override with TIKTOK_SESSION_ID if provided and file lacks session
    if not file_has_session and Config.TIKTOK_SESSION_ID:
        sid = Config.TIKTOK_SESSION_ID.strip()
        if sid:
            Logger.info("Sử dụng TIKTOK_SESSION_ID từ .env")
            cookies_to_add.extend([
                {"name": "sessionid", "value": sid, "domain": ".tiktok.com", "path": "/"},
                {"name": "sessionid_ss", "value": sid, "domain": ".tiktok.com", "path": "/"},
            ])

    # 3. Add/Override with raw cookies if provided and file lacks session
    if not file_has_session and Config.TIKTOK_COOKIE_RAW:
        for item in Config.TIKTOK_COOKIE_RAW.strip().split(";"):
            if "=" in item:
                k, v = item.strip().split("=", 1)
                cookies_to_add.append({
                    "name": k.strip(),
                    "value": v.strip(),
                    "domain": ".tiktok.com",
                    "path": "/",
                })

    if not cookies_to_add:
        Logger.warning("Không tìm thấy cookie từ file JSON hay biến môi trường .env.")
        return False

    try:
        # Navigate to a lightweight bootstrap URL on TikTok domain first
        Logger.info("Đang điều hướng đến TikTok để nạp cookie...")
        driver.get(COOKIE_BOOTSTRAP_URL)
        wait_page_ready(driver)

        def _inject(url):
            driver.get(url)
            wait_page_ready(driver)
            count = 0
            for cookie in cookies_to_add:
                if not isinstance(cookie, dict):
                    continue
                cookie_dict = {}
                for key in ["name", "value", "domain", "path", "secure", "httpOnly"]:
                    if key in cookie:
                        cookie_dict[key] = cookie[key]

                # Support expiry or expirationDate
                if "expiry" in cookie:
                    try:
                        cookie_dict["expiry"] = int(cookie["expiry"])
                    except Exception:
                        pass
                elif "expirationDate" in cookie:
                    try:
                        cookie_dict["expiry"] = int(cookie["expirationDate"])
                    except Exception:
                        pass

                # Normalize domain
                domain_val = cookie_dict.get("domain", "")
                if not domain_val or "tiktok.com" not in domain_val:
                    cookie_dict["domain"] = ".tiktok.com"
                if not cookie_dict.get("path"):
                    cookie_dict["path"] = "/"

                # Fix sameSite parameter if invalid for selenium
                if "sameSite" in cookie and cookie["sameSite"] in ["Strict", "Lax", "None"]:
                    cookie_dict["sameSite"] = cookie["sameSite"]

                try:
                    driver.add_cookie(cookie_dict)
                    count += 1
                except Exception:
                    continue
            return count

        added_count = _inject(COOKIE_BOOTSTRAP_URL)
        if added_count == 0:
            Logger.info("Thử nạp cookie trên domain chính...")
            added_count = _inject(target_domain)

        if added_count == 0:
            Logger.error("Không nạp được cookie nào vào trình duyệt.")
            return False

        Logger.success(f"Đã nạp thành công {added_count}/{len(cookies_to_add)} cookies vào phiên trình duyệt.")
        # Navigate to inbox
        driver.get(f"{target_domain}/messages?lang={Config.LANGUAGE}")
        wait_page_ready(driver)
        return True

    except Exception as e:
        Logger.error(f"Lỗi khi nạp cookies: {e}")
        return False
