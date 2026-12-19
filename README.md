# 🔥 TikTok Streak Auto (Pro Edition)

Một bộ công cụ tự động hóa gửi tin nhắn duy trì chuỗi Streak trên **TikTok** hàng ngày, viết bằng Python với cơ chế chống phát hiện bot (Stealth), đăng nhập bền vững qua Cookie/Session, đa dạng hóa tin nhắn và selector dự phòng đa tầng.

---

## 🌟 Điểm nổi bật & Tính năng mới

- 🍪 **Đăng nhập 1 lần qua Cookie (`login.py`)**: Lưu session vào `cookies.json` và persistent profile. Không lo bị giải CAPTCHA hay checkpoint tài khoản mỗi lần chạy.
- 🛡️ **Chống phát hiện Bot (Stealth Browser)**: Cấu hình loại bỏ dấu vết tự động hóa của Selenium (`navigator.webdriver`, AutomationControlled, User-Agent thực tế).
- 🎯 **Selector Đa tầng (Resilient Selectors)**: Hệ thống dự phòng nhiều lớp (CSS, XPath, Data-Attributes), không bị gián đoạn khi TikTok cập nhật class CSS giao diện.
- ⌨️ **Mô phỏng thao tác người thật (Human Typing & Random Delay)**: Gõ từng ký tự với độ trễ vi mô và thời gian nghỉ ngẫu nhiên giữa các bạn bè (5 - 15 giây) để tránh bị TikTok gắn cờ spam.
- 🔀 **Spin Message / Random Message Pool**: Tự động chọn ngẫu nhiên từ danh sách các mẫu tin nhắn (`🔥|Streak hôm nay nha 🔥|🔥✨`).
- 📝 **Tránh gửi lặp trong ngày (`streak_history.json`)**: Ghi nhớ lịch sử gửi theo ngày `YYYY-MM-DD`, tránh spam trùng bạn bè nếu script chạy nhiều lần.
- 👥 **Tự động quét danh sách bạn bè (`scan_friends.py`)**: Quét hộp thư và xuất ra file `friends.csv` tiện lợi.
- 🖥️ **Web Dashboard cục bộ (`app.py`)**: Giao diện quản lý bạn bè, cấu hình, gửi thử, theo dõi log và trạng thái ngay trên trình duyệt (localhost).
- 🤖 **Telegram Bot (`telegram_bot.py`)**: Xem bạn bè, bật/tắt từng người, đổi nội dung tin nhắn, chạy gửi thủ công và nhận báo cáo kết quả mỗi ngày qua Telegram.
- 📷 **Đăng nhập QR (`qr_login.py`)**: Hỗ trợ lấy mã QR tự động và phát hiện phiên đăng nhập mới.
- ⏰ **Bộ lập lịch tích hợp (`scheduler.py`)**: Tự động kích hoạt gửi streak vào giờ cố định mỗi ngày (mặc định 08:00, đổi bằng `--time`).

---

## 📁 Cấu trúc thư mục

```
tiktok-streak/
├── config.py           # Quản lý cấu hình, nạp .env, màu sắc terminal & tham số
├── browser.py          # Khởi tạo Selenium Stealth & quản lý lưu/nạp Cookies
├── tiktok_client.py    # Lớp tương tác lõi (Login, Chat, Human Typing, History)
├── friends_manager.py  # Đọc/ghi danh sách bạn bè, trạng thái bật/tắt
├── login.py            # Công cụ đăng nhập trực quan & lưu cookies.json
├── qr_login.py         # Đăng nhập bằng mã QR
├── scan_friends.py     # Quét danh sách bạn bè từ hộp thư vào friends.csv
├── main.py             # Script chính tự động gửi tin nhắn Streak
├── scheduler.py        # Bộ hẹn giờ gửi tự động mỗi ngày theo giờ cố định
├── app.py              # Web dashboard cục bộ (quản lý bạn bè, log, gửi thử)
├── dashboard_utils.py  # Tiện ích cho dashboard (config, quét bạn, gửi tin)
├── telegram_bot.py     # Bot Telegram quản lý và báo cáo kết quả
├── web/
│   └── index.html      # Giao diện web dashboard
├── requirements.txt    # Danh sách thư viện phụ thuộc
├── .env.example        # Mẫu file cấu hình môi trường
├── friends.example.csv # Mẫu danh sách bạn bè (copy thành friends.csv)
├── tests/
│   └── test_core.py    # Unit test cho template, bạn bè, lịch sử, cookie, quét
└── README.md           # Tài liệu hướng dẫn
```

## ✅ Kiểm thử

```bash
python -m unittest discover -s tests -v
```

Test không cần mở trình duyệt, không sửa dữ liệu thật (dùng thư mục tạm).

> ⚠️ Các file `cookies.json`, `.env`, `config.json`, `friends.csv`, `friends.json`, `streak_history.json`, `chrome_profile/` và ảnh debug chứa dữ liệu cá nhân/phiên đăng nhập — **đã nằm trong `.gitignore`, tuyệt đối không commit lên GitHub.**

---

## 🚀 Hướng dẫn cài đặt

### 1. Cài đặt Python & Thư viện

Yêu cầu Python 3.8+ và trình duyệt Google Chrome.

```bash
git clone <repo-url> tiktok-streak
cd tiktok-streak
pip install -r requirements.txt
```

### 2. Cấu hình file `.env`

Sao chép `.env.example` thành `.env`:

```bash
cp .env.example .env
```

Nội dung `.env` mẫu:
```env
# Nội dung tin nhắn (phân cách bằng dấu | để chọn ngẫu nhiên)
MESSAGE="🔥|Streak hôm nay nha 🔥|🔥✨|Điểm danh streak 🔥"

# Cài đặt trình duyệt & độ trễ
HEADLESS=false
DELAY_MIN=6
DELAY_MAX=15
TYPING_SPEED=0.08
DRY_RUN=false
LANGUAGE="vi"
```

---

## 📖 Hướng dẫn sử dụng

### Bước 1: Đăng nhập và lưu Cookie (Chỉ cần làm 1 lần)

Chạy công cụ đăng nhập:

```bash
python login.py
```

1. Cửa sổ Chrome sẽ mở ra trang đăng nhập TikTok.
2. Đăng nhập tài khoản bằng mã QR, Google, Email hoặc SMS.
3. Khi đăng nhập thành công, công cụ sẽ tự động lưu `cookies.json` và đóng trình duyệt.

---

### Bước 2: Lấy danh sách bạn bè

Quét danh sách bạn bè từ hộp thư TikTok để lưu vào `friends.csv`:

```bash
python scan_friends.py
```

*Bạn cũng có thể mở trực tiếp file `friends.csv` để tự thêm hoặc bớt username tùy ý. Nếu chưa muốn quét, hãy copy file mẫu: `cp friends.example.csv friends.csv`.*

---

### Bước 3: Chạy gửi Streak hàng ngày

Chạy gửi tin nhắn tới danh sách bạn bè:

```bash
python main.py
```

#### Các tham số mở rộng (CLI Options):

| Lệnh | Ý nghĩa |
| :--- | :--- |
| `python main.py --dry-run` | Chạy thử nghiệm kiểm tra (không gửi tin nhắn thật) |
| `python main.py --headless` | Chạy ẩn hoàn toàn dưới nền |
| `python main.py --force` | Bắt buộc gửi lại kể cả khi hôm nay đã gửi |
| `python main.py --user vanhh_1` | Chỉ gửi riêng cho 1 bạn bè cụ thể |
| `python main.py --message "Streak nè 🔥"` | Gửi nội dung tin nhắn tùy chỉnh |
| `python main.py --file my_targets.csv` | Chỉ định file danh sách bạn bè khác |

---

### Bước 4: Tự động chạy theo lịch hàng ngày

Chạy nền để tự động gửi streak lúc 08:00 sáng mỗi ngày:

```bash
python scheduler.py --time 08:00 --headless
```

*(Hoặc cấu hình qua **Windows Task Scheduler** / Linux **cron job** gọi `python main.py --headless` mỗi ngày).*

---

## 🛡️ Lưu ý an toàn tài khoản

1. **Không đặt delay quá ngắn:** Nên giữ `DELAY_MIN=6` và `DELAY_MAX=15` để hành vi tự nhiên giống người dùng thật.
2. **Đa dạng hóa nội dung:** Thiết lập ít nhất 3-5 mẫu tin nhắn khác nhau trong biến `MESSAGE` để tránh thuật toán phát hiện spam của TikTok.
3. **Bảo mật file `cookies.json`:** Không chia sẻ file `cookies.json` cho người khác vì nó chứa phiên đăng nhập tài khoản của bạn.

---

## 📜 License
MIT License
