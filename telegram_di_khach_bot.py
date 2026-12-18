#!/usr/bin/env python3
"""Bot Telegram để nhân viên tự cập nhật tiến trình ĐI KHÁCH.

QUY TRÌNH 9 BƯỚC CHÍNH (giống đặt xe giao bánh):
    Có khách → Đã xác nhận → Đang chuẩn bị → Đang di chuyển →
    Đã đến nơi → Đang phục vụ → Đã thu tiền → Đã thanh toán NV → Đóng ca
    (có thêm 🔴 Sự cố, 🟡 Chờ thanh toán, 🟢 Hoàn tất, 🟠 Chờ commission)

CÁCH DÙNG:
    1) Chat @BotFather -> /newbot -> lấy token MỚI (đừng dùng chung bot ca).
    2) Tạo file telegram_di_khach_bot.env:
           TELEGRAM_DI_KHACH_BOT_TOKEN=123456:ABC-token
    3) Tạo 2 tab dữ liệu:
           python telegram_di_khach_bot.py --init-sheet
    4) Chạy bot:
           python telegram_di_khach_bot.py

LỆNH KIỂM TRA:
    python telegram_di_khach_bot.py --check
    python telegram_di_khach_bot.py --selftest
"""

import argparse
import html
import json
import os
import re
import time
import traceback
from collections import Counter
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import requests

import di_khach_sheet as dk
import web_di_khach
from quy_trinh_di_khach_data import NHAN_VIEN
from telegram_bot_send import api_call, read_env_file
from tieng_viet import find_unaccented

BASE = Path(__file__).resolve().parent
ENV_FILE = BASE / "telegram_di_khach_bot.env"
DEFAULT_ADMIN = 5327980281  # CSKH @xiuche_gaigoi2025 (+63 966 207 0507)

THOI_DIEM_BAT_DAU = time.monotonic()
KHOI_TAO_LUC = dk.bay_gio()
BOT_USERNAME = ""

CHU_LENH = [
    ("start", "Bắt đầu và xem hướng dẫn"),
    ("khachmoi", "Tạo chuyến khách mới"),
    ("chuyen", "Xem các chuyến đang mở"),
    ("homnay", "Xem tổng hợp hôm nay"),
    ("huy", "Hủy thao tác đang nhập"),
    ("help", "Xem hướng dẫn sử dụng"),
]


def esc(text):
    return html.escape(str(text or ""), quote=False)


def huong_dan():
    return (
        "📖 <b>Hướng dẫn dùng bot đi khách</b>\n\n"
        "1. Nhấn 🟡 <b>Có khách mới</b> khi khách vừa nhắn.\n"
        "2. Nhấn ✏️ <b>Nhập thông tin</b> rồi gửi một dòng:\n"
        "   <code>Tên khách | Địa điểm | Số phòng | Gói | Giá | Ghi chú</code>\n"
        "3. Các bước chính, bấm nút ngay trên bảng chuyến:\n"
        "   🟠 Đã xác nhận → 🟠 Đang chuẩn bị → 🔵 Đang di chuyển → "
        "🟡 Đã đến nơi → 🔵 Đang phục vụ → 🟡 Chờ thanh toán → "
        "🟢 Đã thu tiền → 🟢 Hoàn tất → 🟠 Chờ commission → "
        "🟢 Đã thanh toán NV → 🟢 Đóng ca\n"
        "4. Gặp sự cố (khách say, không trả tiền, đòi thêm): nhấn 🔴 <b>Sự cố</b> "
        "rồi gửi mô tả ngắn.\n"
        "5. Gửi link xe (Move It) hoặc ảnh vào chat để lưu bằng chứng cho chuyến "
        "mới nhất đang mở.\n"
        "6. Lệnh nhanh: /khachmoi tạo chuyến mới · /chuyen xem chuyến đang mở · "
        "/homnay xem tổng hợp · /huy bỏ thao tác đang nhập."
    )


def nap_bien_tu_file():
    if not ENV_FILE.exists():
        return
    for k, v in read_env_file(ENV_FILE).items():
        if v:
            os.environ.setdefault(k, v)


def nap_token(explicit=None):
    if explicit:
        p = Path(explicit)
        if not p.exists():
            raise SystemExit(f"🔴 Không thấy file token: {p}")
        data = read_env_file(p)
        token = (data.get("TELEGRAM_DI_KHACH_BOT_TOKEN", "").strip()
                 or data.get("TELEGRAM_BOT_TOKEN", "").strip())
        if token:
            return token
        raise SystemExit(
            f"🔴 File {p} thiếu dòng TELEGRAM_DI_KHACH_BOT_TOKEN=...")

    token = (os.getenv("TELEGRAM_DI_KHACH_BOT_TOKEN", "").strip()
             or os.getenv("TELEGRAM_BOT_TOKEN", "").strip())
    if token:
        return token
    if ENV_FILE.exists():
        data = read_env_file(ENV_FILE)
        token = (data.get("TELEGRAM_DI_KHACH_BOT_TOKEN", "").strip()
                 or data.get("TELEGRAM_BOT_TOKEN", "").strip())
        if token:
            return token
    raise SystemExit(
        "🔴 Chưa có token cho bot đi khách.\n"
        "   1) Chat @BotFather -> /newbot để tạo bot MỚI "
        "(đừng dùng chung token với bot ca).\n"
        "   2) Tạo file telegram_di_khach_bot.env:\n"
        "        TELEGRAM_DI_KHACH_BOT_TOKEN=123456:ABC-token-cua-ban\n"
        "   3) Hoặc đặt biến môi trường TELEGRAM_DI_KHACH_BOT_TOKEN."
    )


def nap_nhan_vien():
    ds = {
        int(NHAN_VIEN["telegram_id"]): {
            "ma": NHAN_VIEN["ma"],
            "ten": NHAN_VIEN["ten"],
            "username": NHAN_VIEN["username"],
        }
    }
    raw = os.getenv("NHAN_VIEN_JSON", "").strip()
    if raw:
        try:
            for x in json.loads(raw):
                ds[int(x["telegram_id"])] = {
                    "ma": str(x.get("ma", "")),
                    "ten": str(x.get("ten", "")),
                    "username": str(x.get("username", "")),
                }
        except (ValueError, KeyError, TypeError) as exc:
            print(f"🟡 NHAN_VIEN_JSON không hợp lệ: {exc}")
    return ds


def nap_admin_ids():
    raw = os.getenv("ADMIN_CHAT_IDS", "").strip()
    ds = set()
    for phan in raw.split(","):
        phan = phan.strip()
        if phan and phan.lstrip("-").isdigit():
            ds.add(int(phan))
    if not ds:
        ds.add(DEFAULT_ADMIN)
    return ds


def nap_sheet_url(sid):
    url = os.getenv("WEB_SHEET_URL", "").strip()
    if url:
        return url
    try:
        cfg = json.loads(
            (BASE / "checklist_config.json").read_text(encoding="utf-8"))
        if cfg.get("url"):
            return str(cfg["url"])
    except Exception:
        pass
    return f"https://docs.google.com/spreadsheets/d/{sid}/edit"


# ----------------------------- Máy chủ /health -----------------------------
class HealthHandler(BaseHTTPRequestHandler):
    server_version = "DiKhachBot/1.0"

    def _tra_loi(self, body: bytes, status: int = 200):
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def do_GET(self):
        parsed = urlparse(self.path or "/")
        path = parsed.path.rstrip("/") or "/"
        if path in ("/", "/di-khach", "/web"):
            web_di_khach.xu_ly_trang(self)
            return
        if path in ("/api/di-khach", "/api/trips"):
            qs = parse_qs(parsed.query)
            fresh = str((qs.get("fresh") or ["0"])[0]).lower() in (
                "1", "true", "yes")
            web_di_khach.xu_ly_api(self, bo_qua_cache=fresh)
            return
        if path not in ("/health", "/healthz"):
            self._tra_loi(b'{"status":"not_found"}', 404)
            return
        body = json.dumps({
            "status": "ok",
            "bot": BOT_USERNAME,
            "web": "/",
            "uptime_seconds": int(time.monotonic() - THOI_DIEM_BAT_DAU),
            "started_at": KHOI_TAO_LUC.isoformat(timespec="seconds"),
        }, ensure_ascii=False).encode("utf-8")
        self._tra_loi(body)

    def do_HEAD(self):
        self.do_GET()

    def log_message(self, format, *args):
        return


def bat_health_server() -> bool:
    port = os.getenv("PORT", "").strip()
    if not port:
        print("🟡 Không có biến PORT — bỏ qua máy chủ /health (chạy local).")
        return False
    try:
        port_int = int(port)
    except ValueError:
        print(f"🔴 PORT không hợp lệ: {port}")
        return False
    srv = ThreadingHTTPServer(("0.0.0.0", port_int), HealthHandler)
    import threading
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    print(f"🟢 Máy chủ /health đang nghe cổng {port_int}.")
    return True


class Bot:
    def __init__(self, token, svc, sid, admin_ids, nhan_vien=None):
        self.token = token
        self.svc = svc
        self.sid = sid
        self.admin_ids = set(admin_ids or set())
        self.nhan_vien = nhan_vien if nhan_vien is not None else nap_nhan_vien()
        self.session = requests.Session()
        self.bot_username = ""
        self.cho_nhap = {}

    # --- Gọi Telegram ---
    def _goi(self, method, **params):
        return api_call(self.session, self.token, method, **params)

    def _tra_loi(self, chat_id, text, keyboard=None, parse_mode="HTML"):
        if not chat_id:
            return
        params = {
            "chat_id": chat_id,
            "text": str(text)[:4090],
            "disable_web_page_preview": True,
        }
        if parse_mode:
            params["parse_mode"] = parse_mode
        if keyboard:
            params["reply_markup"] = {"inline_keyboard": keyboard}
        ok, _, err = self._goi("sendMessage", **params)
        if not ok:
            desc = str((err or {}).get("description", "")).lower()
            if parse_mode and "parse" in desc:
                params.pop("parse_mode", None)
                ok, _, err = self._goi("sendMessage", **params)
            if not ok:
                print(f"🟡 Không gửi được tin cho {chat_id}: {err}")

    def _sua(self, chat_id, message_id, text, keyboard=None):
        if not message_id:
            self._tra_loi(chat_id, text, keyboard)
            return
        params = {
            "chat_id": chat_id,
            "message_id": message_id,
            "text": str(text)[:4090],
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }
        if keyboard:
            params["reply_markup"] = {"inline_keyboard": keyboard}
        ok, _, err = self._goi("editMessageText", **params)
        if ok:
            return
        desc = str((err or {}).get("description", "")).lower()
        if "not modified" in desc:
            return
        self._tra_loi(chat_id, text, keyboard)

    def _tl_callback(self, cq_id, text="", alert=False):
        if not cq_id:
            return
        params = {"callback_query_id": cq_id}
        if text:
            params["text"] = str(text)[:200]
        if alert:
            params["show_alert"] = True
        self._goi("answerCallbackQuery", **params)

    # --- Nút ---
    @staticmethod
    def _nut(text, data):
        return {"text": str(text)[:64], "callback_data": str(data)[:64]}

    def _kb_home(self):
        nut = self._nut
        return [
            [nut("🟡 Có khách mới", "new")],
            [nut("📋 Chuyến đang mở", "open"), nut("📊 Hôm nay", "today")],
            [nut("❓ Hướng dẫn", "help")],
        ]

    def _kb_chuyen(self, ma):
        nut = self._nut
        return [
            [nut("🟠 Đã xác nhận", f"st:{ma}:DA_XAC_NHAN"),
             nut("🟠 Đang chuẩn bị", f"st:{ma}:DANG_CHUAN_BI")],
            [nut("🔵 Đang di chuyển", f"st:{ma}:DANG_DI_CHUYEN"),
             nut("🟡 Đã đến nơi", f"st:{ma}:DA_DEN")],
            [nut("🔵 Đang phục vụ", f"st:{ma}:DANG_DICH_VU"),
             nut("🟡 Chờ thanh toán", f"st:{ma}:CHO_THANH_TOAN")],
            [nut("🟢 Đã thu tiền", f"st:{ma}:DA_THU_TIEN"),
             nut("🟢 Hoàn tất", f"st:{ma}:HOAN_TAT")],
            [nut("🟠 Chờ commission", f"st:{ma}:CHO_COMMISSION"),
             nut("🟢 Đã thanh toán NV", f"st:{ma}:DA_THANH_TOAN_NV")],
            [nut("🟢 Đóng ca", f"st:{ma}:DONG_CA"),
             nut("🔴 Sự cố", f"st:{ma}:SU_CO")],
            [nut("✏️ Nhập thông tin", f"info:{ma}"),
             nut("📝 Ghi chú", f"note:{ma}")],
            [nut("📋 Chuyến đang mở", "open"), nut("📊 Hôm nay", "today")],
        ]

    # --- Dữ liệu & hiển thị ---
    def _nhan_vien(self, uid):
        try:
            return self.nhan_vien.get(int(uid))
        except (TypeError, ValueError):
            return None

    @staticmethod
    def _parse_thong_tin(text):
        parts = [p.strip() for p in str(text).split("|")]
        while len(parts) < 6:
            parts.append("")
        return {
            "Khách": parts[0],
            "Địa điểm": parts[1],
            "Số phòng": parts[2],
            "Gói": parts[3],
            "Giá": parts[4],
            "Ghi chú": parts[5],
        }

    @staticmethod
    def _buoc_ke(status):
        if status in dk.THU_TU:
            i = dk.THU_TU.index(status)
            if i + 1 < len(dk.THU_TU):
                nxt = dk.THU_TU[i + 1]
                t = dk.TRANG_THAI[nxt]
                return f"{t['emoji']} {t['nhan']} ({nxt})"
        return "—"

    def _the_chuyen(self, row):
        st = str(row.get("Tiến trình", "") or "")
        t = dk.TRANG_THAI.get(
            st, {"emoji": "⚪", "nhan": st or "Chưa có", "mau": "FFFFFF"})
        lines = [
            f"{t['emoji']} <b>Chuyến {esc(row.get('Mã chuyến'))}</b>",
            f"👤 {esc(row.get('Mã NV'))} - {esc(row.get('Tên NV'))} "
            f"({esc(row.get('Username'))})",
            f"📌 Tiến trình: <b>{esc(t['nhan'])}</b> "
            f"(<code>{esc(st)}</code>)",
            f"➡️ Bước gợi ý tiếp theo: {esc(self._buoc_ke(st))}",
            f"🏨 Địa điểm: {esc(row.get('Địa điểm')) or '—'}",
            f"🚪 Số phòng: {esc(row.get('Số phòng')) or '—'}",
            f"🧾 Khách: {esc(row.get('Khách')) or '—'}",
            f"📦 Gói: {esc(row.get('Gói')) or '—'} · "
            f"💰 Giá: {esc(row.get('Giá')) or '—'}",
            f"🕐 Bắt đầu: {esc(row.get('Giờ bắt đầu')) or '—'} · "
            f"Đến: {esc(row.get('Giờ đến')) or '—'} · "
            f"Xong: {esc(row.get('Giờ xong')) or '—'}",
            f"💵 Thu tiền: {esc(row.get('Giờ thu tiền')) or '—'} · "
            f"Thanh toán NV: {esc(row.get('Giờ thanh toán NV')) or '—'}",
            f"📝 Ghi chú: {esc(row.get('Ghi chú')) or '—'}",
            f"📎 Bằng chứng: {esc(row.get('Bằng chứng')) or '—'}",
        ]
        return "\n".join(lines)

    def _tom_tat_hom_nay(self):
        _, rows = dk.doc_chuyen(self.svc, self.sid)
        hom_nay = dk.ngay_vn()
        cua_hom_nay = [r for r in rows if str(r.get("Ngày", "")) == hom_nay]
        dem = Counter(str(r.get("Tiến trình", "")) for r in cua_hom_nay)
        dang_mo = [
            r for r in cua_hom_nay
            if str(r.get("Tiến trình", "")) != "DONG_CA"
        ]
        lines = [
            f"📊 <b>Tổng hợp ngày {esc(hom_nay)}</b>",
            f"🟤 Tổng chuyến: {len(cua_hom_nay)}",
            f"🟠 Đang mở: {len(dang_mo)}",
            f"🟢 Đã đóng ca: {dem.get('DONG_CA', 0)}",
        ]
        if dem:
            lines.append("")
            lines.append("🔵 Theo tiến trình:")
            for ma in dk.THU_TU + ["SU_CO"]:
                if dem.get(ma):
                    t = dk.TRANG_THAI[ma]
                    lines.append(
                        f"   • {t['emoji']} {esc(t['nhan'])} ({ma}): {dem[ma]}")
        if dang_mo:
            lines.append("")
            lines.append("📋 Chuyến đang mở:")
            for r in dang_mo[-8:]:
                st = str(r.get("Tiến trình", ""))
                t = dk.TRANG_THAI.get(st, {"emoji": "⚪", "nhan": st})
                lines.append(
                    f"   • {t['emoji']} <code>{esc(r.get('Mã chuyến'))}</code> · "
                    f"{esc(r.get('Địa điểm')) or '—'} · "
                    f"{esc(r.get('Giờ bắt đầu')) or '—'}")
        return "\n".join(lines)

    def _gui_ds_mo(self, chat_id, nv, la_admin=False):
        _, rows = dk.doc_chuyen(self.svc, self.sid)
        if nv:
            rows = [
                r for r in rows
                if str(r.get("Mã NV", "")) == nv["ma"]
            ]
        elif not la_admin:
            self._tra_loi(chat_id, "🔴 Bạn chưa được phân quyền xem chuyến.")
            return
        rows = [
            r for r in rows
            if str(r.get("Tiến trình", "")) != "DONG_CA"
        ]
        if not rows:
            self._tra_loi(chat_id, "📋 Không có chuyến nào đang mở.")
            return
        for r in rows[-3:]:
            ma = str(r.get("Mã chuyến", ""))
            if nv:
                self._tra_loi(
                    chat_id, self._the_chuyen(r), self._kb_chuyen(ma))
            else:
                self._tra_loi(chat_id, self._the_chuyen(r))

    def _tao_ma_moi(self, rows=None, now=None):
        now = now or dk.bay_gio()
        if rows is None:
            _, rows = dk.doc_chuyen(self.svc, self.sid)
        tien_to = f"DK-{now.strftime('%y%m%d')}-"
        so = 0
        for r in rows:
            ma = str(r.get("Mã chuyến", "") or "")
            if ma.startswith(tien_to):
                try:
                    so = max(so, int(ma.rsplit("-", 1)[1]))
                except (ValueError, IndexError):
                    pass
        return f"{tien_to}{so + 1:03d}"

    def _bao_admin(self, text):
        for cid in sorted(self.admin_ids):
            self._tra_loi(cid, text)

    def _tin_bao_cap_nhat(self, nv, row, cu, moi):
        cu_t = dk.TRANG_THAI.get(
            cu, {"emoji": "⚪", "nhan": cu or "Chưa có"})
        moi_t = dk.TRANG_THAI.get(
            moi, {"emoji": "⚪", "nhan": moi})
        if moi == "SU_CO":
            dau = "🔴 <b>SỰ CỐ</b>"
        elif moi == "DONG_CA":
            dau = "🟢 <b>Đóng ca</b>"
        elif moi == "DA_THU_TIEN":
            dau = "🟢 <b>Đã thu tiền</b>"
        else:
            dau = f"{moi_t['emoji']} <b>Cập nhật chuyến</b>"
        lines = [
            f"{dau} <code>{esc(row.get('Mã chuyến'))}</code>",
            f"👤 NV {esc(nv['ma'])} - {esc(nv['ten'])} ({esc(nv['username'])})",
            f"📌 {cu_t['emoji']} {esc(cu_t['nhan'])} → "
            f"{moi_t['emoji']} <b>{esc(moi_t['nhan'])}</b>",
            f"🏨 {esc(row.get('Địa điểm')) or '—'} · "
            f"🚪 {esc(row.get('Số phòng')) or '—'} · "
            f"🧾 {esc(row.get('Gói')) or '—'} · "
            f"💰 {esc(row.get('Giá')) or '—'}",
        ]
        if row.get("Ghi chú"):
            lines.append(f"📝 {esc(row.get('Ghi chú'))}")
        if row.get("Bằng chứng"):
            lines.append(f"📎 {esc(row.get('Bằng chứng'))}")
        return "\n".join(lines)

    # --- Hành động ---
    def _tao_chuyen_moi(self, nv, chat_id):
        now = dk.bay_gio()
        today = dk.ngay_vn(now)
        try:
            _, rows = dk.doc_chuyen(self.svc, self.sid)
        except Exception as exc:
            print(f"🔴 Không đọc được Google Sheet: {exc}")
            self._tra_loi(
                chat_id, "🔴 Không đọc được Google Sheet. Thử lại nhé.")
            return
        for r in rows:
            if (str(r.get("Mã NV", "")) == nv["ma"]
                    and str(r.get("Tiến trình", "")) == "CO_KHACH"
                    and str(r.get("Ngày", "")) == today
                    and not str(r.get("Địa điểm", "")).strip()
                    and not str(r.get("Khách", "")).strip()):
                ma = str(r.get("Mã chuyến", ""))
                self._tra_loi(
                    chat_id,
                    "🟡 Chuyến này đang chờ nhập thông tin:\n\n"
                    + self._the_chuyen(r),
                    self._kb_chuyen(ma))
                return
        ma = self._tao_ma_moi(rows=rows, now=now)
        luc = dk.dinh_dang_luc(now)
        du_lieu = {
            "Mã chuyến": ma,
            "Ngày": today,
            "Mã NV": nv["ma"],
            "Tên NV": nv["ten"],
            "Username": nv["username"],
            "Tiến trình": "CO_KHACH",
            "Giờ bắt đầu": dk.gio_ngan(now),
            "Người tạo": nv["username"],
            "Cập nhật bởi": nv["username"],
            "Cập nhật lúc": luc,
        }
        try:
            row = dk.tao_chuyen(self.svc, self.sid, du_lieu)
            dk.them_nhat_ky(self.svc, self.sid, {
                "Thời gian": luc,
                "Mã chuyến": ma,
                "Mã NV": nv["ma"],
                "Hành động": "Tạo chuyến mới",
                "Tiến trình cũ": "",
                "Tiến trình mới": "CO_KHACH",
                "Ghi chú": "Khách vừa liên hệ",
                "Người cập nhật": nv["username"],
            })
        except Exception as exc:
            print(f"🔴 Lỗi tạo chuyến mới: {exc}")
            self._tra_loi(chat_id, "🔴 Không tạo được chuyến. Thử lại nhé.")
            return
        self._tra_loi(
            chat_id,
            "🟡 <b>Đã tạo chuyến mới.</b>\n"
            "Nhấn ✏️ Nhập thông tin hoặc chọn bước tiếp theo.\n\n"
            + self._the_chuyen(row),
            self._kb_chuyen(ma))
        self._bao_admin(
            f"🟡 <b>Có khách mới</b> <code>{esc(ma)}</code>\n"
            f"👤 NV {esc(nv['ma'])} - {esc(nv['ten'])}\n"
            "📌 Chờ xác nhận booking.")

    def _cap_nhat_trang_thai(self, cq, nv, ma, moi):
        cq_id = cq.get("id")
        msg = cq.get("message") or {}
        chat_id = (msg.get("chat") or {}).get("id")
        message_id = msg.get("message_id")
        if moi not in dk.TRANG_THAI:
            self._tl_callback(
                cq_id, "🔴 Mã trạng thái không hợp lệ.", alert=True)
            return
        try:
            row = dk.tim_chuyen(self.svc, self.sid, ma)
        except Exception as exc:
            print(f"🔴 Không đọc được chuyến {ma}: {exc}")
            self._tl_callback(
                cq_id, "🔴 Lỗi đọc Google Sheet. Thử lại nhé.", alert=True)
            return
        if not row:
            self._tl_callback(cq_id, "🔴 Không tìm thấy chuyến.", alert=True)
            return
        cu = str(row.get("Tiến trình", "") or "")
        t_moi = dk.TRANG_THAI[moi]
        if cu == moi:
            self._tl_callback(
                cq_id, f"Chuyến đang ở trạng thái {t_moi['emoji']} {t_moi['nhan']}.")
            return
        now = dk.bay_gio()
        luc = dk.dinh_dang_luc(now)
        thay_doi = {
            "Tiến trình": moi,
            "Cập nhật bởi": nv["username"],
            "Cập nhật lúc": luc,
        }
        cot = dk.COT_GIO.get(moi)
        if cot and not str(row.get(cot, "") or "").strip():
            thay_doi[cot] = dk.gio_ngan(now)
        try:
            moi_row = dk.cap_nhat_chuyen(
                self.svc, self.sid, ma, thay_doi)
            dk.them_nhat_ky(self.svc, self.sid, {
                "Thời gian": luc,
                "Mã chuyến": ma,
                "Mã NV": nv["ma"],
                "Hành động": "Cập nhật tiến trình",
                "Tiến trình cũ": cu,
                "Tiến trình mới": moi,
                "Ghi chú": "",
                "Người cập nhật": nv["username"],
            })
        except Exception as exc:
            print(f"🔴 Lỗi cập nhật chuyến {ma}: {exc}")
            self._tl_callback(
                cq_id, "🔴 Lỗi lưu Google Sheet. Thử lại nhé.", alert=True)
            return
        self._sua(
            chat_id, message_id, self._the_chuyen(moi_row),
            self._kb_chuyen(ma))
        self._tl_callback(
            cq_id, f"✅ Đã cập nhật: {t_moi['emoji']} {t_moi['nhan']}")
        self._bao_admin(self._tin_bao_cap_nhat(nv, moi_row, cu, moi))
        if moi == "SU_CO":
            self.cho_nhap[chat_id] = {"ma": ma, "loai": "su_co"}
            self._tra_loi(
                chat_id,
                f"🔴 Đã đánh dấu sự cố cho chuyến "
                f"<code>{esc(ma)}</code>.\n"
                "Gửi tin nhắn mô tả ngắn tình hình "
                "(vd: khách say, không chịu trả tiền).\n"
                "Gõ /huy để bỏ.")

    def _luu_bang_chung(self, chat_id, nv, noi_dung):
        try:
            _, rows = dk.doc_chuyen(self.svc, self.sid)
        except Exception as exc:
            print(f"🔴 Không đọc được Google Sheet: {exc}")
            self._tra_loi(chat_id, "🔴 Không đọc được Google Sheet.")
            return
        mo = [
            r for r in rows
            if str(r.get("Mã NV", "")) == nv["ma"]
            and str(r.get("Tiến trình", "")) != "DONG_CA"
        ]
        if not mo:
            self._tra_loi(
                chat_id,
                "📎 Chưa có chuyến nào đang mở. "
                "Nhấn 🟡 Có khách mới trước khi gửi bằng chứng.")
            return
        row = max(mo, key=lambda r: int(r.get("_dong", 0) or 0))
        ma = str(row.get("Mã chuyến", ""))
        cu = str(row.get("Bằng chứng", "") or "").strip()
        moi = f"{cu} | {noi_dung}".strip(" |") if cu else noi_dung
        now = dk.bay_gio()
        luc = dk.dinh_dang_luc(now)
        try:
            dk.cap_nhat_chuyen(self.svc, self.sid, ma, {
                "Bằng chứng": moi,
                "Cập nhật bởi": nv["username"],
                "Cập nhật lúc": luc,
            })
            dk.them_nhat_ky(self.svc, self.sid, {
                "Thời gian": luc,
                "Mã chuyến": ma,
                "Mã NV": nv["ma"],
                "Hành động": "Lưu bằng chứng",
                "Tiến trình cũ": str(row.get("Tiến trình", "")),
                "Tiến trình mới": str(row.get("Tiến trình", "")),
                "Ghi chú": noi_dung[:250],
                "Người cập nhật": nv["username"],
            })
        except Exception as exc:
            print(f"🔴 Lỗi lưu bằng chứng {ma}: {exc}")
            self._tra_loi(chat_id, "🔴 Không lưu được bằng chứng. Thử lại nhé.")
            return
        self._tra_loi(
            chat_id,
            f"📎 Đã lưu bằng chứng vào chuyến <code>{esc(ma)}</code>.\n"
            "Nếu em vừa xuất phát, nhấn 🔵 Đang di chuyển trên bảng chuyến.")

    def _tach_lenh(self, text):
        phan = text.split(maxsplit=1)
        cmd = phan[0].split("@")[0].lower().lstrip("/")
        return cmd, (phan[1].strip() if len(phan) > 1 else "")

    # --- Xử lý tin nhắn ---
    def _xu_ly_tin_nhan(self, msg):
        chat_id = (msg.get("chat") or {}).get("id")
        uid = (msg.get("from") or {}).get("id")
        nv = self._nhan_vien(uid)
        la_admin = uid in self.admin_ids
        text = str(msg.get("text") or msg.get("caption") or "").strip()

        if text.startswith("/"):
            cmd, _ = self._tach_lenh(text)
            if cmd == "start":
                if nv:
                    self._tra_loi(
                        chat_id,
                        f"🟢 Xin chào <b>{esc(nv['ma'])} - {esc(nv['ten'])}</b>!\n"
                        "Đây là bot ghi tiến trình đi khách.\n"
                        "Chọn nút bên dưới hoặc gõ /help để xem hướng dẫn.",
                        self._kb_home())
                elif la_admin:
                    self._tra_loi(
                        chat_id,
                        "🟢 Đã kết nối bot đi khách. "
                        "Bạn sẽ nhận thông báo khi nhân viên cập nhật chuyến.")
                else:
                    self._tra_loi(
                        chat_id,
                        "🔴 Tài khoản này chưa được phân quyền sử dụng bot đi khách.\n"
                        "Vui lòng liên hệ CSKH @xiuche_gaigoi2025.")
                return
            if cmd in ("help", "huongdan"):
                self._tra_loi(chat_id, huong_dan(),
                              self._kb_home() if (nv or la_admin) else None)
                return
            if not (nv or la_admin):
                self._tra_loi(
                    chat_id,
                    "🔴 Tài khoản này chưa được phân quyền sử dụng bot đi khách.")
                return
            if cmd == "huy":
                self.cho_nhap.pop(chat_id, None)
                self._tra_loi(chat_id, "🟡 Đã hủy thao tác đang nhập.")
                return
            if cmd == "homnay" or cmd == "baocao":
                try:
                    self._tra_loi(chat_id, self._tom_tat_hom_nay())
                except Exception as exc:
                    print(f"🔴 Lỗi tổng hợp hôm nay: {exc}")
                    self._tra_loi(chat_id, "🔴 Không đọc được Google Sheet.")
                return
            if cmd in ("chuyen", "hientai"):
                self._gui_ds_mo(chat_id, nv, la_admin)
                return
            if cmd in ("khachmoi", "new"):
                if not nv:
                    self._tra_loi(
                        chat_id, "🔴 Chỉ nhân viên được phân quyền mới tạo chuyến.")
                    return
                self._tao_chuyen_moi(nv, chat_id)
                return
            self._tra_loi(
                chat_id,
                "❓ Lệnh không hợp lệ. Gõ /help để xem hướng dẫn.",
                self._kb_home() if nv else None)
            return

        if not nv:
            if la_admin:
                return
            self._tra_loi(
                chat_id,
                "🔴 Tài khoản này chưa được phân quyền sử dụng bot đi khách.\n"
                "Vui lòng liên hệ CSKH @xiuche_gaigoi2025.")
            return

        anh = msg.get("photo") or []
        tep = msg.get("document")
        if anh:
            fid = str(anh[-1].get("file_id", ""))
            noi = f"[{dk.gio_ngan()}] Ảnh Telegram (file_id: {fid})"
            if text:
                noi += f" - {text[:300]}"
            self._luu_bang_chung(chat_id, nv, noi)
            return
        if tep:
            fid = str(tep.get("file_id", ""))
            ten_tep = str(tep.get("file_name", "tệp"))
            noi = f"[{dk.gio_ngan()}] Tệp {ten_tep} (file_id: {fid})"
            if text:
                noi += f" - {text[:300]}"
            self._luu_bang_chung(chat_id, nv, noi)
            return

        cho = self.cho_nhap.get(chat_id)
        if cho and text:
            self._xu_ly_nhap(chat_id, nv, cho, text)
            return

        m = re.search(r"https?://\S+", text)
        if m:
            self._luu_bang_chung(
                chat_id, nv,
                f"[{dk.gio_ngan()}] Liên kết: {m.group(0)[:500]}")
            return

        self._tra_loi(
            chat_id,
            "❓ Không rõ yêu cầu. Em chọn nút trên bảng chuyến, "
            "gửi link/ảnh để lưu bằng chứng, hoặc gõ /help để xem hướng dẫn.",
            self._kb_home())

    def _xu_ly_nhap(self, chat_id, nv, cho, text):
        ma = str(cho.get("ma", ""))
        loai = str(cho.get("loai", ""))
        if find_unaccented(text):
            self._tra_loi(
                chat_id,
                "🟡 Tin nhắn đang thiếu dấu tiếng Việt. "
                "Vui lòng gõ lại có dấu đầy đủ để lưu vào Google Sheet.\n"
                "Ví dụ: Nguyễn Văn A | Quận 1 | Phòng 203 | "
                "Gói 1 giờ | 4.000 | Khách vui vẻ")
            return
        try:
            row = dk.tim_chuyen(self.svc, self.sid, ma)
        except Exception as exc:
            print(f"🔴 Không đọc được chuyến {ma}: {exc}")
            self._tra_loi(chat_id, "🔴 Không đọc được Google Sheet.")
            return
        if not row:
            self.cho_nhap.pop(chat_id, None)
            self._tra_loi(
                chat_id, f"🔴 Không tìm thấy chuyến <code>{esc(ma)}</code>.")
            return
        now = dk.bay_gio()
        luc = dk.dinh_dang_luc(now)
        gio = dk.gio_ngan(now)
        cu = str(row.get("Tiến trình", "") or "")
        try:
            if loai == "info":
                parts = [p.strip() for p in text.split("|")]
                if len(parts) < 2:
                    self._tra_loi(
                        chat_id,
                        "🟡 Cần các phần ngăn cách bằng dấu |. Ví dụ:\n"
                        "<code>Nguyễn Văn A | Queensland Hotel Pasay | 243 | "
                        "Gói 1 giờ | 4.000 | Khách vui vẻ</code>")
                    return
                parsed = self._parse_thong_tin(text)
                thay_doi = {k: v for k, v in parsed.items() if v}
                thay_doi["Cập nhật bởi"] = nv["username"]
                thay_doi["Cập nhật lúc"] = luc
                moi_row = dk.cap_nhat_chuyen(
                    self.svc, self.sid, ma, thay_doi)
                dk.them_nhat_ky(self.svc, self.sid, {
                    "Thời gian": luc,
                    "Mã chuyến": ma,
                    "Mã NV": nv["ma"],
                    "Hành động": "Cập nhật thông tin khách",
                    "Tiến trình cũ": cu,
                    "Tiến trình mới": cu,
                    "Ghi chú": " | ".join(
                        f"{k}: {v}" for k, v in parsed.items() if v),
                    "Người cập nhật": nv["username"],
                })
                self.cho_nhap.pop(chat_id, None)
                self._tra_loi(
                    chat_id,
                    "✏️ Đã cập nhật thông tin chuyến.\n\n"
                    + self._the_chuyen(moi_row),
                    self._kb_chuyen(ma))
                return

            ghi_chu_cu = str(row.get("Ghi chú", "") or "").strip()
            if loai == "su_co":
                dong_moi = f"Sự cố [{gio}]: {text}"
                hanh_dong = "Ghi chú sự cố"
            else:
                dong_moi = f"[{gio}] {text}"
                hanh_dong = "Thêm ghi chú"
            ghi_moi = (
                f"{ghi_chu_cu} | {dong_moi}".strip(" |")
                if ghi_chu_cu else dong_moi)
            moi_row = dk.cap_nhat_chuyen(self.svc, self.sid, ma, {
                "Ghi chú": ghi_moi,
                "Cập nhật bởi": nv["username"],
                "Cập nhật lúc": luc,
            })
            dk.them_nhat_ky(self.svc, self.sid, {
                "Thời gian": luc,
                "Mã chuyến": ma,
                "Mã NV": nv["ma"],
                "Hành động": hanh_dong,
                "Tiến trình cũ": cu,
                "Tiến trình mới": cu,
                "Ghi chú": text[:250],
                "Người cập nhật": nv["username"],
            })
        except Exception as exc:
            print(f"🔴 Lỗi lưu nhập liệu chuyến {ma}: {exc}")
            self._tra_loi(chat_id, "🔴 Lỗi lưu Google Sheet. Thử lại nhé.")
            return
        self.cho_nhap.pop(chat_id, None)
        if loai == "su_co":
            self._bao_admin(
                f"🔴 <b>SỰ CỐ</b> <code>{esc(ma)}</code>\n"
                f"👤 NV {esc(nv['ma'])} - {esc(nv['ten'])}\n"
                f"📝 {esc(text)}")
            self._tra_loi(
                chat_id,
                "🔴 Đã ghi nhận sự cố và báo CSKH/admin.\n\n"
                + self._the_chuyen(moi_row),
                self._kb_chuyen(ma))
        else:
            self._tra_loi(
                chat_id,
                "📝 Đã lưu ghi chú.\n\n" + self._the_chuyen(moi_row),
                self._kb_chuyen(ma))

    # --- Xử lý nút bấm ---
    def _xu_ly_callback(self, cq):
        cq_id = cq.get("id")
        msg = cq.get("message") or {}
        chat_id = (msg.get("chat") or {}).get("id")
        uid = (cq.get("from") or {}).get("id")
        data = str(cq.get("data") or "")
        nv = self._nhan_vien(uid)
        la_admin = uid in self.admin_ids

        if data == "today":
            if not (nv or la_admin):
                self._tl_callback(
                    cq_id, "🔴 Chưa được phân quyền.", alert=True)
                return
            self._tl_callback(cq_id)
            try:
                self._tra_loi(chat_id, self._tom_tat_hom_nay())
            except Exception as exc:
                print(f"🔴 Lỗi tổng hợp hôm nay: {exc}")
                self._tra_loi(chat_id, "🔴 Không đọc được Google Sheet.")
            return
        if data == "open":
            if not (nv or la_admin):
                self._tl_callback(
                    cq_id, "🔴 Chưa được phân quyền.", alert=True)
                return
            self._tl_callback(cq_id)
            self._gui_ds_mo(chat_id, nv, la_admin)
            return
        if data == "help":
            self._tl_callback(cq_id)
            self._tra_loi(chat_id, huong_dan())
            return
        if not nv:
            self._tl_callback(
                cq_id, "🔴 Tài khoản chưa được phân quyền cập nhật.",
                alert=True)
            return
        if data == "new":
            self._tl_callback(cq_id)
            self._tao_chuyen_moi(nv, chat_id)
            return
        if data.startswith("st:"):
            phan = data.split(":", 2)
            if len(phan) != 3:
                self._tl_callback(
                    cq_id, "🔴 Nút không hợp lệ.", alert=True)
                return
            self._cap_nhat_trang_thai(cq, nv, phan[1], phan[2])
            return
        if data.startswith("info:") or data.startswith("note:"):
            loai, _, ma = data.partition(":")
            if not ma:
                self._tl_callback(
                    cq_id, "🔴 Nút không hợp lệ.", alert=True)
                return
            self.cho_nhap[chat_id] = {"ma": ma, "loai": loai}
            if loai == "info":
                self._tl_callback(cq_id, "Nhập thông tin khách")
                self._tra_loi(
                    chat_id,
                    f"✏️ Nhập thông tin chuyến <code>{esc(ma)}</code>.\n"
                    "Gửi một tin nhắn theo mẫu, các phần ngăn cách bằng dấu |:\n"
                    "<code>Tên khách | Địa điểm | Số phòng | Gói | Giá | Ghi chú</code>\n"
                    "Ví dụ:\n"
                    "<code>Nguyễn Văn A | Queensland Hotel Pasay | 243 | "
                    "Gói 1 giờ | 4.000 | Khách vui vẻ</code>\n"
                    "Gõ /huy để bỏ.")
            else:
                self._tl_callback(cq_id, "Nhập ghi chú")
                self._tra_loi(
                    chat_id,
                    f"📝 Gửi nội dung ghi chú cho chuyến "
                    f"<code>{esc(ma)}</code> (một tin nhắn).\n"
                    "Gõ /huy để bỏ.")
            return
        self._tl_callback(cq_id, "🔴 Nút không hợp lệ.", alert=True)

    # --- Chạy bot ---
    def _dat_lenh(self):
        cmds = [
            {"command": c, "description": d} for c, d in CHU_LENH
        ]
        self._goi("setMyCommands", commands=cmds)

    def chay(self, bat_http=True, stop_event=None):
        global BOT_USERNAME
        ok, me, err = self._goi("getMe")
        if not ok:
            raise SystemExit(f"🔴 Token không hợp lệ: {err}")
        me = me or {}
        self.bot_username = str(me.get("username", "") or "")
        if not BOT_USERNAME:
            BOT_USERNAME = self.bot_username
        print(f"🟢 Bot @{self.bot_username} đã kết nối Telegram.")
        print("🟡 Nhắc: nhân viên và CSKH cần nhấn Start với bot này.")
        self._goi("deleteWebhook", drop_pending_updates=False)
        self._dat_lenh()
        if bat_http:
            bat_health_server()
        print(f"🟢 Bot @{self.bot_username} đang chạy.")

        offset = 0
        while not (stop_event and stop_event.is_set()):
            ok, res, err = api_call(
                self.session, self.token, "getUpdates",
                offset=offset, timeout=25,
                allowed_updates=["message", "callback_query"])
            if not ok:
                code = (err or {}).get("code")
                if code == 409:
                    print(f"🟡 Bot @{self.bot_username}: có tiến trình khác "
                          "dùng cùng token; chờ 15 giây rồi thử lại.")
                    time.sleep(15)
                    continue
                if code == 429:
                    cho = ((err or {}).get("parameters") or {}).get(
                        "retry_after", 3)
                    time.sleep(float(cho) + 1)
                    continue
                print(f"🟡 Bot @{self.bot_username} lỗi getUpdates: {err}")
                time.sleep(3)
                continue

            for upd in res or []:
                offset = max(offset, int(upd.get("update_id", 0)) + 1)
                try:
                    if "callback_query" in upd:
                        self._xu_ly_callback(upd["callback_query"])
                    elif "message" in upd:
                        self._xu_ly_tin_nhan(upd["message"])
                except Exception as exc:
                    print(f"🔴 Bot @{self.bot_username} lỗi update: {exc}")
                    traceback.print_exc()
        print(f"🟡 Bot @{self.bot_username} đã dừng.")


# ----------------------------- Kiểm tra -----------------------------
def chay_kiem_tra(token_file=None):
    nap_bien_tu_file()
    token = nap_token(token_file)
    session = requests.Session()
    ok, me, err = api_call(session, token, "getMe")
    if not ok:
        print(f"🔴 Token không hợp lệ hoặc lỗi: "
              f"{(err or {}).get('description', 'không rõ')}")
        return 2
    me = me or {}
    print("🟢 Bot hợp lệ:")
    print(f"   ID        : {me.get('id')}")
    print(f"   Username  : @{me.get('username')}")
    print(f"   Tên       : {me.get('first_name', '')}")
    ds = nap_nhan_vien()
    ds_txt = ", ".join(
        f"{v['ma']} {v['username']}" for v in ds.values())
    print(f"🟤 Nhân viên được phân quyền: {ds_txt}")
    print(f"🟤 Admin/CSKH nhận thông báo: {len(nap_admin_ids())} người")
    try:
        svc = dk.get_service()
        sid = dk.nap_sid()
        ids = dk.sheet_ids(svc, sid)
        thieu = [
            t for t in (dk.TAB_CHUYEN, dk.TAB_NHAT_KY) if t not in ids
        ]
        if thieu:
            print(f"🟡 Thiếu tab: {', '.join(thieu)} — chạy: "
                  "python telegram_di_khach_bot.py --init-sheet")
        else:
            _, chuyen = dk.doc_chuyen(svc, sid)
            _, nhat_ky = dk.doc_nhat_ky(svc, sid)
            print(f"🟢 Google Sheet OK: {len(chuyen)} chuyến, "
                  f"{len(nhat_ky)} dòng nhật ký")
    except SystemExit as exc:
        print(str(exc))
        return 1
    except Exception as exc:
        print(f"🔴 Không đọc được Google Sheet: {exc}")
        return 1
    try:
        web_di_khach.kiem_tra_tinh()
        print("🟢 Trang web dashboard sẵn sàng: / và /api/di-khach")
    except Exception as exc:
        print(f"🔴 Lỗi trang web dashboard: {exc}")
        return 1
    print("🟢 Kiểm tra xong.")
    return 0


def chay_selftest():
    nap_bien_tu_file()
    loi = []

    def kiem(ten, dieu_kien):
        if dieu_kien:
            print(f"🟢 {ten}")
        else:
            print(f"🔴 {ten}")
            loi.append(ten)

    kiem("Có đủ 12 tiến trình chuẩn", len(dk.THU_TU) == 12)
    kiem("Có trạng thái sự cố", "SU_CO" in dk.TRANG_THAI)
    kiem("Mọi trạng thái có nhãn, emoji và màu",
         all(x.get("nhan") and x.get("emoji") and x.get("mau")
             for x in dk.TRANG_THAI.values()))
    kiem("Cột giờ nằm trong danh sách tiến trình",
         all(k in dk.TRANG_THAI for k in dk.COT_GIO))

    for ten, ds in [
        ("tiêu đề chuyến", dk.CHUYEN_HEADERS),
        ("tiêu đề nhật ký", dk.NHATKY_HEADERS),
        ("nhãn tiến trình", [x["nhan"] for x in dk.TRANG_THAI.values()]),
        ("mô tả lệnh", [d for _, d in CHU_LENH]),
    ]:
        sai = [v for v in ds if find_unaccented(v)]
        kiem(f"Tiếng Việt có dấu: {ten}", not sai)
        if sai:
            print(f"   Từ thiếu dấu: {sai}")
    kiem("Hướng dẫn có dấu đầy đủ", not find_unaccented(huong_dan()))

    bot = Bot("", None, None, set(), nhan_vien={})
    parsed = bot._parse_thong_tin(
        "Nguyễn Văn A | Quận 1 | Phòng 203 | Gói 1 giờ | 4.000 | Khách vui vẻ")
    kiem("Tách thông tin khách 6 phần",
         parsed["Khách"] == "Nguyễn Văn A" and parsed["Giá"] == "4.000")

    row = {h: "" for h in dk.CHUYEN_HEADERS}
    row.update({
        "Mã chuyến": "DK-261218-001", "Mã NV": "802", "Tên NV": "Ha rii",
        "Username": "@Harii0109", "Tiến trình": "CO_KHACH",
    })
    the = bot._the_chuyen(row)
    kiem("Thẻ chuyến có mã và trạng thái",
         "DK-261218-001" in the and "CO_KHACH" in the)
    nut = [n for hang in bot._kb_chuyen("DK-261218-001") for n in hang]
    kiem("Bàn phím có nút sự cố",
         any("SU_CO" in n.get("callback_data", "") for n in nut))
    kiem("Bàn phím có nút đóng ca",
         any("DONG_CA" in n.get("callback_data", "") for n in nut))
    try:
        web_di_khach.kiem_tra_tinh()
        kiem("Trang web ẩn tên khách và bằng chứng", True)
    except Exception as exc:
        print(f"   Chi tiết web: {exc}")
        kiem("Trang web ẩn tên khách và bằng chứng", False)

    try:
        svc = dk.get_service()
        sid = dk.nap_sid()
        ids = dk.sheet_ids(svc, sid)
        kiem("Có tab Chuyến", dk.TAB_CHUYEN in ids)
        kiem("Có tab Nhật ký", dk.TAB_NHAT_KY in ids)
        _, chuyen = dk.doc_chuyen(svc, sid)
        print(f"🟤 Dữ liệu hiện tại: {len(chuyen)} chuyến")
    except Exception as exc:
        kiem("Đọc được Google Sheet", False)
        print(f"   Chi tiết: {exc}")

    if loi:
        print(f"\n🔴 Tự kiểm tra thất bại: {len(loi)} mục.")
        return 1
    print("\n🟢 Tự kiểm tra đạt toàn bộ.")
    return 0


def chay_bot(token_file=None):
    nap_bien_tu_file()
    token = nap_token(token_file)
    svc = dk.get_service()
    sid = dk.nap_sid()
    dk.ensure_tabs(svc, sid)
    web_di_khach.dat_kho(dk.get_service(), sid, nap_sheet_url(sid))
    bot = Bot(token, svc, sid, nap_admin_ids(), nap_nhan_vien())
    bot.chay()


def main():
    p = argparse.ArgumentParser(
        description="Bot Telegram nhân viên tự cập nhật tiến trình đi khách")
    p.add_argument("--check", action="store_true",
                   help="Kiểm tra token, phân quyền và Google Sheet")
    p.add_argument("--selftest", action="store_true",
                   help="Tự kiểm tra logic và kết nối Google Sheet")
    p.add_argument("--init-sheet", action="store_true",
                   help="Tạo/định dạng 2 tab chuyến khách trên Google Sheet")
    p.add_argument("--token-file", default=None,
                   help="File .env chứa token bot")
    args = p.parse_args()

    if args.init_sheet:
        nap_bien_tu_file()
        svc = dk.get_service()
        sid = dk.nap_sid()
        dk.ensure_tabs(svc, sid)
        print(f"✅ Đã tạo/kiểm tra 2 tab: {dk.TAB_CHUYEN}, {dk.TAB_NHAT_KY}")
        print(f"📄 https://docs.google.com/spreadsheets/d/{sid}/edit")
        return 0
    if args.check:
        return chay_kiem_tra(args.token_file)
    if args.selftest:
        return chay_selftest()
    try:
        chay_bot(args.token_file)
    except KeyboardInterrupt:
        print("🟡 Đã dừng bot.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
