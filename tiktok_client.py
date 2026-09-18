import csv
import json
import os
import random
import re
import time
from datetime import datetime
from pathlib import Path

from selenium.webdriver.common.action_chains import ActionChains
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.support import expected_conditions as EC

from browser import load_cookies, save_cookies
from config import Config, Logger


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
            with open(self.file_path, "w", encoding="utf-8") as f:
                json.dump(self.data, f, indent=2, ensure_ascii=False)
        except Exception as e:
            Logger.error(f"Không thể lưu streak_history.json: {e}")

    @staticmethod
    def get_today_key():
        return datetime.now().strftime("%Y-%m-%d")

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
            "time": datetime.now().strftime("%H:%M:%S"),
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

    def is_logged_in(self, max_retries=3):
        """Check if current session is authenticated with retry for slower network/page load."""
        for attempt in range(max_retries):
            try:
                current_url = self.driver.current_url
                if "/login" in current_url:
                    return False

                # 1. Check cookies for session id
                cookies = {c["name"]: c["value"] for c in self.driver.get_cookies()}
                if "sessionid" in cookies or "sessionid_ss" in cookies:
                    return True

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

    def get_conversation_elements(self):
        """Find all conversation items in the inbox sidebar."""
        selectors = [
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
        return self.find_all_elements_with_fallbacks(selectors)

    def extract_username_from_conversation(self, element=None):
        """Extract the recipient's username from the currently active chat header."""
        try:
            if element:
                self.driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", element)
                time.sleep(0.3)
                self.driver.execute_script("arguments[0].click();", element)
                time.sleep(1.2)

            # 1. Target the chat header specifically
            header_selectors = [
                '//div[contains(@class, "DivChatHeader")]',
                '//div[contains(@class, "ChatRoomHeader")]',
                '//div[contains(@class, "Header") and not(contains(@class, "DivSideNav"))]',
            ]
            for h_sel in header_selectors:
                headers = self.driver.find_elements(By.XPATH, h_sel)
                for header in headers:
                    # Check <a> tags inside header
                    links = header.find_elements(By.XPATH, './/a[contains(@href, "/@")]')
                    for link in links:
                        href = link.get_attribute("href") or ""
                        if "/video/" not in href and "/photo/" not in href:
                            match = re.search(r"/@([a-zA-Z0-9._-]+)(?:[?#/]|$)", href)
                            if match and not match.group(1).isdigit():
                                return match.group(1)

                    # Check text inside header
                    txt = header.text or ""
                    match = re.search(r"@([a-zA-Z0-9._-]+)", txt)
                    if match and not match.group(1).isdigit():
                        return match.group(1)

            # 2. Fallback: search profile links excluding video/photo across page
            links = self.driver.find_elements(By.XPATH, "//a[contains(@href, '/@') and not(contains(@href, '/video/')) and not(contains(@href, '/photo/'))]")
            for link in links:
                txt = link.text or ""
                if "@" in txt:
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
        csv_file = Path(output_csv) if output_csv else Config.FRIENDS_CSV

        mode_text = "CHỈ bạn bè đang giữ chuỗi Streak 🔥" if streak_only else "TẤT CẢ cuộc hội thoại"
        Logger.info(f"Bắt đầu quét ({mode_text}) từ hộp thư (Số lần cuộn: {scroll_rounds})...")

        for _ in range(scroll_rounds):
            try:
                self.driver.execute_script("window.scrollBy(0, 800);")
                time.sleep(1.5)
            except Exception:
                pass

        items = self.get_conversation_elements()
        Logger.info(f"Tìm thấy tổng cộng {len(items)} cuộc trò chuyện trong hộp thư.")

        streak_friends = []
        all_friends = []

        for idx, item in enumerate(items):
            try:
                # Scroll item into view & click
                self.driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", item)
                time.sleep(0.3)
                self.driver.execute_script("arguments[0].click();", item)
                time.sleep(1.2)

                username = self.extract_username_from_conversation(item)
                if not username or username in all_friends:
                    continue

                all_friends.append(username)
                item_text = item.text or ""

                # Check inside chat room for stickers / flames
                stickers = self.driver.find_elements(
                    By.XPATH,
                    "//img[contains(@src, 'sticker') or contains(@src, 'emoji') or contains(@alt, 'sticker') or contains(@alt, '🔥') or contains(@class, 'Sticker')]"
                )
                body_text = self.driver.find_element(By.TAG_NAME, "body").text

                is_streak = False
                if "Bạn đã gửi một nhãn" in item_text or "nhãn dán" in item_text or "sticker" in item_text.lower():
                    is_streak = True
                elif len(stickers) >= 2 or "🔥" in body_text:
                    is_streak = True

                if is_streak:
                    streak_friends.append(username)
                    Logger.streak(f"[{idx+1}/{len(items)}] Phát hiện đang giữ Streak: @{username}")
                else:
                    Logger.info(f"[{idx+1}/{len(items)}] Bỏ qua (không giữ Streak): @{username}")

            except Exception as e:
                continue

        # Determine output list
        final_list = streak_friends if streak_only else all_friends

        # Write out to CSV
        try:
            with open(csv_file, "w", encoding="utf-8", newline="") as f:
                writer = csv.writer(f)
                writer.writerow(["Username"])
                for u in sorted(final_list):
                    writer.writerow([u])
            Logger.success(f"Hoàn tất quét! Đã lưu {len(final_list)} bạn bè vào '{csv_file.name}'.")
        except Exception as e:
            Logger.error(f"Không thể lưu file CSV: {e}")

        return final_list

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

    def send_streak_message(self, username, custom_message=None, dry_run=False, force=False, _retry=0):
        """
        Send a streak message to a specific friend.
        """
        user_clean = username.strip().lstrip("@")

        if not force and self.history.has_sent_today(user_clean):
            Logger.info(f"⏭️ Bỏ qua @{user_clean} (Đã gửi streak hôm nay)")
            return True

        self.navigate_to_inbox()

        # Reset sidebar scroll to top before searching
        try:
            self.driver.execute_script("""
                const lists = document.querySelectorAll('div[class*="ChatList"], div[class*="chat-list"], ul[class*="chat"], div[role="list"], div[class*="DivSideNav"]');
                lists.forEach(l => l.scrollTop = 0);
            """)
            time.sleep(0.5)
        except Exception:
            pass

        # 2. Find and open target conversation
        items = self.get_conversation_elements()
        if len(items) < 3:
            time.sleep(2)
            self.driver.execute_script("window.scrollBy(0, 400);")
            time.sleep(1)
            items = self.get_conversation_elements()

        target_found = False

        # Try visible items first
        for idx in range(len(items)):
            current_items = self.get_conversation_elements()
            if idx >= len(current_items):
                break
            item = current_items[idx]
            try:
                self.driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", item)
                time.sleep(0.3)
                self.driver.execute_script("arguments[0].click();", item)
                time.sleep(1.2)

                current_user = self.extract_username_from_conversation()
                if current_user and current_user.lower() == user_clean.lower():
                    target_found = True
                    break
            except Exception:
                continue

        # If not found yet, scroll the sidebar list down to discover older conversations
        if not target_found:
            for _ in range(4):
                self.driver.execute_script("""
                    const lists = document.querySelectorAll('div[class*="ChatList"], div[class*="chat-list"], ul[class*="chat"], div[role="list"], div[class*="DivSideNav"]');
                    lists.forEach(l => l.scrollTop += 500);
                """)
                time.sleep(1.2)
                more_items = self.get_conversation_elements()
                for item in more_items:
                    try:
                        self.driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", item)
                        time.sleep(0.3)
                        self.driver.execute_script("arguments[0].click();", item)
                        time.sleep(1.2)
                        current_user = self.extract_username_from_conversation()
                        if current_user and current_user.lower() == user_clean.lower():
                            target_found = True
                            break
                    except Exception:
                        continue
                if target_found:
                    break

        if not target_found:
            Logger.error(f"❌ Không tìm thấy cuộc trò chuyện của @{user_clean} trong hộp thư!")
            return False

        # 3. Locate chat input element
        input_selectors = [
            (By.XPATH, '//div[contains(@class, "public-DraftEditor-content") and @contenteditable="true"]'),
            (By.XPATH, '//div[@contenteditable="true" and @role="textbox"]'),
            (By.XPATH, '//div[@contenteditable="true"]'),
            (By.CSS_SELECTOR, '.public-DraftEditor-content'),
            (By.CSS_SELECTOR, '[data-e2e="chat-input"]'),
        ]

        chat_input = self.find_element_with_fallbacks(input_selectors, timeout=8)
        if not chat_input:
            Logger.error(f"❌ Không tìm thấy ô nhập tin nhắn cho @{user_clean}!")
            return False

        # 4. Prepare message text
        msg = Config.get_random_message(custom_message)

        if dry_run:
            Logger.streak(f"[DRY-RUN] Sẽ gửi tới @{user_clean}: '{msg}' (Không gửi thật)")
            return True

        # 5. Type and send message
        try:
            self.human_type(chat_input, msg)
            time.sleep(0.8)

            sent = False
            try:
                self.driver.execute_cdp_cmd("Input.dispatchKeyEvent", {
                    "type": "rawKeyDown",
                    "windowsVirtualKeyCode": 13,
                    "nativeVirtualKeyCode": 13,
                    "unmodifiedText": "\r",
                    "text": "\r"
                })
                self.driver.execute_cdp_cmd("Input.dispatchKeyEvent", {
                    "type": "keyUp",
                    "windowsVirtualKeyCode": 13,
                    "nativeVirtualKeyCode": 13,
                    "unmodifiedText": "\r",
                    "text": "\r"
                })
                sent = True
            except Exception:
                pass

            if not sent:
                try:
                    chat_input.send_keys(Keys.RETURN)
                except Exception:
                    pass

            time.sleep(2)
            Logger.streak(f"✅ Đã gửi thành công tới @{user_clean}: '{msg}'")
            self.history.mark_sent_today(user_clean, msg, status="success")
            return True

        except Exception as e:
            Logger.error(f"❌ Lỗi khi gửi tin nhắn cho @{user_clean}: {e}")
            if _retry < Config.MAX_RETRIES:
                Logger.info(f"🔄 Thử lại lần {_retry + 1}/{Config.MAX_RETRIES} cho @{user_clean}...")
                time.sleep(2)
                return self.send_streak_message(username, custom_message, dry_run, force, _retry + 1)
            return False
