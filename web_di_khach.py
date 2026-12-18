"""Trang web công khai hiển thị tiến trình đi khách.

Dùng chung tiến trình với bot Telegram:
    - Trang chính:  /  hoặc /di-khach
    - API JSON:     /api/di-khach  (có ?fresh=1 để bỏ qua bộ nhớ đệm)
    - Health:       /health  (do bot xử lý)

Bảo mật:
    - Không trả về cột "Khách" và "Bằng chứng" ra trang công khai.
    - Không chứa token hay thông tin Service Account.
"""

from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path

import di_khach_sheet as dk

BASE = Path(__file__).resolve().parent
HTML_FILE = BASE / "web_di_khach.html"

_KHO = {
    "svc": None,
    "sid": "",
    "sheet_url": "",
    "lock": threading.Lock(),
    "cache": None,
    "cache_luc": 0.0,
    "cache_giay": 5.0,
}


def dat_kho(svc, sid, sheet_url=""):
    """Gắn kết nối Google Sheet cho máy chủ web."""
    try:
        cache_giay = float(os.getenv("WEB_CACHE_SECONDS", "5") or 5)
    except ValueError:
        cache_giay = 5.0
    _KHO.update({
        "svc": svc,
        "sid": sid,
        "sheet_url": sheet_url,
        "cache": None,
        "cache_luc": 0.0,
        "cache_giay": cache_giay,
    })


def _sap_xep(rows):
    return sorted(
        rows,
        key=lambda r: (
            1 if str(r.get("Tiến trình", "")) == "DONG_CA" else 0,
            -int(r.get("_dong", 0) or 0),
        ),
    )


def _chuyen_cong_khai(r, hom_nay):
    ma = str(r.get("Mã chuyến", "") or "")
    st = str(r.get("Tiến trình", "") or "")
    tt = dk.TRANG_THAI.get(
        st, {"nhan": st or "Chưa có", "emoji": "⚪", "mau": "E5E7EB"})
    return {
        "ma": ma,
        "ngay": str(r.get("Ngày", "") or ""),
        "ma_nv": str(r.get("Mã NV", "") or ""),
        "ten_nv": str(r.get("Tên NV", "") or ""),
        "trang_thai": st,
        "trang_thai_nhan": tt["nhan"],
        "trang_thai_emoji": tt["emoji"],
        "trang_thai_mau": tt["mau"],
        "dia_diem": str(r.get("Địa điểm", "") or ""),
        "so_phong": str(r.get("Số phòng", "") or ""),
        "goi": str(r.get("Gói", "") or ""),
        "gia": str(r.get("Giá", "") or ""),
        "gio_bat_dau": str(r.get("Giờ bắt đầu", "") or ""),
        "gio_den": str(r.get("Giờ đến", "") or ""),
        "gio_xong": str(r.get("Giờ xong", "") or ""),
        "gio_thu_tien": str(r.get("Giờ thu tiền", "") or ""),
        "gio_thanh_toan": str(r.get("Giờ thanh toán NV", "") or ""),
        "ghi_chu": str(r.get("Ghi chú", "") or ""),
        "cap_nhat_luc": str(r.get("Cập nhật lúc", "") or ""),
        "cap_nhat_boi": str(r.get("Cập nhật bởi", "") or ""),
        "la_hom_nay": str(r.get("Ngày", "") or "") == hom_nay,
        "dang_mo": st != "DONG_CA",
        "su_co": st == "SU_CO",
    }


def dung_du_lieu(rows, hom_nay=None, sheet_url="", generated_at=""):
    """Tạo JSON công khai từ danh sách dòng chuyến."""
    hom_nay = hom_nay or dk.ngay_vn()
    ds = [_chuyen_cong_khai(r, hom_nay) for r in _sap_xep(rows)]
    dem = {ma: 0 for ma in dk.TRANG_THAI}
    for x in ds:
        if x["la_hom_nay"]:
            dem[x["trang_thai"]] = dem.get(x["trang_thai"], 0) + 1
    hom_nay_list = [x for x in ds if x["la_hom_nay"]]
    mo_list = [x for x in ds if x["dang_mo"]]
    return {
        "generated_at": generated_at or dk.dinh_dang_luc(),
        "hom_nay": hom_nay,
        "sheet_url": sheet_url,
        "summary": {
            "total_today": len(hom_nay_list),
            "open_total": len(mo_list),
            "closed_today": sum(
                1 for x in hom_nay_list if x["trang_thai"] == "DONG_CA"),
            "incident_open": sum(1 for x in mo_list if x["su_co"]),
            "incident_today": sum(
                1 for x in hom_nay_list if x["su_co"]),
            "by_status_today": dem,
        },
        "trips": ds,
    }


def lay_du_lieu(bo_qua_cache=False):
    svc = _KHO.get("svc")
    sid = _KHO.get("sid")
    if not svc or not sid:
        raise RuntimeError("Chưa cấu hình kho dữ liệu web")
    with _KHO["lock"]:
        now = time.monotonic()
        if (not bo_qua_cache and _KHO["cache"] is not None
                and now - _KHO["cache_luc"] < _KHO["cache_giay"]):
            return _KHO["cache"]
        _, rows = dk.doc_chuyen(svc, sid)
        data = dung_du_lieu(rows, sheet_url=_KHO.get("sheet_url", ""))
        _KHO["cache"] = data
        _KHO["cache_luc"] = time.monotonic()
        return data


def doc_html():
    if not HTML_FILE.exists():
        return (
            "<!doctype html><meta charset='utf-8'>"
            "<h1>Thiếu tệp web_di_khach.html</h1>")
    return HTML_FILE.read_text(encoding="utf-8")


def _gui(handler, status, content_type, body: bytes):
    handler.send_response(status)
    handler.send_header("Content-Type", content_type)
    handler.send_header("Content-Length", str(len(body)))
    handler.send_header("Cache-Control", "no-store, max-age=0")
    handler.send_header("X-Content-Type-Options", "nosniff")
    handler.send_header("Referrer-Policy", "no-referrer")
    handler.end_headers()
    if handler.command != "HEAD":
        handler.wfile.write(body)


def xu_ly_trang(handler):
    try:
        body = doc_html().encode("utf-8")
        _gui(handler, 200, "text/html; charset=utf-8", body)
    except Exception as exc:  # noqa: BLE001
        print(f"🔴 Lỗi trang web đi khách: {exc}")
        _gui(handler, 500, "text/plain; charset=utf-8",
             "Lỗi hiển thị trang web".encode("utf-8"))


def xu_ly_api(handler, bo_qua_cache=False):
    try:
        data = lay_du_lieu(bo_qua_cache=bo_qua_cache)
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        _gui(handler, 200, "application/json; charset=utf-8", body)
    except Exception as exc:  # noqa: BLE001
        print(f"🔴 Lỗi API đi khách: {exc}")
        body = json.dumps(
            {"error": "Không đọc được dữ liệu"}, ensure_ascii=False
        ).encode("utf-8")
        _gui(handler, 503, "application/json; charset=utf-8", body)


def kiem_tra_tinh():
    """Kiểm tra nhanh phần thuần logic, dùng cho --selftest."""
    html_text = doc_html()
    assert "Tiến trình đi khách" in html_text
    assert "/api/di-khach" in html_text
    mau = {
        "Mã chuyến": "DK-TEST-001",
        "Ngày": "19/12/2026",
        "Mã NV": "802",
        "Tên NV": "Ha rii",
        "Tiến trình": "CO_KHACH",
        "Khách": "Tên khách bí mật",
        "Bằng chứng": "file_id_bi_mat",
        "_dong": 2,
    }
    data = dung_du_lieu([mau], hom_nay="19/12/2026",
                        sheet_url="https://example.com")
    assert data["summary"]["open_total"] == 1
    x = data["trips"][0]
    assert "Khách" not in x and "Bằng chứng" not in x
    chuoi = json.dumps(data, ensure_ascii=False)
    assert "Tên khách bí mật" not in chuoi
    assert "file_id_bi_mat" not in chuoi
    return True
