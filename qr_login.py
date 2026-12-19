"""Đăng nhập TikTok bằng mã QR (headless) và gửi ảnh QR qua Telegram.

Luồng hoạt động:
  1. Mở Chromium ẩn (headless) ở trang đăng nhập QR của TikTok.
  2. Đợi canvas QR thực sự có nội dung (tránh gửi ảnh trắng), chụp và phóng to
     rồi gửi qua Telegram để người dùng quét bằng app TikTok.
  3. QR TikTok tự hết hạn sau ~40-60 giây nên module tự tạo/tải lại mã và gửi
     mã mới theo chu kỳ cho tới khi có cookie phiên (sessionid) hoặc hết giờ.
  4. Khi đăng nhập thành công: lưu cookies.json + profile để các lần chạy sau
     dùng lại, không cần đăng nhập nữa.
"""

import time
from pathlib import Path

from selenium.webdriver.common.by import By

from browser import init_browser, save_cookies
from config import Config, Logger
from tiktok_client import TikTokClient

QR_FILE = Config.BASE_DIR / "qr_login.png"
LOGIN_URL = "https://www.tiktok.com/login/qrcode"

# Đo tỉ lệ pixel đen trên canvas QR (0..1). QR thật thường ~0.2-0.4.
QR_DARK_JS = """
const c = arguments[0];
if (!c || !c.getContext) return -1;
const ctx = c.getContext('2d');
if (!ctx) return -1;
const d = ctx.getImageData(0, 0, c.width, c.height).data;
let dark = 0;
for (let i = 0; i < d.length; i += 4) {
  if (d[i] < 110 && d[i+1] < 110 && d[i+2] < 110) dark++;
}
return dark / (c.width * c.height);
"""


def _session_names(driver):
    try:
        return {c.get("name") for c in driver.get_cookies() if isinstance(c, dict)}
    except Exception:
        return set()


def _has_session_cookie(driver):
    """True nếu trình duyệt đã có cookie phiên TikTok (sessionid)."""
    return bool({"sessionid", "sessionid_ss"} & _session_names(driver))


def _dark_ratio(driver, el):
    try:
        val = driver.execute_script(QR_DARK_JS, el)
        return float(val)
    except Exception:
        return -1.0


def _find_qr_element(driver):
    """Trả về (element, ratio) của QR đang hiển thị, hoặc (None, 0)."""
    candidates = []
    for by, sel in (
        (By.TAG_NAME, "canvas"),
        (By.CSS_SELECTOR, "img[src*='qrcode']"),
        (By.CSS_SELECTOR, "img[src^='data:image']"),
        (By.CSS_SELECTOR, "div[class*='qrcode'] img"),
        (By.CSS_SELECTOR, "div[class*='Qrcode'] img"),
    ):
        try:
            for el in driver.find_elements(by, sel):
                size = el.size or {}
                if not el.is_displayed():
                    continue
                if size.get("width", 0) >= 110 and size.get("height", 0) >= 110:
                    candidates.append(el)
        except Exception:
            continue

    best, best_ratio = None, 0.0
    for el in candidates:
        ratio = _dark_ratio(driver, el)
        if ratio > best_ratio:
            best, best_ratio = el, ratio
    if best is not None and best_ratio >= 0.05:
        return best, best_ratio
    return None, best_ratio


def _is_blank_file(path):
    try:
        from PIL import Image

        with Image.open(path) as img:
            g = img.convert("L")
            hist = g.histogram()
            dark = sum(hist[:100])
            total = sum(hist) or 1
            return (dark / total) < 0.02
    except Exception:
        return False


def _enlarge(path, target=440):
    try:
        from PIL import Image

        with Image.open(path) as img:
            if max(img.size) < target:
                img = img.resize((target, target), Image.NEAREST)
                img.save(path)
    except Exception:
        pass


def _find_code_input(driver):
    """Tìm ô nhập mã xác minh 2 bước trên trang TikTok (nếu có)."""
    selectors = [
        (By.CSS_SELECTOR, "input[autocomplete='one-time-code']"),
        (By.CSS_SELECTOR, "input[inputmode='numeric']"),
        (By.CSS_SELECTOR, "input[type='tel']"),
        (By.CSS_SELECTOR, "input[name*='code' i]"),
        (By.CSS_SELECTOR, "input[id*='code' i]"),
        (By.CSS_SELECTOR, "input[placeholder*='code' i]"),
        (By.XPATH, "//input[contains(@placeholder,'mã') or contains(@placeholder,'Mã')]"),
    ]
    for by, sel in selectors:
        try:
            for el in driver.find_elements(by, sel):
                if el.is_displayed() and el.is_enabled():
                    return el
        except Exception:
            continue
    return None


def _submit_code(driver, el, code):
    """Nhập mã xác minh và bấm nút tiếp tục."""
    from selenium.webdriver.common.keys import Keys

    try:
        el.click()
    except Exception:
        pass
    try:
        el.clear()
    except Exception:
        pass
    el.send_keys(code)
    time.sleep(0.6)

    # tick "tin cậy thiết bị" nếu có, để lần sau không hỏi lại
    for label in ("Trust this device", "Don't ask again", "Remember this device",
                  "Tin cậy thiết bị", "Ghi nhớ thiết bị", "Không hỏi lại"):
        try:
            cb = driver.find_element(
                By.XPATH,
                f"//*[self::label or self::div or self::span][contains(normalize-space(.),'{label}')]"
                f"//input[@type='checkbox'] | //input[@type='checkbox'][ancestor::*[contains(.,'{label}')]]",
            )
            if cb.is_displayed() and not cb.is_selected():
                cb.click()
        except Exception:
            pass

    submitted = False
    for text in ("Next", "Continue", "Verify", "Submit", "Confirm",
                 "Tiếp tục", "Xác minh", "Xác nhận", "Đăng nhập"):
        try:
            btn = driver.find_element(
                By.XPATH,
                f"//button[contains(normalize-space(.),'{text}') and not(@disabled)]",
            )
            if btn.is_displayed():
                driver.execute_script("arguments[0].click();", btn)
                submitted = True
                break
        except Exception:
            continue

    if not submitted:
        try:
            el.send_keys(Keys.ENTER)
        except Exception:
            pass
    return True


def _wait_for_qr(driver, timeout=25):
    """Đợi tới khi trang vẽ xong QR. Trả về element hoặc None."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        el, ratio = _find_qr_element(driver)
        if el is not None:
            return el
        try:
            driver.execute_script("window.scrollBy(0, 0);")
        except Exception:
            pass
        time.sleep(1.0)
    return None


def _verify_method_page(driver):
    """Nếu TikTok đang ở trang chọn phương thức xác minh, trả về danh sách
    (nhãn, element) của các lựa chọn; ngược lại trả về []."""
    try:
        body = (driver.find_element(By.TAG_NAME, "body").text or "").lower()
    except Exception:
        return []
    markers = (
        "verify it's really you",
        "verify it’s really you",
        "verify it is really you",
        "verify your identity",
        "before you continue, verify",
        "choose a way to verify",
        "choose how to verify",
        "select a verification method",
        "how would you like to verify",
        "two-step verification",
        "chọn cách xác minh",
        "chọn phương thức xác minh",
        "xác minh danh tính",
        "xác minh 2 bước",
    )
    if not any(m in body for m in markers):
        return []

    # TikTok dùng class dạng "pc-home-item-XXXX" (chữ thường) cho từng lựa chọn,
    # nên phải so khớp class không phân biệt hoa/thường.
    lower = "translate(@class,'ABCDEFGHIJKLMNOPQRSTUVWXYZ','abcdefghijklmnopqrstuvwxyz')"
    try:
        candidates = driver.find_elements(
            By.XPATH,
            "//button | //*[@role='button'] | //label"
            f" | //*[contains({lower},'item')]"
            f" | //*[contains({lower},'option')]"
            f" | //*[contains({lower},'method')]",
        )
    except Exception:
        candidates = []

    keys = ("phone", "điện thoại", "text message", "sms", "tin nhắn",
            "email", "authenticator", "ứng dụng xác thực", "password", "mật khẩu")
    raw = []
    for el in candidates:
        try:
            if not el.is_displayed():
                continue
            # gộp xuống dòng / khoảng trắng thừa thành một dòng cho dễ đọc
            label = " ".join((el.text or "").split())
            if not label or len(label) > 120:
                continue
            low = label.lower()
            key = next((k for k in keys if low == k or low.startswith(k + " ")), None)
            if key is None and any(k in low for k in keys):
                key = next(k for k in keys if k in low)
            if key is None:
                continue
            raw.append((key, label, el))
        except Exception:
            continue

    # mỗi phương thức có nhiều lớp div lồng nhau: giữ nhãn ngắn nhất (hàng gốc)
    best, order = {}, []
    for key, label, el in raw:
        if key not in best:
            best[key] = (label[:70], el)
            order.append(key)
        elif len(label) < len(best[key][0]):
            best[key] = (label[:70], el)
    methods = [best[k] for k in order][:6]
    if methods:
        Logger.info("Phương thức xác minh tìm thấy: " + ", ".join(l for l, _ in methods))
    return methods


def _click_method(driver, el):
    """Bấm hàng lựa chọn xác minh. Ưu tiên phần tử cha .pc-home-item-... vì
    phần tử chứa chữ thường chỉ là lớp mô tả bên trong."""
    target = el
    try:
        node = el
        for _ in range(3):
            node = node.find_element(By.XPATH, "./..")
            cls = (node.get_attribute("class") or "").lower()
            if "item-" in cls and "desc" not in cls and "content" not in cls:
                target = node
                break
    except Exception:
        pass
    driver.execute_script(
        "arguments[0].scrollIntoView({block:'center'});", target
    )
    time.sleep(0.3)
    driver.execute_script("arguments[0].click();", target)
    return target


def _auto_pick_method(methods):
    """Chọn phương thức xác minh mặc định khi người dùng không trả lời."""
    prefs = []
    if Config.TIKTOK_PASSWORD:
        prefs.append("password")
    prefs += ["phone", "điện thoại", "text message", "sms", "tin nhắn",
              "email", "authenticator", "xác thực"]
    for pref in prefs:
        for label, el in methods:
            if pref in label.lower():
                return label, el
    for label, el in methods:
        if not Config.TIKTOK_PASSWORD and "password" in label.lower():
            continue
        return label, el
    return methods[0]


def _qr_expired(driver):
    """True nếu trang báo mã QR đã hết hạn (cần mã mới)."""
    try:
        body = (driver.find_element(By.TAG_NAME, "body").text or "").lower()
    except Exception:
        return False
    markers = (
        "qr code expired",
        "mã qr đã hết hạn",
        "mã qr hết hạn",
        "expired",
        "hết hạn",
        "click to refresh",
        "nhấn để làm mới",
        "tải lại mã",
    )
    return any(m in body for m in markers)


def _qr_scanned(driver):
    """True nếu trang TikTok đang ở trạng thái 'QR code scanned' (đã quét,
    đang chờ xác nhận trên điện thoại)."""
    try:
        body = (driver.find_element(By.TAG_NAME, "body").text or "").lower()
    except Exception:
        return False
    markers = (
        "qr code scanned",
        "đã quét mã qr",
        "quét mã qr thành công",
        "scan successful",
        "scanned successfully",
        "mã qr đã được quét",
    )
    return any(m in body for m in markers)


def capture_qr(driver, out_path=None):
    """Chụp ảnh QR thật ra file PNG. Trả về Path hoặc None."""
    out = Path(out_path) if out_path else QR_FILE
    el = _wait_for_qr(driver, timeout=15)
    if el is None:
        # thử tải lại trang một lần để xin mã mới
        try:
            driver.refresh()
            time.sleep(2)
            el = _wait_for_qr(driver, timeout=15)
        except Exception:
            el = None

    if el is not None:
        try:
            el.screenshot(str(out))
            if not _is_blank_file(out):
                _enlarge(out)
                return out
        except Exception as e:
            Logger.warning(f"Không chụp được phần tử QR ({e}), thử chụp toàn trang...")

    # Fallback: chụp toàn trang, cắt vùng QR ở giữa
    try:
        driver.save_screenshot(str(out))
        try:
            from PIL import Image

            with Image.open(out) as img:
                w, h = img.size
                side = int(min(w, h) * 0.5)
                left = (w - side) // 2
                top = int(h * 0.2)
                img.crop((left, top, left + side, top + side)).save(out)
            _enlarge(out)
        except Exception:
            pass
        if not _is_blank_file(out):
            return out
        return None
    except Exception as e:
        Logger.error(f"Không chụp được ảnh QR: {e}")
        return None


def open_login_session(headless=True):
    """Mở trình duyệt và vào trang đăng nhập QR. Trả về (driver, wait, client)."""
    driver, wait = init_browser(headless=headless, use_profile=True)
    client = TikTokClient(driver, wait)
    driver.get(LOGIN_URL)
    time.sleep(3)
    _wait_for_qr(driver, timeout=20)
    return driver, wait, client


def qr_login_flow(
    send_photo=None,
    notify=None,
    timeout=600,
    refresh_every=45,
    stop_event=None,
    code_provider=None,
    method_provider=None,
):
    """Chạy toàn bộ luồng đăng nhập QR.

    send_photo(path, caption) -> gửi ảnh qua Telegram.
    notify(text)              -> gửi tin nhắn trạng thái.
    Trả về (ok: bool, message: str).
    """
    def say(text):
        if notify:
            try:
                notify(text)
            except Exception:
                pass

    driver = None
    start = time.time()
    sent = 0
    code_attempts = 0

    def snapshot(caption):
        """Chụp toàn bộ màn hình trình duyệt và gửi qua Telegram."""
        if driver is None:
            return None
        try:
            shot = Config.BASE_DIR / "login_after.png"
            driver.save_screenshot(str(shot))
            if send_photo:
                send_photo(shot, caption)
            return shot
        except Exception as e:
            Logger.warning(f"Không chụp được màn hình trình duyệt: {e}")
            return None

    try:
        say("🔐 Đang mở trình duyệt ẩn và tạo mã QR đăng nhập TikTok...")
        driver, wait, client = open_login_session(headless=True)

        if _has_session_cookie(driver):
            save_cookies(driver, Config.COOKIES_FILE)
            snapshot("🖥️ <b>Trình duyệt:</b> phiên đăng nhập vẫn còn hiệu lực.")
            return True, "Tài khoản vẫn còn phiên đăng nhập — không cần quét QR."

        scanned_latched = False
        scanned_notified = False
        method_offered = False
        qr_fail_streak = 0

        def mark_success(reason):
            time.sleep(2)
            save_cookies(driver, Config.COOKIES_FILE)
            snapshot("🖥️ <b>Đăng nhập thành công</b> — màn hình trình duyệt thật lúc này.")
            return True, reason

        while time.time() - start < timeout:
            if stop_event is not None and stop_event.is_set():
                return False, "Đã huỷ đăng nhập."

            # 1. Đã có cookie phiên => xong
            if _has_session_cookie(driver) or client.is_logged_in():
                return mark_success("Đăng nhập TikTok thành công, đã lưu cookies.json.")

            # 2. Trang nhập mã 2 bước
            code_input = _find_code_input(driver) if code_provider else None
            if code_input is not None:
                if code_attempts >= 3:
                    return False, "Đã nhập sai mã xác minh 3 lần."
                code_attempts += 1
                Logger.info(f"Phát hiện ô nhập mã xác minh 2 bước (lần {code_attempts})")
                snapshot(
                    f"🔐 <b>Xác minh 2 bước (lần {code_attempts}/3)</b>\n"
                    "TikTok yêu cầu mã xác minh. Bạn nhập <b>mã 4-8 số</b> "
                    "vừa nhận (SMS/email/app) vào chat này nhé."
                )
                code = code_provider(240)
                if not code:
                    return False, "Không nhận được mã xác minh 2 bước kịp thời."
                _submit_code(driver, code_input, code)
                say(f"🔢 Đã điền mã xác minh (lần {code_attempts}/3), đang chờ TikTok xác nhận...")
                time.sleep(4)
                continue

            # 3. Trang chọn phương thức xác minh
            methods = _verify_method_page(driver)
            if methods:
                if not method_offered:
                    method_offered = True
                    labels = [label for label, _ in methods]
                    Logger.info(f"Trang chọn phương thức xác minh: {labels}")
                    snapshot(
                        "🔐 <b>TikTok yêu cầu xác minh danh tính</b>\n"
                        "Ảnh trên là màn hình trình duyệt thật. "
                        "Bạn chọn phương thức xác minh bên dưới."
                    )
                    choice = None
                    if method_provider is not None:
                        try:
                            choice = method_provider(labels)
                        except Exception as e:
                            Logger.warning(f"Không lấy được lựa chọn phương thức: {e}")
                    if (choice is not None and 0 <= choice < len(methods)
                            and not Config.TIKTOK_PASSWORD
                            and "password" in methods[choice][0].lower()):
                        say(
                            "⚠️ Cách xác minh bằng <b>mật khẩu</b> cần mật khẩu TikTok "
                            "mà bot chưa được cấu hình. Mình chọn cách khác nhé."
                        )
                        choice = None
                    if choice is not None and 0 <= choice < len(methods):
                        label, el = methods[choice]
                        say(f"👉 Bạn chọn: <b>{label[:60]}</b>")
                    else:
                        label, el = _auto_pick_method(methods)
                        say(
                            "⏱️ Không nhận được lựa chọn nên bot tự chọn: "
                            f"<b>{label[:60]}</b>"
                        )
                    try:
                        _click_method(driver, el)
                        time.sleep(1.2)
                        # nếu bấm vào lớp mô tả chưa ăn, bấm thẳng vào hàng
                        if _find_code_input(driver) is None and _verify_method_page(driver):
                            try:
                                driver.execute_script("arguments[0].click();", el)
                                time.sleep(1.0)
                            except Exception:
                                pass
                        for text in ("Next", "Continue", "Send code", "Tiếp tục", "Gửi mã"):
                            try:
                                btn = driver.find_element(
                                    By.XPATH,
                                    f"//button[contains(normalize-space(.),'{text}') and not(@disabled)]",
                                )
                                if btn.is_displayed():
                                    driver.execute_script("arguments[0].click();", btn)
                                    break
                            except Exception:
                                continue
                        say(f"📨 Đã chọn: <b>{label[:60]}</b>. Khi nhận được mã, gõ vào chat này nhé.")
                    except Exception as e:
                        Logger.warning(f"Không chọn được phương thức xác minh: {e}")
                time.sleep(2)
                continue
            method_offered = False

            # 4. Đã quét mã, chờ xác nhận (latch: không gửi QR mới nữa)
            if _qr_scanned(driver):
                scanned_latched = True
                if not scanned_notified:
                    Logger.info("Trang báo đã quét QR, chờ xác nhận")
            if scanned_latched:
                if not scanned_notified:
                    scanned_notified = True
                    say(
                        "✅ <b>Đã nhận quét mã!</b>\n"
                        "Màn hình trình duyệt thật đang chờ xác nhận. "
                        "Bạn chỉ cần bấm <b>đồng ý đăng nhập trên app TikTok</b>; "
                        "nếu app hỏi mã 2 bước thì gõ mã vào chat này.\n"
                        "<i>Bot sẽ không gửi QR mới nữa.</i>"
                    )
                    snapshot("🖥️ <b>Trình duyệt ngay sau khi quét</b>")
                time.sleep(2)
                continue

            # 5. Gửi mã QR: chỉ gửi khi chưa có mã hoặc mã đã thực sự hết hạn
            if sent == 0 or _qr_expired(driver):
                path = capture_qr(driver)
                if path is None:
                    qr_fail_streak += 1
                    if qr_fail_streak == 3:
                        say("⚠️ Chưa đọc được mã QR trên trang, đang thử lại...")
                    time.sleep(2)
                    continue
                qr_fail_streak = 0
                if send_photo:
                    if sent == 0:
                        caption = (
                            "📲 <b>Quét mã QR bằng app TikTok</b>\n"
                            "Mở TikTok → hồ sơ → ☰ → <b>Quét mã QR</b> → xác nhận đăng nhập.\n"
                            "<i>Bot giữ nguyên mã này, chỉ gửi mã mới khi mã hết hạn.</i>"
                        )
                    else:
                        caption = f"🔄 <b>Mã QR mới (#{sent + 1})</b> — mã trước đã hết hạn."
                    try:
                        send_photo(path, caption)
                    except Exception as e:
                        Logger.warning(f"Không gửi được ảnh QR: {e}")
                sent += 1
                Logger.info(f"Đã gửi mã QR lần {sent}")

            # chờ tới khi trạng thái đổi (quét/xác minh/xong) hoặc mã hết hạn
            while time.time() < start + timeout:
                if stop_event is not None and stop_event.is_set():
                    return False, "Đã huỷ đăng nhập."
                if _has_session_cookie(driver) or client.is_logged_in():
                    return mark_success("Đăng nhập TikTok thành công, đã lưu cookies.json.")
                if (_find_code_input(driver) is not None
                        or _verify_method_page(driver)
                        or _qr_scanned(driver)):
                    break
                if _qr_expired(driver):
                    break
                time.sleep(2)

        snapshot("⚠️ <b>Hết thời gian chờ</b> — màn hình trình duyệt lúc dừng.")
        return False, "Hết thời gian chờ đăng nhập (10 phút). Hãy thử /login lại."

    except Exception as e:
        Logger.error(f"Lỗi đăng nhập QR: {e}")
        return False, f"Lỗi đăng nhập QR: {e}"
    finally:
        if driver is not None:
            try:
                driver.quit()
            except Exception:
                pass


if __name__ == "__main__":
    # Chạy thử độc lập: tạo QR và lưu vào qr_login.png
    Logger.banner()
    drv, wt, cl = open_login_session(headless=True)
    try:
        p = capture_qr(drv)
        print("QR saved:", p)
    finally:
        drv.quit()
