"""
================================================================
  GỬI TIN NHẮN QUA TELEGRAM BOT API CHÍNH THỨC
================================================================

QUY TẮC AN TOÀN (bắt buộc):
    - Chỉ gửi cho người ĐÃ ĐỒNG Ý nhận tin (cột consent = yes trong CSV).
    - Bot API KHÔNG thể nhắn người chưa từng nhấn "Start"/nhắn cho bot.
      Đây chính là cơ chế đồng ý tự nhiên của Telegram.
    - Mặc định là DRY-RUN. Muốn gửi thật phải thêm cờ --confirm.
    - Token KHÔNG viết trong code. Đọc từ biến môi trường hoặc file .env.

CÁCH DÙNG:
    # 0) Tạo bot với @BotFather, lấy token, lưu vào telegram_bot.env
    #    TELEGRAM_BOT_TOKEN=123456:ABC...

    python telegram_bot_send.py check
        -> Kiểm tra token + in thông tin bot (getMe)

    python telegram_bot_send.py discover --out telegram_recipients.csv
        -> Liệt kê những người ĐÃ nhắn cho bot (chat_id) và ghi ra CSV.
           Chỉ những người này mới nhận được tin -> vừa đúng luật vừa đúng API.

    python telegram_bot_send.py send --recipients telegram_recipients.csv \
        --text-file noidung.txt
        -> DRY-RUN: in ra ai sẽ nhận gì, KHÔNG gửi.

    python telegram_bot_send.py send --recipients telegram_recipients.csv \
        --text "Chào {name}, khi nào bạn đi làm lại?" --confirm
        -> Gửi thật (chỉ người consent=yes), có delay chống spam.

FILE NGƯỜI NHẬN (CSV, UTF-8):
    chat_id,name,consent,note
    123456789,Nguyen Van A,yes,Da dong y qua tin nhan rieng
    987654321,Tran Thi B,no,Chua phan hoi

    consent nhận: yes / y / 1 / true / co / có / dong y / đồng ý / ok

GHI CHÚ:
    - "session" kiểu Telethon/MTProto KHÔNG dùng được với Bot API.
      Bot API chỉ cần bot token (lấy từ @BotFather).
    - --publish-sheet: đẩy log gửi lên Google Sheet (module sheet_reports).
"""

import argparse
import csv
import os
import random
import sys
import time
from datetime import datetime
from pathlib import Path

import requests

BASE = Path(__file__).resolve().parent
API_ROOT = "https://api.telegram.org/bot{token}/{method}"
ENV_FILES = ["telegram_bot.env", ".env"]
DEFAULT_RECIPIENTS = "telegram_recipients.csv"
LOG_DIR = BASE / "logs"
TRUTHY = {"yes", "y", "1", "true", "co", "có", "dong y", "đồng ý", "ok"}


# ----------------------------- Cấu hình -----------------------------
def read_env_file(path: Path) -> dict:
    data = {}
    if not path.exists():
        return data
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        data[k.strip()] = v.strip().strip('"').strip("'")
    return data


def resolve_token(explicit_file: str | None) -> str:
    if explicit_file:
        p = Path(explicit_file)
        if not p.exists():
            raise SystemExit(f"🔴 Không thấy file token: {p}")
        token = read_env_file(p).get("TELEGRAM_BOT_TOKEN", "").strip()
        if token:
            return token
        raise SystemExit(f"🔴 File {p} thiếu dòng TELEGRAM_BOT_TOKEN=...")

    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    if token:
        return token

    for name in ENV_FILES:
        token = read_env_file(BASE / name).get("TELEGRAM_BOT_TOKEN", "").strip()
        if token:
            return token

    raise SystemExit(
        "🔴 Chưa có bot token.\n"
        "   1) Mở Telegram, chat với @BotFather -> /newbot\n"
        "   2) Tạo file telegram_bot.env với nội dung:\n"
        "        TELEGRAM_BOT_TOKEN=123456:ABC-your-token\n"
        "   3) Hoặc đặt biến môi trường TELEGRAM_BOT_TOKEN."
    )


# ----------------------------- Gọi API -----------------------------
def api_call(session: requests.Session, token: str, method: str, **params):
    """Trả về (ok, result_or_none, error_dict_or_none)."""
    url = API_ROOT.format(token=token, method=method)
    try:
        resp = session.post(url, json=params, timeout=40)
    except requests.RequestException as e:
        return False, None, {"code": 0, "description": f"Lỗi mạng: {e}"}
    try:
        body = resp.json()
    except ValueError:
        return False, None, {"code": resp.status_code,
                             "description": f"Phản hồi không phải JSON: {resp.text[:120]}"}
    if body.get("ok"):
        return True, body.get("result"), None
    return False, None, {
        "code": body.get("error_code", resp.status_code),
        "description": body.get("description", "Lỗi không rõ"),
        "parameters": body.get("parameters", {}),
    }


# ----------------------------- Lệnh: check -----------------------------
def cmd_check(session, token, args):
    ok, me, err = api_call(session, token, "getMe")
    if not ok:
        err = err or {}
        print(f"🔴 Token không hợp lệ hoặc lỗi: {err.get('description', 'không rõ')}")
        return 2
    me = me or {}
    print("🟢 Bot hợp lệ:")
    print(f"   ID        : {me.get('id')}")
    print(f"   Username  : @{me.get('username')}")
    print(f"   Tên       : {me.get('first_name', '')}")
    print(f"   Bot chat  : https://t.me/{me.get('username')}")
    return 0


# ----------------------------- Lệnh: discover -----------------------------
def cmd_discover(session, token, args):
    ok, updates, err = api_call(session, token, "getUpdates", limit=100, timeout=0)
    if not ok:
        err = err or {}
        print(f"🔴 Không đọc được getUpdates: {err.get('description', 'không rõ')}")
        if "webhook" in str(err.get('description', '')).lower():
            print("   🟡 Bot đang bật webhook. Hãy tắt bằng setWebhook rỗng trước.")
        return 2

    people = {}
    for u in updates or []:
        for key in ("message", "edited_message", "channel_post"):
            msg = u.get(key)
            if not msg:
                continue
            chat = msg.get("chat", {})
            chat_id = chat.get("id")
            if chat_id is None:
                continue
            name = " ".join(x for x in [chat.get("first_name"),
                                        chat.get("last_name")] if x) or chat.get("title") \
                   or chat.get("username") or str(chat_id)
            people[chat_id] = {
                "chat_id": chat_id,
                "name": name,
                "username": chat.get("username", ""),
                "type": chat.get("type", ""),
                "last_text": (msg.get("text") or "")[:80],
                "last_date": msg.get("date", 0),
            }

    if not people:
        print("🟡 Chưa có ai nhắn cho bot. Hãy nhờ họ nhấn Start/chat với bot trước.")
        return 0

    print(f"🟢 Tìm thấy {len(people)} người đã nhắn cho bot (có thể nhận tin):")
    for p in people.values():
        uname = f"@{p['username']}" if p["username"] else "—"
        print(f"   {p['chat_id']:>15} | {p['type']:<10} | {uname:<20} | {p['name']}")

    if args.out:
        out = Path(args.out)
        write_recipients(out, people.values())
        print(f"🟢 Đã ghi danh sách vào: {out}")
    return 0


def write_recipients(path: Path, people):
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["chat_id", "name", "consent", "note"])
        for p in people:
            w.writerow([p["chat_id"], p["name"], "yes",
                        f"Đã nhắn bot: {p.get('last_text', '')}".strip()])


# ----------------------------- Lệnh: send -----------------------------
def load_recipients(path: Path):
    if not path.exists():
        raise SystemExit(
            f"🔴 Không thấy file người nhận: {path}\n"
            f"   Mẫu cột: chat_id,name,consent,note\n"
            f"   Gợi ý: chạy 'discover' để tạo file từ người đã nhắn bot."
        )
    rows = []
    with path.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        need = {"chat_id", "name", "consent"}
        if not need.issubset({(c or "").strip().lower() for c in reader.fieldnames or []}):
            raise SystemExit(f"🔴 CSV phải có cột: {', '.join(sorted(need))}")
        for raw in reader:
            row = {(k or "").strip().lower(): (v or "").strip() for k, v in raw.items()}
            if not row.get("chat_id"):
                continue
            rows.append({
                "chat_id": row["chat_id"],
                "name": row.get("name", ""),
                "consent": row.get("consent", "").lower(),
                "note": row.get("note", ""),
            })
    return rows


def has_consent(value: str) -> bool:
    return value.strip().lower() in TRUTHY


def build_text(template: str, name: str) -> str:
    return template.replace("{name}", name)


def send_one(session, token, row, text, args):
    payload = {"chat_id": row["chat_id"], "text": text,
               "disable_notification": bool(args.silent)}
    if args.parse_mode and args.parse_mode.lower() != "none":
        payload["parse_mode"] = args.parse_mode

    attempts = 0
    while True:
        ok, res, err = api_call(session, token, "sendMessage", **payload)
        if ok:
            return True, (res or {}).get("message_id"), ""
        err = err or {}
        code = err.get("code", 0)
        if code == 429 and attempts < args.max_retries:
            wait = int(err.get("parameters", {}).get("retry_after", 5)) + 1
            print(f"   ⏳ Bị giới hạn (429), chờ {wait}s rồi thử lại...")
            time.sleep(wait)
            attempts += 1
            continue
        if code == 403:
            return False, None, "Bị chặn / chưa từng chat với bot (403)"
        return False, None, f"{code}: {err.get('description', '')}"


def cmd_send(session, token, args):
    template = None
    if args.text_file:
        template = Path(args.text_file).read_text(encoding="utf-8")
    elif args.text is not None:
        template = args.text
    elif not sys.stdin.isatty():
        template = sys.stdin.read()
    if not template or not template.strip():
        raise SystemExit("🔴 Cần --text hoặc --text-file (hoặc pipe nội dung qua stdin).")

    recipients = load_recipients(Path(args.recipients))
    if args.limit:
        recipients = recipients[: args.limit]

    dry_run = not args.confirm
    mode = "DRY-RUN (không gửi)" if dry_run else "GỬI THẬT"
    print(f"🟠 Chế độ: {mode} | {len(recipients)} người trong file")

    if dry_run:
        print("   🟡 Muốn gửi thật: thêm --confirm")

    results = []
    sent = skipped = failed = 0

    for i, row in enumerate(recipients, 1):
        text = build_text(template, row["name"])
        status, msg_id, error = "", None, ""

        if not has_consent(row["consent"]):
            status, error = "Bỏ qua (chưa đồng ý)", f"consent={row['consent'] or 'trống'}"
            skipped += 1
            print(f"[{i}/{len(recipients)}] ⚪ BỎ QUA  {row['name']} ({row['chat_id']}) - chưa đồng ý")
        elif dry_run:
            status = "DRY-RUN"
            skipped += 1
            preview = text.replace("\n", " ")[:70]
            print(f"[{i}/{len(recipients)}] 🧪 SẼ GỬI {row['name']} ({row['chat_id']}): {preview}")
        else:
            ok, msg_id, error = send_one(session, token, row, text, args)
            if ok:
                status, sent = "Đã gửi", sent + 1
                print(f"[{i}/{len(recipients)}] 🟢 ĐÃ GỬI  {row['name']} ({row['chat_id']}) msg_id={msg_id}")
            else:
                status, failed = "Thất bại", failed + 1
                print(f"[{i}/{len(recipients)}] 🔴 LỖI     {row['name']} ({row['chat_id']}): {error}")
            time.sleep(args.delay + random.uniform(0, 0.5))

        results.append({
            "thoi_gian": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "chat_id": row["chat_id"],
            "ten": row["name"],
            "consent": row["consent"],
            "trang_thai": status,
            "message_id": msg_id or "",
            "loi": error,
            "noi_dung": text,
        })

    print(f"\n🟢 Tổng kết: gửi={sent} | bỏ qua={skipped} | lỗi={failed} | tổng={len(results)}")

    log_path = save_log(results, dry_run)
    if log_path:
        print(f"🟤 Log: {log_path}")

    if args.publish_sheet and results:
        publish_to_sheet(results, mode)
    return 0 if failed == 0 else 4


# ----------------------------- Log -----------------------------
def save_log(results, dry_run):
    if not results:
        return None
    LOG_DIR.mkdir(exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    tag = "dryrun" if dry_run else "sent"
    csv_path = LOG_DIR / f"telegram_bot_{tag}_{stamp}.csv"
    fields = ["thoi_gian", "chat_id", "ten", "consent", "trang_thai", "message_id", "loi", "noi_dung"]
    with csv_path.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(results)
    return csv_path


def publish_to_sheet(results, mode):
    try:
        from sheet_reports import publish_data
    except Exception as e:
        print(f"🟡 Không import được sheet_reports: {e}")
        return
    headers = ["Thời gian", "Chat ID", "Tên", "Đồng ý", "Trạng thái",
               "Message ID", "Lỗi", "Nội dung"]
    rows = [headers]
    for r in results:
        rows.append([r["thoi_gian"], r["chat_id"], r["ten"], r["consent"],
                     r["trang_thai"], r["message_id"], r["loi"], r["noi_dung"]])
    try:
        publish_data("Bao_Cao_Gui_Tin_Telegram_Bot",
                     {"Lan_Gui_Gan_Nhat": rows}, key="Bao_Cao_Gui_Tin_Telegram_Bot")
        print("🟢 Đã đẩy log lên Google Sheet 'Bao_Cao_Gui_Tin_Telegram_Bot'.")
    except Exception as e:
        print(f"🟡 Không đẩy được lên Sheet: {str(e)[:160]}")


# ----------------------------- Main -----------------------------
def build_parser():
    parser = argparse.ArgumentParser(
        description="Gửi tin nhắn qua Telegram Bot API chính thức (có kiểm soát đồng ý)")
    parser.add_argument("--token-file", default=None,
                        help="File .env chứa TELEGRAM_BOT_TOKEN (mặc định: telegram_bot.env hoặc .env)")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("check", help="Kiểm tra token + thông tin bot")
    p.set_defaults(func=cmd_check)

    p = sub.add_parser("discover", help="Liệt kê người đã nhắn bot (chat_id)")
    p.add_argument("--out", default=None, help="Ghi danh sách ra CSV")
    p.set_defaults(func=cmd_discover)

    p = sub.add_parser("send", help="Gửi tin (mặc định dry-run)")
    p.add_argument("--recipients", default=DEFAULT_RECIPIENTS)
    p.add_argument("--text", default=None)
    p.add_argument("--text-file", default=None)
    p.add_argument("--confirm", action="store_true", help="Gửi thật (bỏ dry-run)")
    p.add_argument("--limit", type=int, default=0, help="Chỉ xử lý N người đầu")
    p.add_argument("--delay", type=float, default=1.5, help="Giây chờ giữa các lần gửi")
    p.add_argument("--max-retries", type=int, default=3, help="Số lần thử lại khi 429")
    p.add_argument("--silent", action="store_true", help="Gửi không thông báo")
    p.add_argument("--parse-mode", default="none",
                   choices=["none", "HTML", "MarkdownV2"],
                   help="Định dạng nội dung (mặc định: none)")
    p.add_argument("--publish-sheet", action="store_true",
                   help="Đẩy log lên Google Sheet")
    p.set_defaults(func=cmd_send)

    return parser


def main():
    args = build_parser().parse_args()
    token = resolve_token(args.token_file)
    session = requests.Session()
    try:
        return args.func(session, token, args)
    except KeyboardInterrupt:
        print("\n🔴 Đã dừng bởi người dùng.")
        return 130


if __name__ == "__main__":
    sys.exit(main())
