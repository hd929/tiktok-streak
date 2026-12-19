import os
import random
import sys
from datetime import datetime, timezone, timedelta
from pathlib import Path

VN_TZ = timezone(timedelta(hours=7))


def get_vn_now():
    """Return current datetime in Vietnam timezone (UTC+7)."""
    return datetime.now(VN_TZ)


def render_message(template, username="", nickname=""):
    """Expand {time}/{date}/... tags using Vietnam local time (UTC+7)."""
    if not template:
        return "🔥"
    now = get_vn_now()
    uname = str(username or "").strip().lstrip("@")
    nick = str(nickname or "").strip() or uname
    tags = {
        "{time}": now.strftime("%H:%M:%S"),
        "{date}": now.strftime("%d/%m/%Y"),
        "{datetime}": now.strftime("%H:%M:%S %d/%m/%Y"),
        "{hour}": now.strftime("%H"),
        "{minute}": now.strftime("%M"),
        "{second}": now.strftime("%S"),
        "{nickname}": nick,
        "{username}": "@" + uname if uname else "",
    }
    result = str(template)
    for tag, val in tags.items():
        result = result.replace(tag, val)
    return result

# Ensure UTF-8 stdout/stderr on Windows
if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

from dotenv import load_dotenv

# Initialize Colorama if available
try:
    from colorama import init, Fore, Style
    init(autoreset=True)
    COLOR_SUPPORT = True
except ImportError:
    COLOR_SUPPORT = False


# Root directory
BASE_DIR = Path(__file__).resolve().parent

# Load environment variables
ENV_FILE = BASE_DIR / ".env"
if ENV_FILE.exists():
    load_dotenv(dotenv_path=ENV_FILE)
else:
    load_dotenv()


class Logger:
    """Pretty terminal logger for TikTok Streak Auto."""

    @staticmethod
    def _format(prefix, color, message):
        if COLOR_SUPPORT:
            print(f"{color}{prefix}{Style.RESET_ALL} {message}")
        else:
            print(f"{prefix} {message}")

    @classmethod
    def info(cls, message):
        cls._format("[INFO]", Fore.CYAN if COLOR_SUPPORT else "", message)

    @classmethod
    def success(cls, message):
        cls._format("[SUCCESS]", Fore.GREEN if COLOR_SUPPORT else "", message)

    @classmethod
    def warning(cls, message):
        cls._format("[WARNING]", Fore.YELLOW if COLOR_SUPPORT else "", message)

    @classmethod
    def error(cls, message):
        cls._format("[ERROR]", Fore.RED if COLOR_SUPPORT else "", message)

    @classmethod
    def streak(cls, message):
        cls._format("[🔥 STREAK]", Fore.MAGENTA if COLOR_SUPPORT else "", message)

    @classmethod
    def banner(cls):
        border = "=" * 60
        text = "🔥 TIKTOK STREAK AUTO BOT - PRO EDITION 🔥"
        if COLOR_SUPPORT:
            print(f"{Fore.MAGENTA}{border}")
            print(f"{Fore.YELLOW}{Style.BRIGHT}{text.center(60)}")
            print(f"{Fore.MAGENTA}{border}{Style.RESET_ALL}\n")
        else:
            print(border)
            print(text.center(60))
            print(border + "\n")


class Config:
    """Centralized configuration for TikTok Streak Auto."""

    # Paths
    BASE_DIR = BASE_DIR
    COOKIES_FILE = BASE_DIR / os.getenv("COOKIES_FILE", "cookies.json")
    USER_DATA_DIR = BASE_DIR / os.getenv("USER_DATA_DIR", "chrome_profile")
    FRIENDS_CSV = BASE_DIR / os.getenv("FRIENDS_CSV", "friends.csv")
    HISTORY_FILE = BASE_DIR / os.getenv("HISTORY_FILE", "streak_history.json")

    # Proxy configuration (e.g. socks5://127.0.0.1:40000 or http://user:pass@host:port)
    PROXY_SERVER = os.getenv("PROXY_SERVER", "").strip()

    # Credentials & Manual Session/Cookie
    TIKTOK_SESSION_ID = os.getenv("TIKTOK_SESSION_ID", "").strip()
    TIKTOK_COOKIE_RAW = os.getenv("TIKTOK_COOKIE_RAW", "").strip()
    TIKTOK_USERNAME = os.getenv("TIKTOK_USERNAME", "").strip()
    TIKTOK_PASSWORD = os.getenv("TIKTOK_PASSWORD", "").strip()
    CAPTCHA_API_KEY = os.getenv("CAPTCHA_API_KEY", "").strip()

    # Message configuration
    RAW_MESSAGE = os.getenv("MESSAGE", "🔥")

    # Browser & Bot settings
    HEADLESS = os.getenv("HEADLESS", "false").lower() in ("true", "1", "yes")
    DELAY_MIN = float(os.getenv("DELAY_MIN", "6.0"))
    DELAY_MAX = float(os.getenv("DELAY_MAX", "15.0"))
    TYPING_SPEED = float(os.getenv("TYPING_SPEED", "0.08"))
    MAX_RETRIES = int(os.getenv("MAX_RETRIES", "3"))
    DRY_RUN = os.getenv("DRY_RUN", "false").lower() in ("true", "1", "yes")
    LANGUAGE = os.getenv("LANGUAGE", "vi")

    # Load overrides from config.json if present
    json_config_path = BASE_DIR / "config.json"
    if json_config_path.exists():
        try:
            import json
            with open(json_config_path, "r", encoding="utf-8") as _f:
                _dash_cfg = json.load(_f)
                if "message" in _dash_cfg and _dash_cfg["message"]:
                    RAW_MESSAGE = _dash_cfg["message"]
                if "delay_seconds" in _dash_cfg:
                    DELAY_MIN = float(_dash_cfg["delay_seconds"])
                    DELAY_MAX = DELAY_MIN + 2.0
                if "headless" in _dash_cfg:
                    HEADLESS = bool(_dash_cfg["headless"])
        except Exception:
            pass

    @classmethod
    def get_random_message(cls, custom_text=None):
        """Pick a random message from the configured pool or custom text."""
        source = custom_text if custom_text else cls.RAW_MESSAGE
        if not source:
            return "🔥"
        options = [m.strip() for m in source.split("|") if m.strip()]
        return random.choice(options) if options else "🔥"

    @classmethod
    def get_random_delay(cls, min_delay=None, max_delay=None):
        """Return a randomized float delay between min and max."""
        d_min = min_delay if min_delay is not None else cls.DELAY_MIN
        d_max = max_delay if max_delay is not None else cls.DELAY_MAX
        return round(random.uniform(d_min, d_max), 2)
