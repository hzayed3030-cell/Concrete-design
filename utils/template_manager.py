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

ITEM_FIELDS: Tuple[str, ...] = ("code", "category", "description", "unit", "unit_price")

SCOPE_LABELS: Dict[str, str] = {
    "all": "الكل — أعمال إنشائية وتشطيبات (all)",
    "structural": "أعمال إنشائية وأساسات — Module 1 (structural)",
    "finishing": "مباني وبياض وتشطيبات — Module 15 (finishing)",
}

COMMON_UNITS: List[str] = [
    "م³ (m³)",
    "م² (m²)",
    "م.ط (m)",
    "متر طولي L.M",
    "طن",
    "عدد (No.)",
    "طوبة (Brick)",
    "مقطوعية",
    "م3",
    "م2",
    "م.ط",
]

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


def sanitize_template_item(
    raw_item: Dict[str, Any],
    default_code: str = "",
    default_category: str = "",
) -> Optional[Dict[str, Any]]:
    """
    Data Sanitization Rule:
    Strictly extract ONLY (`code`, `category`, `description`, `unit`, `unit_price`).
    Strip all project-specific quantities, dimensions, contractor names, and calculated totals.
    """
    if not isinstance(raw_item, dict):
        return None

    code = str(raw_item.get("code") or default_code or "").strip()
    category = str(raw_item.get("category") or default_category or "").strip()
    description = str(raw_item.get("description") or "").strip()
    unit = str(raw_item.get("unit") or "م² (m²)").strip() or "م² (m²)"
    unit_price = _safe_float(raw_item.get("unit_price"), 0.0)

    if not description and not code:
        return None

    if not category:
        category = default_category or _classify_engineering_category("", description)

    return {
        "code": code,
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
        scope = str(tpl_obj.get("scope") or "all").strip().lower()
        if scope not in SCOPE_LABELS:
            scope = "all"
        raw_items = tpl_obj.get("items") if isinstance(tpl_obj.get("items"), list) else []
        clean_items: List[Dict[str, Any]] = []
        for idx, it in enumerate(raw_items, start=1):
            sanitized = sanitize_template_item(
                it,
                default_code=f"ITM-{idx:02d}",
                default_category="إنشائي" if scope == "structural" else ("مباني وتشطيبات" if scope == "finishing" else ""),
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

    return sanitize_template_item(
        {
            "code": code,
            "category": cat_from_row,
            "description": full_desc,
            "unit": unit,
            "unit_price": unit_price,
        }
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
        try:
            with open(MASTER_TEMPLATES_PATH, "r", encoding="utf-8") as f:
                raw = json.load(f)
            store = sanitize_master_store(raw)
        except Exception:
            store = {"templates": {}}

        if not store.get("templates"):
            store = seed_from_control_room_finishing(force_reseed=True)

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
    for item in template_obj.get("items", []):
        sanitized = sanitize_template_item(item)
        if sanitized is not None:
            copied_items.append({
                "code": sanitized["code"],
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


def _items_to_editor_df(items: List[Dict[str, Any]], default_category_hint: str = "") -> pd.DataFrame:
    if items:
        rows = [
            {
                "code": str(it.get("code") or ""),
                "category": str(it.get("category") or default_category_hint or ""),
                "description": str(it.get("description") or ""),
                "unit": str(it.get("unit") or "م² (m²)"),
                "unit_price": _safe_float(it.get("unit_price"), 0.0),
            }
            for it in items
        ]
    else:
        rows = [
            {
                "code": "CUSTOM-01",
                "category": default_category_hint or "تشطيبات",
                "description": "",
                "unit": "م² (m²)",
                "unit_price": 0.0,
            }
        ]
    return pd.DataFrame(rows, columns=list(ITEM_FIELDS))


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

    # ── Viewport-Center Fixed Large Green Save Overlay (time-bounded 5s across multiple reruns) ──
    save_fb = st.session_state.get("boq_save_feedback")
    is_recent_save = False
    if isinstance(save_fb, dict) and save_fb:
        created_at = float(save_fb.get("created_at", 0.0) or 0.0)
        elapsed = time.time() - created_at
        if created_at > 0.0 and elapsed < 5.0:
            is_recent_save = True
            fb_ts = _html.escape(str(save_fb.get("timestamp") or ""))
            fb_name = _html.escape(str(save_fb.get("template_name") or ""))
            fb_cnt = int(save_fb.get("item_count", 0) or 0)
            st.markdown(
                f"""
                <style>
                @keyframes fadeOutBanner {{
                  0% {{ opacity: 1; }}
                  80% {{ opacity: 1; }}
                  100% {{ opacity: 0; pointer-events: none; }}
                }}
                .boq-center-save-banner {{
                  position: fixed;
                  top: 50%;
                  left: 50%;
                  transform: translate(-50%, -50%);
                  z-index: 999999;
                  background-color: #d4edda;
                  color: #155724;
                  border: 3px solid #28a745;
                  border-radius: 14px;
                  padding: 26px 38px;
                  font-size: 24px;
                  font-weight: 800;
                  line-height: 1.7;
                  text-align: center;
                  direction: rtl;
                  min-width: 420px;
                  max-width: 85vw;
                  box-shadow: 0 12px 36px rgba(0, 0, 0, 0.28);
                  animation: fadeOutBanner 5s forwards;
                }}
                </style>
                <div class="boq-center-save-banner">
                  ✅ تم الحفظ بنجاح في المخزن المركزي<br>
                  <span style="font-size: 20px; font-weight: 700;">
                    القالب: {fb_name} | عدد البنود: {fb_cnt} بند | الساعة: {fb_ts}
                  </span>
                </div>
                """,
                unsafe_allow_html=True,
            )
            if save_fb.get("play_audio"):
                _play_master_save_chime()
                save_fb["play_audio"] = False
        else:
            st.session_state.pop("boq_save_feedback", None)

    keep_open_key = f"_{module_key}_keep_master_boq_exp_open"
    keep_open_flag = bool(st.session_state.pop(keep_open_key, False))
    is_exp_open = is_recent_save or keep_open_flag

    total_tpls = len(templates)
    total_items = sum(len(t.get("items", [])) for t in templates.values())
    # Keep a constant expander label and avoid stateful key/on_change collapse bugs on form submit
    expander_label = "⚙️ إدارة القوالب والأسعار المركزية (Master BOQ Store)"

    with st.expander(
        expander_label,
        expanded=is_exp_open,
    ):
        # ── Status banners from non-save actions (delete / apply / warnings) ──
        flash_msg = st.session_state.pop(f"_{module_key}_master_flash_success", None)
        flash_warn = st.session_state.pop(f"_{module_key}_master_flash_warning", None)
        play_chime = bool(st.session_state.pop(f"_{module_key}_master_play_chime", False))
        if flash_msg:
            st.success(flash_msg)
            if play_chime:
                _play_master_save_chime()
        if flash_warn:
            st.warning(flash_warn)

        # Header info bar
        st.markdown(
            f"""
            <div dir="rtl" style="
                background: linear-gradient(135deg, rgba(15, 23, 42, 0.92), rgba(30, 58, 138, 0.45));
                border: 1px solid rgba(56, 189, 248, 0.45);
                border-radius: 10px;
                padding: 10px 14px;
                margin-bottom: 10px;
                color: #e2e8f0;
                font-size: 0.90rem;
                line-height: 1.6;
            ">
                <b style="color:#38bdf8;">🗄️ المخزن المركزي الموحد للقوالب (Shared Central BOQ Master Store)</b>
                <span style="margin-right:8px;padding:2px 8px;border-radius:999px;background:rgba(56,189,248,0.18);color:#7dd3fc;font-size:0.82rem;font-weight:700;">
                    {total_tpls} قالب • {total_items} بند مشترك
                </span><br>
                أي إضافة أو تعديل يُحفظ هنا يُحدّث ملف <code dir="ltr">data/boq_templates_master.json</code>
                ويظهر فوراً في <b>Module 1</b> و<b>Module 15</b> وكافة المشاريع المفتوحة والجديدة،
                مع عزل كامل للكميات والأسعار الخاصة بكل مشروع عند التطبيق.
            </div>
            """,
            unsafe_allow_html=True,
        )

        # ── 1. Template Selector (outside st.form so selection immediately refreshes editor) ──
        ordered_ids = sorted(
            templates.keys(),
            key=lambda tid: (0 if templates[tid].get("is_default") else 1, templates[tid].get("name", tid)),
        )
        selector_options: List[str] = list(ordered_ids) + [CREATE_NEW_OPTION]

        sel_key = f"{module_key}_master_tpl_selector"
        pending_sel = st.session_state.pop(f"_{module_key}_master_pending_sel", None)
        if pending_sel in selector_options:
            st.session_state[sel_key] = pending_sel
        elif st.session_state.get(sel_key) not in selector_options:
            st.session_state[sel_key] = selector_options[0]

        def _format_tpl_option(opt: str) -> str:
            if opt == CREATE_NEW_OPTION:
                return CREATE_NEW_OPTION
            t_obj = templates.get(opt, {})
            badge = "🔒 [أساسي محمي]" if t_obj.get("is_default") else "✍️ [إضافي يدوي]"
            cnt = len(t_obj.get("items", []))
            return f"{badge} {t_obj.get('name', opt)} ({cnt} بند)"

        sel_col, badge_col = st.columns([3, 2])
        with sel_col:
            selected_opt = st.selectbox(
                "📋 اختر قالباً من المخزن المركزي للتعديل أو أنشئ قالباً جديداً:",
                options=selector_options,
                format_func=_format_tpl_option,
                key=sel_key,
            )

        is_new = selected_opt == CREATE_NEW_OPTION
        cur_tpl: Dict[str, Any] = (
            {
                "name": "",
                "is_default": False,
                "scope": "structural" if "إنشائي" in default_category_hint else ("finishing" if "مباني" in default_category_hint or "تشطيب" in default_category_hint else "all"),
                "source": f"Manual Entry ({module_key})",
                "items": [],
            }
            if is_new
            else copy.deepcopy(templates.get(selected_opt, {}))
        )
        is_default_tpl = bool(cur_tpl.get("is_default", False))

        with badge_col:
            if is_default_tpl:
                st.markdown(
                    f"""
                    <div dir="rtl" style="
                        margin-top: 26px;
                        padding: 8px 12px;
                        border-radius: 8px;
                        background: rgba(16, 185, 129, 0.16);
                        border: 1px solid rgba(52, 211, 153, 0.55);
                        color: #a7f3d0;
                        font-size: 0.84rem;
                        font-weight: 700;
                    ">
                        🔒 قالب أساسي محمي (is_default: true)<br>
                        <span style="font-weight:500;color:#d1fae5;">المصدر: {_html.escape(str(cur_tpl.get('source', CORE_TEMPLATE_SOURCE)))}</span>
                    </div>
                    """,
                    unsafe_allow_html=True,
                )
            else:
                st.markdown(
                    """
                    <div dir="rtl" style="
                        margin-top: 26px;
                        padding: 8px 12px;
                        border-radius: 8px;
                        background: rgba(59, 130, 246, 0.16);
                        border: 1px solid rgba(96, 165, 250, 0.55);
                        color: #bfdbfe;
                        font-size: 0.84rem;
                        font-weight: 700;
                    ">
                        ✍️ قالب إضافي يدوي (is_default: false)<br>
                        <span style="font-weight:500;color:#dbeafe;">قابل للتعديل والإضافة والحذف بحرية</span>
                    </div>
                    """,
                    unsafe_allow_html=True,
                )

        # ── 2. Shared Editing Form (`st.form`) ──
        editor_ver = int(st.session_state.get(f"_{module_key}_master_editor_ver", 0))
        safe_sel_slug = re.sub(r"[^A-Za-z0-9_]+", "_", str(selected_opt))[:36]
        audio_pref_default = bool(st.session_state.get("master_tpl_audio_enabled", True))

        with st.form(key=f"{module_key}_master_template_form", clear_on_submit=False):
            meta_c1, meta_c2, meta_c3 = st.columns([3, 2, 1.4])
            with meta_c1:
                tpl_name_in = st.text_input(
                    "📝 اسم القالب (Template Name):",
                    value=str(cur_tpl.get("name") or ""),
                    placeholder="مثال: قالب أعمال تشطيبات وتشغيل 2026",
                    key=f"{module_key}_master_name_{safe_sel_slug}_v{editor_ver}",
                )
            with meta_c2:
                scope_keys = list(SCOPE_LABELS.keys())
                cur_scope = str(cur_tpl.get("scope") or "all")
                if cur_scope not in scope_keys:
                    cur_scope = "all"
                tpl_scope_in = st.selectbox(
                    "🎯 نطاق القالب (Scope):",
                    options=scope_keys,
                    index=scope_keys.index(cur_scope),
                    format_func=lambda k: SCOPE_LABELS[k],
                    key=f"{module_key}_master_scope_{safe_sel_slug}_v{editor_ver}",
                )
            with meta_c3:
                audio_enabled_in = st.checkbox(
                    "🔔 تنبيه صوتي عند الحفظ",
                    value=audio_pref_default,
                    key=f"{module_key}_master_audio_chk",
                )

            st.caption(
                "✏️ عدّل الأسعار والتوصيفات مباشرة داخل الجدول أدناه، أو أضف صفوفاً جديدة في الأسفل "
                "(يتم حفظ الأعمدة الخمسة القياسية فقط بدون أي كميات أو إجماليات خاصة بمشروع)."
            )

            st.markdown(
                """
                <style>
                /* Enable multi-line text wrapping for headers, category, and description in Streamlit data_editor */
                div[data-testid="stDataEditor"] [role="columnheader"],
                div[data-testid="stDataEditor"] th {
                  white-space: normal !important;
                  word-wrap: break-word !important;
                  overflow-wrap: break-word !important;
                  line-height: 1.35 !important;
                  min-height: 54px !important;
                  height: auto !important;
                  padding-top: 8px !important;
                  padding-bottom: 8px !important;
                  text-align: center !important;
                }

                div[data-testid="stDataEditor"] [role="gridcell"],
                div[data-testid="stDataEditor"] td {
                  white-space: normal !important;
                  word-wrap: break-word !important;
                  overflow-wrap: break-word !important;
                  line-height: 1.45 !important;
                  align-items: flex-start !important;
                  padding-top: 8px !important;
                  padding-bottom: 8px !important;
                }
                </style>
                """,
                unsafe_allow_html=True,
            )

            init_df = _items_to_editor_df(cur_tpl.get("items", []), default_category_hint=default_category_hint)
            max_desc_len = int(init_df["description"].astype(str).str.len().max()) if not init_df.empty else 0
            computed_row_height = min(110, max(85, 60 + (max_desc_len // 75) * 14)) if max_desc_len > 0 else 90

            edited_df = st.data_editor(
                init_df,
                num_rows="dynamic",
                width="stretch",
                height=520,
                row_height=computed_row_height,
                hide_index=True,
                key=f"{module_key}_master_editor_{safe_sel_slug}_v{editor_ver}",
                column_config={
                    "code": st.column_config.TextColumn(
                        "كود البند",
                        width="small",
                        help="كود البند القياسي مثل STR-01 أو FIN-01 أو CUSTOM-01",
                    ),
                    "category": st.column_config.TextColumn(
                        "التصنيف الرئيسي",
                        width="medium",
                        help="مثل: خرسانات مسلحة / حديد تسليح / مباني / بياض ومحارة / تشطيبات",
                    ),
                    "description": st.column_config.TextColumn(
                        "توصيف البند الهندسي",
                        width="large",
                        help="التوصيف الهندسي الكامل للبند بدون كميات أو أبعاد خاصة بمشروع",
                    ),
                    "unit": st.column_config.TextColumn(
                        "وحدة القياس",
                        width="small",
                        help="مثل: م³ (m³), م² (m²), م.ط (m), طن, مقطوعية",
                    ),
                    "unit_price": st.column_config.NumberColumn(
                        "سعر الوحدة (ج.م)",
                        min_value=0.0,
                        step=5.0,
                        format="%.2f",
                        width="small",
                        help="السعر الاسترشادي للوحدة بالجنيه المصري",
                    ),
                },
            )

            submitted = st.form_submit_button(
                "💾 حفظ في المخزن المركزي",
                type="primary",
                width="stretch",
            )

        if submitted:
            st.session_state["master_tpl_audio_enabled"] = bool(audio_enabled_in)
            clean_name = str(tpl_name_in or "").strip()
            if not clean_name:
                st.session_state[keep_open_key] = True
                st.session_state[f"_{module_key}_master_flash_warning"] = "⚠️ يرجى إدخال اسم واضح للقالب قبل الحفظ في المخزن المركزي."
                st.rerun()

            # Sanitize edited rows strictly to the 5 schema fields
            cleaned_rows: List[Dict[str, Any]] = []
            records_from_editor = edited_df.to_dict(orient="records") if isinstance(edited_df, pd.DataFrame) else []
            for r_idx, raw_r in enumerate(records_from_editor, start=1):
                if not isinstance(raw_r, dict):
                    continue
                raw_desc = str(raw_r.get("description") or "").strip()
                raw_code = str(raw_r.get("code") or "").strip()
                if not raw_desc and not raw_code:
                    continue
                if raw_desc.lower() == "nan":
                    raw_desc = ""
                if raw_code.lower() == "nan":
                    raw_code = ""
                raw_cat = str(raw_r.get("category") or "").strip()
                if raw_cat.lower() == "nan":
                    raw_cat = ""
                raw_unit = str(raw_r.get("unit") or "").strip()
                if not raw_unit or raw_unit.lower() == "nan":
                    raw_unit = "م² (m²)"
                sanitized = sanitize_template_item(
                    {
                        "code": raw_code or f"ITM-{r_idx:02d}",
                        "category": raw_cat or default_category_hint or _classify_engineering_category("", raw_desc),
                        "description": raw_desc,
                        "unit": raw_unit,
                        "unit_price": raw_r.get("unit_price", 0.0),
                    }
                )
                if sanitized is not None:
                    cleaned_rows.append(sanitized)

            if not cleaned_rows:
                st.session_state[keep_open_key] = True
                st.session_state[f"_{module_key}_master_flash_warning"] = "⚠️ لا يمكن حفظ قالب فارغ؛ يرجى إدخال بند واحد على الأقل."
                st.rerun()

            fresh_store = load_master_templates(force_reload=True)
            fresh_tpls = fresh_store.setdefault("templates", {})

            if is_new:
                target_id = _make_new_template_id(clean_name, set(fresh_tpls.keys()))
                fresh_tpls[target_id] = {
                    "name": clean_name,
                    "is_default": False,
                    "scope": tpl_scope_in,
                    "source": f"Manual Master Entry ({module_key})",
                    "items": cleaned_rows,
                }
            else:
                target_id = selected_opt
                prev_tpl = fresh_tpls.get(target_id, {})
                fresh_tpls[target_id] = {
                    "name": clean_name,
                    "is_default": bool(prev_tpl.get("is_default", False)) or (target_id == CORE_TEMPLATE_ID),
                    "scope": tpl_scope_in,
                    "source": str(prev_tpl.get("source") or f"Manual Master Entry ({module_key})"),
                    "items": cleaned_rows,
                }

            ok = save_master_templates(fresh_store)
            st.session_state[f"_{module_key}_master_editor_ver"] = editor_ver + 1
            st.session_state[f"_{module_key}_master_pending_sel"] = target_id
            if ok:
                save_ts = datetime.now().strftime("%H:%M:%S")
                st.session_state["boq_save_feedback"] = {
                    "created_at": time.time(),
                    "timestamp": save_ts,
                    "template_name": clean_name,
                    "item_count": len(cleaned_rows),
                    "play_audio": bool(audio_enabled_in),
                }
            else:
                st.session_state[keep_open_key] = True
                st.session_state[f"_{module_key}_master_flash_warning"] = "⚠️ تعذر الكتابة إلى ملف المخزن المركزي. تأكد من صلاحيات مجلد data/."
            st.rerun()

        # ── 3. Secondary Action: Delete Custom Template (Protected for is_default == True) ──
        st.markdown("---")
        del_disabled = is_new or is_default_tpl
        confirm_del_key = f"_{module_key}_master_confirm_del_id"
        pending_del_id = st.session_state.get(confirm_del_key)

        if is_default_tpl:
            st.button(
                "🗑️ حذف القالب من المخزن المركزي (قالب أساسي محمي)",
                key=f"{module_key}_master_tpl_delete_btn",
                disabled=True,
                width="stretch",
            )
            st.caption("🔒 القوالب الأساسية المحمية (`is_default: true`) لا يمكن حذفها من المخزن المركزي.")
        elif pending_del_id == selected_opt and not del_disabled:
            st.warning(f"هل أنت متأكد من حذف القالب «{cur_tpl.get('name', selected_opt)}» نهائياً من المخزن المركزي؟")
            c_yes, c_no = st.columns(2)
            with c_yes:
                if st.button("✅ تأكيد الحذف", key=f"{module_key}_master_del_yes", type="primary", width="stretch"):
                    fresh_store = load_master_templates(force_reload=True)
                    tpl_to_del = fresh_store.get("templates", {}).get(selected_opt)
                    if tpl_to_del and not tpl_to_del.get("is_default", False):
                        del_name = tpl_to_del.get("name", selected_opt)
                        fresh_store["templates"].pop(selected_opt, None)
                        save_master_templates(fresh_store)
                        st.session_state.pop(confirm_del_key, None)
                        st.session_state[keep_open_key] = True
                        st.session_state[f"_{module_key}_master_editor_ver"] = editor_ver + 1
                        st.session_state[f"_{module_key}_master_pending_sel"] = CORE_TEMPLATE_ID
                        st.session_state[f"_{module_key}_master_flash_success"] = f"🗑️ تم حذف القالب المخصص «{del_name}» من المخزن المركزي."
                        st.rerun()
            with c_no:
                if st.button("إلغاء", key=f"{module_key}_master_del_no", width="stretch"):
                    st.session_state.pop(confirm_del_key, None)
                    st.session_state[keep_open_key] = True
                    st.rerun()
        else:
            if st.button(
                "🗑️ حذف القالب من المخزن المركزي",
                key=f"{module_key}_master_tpl_delete_btn",
                disabled=del_disabled,
                width="stretch",
            ):
                st.session_state[confirm_del_key] = selected_opt
                st.session_state[keep_open_key] = True
                st.rerun()

    return store
