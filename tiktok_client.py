import csv
import json
import os
import random
import re
import time
from datetime import datetime, timezone, timedelta
from pathlib import Path

VN_TZ = timezone(timedelta(hours=7))


def get_vn_now():
    """Return current datetime in Vietnam timezone (UTC+7)."""
    return datetime.now(VN_TZ)

from selenium.webdriver.common.action_chains import ActionChains
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.support import expected_conditions as EC

from browser import load_cookies, save_cookies
from config import Config, Logger, get_vn_now, render_message
from friends_manager import atomic_write_text

VN_TZ = timezone(timedelta(hours=7))


class StreakHistory:
    """Manages recording and checking streak messages sent per day."""

    def __init__(self, file_path=None):
        self.file_path = Path(file_path) if file_path else Config.HISTORY_FILE
        self.data = self._load()

    def _load(self):
        if not self.file_path.exists():
            return {}
        try:
            with open(self.file_path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}

    def _save(self):
        try:
            atomic_write_text(
                self.file_path,
                json.dumps(self.data, indent=2, ensure_ascii=False),
            )
        except Exception as e:
            Logger.error(f"Không thể lưu streak_history.json: {e}")

    @staticmethod
    def get_today_key():
        return get_vn_now().strftime("%Y-%m-%d")

    def has_sent_today(self, username):
        today = self.get_today_key()
        user_clean = username.lower().lstrip("@")
        return user_clean in self.data.get(today, {})

    def mark_sent_today(self, username, message, status="success"):
        today = self.get_today_key()
        if today not in self.data:
            self.data[today] = {}
        user_clean = username.lower().lstrip("@")
        self.data[today][user_clean] = {
            "time": get_vn_now().strftime("%H:%M:%S"),
            "message": message,
            "status": status,
        }
        self._save()


class TikTokClient:
    """Core automation client for interacting with TikTok web messaging."""

    def __init__(self, driver, wait):
        self.driver = driver
        self.wait = wait
        self.history = StreakHistory()

    def _debug_screenshot(self, filename="debug.png"):
        """Save a debug screenshot safely without crashing."""
        try:
            path = Config.BASE_DIR / filename
            self.driver.save_screenshot(str(path))
        except Exception:
            pass

    def is_logged_in(self, max_retries=3):
        """Check if current session is authenticated with retry for slower network/page load."""
        for attempt in range(max_retries):
            try:
                # 1. Ưu tiên cookie phiên: sau khi quét QR, TikTok có thể vẫn
                #    giữ URL /login trong lúc SPA chuyển trang, nên phải kiểm
                #    tra cookie TRƯỚC khi loại theo URL.
                cookies = {c["name"]: c["value"] for c in self.driver.get_cookies()}
                if "sessionid" in cookies or "sessionid_ss" in cookies:
                    return True

                current_url = self.driver.current_url
                if "/login" in current_url:
                    return False

                # 2. Check title / URL
                title = self.driver.title or ""
                if "/messages" in current_url and "login" not in current_url.lower():
                    return True
                if "Tin nhắn" in title or "Inbox" in title or "TikTok" in title:
                    return True

                # 3. Check for avatar or profile icon / messages icon
                indicators = [
                    (By.CSS_SELECTOR, '[data-e2e="profile-icon"]'),
                    (By.CSS_SELECTOR, 'img[alt*="avatar"], img[class*="avatar"]'),
                    (By.XPATH, '//a[contains(@href, "/@")]'),
                    (By.CSS_SELECTOR, '[data-e2e="inbox-icon"]'),
                    (By.XPATH, '//div[contains(@class, "chat-list") or contains(@class, "DivChatList")]'),
                ]

                for by, selector in indicators:
                    elements = self.driver.find_elements(by, selector)
                    if elements and any(el.is_displayed() for el in elements):
                        return True

            except Exception:
                pass

            if attempt < max_retries - 1:
                time.sleep(2)

        return False

    def ensure_authenticated(self):
        """Ensure the browser is logged in via cookies or credentials."""
        Logger.info("Đang kiểm tra trạng thái xác thực...")

        # 1. Try loading cookies from .env (TIKTOK_SESSION_ID or TIKTOK_COOKIE_RAW) or cookies.json
        if Config.TIKTOK_SESSION_ID or Config.TIKTOK_COOKIE_RAW or Config.COOKIES_FILE.exists():
            if load_cookies(self.driver, Config.COOKIES_FILE):
                if self.is_logged_in():
                    Logger.success("Xác thực thành công bằng Cookie / Session ID!")
                    return True
                else:
                    Logger.warning("Cookie / Session ID không hợp lệ hoặc đã hết hạn.")

        # 2. Try login with username/password fallback if provided
        if Config.TIKTOK_USERNAME and Config.TIKTOK_PASSWORD:
            Logger.info("Đang thử đăng nhập bằng tài khoản & mật khẩu từ .env...")
            return self.login_with_credentials(Config.TIKTOK_USERNAME, Config.TIKTOK_PASSWORD)

        Logger.error("Chưa có phiên đăng nhập hợp lệ! Hãy chạy 'python login.py' để đăng nhập lưu cookie.")
        return False

    def login_with_credentials(self, username, password):
        """Login using credentials with ocacaptcha fallback."""
        try:
            self.driver.get("https://www.tiktok.com/login/phone-or-email/email")
            time.sleep(3)

            actions = ActionChains(self.driver, duration=550)

            user_input = self.wait.until(
                EC.presence_of_element_located((By.XPATH, '//input[@name="username" or @placeholder="Email or Username"]'))
            )
            user_input.clear()
            user_input.send_keys(username)
            time.sleep(1)

            pass_input = self.wait.until(
                EC.presence_of_element_located((By.XPATH, '//input[@type="password" or contains(@autocomplete, "password")]'))
            )
            pass_input.clear()
            pass_input.send_keys(password)
            time.sleep(1)

            # Click login button
            login_btn = self.wait.until(
                EC.element_to_be_clickable(
                    (By.XPATH, '//button[@type="submit" or contains(@class, "StyledButton") or contains(text(), "Log in") or contains(text(), "Đăng nhập")]')
                )
            )
            login_btn.click()
            time.sleep(4)

            # Check captcha
            if Config.CAPTCHA_API_KEY:
                try:
                    from ocacaptcha import oca_solve_captcha
                    Logger.info("Đang giải CAPTCHA tự động bằng ocacaptcha API...")
                    oca_solve_captcha(self.driver, actions, Config.CAPTCHA_API_KEY, "tiktokcircle", 10)
                    time.sleep(3)
                except Exception as ce:
                    Logger.warning(f"Không thể giải captcha tự động: {ce}")

            # Verify login status
            if self.is_logged_in():
                Logger.success("Đăng nhập bằng tài khoản thành công!")
                save_cookies(self.driver)
                return True
            else:
                Logger.error("Đăng nhập tài khoản chưa thành công. Vui lòng kiểm tra lại thông tin hoặc CAPTCHA/2FA.")
                return False
        except Exception as e:
            Logger.error(f"Lỗi khi đăng nhập bằng thông tin tài khoản: {e}")
            return False

    def navigate_to_inbox(self):
        """Navigate to TikTok direct messages page."""
        inbox_url = f"https://www.tiktok.com/messages?lang={Config.LANGUAGE}"
        if "/messages" not in self.driver.current_url:
            Logger.info(f"Đang mở hộp thư TikTok: {inbox_url}")
            self.driver.get(inbox_url)
            time.sleep(4)
        return True

    def find_element_with_fallbacks(self, selectors, timeout=10):
        """Try multiple (By, selector) tuples until one is found."""
        start_time = time.time()
        while time.time() - start_time < timeout:
            for by, pattern in selectors:
                try:
                    elements = self.driver.find_elements(by, pattern)
                    for el in elements:
                        if el.is_displayed():
                            return el
                except Exception:
                    continue
            time.sleep(0.5)
        return None

    def find_all_elements_with_fallbacks(self, selectors):
        """Return all elements matching the first working selector."""
        for by, pattern in selectors:
            try:
                elements = self.driver.find_elements(by, pattern)
                visible = [el for el in elements if el.is_displayed()]
                if visible:
                    return visible
            except Exception:
                continue
        return []

    def get_conversation_elements(self, timeout=8):
        """Find all conversation items in the inbox sidebar."""
        selectors = [
            (By.CSS_SELECTOR, '[data-e2e="dm-new-conversation-item"]'),
            (By.XPATH, '//div[contains(@class, "DivItemWrapper")]'),
            (By.XPATH, '//p[@data-e2e="dm-new-conversation-nickname"]/ancestor::div[contains(@class, "DivItemWrapper")]'),
            (By.CSS_SELECTOR, '[data-e2e="chat-item"]'),
            (By.XPATH, '//div[contains(@class, "PInfoNickname")]/ancestor::div[@role="listitem" or contains(@class, "Item") or @data-e2e]'),
            (By.XPATH, '//div[contains(@class, "PInfoNickname")]'),
            (By.XPATH, '//p[contains(@class, "PInfoNickname")]'),
            (By.CSS_SELECTOR, 'div[class*="PInfoNickname"]'),
            (By.XPATH, '//div[contains(@class, "DivChatList")]//div[contains(@class, "Info")]'),
            (By.XPATH, '//ul[contains(@class, "chat")]//li'),
        ]
        deadline = time.time() + timeout
        while True:
            items = self.find_all_elements_with_fallbacks(selectors)
            if items or time.time() >= deadline:
                return items
            time.sleep(0.4)

    def _current_chat_username(self):
        """Username shown in the active chat header of the dm-new UI, or None."""
        try:
            for el in self.driver.find_elements(By.CSS_SELECTOR, 'p[data-e2e="chat-uniqueid"]'):
                if el.is_displayed():
                    name = (el.text or "").strip().lstrip("@")
                    if re.fullmatch(r"[A-Za-z0-9._-]+", name):
                        return name
        except Exception:
            pass
        return None

    def _scroll_conversation_list(self, to_top=False, delta=500):
        """Scroll the inbox conversation list (dm-new virtualized list first, old selectors as fallback)."""
        try:
            return bool(self.driver.execute_script("""
                const root = document.querySelector('[data-e2e="dm-new-conversation-list"]');
                const scrollable = (node) => {
                    const oy = getComputedStyle(node).overflowY;
                    return /(auto|scroll)/.test(oy) && node.scrollHeight > node.clientHeight + 10;
                };
                let el = null;
                if (root) {
                    for (const node of [root, ...root.querySelectorAll('*')]) {
                        if (scrollable(node)) { el = node; break; }
                    }
                }
                if (!el) {
                    const olds = document.querySelectorAll('div[class*="ChatList"], div[class*="chat-list"], ul[class*="chat"], div[role="list"], div[class*="DivSideNav"]');
                    for (const node of olds) { if (scrollable(node)) { el = node; break; } }
                }
                if (!el) return false;
                if (arguments[0]) { el.scrollTop = 0; } else { el.scrollTop += arguments[1]; }
                return true;
            """, bool(to_top), delta))
        except Exception:
            return False

    def extract_username_from_conversation(self, element=None):
        """Extract the recipient's username from the currently active chat header."""
        try:
            new_ui = bool(self.driver.find_elements(By.CSS_SELECTOR, '[data-e2e="dm-new-conversation-list"]'))
            before = self._current_chat_username() if new_ui else None
            if element:
                if new_ui:
                    # dm-new list is virtualized: JS click works without scrolling a node the list may recycle
                    self.driver.execute_script("arguments[0].click();", element)
                else:
                    self.driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", element)
                    time.sleep(0.3)
                    self.driver.execute_script("arguments[0].click();", element)
            if new_ui:
                if element:
                    # Header keeps the previous chat until the clicked one renders: wait for the change
                    deadline = time.time() + 4
                    while time.time() < deadline:
                        current = self._current_chat_username()
                        if current and current != before:
                            return current
                        time.sleep(0.15)
                return self._current_chat_username()
            if element:
                time.sleep(1.2)

            current = self._current_chat_username()
            if current:
                return current

            # 1. Target the active chat header specifically (old DOM)
            headers = self.driver.find_elements(
                By.XPATH,
                '//div[contains(@class, "DivChatHeader") or contains(@class, "ChatRoomHeader")]'
            )
            for header in headers:
                txt = header.text or ""
                # Skip group chats
                if "thành viên" in txt.lower() or "members" in txt.lower():
                    continue

                # Priority A: Check <a> tags inside header
                links = header.find_elements(By.XPATH, './/a[contains(@href, "/@")]')
                for link in links:
                    href = link.get_attribute("href") or ""
                    if "/video/" not in href and "/photo/" not in href:
                        match = re.search(r"/@([a-zA-Z0-9._-]+)(?:[?#/]|$)", href)
                        if match and not match.group(1).isdigit():
                            return match.group(1)

                # Priority B: Check text inside header
                match = re.search(r"@([a-zA-Z0-9._-]+)", txt)
                if match and not match.group(1).isdigit():
                    return match.group(1)

            return None
        except Exception as e:
            Logger.warning(f"Lỗi khi trích xuất username từ hội thoại: {e}")
            return None

    def scan_all_friends(self, scroll_rounds=3, output_csv=None, streak_only=True):
        """
        Scan friends from inbox. If streak_only=True, only includes conversations
        with active streak stickers / nudge exchanges.
        """
        self.navigate_to_inbox()
        from friends_manager import load_friends, save_friends

        mode_text = "CHỈ bạn bè đang giữ chuỗi Streak 🔥" if streak_only else "TẤT CẢ cuộc hội thoại"
        Logger.info(f"Bắt đầu quét ({mode_text}) từ hộp thư (Số lần cuộn: {scroll_rounds})...")

        for _ in range(scroll_rounds):
            try:
                self._scroll_conversation_list(delta=800)
                time.sleep(1.5)
            except Exception:
                pass

        items = self.get_conversation_elements()
        Logger.info(f"Tìm thấy tổng cộng {len(items)} cuộc trò chuyện trong hộp thư.")

        existing_friends = load_friends()
        existing_map = {f["username"].lower(): f for f in existing_friends}

        found_users = []
        scanned_usernames = []
        seen_scanned = set()
        # If the list is already curated (has disabled entries), don't auto-enable
        # newly discovered conversations — otherwise one scan could re-select
        # everyone the user deliberately turned off.
        default_enabled = all(f.get("enabled", True) for f in existing_friends)

        # Collect first so the sidebar DOM is not re-rendered mid-scan by a save.
        for idx, item in enumerate(items):
            try:
                username = self.extract_username_from_conversation(item)
                if not username or username.lower() in found_users:
                    continue

                found_users.append(username.lower())
                item_text = item.text or ""

                # Check inside chat room for stickers / flames (prefer chat room, not sidebar)
                chat_room = self.driver.find_elements(
                    By.CSS_SELECTOR,
                    'div[class*="DivChatRoom"], div[class*="ChatRoom"], div[class*="MessageList"], [data-e2e="dm-new-message-list"]',
                )
                stickers = self.driver.find_elements(
                    By.XPATH,
                    "//img[contains(@src, 'sticker') or contains(@src, 'emoji') or contains(@alt, 'sticker') or contains(@alt, '🔥') or contains(@class, 'Sticker')]"
                )
                if chat_room:
                    room_text = chat_room[0].text
                else:
                    room_text = self.driver.find_element(By.TAG_NAME, "body").text

                is_streak = False
                if "Bạn đã gửi một nhãn" in item_text or "nhãn dán" in item_text or "sticker" in item_text.lower():
                    is_streak = True
                elif len(stickers) >= 2 or "🔥" in room_text:
                    is_streak = True

                if streak_only and not is_streak:
                    Logger.info(f"[{idx+1}/{len(items)}] Bỏ qua (không giữ Streak): @{username}")
                    continue

                Logger.streak(f"[{idx+1}/{len(items)}] Ghi nhận: @{username}")
                scanned_usernames.append(username)
                if username.lower() not in existing_map and username.lower() not in seen_scanned:
                    seen_scanned.add(username.lower())
                    new_item = {
                        "username": username,
                        "nickname": username,
                        "enabled": default_enabled,
                        "status": "Chưa gửi"
                    }
                    existing_friends.append(new_item)
                    existing_map[username.lower()] = new_item

            except Exception:
                continue

        self.last_scan_found = list(found_users)
        saved = save_friends(existing_friends)
        if output_csv:
            target = Path(output_csv).resolve()
            if target != Config.FRIENDS_CSV.resolve():
                rows = ["Username,Nickname,Enabled,Status"]
                for item in saved:
                    import csv as _csv
                    import io as _io
                    buf = _io.StringIO()
                    _csv.writer(buf, lineterminator="").writerow([
                        item["username"], item["nickname"], item["enabled"], item["status"]
                    ])
                    rows.append(buf.getvalue())
                try:
                    atomic_write_text(target, "\n".join(rows) + "\n")
                    Logger.info(f"Đã xuất danh sách ra '{target}'")
                except Exception as e:
                    Logger.error(f"Không thể ghi file CSV '{target}': {e}")
        Logger.success(f"Hoàn tất quét! Đã cập nhật {len(saved)} bạn bè vào hệ thống.")
        return [f["username"] for f in saved]

    def human_type(self, element, text, speed=None):
        """Simulate human typing with full support for Unicode emojis (🔥) and DraftJS rich text."""
        base_speed = speed if speed is not None else Config.TYPING_SPEED
        try:
            element.click()
        except Exception:
            pass
        time.sleep(0.3)

        for char in text:
            if ord(char) > 0xFFFF:
                # Emojis outside BMP (e.g. 🔥 U+1F525)
                try:
                    self.driver.execute_cdp_cmd("Input.insertText", {"text": char})
                except Exception:
                    self.driver.execute_script("document.execCommand('insertText', false, arguments[0]);", char)
            else:
                try:
                    element.send_keys(char)
                except Exception:
                    self.driver.execute_cdp_cmd("Input.insertText", {"text": char})
            time.sleep(random.uniform(base_speed * 0.4, base_speed * 1.6))

        # Force React / Draft.js state update
        try:
            element.send_keys(Keys.SPACE)
            element.send_keys(Keys.BACKSPACE)
        except Exception:
            pass

    def _resolve_message(self, user_clean, custom_message=None):
        """Pick a message from the pool and expand template tags (VN timezone)."""
        template = Config.get_random_message(custom_message)
        nickname = user_clean
        try:
            from friends_manager import load_friends
            for f in load_friends():
                if f["username"].lower() == user_clean.lower():
                    nickname = f.get("nickname") or user_clean
                    break
        except Exception:
            pass
        return render_message(template, user_clean, nickname)

    def _composer_text(self):
        """Return the current text inside the chat composer, or None if not found."""
        try:
            return self.driver.execute_script("""
                const el = document.querySelector('[data-e2e="dm-new-input-editor"] .public-DraftEditor-content, .public-DraftEditor-content, div[contenteditable="true"][role="textbox"], [data-e2e="chat-input"]');
                if (!el) return null;
                return (el.innerText || el.textContent || '').trim();
            """)
        except Exception:
            return None

    def _chat_contains_message(self, msg):
        """Best-effort check that the last chat bubble contains the sent text."""
        try:
            needle = " ".join(str(msg).split())
            return bool(self.driver.execute_script("""
                const needle = arguments[0];
                const nodes = document.querySelectorAll('[data-e2e="dm-new-message-text"], [class*="DivMessage"], [class*="ChatMessage"], [class*="MessageContent"], [data-e2e*="message"]');
                for (const n of nodes) {
                    const t = (n.innerText || n.textContent || '').replace(/\\s+/g, ' ').trim();
                    if (t && t.includes(needle)) return true;
                }
                return false;
            """, needle))
        except Exception:
            return False

    def _press_enter(self):
        """Send Enter through CDP raw key events; fall back to send_keys."""
        try:
            for event_type in ("rawKeyDown", "keyUp"):
                self.driver.execute_cdp_cmd("Input.dispatchKeyEvent", {
                    "type": event_type,
                    "windowsVirtualKeyCode": 13,
                    "nativeVirtualKeyCode": 13,
                    "unmodifiedText": "\r",
                    "text": "\r",
                })
            return
        except Exception:
            pass
        try:
            body = self.driver.find_element(By.TAG_NAME, "body")
            body.send_keys(Keys.RETURN)
        except Exception:
            pass

    def _click_send_button(self):
        try:
            return bool(self.driver.execute_script("""
                const btn = document.querySelector('[data-e2e="dm-new-send-btn"], [data-e2e="chat-send-button"], button[aria-label="Send"], div[class*="SendButton"]');
                if (btn) { (btn.closest('[role="button"], button') || btn).click(); return true; }
                return false;
            """))
        except Exception:
            return False

    def _attempt_send(self, user_clean, msg, dry_run=False):
        """One full attempt: find chat, open it, type, send, verify."""
        self.navigate_to_inbox()

        # Reset sidebar scroll to top before searching
        try:
            self._scroll_conversation_list(to_top=True)
            time.sleep(0.5)
        except Exception:
            pass

        # 2. Find and open target conversation
        items = self.get_conversation_elements()
        if len(items) < 3:
            time.sleep(2)
            self._scroll_conversation_list(delta=400)
            time.sleep(1)
            items = self.get_conversation_elements()

        target_found = False
        target_item = None

        friend_nickname = ""
        try:
            from friends_manager import load_friends
            for f in load_friends():
                if f.get("username", "").lower() == user_clean.lower():
                    nick = (f.get("nickname") or "").strip()
                    if nick and nick.lower() != user_clean.lower():
                        friend_nickname = nick.lower()
                    break
        except Exception:
            pass

        # Prioritize sidebar items containing username (or saved nickname) in text
        candidate_items = []
        other_items = []
        for it in items:
            try:
                txt = (it.text or "").lower()
                if user_clean.lower() in txt or (friend_nickname and friend_nickname in txt):
                    candidate_items.append(it)
                else:
                    other_items.append(it)
            except Exception:
                other_items.append(it)
        ordered_items = candidate_items + other_items

        for item in ordered_items:
            try:
                current_user = self.extract_username_from_conversation(item)
                if current_user and current_user.lower() == user_clean.lower():
                    target_found = True
                    target_item = item
                    break
            except Exception:
                continue

        # Scroll the sidebar list down to discover older conversations
        if not target_found:
            for _ in range(4):
                self._scroll_conversation_list(delta=500)
                time.sleep(1.2)
                more_items = self.get_conversation_elements()
                for item in more_items:
                    try:
                        current_user = self.extract_username_from_conversation(item)
                        if current_user and current_user.lower() == user_clean.lower():
                            target_found = True
                            target_item = item
                            break
                    except Exception:
                        continue
                if target_found:
                    break

        if not target_found:
            Logger.error(f"❌ Không tìm thấy cuộc trò chuyện của @{user_clean} trong hộp thư!")
            return False

        # 3. Locate chat input; composer can lag behind chat header, so re-open and retry
        input_selectors = [
            (By.CSS_SELECTOR, '[data-e2e="dm-new-input-editor"] .public-DraftEditor-content[contenteditable="true"]'),
            (By.CSS_SELECTOR, '[data-e2e="dm-new-input-editor"] [contenteditable="true"][role="textbox"]'),
            (By.XPATH, '//div[contains(@class, "public-DraftEditor-content") and @contenteditable="true"]'),
            (By.XPATH, '//div[@contenteditable="true" and @role="textbox"]'),
            (By.XPATH, '//div[@contenteditable="true"]'),
            (By.CSS_SELECTOR, '.public-DraftEditor-content'),
            (By.CSS_SELECTOR, '[data-e2e="chat-input"]'),
        ]

        chat_input = self.find_element_with_fallbacks(input_selectors, timeout=12)
        for attempt in range(2):
            if chat_input:
                break
            Logger.warning(f"⚠️ Ô nhập chưa sẵn sàng cho @{user_clean}, mở lại hội thoại (lần {attempt + 1}/2)...")
            try:
                self.driver.execute_script("if (document.activeElement) document.activeElement.blur();")
                if target_item is not None:
                    self.driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", target_item)
                    time.sleep(0.3)
                    self.driver.execute_script("arguments[0].click();", target_item)
                    time.sleep(1.5)
            except Exception:
                pass
            chat_input = self.find_element_with_fallbacks(input_selectors, timeout=8)

        if not chat_input:
            self._debug_screenshot("debug_chat_input_missing.png")
            Logger.error(f"❌ Không tìm thấy ô nhập tin nhắn cho @{user_clean}!")
            return False

        if dry_run:
            Logger.streak(f"[DRY-RUN] Sẽ gửi tới @{user_clean}: '{msg}' (Không gửi thật)")
            return True

        # 4. Type, send, and verify the message actually left the composer
        self.human_type(chat_input, msg)
        time.sleep(0.8)
        self._press_enter()
        time.sleep(1.2)

        composer_after = self._composer_text()
        if composer_after == "" or self._chat_contains_message(msg):
            sent = True
        elif composer_after:
            # Text still sitting in the composer: try the send button, then Enter again
            if not self._click_send_button():
                self._press_enter()
            time.sleep(1.5)
            composer_after = self._composer_text()
            sent = (composer_after == "") or self._chat_contains_message(msg)
        else:
            # Composer not locatable after send; cannot disprove delivery, stay optimistic
            sent = True

        if not sent:
            self._debug_screenshot("debug_send_unverified.png")
            Logger.warning(f"⚠️ Tin nhắn tới @{user_clean} chưa rời ô nhập sau khi gửi.")
            return False

        Logger.streak(f"✅ Đã gửi thành công tới @{user_clean}: '{msg}'")
        self.history.mark_sent_today(user_clean, msg, status="success")
        return True

    def send_streak_message(self, username, custom_message=None, dry_run=False, force=False, _retry=0):
        """Send a streak message with full-flow retries and delivery verification."""
        user_clean = username.strip().lstrip("@")

        if not force and self.history.has_sent_today(user_clean):
            Logger.info(f"⏭️ Bỏ qua @{user_clean} (Đã gửi streak hôm nay)")
            return True

        msg = self._resolve_message(user_clean, custom_message)

        attempts = max(1, Config.MAX_RETRIES + 1)
        for attempt in range(attempts):
            if attempt:
                Logger.info(f"🔄 Thử lại lần {attempt}/{Config.MAX_RETRIES} cho @{user_clean}...")
                time.sleep(2)
            try:
                if self._attempt_send(user_clean, msg, dry_run=dry_run):
                    return True
            except Exception as e:
                Logger.error(f"❌ Lỗi khi gửi tin nhắn cho @{user_clean}: {e}")
                try:
                    self._debug_screenshot("debug_send_error.png")
                except Exception:
                    pass
        return False
