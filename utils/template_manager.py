# -*- coding: utf-8 -*-
"""
Shared Central BOQ Master Store Manager (`utils/template_manager.py`)
=====================================================================
Provides a centralized, project-independent BOQ Master Template database
persisted at `data/boq_templates_master.json` and shared live across
Module 1 (The Great Structure Design) and Module 15 (Masonry, Plastering
& Work-Order Generation), as well as Module 16 (Integrated BOQ).

Key guarantees:
  - Thread-safe atomic UTF-8 JSON load/save synced with `st.session_state["master_templates"]`.
  - Strict Data Sanitization: ONLY (`code`, `category`, `description`, `unit`, `unit_price`)
    are persisted in master templates — zero project quantities, dimensions, contractor names,
    or calculated totals.
  - One-Time Auto-Seeding from Module 16 inside `Control Room Finishing`
    ("المقايسة الهندسية الموحدة (Integrated BOQ) - مباني Control Room") with `is_default: true`.
  - Manual fallback file uploader (`.json` / `.xlsx`) for external project archives.
  - Project Isolation: applying a template copies descriptions & unit prices into the active
    project's isolated `project_boq` state without mutating `data/boq_templates_master.json`.
"""

from __future__ import annotations

import copy
from datetime import datetime
import html as _html
import io
import json
import math
import os
import re
import tempfile
import threading
import time
import uuid
from typing import Any, Callable, Dict, List, Optional, Tuple

import pandas as pd

try:
    import streamlit as st
except Exception:  # pragma: no cover
    st = None  # type: ignore


# ═══════════════════════════════════════════════════════════════════════════════
#  1. PATHS, CONSTANTS & CORE MAPPINGS
# ═══════════════════════════════════════════════════════════════════════════════

PROJECT_ROOT: str = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR: str = os.path.join(PROJECT_ROOT, "data")
MASTER_TEMPLATES_PATH: str = os.path.join(DATA_DIR, "boq_templates_master.json")

CORE_TEMPLATE_ID: str = "TPL_CORE_INTEGRATED_BOQ"
CORE_TEMPLATE_NAME: str = "القالب الأساسي الموحد - أعمال إنشائية وتشطيبات (Integrated BOQ)"
CORE_TEMPLATE_SOURCE: str = "Control Room Finishing - Module 16"

CREATE_NEW_OPTION: str = "➕ إنشاء قالب جديد (إضافة يدوية)"

ITEM_TYPE_CORE_STR: str = "أساسي إنشاءات"
ITEM_TYPE_CORE_FIN: str = "أساسي تشطيبات"
ITEM_TYPE_ADD_STR: str = "إضافي إنشاءات"
ITEM_TYPE_ADD_FIN: str = "إضافي تشطيبات"

# Backward-compatible default aliases
ITEM_TYPE_CORE: str = ITEM_TYPE_CORE_STR
ITEM_TYPE_ADDITIONAL: str = ITEM_TYPE_ADD_STR

VALID_ITEM_TYPES: Tuple[str, ...] = (
    ITEM_TYPE_CORE_STR,
    ITEM_TYPE_CORE_FIN,
    ITEM_TYPE_ADD_STR,
    ITEM_TYPE_ADD_FIN,
)

ITEM_FIELDS: Tuple[str, ...] = ("code", "item_type", "category", "description", "unit", "unit_price")

EXCEL_IMPORT_REQUIRED_COLS: Tuple[str, ...] = (
    "كود البند",
    "نوع البند",
    "التصنيف الرئيسي",
    "توصيف البند الهندسي",
    "وحدة القياس",
    "سعر الوحدة (ج.م)",
)

SCOPE_LABELS: Dict[str, str] = {
    "all": "الكل (جميع البنود)",
    ITEM_TYPE_CORE_STR: "أساسي إنشاءات",
    ITEM_TYPE_CORE_FIN: "أساسي تشطيبات",
    ITEM_TYPE_ADD_STR: "إضافي إنشاءات",
    ITEM_TYPE_ADD_FIN: "إضافي تشطيبات",
}

STANDARD_UNITS: Tuple[str, ...] = ("m²", "m³", "Lot", "L.M", "No.")

COMMON_UNITS: List[str] = list(STANDARD_UNITS)

COMMON_CATEGORIES: List[str] = [
    "أعمال ترابية وحفر وردم",
    "خرسانات عادية",
    "خرسانات مسلحة",
    "حديد تسليح",
    "مباني وأساسات",
    "عزل رطوبة وأساسات",
    "مباني",
    "بياض ومحارة",
    "دهانات",
    "تشطيبات أرضيات وحوائط",
    "أعمال موقع عام وأرصفة",
    "عزل وأعمال أسطح",
    "نجارة وألوميتال",
    "تشطيبات",
    "إنشائي",
    "مباني وتشطيبات",
    "أعمال كهرباء وميكانيكا",
]

# Deterministic 1-to-1 mapping for Module 1 core structural items (STR-01 .. STR-10)
MOD1_CORE_CODE_MAP: Dict[str, Dict[str, str]] = {
    "STR-01": {"item_key": "item_excavation", "rate_key": "cw_rate_excavation"},
    "STR-02": {"item_key": "item_5", "rate_key": "cw_rate_backfill"},
    "STR-03": {"item_key": "item_4", "rate_key": "cw_rate_pc"},
    "STR-04": {"item_key": "item_pc_ground_slab", "rate_key": "cw_rate_pc_ground_slab"},
    "STR-05": {"item_key": "item_rc_ground_slab", "rate_key": "cw_rate_rc_ground_slab"},
    "STR-06": {"item_key": "item_3", "rate_key": "cw_rate_ftgs_gb"},
    "STR-07": {"item_key": "item_1", "rate_key": "cw_rate_slabs_beams"},
    "STR-08": {"item_key": "item_2", "rate_key": "cw_rate_cols"},
    "STR-09": {"item_key": "item_6", "rate_key": "cw_rate_bricks"},
    "STR-10": {"item_key": "item_9", "rate_key": "cw_rate_damp_proof"},
}

# Deterministic 1-to-1 mapping for Module 15 core finishing items (FIN-01 .. FIN-22)
MOD15_CORE_CODE_MAP: Dict[str, Dict[str, str]] = {
    "FIN-01": {"item_key": "item_1", "rate_key": "m15_rate_brick_12"},
    "FIN-02": {"item_key": "item_2", "rate_key": "m15_rate_brick_25"},
    "FIN-03": {"item_key": "item_3", "rate_key": "m15_rate_ceiling_plaster"},
    "FIN-04": {"item_key": "item_4", "rate_key": "m15_rate_ceiling_paint"},
    "FIN-05": {"item_key": "item_5", "rate_key": "m15_rate_wall_plaster"},
    "FIN-06": {"item_key": "item_6", "rate_key": "m15_rate_wall_paint"},
    "FIN-07": {"item_key": "item_7", "rate_key": "m15_rate_facade_plaster"},
    "FIN-08": {"item_key": "item_8", "rate_key": "m15_rate_facade_paint"},
    "FIN-09": {"item_key": "item_9", "rate_key": "m15_rate_floor_ceramic"},
    "FIN-10": {"item_key": "item_10", "rate_key": "m15_rate_bath_floor_ceramic"},
    "FIN-11": {"item_key": "item_11", "rate_key": "m15_rate_kitchen_floor_ceramic"},
    "FIN-12": {"item_key": "item_12", "rate_key": "m15_rate_bath_wall_ceramic"},
    "FIN-13": {"item_key": "item_13", "rate_key": "m15_rate_kitchen_wall_ceramic"},
    "FIN-14": {"item_key": "item_14", "rate_key": "m15_rate_interlock"},
    "FIN-15": {"item_key": "item_15", "rate_key": "m15_rate_curbs"},
    "FIN-16": {"item_key": "item_16", "rate_key": "m15_rate_waterproof"},
    "FIN-17": {"item_key": "item_17", "rate_key": "m15_rate_thermal"},
    "FIN-18": {"item_key": "item_18", "rate_key": "m15_rate_slope_concrete"},
    "FIN-19": {"item_key": "item_19", "rate_key": "m15_rate_roof_tiles"},
    "FIN-20": {"item_key": "item_20", "rate_key": "m15_rate_alum_windows"},
    "FIN-21": {"item_key": "item_21", "rate_key": "m15_rate_bath_doors"},
    "FIN-22": {"item_key": "item_22", "rate_key": "m15_rate_room_doors"},
}

_MASTER_FILE_LOCK = threading.RLock()


# ═══════════════════════════════════════════════════════════════════════════════
#  2. DATA SANITIZATION & CLASSIFICATION HELPERS
# ═══════════════════════════════════════════════════════════════════════════════

def _safe_float(val: Any, default: float = 0.0) -> float:
    if val is None or val == "" or val == "—":
        return default
    if isinstance(val, (int, float)):
        if math.isnan(val) or math.isinf(val):
            return default
        return round(max(0.0, float(val)), 2)
    try:
        cleaned = str(val).replace(",", "").strip()
        if not cleaned or cleaned == "—":
            return default
        num = float(cleaned)
        if math.isnan(num) or math.isinf(num):
            return default
        return round(max(0.0, num), 2)
    except Exception:
        return default


def _normalize_match_key(text: Any) -> str:
    """Normalize names for case/punctuation-insensitive matching (e.g., Control Room Finishing)."""
    s = str(text or "").strip().lower()
    s = re.sub(r"[\s_\-–—/\\]+", " ", s)
    return s.strip()


def _is_control_room_finishing_name(name: Any) -> bool:
    norm = _normalize_match_key(name)
    return "control room" in norm and "finishing" in norm


def _clean_item_title(raw_name: Any) -> str:
    s = str(raw_name or "").strip()
    return re.sub(r"^\d+\s*[-–.]\s*", "", s).strip()


def _classify_engineering_category(
    item_title: str,
    description: str,
    section_hint: str = "",
) -> str:
    """Infer a concise Arabic engineering BOQ category prioritizing the item title over secondary prose."""
    def _match(text: str) -> Optional[str]:
        t = text.lower()
        if not t.strip():
            return None
        # Highest-specificity engineering trades first
        if any(k in t for k in ("شبابيك", "أبواب", "ابواب", "الوميتال", "aluminum", "wood door", "sliding windows")):
            return "نجارة وألوميتال"
        if any(k in t for k in ("انترلوك", "بردورة", "بردورات", "interlock", "concrete curb")):
            return "أعمال موقع عام وأرصفة"
        if any(k in t for k in ("عزل الرطوبة", "عزل رطوبة", "igasol", "buried concrete", "bituminous emulsion")):
            return "عزل رطوبة وأساسات"
        if any(k in t for k in ("عزل مائي", "العزل المائي", "انسومات", "عازل حراري", "خرسانة ميول", "بلاط اسطح", "بلاط أسطح", "insumat", "polystyrene", "mosaic tiles")):
            return "عزل وأعمال أسطح"
        if any(k in t for k in ("طوب اسمنتي", "الطوب الاسمنتي", "قصة الرديم", "قصة الردم", "cement solid blocks")):
            return "مباني وأساسات"
        if any(k in t for k in ("خرسانة مسلحة", "خرسانه مسلحة", "خرسانة مسحة", "reinforced concrete")):
            return "خرسانات مسلحة"
        if any(k in t for k in ("خرسانة عادية", "plain concrete")):
            return "خرسانات عادية"
        if any(k in t for k in ("حفر", "ردم", "excavation", "laying of fill")):
            return "أعمال ترابية وحفر وردم"
        if any(k in t for k in ("حديد تسليح", "rebar", "steel reinforcement")):
            return "حديد تسليح"
        if any(k in t for k in ("طوب أحمر", "طوب احمر", "red clay", "مباني")):
            return "مباني"
        if any(k in t for k in ("محارة", "بياض", "rendered coatings", "plaster")):
            return "بياض ومحارة"
        if any(k in t for k in ("سيراميك", "ceramic", "بورسلين", "رخام", "جرانيت")):
            return "تشطيبات أرضيات وحوائط"
        if any(k in t for k in ("دهان", "دهانات", "acrylic plastic paint", "grivyato", "jotun")):
            return "دهانات"
        return None

    res = _match(item_title)
    if res:
        return res
    res = _match(description)
    if res:
        return res
    if section_hint == "structural":
        return "خرسانات"
    if section_hint == "finishing":
        return "تشطيبات"
    return "تشطيبات"


def normalize_standard_unit(raw_unit: Any, allow_empty: bool = False) -> str:
    """
    Map legacy/Arabic/variant unit strings onto the standardized units list:
    ['m²', 'm³', 'Lot', 'L.M', 'No.'].
    """
    s = str(raw_unit or "").strip()
    if not s or s.lower() == "nan":
        return "" if allow_empty else "m²"
    if s in STANDARD_UNITS:
        return s

    low = s.lower()
    if any(k in low for k in ("m³", "m3", "م³", "م3", "متر مكعب", "مكعب", "cum", "cbm")):
        return "m³"
    if any(k in low for k in ("m²", "m2", "م²", "م2", "متر مسطح", "متر مربع", "مسطح", "مربع", "sqm")):
        return "m²"
    if any(k in low for k in ("l.m", "lm", "م.ط", "م طولي", "متر طولي", "طولي", "(m)")):
        return "L.M"
    if low in ("m", "م"):
        return "L.M"
    if any(k in low for k in ("lot", "مقطوعية", "مقطوعيه", "مقطوع", "l.s", "ls", "lump")):
        return "Lot"
    if any(k in low for k in ("no.", "no", "num", "عدد", "رقم", "قطعة", "قطعه", "طوبة", "طوبه", "brick", "pcs", "pc", "unit", "each")):
        return "No."

    return "" if allow_empty else "No."


_AR_DIACRITICS_RE = re.compile(r"[\u064B-\u065F\u0670\u0640]")
_CODE_SEQ_RE = re.compile(r"^([A-Za-z\u0600-\u06FF\-_]*?)(\d+)$")


def normalize_ar_text(text: Any) -> str:
    """
    Normalize Arabic & whitespace variants for resilient header and category matching:
      - Strips leading/trailing whitespace & collapses internal whitespace
      - Removes diacritics/tashkeel and tatweel
      - Alef variants (أ/إ/آ/ٱ) -> ا
      - Alef Maqsura (ى) -> ي
      - Ta Marbuta (ة) -> ه
      - Lowercases Latin characters
    """
    s = str(text or "")
    s = s.replace("\u00a0", " ").replace("\u200b", "").replace("\u200c", "").replace("\u200d", "").replace("\u200e", "").replace("\u200f", "")
    s = _AR_DIACRITICS_RE.sub("", s)
    s = s.replace("أ", "ا").replace("إ", "ا").replace("آ", "ا").replace("ٱ", "ا")
    s = s.replace("ى", "ي")
    s = s.replace("ة", "ه")
    s = re.sub(r"\s+", " ", s).strip().lower()
    return s


_NORMALIZED_ITEM_TYPE_MAP: Dict[str, str] = {
    normalize_ar_text(t): t for t in VALID_ITEM_TYPES
}


def assign_sequential_codes(
    existing_rows: List[Dict[str, Any]],
    imported_rows: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """
    Assign unique sequential item codes (`كود البند`) to imported rows continuing
    directly after the highest existing code in the Master BOQ table:
      - Detects prefix + numeric suffix (e.g., `C-33` -> prefix `C-`, next `C-34`;
        `B009` -> prefix `B`, pad width 3, next `B010`; `33` -> prefix ``, next `34`).
      - Defaults to prefix `C-` and start `1` (`C-1`) if no numbered codes exist yet.
      - Any imported row with a blank code OR a code colliding with an existing/earlier code
        automatically receives the next available sequential code.
    """
    used_codes: set = set()
    max_num: int = 0
    detected_prefix: Optional[str] = None
    pad_width: int = 0
    has_leading_zero: bool = False

    for r in (existing_rows or []):
        if not isinstance(r, dict):
            continue
        c = str(r.get("code") or "").strip()
        if not c:
            continue
        used_codes.add(c.lower())
        m = _CODE_SEQ_RE.match(c)
        if m:
            pfx, num_str = m.group(1), m.group(2)
            num_val = int(num_str)
            if len(num_str) > 1 and num_str.startswith("0"):
                has_leading_zero = True
                pad_width = max(pad_width, len(num_str))
            if detected_prefix is None or num_val >= max_num:
                max_num = num_val
                detected_prefix = pfx

    if detected_prefix is None:
        detected_prefix = "C-"
        max_num = 0

    def _next_code() -> str:
        nonlocal max_num
        while True:
            max_num += 1
            num_fmt = f"{max_num:0{pad_width}d}" if (has_leading_zero and pad_width > 0) else str(max_num)
            cand = f"{detected_prefix}{num_fmt}"
            if cand.lower() not in used_codes:
                used_codes.add(cand.lower())
                return cand

    result: List[Dict[str, Any]] = []
    for raw_r in (imported_rows or []):
        if not isinstance(raw_r, dict):
            continue
        r_copy = dict(raw_r)
        raw_c = str(r_copy.get("code") or "").strip()
        if not raw_c or raw_c.lower() in used_codes:
            r_copy["code"] = _next_code()
        else:
            used_codes.add(raw_c.lower())
            r_copy["code"] = raw_c
            m = _CODE_SEQ_RE.match(raw_c)
            if m and m.group(1) == detected_prefix:
                num_str = m.group(2)
                if len(num_str) > 1 and num_str.startswith("0"):
                    has_leading_zero = True
                    pad_width = max(pad_width, len(num_str))
                max_num = max(max_num, int(num_str))
        result.append(r_copy)
    return result


def validate_master_template_rows(rows: List[Dict[str, Any]]) -> List[str]:
    """
    Validate all 6 mandatory fields for every row before saving to Master BOQ Store:
      - code: non-empty trimmed string
      - item_type: must belong to VALID_ITEM_TYPES (4 approved engineering options)
      - category: non-empty trimmed string
      - description: non-empty trimmed string
      - unit: non-empty and must belong to STANDARD_UNITS
      - unit_price: valid numeric value strictly > 0
    Returns a list of Arabic error strings (empty list means all rows are valid).
    """
    errors: List[str] = []
    for idx, raw_r in enumerate(rows, start=1):
        if not isinstance(raw_r, dict):
            continue
        missing: List[str] = []
        code_val = str(raw_r.get("code") or "").strip()
        if not code_val or code_val.lower() == "nan":
            missing.append("كود البند")

        type_norm = _NORMALIZED_ITEM_TYPE_MAP.get(normalize_ar_text(raw_r.get("item_type")), "")
        if type_norm not in VALID_ITEM_TYPES:
            missing.append("نوع البند")

        cat_val = str(raw_r.get("category") or "").strip()
        if not cat_val or cat_val.lower() == "nan":
            missing.append("التصنيف الرئيسي")

        desc_val = str(raw_r.get("description") or "").strip()
        if not desc_val or desc_val.lower() == "nan":
            missing.append("توصيف البند الهندسي")

        unit_raw = str(raw_r.get("unit") or "").strip()
        unit_norm = normalize_standard_unit(unit_raw, allow_empty=True)
        if not unit_norm or unit_norm not in STANDARD_UNITS:
            missing.append("وحدة القياس")

        price_val = _safe_float(raw_r.get("unit_price"), -1.0)
        if price_val <= 0.0:
            missing.append("سعر الوحدة (> 0)")

        if missing:
            row_tag = f"الصف رقم {idx}" + (f" (كود {code_val})" if code_val else "")
            errors.append(f"{row_tag}: ينقصه ({'، '.join(missing)})")
    return errors


def parse_master_boq_excel_upload(
    file_bytes: bytes,
    filename: str = "uploaded.xlsx",
    existing_rows: Optional[List[Dict[str, Any]]] = None,
) -> Tuple[bool, List[Dict[str, Any]], str]:
    """
    Strictly validate and parse an uploaded Excel file (.xlsx / .xls) for Master BOQ Store import.

    Rules:
      1. Read the first sheet (`sheet_name=0`) and match all 6 required headers using `normalize_ar_text()`.
         If any required header is missing even after normalization, block import and list missing column(s).
      2. Constrained `نوع البند` validation using `normalize_ar_text()`:
         - Keep canonical value if it matches one of the 4 `VALID_ITEM_TYPES`.
         - Otherwise leave `item_type = ""` so the user must select from the dropdown before saving.
      3. Normalize `وحدة القياس` using `normalize_standard_unit(..., allow_empty=True)` (blank if unrecognized).
      4. Assign automatic sequential item codes (`assign_sequential_codes`) continuing after existing rows.
    """
    try:
        df = pd.read_excel(io.BytesIO(file_bytes), sheet_name=0, dtype=object)
    except ImportError:
        return (
            False,
            [],
            "❌ تعذّر قراءة ملف .xls القديم لعدم توفر مكتبة xlrd؛ يرجى حفظ الملف بصيغة .xlsx (Excel Workbook) وإعادة الرفع.",
        )
    except Exception as exc:
        return (
            False,
            [],
            f"❌ تعذّر قراءة ملف الإكسيل ({filename}): {exc}",
        )

    norm_col_map: Dict[str, Any] = {}
    for orig_col in df.columns:
        nk = normalize_ar_text(orig_col)
        if nk and nk not in norm_col_map:
            norm_col_map[nk] = orig_col

    resolved_cols: Dict[str, Any] = {}
    missing_cols: List[str] = []
    for req_col in EXCEL_IMPORT_REQUIRED_COLS:
        nk = normalize_ar_text(req_col)
        if nk in norm_col_map:
            resolved_cols[req_col] = norm_col_map[nk]
        else:
            missing_cols.append(req_col)

    if missing_cols:
        joined_missing = "، ".join(missing_cols)
        return (
            False,
            [],
            f"❌ تعذّر الرفع بسبب اختلاف في أسماء الأعمدة. الأعمدة التالية غير متواجدة أو غير مطابقة في ملف الإكسيل: {joined_missing}",
        )

    def _clean_cell_str(v: Any) -> str:
        if v is None:
            return ""
        try:
            if pd.isna(v):
                return ""
        except Exception:
            pass
        s = str(v).strip()
        return "" if s.lower() == "nan" else s

    imported_rows: List[Dict[str, Any]] = []
    for _, row in df.iterrows():
        code_val = _clean_cell_str(row.get(resolved_cols["كود البند"]))
        raw_type_val = _clean_cell_str(row.get(resolved_cols["نوع البند"]))
        cat_val = _clean_cell_str(row.get(resolved_cols["التصنيف الرئيسي"]))
        desc_val = _clean_cell_str(row.get(resolved_cols["توصيف البند الهندسي"]))
        raw_unit_val = _clean_cell_str(row.get(resolved_cols["وحدة القياس"]))
        raw_price_val = row.get(resolved_cols["سعر الوحدة (ج.م)"])
        price_num = _safe_float(None if (raw_price_val is None or _clean_cell_str(raw_price_val) == "") else raw_price_val, 0.0)

        # Skip completely empty rows
        if not any((code_val, raw_type_val, cat_val, desc_val, raw_unit_val)) and price_num == 0.0:
            continue

        # Constrained 4-option item_type check with Arabic normalization; blank "" if unrecognized
        valid_type = _NORMALIZED_ITEM_TYPE_MAP.get(normalize_ar_text(raw_type_val), "")
        # Standard unit normalization; blank "" if unrecognized
        norm_unit = normalize_standard_unit(raw_unit_val, allow_empty=True)

        imported_rows.append(
            {
                "code": code_val,
                "item_type": valid_type,
                "category": cat_val,
                "description": desc_val,
                "unit": norm_unit,
                "unit_price": price_num,
            }
        )

    if not imported_rows:
        return (
            False,
            [],
            "⚠️ ملف الإكسيل مطابق للأعمدة المطلوبة ولكنه لا يحتوي على أي صفوف بيانات صالحة للرفع.",
        )

    # Auto-assign sequential codes continuing after existing table rows (and resolve collisions)
    if existing_rows is not None:
        imported_rows = assign_sequential_codes(existing_rows, imported_rows)
    else:
        imported_rows = assign_sequential_codes([], imported_rows)

    return True, imported_rows, ""


def _infer_item_discipline(
    code: str = "",
    category: str = "",
    description: str = "",
    scope_hint: str = "",
) -> str:
    """Infer whether an item belongs to 'تشطيبات' (finishing) or 'إنشاءات' (structural)."""
    code_l = str(code or "").strip().lower()
    if code_l.startswith("fin"):
        return "تشطيبات"
    if code_l.startswith("str"):
        return "إنشاءات"

    text = f"{category} {description}".lower()
    # 1. Explicit high-specificity structural rules first (avoid false matches like 'بلاطة' vs 'بلاط' or 'bituminous emulsion paint')
    high_priority_structural_kw = (
        "igasol", "buried concrete", "bituminous emulsion", "عزل رطوبة", "بالبيتومين",
        "بلاطة مسلحة", "قصة رديم", "قصة الردم", "cement solid blocks", "طوب اسمنتي",
    )
    if any(k in text for k in high_priority_structural_kw):
        return "إنشاءات"

    # 2. Specific finishing keywords (including plain concrete under roof tiles / slope concrete)
    finishing_kw = (
        "under roof tiles", "roof tiles", "slope concrete", "خرسانة ميول",
        "بلاط ", "بلاط أسطح", "بلاط اسطح", "بلاط موزايكو", "سيراميك", "ceramic", "mosaic", "موزايكو", "بورسلين", "رخام", "جرانيت",
        "طوب أحمر", "طوب احمر", "red clay",
        "بياض", "محارة", "rendered", "plaster",
        "دهان", "دهانات", "acrylic plastic paint", "decor painting", "jotun", "grivyato",
        "انترلوك", "interlock", "بردور", "curb",
        "انسومات", "insumat", "عازل حراري", "polystyrene", "عزل مائي", "عزل وأعمال أسطح",
        "شبابيك", "أبواب", "ابواب", "windows", "wood door", "نجارة", "ألوميتال", "الوميتال",
        "تشطيب", "أعمال موقع عام",
    )
    if any(k in text for k in finishing_kw):
        return "تشطيبات"

    structural_kw = (
        "excavation", "حفر", "backfill", "ردم", "laying of fill",
        "قصة رديم", "قصة الردم", "cement solid blocks", "طوب اسمنتي",
        "igasol", "buried concrete", "عزل رطوبة",
        "قواعد", "سملات", "ميدات", "أسقف", "اسقف", "أعمدة", "اعمدة", "سلالم", "بلاطة مسلحة",
        "خرسانة مسلحة", "خرسانات مسلحة", "خرسانة عادية", "خرسانات عادية",
        "reinforced concrete", "plain concrete", "تكسير", "demolsh", "demolish",
        "حديد تسليح", "rebar", "إنشائ", "انشائ",
    )
    if any(k in text for k in structural_kw):
        return "إنشاءات"

    # Generic masonry ('مباني') without 'قصة رديم' / 'طوب اسمنتي' is finishing
    if "مباني" in text:
        return "تشطيبات"

    if scope_hint in ("finishing", ITEM_TYPE_CORE_FIN, ITEM_TYPE_ADD_FIN):
        return "تشطيبات"
    return "إنشاءات"


def normalize_item_type(
    raw_type: Any,
    *,
    code: str = "",
    category: str = "",
    description: str = "",
    default_item_type: str = ITEM_TYPE_ADD_STR,
    scope_hint: str = "",
) -> str:
    """
    Normalize `item_type` strictly into one of the 4 approved options:
      - 'أساسي إنشاءات'
      - 'أساسي تشطيبات'
      - 'إضافي إنشاءات'
      - 'إضافي تشطيبات'
    Automatically migrates legacy 2-option values ('أساسي' / 'إضافي').
    """
    s = re.sub(r"\s+", " ", str(raw_type or "").strip())
    if s in VALID_ITEM_TYPES:
        return s
    if s == "أساسي":
        disc = _infer_item_discipline(code, category, description, scope_hint=scope_hint)
        return ITEM_TYPE_CORE_FIN if disc == "تشطيبات" else ITEM_TYPE_CORE_STR
    if s == "إضافي":
        disc = _infer_item_discipline(code, category, description, scope_hint=scope_hint)
        return ITEM_TYPE_ADD_FIN if disc == "تشطيبات" else ITEM_TYPE_ADD_STR
    if default_item_type in VALID_ITEM_TYPES:
        return default_item_type
    return ITEM_TYPE_ADD_STR


def normalize_template_scope(raw_scope: Any) -> str:
    """Normalize legacy or current template scope onto SCOPE_LABELS keys."""
    s = str(raw_scope or "all").strip()
    if s in SCOPE_LABELS:
        return s
    low = s.lower()
    if low == "all":
        return "all"
    if low == "structural":
        return ITEM_TYPE_CORE_STR
    if low == "finishing":
        return ITEM_TYPE_CORE_FIN
    return "all"


def sanitize_template_item(
    raw_item: Dict[str, Any],
    default_code: str = "",
    default_category: str = "",
    default_item_type: str = ITEM_TYPE_ADD_STR,
    scope_hint: str = "",
) -> Optional[Dict[str, Any]]:
    """
    Data Sanitization Rule:
    Strictly extract ONLY (`code`, `item_type`, `category`, `description`, `unit`, `unit_price`).
    Strip all project-specific quantities, dimensions, contractor names, and calculated totals.
    """
    if not isinstance(raw_item, dict):
        return None

    code = str(raw_item.get("code") or default_code or "").strip()
    category = str(raw_item.get("category") or default_category or "").strip()
    description = str(raw_item.get("description") or "").strip()
    unit = normalize_standard_unit(raw_item.get("unit"), allow_empty=False)
    unit_price = _safe_float(raw_item.get("unit_price"), 0.0)

    if not description and not code:
        return None

    if not category:
        category = default_category or _classify_engineering_category("", description)

    item_type = normalize_item_type(
        raw_item.get("item_type"),
        code=code,
        category=category,
        description=description,
        default_item_type=default_item_type,
        scope_hint=scope_hint,
    )

    return {
        "code": code,
        "item_type": item_type,
        "category": category,
        "description": description,
        "unit": unit,
        "unit_price": unit_price,
    }


def sanitize_master_store(raw_store: Any) -> Dict[str, Any]:
    """Validate and sanitize the full master store dictionary."""
    templates_in = {}
    if isinstance(raw_store, dict):
        if isinstance(raw_store.get("templates"), dict):
            templates_in = raw_store["templates"]
        elif all(isinstance(v, dict) and "items" in v for v in raw_store.values()):
            templates_in = raw_store

    templates_out: Dict[str, Dict[str, Any]] = {}
    for tpl_id, tpl_obj in templates_in.items():
        if not isinstance(tpl_obj, dict):
            continue
        tid = str(tpl_id).strip()
        if not tid:
            continue
        is_default = bool(tpl_obj.get("is_default", False))
        if tid == CORE_TEMPLATE_ID:
            is_default = True
        scope = normalize_template_scope(tpl_obj.get("scope"))
        raw_items = tpl_obj.get("items") if isinstance(tpl_obj.get("items"), list) else []
        clean_items: List[Dict[str, Any]] = []
        for idx, it in enumerate(raw_items, start=1):
            it_cat = str(it.get("category") or "") if isinstance(it, dict) else ""
            it_desc = str(it.get("description") or "") if isinstance(it, dict) else ""
            it_code = str(it.get("code") or f"ITM-{idx:02d}") if isinstance(it, dict) else f"ITM-{idx:02d}"
            disc = _infer_item_discipline(it_code, it_cat, it_desc, scope_hint=scope)
            if tid == CORE_TEMPLATE_ID or is_default:
                fallback_item_type = ITEM_TYPE_CORE_FIN if disc == "تشطيبات" else ITEM_TYPE_CORE_STR
            else:
                fallback_item_type = ITEM_TYPE_ADD_FIN if disc == "تشطيبات" else ITEM_TYPE_ADD_STR
            sanitized = sanitize_template_item(
                it,
                default_code=f"ITM-{idx:02d}",
                default_category="إنشائي" if scope in (ITEM_TYPE_CORE_STR, ITEM_TYPE_ADD_STR) else ("مباني وتشطيبات" if scope in (ITEM_TYPE_CORE_FIN, ITEM_TYPE_ADD_FIN) else ""),
                default_item_type=fallback_item_type,
                scope_hint=scope,
            )
            if sanitized is not None:
                clean_items.append(sanitized)
        templates_out[tid] = {
            "name": str(tpl_obj.get("name") or tid).strip(),
            "is_default": is_default,
            "scope": scope,
            "source": str(tpl_obj.get("source") or ("Control Room Finishing - Module 16" if is_default else "Manual Master Entry")).strip(),
            "items": clean_items,
        }

    return {"templates": templates_out}


def _sync_session_state(store: Dict[str, Any]) -> None:
    """Sync live master store into st.session_state['master_templates'] when Streamlit is active."""
    if st is None:
        return
    try:
        st.session_state["master_templates"] = copy.deepcopy(store)
    except Exception:
        pass


# ═══════════════════════════════════════════════════════════════════════════════
#  3. SEEDING ENGINE FROM `Control Room Finishing` (MODULE 16 INTEGRATED BOQ)
# ═══════════════════════════════════════════════════════════════════════════════

def _build_item_from_boq_row(
    row: Dict[str, Any],
    code: str,
    section_hint: str = "",
    explicit_category: str = "",
) -> Optional[Dict[str, Any]]:
    """Convert a raw Module 1 / Module 15 / Module 16 BOQ record into a sanitized master item."""
    if not isinstance(row, dict):
        return None

    # Ignore total / summary rows
    if row.get("is_total", False) or row.get("code") == "total_cost" or row.get("source_type") == "total":
        return None

    raw_title = (
        row.get("البند (Item)")
        or row.get("البند Item")
        or row.get("البند")
        or row.get("clean_name")
        or row.get("name")
        or row.get("item")
        or ""
    )
    title = _clean_item_title(raw_title)
    if any(t in title for t in ("إجمالي التكلفة", "الإجمالي العام", "Grand Total", "Total Cost")):
        return None

    raw_desc = (
        row.get("توصيف البند (Description)")
        or row.get("توصيف البند")
        or row.get("description")
        or row.get("desc")
        or ""
    )
    desc_clean = str(raw_desc or "").strip()

    if title and desc_clean:
        if title.lower() in desc_clean.lower():
            full_desc = desc_clean
        else:
            full_desc = f"{title} — {desc_clean}"
    else:
        full_desc = title or desc_clean

    if not full_desc:
        return None

    unit = str(
        row.get("الوحدة (Unit)")
        or row.get("الوحدة")
        or row.get("unit")
        or "م² (m²)"
    ).strip() or "م² (m²)"

    unit_price = _safe_float(
        row.get("سعر الوحدة (ج.م)")
        if "سعر الوحدة (ج.م)" in row
        else (
            row.get("سعر الوحدة")
            if "سعر الوحدة" in row
            else (
                row.get("unit_price")
                if "unit_price" in row
                else (
                    row.get("u_price")
                    if "u_price" in row
                    else row.get("unit_price_num", 0.0)
                )
            )
        ),
        0.0,
    )

    cat_from_row = str(
        explicit_category
        or row.get("category")
        or ""
    ).strip()
    if not cat_from_row or "Module 1" in cat_from_row or "Module 15" in cat_from_row:
        cat_from_row = _classify_engineering_category(title, desc_clean, section_hint=section_hint)

    default_seeded_type = ITEM_TYPE_CORE_FIN if section_hint == "finishing" else ITEM_TYPE_CORE_STR
    return sanitize_template_item(
        {
            "code": code,
            "item_type": str(row.get("item_type") or default_seeded_type).strip(),
            "category": cat_from_row,
            "description": full_desc,
            "unit": unit,
            "unit_price": unit_price,
        },
        default_item_type=default_seeded_type,
        scope_hint=section_hint,
    )


def _extract_items_from_profiles_payload(payload: Dict[str, Any]) -> Tuple[List[Dict[str, Any]], str]:
    """
    Locate `Control Room Finishing` inside a profiles.json / backup JSON payload and extract
    Module 16's Integrated BOQ items (both Module 1 structural + Module 15 finishing).
    """
    profiles = payload.get("profiles") if isinstance(payload.get("profiles"), dict) else None
    if profiles is None:
        # Handle single-project export format: {"name": "...", "data": {...}}
        if isinstance(payload.get("data"), dict):
            profiles = {str(payload.get("name") or "Control Room Finishing"): payload}
        else:
            return [], ""

    # 1. Locate Control Room Finishing project (case-insensitive)
    target_name: Optional[str] = None
    target_data: Dict[str, Any] = {}
    for pname, pinfo in profiles.items():
        if _is_control_room_finishing_name(pname):
            target_name = pname
            target_data = pinfo.get("data", pinfo) if isinstance(pinfo, dict) else {}
            break

    if not target_data:
        # Fallback: locate any profile whose Module 16 master name mentions Control Room & Integrated BOQ
        for pname, pinfo in profiles.items():
            d = pinfo.get("data", pinfo) if isinstance(pinfo, dict) else {}
            m16_name = str(d.get("m16_calc_master_name") or d.get("m16_master_project_name") or "")
            if "control room" in m16_name.lower() and ("integrated boq" in m16_name.lower() or "المقايسة" in m16_name):
                target_name = pname
                target_data = d
                break

    if not target_data:
        return [], ""

    # 2. Identify Module 16 linked sub-projects (Module 1 structural + Module 15 finishing)
    mod1_proj_name = str(
        target_data.get("m16_calc_mod1_proj")
        or target_data.get("m16_sel_mod1_proj")
        or ""
    ).strip()
    mod15_proj_name = str(
        target_data.get("m16_calc_mod15_proj")
        or target_data.get("m16_sel_mod15_proj")
        or target_name
        or ""
    ).strip()

    mod1_records: List[Dict[str, Any]] = []
    mod15_records: List[Dict[str, Any]] = []

    # Extract Module 1 records from linked structural project (or inside target_data directly)
    if mod1_proj_name and mod1_proj_name in profiles:
        m1_d = profiles[mod1_proj_name].get("data", profiles[mod1_proj_name])
        saved1 = m1_d.get("mod1_boq_saved") if isinstance(m1_d, dict) else None
        if isinstance(saved1, dict) and isinstance(saved1.get("records"), list):
            mod1_records = saved1["records"]
    if not mod1_records and isinstance(target_data.get("mod1_boq_saved"), dict):
        mod1_records = target_data["mod1_boq_saved"].get("records", []) or []

    # Fallback: search sibling Control Room Structure profile if link wasn't exact
    if not mod1_records:
        for pname, pinfo in profiles.items():
            norm = _normalize_match_key(pname)
            if "control room" in norm and ("structure" in norm or norm == "control room"):
                d = pinfo.get("data", pinfo) if isinstance(pinfo, dict) else {}
                saved1 = d.get("mod1_boq_saved")
                if isinstance(saved1, dict) and isinstance(saved1.get("records"), list) and saved1["records"]:
                    mod1_records = saved1["records"]
                    break

    # Extract Module 15 records from Control Room Finishing (or linked mod15 project)
    if mod15_proj_name and mod15_proj_name in profiles:
        m15_d = profiles[mod15_proj_name].get("data", profiles[mod15_proj_name])
        saved15 = m15_d.get("mod15_boq_saved") if isinstance(m15_d, dict) else None
        if isinstance(saved15, dict) and isinstance(saved15.get("records"), list):
            mod15_records = saved15["records"]
    if not mod15_records and isinstance(target_data.get("mod15_boq_saved"), dict):
        mod15_records = target_data["mod15_boq_saved"].get("records", []) or []

    items: List[Dict[str, Any]] = []
    for idx, rec in enumerate(mod1_records, start=1):
        built = _build_item_from_boq_row(rec, code=f"STR-{idx:02d}", section_hint="structural")
        if built is not None:
            items.append(built)

    for idx, rec in enumerate(mod15_records, start=1):
        built = _build_item_from_boq_row(rec, code=f"FIN-{idx:02d}", section_hint="finishing")
        if built is not None:
            items.append(built)

    # Also support explicit integrated_boq list if present in a custom export JSON
    if not items:
        for key_cand in ("integrated_boq", "m16_integrated_boq", "boq_items", "records", "items"):
            raw_list = target_data.get(key_cand)
            if isinstance(raw_list, list) and raw_list:
                for idx, rec in enumerate(raw_list, start=1):
                    built = _build_item_from_boq_row(rec, code=f"BOQ-{idx:02d}")
                    if built is not None:
                        items.append(built)
                break

    src_label = f"{target_name or 'Control Room Finishing'} - Module 16"
    return items, src_label


def _extract_items_from_xlsx_bytes(file_bytes: bytes, source_name: str = "Uploaded Excel") -> Tuple[List[Dict[str, Any]], str]:
    """
    Parse a Module 16 exported Excel workbook (.xlsx) — locating sheet `Integrated BOQ`
    or any sheet containing `المقايسة الهندسية الموحدة` — and extract sanitized BOQ items.
    """
    import openpyxl

    wb = openpyxl.load_workbook(io.BytesIO(file_bytes), data_only=True)
    candidate_sheets = []
    for sname in wb.sheetnames:
        low = sname.lower()
        if "integrated" in low or "boq" in low or "المقايسة" in sname:
            candidate_sheets.insert(0, sname)
        else:
            candidate_sheets.append(sname)

    items: List[Dict[str, Any]] = []
    str_counter = 0
    fin_counter = 0

    for sname in candidate_sheets:
        ws = wb[sname]
        header_row_idx: Optional[int] = None
        col_map: Dict[str, int] = {}

        for r_idx in range(1, min(ws.max_row + 1, 35)):
            row_vals = [str(ws.cell(r_idx, c).value or "").strip() for c in range(1, min(ws.max_column + 1, 20))]
            joined = " | ".join(row_vals)
            if (
                ("البند" in joined or "Item" in joined or "Description" in joined or "توصيف" in joined)
                and ("الوحدة" in joined or "Unit" in joined or "سعر" in joined or "Price" in joined)
            ):
                header_row_idx = r_idx
                for c_idx, h_txt in enumerate(row_vals, start=1):
                    hl = h_txt.lower()
                    if "القسم" in h_txt or "المرحلة" in h_txt or "category" in hl or "التصنيف" in h_txt:
                        col_map["category"] = c_idx
                    elif "توصيف" in h_txt or "description" in hl:
                        col_map["description"] = c_idx
                    elif "البند" in h_txt or ("item" in hl and "no" not in hl):
                        col_map["item"] = c_idx
                    elif "الوحدة" in h_txt or "unit" in hl:
                        if "سعر" not in h_txt and "price" not in hl:
                            col_map["unit"] = c_idx
                        else:
                            col_map["unit_price"] = c_idx
                    elif "سعر" in h_txt or "price" in hl or "rate" in hl:
                        col_map["unit_price"] = c_idx
                    elif "code" in hl or "كود" in h_txt:
                        col_map["code"] = c_idx
                break

        if header_row_idx is None or not (col_map.get("item") or col_map.get("description")):
            continue

        for r_idx in range(header_row_idx + 1, ws.max_row + 1):
            item_val = str(ws.cell(r_idx, col_map["item"]).value or "").strip() if "item" in col_map else ""
            desc_val = str(ws.cell(r_idx, col_map["description"]).value or "").strip() if "description" in col_map else ""
            cat_val = str(ws.cell(r_idx, col_map["category"]).value or "").strip() if "category" in col_map else ""
            unit_val = str(ws.cell(r_idx, col_map["unit"]).value or "").strip() if "unit" in col_map else "م² (m²)"
            price_val = ws.cell(r_idx, col_map["unit_price"]).value if "unit_price" in col_map else 0.0
            code_val = str(ws.cell(r_idx, col_map["code"]).value or "").strip() if "code" in col_map else ""

            if not item_val and not desc_val:
                continue
            if any(skip in f"{item_val} {desc_val} {cat_val}" for skip in ("الإجمالي", "إجمالي التكلفة", "Grand Total", "Subtotal", "إجمالي القسم")):
                continue

            sec_hint = ""
            if "module 15" in cat_val.lower() or "التشطيبات" in cat_val or "المباني" in cat_val:
                sec_hint = "finishing"
            elif "module 1" in cat_val.lower() or "الهيكل" in cat_val or "تحت الأرض" in cat_val:
                sec_hint = "structural"

            if not code_val:
                if sec_hint == "structural":
                    str_counter += 1
                    code_val = f"STR-{str_counter:02d}"
                else:
                    fin_counter += 1
                    code_val = f"FIN-{fin_counter:02d}"

            built = _build_item_from_boq_row(
                {
                    "البند (Item)": item_val,
                    "توصيف البند (Description)": desc_val,
                    "الوحدة (Unit)": unit_val,
                    "سعر الوحدة (ج.م)": price_val,
                    "category": cat_val,
                },
                code=code_val,
                section_hint=sec_hint,
            )
            if built is not None:
                items.append(built)

        if items:
            break

    return items, f"{source_name} - Module 16"


def _discover_workspace_seed_items() -> Tuple[List[Dict[str, Any]], str]:
    """
    Search workspace & project folders (.json / .xlsx) for `Control Room Finishing`
    (case-insensitive) and extract Module 16's Integrated BOQ items.
    """
    candidate_json_paths: List[str] = []
    for base_fn in ("profiles.json", "ECP203_All_Projects_Backup.json"):
        p = os.path.join(PROJECT_ROOT, base_fn)
        if os.path.isfile(p):
            candidate_json_paths.append(p)

    # Scan projects/, data/, and root for additional matching .json / .xlsx files
    search_dirs = [
        PROJECT_ROOT,
        os.path.join(PROJECT_ROOT, "projects"),
        os.path.join(PROJECT_ROOT, "data"),
    ]
    candidate_xlsx_paths: List[str] = []
    for sdir in search_dirs:
        if not os.path.isdir(sdir):
            continue
        try:
            for fn in sorted(os.listdir(sdir)):
                fpath = os.path.join(sdir, fn)
                if not os.path.isfile(fpath):
                    continue
                low = fn.lower()
                if low == "boq_templates_master.json":
                    continue
                if low.endswith(".json") and fpath not in candidate_json_paths:
                    if "control" in low or "finishing" in low or "profile" in low or "backup" in low:
                        candidate_json_paths.append(fpath)
                elif low.endswith(".xlsx"):
                    if "control" in low or "integrated" in low or "boq" in low or "finishing" in low:
                        candidate_xlsx_paths.append(fpath)
        except Exception:
            continue

    # 1. Try JSON project stores first
    for jpath in candidate_json_paths:
        try:
            with open(jpath, "r", encoding="utf-8") as f:
                payload = json.load(f)
            if isinstance(payload, dict):
                items, src = _extract_items_from_profiles_payload(payload)
                if items:
                    return items, CORE_TEMPLATE_SOURCE
        except Exception:
            continue

    # 2. Try matching .xlsx workbooks if no JSON matched
    for xpath in candidate_xlsx_paths:
        try:
            with open(xpath, "rb") as f:
                items, src = _extract_items_from_xlsx_bytes(f.read(), source_name=os.path.basename(xpath))
            if items:
                return items, CORE_TEMPLATE_SOURCE
        except Exception:
            continue

    return [], CORE_TEMPLATE_SOURCE


def seed_from_control_room_finishing(
    uploaded_file: Any = None,
    force_reseed: bool = False,
) -> Dict[str, Any]:
    """
    One-Time Auto-Migration:
    If `data/boq_templates_master.json` does not exist yet (or `force_reseed=True` / `uploaded_file` supplied),
    extracts all structural + finishing items from Module 16 inside `Control Room Finishing`
    and saves them as a protected Core Default Template (`is_default: true`).
    """
    with _MASTER_FILE_LOCK:
        if os.path.isfile(MASTER_TEMPLATES_PATH) and not force_reseed and uploaded_file is None:
            return load_master_templates(force_reload=True)

        extracted_items: List[Dict[str, Any]] = []
        source_desc: str = CORE_TEMPLATE_SOURCE

        if uploaded_file is not None:
            fname = str(getattr(uploaded_file, "name", "uploaded_file"))
            raw_bytes = uploaded_file.getvalue() if hasattr(uploaded_file, "getvalue") else uploaded_file.read()
            if fname.lower().endswith(".xlsx"):
                extracted_items, source_desc = _extract_items_from_xlsx_bytes(raw_bytes, source_name=fname)
            else:
                try:
                    payload = json.loads(raw_bytes.decode("utf-8-sig"))
                    if isinstance(payload, dict):
                        # Support uploading a master store JSON directly OR a project/profiles JSON
                        if isinstance(payload.get("templates"), dict):
                            first_tpl = next(iter(payload["templates"].values()), {})
                            raw_list = first_tpl.get("items", []) if isinstance(first_tpl, dict) else []
                            extracted_items = [
                                s for idx, it in enumerate(raw_list, start=1)
                                if (s := sanitize_template_item(it, default_code=f"BOQ-{idx:02d}")) is not None
                            ]
                            source_desc = str(first_tpl.get("source") or f"{fname} - Module 16")
                        else:
                            extracted_items, source_desc = _extract_items_from_profiles_payload(payload)
                    elif isinstance(payload, list):
                        for idx, rec in enumerate(payload, start=1):
                            built = _build_item_from_boq_row(rec, code=f"BOQ-{idx:02d}")
                            if built is not None:
                                extracted_items.append(built)
                        source_desc = f"{fname} - Module 16"
                except Exception:
                    extracted_items = []
        else:
            extracted_items, source_desc = _discover_workspace_seed_items()

        # Merge with existing custom templates if reseeding an existing file
        existing_templates: Dict[str, Any] = {}
        if os.path.isfile(MASTER_TEMPLATES_PATH):
            try:
                with open(MASTER_TEMPLATES_PATH, "r", encoding="utf-8") as f:
                    prev = sanitize_master_store(json.load(f))
                existing_templates = prev.get("templates", {})
            except Exception:
                existing_templates = {}

        if extracted_items or CORE_TEMPLATE_ID not in existing_templates:
            existing_templates[CORE_TEMPLATE_ID] = {
                "name": CORE_TEMPLATE_NAME,
                "is_default": True,
                "scope": "all",
                "source": source_desc or CORE_TEMPLATE_SOURCE,
                "items": extracted_items,
            }

        store = sanitize_master_store({"templates": existing_templates})
        save_master_templates(store)
        return store


# ═══════════════════════════════════════════════════════════════════════════════
#  4. THREAD-SAFE MASTER STORE LOAD / SAVE API
# ═══════════════════════════════════════════════════════════════════════════════

def load_master_templates(force_reload: bool = False) -> Dict[str, Any]:
    """
    Thread-safe UTF-8 JSON read helper synced with `st.session_state["master_templates"]`.
    Automatically triggers one-time seeding if `data/boq_templates_master.json` does not exist yet.
    """
    with _MASTER_FILE_LOCK:
        if not os.path.isfile(MASTER_TEMPLATES_PATH):
            return seed_from_control_room_finishing()

        store: Optional[Dict[str, Any]] = None
        needs_item_type_migration = False
        try:
            with open(MASTER_TEMPLATES_PATH, "r", encoding="utf-8") as f:
                raw = json.load(f)
            if isinstance(raw, dict) and isinstance(raw.get("templates"), dict):
                for _t in raw["templates"].values():
                    if isinstance(_t, dict) and isinstance(_t.get("items"), list):
                        for _it in _t["items"]:
                            if isinstance(_it, dict) and _it.get("item_type") not in VALID_ITEM_TYPES:
                                needs_item_type_migration = True
                                break
                    if needs_item_type_migration:
                        break
            store = sanitize_master_store(raw)
        except Exception:
            store = {"templates": {}}

        if not store.get("templates"):
            store = seed_from_control_room_finishing(force_reseed=True)
        elif needs_item_type_migration:
            save_master_templates(store)

        _sync_session_state(store)
        return copy.deepcopy(store)


def save_master_templates(store_data: Dict[str, Any]) -> bool:
    """
    Thread-safe atomic UTF-8 JSON write helper synced immediately with
    `st.session_state["master_templates"]`.
    """
    with _MASTER_FILE_LOCK:
        sanitized = sanitize_master_store(store_data)
        os.makedirs(DATA_DIR, exist_ok=True)
        tmp_path: Optional[str] = None
        try:
            fd, tmp_path = tempfile.mkstemp(prefix=".boq_master_", suffix=".tmp", dir=DATA_DIR)
            with os.fdopen(fd, "w", encoding="utf-8") as tf:
                json.dump(sanitized, tf, ensure_ascii=False, indent=2)
                tf.flush()
                os.fsync(tf.fileno())
            os.replace(tmp_path, MASTER_TEMPLATES_PATH)
            _sync_session_state(sanitized)
            return True
        except Exception:
            if tmp_path and os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except Exception:
                    pass
            return False


def get_master_template_items(
    template_id: Optional[str] = None,
    scope_filter: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Return a clean deep-copied list of sanitized items from the master store."""
    store = load_master_templates()
    templates = store.get("templates", {})
    if template_id:
        tpl = templates.get(template_id)
        if not isinstance(tpl, dict):
            return []
        return copy.deepcopy(tpl.get("items", []))

    out: List[Dict[str, Any]] = []
    for tpl in templates.values():
        if scope_filter and tpl.get("scope") not in ("all", scope_filter):
            continue
        out.extend(copy.deepcopy(tpl.get("items", [])))
    return out


def build_project_boq_snapshot_from_template(
    template_id: str,
    template_obj: Dict[str, Any],
    module_key: str = "",
) -> Dict[str, Any]:
    """
    Build an isolated copy of a master template for the active project (`project_boq`).
    Modifying quantities or unit prices inside `project_boq` NEVER affects
    `data/boq_templates_master.json`.
    """
    copied_items: List[Dict[str, Any]] = []
    tpl_scope_norm = normalize_template_scope(template_obj.get("scope"))
    is_core_tpl = (template_id == CORE_TEMPLATE_ID or bool(template_obj.get("is_default")))
    for item in template_obj.get("items", []):
        disc = _infer_item_discipline(
            str(item.get("code") or "") if isinstance(item, dict) else "",
            str(item.get("category") or "") if isinstance(item, dict) else "",
            str(item.get("description") or "") if isinstance(item, dict) else "",
            scope_hint=tpl_scope_norm,
        )
        default_tpl_type = (
            (ITEM_TYPE_CORE_FIN if disc == "تشطيبات" else ITEM_TYPE_CORE_STR)
            if is_core_tpl
            else (ITEM_TYPE_ADD_FIN if disc == "تشطيبات" else ITEM_TYPE_ADD_STR)
        )
        sanitized = sanitize_template_item(item, default_item_type=default_tpl_type, scope_hint=tpl_scope_norm)
        if sanitized is not None:
            copied_items.append({
                "code": sanitized["code"],
                "item_type": sanitized["item_type"],
                "category": sanitized["category"],
                "description": sanitized["description"],
                "unit": sanitized["unit"],
                "unit_price": sanitized["unit_price"],
                "quantity": 0.0,
            })
    return {
        "applied_template_id": template_id,
        "applied_template_name": str(template_obj.get("name") or template_id),
        "applied_from_module": module_key,
        "applied_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "isolated": True,
        "items": copied_items,
    }


_STANDARD_TO_DISPLAY_UNIT: Dict[str, str] = {
    "m²": "م² (m²)",
    "m³": "م³ (m³)",
    "L.M": "متر طولي L.M",
    "No.": "عدد (No.)",
    "Lot": "مقطوعية (L.S)",
}


def format_master_display_unit(unit: Any, fallback: str = "م² (m²)") -> str:
    """Convert standardized Master BOQ unit (`m²`, `m³`, `L.M`, `No.`, `Lot`) into bilingual display label."""
    norm = normalize_standard_unit(unit, allow_empty=True)
    if norm and norm in _STANDARD_TO_DISPLAY_UNIT:
        return _STANDARD_TO_DISPLAY_UNIT[norm]
    raw = str(unit or "").strip()
    return raw or fallback


def _get_core_master_items() -> List[Dict[str, Any]]:
    store = load_master_templates()
    tpl = store.get("templates", {}).get(CORE_TEMPLATE_ID, {})
    items = tpl.get("items", []) if isinstance(tpl, dict) else []
    return [it for it in items if isinstance(it, dict)]


def get_master_core_items_for_mod1() -> Dict[str, Dict[str, Any]]:
    """
    Read Module 1's 10 core structural BOQ items directly from `data/boq_templates_master.json`,
    returning a map keyed by `rate_key` (`cw_rate_excavation` .. `cw_rate_damp_proof`).
    """
    items = _get_core_master_items()
    ordered_codes = list(MOD1_CORE_CODE_MAP.keys())  # STR-01 .. STR-10
    matched: Dict[str, Dict[str, Any]] = {}

    # Pass 1: exact STR-xx or numeric 1..10 code match
    for it in items:
        code_raw = str(it.get("code") or "").strip()
        code_u = code_raw.upper()
        slot_code: Optional[str] = None
        if code_u in MOD1_CORE_CODE_MAP:
            slot_code = code_u
        elif code_raw.isdigit():
            idx = int(code_raw)
            if 1 <= idx <= len(ordered_codes):
                slot_code = ordered_codes[idx - 1]
        if slot_code and slot_code not in matched:
            matched[slot_code] = it

    # Pass 2: positional fallback across `أساسي إنشاءات` items for any unfilled slot
    core_str_items = [it for it in items if str(it.get("item_type") or "").strip() == ITEM_TYPE_CORE_STR]
    for pos, slot_code in enumerate(ordered_codes):
        if slot_code not in matched and pos < len(core_str_items):
            matched[slot_code] = core_str_items[pos]

    out: Dict[str, Dict[str, Any]] = {}
    for slot_code, mapping in MOD1_CORE_CODE_MAP.items():
        it = matched.get(slot_code)
        if not it:
            continue
        rk = mapping["rate_key"]
        ik = mapping["item_key"]
        std_unit = normalize_standard_unit(it.get("unit"), allow_empty=True)
        out[rk] = {
            "code": str(it.get("code") or slot_code),
            "item_key": ik,
            "rate_key": rk,
            "category": str(it.get("category") or "").strip(),
            "description": str(it.get("description") or "").strip(),
            "unit": std_unit,
            "display_unit": format_master_display_unit(std_unit, fallback="م³ (m³)"),
            "unit_price": _safe_float(it.get("unit_price"), 0.0),
        }
    return out


def get_master_core_items_for_mod15() -> Dict[str, Dict[str, Any]]:
    """
    Read Module 15's 22 core finishing BOQ items directly from `data/boq_templates_master.json`,
    returning a map keyed by `rate_key` (`m15_rate_brick_12` .. `m15_rate_room_doors`).
    """
    items = _get_core_master_items()
    ordered_codes = list(MOD15_CORE_CODE_MAP.keys())  # FIN-01 .. FIN-22
    matched: Dict[str, Dict[str, Any]] = {}

    # Pass 1: exact FIN-xx or numeric 11..32 code match
    for it in items:
        code_raw = str(it.get("code") or "").strip()
        code_u = code_raw.upper()
        slot_code: Optional[str] = None
        if code_u in MOD15_CORE_CODE_MAP:
            slot_code = code_u
        elif code_raw.isdigit():
            idx = int(code_raw)
            if 11 <= idx <= 10 + len(ordered_codes):
                slot_code = ordered_codes[idx - 11]
        if slot_code and slot_code not in matched:
            matched[slot_code] = it

    # Pass 2: positional fallback across `أساسي تشطيبات` items for any unfilled slot
    core_fin_items = [it for it in items if str(it.get("item_type") or "").strip() == ITEM_TYPE_CORE_FIN]
    for pos, slot_code in enumerate(ordered_codes):
        if slot_code not in matched and pos < len(core_fin_items):
            matched[slot_code] = core_fin_items[pos]

    out: Dict[str, Dict[str, Any]] = {}
    for slot_code, mapping in MOD15_CORE_CODE_MAP.items():
        it = matched.get(slot_code)
        if not it:
            continue
        rk = mapping["rate_key"]
        ik = mapping["item_key"]
        std_unit = normalize_standard_unit(it.get("unit"), allow_empty=True)
        out[rk] = {
            "code": str(it.get("code") or slot_code),
            "item_key": ik,
            "rate_key": rk,
            "category": str(it.get("category") or "").strip(),
            "description": str(it.get("description") or "").strip(),
            "unit": std_unit,
            "display_unit": format_master_display_unit(std_unit, fallback="م² (m²)"),
            "unit_price": _safe_float(it.get("unit_price"), 0.0),
        }
    return out


def get_master_additional_presets(
    prefer_types: Tuple[str, ...] = (ITEM_TYPE_ADD_STR, ITEM_TYPE_ADD_FIN),
) -> List[Dict[str, Any]]:
    """
    Read additional BOQ items (`إضافي إنشاءات` / `إضافي تشطيبات`) directly from
    `data/boq_templates_master.json` for use in Module 1 and Module 15 per-project manual item pickers.
    """
    items = _get_core_master_items()
    add_types = {ITEM_TYPE_ADD_STR, ITEM_TYPE_ADD_FIN}
    priority = {t: idx for idx, t in enumerate(prefer_types)}

    add_items = [it for it in items if str(it.get("item_type") or "").strip() in add_types]
    add_items.sort(key=lambda it: priority.get(str(it.get("item_type") or "").strip(), 99))

    presets: List[Dict[str, Any]] = [
        {
            "label": "✨ بند حر مخصص (إدخال يدوي حر)",
            "name": "بند إضافي مخصص",
            "unit": "م² (m²)",
            "unit_price": 500.0,
            "mat_category": "supply_install",
            "description": "بالمتر المربع، توريد وتركيب وتنفيذ البند طبقاً للمواصفات الفنية وأصول الصناعة المعتمدة واشتراطات المهندس المشرف والكود المصري ECP.",
        }
    ]
    for it in add_items:
        code = str(it.get("code") or "").strip()
        cat = str(it.get("category") or "").strip()
        desc = str(it.get("description") or "").strip()
        itype = str(it.get("item_type") or "").strip()
        if not desc:
            continue
        if " — " in desc:
            it_name, it_desc = desc.split(" — ", 1)
            it_name = it_name.strip() or cat or code
            it_desc = it_desc.strip() or desc
        else:
            it_name = (desc[:72].rstrip() + ("..." if len(desc) > 72 else "")) if desc else (cat or code)
            it_desc = desc
        icon = "🏗️" if itype == ITEM_TYPE_ADD_STR else "🎨"
        prefix_tag = f"[{code}] " if code else ""
        label = f"{icon} {prefix_tag}{cat}: {it_name}" if cat else f"{icon} {prefix_tag}{it_name}"
        presets.append(
            {
                "label": label,
                "name": it_name,
                "unit": format_master_display_unit(it.get("unit"), fallback="م² (m²)"),
                "unit_price": _safe_float(it.get("unit_price"), 0.0),
                "mat_category": "supply_install",
                "description": it_desc,
                "code": code,
                "item_type": itype,
                "category": cat,
            }
        )
    return presets


def sync_master_additional_items_for_project(
    existing_items: Optional[List[Dict[str, Any]]],
    item_type_target: str,
) -> List[Dict[str, Any]]:
    """
    Merge additional BOQ items (`إضافي إنشاءات` for Module 1 or `إضافي تشطيبات` for Module 15)
    directly from `data/boq_templates_master.json` into the active project's combined BOQ items list,
    preserving each project's isolated `net_qty` while keeping unit, unit_price, and description
    synced directly from the centralized Master BOQ Store.
    """
    existing_list = [dict(x) for x in (existing_items or []) if isinstance(x, dict)]
    master_items = [
        it for it in _get_core_master_items()
        if str(it.get("item_type") or "").strip() == item_type_target
    ]

    by_code: Dict[str, Tuple[int, Dict[str, Any]]] = {}
    by_uid: Dict[str, Tuple[int, Dict[str, Any]]] = {}
    by_desc: Dict[str, Tuple[int, Dict[str, Any]]] = {}
    for idx_e, ex in enumerate(existing_list):
        mc = str(ex.get("master_code") or "").strip().lower()
        if mc and mc not in by_code:
            by_code[mc] = (idx_e, ex)
        uid_s = str(ex.get("uid") or "").strip()
        if uid_s and uid_s not in by_uid:
            by_uid[uid_s] = (idx_e, ex)
        dk = _normalize_match_key(ex.get("description") or ex.get("name") or "")
        if dk and dk not in by_desc:
            by_desc[dk] = (idx_e, ex)

    matched_existing_indices: set = set()
    synced_out: List[Dict[str, Any]] = []

    for m_idx, mit in enumerate(master_items, start=1):
        code = str(mit.get("code") or f"ADD-{m_idx}").strip()
        code_low = code.lower()
        cat = str(mit.get("category") or "").strip()
        desc = str(mit.get("description") or "").strip()
        if not desc:
            continue
        safe_slug = re.sub(r"[^A-Za-z0-9_]+", "_", code).strip("_") or f"{m_idx}"
        stable_uid = f"mboq_{safe_slug}"

        if " — " in desc:
            it_name, it_desc = desc.split(" — ", 1)
            it_name = it_name.strip() or cat or code
            it_desc = it_desc.strip() or desc
        else:
            it_name = cat or (desc[:72].rstrip() + ("..." if len(desc) > 72 else ""))
            it_desc = desc

        matched_pair = (
            by_code.get(code_low)
            or by_uid.get(stable_uid)
            or by_desc.get(_normalize_match_key(it_desc))
            or by_desc.get(_normalize_match_key(desc))
        )

        if matched_pair is not None:
            ex_idx, ex_obj = matched_pair
            matched_existing_indices.add(ex_idx)
            uid_final = str(ex_obj.get("uid") or stable_uid).strip() or stable_uid
            net_qty_val = _safe_float(ex_obj.get("net_qty"), 0.0)
            mat_cat_val = str(ex_obj.get("mat_category") or "supply_install")
        else:
            uid_final = stable_uid
            net_qty_val = 0.0
            mat_cat_val = "supply_install"

        synced_out.append(
            {
                "uid": uid_final,
                "master_code": code,
                "item_type": item_type_target,
                "category": cat,
                "name": it_name,
                "unit": format_master_display_unit(mit.get("unit"), fallback="م² (m²)"),
                "net_qty": net_qty_val,
                "unit_price": _safe_float(mit.get("unit_price"), 0.0),
                "mat_category": mat_cat_val,
                "description": it_desc,
                "from_master_store": True,
            }
        )

    # Preserve any previously saved project-local manual entries not already represented in Master Store
    for idx_e, ex in enumerate(existing_list):
        if idx_e in matched_existing_indices:
            continue
        if ex.get("from_master_store"):
            # Item was removed from Master BOQ Store -> do not keep stale ghost copy
            continue
        synced_out.append(ex)

    return synced_out


# ═══════════════════════════════════════════════════════════════════════════════
#  5. AUDIO CHIME HELPER (WEB AUDIO API)
# ═══════════════════════════════════════════════════════════════════════════════

def _play_master_save_chime() -> None:
    """Play a gentle two-tone confirmation chime via Web Audio API when audio alerts are enabled."""
    if st is None:
        return
    try:
        from modules.iframe_helper import render_html_iframe
        ts_nonce = int(time.time() * 1000)
        render_html_iframe(
            f"""
            <script>
            // master-save-chime-{ts_nonce}
            (function() {{
                try {{
                    const pWin = window.parent || window;
                    const AudioCtx = pWin.AudioContext || pWin.webkitAudioContext || window.AudioContext || window.webkitAudioContext;
                    if (!AudioCtx) return;
                    const ctx = new AudioCtx();
                    if (ctx.state === 'suspended') ctx.resume();
                    const now = ctx.currentTime;
                    const notes = [587.33, 880.0];
                    notes.forEach(function(freq, idx) {{
                        const osc = ctx.createOscillator();
                        const gain = ctx.createGain();
                        osc.type = 'sine';
                        osc.frequency.setValueAtTime(freq, now + idx * 0.11);
                        gain.gain.setValueAtTime(0.0001, now + idx * 0.11);
                        gain.gain.linearRampToValueAtTime(0.18, now + idx * 0.11 + 0.015);
                        gain.gain.exponentialRampToValueAtTime(0.0001, now + idx * 0.11 + 0.17);
                        osc.connect(gain);
                        gain.connect(ctx.destination);
                        osc.start(now + idx * 0.11);
                        osc.stop(now + idx * 0.11 + 0.18);
                    }});
                }} catch (e) {{}}
            }})();
            </script>
            """,
            height=1,
            width=1,
        )
    except Exception:
        pass


# ═══════════════════════════════════════════════════════════════════════════════
#  6. SHARED STREAMLIT UI COMPONENT (MODULE 1 & MODULE 15)
# ═══════════════════════════════════════════════════════════════════════════════

def _make_new_template_id(name: str, existing_ids: set) -> str:
    slug = re.sub(r"[^A-Za-z0-9]+", "_", name).strip("_").upper()[:24]
    base = f"TPL_CUSTOM_{slug}" if slug else f"TPL_CUSTOM_{uuid.uuid4().hex[:6].upper()}"
    cand = base
    n = 2
    while cand in existing_ids:
        cand = f"{base}_{n}"
        n += 1
    return cand


def _items_to_editor_df(
    items: List[Dict[str, Any]],
    default_category_hint: str = "",
    default_item_type: str = ITEM_TYPE_ADD_STR,
) -> pd.DataFrame:
    if items:
        rows = [
            {
                "code": str(it.get("code") or ""),
                "item_type": normalize_item_type(
                    it.get("item_type"),
                    code=str(it.get("code") or ""),
                    category=str(it.get("category") or default_category_hint or ""),
                    description=str(it.get("description") or ""),
                    default_item_type=default_item_type,
                ),
                "category": str(it.get("category") or default_category_hint or ""),
                "description": str(it.get("description") or ""),
                "unit": normalize_standard_unit(it.get("unit"), allow_empty=False),
                "unit_price": _safe_float(it.get("unit_price"), 0.0),
            }
            for it in items
        ]
    else:
        rows = [
            {
                "code": "CUSTOM-01",
                "item_type": ITEM_TYPE_ADD_STR,
                "category": default_category_hint or "تشطيبات",
                "description": "",
                "unit": "m²",
                "unit_price": 0.0,
            }
        ]
    return pd.DataFrame(rows, columns=list(ITEM_FIELDS))


def _build_master_boq_editable_table_html(
    items: List[Dict[str, Any]],
    *,
    module_key: str,
    selected_opt: str,
    is_new: bool,
    template_title: str,
    default_category_hint: str,
    sync_aria_lbl: str,
    name_widget_key: str,
    editor_ver: int,
    default_existing_item_type: str = ITEM_TYPE_ADD_STR,
    active_scope_filter: str = "all",
    imported_batch: Optional[Dict[str, Any]] = None,
) -> str:
    """
    Build the interactive inline-editable Master BOQ Store HTML table matching
    Module 1's Primary Calculated BOQ table (`_PLIB_TABLE_STYLE_CSS` / `_cw_boq_table_html`)
    pixel-for-pixel with:
      - Unified `نوع البند` 4-category dropdown (`أساسي إنشاءات`, `أساسي تشطيبات`, `إضافي إنشاءات`, `إضافي تشطيبات`)
      - Live filtering synchronized with `نطاق القالب` dropdown without dropping hidden rows on save
      - Standardized `وحدة القياس` dropdown (`["m²", "m³", "Lot", "L.M", "No."]`)
      - Solid red `X` delete action with centered confirmation modal
      - Mandatory 4-field validation before saving
      - Multi-line text wrapping, dynamic row add/delete, draft preservation, and atomic save
    """
    norm_filter = normalize_template_scope(active_scope_filter)
    init_rows = [
        {
            "code": str(it.get("code") or ""),
            "item_type": normalize_item_type(
                it.get("item_type"),
                code=str(it.get("code") or ""),
                category=str(it.get("category") or default_category_hint or ""),
                description=str(it.get("description") or ""),
                default_item_type=default_existing_item_type,
            ),
            "category": str(it.get("category") or default_category_hint or ""),
            "description": str(it.get("description") or ""),
            "unit": normalize_standard_unit(it.get("unit"), allow_empty=False),
            "unit_price": _safe_float(it.get("unit_price"), 0.0),
        }
        for it in items
    ]
    if not init_rows:
        starter_type = norm_filter if norm_filter in VALID_ITEM_TYPES else ITEM_TYPE_ADD_STR
        init_rows = [
            {
                "code": "CUSTOM-01",
                "item_type": starter_type,
                "category": "",
                "description": "",
                "unit": "",
                "unit_price": 0.0,
            }
        ]

    cfg_payload = {
        "module_key": module_key,
        "selected_opt": selected_opt,
        "is_new": bool(is_new),
        "template_title": str(template_title or "قالب جديد"),
        "default_category": default_category_hint or "تشطيبات",
        "sync_aria_lbl": sync_aria_lbl,
        "name_widget_key": name_widget_key,
        "editor_ver": int(editor_ver),
        "draft_key": f"{module_key}::{selected_opt}::v{int(editor_ver)}",
        "active_filter": norm_filter,
        "imported_batch": imported_batch if isinstance(imported_batch, dict) else None,
        "items": init_rows,
    }
    cfg_json = (
        json.dumps(cfg_payload, ensure_ascii=False)
        .replace("</", "<\\/")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )
    banner_title_esc = _html.escape(str(template_title or "قالب جديد (إضافة يدوية)"))

    return f"""<!DOCTYPE html>
<html lang="ar" dir="rtl">
<head>
<!-- master_boq_editor_ver: {editor_ver} -->
<meta charset="utf-8" />
<style>
  * {{
    box-sizing: border-box;
    margin: 0;
    padding: 0;
  }}
  html, body {{
    width: 100%;
    height: 100%;
    background: transparent;
    font-family: 'Segoe UI', 'Cairo', Tahoma, Geneva, Verdana, sans-serif;
    color: #f8fafc;
    direction: rtl;
    overflow: hidden;
  }}
  /* ── حاوية الجدول الموحد المطابقة لجدول البنود الأساسية في Module 1 ── */
  .mboq-wrap {{
    width: 100%;
    height: 100%;
    border: 2px solid #ea580c;
    border-radius: 10px;
    background: #0f172a;
    box-shadow: 0 8px 26px rgba(0, 0, 0, 0.45);
    overflow: hidden;
    direction: rtl;
    display: flex;
    flex-direction: column;
  }}
  .mboq-sec-banner {{
    width: 100%;
    padding: 9px 14px;
    text-align: center;
    font-size: 0.96rem;
    font-weight: 900;
    letter-spacing: 0.2px;
    background: linear-gradient(90deg, rgba(180, 83, 9, 0.42) 0%, rgba(245, 158, 11, 0.30) 50%, rgba(180, 83, 9, 0.42) 100%);
    color: #fde68a;
    border-bottom: 2px solid #f59e0b;
    text-shadow: 0 1px 3px rgba(0, 0, 0, 0.75);
    display: flex;
    align-items: center;
    justify-content: center;
    gap: 10px;
    flex-wrap: wrap;
  }}
  .mboq-sec-count {{
    display: inline-block;
    padding: 2px 10px;
    border-radius: 999px;
    background: rgba(15, 23, 42, 0.65);
    border: 1px solid rgba(251, 191, 36, 0.55);
    color: #fef08a;
    font-size: 0.80rem;
    font-weight: 800;
  }}
  .mboq-scroll {{
    width: 100%;
    flex: 1 1 auto;
    min-height: 140px;
    overflow-y: auto;
    overflow-x: hidden;
    background: #0f172a;
  }}
  .mboq-scroll::-webkit-scrollbar {{
    width: 8px;
  }}
  .mboq-scroll::-webkit-scrollbar-track {{
    background: #0f172a;
  }}
  .mboq-scroll::-webkit-scrollbar-thumb {{
    background: rgba(234, 88, 12, 0.55);
    border-radius: 999px;
  }}
  .mboq-scroll::-webkit-scrollbar-thumb:hover {{
    background: rgba(249, 115, 22, 0.85);
  }}
  table.mboq-table {{
    width: 100%;
    border-collapse: collapse;
    table-layout: fixed;
    direction: rtl;
    font-family: 'Segoe UI', 'Cairo', Tahoma, Geneva, Verdana, sans-serif;
    background: #0f172a;
  }}
  /* ── عناوين الأعمدة المدمجة (برتقالي وأزرق مطابق لـ Module 1) ── */
  table.mboq-table thead th {{
    position: sticky;
    top: 0;
    z-index: 15;
    padding: 10px 8px;
    text-align: center;
    vertical-align: middle;
    font-size: 0.94rem;
    font-weight: 900;
    line-height: 1.35;
    white-space: normal;
    word-wrap: break-word;
    overflow-wrap: break-word;
    border-bottom: 2px solid #ea580c;
    border-left: 1.5px solid rgba(251, 146, 60, 0.45);
    user-select: none;
  }}
  table.mboq-table thead th:last-child {{
    border-left: none;
  }}
  table.mboq-table thead th.mboq-th-orange {{
    background: linear-gradient(180deg, rgba(234, 88, 12, 0.42) 0%, rgba(194, 65, 12, 0.26) 100%), #0f172a;
    color: #fb923c;
    text-shadow: 0 0 8px rgba(251, 146, 60, 0.55), 0 1px 2px #000000;
  }}
  table.mboq-table thead th.mboq-th-blue {{
    background: linear-gradient(180deg, rgba(2, 132, 199, 0.48) 0%, rgba(14, 165, 233, 0.26) 100%), #0f172a;
    color: #38bdf8;
    border-bottom: 2px solid #38bdf8;
    text-shadow: 0 0 8px rgba(56, 189, 248, 0.55), 0 1px 2px #000000;
  }}
  /* ── صفوف الجدول الفردية والزوجية وتأثير التحويم ── */
  tr.mboq-row {{
    transition: background-color 0.12s ease;
  }}
  tr.mboq-row:nth-of-type(odd) {{
    background-color: rgba(15, 23, 42, 0.94);
  }}
  tr.mboq-row:nth-of-type(even) {{
    background-color: rgba(30, 41, 59, 0.82);
  }}
  tr.mboq-row:hover {{
    background-color: rgba(51, 65, 85, 0.72) !important;
  }}
  td.mboq-td {{
    position: relative;
    padding: 6px 7px;
    vertical-align: middle;
    border-bottom: 1px solid rgba(148, 163, 184, 0.20);
    border-left: 1px solid rgba(148, 163, 184, 0.18);
    word-wrap: break-word;
    overflow-wrap: break-word;
  }}
  td.mboq-td:last-child {{
    border-left: none;
  }}
  td.mboq-td-code {{
    background: rgba(234, 88, 12, 0.04);
    text-align: center;
    padding: 6px 4px 6px 6px;
  }}
  td.mboq-td-desc {{
    background: rgba(2, 132, 199, 0.04);
    padding: 5px 7px;
  }}
  /* ── خلايا التحرير المباشر داخل الجدول مع التفاف الأسطر التلقائي ── */
  .cell-edit {{
    width: 100%;
    min-height: 28px;
    padding: 4px 6px;
    border: 1.5px solid transparent;
    border-radius: 6px;
    background: transparent;
    outline: none;
    white-space: pre-wrap;
    word-wrap: break-word;
    overflow-wrap: break-word;
    transition: border-color 0.15s ease, background-color 0.15s ease, box-shadow 0.15s ease;
    cursor: text;
    user-select: text;
  }}
  .cell-edit:hover {{
    border-color: rgba(251, 146, 60, 0.45);
    background: rgba(15, 23, 42, 0.55);
  }}
  .cell-edit:focus {{
    border-color: #f97316;
    background: rgba(15, 23, 42, 0.95);
    box-shadow: 0 0 0 2px rgba(249, 115, 22, 0.25);
  }}
  .cell-code-wrap {{
    display: flex;
    align-items: center;
    justify-content: center;
    gap: 3px;
    width: 100%;
  }}
  .row-del-btn {{
    flex-shrink: 0;
    width: 24px;
    height: 24px;
    border-radius: 6px;
    border: 1.5px solid #f87171;
    background-color: #dc3545;
    color: #ffffff;
    font-size: 13px;
    font-weight: bold;
    line-height: 1;
    cursor: pointer;
    opacity: 1;
    display: inline-flex;
    align-items: center;
    justify-content: center;
    box-shadow: 0 2px 6px rgba(220, 53, 69, 0.45);
    transition: all 0.15s ease;
  }}
  .row-del-btn:hover {{
    background-color: #ef4444;
    border-color: #fecaca;
    color: #ffffff;
    transform: scale(1.08);
    box-shadow: 0 0 10px rgba(239, 68, 68, 0.78);
  }}
  .cell-edit:empty::before {{
    content: attr(data-placeholder);
    color: #64748b;
    font-weight: 600;
    font-style: italic;
    pointer-events: none;
  }}
  @keyframes emptyFieldGlow {{
    0%, 100% {{
      box-shadow: 0 0 0 2px rgba(245, 158, 11, 0.45), 0 0 10px rgba(239, 68, 68, 0.55);
      border-color: #f59e0b;
    }}
    50% {{
      box-shadow: 0 0 0 3px rgba(239, 68, 68, 0.70), 0 0 18px rgba(245, 158, 11, 0.85);
      border-color: #ef4444;
    }}
  }}
  .cell-invalid {{
    border-color: #f59e0b !important;
    background: rgba(245, 158, 11, 0.16) !important;
    animation: emptyFieldGlow 1.35s ease-in-out infinite !important;
  }}
  .cell-code {{
    flex: 1;
    min-width: 0;
    direction: ltr;
    text-align: center;
    font-size: 0.88rem;
    font-weight: 900;
    color: #fb923c;
    line-height: 1.35;
  }}
  .cell-category {{
    direction: rtl;
    text-align: right;
    font-size: 0.90rem;
    font-weight: 800;
    color: #f8fafc;
    line-height: 1.45;
  }}
  .cell-desc {{
    font-size: 0.90rem;
    font-weight: 600;
    color: #f1f5f9;
    line-height: 1.55;
    unicode-bidi: plaintext;
  }}
  .cell-desc:hover {{
    border-color: rgba(56, 189, 248, 0.45);
    background: rgba(15, 23, 42, 0.65);
  }}
  .cell-desc:focus {{
    border-color: #38bdf8;
    background: rgba(15, 23, 42, 0.95);
    box-shadow: 0 0 0 2px rgba(56, 189, 248, 0.25);
  }}
  .cell-unit-select {{
    width: 100%;
    padding: 5px 6px;
    border-radius: 7px;
    border: 1.5px solid rgba(148, 163, 184, 0.38);
    background: rgba(15, 23, 42, 0.88);
    color: #e2e8f0;
    font-family: inherit;
    font-size: 0.86rem;
    font-weight: 800;
    direction: ltr;
    text-align: center;
    text-align-last: center;
    cursor: pointer;
    outline: none;
    transition: all 0.15s ease;
  }}
  .cell-unit-select:hover {{
    border-color: rgba(251, 146, 60, 0.65);
  }}
  .cell-unit-select:focus {{
    border-color: #f97316;
    box-shadow: 0 0 0 2px rgba(249, 115, 22, 0.28);
  }}
  .cell-unit-select.unit-empty {{
    color: #94a3b8;
    border-color: rgba(251, 191, 36, 0.55);
  }}
  .cell-unit-select option {{
    background: #0f172a;
    color: #f8fafc;
    font-weight: 800;
  }}
  @keyframes emptyBannerGlow {{
    0%, 100% {{
      box-shadow: inset 0 0 14px rgba(245, 158, 11, 0.35), 0 0 12px rgba(239, 68, 68, 0.45);
      border-top-color: #f59e0b;
    }}
    50% {{
      box-shadow: inset 0 0 22px rgba(239, 68, 68, 0.50), 0 0 22px rgba(245, 158, 11, 0.75);
      border-top-color: #ef4444;
    }}
  }}
  .mboq-val-banner {{
    display: none;
    width: 100%;
    padding: 10px 14px;
    background: linear-gradient(135deg, rgba(127, 29, 29, 0.96) 0%, rgba(120, 53, 15, 0.94) 50%, rgba(69, 10, 10, 0.96) 100%);
    border-top: 2.5px solid #f59e0b;
    color: #fef3c7;
    font-size: 0.86rem;
    font-weight: 800;
    line-height: 1.6;
    text-align: right;
    direction: rtl;
    max-height: 120px;
    overflow-y: auto;
    animation: emptyBannerGlow 1.5s ease-in-out infinite;
  }}
  .mboq-val-banner.visible {{
    display: block;
  }}
  .mboq-val-title {{
    color: #fef08a;
    font-weight: 900;
    margin-bottom: 4px;
  }}
  .mboq-val-list {{
    margin: 0;
    padding-right: 18px;
    list-style: disc;
  }}
  .cell-price {{
    direction: ltr;
    text-align: center;
    font-size: 0.92rem;
    font-weight: 900;
    color: #fbbf24;
    line-height: 1.4;
  }}
  /* ── شريط الإجراءات السفلي (إضافة صف + حفظ في المخزن المركزي) ── */
  .mboq-footer {{
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 10px;
    padding: 10px 14px;
    background: linear-gradient(135deg, rgba(30, 41, 59, 0.98) 0%, rgba(15, 23, 42, 0.98) 100%);
    border-top: 2px solid rgba(234, 88, 12, 0.65);
    flex-wrap: wrap;
  }}
  .mboq-footer-right {{
    display: flex;
    align-items: center;
    gap: 10px;
    flex-wrap: wrap;
  }}
  .mboq-add-btn {{
    padding: 10px 18px;
    border-radius: 8px;
    border: 2px solid #0369a1;
    background-color: #0284c7;
    color: #ffffff;
    font-family: inherit;
    font-size: 15px;
    font-weight: 700;
    cursor: pointer;
    box-shadow: 0 2px 8px rgba(2, 132, 199, 0.35);
    transition: background-color 0.2s ease, transform 0.1s ease;
    white-space: nowrap;
  }}
  .mboq-add-btn:hover {{
    background-color: #0369a1;
    border-color: #075985;
    color: #ffffff;
    transform: translateY(-1px);
  }}
  .mboq-dirty-pill {{
    display: none;
    padding: 4px 10px;
    border-radius: 999px;
    background: rgba(245, 158, 11, 0.20);
    border: 1px solid rgba(251, 191, 36, 0.55);
    color: #fde68a;
    font-size: 0.80rem;
    font-weight: 800;
    white-space: nowrap;
  }}
  .mboq-dirty-pill.visible {{
    display: inline-block;
  }}
  .mboq-save-btn {{
    flex: 1;
    min-width: 240px;
    max-width: 440px;
    padding: 10px 24px;
    border-radius: 8px;
    border: 2px solid #b02a37;
    background-color: #dc3545;
    color: #ffffff;
    font-family: inherit;
    font-size: 16px;
    font-weight: 700;
    cursor: pointer;
    box-shadow: 0 3px 10px rgba(220, 53, 69, 0.38);
    transition: background-color 0.2s ease, transform 0.1s ease;
    white-space: nowrap;
  }}
  .mboq-save-btn:hover {{
    background-color: #c82333;
    border-color: #a71d2a;
    color: #ffffff;
  }}
  /* ── قائمة تصنيف نوع البند (4 فئات هندسية) مطابقة لشارات Module 1 ── */
  tr.mboq-row.row-odd {{
    background-color: rgba(15, 23, 42, 0.94);
  }}
  tr.mboq-row.row-even {{
    background-color: rgba(30, 41, 59, 0.82);
  }}
  tr.mboq-empty-filter-row td {{
    padding: 18px 14px;
    text-align: center;
    color: #94a3b8;
    font-size: 0.92rem;
    font-weight: 700;
    background: rgba(15, 23, 42, 0.90);
    border-bottom: 1px solid rgba(148, 163, 184, 0.20);
  }}
  .cell-type-select {{
    width: 100%;
    padding: 4px 6px;
    border-radius: 999px;
    font-family: inherit;
    font-size: 0.80rem;
    font-weight: 900;
    text-align: center;
    text-align-last: center;
    cursor: pointer;
    outline: none;
    transition: all 0.15s ease;
  }}
  .cell-type-select.type-core-str {{
    background: rgba(245, 158, 11, 0.22);
    border: 1.5px solid #f59e0b;
    color: #fde68a;
  }}
  .cell-type-select.type-core-str:hover,
  .cell-type-select.type-core-str:focus {{
    background: rgba(245, 158, 11, 0.34);
    box-shadow: 0 0 8px rgba(245, 158, 11, 0.45);
  }}
  .cell-type-select.type-core-fin {{
    background: rgba(16, 185, 129, 0.22);
    border: 1.5px solid #10b981;
    color: #a7f3d0;
  }}
  .cell-type-select.type-core-fin:hover,
  .cell-type-select.type-core-fin:focus {{
    background: rgba(16, 185, 129, 0.34);
    box-shadow: 0 0 8px rgba(16, 185, 129, 0.45);
  }}
  .cell-type-select.type-add-str {{
    background: rgba(14, 165, 233, 0.22);
    border: 1.5px solid #38bdf8;
    color: #bae6fd;
  }}
  .cell-type-select.type-add-str:hover,
  .cell-type-select.type-add-str:focus {{
    background: rgba(14, 165, 233, 0.34);
    box-shadow: 0 0 8px rgba(56, 189, 248, 0.45);
  }}
  .cell-type-select.type-add-fin {{
    background: rgba(168, 85, 247, 0.22);
    border: 1.5px solid #a855f7;
    color: #e9d5ff;
  }}
  .cell-type-select.type-add-fin:hover,
  .cell-type-select.type-add-fin:focus {{
    background: rgba(168, 85, 247, 0.34);
    box-shadow: 0 0 8px rgba(168, 85, 247, 0.45);
  }}
  .cell-type-select.type-empty {{
    background: rgba(15, 23, 42, 0.90);
    border: 1.5px dashed #fbbf24;
    color: #fcd34d;
  }}
  .cell-type-select option {{
    background: #0f172a;
    color: #f8fafc;
    font-weight: 800;
  }}
</style>
</head>
<body>
<div class="mboq-wrap" dir="rtl">
  <div class="mboq-sec-banner">
    <span>🗄️ {banner_title_esc}</span>
    <span id="mboq-row-count" class="mboq-sec-count"></span>
  </div>
  <div id="mboq-scroll" class="mboq-scroll">
    <table class="mboq-table" dir="rtl">
      <colgroup>
        <col style="width: 8%;" />
        <col style="width: 13%;" />
        <col style="width: 15%;" />
        <col style="width: 42%;" />
        <col style="width: 11%;" />
        <col style="width: 11%;" />
      </colgroup>
      <thead>
        <tr>
          <th class="mboq-th-orange">كود البند</th>
          <th class="mboq-th-orange">نوع البند</th>
          <th class="mboq-th-orange">التصنيف الرئيسي</th>
          <th class="mboq-th-blue">توصيف البند الهندسي</th>
          <th class="mboq-th-orange">وحدة القياس</th>
          <th class="mboq-th-orange">سعر الوحدة (ج.م)</th>
        </tr>
      </thead>
      <tbody id="mboq-tbody"></tbody>
    </table>
  </div>
  <div id="mboq-val-banner" class="mboq-val-banner" dir="rtl"></div>
  <div class="mboq-footer">
    <div class="mboq-footer-right">
      <button type="button" id="mboq-add-btn" class="mboq-add-btn">➕ إضافة بند جديد</button>
      <span id="mboq-dirty-pill" class="mboq-dirty-pill">✍️ توجد تعديلات غير محفوظة</span>
    </div>
    <button type="button" id="mboq-save-btn" class="mboq-save-btn">💾 حفظ في المخزن المركزي</button>
  </div>
</div>
<script>
(function() {{
  const cfg = {cfg_json};
  const ITEM_TYPE_OPTIONS = ['أساسي إنشاءات', 'أساسي تشطيبات', 'إضافي إنشاءات', 'إضافي تشطيبات'];
  const DEFAULT_NEW_ITEM_TYPE = 'إضافي إنشاءات';
  const STANDARD_UNITS = ['m²', 'm³', 'Lot', 'L.M', 'No.'];
  const ACTIVE_FILTER = cfg.active_filter || 'all';
  const tbody = document.getElementById('mboq-tbody');
  const scrollEl = document.getElementById('mboq-scroll');
  const countBadge = document.getElementById('mboq-row-count');
  const dirtyPill = document.getElementById('mboq-dirty-pill');
  const valBanner = document.getElementById('mboq-val-banner');
  const addBtn = document.getElementById('mboq-add-btn');
  const saveBtn = document.getElementById('mboq-save-btn');
  let isDirty = false;

  function getDraftStore() {{
    try {{
      const pWin = window.parent || window;
      if (!pWin.__ecpMasterBoqDrafts) pWin.__ecpMasterBoqDrafts = {{}};
      return pWin.__ecpMasterBoqDrafts;
    }} catch (e) {{
      return null;
    }}
  }}

  function detectDirAlign(text) {{
    const s = String(text || '');
    for (let i = 0; i < s.length; i++) {{
      const ch = s.charCodeAt(i);
      if ((ch >= 0x0600 && ch <= 0x06FF) || (ch >= 0x0750 && ch <= 0x077F) || (ch >= 0xFB50 && ch <= 0xFDFF) || (ch >= 0xFE70 && ch <= 0xFEFF)) {{
        return {{ dir: 'rtl', align: 'right' }};
      }}
      if ((ch >= 65 && ch <= 90) || (ch >= 97 && ch <= 122)) {{
        return {{ dir: 'ltr', align: 'left' }};
      }}
    }}
    return {{ dir: 'rtl', align: 'right' }};
  }}

  function parsePrice(val) {{
    const cleaned = String(val || '').replace(/,/g, '').replace(/[^0-9.\\-]/g, '').trim();
    if (!cleaned) return 0.0;
    const num = parseFloat(cleaned);
    if (!isFinite(num) || num < 0) return 0.0;
    return Math.round(num * 100) / 100;
  }}

  function formatPrice(val) {{
    const num = parsePrice(val);
    return num.toLocaleString('en-US', {{ minimumFractionDigits: 2, maximumFractionDigits: 2 }});
  }}

  function readCellText(el) {{
    return (el.innerText || el.textContent || '').replace(/\\r/g, '').trim();
  }}

  function handlePlainPaste(ev) {{
    ev.preventDefault();
    const txt = (ev.clipboardData || window.clipboardData).getData('text/plain') || '';
    if (document.queryCommandSupported && document.queryCommandSupported('insertText')) {{
      document.execCommand('insertText', false, txt);
    }} else {{
      const sel = window.getSelection();
      if (sel && sel.rangeCount) {{
        sel.deleteFromDocument();
        sel.getRangeAt(0).insertNode(document.createTextNode(txt));
        sel.collapseToEnd();
      }}
    }}
  }}

  function normalizeUnitJs(rawUnit) {{
    const s = String(rawUnit || '').trim();
    if (!s) return '';
    if (STANDARD_UNITS.indexOf(s) !== -1) return s;
    const low = s.toLowerCase();
    if (low.indexOf('m³') !== -1 || low.indexOf('m3') !== -1 || low.indexOf('م³') !== -1 || low.indexOf('م3') !== -1 || low.indexOf('مكعب') !== -1) return 'm³';
    if (low.indexOf('m²') !== -1 || low.indexOf('m2') !== -1 || low.indexOf('م²') !== -1 || low.indexOf('م2') !== -1 || low.indexOf('مسطح') !== -1 || low.indexOf('مربع') !== -1) return 'm²';
    if (low.indexOf('l.m') !== -1 || low.indexOf('lm') !== -1 || low.indexOf('م.ط') !== -1 || low.indexOf('طولي') !== -1 || low.indexOf('(m)') !== -1 || low === 'm' || low === 'م') return 'L.M';
    if (low.indexOf('lot') !== -1 || low.indexOf('مقطوع') !== -1 || low.indexOf('l.s') !== -1 || low === 'ls') return 'Lot';
    if (low.indexOf('no') !== -1 || low.indexOf('num') !== -1 || low.indexOf('عدد') !== -1 || low.indexOf('رقم') !== -1 || low.indexOf('طوب') !== -1 || low.indexOf('brick') !== -1) return 'No.';
    return '';
  }}

  function collectAllRows() {{
    const rows = [];
    const trs = tbody.querySelectorAll('tr.mboq-row');
    trs.forEach(function(tr) {{
      const codeEl = tr.querySelector('.cell-code');
      const typeEl = tr.querySelector('.cell-type-select');
      const catEl = tr.querySelector('.cell-category');
      const descEl = tr.querySelector('.cell-desc');
      const unitEl = tr.querySelector('.cell-unit-select');
      const priceEl = tr.querySelector('.cell-price');
      const rawType = typeEl ? String(typeEl.value || '').trim() : '';
      const rawUnit = unitEl ? String(unitEl.value || '').trim() : '';
      rows.push({{
        code: readCellText(codeEl),
        item_type: ITEM_TYPE_OPTIONS.indexOf(rawType) !== -1 ? rawType : '',
        category: readCellText(catEl),
        description: readCellText(descEl),
        unit: normalizeUnitJs(rawUnit),
        unit_price: parsePrice(readCellText(priceEl))
      }});
    }});
    return rows;
  }}

  function hideValidationBanner() {{
    valBanner.classList.remove('visible');
    valBanner.innerHTML = '';
  }}

  function showValidationErrors(errorLines) {{
    valBanner.innerHTML = '';
    const titleDiv = document.createElement('div');
    titleDiv.className = 'mboq-val-title';
    titleDiv.textContent = '⚠️ يوجد بيانات ناقصة في الصفوف التالية — يجب استكمال جميع الحقول الإلزامية (كود البند، نوع البند، التصنيف الرئيسي، توصيف البند الهندسي، وحدة القياس، سعر الوحدة > 0) قبل الحفظ أو مغادرة الجدول:';
    const ul = document.createElement('ul');
    ul.className = 'mboq-val-list';
    errorLines.forEach(function(msg) {{
      const li = document.createElement('li');
      li.textContent = msg;
      ul.appendChild(li);
    }});
    valBanner.appendChild(titleDiv);
    valBanner.appendChild(ul);
    valBanner.classList.add('visible');
  }}

  function validateAllRowsBeforeSave(focusFirst) {{
    if (typeof focusFirst === 'undefined') focusFirst = true;
    const trs = tbody.querySelectorAll('tr.mboq-row');
    const errorLines = [];
    let firstInvalidEl = null;

    trs.forEach(function(tr, idx) {{
      const codeEl = tr.querySelector('.cell-code');
      const typeEl = tr.querySelector('.cell-type-select');
      const catEl = tr.querySelector('.cell-category');
      const descEl = tr.querySelector('.cell-desc');
      const unitEl = tr.querySelector('.cell-unit-select');
      const priceEl = tr.querySelector('.cell-price');

      [codeEl, typeEl, catEl, descEl, unitEl, priceEl].forEach(function(el) {{
        if (el) el.classList.remove('cell-invalid');
      }});

      const missing = [];
      const codeTxt = readCellText(codeEl);
      if (!codeTxt) {{
        missing.push('كود البند');
        if (codeEl) {{
          codeEl.classList.add('cell-invalid');
          if (!firstInvalidEl) firstInvalidEl = codeEl;
        }}
      }}
      const typeVal = typeEl ? String(typeEl.value || '').trim() : '';
      if (ITEM_TYPE_OPTIONS.indexOf(typeVal) === -1) {{
        missing.push('نوع البند');
        if (typeEl) {{
          typeEl.classList.add('cell-invalid');
          if (!firstInvalidEl) firstInvalidEl = typeEl;
        }}
      }}
      const catVal = readCellText(catEl);
      if (!catVal) {{
        missing.push('التصنيف الرئيسي');
        catEl.classList.add('cell-invalid');
        if (!firstInvalidEl) firstInvalidEl = catEl;
      }}
      const descVal = readCellText(descEl);
      if (!descVal) {{
        missing.push('توصيف البند الهندسي');
        descEl.classList.add('cell-invalid');
        if (!firstInvalidEl) firstInvalidEl = descEl;
      }}
      const unitVal = normalizeUnitJs(unitEl ? unitEl.value : '');
      if (!unitVal || STANDARD_UNITS.indexOf(unitVal) === -1) {{
        missing.push('وحدة القياس');
        if (unitEl) {{
          unitEl.classList.add('cell-invalid');
          if (!firstInvalidEl) firstInvalidEl = unitEl;
        }}
      }}
      const priceVal = parsePrice(readCellText(priceEl));
      if (!(priceVal > 0)) {{
        missing.push('سعر الوحدة (> 0)');
        priceEl.classList.add('cell-invalid');
        if (!firstInvalidEl) firstInvalidEl = priceEl;
      }}

      if (missing.length > 0) {{
        const rowTag = 'الصف رقم ' + (idx + 1) + (codeTxt ? ' (كود ' + codeTxt + ')' : '');
        errorLines.push(rowTag + ': ينقصه (' + missing.join('، ') + ')');
      }}
    }});

    if (errorLines.length > 0) {{
      showValidationErrors(errorLines);
      dirtyPill.textContent = '🔒 استكمل البيانات الناقصة (' + errorLines.length + ' صف) قبل الحفظ';
      dirtyPill.classList.add('visible');
      if (focusFirst && firstInvalidEl) {{
        try {{
          const parentTr = firstInvalidEl.closest('tr.mboq-row');
          if (parentTr && parentTr.style.display === 'none') {{
            parentTr.style.display = '';
          }}
          firstInvalidEl.scrollIntoView({{ behavior: 'smooth', block: 'center' }});
          firstInvalidEl.focus();
        }} catch (e) {{}}
      }}
      return false;
    }}
    hideValidationBanner();
    if (isDirty) {{
      dirtyPill.textContent = '✍️ توجد تعديلات غير محفوظة';
      dirtyPill.classList.add('visible');
    }}
    return true;
  }}

  function runLiveValidationCheck() {{
    const hasBannerVisible = valBanner.classList.contains('visible');
    const trs = tbody.querySelectorAll('tr.mboq-row');
    let anyIncomplete = false;
    for (let i = 0; i < trs.length; i++) {{
      const tr = trs[i];
      const codeTxt = readCellText(tr.querySelector('.cell-code'));
      const typeVal = String((tr.querySelector('.cell-type-select') || {{}}).value || '').trim();
      const catVal = readCellText(tr.querySelector('.cell-category'));
      const descVal = readCellText(tr.querySelector('.cell-desc'));
      const unitVal = normalizeUnitJs((tr.querySelector('.cell-unit-select') || {{}}).value || '');
      const priceVal = parsePrice(readCellText(tr.querySelector('.cell-price')));
      if (!codeTxt || ITEM_TYPE_OPTIONS.indexOf(typeVal) === -1 || !catVal || !descVal || !unitVal || !(priceVal > 0)) {{
        anyIncomplete = true;
        break;
      }}
    }}
    if (anyIncomplete || hasBannerVisible) {{
      validateAllRowsBeforeSave(false);
    }}
  }}

  function showDeleteRowModal(tr, codeText, typeVal, descText) {{
    let targetDoc = document;
    try {{
      if (window.parent && window.parent.document && window.parent.document.body) {{
        targetDoc = window.parent.document;
      }}
    }} catch (e) {{
      targetDoc = document;
    }}

    const MODAL_ID = 'mboq-row-delete-confirm-modal';
    const existing = targetDoc.getElementById(MODAL_ID);
    if (existing) existing.remove();

    const backdrop = targetDoc.createElement('div');
    backdrop.id = MODAL_ID;
    backdrop.setAttribute('dir', 'rtl');
    backdrop.style.cssText = 'position:fixed;inset:0;background:rgba(2,6,23,0.74);backdrop-filter:blur(4px);z-index:9999999;display:flex;align-items:center;justify-content:center;padding:16px;font-family:Segoe UI,Cairo,Tahoma,sans-serif;';

    const card = targetDoc.createElement('div');
    card.style.cssText = 'width:100%;max-width:500px;background:linear-gradient(145deg,#0f172a 0%,#1e293b 100%);border:2.5px solid #dc3545;border-radius:14px;padding:22px 24px;box-shadow:0 22px 54px rgba(0,0,0,0.72),0 0 26px rgba(220,53,69,0.35);color:#f8fafc;text-align:right;direction:rtl;';

    const hdr = targetDoc.createElement('div');
    hdr.style.cssText = 'display:flex;align-items:center;gap:10px;font-size:1.18rem;font-weight:900;color:#fca5a5;margin-bottom:12px;border-bottom:1.5px solid rgba(239,68,68,0.40);padding-bottom:10px;';
    hdr.textContent = '⚠️ تأكيد حذف البند';

    const previewBox = targetDoc.createElement('div');
    previewBox.style.cssText = 'background:rgba(15,23,42,0.85);border:1.5px solid rgba(234,88,12,0.48);border-radius:10px;padding:12px 14px;margin-bottom:14px;';

    const metaRow = targetDoc.createElement('div');
    metaRow.style.cssText = 'display:flex;align-items:center;gap:8px;margin-bottom:8px;flex-wrap:wrap;';

    const codeChip = targetDoc.createElement('span');
    codeChip.style.cssText = 'padding:2px 10px;border-radius:6px;background:rgba(234,88,12,0.22);border:1px solid #f97316;color:#fb923c;font-size:0.86rem;font-weight:900;';
    codeChip.textContent = 'كود البند: ' + (codeText || '—');

    const typeChip = targetDoc.createElement('span');
    const chipStyles = {{
      'أساسي إنشاءات': 'padding:2px 10px;border-radius:999px;background:rgba(245,158,11,0.22);border:1px solid #f59e0b;color:#fde68a;font-size:0.82rem;font-weight:900;',
      'أساسي تشطيبات': 'padding:2px 10px;border-radius:999px;background:rgba(16,185,129,0.22);border:1px solid #10b981;color:#a7f3d0;font-size:0.82rem;font-weight:900;',
      'إضافي إنشاءات': 'padding:2px 10px;border-radius:999px;background:rgba(14,165,233,0.22);border:1px solid #38bdf8;color:#bae6fd;font-size:0.82rem;font-weight:900;',
      'إضافي تشطيبات': 'padding:2px 10px;border-radius:999px;background:rgba(168,85,247,0.22);border:1px solid #a855f7;color:#e9d5ff;font-size:0.82rem;font-weight:900;'
    }};
    typeChip.style.cssText = chipStyles[typeVal] || chipStyles[DEFAULT_NEW_ITEM_TYPE];
    typeChip.textContent = typeVal || DEFAULT_NEW_ITEM_TYPE;

    metaRow.appendChild(codeChip);
    metaRow.appendChild(typeChip);

    const descPreview = targetDoc.createElement('div');
    const clippedDesc = (descText && descText.length > 220) ? (descText.slice(0, 220) + '...') : (descText || '— (بدون توصيف)');
    const previewDir = detectDirAlign(clippedDesc);
    descPreview.setAttribute('dir', previewDir.dir);
    descPreview.style.cssText = 'font-size:0.90rem;font-weight:600;color:#e2e8f0;line-height:1.55;word-wrap:break-word;text-align:' + previewDir.align + ';';
    descPreview.textContent = clippedDesc;

    previewBox.appendChild(metaRow);
    previewBox.appendChild(descPreview);

    const promptMsg = targetDoc.createElement('div');
    promptMsg.style.cssText = 'font-size:1.02rem;font-weight:800;color:#fef08a;line-height:1.6;margin-bottom:18px;text-align:center;';
    promptMsg.textContent = 'هل أنت متأكد من حذف هذا البند نهائياً من القالب؟';

    const btnsRow = targetDoc.createElement('div');
    btnsRow.style.cssText = 'display:flex;gap:12px;justify-content:center;';

    const btnConfirm = targetDoc.createElement('button');
    btnConfirm.type = 'button';
    btnConfirm.textContent = '🗑️ تأكيد الحذف';
    btnConfirm.style.cssText = 'flex:1;padding:10px 18px;border-radius:9px;border:2px solid #fca5a5;background:linear-gradient(135deg,#dc3545 0%,#b91c1c 100%);color:#ffffff;font-family:inherit;font-size:0.98rem;font-weight:900;cursor:pointer;box-shadow:0 4px 16px rgba(220,53,69,0.50);transition:all 0.15s ease;';

    const btnCancel = targetDoc.createElement('button');
    btnCancel.type = 'button';
    btnCancel.textContent = 'إلغاء';
    btnCancel.style.cssText = 'flex:1;padding:10px 18px;border-radius:9px;border:1.5px solid #475569;background:#1e293b;color:#e2e8f0;font-family:inherit;font-size:0.98rem;font-weight:800;cursor:pointer;transition:all 0.15s ease;';

    function closeModal() {{
      try {{ targetDoc.removeEventListener('keydown', onKeyDown); }} catch (e) {{}}
      try {{ backdrop.remove(); }} catch (e) {{}}
    }}
    function onKeyDown(ev) {{
      if (ev.key === 'Escape') closeModal();
    }}

    targetDoc.addEventListener('keydown', onKeyDown);
    btnCancel.addEventListener('click', closeModal);
    backdrop.addEventListener('click', function(ev) {{
      if (ev.target === backdrop) closeModal();
    }});
    btnConfirm.addEventListener('click', function() {{
      closeModal();
      tr.remove();
      applyScopeFilter();
      hideValidationBanner();
      markDirty();
    }});

    btnsRow.appendChild(btnConfirm);
    btnsRow.appendChild(btnCancel);
    card.appendChild(hdr);
    card.appendChild(previewBox);
    card.appendChild(promptMsg);
    card.appendChild(btnsRow);
    backdrop.appendChild(card);
    targetDoc.body.appendChild(backdrop);
    setTimeout(function() {{ try {{ btnCancel.focus(); }} catch (e) {{}} }}, 40);
  }}

  function persistDraft() {{
    const store = getDraftStore();
    if (store) {{
      store[cfg.draft_key] = collectAllRows();
    }}
  }}

  function clearDraft() {{
    const store = getDraftStore();
    if (store) {{
      delete store[cfg.draft_key];
    }}
  }}

  function markDirty() {{
    isDirty = true;
    dirtyPill.classList.add('visible');
    persistDraft();
    runLiveValidationCheck();
  }}

  function applyScopeFilter() {{
    const oldEmpty = tbody.querySelector('tr.mboq-empty-filter-row');
    if (oldEmpty) oldEmpty.remove();

    const trs = tbody.querySelectorAll('tr.mboq-row');
    let visibleIdx = 0;
    trs.forEach(function(tr) {{
      const sel = tr.querySelector('.cell-type-select');
      const val = sel ? String(sel.value || '').trim() : '';
      // Always keep rows with empty/unassigned item_type visible so user can classify them
      const show = (ACTIVE_FILTER === 'all') || (!val) || (val === ACTIVE_FILTER);
      tr.style.display = show ? '' : 'none';
      tr.classList.remove('row-odd', 'row-even');
      if (show) {{
        visibleIdx++;
        tr.classList.add(visibleIdx % 2 === 1 ? 'row-odd' : 'row-even');
      }}
    }});

    if (ACTIVE_FILTER !== 'all' && visibleIdx === 0) {{
      const emptyTr = document.createElement('tr');
      emptyTr.className = 'mboq-empty-filter-row';
      const emptyTd = document.createElement('td');
      emptyTd.colSpan = 6;
      emptyTd.textContent = 'ℹ️ لا توجد بنود حالياً ضمن نطاق «' + ACTIVE_FILTER + '» — يمكنك تغيير «نطاق القالب» إلى «الكل» أو الضغط على «➕ إضافة بند جديد».';
      emptyTr.appendChild(emptyTd);
      tbody.appendChild(emptyTr);
    }}
    updateRowCount();
  }}

  function updateRowCount() {{
    const trs = tbody.querySelectorAll('tr.mboq-row');
    const counts = {{
      'أساسي إنشاءات': 0,
      'أساسي تشطيبات': 0,
      'إضافي إنشاءات': 0,
      'إضافي تشطيبات': 0
    }};
    let visibleCnt = 0;
    trs.forEach(function(tr) {{
      const sel = tr.querySelector('.cell-type-select');
      const val = sel ? sel.value : DEFAULT_NEW_ITEM_TYPE;
      if (counts.hasOwnProperty(val)) counts[val]++;
      if (tr.style.display !== 'none') visibleCnt++;
    }});
    if (ACTIVE_FILTER !== 'all') {{
      countBadge.textContent = 'عرض ' + visibleCnt + ' من ' + trs.length + ' بند — الفلتر: ' + ACTIVE_FILTER;
    }} else {{
      countBadge.textContent =
        trs.length + ' بند (' +
        counts['أساسي إنشاءات'] + ' أساسي إنشاءات • ' +
        counts['أساسي تشطيبات'] + ' أساسي تشطيبات • ' +
        counts['إضافي إنشاءات'] + ' إضافي إنشاءات • ' +
        counts['إضافي تشطيبات'] + ' إضافي تشطيبات)';
    }}
  }}

  function createEditableDiv(clsName, textVal, opts) {{
    const div = document.createElement('div');
    div.className = 'cell-edit ' + clsName;
    div.contentEditable = 'true';
    div.spellcheck = false;
    div.textContent = textVal;
    if (opts && opts.placeholder) div.setAttribute('data-placeholder', opts.placeholder);
    if (opts && opts.dir) div.setAttribute('dir', opts.dir);
    if (opts && opts.align) div.style.textAlign = opts.align;
    div.addEventListener('paste', handlePlainPaste);
    div.addEventListener('input', function() {{
      const curTxt = readCellText(div);
      if (opts && opts.autoDir) {{
        const da = detectDirAlign(curTxt);
        div.setAttribute('dir', da.dir);
        div.style.textAlign = da.align;
      }}
      if (opts && opts.isPrice) {{
        if (parsePrice(curTxt) > 0) div.classList.remove('cell-invalid');
      }} else if (curTxt) {{
        div.classList.remove('cell-invalid');
      }}
      markDirty();
    }});
    if (opts && opts.singleLine) {{
      div.addEventListener('keydown', function(ev) {{
        if (ev.key === 'Enter') {{
          ev.preventDefault();
          div.blur();
        }}
      }});
    }}
    return div;
  }}

  function createRowElement(item) {{
    const tr = document.createElement('tr');
    tr.className = 'mboq-row';

    // Col 1: code (كود البند) + high-visibility solid red X delete button (opens centered modal)
    const tdCode = document.createElement('td');
    tdCode.className = 'mboq-td mboq-td-code';
    const codeWrap = document.createElement('div');
    codeWrap.className = 'cell-code-wrap';
    const delBtn = document.createElement('button');
    delBtn.type = 'button';
    delBtn.className = 'row-del-btn';
    delBtn.title = 'حذف هذا البند (يتطلب تأكيد)';
    delBtn.setAttribute('aria-label', 'حذف البند');
    delBtn.textContent = 'X';
    const codeDiv = createEditableDiv('cell-code', String(item.code || ''), {{ dir: 'ltr', singleLine: true }});
    codeWrap.appendChild(delBtn);
    codeWrap.appendChild(codeDiv);
    tdCode.appendChild(codeWrap);

    // Col 2: item_type (نوع البند — 4 فئات هندسية، يسمح بالفراغ مؤقتاً للبنود المستوردة من إكسيل)
    const tdType = document.createElement('td');
    tdType.className = 'mboq-td';
    tdType.style.textAlign = 'center';
    const typeSel = document.createElement('select');
    typeSel.className = 'cell-type-select';
    typeSel.setAttribute('aria-label', 'نوع البند');
    const emptyTypeOpt = document.createElement('option');
    emptyTypeOpt.value = '';
    emptyTypeOpt.textContent = '— اختر النوع —';
    typeSel.appendChild(emptyTypeOpt);
    ITEM_TYPE_OPTIONS.forEach(function(optVal) {{
      const opt = document.createElement('option');
      opt.value = optVal;
      opt.textContent = optVal;
      typeSel.appendChild(opt);
    }});
    const initTypeVal = ITEM_TYPE_OPTIONS.indexOf(item.item_type) !== -1 ? item.item_type : '';
    typeSel.value = initTypeVal;
    function syncTypeClass() {{
      const v = typeSel.value;
      typeSel.classList.toggle('type-core-str', v === 'أساسي إنشاءات');
      typeSel.classList.toggle('type-core-fin', v === 'أساسي تشطيبات');
      typeSel.classList.toggle('type-add-str', v === 'إضافي إنشاءات');
      typeSel.classList.toggle('type-add-fin', v === 'إضافي تشطيبات');
      typeSel.classList.toggle('type-empty', !v);
      if (v) typeSel.classList.remove('cell-invalid');
    }}
    syncTypeClass();
    typeSel.addEventListener('change', function() {{
      syncTypeClass();
      updateRowCount();
      markDirty();
    }});
    tdType.appendChild(typeSel);

    // Col 3: category (التصنيف الرئيسي)
    const tdCat = document.createElement('td');
    tdCat.className = 'mboq-td';
    const catDiv = createEditableDiv('cell-category', String(item.category || ''), {{
      dir: 'rtl',
      placeholder: 'أدخل التصنيف الرئيسي...'
    }});
    tdCat.appendChild(catDiv);

    // Col 4: description (توصيف البند الهندسي) — auto-dir & multi-line wrapping
    const tdDesc = document.createElement('td');
    tdDesc.className = 'mboq-td mboq-td-desc';
    const descText = String(item.description || '');
    const da = detectDirAlign(descText);
    const descDiv = createEditableDiv('cell-desc', descText, {{
      dir: da.dir,
      align: da.align,
      autoDir: true,
      placeholder: 'أدخل توصيف البند الهندسي...'
    }});
    tdDesc.appendChild(descDiv);

    // Col 5: unit (وحدة القياس — standardized dropdown: m², m³, Lot, L.M, No.)
    const tdUnit = document.createElement('td');
    tdUnit.className = 'mboq-td';
    tdUnit.style.textAlign = 'center';
    const unitSel = document.createElement('select');
    unitSel.className = 'cell-unit-select';
    unitSel.setAttribute('aria-label', 'وحدة القياس');
    const emptyOpt = document.createElement('option');
    emptyOpt.value = '';
    emptyOpt.textContent = '— اختر —';
    unitSel.appendChild(emptyOpt);
    STANDARD_UNITS.forEach(function(uOpt) {{
      const opt = document.createElement('option');
      opt.value = uOpt;
      opt.textContent = uOpt;
      unitSel.appendChild(opt);
    }});
    const normUnitVal = normalizeUnitJs(item.unit);
    unitSel.value = STANDARD_UNITS.indexOf(normUnitVal) !== -1 ? normUnitVal : '';
    function syncUnitClass() {{
      const isEmpty = !unitSel.value;
      unitSel.classList.toggle('unit-empty', isEmpty);
      if (!isEmpty) unitSel.classList.remove('cell-invalid');
    }}
    syncUnitClass();
    unitSel.addEventListener('change', function() {{
      syncUnitClass();
      markDirty();
    }});
    tdUnit.appendChild(unitSel);

    // Col 6: unit_price (سعر الوحدة (ج.م))
    const tdPrice = document.createElement('td');
    tdPrice.className = 'mboq-td';
    const priceDiv = createEditableDiv('cell-price', formatPrice(item.unit_price), {{
      dir: 'ltr',
      singleLine: true,
      isPrice: true
    }});
    priceDiv.addEventListener('focus', function() {{
      const num = parsePrice(readCellText(priceDiv));
      priceDiv.textContent = num === 0 ? '0' : String(num);
      try {{
        const range = document.createRange();
        range.selectNodeContents(priceDiv);
        const sel = window.getSelection();
        sel.removeAllRanges();
        sel.addRange(range);
      }} catch (e) {{}}
    }});
    priceDiv.addEventListener('blur', function() {{
      const pVal = parsePrice(readCellText(priceDiv));
      priceDiv.textContent = formatPrice(pVal);
      if (pVal > 0) priceDiv.classList.remove('cell-invalid');
      persistDraft();
    }});
    tdPrice.appendChild(priceDiv);

    // Bind red X button -> NEVER delete silently; ALWAYS show centered confirmation modal
    delBtn.addEventListener('click', function() {{
      showDeleteRowModal(tr, readCellText(codeDiv), typeSel.value, readCellText(descDiv));
    }});

    tr.appendChild(tdCode);
    tr.appendChild(tdType);
    tr.appendChild(tdCat);
    tr.appendChild(tdDesc);
    tr.appendChild(tdUnit);
    tr.appendChild(tdPrice);
    return tr;
  }}

  function readParentTemplateName() {{
    try {{
      if (window.parent && window.parent.document) {{
        const pDoc = window.parent.document;
        let el = pDoc.querySelector('div[class*="st-key-' + cfg.name_widget_key + '"] input');
        if (!el) {{
          el = pDoc.querySelector('input[aria-label="📝 اسم القالب (Template Name):"]');
        }}
        if (el) return String(el.value || '').trim();
      }}
    }} catch (e) {{}}
    return null;
  }}

  function sendPayloadToParent(payloadObj) {{
    const jsonStr = JSON.stringify(payloadObj);
    try {{
      if (window.parent && window.parent.document) {{
        const pDoc = window.parent.document;
        const input = pDoc.querySelector('input[aria-label="' + cfg.sync_aria_lbl + '"]');
        if (input) {{
          const proto = (window.parent.HTMLInputElement || window.HTMLInputElement).prototype;
          const desc = Object.getOwnPropertyDescriptor(proto, 'value');
          if (desc && desc.set) {{
            desc.set.call(input, jsonStr);
          }} else {{
            input.value = jsonStr;
          }}
          if (input._valueTracker) {{
            input._valueTracker.setValue('');
          }}
          input.dispatchEvent(new Event('input', {{ bubbles: true }}));
          input.dispatchEvent(new Event('change', {{ bubbles: true }}));
          input.dispatchEvent(new KeyboardEvent('keydown', {{ bubbles: true, cancelable: true, key: 'Enter', code: 'Enter', keyCode: 13, which: 13 }}));
          input.dispatchEvent(new KeyboardEvent('keyup', {{ bubbles: true, cancelable: true, key: 'Enter', code: 'Enter', keyCode: 13, which: 13 }}));
          input.dispatchEvent(new Event('blur', {{ bubbles: true }}));
          return true;
        }}
      }}
    }} catch (err) {{}}
    return false;
  }}

  function getAppliedBatchStore() {{
    try {{
      const pWin = window.parent || window;
      if (!pWin.__ecpMasterBoqAppliedBatches) pWin.__ecpMasterBoqAppliedBatches = {{}};
      return pWin.__ecpMasterBoqAppliedBatches;
    }} catch (e) {{
      return null;
    }}
  }}

  function assignSequentialCodesJs(existingRows, incomingRows) {{
    const seqRe = /^([A-Za-z\\u0600-\\u06FF\\-_]*?)(\\d+)$/;
    const used = new Set();
    let maxNum = 0;
    let prefix = null;
    let padWidth = 0;
    let hasLeadZero = false;

    (existingRows || []).forEach(function(r) {{
      const c = String((r && r.code) || '').trim();
      if (!c) return;
      used.add(c.toLowerCase());
      const m = seqRe.exec(c);
      if (m) {{
        const pfx = m[1];
        const numStr = m[2];
        const numVal = parseInt(numStr, 10);
        if (numStr.length > 1 && numStr.charAt(0) === '0') {{
          hasLeadZero = true;
          padWidth = Math.max(padWidth, numStr.length);
        }}
        if (prefix === null || numVal >= maxNum) {{
          maxNum = numVal;
          prefix = pfx;
        }}
      }}
    }});
    if (prefix === null) {{
      prefix = 'C-';
      maxNum = 0;
    }}
    function nextSeq() {{
      while (true) {{
        maxNum += 1;
        let numTxt = String(maxNum);
        if (hasLeadZero && padWidth > 0) {{
          while (numTxt.length < padWidth) numTxt = '0' + numTxt;
        }}
        const cand = prefix + numTxt;
        if (!used.has(cand.toLowerCase())) {{
          used.add(cand.toLowerCase());
          return cand;
        }}
      }}
    }}
    return (incomingRows || []).map(function(r) {{
      const copy = Object.assign({{}}, r);
      const rawC = String(copy.code || '').trim();
      if (!rawC || used.has(rawC.toLowerCase())) {{
        copy.code = nextSeq();
      }} else {{
        used.add(rawC.toLowerCase());
        copy.code = rawC;
        const m = seqRe.exec(rawC);
        if (m && m[1] === prefix) {{
          const numStr = m[2];
          if (numStr.length > 1 && numStr.charAt(0) === '0') {{
            hasLeadZero = true;
            padWidth = Math.max(padWidth, numStr.length);
          }}
          maxNum = Math.max(maxNum, parseInt(numStr, 10));
        }}
      }}
      return copy;
    }});
  }}

  // Hydrate initial rows (preferring unsaved draft for same template/version if present)
  const draftStore = getDraftStore();
  let startRows = cfg.items.slice();
  if (draftStore && Array.isArray(draftStore[cfg.draft_key])) {{
    startRows = draftStore[cfg.draft_key].slice();
    isDirty = true;
    dirtyPill.classList.add('visible');
  }}

  // Merge newly imported Excel batch once (deduped by batch_id) with sequential code collision guard
  let importedFirstIdx = -1;
  if (cfg.imported_batch && cfg.imported_batch.batch_id && Array.isArray(cfg.imported_batch.rows) && cfg.imported_batch.rows.length > 0) {{
    const appliedStore = getAppliedBatchStore();
    const bId = String(cfg.imported_batch.batch_id);
    if (!appliedStore || !appliedStore[bId]) {{
      if (appliedStore) appliedStore[bId] = true;
      const isSingleEmptyStarter = (
        startRows.length === 1 &&
        !String(startRows[0].category || '').trim() &&
        !String(startRows[0].description || '').trim() &&
        parsePrice(startRows[0].unit_price) === 0
      );
      if (isSingleEmptyStarter) {{
        importedFirstIdx = 0;
        startRows = assignSequentialCodesJs([], cfg.imported_batch.rows);
      }} else {{
        importedFirstIdx = startRows.length;
        const sequencedBatch = assignSequentialCodesJs(startRows, cfg.imported_batch.rows);
        startRows = startRows.concat(sequencedBatch);
      }}
      isDirty = true;
      dirtyPill.classList.add('visible');
    }}
  }}

  startRows.forEach(function(it) {{
    tbody.appendChild(createRowElement(it));
  }});
  applyScopeFilter();
  runLiveValidationCheck();
  if (importedFirstIdx >= 0) {{
    persistDraft();
    const allTrs = tbody.querySelectorAll('tr.mboq-row');
    if (allTrs[importedFirstIdx]) {{
      setTimeout(function() {{
        try {{ allTrs[importedFirstIdx].scrollIntoView({{ behavior: 'smooth', block: 'start' }}); }} catch (e) {{}}
      }}, 80);
    }}
  }}

  addBtn.addEventListener('click', function() {{
    const curRows = collectAllRows();
    const nextCode = assignSequentialCodesJs(curRows, [{{ code: '' }}])[0].code;
    const defaultNewType = (ACTIVE_FILTER !== 'all' && ITEM_TYPE_OPTIONS.indexOf(ACTIVE_FILTER) !== -1)
      ? ACTIVE_FILTER
      : DEFAULT_NEW_ITEM_TYPE;
    const newRow = createRowElement({{
      code: nextCode,
      item_type: defaultNewType,
      category: '',
      description: '',
      unit: '',
      unit_price: 0.0
    }});
    tbody.appendChild(newRow);
    applyScopeFilter();
    markDirty();
    scrollEl.scrollTop = scrollEl.scrollHeight;
    const catTarget = newRow.querySelector('.cell-category');
    if (catTarget) catTarget.focus();
  }});

  function playIncompleteWarnBeep() {{
    try {{
      const pWin = window.parent || window;
      const AudioCtx = pWin.AudioContext || pWin.webkitAudioContext || window.AudioContext || window.webkitAudioContext;
      if (!AudioCtx) return;
      const ctx = new AudioCtx();
      if (ctx.state === 'suspended') ctx.resume();
      const now = ctx.currentTime;
      const tones = [880.0, 620.0];
      tones.forEach(function(freq, idx) {{
        const osc = ctx.createOscillator();
        const gain = ctx.createGain();
        osc.type = 'triangle';
        osc.frequency.setValueAtTime(freq, now + idx * 0.13);
        gain.gain.setValueAtTime(0.0001, now + idx * 0.13);
        gain.gain.linearRampToValueAtTime(0.24, now + idx * 0.13 + 0.015);
        gain.gain.exponentialRampToValueAtTime(0.0001, now + idx * 0.13 + 0.16);
        osc.connect(gain);
        gain.connect(ctx.destination);
        osc.start(now + idx * 0.13);
        osc.stop(now + idx * 0.13 + 0.17);
      }});
    }} catch (e) {{}}
  }}

  function showCenteredWarnBanner2s() {{
    let targetDoc = document;
    try {{
      if (window.parent && window.parent.document && window.parent.document.body) {{
        targetDoc = window.parent.document;
      }}
    }} catch (e) {{
      targetDoc = document;
    }}
    const STYLE_ID = 'boq-center-warn-2s-style';
    const BANNER_ID = 'boq-center-warn-2s-banner';
    const oldBanner = targetDoc.getElementById(BANNER_ID);
    if (oldBanner) oldBanner.remove();
    if (!targetDoc.getElementById(STYLE_ID)) {{
      const stEl = targetDoc.createElement('style');
      stEl.id = STYLE_ID;
      stEl.textContent = '@keyframes fadeOutWarn2s{{0%{{opacity:1;}}75%{{opacity:1;}}100%{{opacity:0;pointer-events:none;}}}}.boq-center-warn-banner{{position:fixed;top:50%;left:50%;transform:translate(-50%,-50%);z-index:999999;background-color:#fff3cd;color:#856404;border:2.5px solid #f59e0b;border-radius:10px;padding:16px 28px;font-size:18px;font-weight:800;line-height:1.5;text-align:center;direction:rtl;font-family:Segoe UI,Cairo,Tahoma,sans-serif;box-shadow:0 10px 28px rgba(245,158,11,0.35);animation:fadeOutWarn2s 2s forwards;pointer-events:none;}}';
      (targetDoc.head || targetDoc.documentElement).appendChild(stEl);
    }}
    const div = targetDoc.createElement('div');
    div.id = BANNER_ID;
    div.className = 'boq-center-warn-banner';
    div.textContent = '⚠️ ما زال هناك خانات فارغة أو حقول فارغة يجب أن يتم ملؤها';
    targetDoc.body.appendChild(div);
    setTimeout(function() {{
      try {{ if (div && div.parentNode) div.remove(); }} catch (e) {{}}
    }}, 2050);
  }}

  let lastSaveClickTs = 0;
  saveBtn.addEventListener('click', function() {{
    const nowTs = Date.now();
    if (nowTs - lastSaveClickTs < 500) return;
    if (!validateAllRowsBeforeSave(true)) {{
      playIncompleteWarnBeep();
      showCenteredWarnBanner2s();
      return;
    }}
    lastSaveClickTs = nowTs;
    const rows = collectAllRows();
    clearDraft();
    sendPayloadToParent({{
      action: 'save_master_template',
      selected_opt: cfg.selected_opt,
      is_new: false,
      live_name: cfg.template_title,
      items: rows,
      ts: nowTs
    }});
  }});
}})();
</script>
</body>
</html>"""


def trigger_master_boq_save_success(play_audio: bool = True) -> None:
    """
    Unified post-save trigger for ALL templates (Core & Custom/Additional).
    Stores a fresh nonce and defers `rendered_at` until the overlay actually renders
    so slow Streamlit reruns never eat into the 2-second display window and CSS
    animations always replay cleanly on back-to-back saves.
    """
    if st is None:
        return
    st.session_state["boq_save_feedback"] = {
        "created_at": time.time(),
        "rendered_at": None,
        "nonce": uuid.uuid4().hex[:8],
        "play_audio": bool(play_audio),
    }


def _play_master_warn_beep() -> None:
    """Play a distinct two-tone descending warning beep via Web Audio API for incomplete fields."""
    if st is None:
        return
    try:
        from modules.iframe_helper import render_html_iframe
        ts_nonce = int(time.time() * 1000)
        render_html_iframe(
            f"""
            <script>
            // master-warn-beep-{ts_nonce}
            (function() {{
                try {{
                    const pWin = window.parent || window;
                    const AudioCtx = pWin.AudioContext || pWin.webkitAudioContext || window.AudioContext || window.webkitAudioContext;
                    if (!AudioCtx) return;
                    const ctx = new AudioCtx();
                    if (ctx.state === 'suspended') ctx.resume();
                    const now = ctx.currentTime;
                    const notes = [880.0, 620.0];
                    notes.forEach(function(freq, idx) {{
                        const osc = ctx.createOscillator();
                        const gain = ctx.createGain();
                        osc.type = 'triangle';
                        osc.frequency.setValueAtTime(freq, now + idx * 0.13);
                        gain.gain.setValueAtTime(0.0001, now + idx * 0.13);
                        gain.gain.linearRampToValueAtTime(0.24, now + idx * 0.13 + 0.015);
                        gain.gain.exponentialRampToValueAtTime(0.0001, now + idx * 0.13 + 0.16);
                        osc.connect(gain);
                        gain.connect(ctx.destination);
                        osc.start(now + idx * 0.13);
                        osc.stop(now + idx * 0.13 + 0.17);
                    }});
                }} catch (e) {{}}
            }})();
            </script>
            """,
            height=1,
            width=1,
        )
    except Exception:
        pass


def trigger_master_boq_warn_incomplete(play_audio: bool = True) -> None:
    """Trigger 2-second centered amber warning overlay + audio alert for incomplete rows."""
    if st is None:
        return
    st.session_state["boq_warn_feedback"] = {
        "created_at": time.time(),
        "rendered_at": None,
        "nonce": uuid.uuid4().hex[:8],
        "play_audio": bool(play_audio),
    }


def trigger_master_boq_upload_success(play_audio: bool = True) -> None:
    """
    Unified post-Excel-upload trigger showing the 2-second centered green
    confirmation overlay (`✅ تم الرفع بنجاح`) with the exact same safe
    `rendered_at` + unique `nonce` mechanism.
    """
    if st is None:
        return
    st.session_state["boq_upload_feedback"] = {
        "created_at": time.time(),
        "rendered_at": None,
        "nonce": uuid.uuid4().hex[:8],
        "play_audio": bool(play_audio),
    }


# ═══════════════════════════════════════════════════════════════════════════════
#  5B. CORE ITEMS CALCULATION GUIDE REFERENCE MODAL (STRUCTURAL & FINISHING)
# ═══════════════════════════════════════════════════════════════════════════════

CORE_CALC_RULE_NOTICE_TEXT: str = (
    "ℹ️ تنويه هندسي: البنود الأساسية للإنشاءات والتشطيبات يتم حساب كمياتها تلقائياً وفق معادلات "
    "برمجية ثابتة من المبرمج ولا يمكن التغيير في طريقة حسابها، ويمكنك مراجعة تفاصيل معادلة حساب "
    "كل بند بالضغط على زر (📘 طريقة حساب البنود الأساسية إنشاءات وتشطيبات) أعلى الجدول."
)


def _build_core_calc_rule_notice_html(margin_top: str = "10px", margin_bottom: str = "10px") -> str:
    return (
        f'<div dir="rtl" style="'
        f'direction: rtl; text-align: right; unicode-bidi: plaintext; '
        f'background-color: #eff6ff; border: 1px solid #bfdbfe; '
        f'border-right: 4px solid #2563eb; color: #1e3a8a; '
        f'padding: 10px 16px; border-radius: 8px; '
        f'font-size: 14px; font-weight: 600; line-height: 1.75; '
        f'margin-top: {margin_top}; margin-bottom: {margin_bottom};">'
        f'{_html.escape(CORE_CALC_RULE_NOTICE_TEXT)}'
        f'</div>'
    )


_CORE_CALC_GUIDE_BY_SLOT: Dict[str, Dict[str, str]] = {
    # ── Module 1: البنود الأساسية للإنشاءات (STR-01 .. STR-10 / 1 .. 10) ──
    "STR-01": {
        "title": "أعمال الحفر الهندسي للقواعد في أي نوع تربة",
        "method": (
            "يحسب البرنامج الحجم (Volume - V) بمجموع المساحة (Area - A) لجميع القواعد المعتمدة "
            "(المنفصلة والمشتركة وقواعد الشدادات والشداد المائل) طبقاً لآخر أبعاد تصميمية، مع إضافة رفرفة "
            "الخرسانة العادية بمقدار 10 سم من كل جهة في الطول (Length - L) والعرض (Width - W) عند وجود "
            "خرسانة عادية، ثم الضرب في عمق الحفر (Foundation Depth - Df) المقاس من منسوب سطح الأرض "
            "الطبيعية (Natural Ground Level - NGL) حتى قاع التأسيس، ثم الضرب في معامل الزيادة (Quantity Factor)."
        ),
        "formula": "مجموع حاصل ضرب الطول المعدّل (Length - L) في العرض المعدّل (Width - W) في عمق الحفر (Depth - Df) في معامل الزيادة (Quantity Factor)",
    },
    "STR-02": {
        "title": "أعمال الردم بالرمل على طبقات (أسفل وأعلى سطح الأرض)",
        "method": (
            "يحسب البرنامج إجمالي الحجم (Volume - V) من جزأين: "
            "أولاً الردم أسفل سطح الأرض ويساوي إجمالي حجم الحفر (Volume - V) للقواعد وخنادق السملات مطروحاً منه "
            "حجم جميع الخرسانات المدفونة (القواعد المسلحة + العادية أسفل القواعد والسملات + السملات + رقاب الأعمدة). "
            "ثانياً الردم أعلى سطح الأرض ويساوي صافي المساحة (Net Area - A) للمبنى بعد خصم مسطح مباني قصة الرديم "
            "ومسطح قطاعات الأعمدة مضروباً في الارتفاع (Height - H) للردم أعلى سطح الأرض، ثم ضرب الإجمالي في معامل الزيادة (Quantity Factor)."
        ),
        "formula": "(حجم الحفر (Volume - V) − حجم الخرسانات المدفونة (Concrete Volume)) + (صافي المساحة (Net Area - A) × الارتفاع (Height - H)) × معامل الزيادة (Quantity Factor)",
    },
    "STR-03": {
        "title": "الخرسانة العادية أسفل القواعد والسملات والفرشات",
        "method": (
            "يحسب البرنامج الحجم (Volume - V) بمجموع ثلاثة مكونات هندسية: "
            "(1) الخرسانة العادية أسفل القواعد بضرب المساحة (Area - A) شاملة الرفرفة في السُمك (Thickness - t)، "
            "(2) الخرسانة العادية أسفل السملات بضرب الطول الصافي (Net Length - L) في العرض (Width - W) مضافاً إليه الرفرفة "
            "في السُمك (Thickness - t)، "
            "(3) الخرسانة العادية أسفل بلاطة الأرضية بضرب المساحة (Area - A) في السُمك (Thickness - t)، "
            "ثم ضرب المجموع الكلي في معامل الزيادة (Quantity Factor)."
        ),
        "formula": "(حجم عادية القواعد (Volume - V1) + حجم عادية السملات (Volume - V2) + حجم دكة الأرضية (Volume - V3)) × معامل الزيادة (Quantity Factor)",
    },
    "STR-04": {
        "title": "الخرسانة العادية بمسطح المبنى (والرصيف الخارجي عند تفعيله)",
        "method": (
            "يحسب البرنامج الحجم (Volume - V) لبلاطة الخرسانة العادية أعلى الردم بضرب المساحة (Area - A) "
            "لكامل مسطح المبنى (ومضافاً إليها مساحة الرصيف الخارجي حول المبنى عند تفعيل خيار الرصيف) في السُمك (Thickness - t) "
            "المعتمد للخرسانة العادية، ثم الضرب في معامل الزيادة (Quantity Factor)."
        ),
        "formula": "المساحة المعتمدة (Area - A) × السُمك (Thickness - t) × معامل الزيادة (Quantity Factor)",
    },
    "STR-05": {
        "title": "بلاطة الخرسانة المسلحة بمسطح المبنى (والرصيف الخارجي عند تفعيله)",
        "method": (
            "يحسب البرنامج الحجم (Volume - V) لبلاطة الأرضية المسلحة بضرب المساحة (Area - A) لكامل مسطح المبنى "
            "(ومضافاً إليها مساحة الرصيف الخارجي عند تفعيله) في السُمك (Thickness - t) المعتمد للبلاطة المسلحة، "
            "ثم الضرب في معامل الزيادة (Quantity Factor)."
        ),
        "formula": "المساحة المعتمدة (Area - A) × السُمك (Thickness - t) × معامل الزيادة (Quantity Factor)",
    },
    "STR-06": {
        "title": "الخرسانة المسلحة للقواعد والسملات والشدادات",
        "method": (
            "يحسب البرنامج الحجم (Volume - V) بمجموع حجوم الخرسانة المسلحة لجميع القواعد (المنفصلة والمشتركة وقواعد الشدادات "
            "وكمرات الشداد) بضرب الطول (Length - L) في العرض (Width - W) في السُمك (Thickness - t) لكل قاعدة، مضافاً إليه "
            "حجم السملات الأرضية محسوباً على الطول الصافي (Net Length - L) بين القواعد أو الأعمدة حسب منسوب السمل "
            "لمنع أي تداخل أو تكرار، ثم الضرب في معامل الزيادة (Quantity Factor)."
        ),
        "formula": "(مجموع حجوم القواعد (Footings Volume - V) + مجموع حجوم السملات بالطول الصافي (Ground Beams Volume - V)) × معامل الزيادة (Quantity Factor)",
    },
    "STR-07": {
        "title": "الخرسانة المسلحة للأسقف والكمرات",
        "method": (
            "يحسب البرنامج الحجم (Volume - V) بجمع حجم بلاطة السقف اللاكمرية الناتج من ضرب المساحة (Area - A) في السُمك (Thickness - t) "
            "مع حجم الكمرات الساقطة أو المدفونة الناتج من ضرب الطول (Length - L) في العرض (Width - W) في العمق الساقط (Drop Depth - d)، "
            "ثم الضرب في العدد (Count / No.) للأدوار المتكررة وفي معامل الزيادة (Quantity Factor)."
        ),
        "formula": "((مساحة السقف (Area - A) × السُمك (Thickness - t)) + حجم الكمرات (Beams Volume - V)) × عدد الأدوار (Count / No.) × معامل الزيادة (Quantity Factor)",
    },
    "STR-08": {
        "title": "الخرسانة المسلحة للأعمدة الإنشائية",
        "method": (
            "يحسب البرنامج الحجم (Volume - V) للأعمدة بجمع المساحة (Area - A) لقطاعات جميع الأعمدة المعتمدة بعد النمذجة "
            "والتعديل (العرض (Width - b) × السُمك (Thickness - t)) مضروبة في الارتفاع (Height - H) الكلي للعمود المقاس من أعلى "
            "القواعد المسلحة حتى بطنية السقف، ثم الضرب في معامل الزيادة (Quantity Factor)."
        ),
        "formula": "مجموع (عرض القطاع (Width - b) × طول القطاع (Thickness - t)) × الارتفاع الكلي (Height - H) × معامل الزيادة (Quantity Factor)",
    },
    "STR-09": {
        "title": "مباني الطوب الأسمنتي المصمت لقصية الرديم (تخانة 25 سم)",
        "method": (
            "يحسب البرنامج أولاً الحجم (Volume - V) لمباني قصية الرديم بضرب الطول الصافي (Net Length - L) بين أوجه الأعمدة "
            "في السُمك (Thickness - t) المعتمد (25 سم) في الارتفاع (Height - H) التلقائي حسب منسوب السمل، ثم يُقسم الحجم "
            "على حجم الطوبة الواحدة شاملة لحام المونة لإخراج العدد (Count / No.) الإجمالي للطوب مضروباً في معامل الزيادة (Quantity Factor)."
        ),
        "formula": "(الطول الصافي (Net Length - L) × السُمك (Thickness - t) × الارتفاع (Height - H)) ÷ حجم الطوبة بالمونة (Brick Volume) × معامل الزيادة (Quantity Factor)",
    },
    "STR-10": {
        "title": "عزل الرطوبة بالبيتومين للقواعد المسلحة والسملات وطوب قصية الرديم",
        "method": (
            "يحسب البرنامج إجمالي المساحة (Area - A) المعزولة بجمع أربعة أسطح ملامسة للتربة: "
            "(1) جوانب القواعد المسلحة (المحيط (Perimeter - P) × السُمك (Thickness - t))، "
            "(2) السطح العلوي للقواعد المسلحة (Area - A)، "
            "(3) جوانب السملات المسلحة من الاتجاهين (2 × الطول الصافي (Net Length - L) × الارتفاع (Height - H))، "
            "(4) جوانب طوب قصية الرديم من الاتجاهين (2 × الطول الصافي (Net Length - L) × الارتفاع (Height - H))، "
            "ثم الضرب في معامل الزيادة (Quantity Factor)."
        ),
        "formula": "(جوانب وسطح القواعد (Area - A1) + جوانب السملات (Area - A2) + جوانب قصية الرديم من الوجهين (Area - A3)) × معامل الزيادة (Quantity Factor)",
    },
    # ── Module 15: البنود الأساسية للتشطيبات (FIN-01 .. FIN-22 / 11 .. 32) ──
    "FIN-01": {
        "title": "مباني طوب أحمر تخانة نصف طوبة (12 سم)",
        "method": (
            "يحسب البرنامج إجمالي المساحة (Area - A) الصافية لجميع الحوائط المرسومة بسمك 12 سم بضرب الطول (Length - L) "
            "في الارتفاع (Height - H) لكل حائط بعد خصم الفتحات (Openings Deduction) للأبواب والشبابيك، مضافاً إليها "
            "مسطح دروة السطح (المحيط (Perimeter - P) × ارتفاع الدروة (Parapet Height - H)) عند اختيار الدروة نصف طوبة، "
            "ثم الضرب في معامل الزيادة (Quantity Factor)."
        ),
        "formula": "(مجموع (الطول (Length - L) × الارتفاع (Height - H) − خصم الفتحات (Openings Deduction)) + مساحة الدروة (Parapet Area - A)) × معامل الزيادة (Quantity Factor)",
    },
    "FIN-02": {
        "title": "مباني طوب أحمر تخانة طوبة كاملة (25 سم)",
        "method": (
            "يحسب البرنامج إجمالي الحجم (Volume - V) لجميع الحوائط المرسومة بسمك 25 سم بضرب صافي المساحة (Net Area - A) "
            "بعد خصم الفتحات (Openings Deduction) في السُمك (Thickness - t = 0.25 m)، مضافاً إليه حجم دروة السطح "
            "(مساحة الدروة (Area - A) × 0.25 م) عند اختيار الدروة طوبة كاملة، ثم الضرب في معامل الزيادة (Quantity Factor)."
        ),
        "formula": "(صافي مساحة حوائط 25 سم (Net Area - A) × السُمك (Thickness - t = 0.25 m) + حجم الدروة (Parapet Volume - V)) × معامل الزيادة (Quantity Factor)",
    },
    "FIN-03": {
        "title": "البياض والمحارة الداخلية للأسقف",
        "method": (
            "يحسب البرنامج المساحة (Area - A) لمحارة السقف بأخذ المساحة الكلية لمسطح المبنى (Building Area - A) مطروحاً منها "
            "مساحة فتحات المناور المعتمدة بالمسقط (Shafts Deduction - A)، ثم الضرب في معامل الزيادة (Quantity Factor)."
        ),
        "formula": "(مسطح المبنى (Building Area - A) − مساحة المناور (Shafts Area - A)) × معامل الزيادة (Quantity Factor)",
    },
    "FIN-04": {
        "title": "الدهانات الداخلية للأسقف",
        "method": (
            "يحسب البرنامج المساحة (Area - A) لدهانات السقف بحيث تساوي تماماً صافي مسطح محارة السقف، أي مساحة المبنى الكلية "
            "(Building Area - A) مطروحاً منها مساحة المناور المعتمدة (Shafts Deduction - A)، ثم الضرب في معامل الزيادة (Quantity Factor)."
        ),
        "formula": "(مسطح المبنى (Building Area - A) − مساحة المناور (Shafts Area - A)) × معامل الزيادة (Quantity Factor)",
    },
    "FIN-05": {
        "title": "البياض والمحارة الداخلية للحوائط",
        "method": (
            "يحسب البرنامج المساحة (Area - A) الصافية لجميع أوجه الحوائط الداخلية المطلوب محارتها بضرب الطول (Length - L) "
            "في الارتفاع (Height - H) بعد تطبيق خصم الفتحات (Openings Deduction) وفق الأسلوب المختار (الكود المصري (ECP) بعدم "
            "خصم الفتحات ≤ 4 م² أو الحصر الصافي الكامل)، مع استبعاد مسطحات حوائط سيراميك الحمامات والمطابخ، ثم الضرب في معامل الزيادة (Quantity Factor)."
        ),
        "formula": "(مسطح أوجه الحوائط الداخلية (Area - A) − خصم الفتحات (Openings Deduction) − حوائط السيراميك (Ceramic Walls Area)) × معامل الزيادة (Quantity Factor)",
    },
    "FIN-06": {
        "title": "الدهانات الداخلية للحوائط",
        "method": (
            "يحسب البرنامج المساحة (Area - A) لدهانات الحوائط الداخلية بحيث تطابق تماماً صافي مسطح المحارة الداخلية للحوائط "
            "(Net Wall Plaster Area - A) بعد خصم الفتحات (Openings Deduction) واستبعاد حوائط السيراميك، مضروباً في معامل الزيادة (Quantity Factor)."
        ),
        "formula": "صافي مسطح محارة الحوائط الداخلية (Net Wall Plaster Area - A) × معامل الزيادة (Quantity Factor)",
    },
    "FIN-07": {
        "title": "البياض والمحارة الخارجية للواجهات والدروة من الجانبين",
        "method": (
            "يحسب البرنامج المساحة (Area - A) بضرب المحيط (Perimeter - P) الخارجي للمبنى في إجمالي الارتفاع (Total Height - H) "
            "المكوّن من ارتفاع الدور مضافاً إليه ضعف ارتفاع الدروة (2 × Parapet Height) لاحتساب الدروة من الوجهين الداخلي والخارجي، "
            "مطروحاً منه خصم الفتحات (Openings Deduction) بالواجهات الخارجية، ثم الضرب في معامل الزيادة (Quantity Factor)."
        ),
        "formula": "(المحيط الخارجي (Perimeter - P) × (ارتفاع الدور (Height - H) + 2 × ارتفاع الدروة (Parapet Height)) − خصم الفتحات (Openings Deduction)) × معامل الزيادة (Quantity Factor)",
    },
    "FIN-08": {
        "title": "الدهانات الخارجية للواجهات والدروة من الجانبين",
        "method": (
            "يحسب البرنامج المساحة (Area - A) لدهانات الواجهات الخارجية بحيث تساوي تماماً صافي مسطح المحارة الخارجية "
            "للواجهات والدروة من الجانبين (Net Facade Plaster Area - A) مضروباً في معامل الزيادة (Quantity Factor)."
        ),
        "formula": "صافي مسطح المحارة الخارجية للواجهات (Net Facade Plaster Area - A) × معامل الزيادة (Quantity Factor)",
    },
    "FIN-09": {
        "title": "سيراميك الأرضيات العام للوحدة",
        "method": (
            "يحسب البرنامج المساحة (Area - A) الصافية لأرضيات المبنى بأخذ كامل مسطح المبنى (Building Area - A) مطروحاً منه "
            "مجموع مساحات أرضيات الحمامات (Bathrooms Area) وأرضيات المطابخ (Kitchens Area) وفتحات المناور (Shafts Area)، "
            "ثم الضرب في معامل الزيادة (Quantity Factor)."
        ),
        "formula": "(مسطح المبنى (Building Area - A) − أرضيات الحمامات (Baths Area) − أرضيات المطابخ (Kitchens Area) − المناور (Shafts Area)) × معامل الزيادة (Quantity Factor)",
    },
    "FIN-10": {
        "title": "سيراميك أرضيات الحمامات",
        "method": (
            "يحسب البرنامج المساحة (Area - A) بجمع حاصل ضرب الطول (Length - L) في العرض (Width - W) لكل حيز حمام معتمد "
            "ومرسوم على المسقط الأفقي، ثم الضرب في معامل الزيادة (Quantity Factor)."
        ),
        "formula": "مجموع (الطول (Length - L) × العرض (Width - W)) لجميع الحمامات المعتمدة × معامل الزيادة (Quantity Factor)",
    },
    "FIN-11": {
        "title": "سيراميك أرضيات المطابخ",
        "method": (
            "يحسب البرنامج المساحة (Area - A) بجمع حاصل ضرب الطول (Length - L) في العرض (Width - W) لكل حيز مطبخ معتمد "
            "ومرسوم على المسقط الأفقي، ثم الضرب في معامل الزيادة (Quantity Factor)."
        ),
        "formula": "مجموع (الطول (Length - L) × العرض (Width - W)) لجميع المطابخ المعتمدة × معامل الزيادة (Quantity Factor)",
    },
    "FIN-12": {
        "title": "سيراميك حوائط الحمامات",
        "method": (
            "يحسب البرنامج المساحة (Area - A) بجمع حاصل ضرب المحيط (Perimeter - P) لحوائط كل حمام معتمد في الارتفاع (Height - H) "
            "المحدد لسيراميك الحوائط، مطروحاً منه خصم الفتحات (Openings Deduction) للأبواب والشبابيك الواقعة داخل حيز الحمام، "
            "ثم الضرب في معامل الزيادة (Quantity Factor)."
        ),
        "formula": "مجموع ((محيط الحمام (Perimeter - P) × ارتفاع السيراميك (Height - H)) − خصم الفتحات (Openings Deduction)) × معامل الزيادة (Quantity Factor)",
    },
    "FIN-13": {
        "title": "سيراميك حوائط المطابخ",
        "method": (
            "يحسب البرنامج المساحة (Area - A) بجمع حاصل ضرب المحيط (Perimeter - P) لحوائط كل مطبخ معتمد في الارتفاع (Height - H) "
            "المحدد لسيراميك الحوائط، مطروحاً منه خصم الفتحات (Openings Deduction) للأبواب والشبابيك الواقعة داخل حيز المطبخ، "
            "ثم الضرب في معامل الزيادة (Quantity Factor)."
        ),
        "formula": "مجموع ((محيط المطبخ (Perimeter - P) × ارتفاع السيراميك (Height - H)) − خصم الفتحات (Openings Deduction)) × معامل الزيادة (Quantity Factor)",
    },
    "FIN-14": {
        "title": "بلاط إنترلوك ملون للأرصفة الخارجية",
        "method": (
            "يحسب البرنامج المساحة (Area - A) لأرصفة الإنترلوك حول المبنى بضرب المحيط (Perimeter - P) الخارجي للمبنى "
            "في العرض (Width - W) المحدد للرصيف الخارجي في الإعدادات، ثم الضرب في معامل الزيادة (Quantity Factor)."
        ),
        "formula": "المحيط الخارجي للمبنى (Perimeter - P) × عرض الرصيف (Sidewalk Width - W) × معامل الزيادة (Quantity Factor)",
    },
    "FIN-15": {
        "title": "بردورة خرسانية مدهونة للأرصفة الخارجية",
        "method": (
            "يحسب البرنامج الطول (Length - L) الإجمالي لداير البردورة الخارجية بأخذ المحيط (Perimeter - P) الخارجي للمبنى "
            "مضافاً إليه (8 × عرض الرصيف (Sidewalk Width - W)) لاحتساب امتداد الأركان الأربعة للرصيف بالكامل، "
            "ثم الضرب في معامل الزيادة (Quantity Factor)."
        ),
        "formula": "(المحيط الخارجي للمبنى (Perimeter - P) + 8 × عرض الرصيف (Sidewalk Width - W)) × معامل الزيادة (Quantity Factor)",
    },
    "FIN-16": {
        "title": "العزل المائي للأسطح (لفائف بيتومينية 4 مم)",
        "method": (
            "يحسب البرنامج المساحة (Area - A) المعزولة مائياً بأخذ كامل مسطح سطح المبنى (Building Area - A) مطروحاً منه "
            "مساحة فتحات المناور المعتمدة بالمسقط (Shafts Deduction - A)، ثم الضرب في معامل الزيادة (Quantity Factor)."
        ),
        "formula": "(مسطح السطح (Building Area - A) − مساحة المناور (Shafts Area - A)) × معامل الزيادة (Quantity Factor)",
    },
    "FIN-17": {
        "title": "العزل الحراري للأسطح (ألواح بوليسترين مبثوق)",
        "method": (
            "يحسب البرنامج المساحة (Area - A) للعزل الحراري بأخذ كامل مسطح سطح المبنى (Building Area - A) مطروحاً منه "
            "مساحة فتحات المناور المعتمدة بالمسقط (Shafts Deduction - A)، ثم الضرب في معامل الزيادة (Quantity Factor)."
        ),
        "formula": "(مسطح السطح (Building Area - A) − مساحة المناور (Shafts Area - A)) × معامل الزيادة (Quantity Factor)",
    },
    "FIN-18": {
        "title": "خرسانة الميول للأسطح أسفل البلاط",
        "method": (
            "يحسب البرنامج المساحة (Area - A) لطبقة خرسانة الميول بأخذ مسطح سطح المبنى بدون الأرصفة (Building Area - A) "
            "مطروحاً منه مساحة فتحات المناور المعتمدة بالمسقط (Shafts Deduction - A)، ثم الضرب في معامل الزيادة (Quantity Factor)."
        ),
        "formula": "(مسطح السطح (Building Area - A) − مساحة المناور (Shafts Area - A)) × معامل الزيادة (Quantity Factor)",
    },
    "FIN-19": {
        "title": "بلاط موزايكو للأسطح (30 × 30 سم)",
        "method": (
            "يحسب البرنامج المساحة (Area - A) لبلاط الأسطح بأخذ كامل مسطح سطح المبنى (Building Area - A) مطروحاً منه "
            "مساحة فتحات المناور المعتمدة بالمسقط (Shafts Deduction - A)، ثم الضرب في معامل الزيادة (Quantity Factor)."
        ),
        "formula": "(مسطح السطح (Building Area - A) − مساحة المناور (Shafts Area - A)) × معامل الزيادة (Quantity Factor)",
    },
    "FIN-20": {
        "title": "شبابيك ألوميتال منزلقة بالزجاج",
        "method": (
            "يحسب البرنامج المساحة (Area - A) الإجمالية للشبابيك بجمع حاصل ضرب العرض (Width - W) في الارتفاع (Height - H) "
            "لكل شباك نشط مرسوم على حوائط المسقط الأفقي، ثم الضرب في معامل الزيادة (Quantity Factor)."
        ),
        "formula": "مجموع (عرض الشباك (Width - W) × ارتفاع الشباك (Height - H)) لجميع الشبابيك النشطة × معامل الزيادة (Quantity Factor)",
    },
    "FIN-21": {
        "title": "أبواب خشب للحمامات (عرض ≤ 80 سم)",
        "method": (
            "يحسب البرنامج العدد (Count / No.) بحصر إجمالي الأبواب النشطة المرسومة على المسقط الأفقي والتي يقل عرضها "
            "(Width - W) عن أو يساوي 80 سم (أبواب الحمامات)، ثم الضرب في معامل الزيادة (Quantity Factor)."
        ),
        "formula": "العدد الإجمالي للأبواب النشطة ذات العرض (Width - W ≤ 0.80 m) × معامل الزيادة (Quantity Factor)",
    },
    "FIN-22": {
        "title": "أبواب خشب للغرف والمدخل (عرض > 80 سم)",
        "method": (
            "يحسب البرنامج العدد (Count / No.) بحصر إجمالي الأبواب النشطة المرسومة على المسقط الأفقي والتي يزيد عرضها "
            "(Width - W) عن 80 سم (أبواب الغرف والمدخل الرئيسي)، ثم الضرب في معامل الزيادة (Quantity Factor)."
        ),
        "formula": "العدد الإجمالي للأبواب النشطة ذات العرض (Width - W > 0.80 m) × معامل الزيادة (Quantity Factor)",
    },
}


def _resolve_core_slot_code(item: Dict[str, Any]) -> Optional[str]:
    """Map a Master BOQ item (`code` / `item_type`) to its deterministic `STR-xx` or `FIN-xx` slot if applicable."""
    code_raw = str(item.get("code") or "").strip()
    code_u = code_raw.upper()
    if code_u in _CORE_CALC_GUIDE_BY_SLOT:
        return code_u
    if code_raw.isdigit():
        idx = int(code_raw)
        if 1 <= idx <= 10:
            return f"STR-{idx:02d}"
        if 11 <= idx <= 32:
            return f"FIN-{idx - 10:02d}"
    return None


def get_core_item_calc_explanation(item: Dict[str, Any], slot_hint: Optional[str] = None) -> Dict[str, str]:
    """
    Return the Arabic RTL engineering calculation guide (`title`, `method`, `formula`) for any
    core structural (`أساسي إنشاءات`) or core finishing (`أساسي تشطيبات`) item, with extensible
    keyword matching and unit-based fallback for newly added core items.
    """
    slot = slot_hint or _resolve_core_slot_code(item)
    if slot and slot in _CORE_CALC_GUIDE_BY_SLOT:
        return _CORE_CALC_GUIDE_BY_SLOT[slot]

    cat = str(item.get("category") or "").strip()
    desc = str(item.get("description") or "").strip()
    unit = normalize_standard_unit(item.get("unit"), allow_empty=True) or str(item.get("unit") or "").strip()
    hay = f"{cat} {desc}".lower()

    # Extensible keyword matching for newly added core items
    if any(k in hay for k in ("حديد", "تسليح", "rebar", "steel", "reinforcement")):
        return {
            "title": cat or "أعمال حديد التسليح",
            "method": (
                "يحسب البرنامج كمية حديد التسليح بالوزن بضرب العدد (Count / No.) للأسياخ في الطول (Length - L) "
                "لكل سيخ في وزن المتر الطولي (Unit Weight - kg/m) حسب القطر المعتمد (Diameter - Ø)، ثم التحويل "
                "للوحدة المطلوبة والضرب في معامل الزيادة (Quantity Factor)."
            ),
            "formula": "العدد (Count / No.) × طول السيخ (Length - L) × وزن المتر الطولي (Unit Weight - kg/m) × معامل الزيادة (Quantity Factor)",
        }
    if any(k in hay for k in ("hdpe", "عزل", "بيتومين", "waterproof", "bitumen", "membrane", "insumat")):
        return {
            "title": cat or "أعمال العزل والحماية",
            "method": (
                "يحسب البرنامج المساحة (Area - A) المعزولة بجمع مسطحات الأسطح أو الجوانب الملامسة (الطول (Length - L) "
                "× العرض (Width - W) أو المحيط (Perimeter - P) × الارتفاع (Height - H)) بعد خصم الفتحات (Openings Deduction) "
                "إن وُجدت، ثم الضرب في معامل الزيادة (Quantity Factor)."
            ),
            "formula": "(إجمالي المساحة المعزولة (Area - A) − خصم الفتحات (Openings Deduction)) × معامل الزيادة (Quantity Factor)",
        }
    if any(k in hay for k in ("حفر", "excavat")):
        return _CORE_CALC_GUIDE_BY_SLOT["STR-01"]
    if any(k in hay for k in ("ردم", "backfill", "fill")):
        return _CORE_CALC_GUIDE_BY_SLOT["STR-02"]
    if any(k in hay for k in ("محارة", "بياض", "plaster", "render")):
        return _CORE_CALC_GUIDE_BY_SLOT["FIN-05"]
    if any(k in hay for k in ("دهان", "paint", "grivyato")):
        return _CORE_CALC_GUIDE_BY_SLOT["FIN-06"]
    if any(k in hay for k in ("سيراميك", "بلاط", "ceramic", "tile")):
        return _CORE_CALC_GUIDE_BY_SLOT["FIN-09"]
    if any(k in hay for k in ("مباني", "طوب", "brick", "block", "masonry")):
        return _CORE_CALC_GUIDE_BY_SLOT["FIN-02" if unit == "m³" else "FIN-01"]

    # Clean automatic fallback driven by standardized unit
    if unit == "m³":
        return {
            "title": cat or "بند أساسي بالحجم",
            "method": (
                "يحسب البرنامج كمية هذا البند الأساسي بالحجم (Volume - V) تلقائياً من الأبعاد الهندسية المعتمدة "
                "بضرب الطول (Length - L) في العرض (Width - W) في الارتفاع أو السُمك (Height / Thickness - H / t) "
                "ثم الضرب في معامل الزيادة (Quantity Factor)."
            ),
            "formula": "الطول (Length - L) × العرض (Width - W) × الارتفاع أو السُمك (Height / Thickness - H / t) × معامل الزيادة (Quantity Factor)",
        }
    if unit == "m²":
        return {
            "title": cat or "بند أساسي بالمسطح",
            "method": (
                "يحسب البرنامج كمية هذا البند الأساسي بالمساحة (Area - A) تلقائياً من المسقط الهندسي بضرب "
                "الطول (Length - L) في العرض أو الارتفاع (Width / Height - W / H) بعد خصم الفتحات (Openings Deduction) "
                "إن وُجدت، ثم الضرب في معامل الزيادة (Quantity Factor)."
            ),
            "formula": "(الطول (Length - L) × العرض أو الارتفاع (Width / Height - W / H) − خصم الفتحات (Openings Deduction)) × معامل الزيادة (Quantity Factor)",
        }
    if unit == "L.M":
        return {
            "title": cat or "بند أساسي بالمتر الطولي",
            "method": (
                "يحسب البرنامج كمية هذا البند الأساسي بقياس الطول (Length - L) أو المحيط (Perimeter - P) الإجمالي "
                "للعنصر مباشرة من الأبعاد المعتمدة بالمسقط، ثم الضرب في معامل الزيادة (Quantity Factor)."
            ),
            "formula": "مجموع الأطوال أو المحيط (Length / Perimeter - L / P) × معامل الزيادة (Quantity Factor)",
        }
    if unit == "No.":
        return {
            "title": cat or "بند أساسي بالعدد",
            "method": (
                "يحسب البرنامج كمية هذا البند الأساسي بحصر العدد (Count / No.) الإجمالي للعناصر النشطة المعتمدة "
                "على اللوحات والرسومات التصميمية، ثم الضرب في معامل الزيادة (Quantity Factor)."
            ),
            "formula": "العدد الإجمالي للعناصر المعتمدة (Count / No.) × معامل الزيادة (Quantity Factor)",
        }
    return {
        "title": cat or "بند أساسي مقطوعية",
        "method": (
            "يحسب البرنامج هذا البند الأساسي ككمية مقطوعية (Lump Sum - Lot) أو وفق المدخلات الهندسية الثابتة "
            "المعتمدة في محرك الحساب الخاص بالموديول، مضروباً في معامل الزيادة (Quantity Factor)."
        ),
        "formula": "الكمية المقطوعية المعتمدة (Lump Sum - Lot) × معامل الزيادة (Quantity Factor)",
    }


def _build_core_calc_guide_cards_html(core_items: List[Dict[str, Any]]) -> str:
    """Render scannable, strictly RTL HTML cards separated by prominent horizontal dividers."""
    if not core_items:
        return (
            '<div dir="rtl" style="direction:rtl;text-align:right;padding:18px;border-radius:10px;'
            'background:#1e293b;color:#cbd5e1;font-weight:700;">'
            'لا توجد بنود أساسية مطابقة للتصفية الحالية في المخزن المركزي.'
            '</div>'
        )

    cards: List[str] = []
    total = len(core_items)
    for idx, it in enumerate(core_items, start=1):
        code_txt = _html.escape(str(it.get("code") or str(idx)).strip())
        itype_raw = str(it.get("item_type") or "").strip()
        itype_txt = _html.escape(itype_raw)
        cat_txt = _html.escape(str(it.get("category") or "—").strip())
        desc_txt = _html.escape(str(it.get("description") or "—").strip())
        unit_raw = normalize_standard_unit(it.get("unit"), allow_empty=True) or str(it.get("unit") or "—").strip()
        unit_txt = _html.escape(unit_raw)

        guide = get_core_item_calc_explanation(it)
        title_txt = _html.escape(str(guide.get("title") or cat_txt))
        method_txt = _html.escape(str(guide.get("method") or ""))
        formula_txt = _html.escape(str(guide.get("formula") or ""))

        is_str = itype_raw == ITEM_TYPE_CORE_STR
        badge_bg = "rgba(37, 99, 235, 0.22)" if is_str else "rgba(5, 150, 105, 0.22)"
        badge_bd = "#3b82f6" if is_str else "#10b981"
        badge_fg = "#93c5fd" if is_str else "#6ee7b7"

        card_html = (
            f'<div dir="rtl" style="'
            f'direction: rtl; text-align: right; unicode-bidi: plaintext; '
            f'background: rgba(15, 23, 42, 0.78); border: 1px solid rgba(148, 163, 184, 0.28); '
            f'border-right: 4px solid {badge_bd}; border-radius: 10px; '
            f'padding: 14px 16px; color: #f8fafc; line-height: 1.8;">'
            f'  <div style="display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:8px;margin-bottom:8px;">'
            f'    <div style="display:flex;align-items:center;flex-wrap:wrap;gap:6px;">'
            f'      <span style="padding:2px 10px;border-radius:6px;background:#1e293b;border:1px solid #fb923c;color:#fed7aa;font-weight:900;font-size:0.84rem;">كود البند: ({code_txt})</span>'
            f'      <span style="padding:2px 10px;border-radius:999px;background:{badge_bg};border:1px solid {badge_bd};color:{badge_fg};font-weight:800;font-size:0.82rem;">{itype_txt}</span>'
            f'      <span style="padding:2px 10px;border-radius:6px;background:rgba(245,158,11,0.16);border:1px solid rgba(251,191,36,0.45);color:#fde68a;font-weight:800;font-size:0.82rem;">التصنيف: {cat_txt}</span>'
            f'    </div>'
            f'    <span style="padding:2px 10px;border-radius:6px;background:rgba(56,189,248,0.16);border:1px solid rgba(56,189,248,0.45);color:#7dd3fc;font-weight:900;font-size:0.84rem;">وحدة القياس: ({unit_txt})</span>'
            f'  </div>'
            f'  <div style="font-size:0.96rem;font-weight:900;color:#fbbf24;margin-bottom:6px;">'
            f'    {idx}. {title_txt}'
            f'  </div>'
            f'  <div style="font-size:0.84rem;color:#cbd5e1;background:rgba(30,41,59,0.72);border:1px solid rgba(148,163,184,0.22);border-radius:6px;padding:7px 10px;margin-bottom:10px;direction:rtl;text-align:right;unicode-bidi:plaintext;">'
            f'    <b style="color:#94a3b8;">توصيف البند الهندسي:</b> ({desc_txt})'
            f'  </div>'
            f'  <div style="font-size:0.92rem;color:#f1f5f9;margin-bottom:8px;direction:rtl;text-align:right;unicode-bidi:plaintext;">'
            f'    <b style="color:#38bdf8;">📐 طريقة الحساب البرمجية:</b> {method_txt}'
            f'  </div>'
            f'  <div style="font-size:0.86rem;font-weight:700;color:#bbf7d0;background:rgba(6,78,59,0.38);border:1px solid rgba(52,211,153,0.40);border-radius:6px;padding:7px 11px;direction:rtl;text-align:right;unicode-bidi:plaintext;">'
            f'    <b style="color:#34d399;">🧮 المعادلة الهندسية:</b> {formula_txt}'
            f'  </div>'
            f'</div>'
        )
        cards.append(card_html)
        if idx < total:
            cards.append('<hr style="border: 0; border-top: 2px solid #cbd5e1; margin: 18px 0;">')

    return "".join(cards)


def _render_core_calc_guide_dialog_body(module_key: str) -> None:
    """Body of the centered reference modal showing core structural & finishing calculation methods."""
    if st is None:
        return
    # Pinned header notice inside the modal
    st.markdown(_build_core_calc_rule_notice_html(margin_top="0px", margin_bottom="12px"), unsafe_allow_html=True)

    all_items = _get_core_master_items()
    core_items = [
        it for it in all_items
        if str(it.get("item_type") or "").strip() in (ITEM_TYPE_CORE_STR, ITEM_TYPE_CORE_FIN)
    ]
    str_cnt = sum(1 for it in core_items if str(it.get("item_type") or "").strip() == ITEM_TYPE_CORE_STR)
    fin_cnt = sum(1 for it in core_items if str(it.get("item_type") or "").strip() == ITEM_TYPE_CORE_FIN)

    opt_all = f"الكل ({len(core_items)})"
    opt_str = f"{ITEM_TYPE_CORE_STR} ({str_cnt})"
    opt_fin = f"{ITEM_TYPE_CORE_FIN} ({fin_cnt})"

    chosen_filter = st.radio(
        "تصفية البنود الأساسية:",
        options=[opt_all, opt_str, opt_fin],
        horizontal=True,
        key=f"_{module_key}_core_calc_guide_modal_filter",
        label_visibility="collapsed",
    )
    if chosen_filter == opt_str:
        visible_items = [it for it in core_items if str(it.get("item_type") or "").strip() == ITEM_TYPE_CORE_STR]
    elif chosen_filter == opt_fin:
        visible_items = [it for it in core_items if str(it.get("item_type") or "").strip() == ITEM_TYPE_CORE_FIN]
    else:
        visible_items = core_items

    st.markdown(
        f'<div style="max-height:58vh;overflow-y:auto;padding-left:6px;">'
        f'{_build_core_calc_guide_cards_html(visible_items)}'
        f'</div>',
        unsafe_allow_html=True,
    )

    st.markdown("<div style='margin-top:14px;'></div>", unsafe_allow_html=True)
    if st.button(
        "إغلاق",
        key=f"_{module_key}_btn_close_core_calc_guide_modal",
        type="primary",
        use_container_width=True,
    ):
        st.session_state[f"_{module_key}_keep_master_expander_open"] = True
        st.rerun()


if st is not None and hasattr(st, "dialog"):
    @st.dialog("📘 طريقة حساب البنود الأساسية إنشاءات وتشطيبات", width="large")
    def _open_core_calc_guide_dialog(module_key: str) -> None:
        _render_core_calc_guide_dialog_body(module_key)
else:
    def _open_core_calc_guide_dialog(module_key: str) -> None:
        _render_core_calc_guide_dialog_body(module_key)


IMPORTANT_NOTICE_MODAL_TEXT: str = (
    "البنود الأساسية للإنشاءات والتشطيبات يتم حساب كمياتها تلقائياً وفق معادلات برمجية ثابتة "
    "من المبرمج ولا يمكن التغيير في طريقة حسابها، ويمكنك مراجعة تفاصيل معادلة حساب كل بند "
    "بالضغط على زر (📘 طريقة حساب البنود الأساسية إنشاءات وتشطيبات)."
)


def _render_important_notice_dialog_body(module_key: str) -> None:
    """Centered modal displaying the fixed programmed calculation rule notice in warm amber/ivory styling."""
    if st is None:
        return
    close_btn_key = f"_{module_key}_btn_close_important_notice_modal"
    st.markdown(
        f"""
        <style>
        div[role="dialog"]:has(div[class*="st-key-{close_btn_key}"]) {{
          background: linear-gradient(180deg, #fffdf5 0%, #fef9e7 100%) !important;
          border: 2px solid #d97706 !important;
          border-radius: 14px !important;
        }}
        div[role="dialog"]:has(div[class*="st-key-{close_btn_key}"]) header,
        div[role="dialog"]:has(div[class*="st-key-{close_btn_key}"]) [data-testid="stDialogHeader"],
        div[role="dialog"]:has(div[class*="st-key-{close_btn_key}"]) h1,
        div[role="dialog"]:has(div[class*="st-key-{close_btn_key}"]) h2,
        div[role="dialog"]:has(div[class*="st-key-{close_btn_key}"]) h3 {{
          color: #92400e !important;
          font-weight: 800 !important;
        }}
        div[class*="st-key-{close_btn_key}"] button {{
          background-color: #dc3545 !important;
          color: #ffffff !important;
          border: 2px solid #b02a37 !important;
          border-radius: 8px !important;
          font-weight: 800 !important;
          font-size: 15px !important;
        }}
        div[class*="st-key-{close_btn_key}"] button p,
        div[class*="st-key-{close_btn_key}"] button span {{
          color: #ffffff !important;
          font-weight: 800 !important;
        }}
        div[class*="st-key-{close_btn_key}"] button:hover {{
          background-color: #c82333 !important;
          border-color: #a71d2a !important;
        }}
        </style>
        <div dir="rtl" style="
            direction: rtl;
            text-align: right;
            unicode-bidi: plaintext;
            background: linear-gradient(135deg, #fffbeb 0%, #fef3c7 100%);
            border: 2px solid #d97706;
            border-right: 6px solid #b45309;
            border-radius: 12px;
            padding: 18px 22px;
            margin: 8px 0 16px 0;
            box-shadow: 0 6px 18px rgba(180, 83, 9, 0.14);
        ">
            <div style="
                color: #92400e;
                font-size: 18px;
                font-weight: 800;
                margin-bottom: 10px;
                display: flex;
                align-items: center;
                gap: 8px;
            ">
                <span>⚠️</span>
                <span>قاعدة احتساب البنود الأساسية في المخزن المركزي</span>
            </div>
            <p style="
                color: #451a03;
                font-size: 16px;
                font-weight: 600;
                line-height: 1.85;
                margin: 0;
            ">
                البنود الأساسية للإنشاءات والتشطيبات يتم حساب كمياتها تلقائياً وفق
                <span style="color: #1e3a8a; font-weight: 800;">معادلات برمجية ثابتة من المبرمج</span>
                ولا يمكن التغيير في طريقة حسابها، ويمكنك مراجعة تفاصيل معادلة حساب كل بند بالضغط على زر
                <span style="
                    background-color: #dbeafe;
                    color: #1e40af;
                    padding: 2px 8px;
                    border-radius: 6px;
                    font-weight: 800;
                ">(📘 طريقة حساب البنود الأساسية إنشاءات وتشطيبات)</span>.
            </p>
        </div>
        """,
        unsafe_allow_html=True,
    )
    if st.button(
        "إغلاق",
        key=close_btn_key,
        type="primary",
        use_container_width=True,
    ):
        st.session_state[f"_{module_key}_keep_master_expander_open"] = True
        st.rerun()


if st is not None and hasattr(st, "dialog"):
    @st.dialog("ℹ️ تنويه هام")
    def _open_important_notice_dialog(module_key: str) -> None:
        _render_important_notice_dialog_body(module_key)
else:
    def _open_important_notice_dialog(module_key: str) -> None:
        _render_important_notice_dialog_body(module_key)


def render_master_template_manager_ui(
    module_key: str,
    default_category_hint: str = "",
    on_apply_callback: Optional[Callable[[str, Dict[str, Any], str], Tuple[bool, str]]] = None,
) -> Dict[str, Any]:
    """
    Unified Streamlit UI component rendered inside a collapsed
    `st.expander("⚙️ إدارة القوالب والأسعار المركزية (Master BOQ Store)", expanded=False)`
    in BOTH Module 1 and Module 15.

    All widget keys are prefixed with `module_key` (`mod1_` / `mod15_`) to guarantee
    zero Streamlit duplicate key collisions across modules.
    """
    if st is None:
        return load_master_templates()

    # Always auto-load & sync st.session_state["master_templates"] on every render
    store = load_master_templates()
    templates: Dict[str, Dict[str, Any]] = store.get("templates", {})

    keep_open_key = f"_{module_key}_keep_master_boq_exp_open"
    sync_aria_lbl = f"{module_key}_master_boq_sync_payload"
    sync_input_key = f"{module_key}_master_boq_sync_input"
    queued_sync_key = f"_{module_key}_master_boq_queued_payload"
    last_ts_key = f"_{module_key}_master_boq_last_save_ts"

    # ── Top-Level Unconditional 2-Second Centered Green Save Confirmation Overlay ──
    # Rendered outside all conditional/template branches so Core & Custom/Additional
    # templates always display the confirmation banner cleanly.
    save_fb = st.session_state.get("boq_save_feedback")
    is_recent_save = False
    if isinstance(save_fb, dict) and save_fb:
        now_t = time.time()
        created_at = float(save_fb.get("created_at", 0.0) or 0.0)
        rendered_at = save_fb.get("rendered_at")
        if rendered_at is None and created_at > 0.0 and (now_t - created_at) < 30.0:
            rendered_at = now_t
            save_fb["rendered_at"] = rendered_at
        rendered_at_f = float(rendered_at or 0.0)
        elapsed = now_t - rendered_at_f if rendered_at_f > 0.0 else 999.0
        if rendered_at_f > 0.0 and elapsed < 2.0:
            is_recent_save = True
            nonce = re.sub(r"[^A-Za-z0-9_]", "", str(save_fb.get("nonce") or "1")) or "1"
            st.markdown(
                f"""
                <style>
                @keyframes fadeOut2s_{nonce} {{
                  0% {{ opacity: 1; }}
                  75% {{ opacity: 1; }}
                  100% {{ opacity: 0; pointer-events: none; }}
                }}
                .boq-center-save-banner.boq-save-{nonce} {{
                  position: fixed;
                  top: 50%;
                  left: 50%;
                  transform: translate(-50%, -50%);
                  z-index: 999999;
                  background-color: #d4edda;
                  color: #155724;
                  border: 2px solid #28a745;
                  border-radius: 10px;
                  padding: 16px 28px;
                  font-size: 18px;
                  font-weight: 700;
                  line-height: 1.5;
                  text-align: center;
                  direction: rtl;
                  box-shadow: 0 8px 24px rgba(0, 0, 0, 0.2);
                  animation: fadeOut2s_{nonce} 2s forwards;
                }}
                </style>
                <div class="boq-center-save-banner boq-save-{nonce}" data-save-nonce="{nonce}">
                  ✅ تم الحفظ في المخزن المركزي
                </div>
                """,
                unsafe_allow_html=True,
            )
            if save_fb.get("play_audio"):
                _play_master_save_chime()
                save_fb["play_audio"] = False
        else:
            st.session_state.pop("boq_save_feedback", None)

    # ── Top-Level Unconditional 2-Second Centered Green Excel Upload Success Overlay ──
    upload_fb = st.session_state.get("boq_upload_feedback")
    is_recent_upload = False
    if isinstance(upload_fb, dict) and upload_fb:
        now_u = time.time()
        u_created = float(upload_fb.get("created_at", 0.0) or 0.0)
        u_rendered = upload_fb.get("rendered_at")
        if u_rendered is None and u_created > 0.0 and (now_u - u_created) < 30.0:
            u_rendered = now_u
            upload_fb["rendered_at"] = u_rendered
        u_rendered_f = float(u_rendered or 0.0)
        u_elapsed = now_u - u_rendered_f if u_rendered_f > 0.0 else 999.0
        if u_rendered_f > 0.0 and u_elapsed < 2.0:
            is_recent_upload = True
            u_nonce = re.sub(r"[^A-Za-z0-9_]", "", str(upload_fb.get("nonce") or "u1")) or "u1"
            st.markdown(
                f"""
                <style>
                @keyframes fadeOutUpload2s_{u_nonce} {{
                  0% {{ opacity: 1; }}
                  75% {{ opacity: 1; }}
                  100% {{ opacity: 0; pointer-events: none; }}
                }}
                .boq-center-upload-banner.boq-up-{u_nonce} {{
                  position: fixed;
                  top: 50%;
                  left: 50%;
                  transform: translate(-50%, -50%);
                  z-index: 999999;
                  background-color: #d4edda;
                  color: #155724;
                  border: 2px solid #28a745;
                  border-radius: 10px;
                  padding: 16px 28px;
                  font-size: 18px;
                  font-weight: 700;
                  line-height: 1.5;
                  text-align: center;
                  direction: rtl;
                  box-shadow: 0 8px 24px rgba(0, 0, 0, 0.2);
                  animation: fadeOutUpload2s_{u_nonce} 2s forwards;
                }}
                </style>
                <div class="boq-center-upload-banner boq-up-{u_nonce}" data-upload-nonce="{u_nonce}">
                  ✅ تم الرفع بنجاح
                </div>
                """,
                unsafe_allow_html=True,
            )
            if upload_fb.get("play_audio"):
                _play_master_save_chime()
                upload_fb["play_audio"] = False
        else:
            st.session_state.pop("boq_upload_feedback", None)

    # ── Top-Level Unconditional 2-Second Centered Amber Incomplete-Data Warning Overlay ──
    warn_fb = st.session_state.get("boq_warn_feedback")
    is_recent_warn = False
    if isinstance(warn_fb, dict) and warn_fb:
        now_w = time.time()
        w_created = float(warn_fb.get("created_at", 0.0) or 0.0)
        w_rendered = warn_fb.get("rendered_at")
        if w_rendered is None and w_created > 0.0 and (now_w - w_created) < 30.0:
            w_rendered = now_w
            warn_fb["rendered_at"] = w_rendered
        w_rendered_f = float(w_rendered or 0.0)
        w_elapsed = now_w - w_rendered_f if w_rendered_f > 0.0 else 999.0
        if w_rendered_f > 0.0 and w_elapsed < 2.0:
            is_recent_warn = True
            w_nonce = re.sub(r"[^A-Za-z0-9_]", "", str(warn_fb.get("nonce") or "w1")) or "w1"
            st.markdown(
                f"""
                <style>
                @keyframes fadeOutWarn2s_{w_nonce} {{
                  0% {{ opacity: 1; }}
                  75% {{ opacity: 1; }}
                  100% {{ opacity: 0; pointer-events: none; }}
                }}
                .boq-center-warn-banner.boq-warn-{w_nonce} {{
                  position: fixed;
                  top: 50%;
                  left: 50%;
                  transform: translate(-50%, -50%);
                  z-index: 999999;
                  background-color: #fff3cd;
                  color: #856404;
                  border: 2.5px solid #f59e0b;
                  border-radius: 10px;
                  padding: 16px 28px;
                  font-size: 18px;
                  font-weight: 800;
                  line-height: 1.5;
                  text-align: center;
                  direction: rtl;
                  box-shadow: 0 10px 28px rgba(245, 158, 11, 0.35);
                  animation: fadeOutWarn2s_{w_nonce} 2s forwards;
                }}
                </style>
                <div class="boq-center-warn-banner boq-warn-{w_nonce}" data-warn-nonce="{w_nonce}">
                  ⚠️ ما زال هناك خانات فارغة أو حقول فارغة يجب أن يتم ملؤها
                </div>
                """,
                unsafe_allow_html=True,
            )
            if warn_fb.get("play_audio"):
                _play_master_warn_beep()
                warn_fb["play_audio"] = False
        else:
            st.session_state.pop("boq_warn_feedback", None)

    # ── Hidden sync bridge for the interactive Module-1-styled Master BOQ Store table ──
    st.markdown(
        f"""
        <style>
        div[data-testid="stElementContainer"]:has(input[aria-label="{sync_aria_lbl}"]),
        div[data-testid="element-container"]:has(input[aria-label="{sync_aria_lbl}"]),
        div[class*="st-key-{sync_input_key}"],
        div[data-testid="stTextInput"]:has(input[aria-label="{sync_aria_lbl}"]) {{
            position: fixed !important;
            top: -9999px !important;
            left: -9999px !important;
            width: 0px !important;
            height: 0px !important;
            min-width: 0px !important;
            min-height: 0px !important;
            margin: 0px !important;
            padding: 0px !important;
            opacity: 0 !important;
            pointer-events: none !important;
            z-index: -9999 !important;
            overflow: hidden !important;
        }}
        </style>
        """,
        unsafe_allow_html=True,
    )

    def _on_master_boq_sync_change():
        raw_val = str(st.session_state.get(sync_input_key, "") or "").strip()
        if raw_val:
            st.session_state[queued_sync_key] = raw_val
            st.session_state[sync_input_key] = ""

    _sync_live_val = st.text_input(
        sync_aria_lbl,
        value="",
        key=sync_input_key,
        on_change=_on_master_boq_sync_change,
        label_visibility="collapsed",
    )
    _active_sync_raw = st.session_state.pop(queued_sync_key, None) or _sync_live_val
    if _active_sync_raw:
        _sync_payload = None
        try:
            _sync_payload = json.loads(_active_sync_raw)
        except Exception:
            _sync_payload = None

        if isinstance(_sync_payload, dict) and _sync_payload.get("action") == "save_master_template":
            _ts_tok = str(_sync_payload.get("ts") or "")
            if _ts_tok and _ts_tok != st.session_state.get(last_ts_key):
                st.session_state[last_ts_key] = _ts_tok
                st.session_state["master_tpl_audio_enabled"] = True

                _meta_keys = st.session_state.get(f"_{module_key}_master_meta_keys", {})
                _raw_scope = normalize_template_scope(st.session_state.get(_meta_keys.get("scope_key", ""), "all"))

                _incoming_items = _sync_payload.get("items") if isinstance(_sync_payload.get("items"), list) else []
                _validation_errors = validate_master_template_rows(_incoming_items)
                if _validation_errors:
                    st.session_state["master_boq_has_incomplete_rows"] = True
                    st.session_state[f"_{module_key}_master_incomplete_lock_details"] = {
                        "target_opt": CORE_TEMPLATE_ID,
                        "errors": _validation_errors,
                    }
                    st.session_state[keep_open_key] = True
                    st.session_state[f"_{module_key}_master_flash_error"] = (
                        "⚠️ يوجد بيانات ناقصة في الصفوف التالية — يجب استكمال جميع الحقول الإلزامية "
                        "(كود البند، نوع البند، التصنيف الرئيسي، توصيف البند الهندسي، وحدة القياس، سعر الوحدة > 0) "
                        "قبل الحفظ أو مغادرة الجدول:\n\n"
                        + "\n".join(f"- {err}" for err in _validation_errors)
                    )
                    trigger_master_boq_warn_incomplete(play_audio=True)
                    st.rerun()

                cleaned_rows: List[Dict[str, Any]] = []
                for r_idx, raw_r in enumerate(_incoming_items, start=1):
                    if not isinstance(raw_r, dict):
                        continue
                    raw_desc = str(raw_r.get("description") or "").strip()
                    raw_code = str(raw_r.get("code") or "").strip()
                    raw_cat = str(raw_r.get("category") or "").strip()
                    raw_unit = normalize_standard_unit(raw_r.get("unit"), allow_empty=True)
                    raw_type = normalize_item_type(
                        raw_r.get("item_type"),
                        code=raw_code,
                        category=raw_cat,
                        description=raw_desc,
                        default_item_type=ITEM_TYPE_ADD_STR,
                        scope_hint=_raw_scope,
                    )
                    sanitized = sanitize_template_item(
                        {
                            "code": raw_code or f"ITM-{r_idx:02d}",
                            "item_type": raw_type,
                            "category": raw_cat,
                            "description": raw_desc,
                            "unit": raw_unit,
                            "unit_price": raw_r.get("unit_price", 0.0),
                        },
                        default_item_type=ITEM_TYPE_ADD_STR,
                        scope_hint=_raw_scope,
                    )
                    if sanitized is not None:
                        cleaned_rows.append(sanitized)

                if not cleaned_rows:
                    st.session_state[keep_open_key] = True
                    st.session_state[f"_{module_key}_master_flash_warning"] = (
                        "⚠️ لا يمكن حفظ جدول فارغ؛ يرجى إدخال بند واحد على الأقل."
                    )
                    st.rerun()

                fresh_store = load_master_templates(force_reload=True)
                fresh_tpls = fresh_store.setdefault("templates", {})
                prev_tpl = fresh_tpls.get(CORE_TEMPLATE_ID, {})
                fresh_tpls[CORE_TEMPLATE_ID] = {
                    "name": CORE_TEMPLATE_NAME,
                    "is_default": True,
                    "scope": "all",
                    "source": str(prev_tpl.get("source") or CORE_TEMPLATE_SOURCE),
                    "items": cleaned_rows,
                }

                ok = save_master_templates(fresh_store)
                cur_ver = int(st.session_state.get(f"_{module_key}_master_editor_ver", 0))
                st.session_state[f"_{module_key}_master_editor_ver"] = cur_ver + 1
                st.session_state[keep_open_key] = True
                if ok:
                    st.session_state["master_boq_has_incomplete_rows"] = False
                    st.session_state.pop(f"_{module_key}_master_incomplete_lock_details", None)
                    trigger_master_boq_save_success(play_audio=True)
                else:
                    st.session_state[f"_{module_key}_master_flash_warning"] = (
                        "⚠️ تعذر الكتابة إلى ملف المخزن المركزي. تأكد من صلاحيات مجلد data/."
                    )
                st.rerun()

    lock_details_key = f"_{module_key}_master_incomplete_lock_details"
    is_incomplete_locked = bool(st.session_state.get("master_boq_has_incomplete_rows", False))
    keep_open_flag = bool(st.session_state.pop(keep_open_key, False))
    is_exp_open = is_recent_save or is_recent_upload or is_recent_warn or keep_open_flag or is_incomplete_locked

    # Keep a constant expander label and avoid stateful key/on_change collapse bugs on form submit
    expander_label = "⚙️ إدارة القوالب والأسعار المركزية (Master BOQ Store)"

    with st.expander(
        expander_label,
        expanded=is_exp_open,
    ):
        # ── Status banners from non-save actions (delete / apply / warnings / validation errors) ──
        flash_msg = st.session_state.pop(f"_{module_key}_master_flash_success", None)
        flash_warn = st.session_state.pop(f"_{module_key}_master_flash_warning", None)
        flash_err = st.session_state.pop(f"_{module_key}_master_flash_error", None)
        play_chime = bool(st.session_state.pop(f"_{module_key}_master_play_chime", False))
        if flash_msg:
            st.success(flash_msg)
            if play_chime:
                _play_master_save_chime()
        if flash_warn:
            st.warning(flash_warn)
        if flash_err:
            st.error(flash_err)

        if is_incomplete_locked:
            lock_info = st.session_state.get(lock_details_key)
            lock_err_list = lock_info.get("errors", []) if isinstance(lock_info, dict) else []
            lock_items_html = "".join(
                f"<li style='margin:3px 0;color:#fee2e2;font-size:0.86rem;font-weight:700;'>{_html.escape(e)}</li>"
                for e in lock_err_list[:8]
            )
            extra_more = (
                f"<li style='color:#fde68a;font-size:0.84rem;font-weight:700;'>... وعدد {len(lock_err_list) - 8} صفوف أخرى</li>"
                if len(lock_err_list) > 8
                else ""
            )
            st.markdown(
                f"""
                <style>
                @keyframes boqLockGlow {{
                  0%, 100% {{
                    box-shadow: 0 0 14px rgba(245, 158, 11, 0.45), 0 6px 20px rgba(220, 38, 38, 0.30);
                    border-color: #f59e0b;
                  }}
                  50% {{
                    box-shadow: 0 0 26px rgba(239, 68, 68, 0.72), 0 6px 24px rgba(245, 158, 11, 0.55);
                    border-color: #ef4444;
                  }}
                }}
                .boq-glowing-lock-banner {{
                  background: linear-gradient(135deg, rgba(127, 29, 29, 0.96) 0%, rgba(120, 53, 15, 0.92) 50%, rgba(69, 10, 10, 0.96) 100%);
                  border: 2.5px solid #f59e0b;
                  border-right: 6px solid #dc2626;
                  border-radius: 10px;
                  padding: 12px 16px;
                  margin-bottom: 12px;
                  color: #ffffff;
                  animation: boqLockGlow 1.5s ease-in-out infinite;
                }}
                </style>
                <div dir="rtl" class="boq-glowing-lock-banner">
                    <div style="font-weight:900;font-size:0.98rem;color:#fef08a;margin-bottom:6px;">
                        🔒 قفل الاستكمال نشط — ما زال هناك خانات أو حقول فارغة يجب ملؤها في جدول المخزن المركزي
                    </div>
                    <div style="font-size:0.88rem;font-weight:700;color:#fecaca;line-height:1.6;">
                        يجب استكمال جميع الحقول الإلزامية في كل صف (كود البند، نوع البند، التصنيف الرئيسي، توصيف البند الهندسي، وحدة القياس، سعر الوحدة &gt; 0) ثم الضغط على <b>«💾 حفظ في المخزن المركزي»</b> قبل مغادرة الجدول أو تطبيق البيانات.
                    </div>
                    {f'<ul style="margin:6px 0 0 0;padding-right:20px;">{lock_items_html}{extra_more}</ul>' if lock_items_html else ''}
                </div>
                """,
                unsafe_allow_html=True,
            )

        # ── Always Operate Directly on the Single Unified Master BOQ Repository ──
        selected_opt = CORE_TEMPLATE_ID
        cur_tpl: Dict[str, Any] = copy.deepcopy(templates.get(CORE_TEMPLATE_ID, {}))
        if not cur_tpl:
            cur_tpl = {
                "name": CORE_TEMPLATE_NAME,
                "is_default": True,
                "scope": "all",
                "source": CORE_TEMPLATE_SOURCE,
                "items": [],
            }
        cur_tpl["name"] = CORE_TEMPLATE_NAME
        cur_items_list = cur_tpl.get("items", []) if isinstance(cur_tpl.get("items"), list) else []
        core_item_count = len(cur_items_list)

        # Static Unified Master BOQ Header & Item Count Summary Strip
        st.markdown(
            f"""
            <div dir="rtl" style="
                background: linear-gradient(135deg, rgba(15, 23, 42, 0.92), rgba(30, 58, 138, 0.45));
                border: 1px solid rgba(56, 189, 248, 0.45);
                border-radius: 10px;
                padding: 10px 14px;
                margin-bottom: 12px;
                color: #e2e8f0;
                font-size: 0.90rem;
                line-height: 1.65;
            ">
                <div style="display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:8px;">
                    <b style="color:#38bdf8;font-size:0.96rem;">📋 {_html.escape(CORE_TEMPLATE_NAME)}</b>
                    <span style="padding:3px 10px;border-radius:999px;background:rgba(56,189,248,0.18);border:1px solid rgba(56,189,248,0.40);color:#7dd3fc;font-size:0.82rem;font-weight:800;">
                        {core_item_count} بند في المخزن المركزي
                    </span>
                </div>
                <div style="margin-top:4px;font-size:0.84rem;color:#cbd5e1;">
                    أي إضافة أو تعديل يُحفظ هنا يُحدّث ملف <code dir="ltr">data/boq_templates_master.json</code>
                    ويظهر فوراً في <b>Module 1</b> و<b>Module 15</b> وكافة المشاريع المفتوحة والجديدة،
                    مع عزل كامل للكميات والأسعار الخاصة بكل مشروع عند التطبيق.
                </div>
            </div>
            """,
            unsafe_allow_html=True,
        )

        # ── Clean Two-Control Top Toolbar: Scope Filter | Vibrant Excel Import Button ──
        editor_ver = int(st.session_state.get(f"_{module_key}_master_editor_ver", 0))
        st.session_state["master_tpl_audio_enabled"] = True

        scope_widget_key = f"{module_key}_master_scope_filter"
        st.session_state[f"_{module_key}_master_meta_keys"] = {
            "scope_key": scope_widget_key,
        }

        excel_open_key = f"_{module_key}_master_excel_import_open"
        excel_up_ver_key = f"_{module_key}_master_excel_up_ver"
        excel_err_key = f"_{module_key}_master_excel_import_err"
        excel_note_key = f"_{module_key}_master_excel_import_note"
        excel_batch_key = f"_{module_key}_pending_excel_import_batch"
        excel_last_file_key = f"_{module_key}_master_excel_last_filename"
        excel_btn_key = f"{module_key}_btn_toggle_excel_import"
        guide_btn_key = f"{module_key}_btn_open_core_calc_guide"
        notice_btn_key = f"{module_key}_btn_open_important_notice"
        is_excel_open = bool(st.session_state.get(excel_open_key, False))

        # ── Vibrant Toolbar Button Styling (Emerald Excel Import + Royal-Blue Guide & Notice) ──
        st.markdown(
            f"""
            <style>
            div[class*="st-key-{excel_btn_key}"] button,
            .boq-excel-import-btn div[data-testid="stButton"] > button {{
              background: linear-gradient(135deg, #059669 0%, #10b981 100%) !important;
              color: #ffffff !important;
              border: 1.5px solid #047857 !important;
              border-radius: 8px !important;
              font-size: 14px !important;
              font-weight: 700 !important;
              padding: 8px 12px !important;
              min-height: 42px !important;
              box-shadow: 0 3px 10px rgba(5, 150, 105, 0.28) !important;
              transition: all 0.2s ease !important;
              white-space: nowrap !important;
            }}
            div[class*="st-key-{excel_btn_key}"] button p,
            div[class*="st-key-{excel_btn_key}"] button span,
            .boq-excel-import-btn div[data-testid="stButton"] > button p,
            .boq-excel-import-btn div[data-testid="stButton"] > button span {{
              color: #ffffff !important;
              font-size: 14px !important;
              font-weight: 700 !important;
              white-space: nowrap !important;
            }}
            div[class*="st-key-{excel_btn_key}"] button:hover,
            .boq-excel-import-btn div[data-testid="stButton"] > button:hover {{
              background: linear-gradient(135deg, #047857 0%, #059669 100%) !important;
              transform: translateY(-1px) !important;
            }}

            div[class*="st-key-{guide_btn_key}"] button,
            .boq-core-guide-btn div[data-testid="stButton"] > button {{
              background: linear-gradient(135deg, #1d4ed8 0%, #2563eb 100%) !important;
              color: #ffffff !important;
              border: 1.5px solid #1e40af !important;
              border-radius: 8px !important;
              font-size: 14px !important;
              font-weight: 700 !important;
              padding: 8px 12px !important;
              min-height: 42px !important;
              box-shadow: 0 3px 10px rgba(37, 99, 235, 0.30) !important;
              transition: all 0.2s ease !important;
              white-space: nowrap !important;
            }}
            div[class*="st-key-{guide_btn_key}"] button p,
            div[class*="st-key-{guide_btn_key}"] button span,
            .boq-core-guide-btn div[data-testid="stButton"] > button p,
            .boq-core-guide-btn div[data-testid="stButton"] > button span {{
              color: #ffffff !important;
              font-size: 14px !important;
              font-weight: 700 !important;
              white-space: nowrap !important;
            }}
            div[class*="st-key-{guide_btn_key}"] button:hover,
            .boq-core-guide-btn div[data-testid="stButton"] > button:hover {{
              background: linear-gradient(135deg, #1e40af 0%, #1d4ed8 100%) !important;
              transform: translateY(-1px) !important;
            }}

            div[class*="st-key-{notice_btn_key}"] button,
            .boq-important-notice-btn div[data-testid="stButton"] > button {{
              background: linear-gradient(135deg, #1d4ed8 0%, #2563eb 100%) !important;
              color: #ffffff !important;
              border: 1.5px solid #1e40af !important;
              border-radius: 8px !important;
              font-size: 14px !important;
              font-weight: 700 !important;
              padding: 8px 10px !important;
              min-height: 42px !important;
              box-shadow: 0 3px 10px rgba(37, 99, 235, 0.30) !important;
              transition: all 0.2s ease !important;
              white-space: nowrap !important;
            }}
            div[class*="st-key-{notice_btn_key}"] button p,
            div[class*="st-key-{notice_btn_key}"] button span,
            .boq-important-notice-btn div[data-testid="stButton"] > button p,
            .boq-important-notice-btn div[data-testid="stButton"] > button span {{
              color: #ffffff !important;
              font-size: 14px !important;
              font-weight: 700 !important;
              white-space: nowrap !important;
            }}
            div[class*="st-key-{notice_btn_key}"] button:hover,
            .boq-important-notice-btn div[data-testid="stButton"] > button:hover {{
              background: linear-gradient(135deg, #1e40af 0%, #1d4ed8 100%) !important;
              transform: translateY(-1px) !important;
            }}
            </style>
            """,
            unsafe_allow_html=True,
        )

        # ── Single-Row 4-Element Top Toolbar: Scope | Excel Import | Core Calc Guide | Important Notice ──
        col_scope, col_import, col_guide, col_notice = st.columns([1.05, 1.25, 1.45, 0.65], vertical_alignment="bottom")
        with col_scope:
            scope_keys = list(SCOPE_LABELS.keys())
            cur_scope_val = normalize_template_scope(st.session_state.get(scope_widget_key, "all"))
            if cur_scope_val not in scope_keys:
                cur_scope_val = "all"
            tpl_scope_in = st.selectbox(
                "🎯 نطاق القالب:",
                options=scope_keys,
                index=scope_keys.index(cur_scope_val),
                format_func=lambda k: SCOPE_LABELS[k],
                key=scope_widget_key,
            )
        with col_import:
            toggle_lbl = "🔼 إخفاء رفع الإكسيل" if is_excel_open else "📥 رفع أو سحب بنود من جدول إكسيل"
            if st.button(
                toggle_lbl,
                key=excel_btn_key,
                type="secondary",
                use_container_width=True,
            ):
                st.session_state[excel_open_key] = not is_excel_open
                st.session_state.pop(excel_err_key, None)
                if is_excel_open:
                    st.session_state.pop(excel_last_file_key, None)
                st.session_state[keep_open_key] = True
                st.rerun()
        with col_guide:
            if st.button(
                "📘 طريقة حساب البنود الأساسية إنشاءات وتشطيبات",
                key=guide_btn_key,
                type="secondary",
                use_container_width=True,
            ):
                st.session_state[keep_open_key] = True
                _open_core_calc_guide_dialog(module_key)
        with col_notice:
            if st.button(
                "ℹ️ تنويه هام",
                key=notice_btn_key,
                type="secondary",
                use_container_width=True,
            ):
                st.session_state[keep_open_key] = True
                _open_important_notice_dialog(module_key)

        st.caption(
            "✏️ عدّل الأسعار والتوصيفات وتصنيف نوع البند (أساسي إنشاءات / أساسي تشطيبات / إضافي إنشاءات / إضافي تشطيبات) "
            "مباشرة داخل الجدول أدناه، أو استخدم قائمة «نطاق القالب» للتصفية الفورية."
        )

        excel_import_note = st.session_state.pop(excel_note_key, None)
        if excel_import_note:
            st.info(excel_import_note)

        if st.session_state.get(excel_open_key, False):
            excel_panel_key = f"{module_key}_master_excel_panel_box"
            up_ver = int(st.session_state.get(excel_up_ver_key, 0))
            uploader_key = f"{module_key}_master_excel_uploader_v{up_ver}"
            last_uploaded_fname = str(st.session_state.get(excel_last_file_key) or "").strip()

            req_pills_html = "".join(
                f'<span style="display:inline-block;margin:2px 3px;padding:2px 8px;border-radius:6px;'
                f'background:#ccfbf1;border:1px solid #14b8a6;'
                f'color:#115e59;font-size:0.79rem;font-weight:800;">{_html.escape(c)}</span>'
                for c in EXCEL_IMPORT_REQUIRED_COLS
            )

            st.markdown(
                f"""
                <style>
                div[class*="st-key-{excel_panel_key}"] {{
                  background: linear-gradient(135deg, #f0fdf4 0%, #ecfeff 100%) !important;
                  border: 1.5px solid #0d9488 !important;
                  border-right: 5px solid #059669 !important;
                  border-radius: 10px !important;
                  padding: 14px 18px !important;
                  margin: 10px 0 !important;
                  box-shadow: 0 4px 14px rgba(13, 148, 136, 0.12) !important;
                }}
                div[class*="st-key-{uploader_key}"] section[data-testid="stFileUploaderDropzone"] {{
                  background-color: #ffffff !important;
                  border: 1.5px dashed #0d9488 !important;
                  border-radius: 8px !important;
                  padding: 8px 12px !important;
                  min-height: 0 !important;
                  gap: 8px !important;
                  display: flex !important;
                  align-items: center !important;
                  justify-content: space-between !important;
                }}
                div[class*="st-key-{uploader_key}"] section[data-testid="stFileUploaderDropzone"] > div {{
                  color: #134e4a !important;
                  font-size: 13px !important;
                  font-weight: 700 !important;
                }}
                div[class*="st-key-{uploader_key}"] section[data-testid="stFileUploaderDropzone"] small,
                div[class*="st-key-{uploader_key}"] span[data-testid="stFileUploaderDropzoneInstructions"] small,
                div[class*="st-key-{uploader_key}"] div[data-testid="stFileUploaderDropzoneInstructions"] small {{
                  display: none !important;
                }}
                div[class*="st-key-{uploader_key}"] section[data-testid="stFileUploaderDropzone"] svg {{
                  color: #0d9488 !important;
                  fill: #0d9488 !important;
                }}
                div[class*="st-key-{uploader_key}"] section[data-testid="stFileUploaderDropzone"] button {{
                  background: linear-gradient(135deg, #0f766e 0%, #0d9488 100%) !important;
                  color: #ffffff !important;
                  border: none !important;
                  border-radius: 8px !important;
                  font-weight: 700 !important;
                  font-size: 14px !important;
                  padding: 8px 16px !important;
                  white-space: nowrap !important;
                  box-shadow: 0 2px 8px rgba(13, 148, 136, 0.28) !important;
                  transition: all 0.2s ease !important;
                }}
                div[class*="st-key-{uploader_key}"] section[data-testid="stFileUploaderDropzone"] button:hover {{
                  background: linear-gradient(135deg, #115e59 0%, #0f766e 100%) !important;
                  transform: translateY(-1px) !important;
                }}
                div[class*="st-key-{uploader_key}"] div[data-testid="stFileUploaderFile"],
                div[class*="st-key-{uploader_key}"] ul {{
                  display: none !important;
                }}
                </style>
                """,
                unsafe_allow_html=True,
            )

            with st.container(key=excel_panel_key):
                col_instructions, col_uploader = st.columns([1.45, 1.0], vertical_alignment="center")
                with col_instructions:
                    st.markdown(
                        f"""
                        <div dir="rtl" style="
                            direction: rtl;
                            text-align: right;
                            unicode-bidi: plaintext;
                            color: #134e4a;
                            font-size: 0.87rem;
                            line-height: 1.65;
                        ">
                            <div style="color:#0f766e;font-weight:900;font-size:0.95rem;margin-bottom:3px;">
                                📥 رفع أو سحب بنود من جدول إكسيل (.xlsx / .xls)
                            </div>
                            <div style="color:#1e293b;font-weight:600;margin-bottom:5px;">
                                يجب أن يحتوي الصف الأول (العناوين) في ورقة الإكسيل الأولى على الأعمدة الستة التالية بالضبط:
                            </div>
                            <div>{req_pills_html}</div>
                        </div>
                        """,
                        unsafe_allow_html=True,
                    )
                with col_uploader:
                    if last_uploaded_fname:
                        sub_up, sub_fn = st.columns([1.15, 0.85], vertical_alignment="center")
                        with sub_up:
                            uploaded_excel = st.file_uploader(
                                "📂 اختر أو اسحب ملف الإكسيل (.xlsx / .xls) هنا:",
                                type=["xlsx", "xls"],
                                key=uploader_key,
                                label_visibility="collapsed",
                            )
                        with sub_fn:
                            st.markdown(
                                f"""
                                <div style="display:flex;align-items:center;justify-content:center;">
                                    <span title="{_html.escape(last_uploaded_fname)}" style="
                                        background-color: #dbeafe;
                                        color: #1e3a8a;
                                        border: 1px solid #93c5fd;
                                        border-radius: 6px;
                                        padding: 5px 12px;
                                        font-size: 14px;
                                        font-weight: 700;
                                        direction: ltr;
                                        display: inline-flex;
                                        align-items: center;
                                        gap: 6px;
                                        max-width: 100%;
                                        overflow: hidden;
                                        text-overflow: ellipsis;
                                        white-space: nowrap;
                                    ">📄 {_html.escape(last_uploaded_fname)}</span>
                                </div>
                                """,
                                unsafe_allow_html=True,
                            )
                    else:
                        uploaded_excel = st.file_uploader(
                            "📂 اختر أو اسحب ملف الإكسيل (.xlsx / .xls) هنا:",
                            type=["xlsx", "xls"],
                            key=uploader_key,
                            label_visibility="collapsed",
                        )

                excel_err_msg = st.session_state.get(excel_err_key)
                if excel_err_msg:
                    st.error(excel_err_msg)

                if uploaded_excel is not None:
                    raw_xl_bytes = uploaded_excel.getvalue()
                    up_fname = str(getattr(uploaded_excel, "name", "uploaded.xlsx"))
                    st.session_state[excel_last_file_key] = up_fname
                    existing_for_seq = cur_tpl.get("items", []) if isinstance(cur_tpl.get("items"), list) else []
                    ok_xl, parsed_xl_rows, xl_err = parse_master_boq_excel_upload(
                        raw_xl_bytes,
                        filename=up_fname,
                        existing_rows=existing_for_seq,
                    )
                    st.session_state[excel_up_ver_key] = up_ver + 1
                    st.session_state[keep_open_key] = True
                    if not ok_xl:
                        st.session_state[excel_err_key] = xl_err
                        st.session_state[excel_open_key] = True
                        st.rerun()
                    else:
                        st.session_state.pop(excel_err_key, None)
                        st.session_state[excel_open_key] = True
                        st.session_state[excel_batch_key] = {
                            "batch_id": uuid.uuid4().hex[:8],
                            "target_opt": str(selected_opt),
                            "rows": parsed_xl_rows,
                        }
                        # Evaluate completeness of merged table immediately to engage strict completion lock if needed
                        merged_preview = list(existing_for_seq) + list(parsed_xl_rows)
                        merged_val_errs = validate_master_template_rows(merged_preview)
                        if merged_val_errs:
                            st.session_state["master_boq_has_incomplete_rows"] = True
                            st.session_state[lock_details_key] = {
                                "target_opt": str(selected_opt),
                                "errors": merged_val_errs,
                            }
                        else:
                            st.session_state["master_boq_has_incomplete_rows"] = False
                            st.session_state.pop(lock_details_key, None)
                            st.session_state[excel_note_key] = (
                                f"ℹ️ تم سحب {len(parsed_xl_rows)} بنداً بأكواد متسلسلة تلقائياً من الملف «{up_fname}» إلى الجدول — "
                                f"اضغط على «💾 حفظ في المخزن المركزي» لتأكيد الحفظ."
                            )
                        trigger_master_boq_upload_success(play_audio=True)
                        st.rerun()

        from modules.iframe_helper import render_html_iframe as _render_mboq_iframe

        pending_batch_obj = st.session_state.get(excel_batch_key)
        active_imported_batch = None
        if isinstance(pending_batch_obj, dict) and str(pending_batch_obj.get("target_opt")) == str(selected_opt):
            active_imported_batch = st.session_state.pop(excel_batch_key, None)

        extra_imported_cnt = len(active_imported_batch.get("rows", [])) if isinstance(active_imported_batch, dict) else 0
        table_html = _build_master_boq_editable_table_html(
            cur_items_list,
            module_key=module_key,
            selected_opt=str(selected_opt),
            is_new=False,
            template_title=CORE_TEMPLATE_NAME,
            default_category_hint=default_category_hint,
            sync_aria_lbl=sync_aria_lbl,
            name_widget_key="",
            editor_ver=editor_ver,
            default_existing_item_type=ITEM_TYPE_CORE_STR,
            active_scope_filter=str(tpl_scope_in),
            imported_batch=active_imported_batch,
        )
        iframe_h = min(668, max(360, 184 + max(1, len(cur_items_list) + extra_imported_cnt) * 68))
        _render_mboq_iframe(table_html, height=iframe_h, scrolling=False)

    return store
