"""Tiện ích đọc/ghi 2 tab Google Sheet cho chuyến đi khách.

HAI TAB:
    - Đi khách - Chuyến   : mỗi dòng là một chuyến khách (trạng thái hiện tại)
    - Đi khách - Nhật ký  : lịch sử từng lần bấm cập nhật (chỉ thêm dòng)

GHI CHÚ:
    - Không tạo file .xlsx xuống máy; mọi dữ liệu nằm trên Google Sheet.
    - Tự đọc Service Account từ GOOGLE_CREDENTIALS / GOOGLE_CREDENTIALS_FILE
      hoặc file fb_sheet_sa.json để chạy được cả trên Render.
"""

import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

from google.oauth2 import service_account
from googleapiclient.discovery import build

BASE = Path(__file__).resolve().parent
CONFIG_FILE = BASE / "checklist_config.json"
SA_FILE = BASE / "fb_sheet_sa.json"
ALT_SA_FILE = BASE / "service_account.json"
SCOPES = [
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/drive",
]

TZ = timezone(timedelta(hours=8))

TAB_CHUYEN = "Đi khách - Chuyến"
TAB_NHAT_KY = "Đi khách - Nhật ký"

CHUYEN_HEADERS = [
    "Mã chuyến", "Ngày", "Mã NV", "Tên NV", "Username", "Khách",
    "Địa điểm", "Số phòng", "Gói", "Giá", "Tiến trình",
    "Giờ bắt đầu", "Giờ đến", "Giờ xong", "Giờ thu tiền",
    "Giờ thanh toán NV", "Ghi chú", "Bằng chứng", "Người tạo",
    "Cập nhật bởi", "Cập nhật lúc",
]

NHATKY_HEADERS = [
    "Thời gian", "Mã chuyến", "Mã NV", "Hành động", "Tiến trình cũ",
    "Tiến trình mới", "Ghi chú", "Người cập nhật",
]

TRANG_THAI = {
    "CO_KHACH": {"nhan": "Có khách", "emoji": "🟡", "mau": "FFF3CD"},
    "DA_XAC_NHAN": {"nhan": "Đã xác nhận booking", "emoji": "🟠", "mau": "FFE4CC"},
    "DANG_CHUAN_BI": {"nhan": "Đang chuẩn bị", "emoji": "🟠", "mau": "FFE4CC"},
    "DANG_DI_CHUYEN": {"nhan": "Đang di chuyển", "emoji": "🔵", "mau": "D6E4FF"},
    "DA_DEN": {"nhan": "Đã đến nơi", "emoji": "🟡", "mau": "FFF3CD"},
    "DANG_DICH_VU": {"nhan": "Đang phục vụ", "emoji": "🔵", "mau": "D6E4FF"},
    "CHO_THANH_TOAN": {"nhan": "Chờ thanh toán", "emoji": "🟡", "mau": "FFF3CD"},
    "DA_THU_TIEN": {"nhan": "Đã thu tiền", "emoji": "🟢", "mau": "D9EAD3"},
    "HOAN_TAT": {"nhan": "Hoàn tất", "emoji": "🟢", "mau": "D9EAD3"},
    "CHO_COMMISSION": {"nhan": "Chờ commission", "emoji": "🟠", "mau": "FFE4CC"},
    "DA_THANH_TOAN_NV": {
        "nhan": "Đã thanh toán nhân viên", "emoji": "🟢", "mau": "D9EAD3",
    },
    "DONG_CA": {"nhan": "Đóng ca", "emoji": "🟢", "mau": "D9EAD3"},
    "SU_CO": {"nhan": "Có sự cố", "emoji": "🔴", "mau": "F4CCCC"},
}

THU_TU = [
    "CO_KHACH", "DA_XAC_NHAN", "DANG_CHUAN_BI", "DANG_DI_CHUYEN",
    "DA_DEN", "DANG_DICH_VU", "CHO_THANH_TOAN", "DA_THU_TIEN",
    "HOAN_TAT", "CHO_COMMISSION", "DA_THANH_TOAN_NV", "DONG_CA",
]

# Cột giờ tự điền khi chuyển sang trạng thái tương ứng.
COT_GIO = {
    "CO_KHACH": "Giờ bắt đầu",
    "DA_DEN": "Giờ đến",
    "HOAN_TAT": "Giờ xong",
    "DA_THU_TIEN": "Giờ thu tiền",
    "DA_THANH_TOAN_NV": "Giờ thanh toán NV",
}

WIDTHS_CHUYEN = [
    130, 95, 60, 110, 120, 130, 200, 80, 130, 85, 165,
    95, 85, 85, 95, 125, 230, 230, 110, 110, 130,
]
WIDTHS_NHATKY = [135, 130, 60, 155, 145, 145, 260, 115]


def bay_gio():
    """Giờ hiện tại theo múi giờ Asia/Manila (UTC+8)."""
    return datetime.now(TZ)


def dinh_dang_luc(dt=None):
    dt = dt or bay_gio()
    return dt.strftime("%d/%m/%Y %H:%M")


def gio_ngan(dt=None):
    dt = dt or bay_gio()
    return dt.strftime("%H:%M")


def ngay_vn(dt=None):
    dt = dt or bay_gio()
    return dt.strftime("%d/%m/%Y")


def nap_sid():
    sid = os.getenv("SPREADSHEET_ID", "").strip()
    if sid:
        return sid
    if CONFIG_FILE.exists():
        return json.loads(CONFIG_FILE.read_text(encoding="utf-8"))["spreadsheet_id"]
    raise SystemExit("🔴 Chưa có SPREADSHEET_ID và checklist_config.json")


def get_service():
    raw = (os.getenv("GOOGLE_CREDENTIALS", "").strip()
           or os.getenv("GOOGLE_SERVICE_ACCOUNT_JSON", "").strip())
    if raw:
        try:
            info = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise SystemExit(f"🔴 GOOGLE_CREDENTIALS không phải JSON hợp lệ: {exc}")
        creds = service_account.Credentials.from_service_account_info(
            info, scopes=SCOPES)
    else:
        path = Path(os.getenv("GOOGLE_CREDENTIALS_FILE", str(SA_FILE)))
        if not path.exists():
            path = ALT_SA_FILE
        if not path.exists():
            raise SystemExit(
                "🔴 Không thấy thông tin Service Account.\n"
                "   Đặt biến GOOGLE_CREDENTIALS (nội dung JSON) hoặc "
                "đặt file fb_sheet_sa.json cạnh mã nguồn."
            )
        creds = service_account.Credentials.from_service_account_file(
            str(path), scopes=SCOPES)
    return build("sheets", "v4", credentials=creds, cache_discovery=False)


def sheet_ids(svc, sid):
    meta = svc.spreadsheets().get(
        spreadsheetId=sid, fields="sheets.properties").execute()
    return {
        s["properties"]["title"]: s["properties"]["sheetId"]
        for s in meta.get("sheets", [])
    }


def _hex(code):
    c = str(code).lstrip("#")
    return {
        "red": int(c[0:2], 16) / 255,
        "green": int(c[2:4], 16) / 255,
        "blue": int(c[4:6], 16) / 255,
    }


def _col_letter(n):
    """Số cột 1-based -> chữ cột: 1 -> A, 21 -> U."""
    out = ""
    while n > 0:
        n, du = divmod(n - 1, 26)
        out = chr(65 + du) + out
    return out


def _headers_tab(tab):
    if tab == TAB_CHUYEN:
        return CHUYEN_HEADERS, WIDTHS_CHUYEN
    return NHATKY_HEADERS, WIDTHS_NHATKY


def _co_tieu_de(svc, sid, tab):
    vals = svc.spreadsheets().values().get(
        spreadsheetId=sid, range=f"'{tab}'!A1:A1").execute().get("values", [])
    return bool(vals and vals[0] and str(vals[0][0]).strip())


def _write_headers(svc, sid, tab):
    headers, _ = _headers_tab(tab)
    svc.spreadsheets().values().update(
        spreadsheetId=sid, range=f"'{tab}'!A1",
        valueInputOption="RAW", body={"values": [headers]}).execute()


def _format_tab(svc, sid, tab):
    headers, widths = _headers_tab(tab)
    ids = sheet_ids(svc, sid)
    sheet_id = ids[tab]
    ncols = len(headers)

    reqs = [{"repeatCell": {
        "range": {"sheetId": sheet_id, "startRowIndex": 0,
                  "endRowIndex": 1, "startColumnIndex": 0,
                  "endColumnIndex": ncols},
        "cell": {"userEnteredFormat": {
            "textFormat": {
                "bold": True,
                "foregroundColor": {"red": 1, "green": 1, "blue": 1},
            },
            "backgroundColor": _hex("0D47A1"),
            "horizontalAlignment": "CENTER",
            "wrapStrategy": "WRAP",
        }},
        "fields": ("userEnteredFormat(textFormat,backgroundColor,"
                   "horizontalAlignment,wrapStrategy)")}}]

    reqs.append({"repeatCell": {
        "range": {"sheetId": sheet_id, "startRowIndex": 1,
                  "endRowIndex": 1000, "startColumnIndex": 0,
                  "endColumnIndex": ncols},
        "cell": {"userEnteredFormat": {
            "wrapStrategy": "WRAP", "verticalAlignment": "TOP"}},
        "fields": "userEnteredFormat(wrapStrategy,verticalAlignment)"}})

    for i, w in enumerate(widths):
        reqs.append({"updateDimensionProperties": {
            "range": {"sheetId": sheet_id, "dimension": "COLUMNS",
                      "startIndex": i, "endIndex": i + 1},
            "properties": {"pixelSize": w},
            "fields": "pixelSize"}})

    reqs.append({"updateSheetProperties": {
        "properties": {"sheetId": sheet_id,
                       "gridProperties": {"frozenRowCount": 1}},
        "fields": "gridProperties.frozenRowCount"}})

    reqs.append({"setBasicFilter": {"filter": {"range": {
        "sheetId": sheet_id, "startRowIndex": 0, "endRowIndex": 1000,
        "startColumnIndex": 0, "endColumnIndex": ncols}}}})

    if tab == TAB_CHUYEN:
        ci = CHUYEN_HEADERS.index("Tiến trình")
        ds = THU_TU + ["SU_CO"]
        reqs.append({"setDataValidation": {
            "range": {"sheetId": sheet_id, "startRowIndex": 1,
                      "endRowIndex": 1000, "startColumnIndex": ci,
                      "endColumnIndex": ci + 1},
            "rule": {
                "condition": {
                    "type": "ONE_OF_LIST",
                    "values": [{"userEnteredValue": x} for x in ds],
                },
                "showCustomUi": True, "strict": False,
            }}})
        for code in ds:
            t = TRANG_THAI[code]
            reqs.append({"addConditionalFormatRule": {
                "rule": {
                    "ranges": [{
                        "sheetId": sheet_id, "startRowIndex": 1,
                        "endRowIndex": 1000, "startColumnIndex": ci,
                        "endColumnIndex": ci + 1,
                    }],
                    "booleanRule": {
                        "condition": {
                            "type": "TEXT_EQ",
                            "values": [{"userEnteredValue": code}],
                        },
                        "format": {
                            "backgroundColor": _hex(t["mau"]),
                        },
                    },
                },
                "index": 0,
            }})

    svc.spreadsheets().batchUpdate(
        spreadsheetId=sid, body={"requests": reqs}).execute()


def ensure_tabs(svc, sid):
    """Tạo 2 tab nếu chưa có, ghi tiêu đề và định dạng."""
    ids = sheet_ids(svc, sid)
    for tab in (TAB_CHUYEN, TAB_NHAT_KY):
        if tab not in ids:
            svc.spreadsheets().batchUpdate(
                spreadsheetId=sid,
                body={"requests": [{"addSheet": {
                    "properties": {"title": tab}}}]}).execute()
            ids = sheet_ids(svc, sid)
            _write_headers(svc, sid, tab)
            _format_tab(svc, sid, tab)
        elif not _co_tieu_de(svc, sid, tab):
            _write_headers(svc, sid, tab)
            _format_tab(svc, sid, tab)
    return ids


def _row_dict(headers, values):
    vals = list(values) + [""] * max(0, len(headers) - len(values))
    return {h: str(vals[i]) if i < len(vals) else ""
            for i, h in enumerate(headers)}


def _doc_tab(svc, sid, tab, headers_goc, so_cot):
    end_col = _col_letter(so_cot)
    vals = svc.spreadsheets().values().get(
        spreadsheetId=sid,
        range=f"'{tab}'!A1:{end_col}20000").execute().get("values", [])
    if not vals:
        return list(headers_goc), []
    headers = [str(x).strip() for x in vals[0]]
    while headers and not headers[-1]:
        headers.pop()
    if not headers:
        headers = list(headers_goc)
    rows = []
    for i, v in enumerate(vals[1:], start=2):
        if not any(str(x).strip() for x in v):
            continue
        d = {"_dong": i}
        d.update(_row_dict(headers, v))
        rows.append(d)
    return headers, rows


def doc_chuyen(svc, sid):
    return _doc_tab(svc, sid, TAB_CHUYEN, CHUYEN_HEADERS,
                    len(CHUYEN_HEADERS))


def doc_nhat_ky(svc, sid):
    return _doc_tab(svc, sid, TAB_NHAT_KY, NHATKY_HEADERS,
                    len(NHATKY_HEADERS))


def _append(svc, sid, tab, headers, data):
    row = [str(data.get(h, "") or "") for h in headers]
    svc.spreadsheets().values().append(
        spreadsheetId=sid, range=f"'{tab}'!A1",
        valueInputOption="RAW", insertDataOption="INSERT_ROWS",
        body={"values": [row]}).execute()


def tao_chuyen(svc, sid, data):
    """Thêm một chuyến mới, trả lại dict đầy đủ theo tiêu đề chuẩn."""
    _append(svc, sid, TAB_CHUYEN, CHUYEN_HEADERS, data)
    return {h: str(data.get(h, "") or "") for h in CHUYEN_HEADERS}


def tim_chuyen(svc, sid, ma_chuyen):
    _, rows = doc_chuyen(svc, sid)
    for r in rows:
        if str(r.get("Mã chuyến", "")).strip() == str(ma_chuyen).strip():
            return r
    return None


def cap_nhat_chuyen(svc, sid, ma_chuyen, thay_doi):
    """Cập nhật các cột của một chuyến, trả lại dict chuyến sau cập nhật."""
    headers, rows = doc_chuyen(svc, sid)
    dong = None
    for r in rows:
        if str(r.get("Mã chuyến", "")).strip() == str(ma_chuyen).strip():
            dong = r
            break
    if dong is None:
        raise KeyError(f"Không tìm thấy chuyến {ma_chuyen}")
    moi = {h: str(dong.get(h, "") or "") for h in headers}
    for k, v in thay_doi.items():
        if k in moi:
            moi[k] = str(v if v is not None else "")
    end_col = _col_letter(len(headers))
    so_dong = dong["_dong"]
    svc.spreadsheets().values().update(
        spreadsheetId=sid,
        range=f"'{TAB_CHUYEN}'!A{so_dong}:{end_col}{so_dong}",
        valueInputOption="RAW",
        body={"values": [[moi.get(h, "") for h in headers]]}).execute()
    moi["_dong"] = so_dong
    return moi


def them_nhat_ky(svc, sid, data):
    _append(svc, sid, TAB_NHAT_KY, NHATKY_HEADERS, data)
