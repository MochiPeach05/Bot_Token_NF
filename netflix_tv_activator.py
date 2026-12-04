"""
Netflix TV Activator - Remote Chrome via Browserless.io (V2 - Playwright)
Chrome chạy trên cloud Browserless.io, Bot chỉ gửi lệnh qua mạng.
RAM trên Render gần như bằng 0.
"""
import os
from playwright.sync_api import sync_playwright, TimeoutError as PlaywrightTimeoutError
import netflix_account_scraper as account_scraper

BROWSERLESS_TOKEN = os.environ.get("BROWSERLESS_TOKEN", "")
TV_URL = "https://www.netflix.com/tv8"

# Browserless V2 endpoint (WebSocket)
# timeout=90000: cho phép mỗi phiên sống tối đa 90s. Mặc định Browserless ~30s quá
# ngắn so với luồng /tv (có thêm bước check /account) → phiên bị đóng giữa chừng gây
# lỗi "Target page... has been closed". 90s cũng giúp tự dọn phiên treo sau 90s.
BROWSERLESS_WS = f"wss://production-sfo.browserless.io/chrome/playwright?token={BROWSERLESS_TOKEN}&timeout=90000"


class TVNotSupportedError(ValueError):
    """Cookie VẪN CÒN SỐNG nhưng tài khoản/gói không dùng được tính năng đăng
    nhập TV (device-link). Caller nên BỎ QUA và đổi sang cookie khác, TUYỆT ĐỐI
    KHÔNG đánh dấu cookie là chết (vì nó vẫn dùng tốt cho /get_token).
    Kế thừa ValueError để tương thích ngược với code bắt lỗi cũ.

    persist=True  → tín hiệu CHẮC CHẮN tài khoản không hỗ trợ TV (vd bị đẩy về
                    login khỏi luồng TV). Caller nên ghi nhớ (tv_supported=False)
                    để các lần /tv sau không bốc trúng cookie này nữa.
    persist=False → tín hiệu MƠ HỒ (vd /tv8 load chậm, có thể do mạng/Browserless).
                    Caller chỉ bỏ qua tạm thời, KHÔNG ghi nhớ.
    """
    def __init__(self, message, persist=True):
        super().__init__(message)
        self.persist = persist


def activate_tv_code(cookie_dict, code, on_diag=None):
    """
    Kết nối tới Chrome remote trên Browserless.io để kích hoạt TV.
    Raises ValueError nếu cookie chết hoặc mã sai.
    Raises Exception nếu lỗi mạng.
    """
    # Chỉ giữ lại chữ số, bỏ dấu - và ký tự khác
    code = ''.join(c for c in str(code) if c.isdigit())
    if len(code) != 8:
        raise ValueError(f"TV code must be exactly 8 digits, got {len(code)}: '{code}'")
    if not BROWSERLESS_TOKEN:
        raise Exception("BROWSERLESS_TOKEN is not configured!")
    
    with sync_playwright() as pw:
        browser = None
        try:
            # === Kết nối tới Chrome remote (Browserless V2) ===
            browser = pw.chromium.connect(BROWSERLESS_WS)
            context = browser.new_context(
                user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
                viewport={"width": 800, "height": 600}
            )
            page = context.new_page()
            page.set_default_timeout(30000)
            
            # === Bước 1: Set cookie Netflix ===
            nf_id = cookie_dict.get("NetflixId") or cookie_dict.get("netflix_id", "")
            sec_id = cookie_dict.get("SecureNetflixId") or cookie_dict.get("secure_netflix_id", "")
            
            cookies_to_add = []
            if nf_id:
                cookies_to_add.append({"name": "NetflixId", "value": nf_id, "domain": ".netflix.com", "path": "/"})
            if sec_id:
                cookies_to_add.append({"name": "SecureNetflixId", "value": sec_id, "domain": ".netflix.com", "path": "/"})
            
            if cookies_to_add:
                context.add_cookies(cookies_to_add)

            # === Bước 1.5: Kiểm tra On-Hold / Dead TRƯỚC khi kích hoạt TV ===
            # Tài khoản on-hold vẫn có thể "link" được thiết bị TV nhưng không xem
            # được, nên cần bỏ qua và để bot tự chuyển sang cookie khác.
            # Dùng chung logic phát hiện với luồng /get_token (không phụ thuộc ngôn ngữ).
            try:
                hold_status = account_scraper.get_account_hold_status(page)
            except Exception:
                # Nếu bước check lỗi (mạng/timeout), cứ thử kích hoạt như cũ.
                hold_status = "active"
            if hold_status == "on_hold":
                raise ValueError("Account is on-hold (payment failure), switching account.")
            if hold_status == "dead":
                raise ValueError("Cookie is dead, switching account.")

            # === Bước 2: Vào trang TV8 ===
            page.goto(TV_URL, wait_until="domcontentloaded")
            
            # Chờ ô nhập mã xuất hiện. 12s: cookie TV-được thì ô mã hiện ngay (~3-5s), nên
            # mốc này chỉ rút ngắn lúc phát hiện cookie KHÔNG-TV → /tv thử 10 lượt nhanh hơn.
            try:
                page.wait_for_selector(
                    'input[name="rendezvousCode"], input[data-uia="pin-number-0"]',
                    timeout=12000)
            except PlaywrightTimeoutError:
                # Đã qua được bước check /account (cookie xác thực OK) mà /tv8 không hiện ô nhập mã.
                url = page.url.lower()
                if "login" in url:
                    # Bị đẩy khỏi /tv8 về login → CHẮC CHẮN tài khoản/gói không hỗ trợ TV → ghi nhớ.
                    raise TVNotSupportedError("Account/plan does not support TV device login.", persist=True)
                # Không rõ lý do (có thể mạng/Browserless chậm) → bỏ qua tạm, KHÔNG ghi nhớ.
                raise TVNotSupportedError("Cannot load TV8 page (possibly transient).", persist=False)
            
            # === Bước 3: Nhập mã ===
            single = page.query_selector('input[name="rendezvousCode"]')
            if single:
                # UI MỚI (rendezvousCodeEntry): 1 ô duy nhất, gõ cả 8 số (Netflix tự chèn
                # dấu '-' khi hiển thị).
                try:
                    single.click()
                    single.fill("")
                    single.type(code, delay=60)
                    page.wait_for_timeout(300)
                except Exception:
                    raise Exception("Cannot enter TV code (new UI)")
            else:
                # UI CŨ: 8 ô pin-number riêng biệt.
                for i, digit in enumerate(code):
                    try:
                        pin = page.wait_for_selector(f'input[data-uia="pin-number-{i}"]', timeout=5000)
                        pin.fill("")
                        pin.type(digit, delay=50)
                        page.wait_for_timeout(150)
                    except Exception:
                        raise Exception(f"Cannot enter digit {i+1}")
            
            # === Bước 4: Bấm nút gửi (continue-button mới, hoặc witcher-code-submit cũ) ===
            page.wait_for_timeout(500)
            try:
                btn = page.wait_for_selector(
                    'button[data-uia="continue-button"], button[data-uia="witcher-code-submit"]',
                    timeout=5000)
            except PlaywrightTimeoutError:
                raise ValueError("Invalid TV Code: Submit button not found.")
            try:
                btn.click()
            except Exception:
                raise ValueError("Invalid TV Code: Submit button not clickable.")
            
            # === Bước 5: Chờ kết quả ===
            page.wait_for_timeout(6000)

            # Thu thập trạng thái sau khi submit (gửi admin qua on_diag) để chẩn đoán
            # "thành công ảo" và nhận diện đúng trang thành công thật của UI mới.
            url_raw = page.url
            url = url_raw.lower()
            has_rdv = (page.query_selector('[data-uia="rendezvousCodeEntry"]') is not None
                       or page.query_selector('input[name="rendezvousCode"]') is not None)
            has_pin = page.query_selector('input[data-uia="pin-number-0"]') is not None
            has_continue = page.query_selector('button[data-uia="continue-button"]') is not None
            try:
                body_text = page.evaluate("() => (document.body ? document.body.innerText : '')") or ""
            except Exception:
                body_text = ""
            try:
                uia_list = page.evaluate("() => Array.from(document.querySelectorAll('[data-uia]')).map(e => e.getAttribute('data-uia')).slice(0, 50)") or []
            except Exception:
                uia_list = []
            snippet = " ".join(body_text.split())[:300]
            if on_diag:
                try:
                    on_diag(f"url={url_raw}\nrdv_input={has_rdv} pin={has_pin} continue_btn={has_continue}\ndata-uia={uia_list}\ntext={snippet}")
                except Exception:
                    pass

            # Lỗi hiển thị (UI cũ)
            err_el = page.query_selector('div[data-uia="witcher-code-input-error"]')
            if err_el:
                err_text = err_el.inner_text().strip()
                if err_text:
                    raise ValueError(f"Invalid TV Code: {err_text}")

            # Bị đẩy về login sau khi submit → tài khoản không hỗ trợ TV.
            if "login" in url and "/tv" not in url:
                raise TVNotSupportedError("Account rejected for TV feature.")

            # VẪN ở trang nhập mã tv8 (URL còn 'tv8' HOẶC còn component nhập mã) → CHƯA xong.
            # Tuyệt đối KHÔNG báo thành công ở đây — đây chính là nguồn "thành công ảo".
            if ("tv8" in url) or has_rdv or has_pin:
                raise ValueError("Invalid TV Code: Code is invalid or expired (5 min limit).")

            # Đã RỜI hẳn trang nhập mã tv8 và không phải login → coi là thành công.
            return True
        
        finally:
            if browser:
                try:
                    browser.close()
                except Exception:
                    pass
