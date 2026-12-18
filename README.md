# Have Client Status — Bot + Web tiến trình đi khách

Service này gồm:

- Bot Telegram `@have_client_status_bot` để nhân viên tự cập nhật tiến trình đi khách.
- Trang web công khai hiển thị tiến trình, tự làm mới mỗi 10 giây.
- API JSON tại `/api/di-khach` và health tại `/health`.

## Biến môi trường cần đặt trên Render

Không ghi bí mật vào repo; chỉ cấu hình trên Render Dashboard:

- `TELEGRAM_DI_KHACH_BOT_TOKEN`
- `SPREADSHEET_ID`
- `ADMIN_CHAT_IDS`
- `WEB_SHEET_URL`
- `GOOGLE_CREDENTIALS_FILE=/etc/secrets/fb_sheet_sa.json`
- `WEB_CACHE_SECONDS=5`
- `PYTHON_VERSION=3.12.6`

Secret File cần nạp: `fb_sheet_sa.json`.

## Lệnh chạy

```bash
pip install -r requirements-bot.txt
python telegram_di_khach_bot.py
```

## Địa chỉ

- `/` : trang web tiến trình đi khách
- `/api/di-khach` : dữ liệu JSON công khai (ẩn tên khách và bằng chứng)
- `/health` : kiểm tra hoạt động
