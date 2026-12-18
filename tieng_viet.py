"""
================================================================
  KIỂM TRA TIẾNG VIỆT CÓ DẤU
================================================================

Mục đích: phát hiện chữ Việt bị viết KHÔNG DẤU (vd "Kiem tra SDT")
để chặn trước khi ghi lên Google Sheet hoặc trả lời người dùng.

CÁCH DÙNG:
    from tieng_viet import find_unaccented, assert_co_dau
    find_unaccented("Kiem tra SDT bao cao")   # -> ['Kiem', 'tra', 'bao', 'cao']
    assert_co_dau("Kiểm tra SĐT báo cáo")     # không lỗi
    assert_co_dau("Kiem tra SDT")             # raise TiengVietError

NGUYÊN TẮC:
    - Chỉ báo các từ mà bản KHÔNG DẤU không phải là từ tiếng Việt hợp lệ
      (vd "kiem", "khong", "duoc", "cua"…) hoặc các cụm từ chắc chắn
      (vd "kiem tra", "bao cao", "so dien thoai").
    - Bỏ qua viết tắt in hoa (API, SDT, HR…) và chuỗi tiếng Anh.
    - Không tự sửa dấu (tự sửa dễ sai nghĩa); chỉ báo để người viết sửa.
"""

import re
import unicodedata

__all__ = ["TiengVietError", "assert_co_dau", "co_dau",
           "find_unaccented", "kiem_tra_cells"]

# Các ký tự/cụm có dấu đặc trưng của tiếng Việt.
_DAC_BIET = set("ăâđêôơưĂÂĐÊÔƠƯ"
                "àáảãạằắẳẵặầấẩẫậèéẻẽẹềếểễệìíỉĩị"
                "òóỏõọồốổỗộờớởỡợùúủũụừứửữựỳýỷỹỵ"
                "ÀÁẢÃẠẰẮẲẴẶẦẤẨẪẬÈÉẺẼẸỀẾỂỄỆÌÍỈĨỊ"
                "ÒÓỎÕỌỒỐỔỖỘỜỚỞỠỢÙÚỦŨỤỪỨỬỮỰỲÝỶỸỴ")

# Từ mà bản KHÔNG DẤU gần như chắc chắn là tiếng Việt bị mất dấu.
# (Bản không dấu không phải là một từ tiếng Việt hợp lệ, không phải từ Anh phổ biến.)
_WORD_RE = re.compile(r"[^\W\d_]+", re.UNICODE)

TU_KHONG_DAU_RO_RANG = {
    "kiem", "khong", "duoc", "cua", "nhiem", "chuan", "quoc", "dieu",
    "chieu", "xuat", "loai", "luu", "vao", "uu", "goc", "truc", "nguoc",
    "lap", "hop", "nhat", "sach", "thong", "khach", "soat",
    "phien", "nghiem", "goi", "dep", "hoan", "trien", "tong",
    "hoach", "sac", "dien", "thiet", "hieu", "khao", "ket", "thoai",
    "dac", "diem", "luong", "phut", "giay", "muc", "nguoi", "tieng",
    "tat", "nhieu", "bac", "tho",
}

# Cụm từ: chỉ báo khi TẤT CẢ các từ trong cụm đều đang không dấu.
# Dùng cho các từ đơn lẻ có thể trùng nghĩa/từ Anh (bao, cao, tra, so…).
CUM_TU_KHONG_DAU = [
    "kiem tra", "bao cao", "so dien thoai", "chuan hoa", "quoc te",
    "dieu chieu", "doc tat ca", "nguyen cong", "ky hieu", "thiet bi",
    "so luong", "thoi gian", "dinh muc", "dac diem", "bac tho",
    "link tham khao", "doi chieu", "ket qua", "nhiem vu", "cong viec",
    "tien do", "trang thai", "ghi chu", "cap nhat", "bo phan",
    "mau sac", "nhan dien", "ke hoach", "hang ngay", "hang tuan",
    "hang thang", "tong quan", "du lieu", "khach hang", "thong tin",
    "dien thoai", "hang tuan", "hang thang", "hang ngay",
    "tieng viet", "bo phan", "phan tich", "so sanh", "sap xep",
]

_CUM_TOKENS = [tuple(c.split()) for c in CUM_TU_KHONG_DAU]


class TiengVietError(ValueError):
    """Lỗi khi văn bản tiếng Việt bị viết thiếu dấu."""


def _bo_dau(s):
    s = s.replace("đ", "d").replace("Đ", "D")
    return "".join(c for c in unicodedata.normalize("NFD", s)
                   if unicodedata.category(c) != "Mn")


def co_dau(s):
    """True nếu chuỗi có ít nhất một ký tự tiếng Việt có dấu."""
    return any(c in _DAC_BIET for c in str(s))


def _tokens(s):
    """Danh sách (từ gốc, không dấu, viết hoa toàn bộ, trong_định_danh).

    trong_định_danh = từ nằm trong tên kiểu snake_case (có dấu _ hai bên)
    như Bao_Cao_Quan_Ly hoặc tên file .py — bỏ qua để không báo nhầm.
    """
    s = str(s)
    out = []
    for m in _WORD_RE.finditer(s):
        t = m.group(0)
        truoc = s[m.start() - 1] if m.start() > 0 else ""
        sau = s[m.end()] if m.end() < len(s) else ""
        dinh_danh = "_" in (truoc, sau)
        out.append((t, _bo_dau(t).lower(), t.isupper(), dinh_danh))
    return out


def find_unaccented(text):
    """Trả về danh sách từ/cụm đang thiếu dấu (rỗng nếu đã đúng)."""
    s = str(text or "")
    if not s.strip():
        return []

    toks = _tokens(s)
    if not toks:
        return []

    ket_qua = []

    # 1) Từ đơn rõ ràng mất dấu
    for goc, khong_dau, in_hoa, dinh_danh in toks:
        if in_hoa or dinh_danh or co_dau(goc):
            continue
        if khong_dau in TU_KHONG_DAU_RO_RANG:
            ket_qua.append(goc)

    # 2) Cụm từ mất dấu (mọi từ trong cụm đều không dấu)
    for cum in _CUM_TOKENS:
        n = len(cum)
        for i in range(len(toks) - n + 1):
            cua_so = toks[i:i + n]
            if all((not co_dau(g)) and (not up) and (not dd) and kd == c
                   for (g, kd, up, dd), c in zip(cua_so, cum)):
                ket_qua.append(" ".join(g for g, _, _, _ in cua_so))

    # Bỏ trùng, giữ thứ tự
    return list(dict.fromkeys(ket_qua))


def assert_co_dau(text, nhan="văn bản"):
    """Raise TiengVietError nếu văn bản tiếng Việt bị thiếu dấu."""
    loi = find_unaccented(text)
    if loi:
        raise TiengVietError(
            f"❌ {nhan} đang viết KHÔNG DẤU: «{text}»\n"
            f"   Từ thiếu dấu: {', '.join(loi)}\n"
            f"   Quy tắc bắt buộc: tiếng Việt phải có dấu đầy đủ "
            f"(vd “Kiểm tra SĐT báo cáo”).")
    return True


def kiem_tra_cells(cells, ten_tab="(không rõ)"):
    """Kiểm tra danh sách ô.

    cells: iterable các dict {"row": int, "col": str, "value": str}
    Trả về danh sách lỗi: (ten_tab, row, col, value, tu_thieu_dau)
    """
    loi_list = []
    for c in cells:
        v = c.get("value", "")
        sai = find_unaccented(v)
        if sai:
            loi_list.append((ten_tab, c.get("row"), c.get("col", ""),
                             str(v), sai))
    return loi_list
