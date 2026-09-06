import json
import time
from pathlib import Path
from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.support.ui import WebDriverWait

from config import Config, Logger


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

        with open(path, "w", encoding="utf-8") as f:
            json.dump(cookies, f, indent=2, ensure_ascii=False)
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

    # 1. Load from cookies.json if available
    if path.exists():
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)

            if isinstance(data, list):
                cookies_to_add.extend(data)
            elif isinstance(data, dict):
                for k, v in data.items():
                    cookies_to_add.append({
                        "name": str(k),
                        "value": str(v),
                        "domain": ".tiktok.com",
                        "path": "/",
                    })
        except Exception as e:
            Logger.warning(f"Không thể đọc '{path.name}': {e}")

    # 2. Add/Override with TIKTOK_SESSION_ID if provided
    if Config.TIKTOK_SESSION_ID:
        sid = Config.TIKTOK_SESSION_ID.strip()
        cookies_to_add.extend([
            {"name": "sessionid", "value": sid, "domain": ".tiktok.com", "path": "/"},
            {"name": "sessionid_ss", "value": sid, "domain": ".tiktok.com", "path": "/"},
        ])

    # 3. Add/Override with raw cookies if provided
    if Config.TIKTOK_COOKIE_RAW:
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
        # Navigate to domain first before injecting cookies
        Logger.info("Điều hướng đến TikTok để nạp cookie...")
        driver.get(target_domain)
        time.sleep(2)

        added_count = 0
        for cookie in cookies_to_add:
            cookie_dict = {}
            # Standard required fields
            for key in ["name", "value", "domain", "path", "expiry", "secure", "httpOnly"]:
                if key in cookie:
                    cookie_dict[key] = cookie[key]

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
                added_count += 1
            except Exception:
                continue

        Logger.success(f"Đã nạp thành công {added_count}/{len(cookies_to_add)} cookies vào phiên trình duyệt.")
        # Refresh to apply cookies
        driver.get(f"{target_domain}/messages?lang={Config.LANGUAGE}")
        time.sleep(5)
        return True

    except Exception as e:
        Logger.error(f"Lỗi khi nạp cookies: {e}")
        return False
