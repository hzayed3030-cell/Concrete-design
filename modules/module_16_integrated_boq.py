# -*- coding: utf-8 -*-
"""
Module 16: Integrated Survey and Cost Estimated Table
======================================================
وحدة تجميعية مركزية تقوم بسحب ودمج جداول حصر الكميات والتكاليف (BOQ & Cost Estimation Tables)
الناتجة عن كلٍ من:
  - Module 1 (الأعمال الخرسانية والأساسات — أعمال تحت الأرض والهيكل الخرساني)
  - Module 15 (أعمال المباني والتشطيبات)
لمشروع محدد، وإخراج مقايسة هندسية وتكلفة إجمالية موحدة تحت مسمى مشروع رئيسي (Master Project Name)،
مع تصدير ملف Excel احترافي مكون من 3 أوراق عمل: Summary / Integrated BOQ / Detailed Breakdown.
"""

from __future__ import annotations

import hashlib
import html as _html_mod
import io
import json
import math
import os
import re
import threading
import time
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd
import streamlit as st

import modules.settings as S
from modules.iframe_helper import render_html_iframe, components_shim as components


# ═══════════════════════════════════════════════════════════════════════════════
#  1. CONSTANTS & UNIFIED SCHEMA DEFINITIONS
# ═══════════════════════════════════════════════════════════════════════════════

CAT_MOD1 = "أعمال تحت الأرض والهيكل الخرساني (Module 1)"
CAT_MOD15 = "أعمال المباني والتشطيبات (Module 15)"
NONE_OPTION = "بدون / None"
UNSELECTED_PLACEHOLDER = "لم يتم اختيار مشروع"

COL_SEQ = "م / Item No."
COL_CODE = "كود البند"
COL_TYPE = "نوع البند"
COL_CAT = "القسم / المرحلة (Category)"
COL_ITEM = "اسم البند"
COL_DESC = "توصيف البند الهندسي"
COL_UNIT = "وحدة القياس"
COL_QTY = "الكمية"
COL_PRICE = "فئة السعر (ج.م)"
COL_VAR = "مؤشر السعر"
COL_TOTAL = "الإجمالي (ج.م)"

# Legacy column name aliases for seamless backward compatibility with saved snapshots
_LEGACY_COL_ITEM = "البند (Item)"
_LEGACY_COL_DESC = "توصيف البند (Description)"
_LEGACY_COL_UNIT = "الوحدة (Unit)"
_LEGACY_COL_QTY = "الكمية الإجمالية (Quantity)"
_LEGACY_COL_PRICE = "سعر الوحدة (ج.م)"
_LEGACY_COL_TOTAL = "إجمالي التكلفة (ج.م)"

UNIFIED_BOQ_COLUMNS: List[str] = [
    COL_SEQ,
    COL_CODE,
    COL_TYPE,
    COL_ITEM,
    COL_DESC,
    COL_UNIT,
    COL_QTY,
    COL_PRICE,
    COL_TOTAL,
]

INTEGRATED_BOQ_COLUMNS: List[str] = [
    COL_SEQ,
    COL_CODE,
    COL_TYPE,
    COL_CAT,
    COL_ITEM,
    COL_DESC,
    COL_UNIT,
    COL_QTY,
    COL_PRICE,
    COL_VAR,
    COL_TOTAL,
]

_CANONICAL_CODE_RE = re.compile(r"^(SA|SM|FA|FM)-(\d+)$", re.IGNORECASE)
_CODE_GROUP_ORDER = {"SA": 0, "SM": 1, "FA": 2, "FM": 3}


def _boq_code_sort_key(code_val: Any, fallback_seq: int = 9999) -> Tuple[int, int, str, int]:
    """Canonical engineering sort order: SA-# -> SM-# -> FA-# -> FM-# (natural numeric)."""
    c = str(code_val or "").strip().upper()
    m = _CANONICAL_CODE_RE.match(c)
    if m:
        pfx = m.group(1).upper()
        num = int(m.group(2))
        return (_CODE_GROUP_ORDER.get(pfx, 4), num, c, fallback_seq)
    return (4, fallback_seq, c, fallback_seq)


def _infer_type_from_code(code_val: str, cat_hint: str = "") -> str:
    c = str(code_val or "").strip().upper()
    if c.startswith("SA-"):
        return "أساسي إنشاءات"
    if c.startswith("SM-"):
        return "إضافي إنشاءات"
    if c.startswith("FA-"):
        return "أساسي تشطيبات"
    if c.startswith("FM-"):
        return "إضافي تشطيبات"
    if cat_hint == CAT_MOD1:
        return "أساسي إنشاءات"
    if cat_hint == CAT_MOD15:
        return "أساسي تشطيبات"
    return "بند مقايسة"


def _load_master_boq_rate_map() -> Tuple[Dict[str, Dict[str, Any]], Dict[str, str]]:
    """
    تحميل قاعدة بيانات البنود وفئات الأسعار المرجعية من data/boq_templates_master.json.
    يعيد:
      - code_map: {CODE_UPPER: {"unit_price": float, "item_type": str, "category": str, "unit": str, "description": str}}
      - name_to_code: {normalized_item_name: CODE_UPPER}
    """
    code_map: Dict[str, Dict[str, Any]] = {}
    name_to_code: Dict[str, str] = {}
    raw_items: List[Dict[str, Any]] = []
    try:
        from utils.template_manager import load_master_templates
        tpl_data = load_master_templates()
        templates = tpl_data.get("templates", {}) if isinstance(tpl_data, dict) else {}
        for _, tpl in templates.items():
            if isinstance(tpl, dict) and isinstance(tpl.get("items"), list):
                raw_items.extend(tpl["items"])
    except Exception:
        pass

    if not raw_items:
        try:
            master_path = os.path.join(
                os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                "data",
                "boq_templates_master.json",
            )
            if os.path.exists(master_path):
                with open(master_path, "r", encoding="utf-8") as mf:
                    mdata = json.load(mf)
                for _, tpl in (mdata.get("templates") or {}).items():
                    if isinstance(tpl, dict) and isinstance(tpl.get("items"), list):
                        raw_items.extend(tpl["items"])
        except Exception:
            pass

    for it in raw_items:
        if not isinstance(it, dict):
            continue
        code_u = str(it.get("code") or "").strip().upper()
        if not code_u:
            continue
        cat_nm = str(it.get("category") or it.get("name") or "").strip()
        meta = {
            "unit_price": round(_parse_num(it.get("unit_price"), 0.0), 2),
            "item_type": str(it.get("item_type") or _infer_type_from_code(code_u)).strip(),
            "category": cat_nm,
            "unit": str(it.get("unit") or "").strip(),
            "description": str(it.get("description") or "").strip(),
        }
        code_map[code_u] = meta
        if cat_nm:
            name_to_code[_clean_item_title(cat_nm).lower()] = code_u
    return code_map, name_to_code


def _compute_price_variance(eff_rate: float, master_rate: Optional[float]) -> Tuple[str, str]:
    """حساب مؤشر انحراف السعر مقارنة بقاعدة بيانات الأسعار المرجعية (Master DB)."""
    if master_rate is None or master_rate <= 0:
        return "neutral", "⚪ غير مسعّر"
    diff = round(float(eff_rate) - float(master_rate), 2)
    if abs(diff) < 0.01:
        return "neutral", "⚪ مطابق (0%)"
    pct = (diff / float(master_rate)) * 100.0
    if diff > 0:
        return "above", f"🔴 +{pct:.1f}% أعلى"
    return "below", f"🟢 {pct:.1f}% أقل"


def _now_ts() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _parse_num(val: Any, default: float = 0.0) -> float:
    if val is None or val == "" or val == "—":
        return default
    if isinstance(val, (int, float)):
        if math.isnan(val) or math.isinf(val):
            return default
        return float(val)
    try:
        cleaned = str(val).replace(",", "").strip()
        if not cleaned or cleaned == "—":
            return default
        return float(cleaned)
    except Exception:
        return default


def _clean_item_title(raw_name: Any) -> str:
    s = str(raw_name or "").strip()
    return re.sub(r"^\d+\s*[-–.]\s*", "", s).strip()


# ═══════════════════════════════════════════════════════════════════════════════
#  2. SCHEMA NORMALIZATION & DATA PERSISTENCE LAYER (MODULE 1 & MODULE 15)
# ═══════════════════════════════════════════════════════════════════════════════

def normalize_rows_to_boq_df(rows: Any, default_cat_hint: Optional[str] = None) -> pd.DataFrame:
    """
    تحويل أي تمثيل لصفوف المقايسة (من Module 1 أو Module 15 أو سجلات محفوظة)
    إلى DataFrame قياسي موحد الأعمدة (UNIFIED_BOQ_COLUMNS) مع الحفاظ على كود البند
    ونوع البند واستبعاد صف الإجمالي.
    """
    if isinstance(rows, pd.DataFrame):
        if rows.empty:
            return pd.DataFrame(columns=UNIFIED_BOQ_COLUMNS)
        records_in = rows.to_dict(orient="records")
    elif isinstance(rows, list):
        records_in = rows
    else:
        return pd.DataFrame(columns=UNIFIED_BOQ_COLUMNS)

    master_code_map, master_name_to_code = _load_master_boq_rate_map()

    std_rows: List[Dict[str, Any]] = []
    seq_counter = 1

    for r in records_in:
        if not isinstance(r, dict):
            continue
        # Skip summary/total rows
        if r.get("is_total", False) or r.get("code") == "total_cost" or r.get("source_type") == "total":
            continue
        raw_item = (
            r.get(COL_ITEM)
            or r.get(_LEGACY_COL_ITEM)
            or r.get("clean_name")
            or r.get("category")
            or r.get("name")
            or r.get("البند Item")
            or r.get("البند")
            or ""
        )
        raw_item_str = str(raw_item).strip()
        if not raw_item_str:
            continue
        if "إجمالي التكلفة" in raw_item_str or "الإجمالي العام للتكلفة" in raw_item_str or "Grand Total Cost" in raw_item_str:
            continue

        clean_name = _clean_item_title(raw_item_str)

        # Extract or infer canonical BOQ code (SA-#, SM-#, FA-#, FM-#)
        raw_code = str(
            r.get(COL_CODE)
            or r.get("db_code")
            or r.get("code")
            or ""
        ).strip().upper()
        if not _CANONICAL_CODE_RE.match(raw_code):
            inferred_c = master_name_to_code.get(clean_name.lower(), "")
            if inferred_c:
                raw_code = inferred_c
            elif default_cat_hint == CAT_MOD1:
                raw_code = f"SM-{seq_counter}" if r.get("is_manual") else f"SA-{seq_counter}"
            elif default_cat_hint == CAT_MOD15:
                raw_code = f"FM-{seq_counter}" if r.get("is_manual") else f"FA-{seq_counter}"
            elif raw_code in ("TOTAL", "TOTAL_COST"):
                raw_code = ""

        item_type = str(
            r.get(COL_TYPE)
            or r.get("item_type")
            or (master_code_map.get(raw_code, {}).get("item_type") if raw_code else "")
            or _infer_type_from_code(raw_code, default_cat_hint or "")
        ).strip()

        desc = str(
            r.get(COL_DESC)
            or r.get(_LEGACY_COL_DESC)
            or r.get("desc")
            or r.get("description")
            or r.get("توصيف البند")
            or r.get("details")
            or ""
        ).strip()
        if not desc:
            desc = (
                master_code_map.get(raw_code, {}).get("description")
                or "توريد وتركيب وتنفيذ البند طبقاً للمواصفات الفنية وأصول الصناعة المعتمدة والكود المصري."
            )

        unit = str(
            r.get(COL_UNIT)
            or r.get(_LEGACY_COL_UNIT)
            or r.get("unit")
            or r.get("الوحدة (Unit)")
            or r.get("الوحدة")
            or master_code_map.get(raw_code, {}).get("unit")
            or "م² (m²)"
        ).strip()

        # Sync authoritative item name, engineering description, unit & type from central DB
        # for all matched SA-# / SM-# / FA-# / FM-# codes (preserving project qty & rate overrides)
        if raw_code and raw_code in master_code_map:
            _m_item = master_code_map[raw_code]
            if _m_item.get("category"):
                clean_name = str(_m_item["category"]).strip()
            if _m_item.get("description"):
                desc = str(_m_item["description"]).strip()
            if _m_item.get("unit"):
                unit = str(_m_item["unit"]).strip()
            if _m_item.get("item_type"):
                item_type = str(_m_item["item_type"]).strip()

        if COL_QTY in r:
            qty_val = _parse_num(r.get(COL_QTY), 0.0)
        elif _LEGACY_COL_QTY in r:
            qty_val = _parse_num(r.get(_LEGACY_COL_QTY), 0.0)
        elif "tot_qty_num" in r:
            qty_val = _parse_num(r.get("tot_qty_num"), 0.0)
        elif "tot_q" in r:
            qty_val = _parse_num(r.get("tot_q"), 0.0)
        else:
            qty_val = _parse_num(r.get("tot_qty"), 0.0)

        if COL_PRICE in r:
            u_price = _parse_num(r.get(COL_PRICE), 0.0)
        elif _LEGACY_COL_PRICE in r:
            u_price = _parse_num(r.get(_LEGACY_COL_PRICE), 0.0)
        elif "u_price" in r:
            u_price = _parse_num(r.get("u_price"), 0.0)
        elif "unit_price_num" in r:
            u_price = _parse_num(r.get("unit_price_num"), 0.0)
        else:
            u_price = _parse_num(r.get("unit_price"), 0.0)

        # Fallback to Master DB unit price if project record has no rate set
        if u_price <= 0.0 and raw_code and raw_code in master_code_map:
            m_rate = float(master_code_map[raw_code].get("unit_price", 0.0) or 0.0)
            if m_rate > 0.0:
                u_price = m_rate

        if COL_TOTAL in r:
            tot_cost = _parse_num(r.get(COL_TOTAL), round(qty_val * u_price, 2))
        elif _LEGACY_COL_TOTAL in r:
            tot_cost = _parse_num(r.get(_LEGACY_COL_TOTAL), round(qty_val * u_price, 2))
        elif "tot_cost_num" in r:
            tot_cost = _parse_num(r.get("tot_cost_num"), round(qty_val * u_price, 2))
        elif "tot_cost" in r:
            tot_cost = _parse_num(r.get("tot_cost"), round(qty_val * u_price, 2))
        else:
            tot_cost = round(qty_val * u_price, 2)

        if tot_cost <= 0.0 and qty_val > 0.0 and u_price > 0.0:
            tot_cost = round(qty_val * u_price, 2)

        std_rows.append({
            COL_SEQ: seq_counter,
            COL_CODE: raw_code,
            COL_TYPE: item_type,
            COL_ITEM: clean_name,
            COL_DESC: desc,
            COL_UNIT: unit,
            COL_QTY: round(qty_val, 2),
            COL_PRICE: round(u_price, 2),
            COL_TOTAL: round(tot_cost, 2),
        })
        seq_counter += 1

    if not std_rows:
        return pd.DataFrame(columns=UNIFIED_BOQ_COLUMNS)
    return pd.DataFrame(std_rows, columns=UNIFIED_BOQ_COLUMNS)


def _compute_df_signature(df: pd.DataFrame) -> str:
    if df is None or df.empty:
        return "empty"
    cols_use = [c for c in [COL_CODE, COL_ITEM, COL_DESC, COL_UNIT, COL_QTY, COL_PRICE, COL_TOTAL] if c in df.columns]
    payload = df[cols_use].to_dict(orient="records")
    raw_json = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    return hashlib.md5(raw_json.encode("utf-8")).hexdigest()


def _persist_boq_snapshot_to_project(project_name: str, save_key: str, snapshot_obj: Dict[str, Any]) -> None:
    """حفظ نسخة JSON من المقايسة المحدثة داخل بيانات المشروع في profiles.json و cfg."""
    if not project_name:
        return
    try:
        active_name = S.get_active_project_name()
        if active_name == project_name and "cfg" in st.session_state and isinstance(st.session_state["cfg"], dict):
            prev = st.session_state["cfg"].get(save_key)
            if not isinstance(prev, dict) or prev.get("sig") != snapshot_obj.get("sig"):
                st.session_state["cfg"][save_key] = snapshot_obj
                S.cfg_set(save_key, snapshot_obj)
                S.save_settings()
                return

        pdata = S.load_profiles_data()
        profiles = pdata.get("profiles", {})
        if project_name in profiles and isinstance(profiles[project_name], dict):
            proj_data = profiles[project_name].setdefault("data", {})
            prev_disk = proj_data.get(save_key)
            if not isinstance(prev_disk, dict) or prev_disk.get("sig") != snapshot_obj.get("sig"):
                proj_data[save_key] = snapshot_obj
                S.save_profiles_data(pdata)
    except Exception:
        pass


def _get_project_num_floors(pdata: Any) -> int:
    """استخلاص عدد الأدوار المحفوظ للمشروع (Module 1 أو Module 15) بدقة مع قيمة افتراضية 1."""
    if not isinstance(pdata, dict):
        return 1
    m15_nested = pdata.get("module_15_masonry_plaster")
    for val in (
        pdata.get("slab_n_floors"),
        pdata.get("num_floors"),
        pdata.get("floors_count"),
        pdata.get("m15_num_floors"),
        m15_nested.get("num_floors") if isinstance(m15_nested, dict) else None,
        m15_nested.get("slab_n_floors") if isinstance(m15_nested, dict) else None,
    ):
        if val is not None and str(val).strip() != "":
            try:
                n = int(float(val))
                if n >= 1:
                    return n
            except Exception:
                pass
    return 1


_FLOOR_MULTIPLIED_CANONICAL_SLOTS = frozenset({"SA-9", "SA-10"})


def _build_db_code_to_slot_map() -> Dict[str, str]:
    """Map current display codes (`SA-#`/`FA-#`) to their immutable canonical formula slots."""
    try:
        from utils.boq_master import get_master_items_by_code
        master_map = get_master_items_by_code()
        return {
            str(k).strip().upper(): str(v.get("canonical_slot") or k).strip().upper()
            for k, v in master_map.items()
            if isinstance(v, dict)
        }
    except Exception:
        return {}


def _resolve_row_floor_breakdown(
    code_raw: str,
    total_qty: float,
    proj_floors: int,
    code_to_slot: Optional[Dict[str, str]] = None,
) -> Tuple[float, int, float]:
    """
    Prompt #59: Split an item's total quantity into `(floor_qty, row_floors, total_qty)`:
      - Floor-multiplied items (`SA-9` Ceilings & `SA-10` Columns via immutable `canonical_slot`):
        `row_floors = max(1, int(proj_floors))`, `floor_qty = total_qty / row_floors`.
      - Single-instance items (foundations, slabs-on-grade, walkways, roof, single-level finishing):
        `row_floors = 1`, `floor_qty = total_qty`.
    """
    tot_q = round(float(total_qty or 0.0), 2)
    cu = str(code_raw or "").strip().upper()
    slot_u = (code_to_slot or {}).get(cu, cu)
    p_fl = max(1, int(proj_floors or 1))
    if slot_u in _FLOOR_MULTIPLIED_CANONICAL_SLOTS and p_fl > 1:
        raw_1f = tot_q / float(p_fl)
        q_1f_2 = round(raw_1f, 2)
        floor_q = q_1f_2 if abs(round(q_1f_2 * p_fl, 2) - tot_q) <= 0.015 else round(raw_1f, 4)
        return floor_q, p_fl, tot_q
    return tot_q, 1, tot_q


def save_mod1_project_boq(
    project_name: str,
    rows_data: Any,
    updated_at_override: Optional[str] = None,
    persist_disk: bool = True,
    num_floors: Optional[int] = None,
) -> pd.DataFrame:
    """
    حفظ جدول الحصر والتكلفة النهائي لـ Module 1 في:
      st.session_state["mod1_projects"][project_name] = {"boq_df": df, "updated_at": timestamp}
    وفي ملف التخزين المحلي للمشاريع (profiles.json).
    """
    if not project_name:
        return pd.DataFrame(columns=UNIFIED_BOQ_COLUMNS)

    df = normalize_rows_to_boq_df(rows_data, default_cat_hint=CAT_MOD1)
    sig = _compute_df_signature(df)

    mod1_reg = st.session_state.setdefault("mod1_projects", {})
    existing_mem = mod1_reg.get(project_name)

    # Check existing disk timestamp if signature unchanged
    disk_saved = None
    try:
        all_projs = S.get_all_projects()
        if project_name in all_projs:
            disk_saved = all_projs[project_name].get("data", {}).get("mod1_boq_saved")
    except Exception:
        pass

    if updated_at_override:
        ts = updated_at_override
    elif isinstance(existing_mem, dict) and existing_mem.get("_sig") == sig and existing_mem.get("updated_at"):
        ts = str(existing_mem["updated_at"])
    elif isinstance(disk_saved, dict) and disk_saved.get("sig") == sig and disk_saved.get("updated_at"):
        ts = str(disk_saved["updated_at"])
    else:
        ts = _now_ts()

    # Resolve actual floor count from project data if not explicitly passed
    _resolved_floors = int(num_floors) if isinstance(num_floors, (int, float)) and int(num_floors) >= 1 else None
    if _resolved_floors is None:
        try:
            _p_all = S.get_all_projects()
            if project_name in _p_all:
                _resolved_floors = _get_project_num_floors(_p_all[project_name].get("data", {}))
        except Exception:
            pass
    if _resolved_floors is None:
        _resolved_floors = 1

    mod1_reg[project_name] = {
        "boq_df": df,
        "updated_at": ts,
        "_sig": sig,
        "num_floors": _resolved_floors,
        "sa_schema_v3_walkways": True,
    }

    if persist_disk:
        snapshot = {
            "records": df.to_dict(orient="records"),
            "updated_at": ts,
            "sig": sig,
            "num_floors": _resolved_floors,
            "sa_schema_v3_walkways": True,
        }
        _persist_boq_snapshot_to_project(project_name, "mod1_boq_saved", snapshot)

    return df


def save_mod15_project_boq(
    project_name: str,
    rows_data: Any,
    updated_at_override: Optional[str] = None,
    persist_disk: bool = True,
) -> pd.DataFrame:
    """
    حفظ جدول الحصر والتكلفة النهائي لـ Module 15 في:
      st.session_state["mod15_projects"][project_name] = {"boq_df": df, "updated_at": timestamp}
    وفي ملف التخزين المحلي للمشاريع (profiles.json).
    """
    if not project_name:
        return pd.DataFrame(columns=UNIFIED_BOQ_COLUMNS)

    df = normalize_rows_to_boq_df(rows_data, default_cat_hint=CAT_MOD15)
    sig = _compute_df_signature(df)

    mod15_reg = st.session_state.setdefault("mod15_projects", {})
    existing_mem = mod15_reg.get(project_name)

    disk_saved = None
    try:
        all_projs = S.get_all_projects()
        if project_name in all_projs:
            disk_saved = all_projs[project_name].get("data", {}).get("mod15_boq_saved")
    except Exception:
        pass

    if updated_at_override:
        ts = updated_at_override
    elif isinstance(existing_mem, dict) and existing_mem.get("_sig") == sig and existing_mem.get("updated_at"):
        ts = str(existing_mem["updated_at"])
    elif isinstance(disk_saved, dict) and disk_saved.get("sig") == sig and disk_saved.get("updated_at"):
        ts = str(disk_saved["updated_at"])
    else:
        ts = _now_ts()

    mod15_reg[project_name] = {
        "boq_df": df,
        "updated_at": ts,
        "_sig": sig,
    }

    if persist_disk:
        snapshot = {
            "records": df.to_dict(orient="records"),
            "updated_at": ts,
            "sig": sig,
        }
        _persist_boq_snapshot_to_project(project_name, "mod15_boq_saved", snapshot)

    return df


# ═══════════════════════════════════════════════════════════════════════════════
#  3. AUTOMATIC HYDRATION FOR EXISTING SAVED PROJECTS IN PROFILES.JSON
# ═══════════════════════════════════════════════════════════════════════════════

def _get_prefixed_val(pdata: Dict[str, Any], prefix: str, key: str, default: Any) -> Any:
    pk = f"{prefix}{key}"
    if pk in pdata and pdata[pk] is not None:
        return pdata[pk]
    if key in pdata and pdata[key] is not None:
        return pdata[key]
    return default


def _compute_mod1_boq_from_saved_project_data(project_name: str, pdata: Dict[str, Any]) -> pd.DataFrame:
    """
    حساب جدول الحصر والتكلفة لـ Module 1 مباشرة من بيانات المشروع المحفوظة في profiles.json
    (في حال كان المشروع محفوظاً مسبقاً قبل فتح شاشة Module 1 في الجلسة الحالية).
    """
    try:
        from modules.flat_slab import (
            CW_DEFAULT_BASIC_DESCRIPTIONS,
            compute_column_geometry,
        )
        from modules.two_col_footings import classify_and_design_building_foundations
        from modules.ground_beam_layout import extract_structural_links_and_beams
        from modules.roof_beam_layout import extract_roof_beams_and_models
    except Exception:
        return pd.DataFrame(columns=UNIFIED_BOQ_COLUMNS)

    prefix = S.get_safe_profile_filename_prefix(project_name)

    n_lx = max(1, int(pdata.get("fs_n_lx", 2) or 2))
    n_ly = max(1, int(pdata.get("fs_n_ly", 2) or 2))
    lx_spans = [float(pdata.get(f"fs_lx_{i}", 6.0) or 6.0) for i in range(n_lx)]
    ly_spans = [float(pdata.get(f"fs_ly_{j}", 6.0) or 6.0) for j in range(n_ly)]
    c_left = float(pdata.get("fs_cant_left", 0.0) or 0.0)
    c_right = float(pdata.get("fs_cant_right", 0.0) or 0.0)
    c_btm = float(pdata.get("fs_cant_bottom", 0.0) or 0.0)
    c_top = float(pdata.get("fs_cant_top", 0.0) or 0.0)

    cantilevers = {"left": c_left, "right": c_right, "bottom": c_btm, "top": c_top}
    lx_tot_m = sum(lx_spans) + c_left + c_right
    ly_tot_m = sum(ly_spans) + c_btm + c_top
    grid_footprint_m2 = lx_tot_m * ly_tot_m

    # Subtract void panels if any
    x_coords = [0.0]
    for s in lx_spans:
        x_coords.append(x_coords[-1] + s)
    y_coords = [0.0]
    for s in ly_spans:
        y_coords.append(y_coords[-1] + s)

    void_area_m2 = 0.0
    void_panels = pdata.get("fs_void_panels") or []
    if isinstance(void_panels, list):
        for vp in void_panels:
            if isinstance(vp, (list, tuple)) and len(vp) >= 2:
                try:
                    vi, vj = int(vp[0]), int(vp[1])
                    if 0 <= vi < len(lx_spans) and 0 <= vj < len(ly_spans):
                        void_area_m2 += lx_spans[vi] * ly_spans[vj]
                except Exception:
                    pass

    bldg_footprint_m2 = max(0.0, grid_footprint_m2 - void_area_m2)
    bldg_perim_m = 2.0 * (lx_tot_m + ly_tot_m) if (lx_tot_m > 0 and ly_tot_m > 0) else 0.0

    ts_cm = float(pdata.get("slab_ts_initial", 20.0) or 20.0)
    num_floors = max(1, int(pdata.get("slab_n_floors", 1) or 1))
    fcu = float(pdata.get("slab_Fcu", 250.0) or 250.0)
    fy = float(pdata.get("slab_Fy", 4000.0) or 4000.0)
    gamma_c = float(pdata.get("slab_gamma_c", 2.5) or 2.5)
    sdl = float(pdata.get("slab_SDL", 0.15) or 0.15)
    wall_load = float(pdata.get("slab_wall_load", 0.50) or 0.50)
    ll = float(pdata.get("slab_LL", 0.25) or 0.25)
    col_sf = float(pdata.get("slab_col_safety_factor", 1.10) or 1.10)
    wu_slab = 1.4 * ((ts_cm / 100.0) * gamma_c + sdl + wall_load) + 1.6 * ll

    slab_conc_1f = bldg_footprint_m2 * (ts_cm / 100.0)
    v_slabs_conc = slab_conc_1f * num_floors

    col_b_dim = float(pdata.get("slab_bc", 30.0) or 30.0)
    col_c_dim = float(pdata.get("slab_tc", 50.0) or 50.0)
    col_props = pdata.get("fs_col_props") if isinstance(pdata.get("fs_col_props"), dict) else {}
    col_transforms = pdata.get("fs_col_transforms") if isinstance(pdata.get("fs_col_transforms"), dict) else {}
    edge_columns = pdata.get("fs_edge_columns") if isinstance(pdata.get("fs_edge_columns"), dict) else {}
    conf_col_dims = pdata.get("fs_confirmed_col_dims") if isinstance(pdata.get("fs_confirmed_col_dims"), dict) else {}
    col_models_src = pdata.get("fs_col_models_dict") if isinstance(pdata.get("fs_col_models_dict"), dict) else {}

    removed_raw = pdata.get("fs_removed_cols") or []
    removed_set = set()
    for rc in removed_raw:
        if isinstance(rc, (list, tuple)) and len(rc) >= 2:
            removed_set.add((int(rc[0]), int(rc[1])))
        elif isinstance(rc, str):
            removed_set.add(rc)

    zero_col_mode = bool(pdata.get("fs_zero_col_mode", False))
    placed_cols = pdata.get("fs_placed_cols")

    raw_col_entries: List[Dict[str, Any]] = []
    if isinstance(placed_cols, list) and (zero_col_mode or len(placed_cols) > 0):
        for idx_c, pc in enumerate(placed_cols):
            if isinstance(pc, dict):
                gx = float(pc.get("x", pc.get("grid_x_m", 0.0)))
                gy = float(pc.get("y", pc.get("grid_y_m", 0.0)))
                cid = str(pc.get("id") or f"C{idx_c + 1}")
                if cid in removed_set:
                    continue
                raw_col_entries.append({
                    "id": cid,
                    "orig_id": str(pc.get("orig_id") or cid),
                    "x": gx,
                    "y": gy,
                    "i": pc.get("i"),
                    "j": pc.get("j"),
                    "b_cm": pc.get("b_cm"),
                    "t_cm": pc.get("t_cm"),
                    "direction": pc.get("direction"),
                    "shift_x": pc.get("shift_x"),
                    "shift_y": pc.get("shift_y"),
                    "type": pc.get("type"),
                })
            elif isinstance(pc, (list, tuple)) and len(pc) >= 2:
                ci, cj = int(pc[0]), int(pc[1])
                if (ci, cj) in removed_set:
                    continue
                if 0 <= ci < len(x_coords) and 0 <= cj < len(y_coords):
                    raw_col_entries.append({
                        "id": f"C{cj * len(x_coords) + ci + 1}",
                        "orig_id": f"C{cj * len(x_coords) + ci + 1}",
                        "x": x_coords[ci],
                        "y": y_coords[cj],
                        "i": ci,
                        "j": cj,
                    })
            elif isinstance(pc, str) and pc.upper().startswith("C") and pc[1:].isdigit():
                if pc in removed_set:
                    continue
                idx0 = int(pc[1:]) - 1
                n_xi = len(x_coords)
                if n_xi > 0 and idx0 >= 0:
                    cj = idx0 // n_xi
                    ci = idx0 % n_xi
                    if 0 <= ci < len(x_coords) and 0 <= cj < len(y_coords) and (ci, cj) not in removed_set:
                        raw_col_entries.append({
                            "id": pc,
                            "orig_id": pc,
                            "x": x_coords[ci],
                            "y": y_coords[cj],
                            "i": ci,
                            "j": cj,
                        })
    elif not zero_col_mode:
        c_seq = 1
        for cj in range(len(y_coords)):
            for ci in range(len(x_coords)):
                if (ci, cj) in removed_set or f"{ci},{cj}" in removed_set:
                    continue
                raw_col_entries.append({
                    "id": f"C{c_seq}",
                    "orig_id": f"{ci},{cj}",
                    "x": x_coords[ci],
                    "y": y_coords[cj],
                    "i": ci,
                    "j": cj,
                })
                c_seq += 1

    # Estimate tributary load per column for foundation sizing fallback
    n_act_cols = len(raw_col_entries)
    avg_trib_area = (bldg_footprint_m2 / n_act_cols) if n_act_cols > 0 else 16.0

    fs_active_columns: List[Dict[str, Any]] = []
    col_plan_area_1f = 0.0

    x_min_b = -c_left
    x_max_b = sum(lx_spans) + c_right
    y_min_b = -c_btm
    y_max_b = sum(ly_spans) + c_top
    slab_bounds = {"x_min": x_min_b, "x_max": x_max_b, "y_min": y_min_b, "y_max": y_max_b}

    for c_item in raw_col_entries:
        gx = float(c_item["x"])
        gy = float(c_item["y"])
        cid = str(c_item["id"])
        orig_id = str(c_item["orig_id"])
        ci = c_item.get("i")
        cj = c_item.get("j")

        on_x_edge = abs(gx - 0.0) < 0.15 or abs(gx - sum(lx_spans)) < 0.15
        on_y_edge = abs(gy - 0.0) < 0.15 or abs(gy - sum(ly_spans)) < 0.15
        default_type = "Corner" if (on_x_edge and on_y_edge) else ("Edge" if (on_x_edge or on_y_edge) else "Interior")
        c_type = str(c_item.get("type") or default_type)

        c_prop = (
            col_props.get(orig_id)
            or col_props.get(cid)
            or (col_props.get(f"{ci},{cj}") if ci is not None and cj is not None else None)
            or {}
        )
        c_m_info = col_models_src.get(c_type)
        cd_conf = conf_col_dims.get(c_type) if isinstance(conf_col_dims, dict) else None

        if isinstance(cd_conf, dict) and cd_conf.get("b") and cd_conf.get("t"):
            c_w_cm = float(cd_conf["b"])
            c_d_cm = float(cd_conf["t"])
        elif isinstance(c_m_info, dict) and c_m_info.get("b_cm") and c_m_info.get("t_cm"):
            c_w_cm = float(c_m_info["b_cm"])
            c_d_cm = float(c_m_info["t_cm"])
        elif isinstance(c_prop, dict) and c_prop.get("b_cm") and c_prop.get("t_cm"):
            c_w_cm = float(c_prop["b_cm"])
            c_d_cm = float(c_prop["t_cm"])
        else:
            c_w_cm = float(c_item.get("b_cm") or col_b_dim)
            c_d_cm = float(c_item.get("t_cm") or col_c_dim)

        col_plan_area_1f += (c_w_cm / 100.0) * (c_d_cm / 100.0)

        c_trans = dict(
            col_transforms.get(orig_id)
            or col_transforms.get(cid)
            or (col_transforms.get(f"{ci},{cj}") if ci is not None and cj is not None else None)
            or {}
        )
        if isinstance(c_prop, dict):
            for tk in ("direction", "shift_x", "shift_y"):
                if not c_trans.get(tk) and c_prop.get(tk):
                    c_trans[tk] = c_prop[tk]
        for tk in ("direction", "shift_x", "shift_y"):
            if not c_trans.get(tk) and c_item.get(tk):
                c_trans[tk] = c_item[tk]

        geom = compute_column_geometry(gx, gy, c_w_cm, c_d_cm, c_trans)
        trib_factor = 0.45 if c_type == "Corner" else (0.70 if c_type == "Edge" else 1.15)
        pu_1f = float(c_prop.get("pu_1f", avg_trib_area * trib_factor * wu_slab * col_sf)) if isinstance(c_prop, dict) else (avg_trib_area * trib_factor * wu_slab * col_sf)
        pu_tot = pu_1f * num_floors

        is_edge = bool(
            (isinstance(edge_columns, dict) and edge_columns.get(orig_id, {}).get("is_edge") == "Yes")
            or (isinstance(edge_columns, dict) and edge_columns.get(cid, {}).get("is_edge") == "Yes")
        )
        c_mark = "C1" if c_type == "Interior" else ("C2" if c_type == "Edge" else "C3")

        fs_active_columns.append({
            "id": cid,
            "orig_id": orig_id,
            "type": c_type,
            "is_edge_col": is_edge,
            "x": geom["center_x"],
            "y": geom["center_y"],
            "center_x": geom["center_x"],
            "center_y": geom["center_y"],
            "bc": geom["bc"],
            "tc": geom["tc"],
            "b_cm": c_w_cm,
            "t_cm": c_d_cm,
            "model_mark": c_mark,
            "col_spec_str": f"{c_mark} = {int(round(c_w_cm))}*{int(round(c_d_cm))} cm",
            "pu_tot": pu_tot,
            "grid_x": "",
            "grid_y": "",
            "grid_x_m": gx,
            "grid_y_m": gy,
            "x_min": geom["x_min"],
            "x_max": geom["x_max"],
            "y_min": geom["y_min"],
            "y_max": geom["y_max"],
            "width_m": geom["width_m"],
            "height_m": geom["height_m"],
            "width_cm": geom["width_cm"],
            "height_cm": geom["height_cm"],
            "direction": geom["direction"],
            "shift_x": geom["shift_x"],
            "shift_y": geom["shift_y"],
            "edge_dir": "",
            "i": ci,
            "j": cj,
        })

    ftg_qnet = float(pdata.get("ftg_q_all", 1.5) or 1.5)
    ftg_fcu = float(pdata.get("ftg_Fcu", fcu) or fcu)
    ftg_fy = float(pdata.get("ftg_Fy", fy) or fy)
    ftg_cov = float(pdata.get("ftg_cover", 7.0) or 7.0)
    ftg_phi_idx = int(pdata.get("ftg_Phi_index", 2) or 2)
    ftg_phi_list = [12, 16, 18, 22, 25]
    ftg_phi = ftg_phi_list[min(max(0, ftg_phi_idx), len(ftg_phi_list) - 1)]
    ftg_overrides = pdata.get("confirmed_manual_footings") if isinstance(pdata.get("confirmed_manual_footings"), dict) else {}

    ftg_analysis: Dict[str, Any] = {}
    gb_analysis: Dict[str, Any] = {}
    rb_analysis: Dict[str, Any] = {}

    if fs_active_columns:
        try:
            ftg_analysis = classify_and_design_building_foundations(
                active_columns=fs_active_columns,
                neighbor_col_ids=[],
                col_b_dim=col_b_dim,
                col_c_dim=col_c_dim,
                q_all_net=ftg_qnet,
                fcu=ftg_fcu,
                fy=ftg_fy,
                cov=ftg_cov,
                phi=ftg_phi,
                num_floors=num_floors,
                edge_columns=edge_columns,
                slab_bounds=slab_bounds,
                col_transforms=col_transforms,
                col_props=col_props,
                user_overrides=ftg_overrides,
                col_models=col_models_src,
            )
        except Exception:
            ftg_analysis = {}

        try:
            gb_level_type = str(_get_prefixed_val(pdata, prefix, "gb_level_type", "Above Footing Level"))
            gb_b_unified = float(_get_prefixed_val(pdata, prefix, "gb_b_unified", 25.0))
            gb_overrides = pdata.get("gb_overrides") if isinstance(pdata.get("gb_overrides"), dict) else {}
            gb_analysis = extract_structural_links_and_beams(
                active_columns=fs_active_columns,
                ftg_analysis=ftg_analysis,
                b_unified=gb_b_unified,
                level_type=gb_level_type,
                has_wall=bool(_get_prefixed_val(pdata, prefix, "gb_has_wall", True)),
                h_wall=float(_get_prefixed_val(pdata, prefix, "gb_h_wall", 3.0)),
                t_wall=float(_get_prefixed_val(pdata, prefix, "gb_t_wall", 12.0)),
                gamma_brick=float(_get_prefixed_val(pdata, prefix, "gb_gamma_brick", 1.80)),
                axial_tie_ratio=float(_get_prefixed_val(pdata, prefix, "gb_axial_tie_ratio", 0.10)),
                fcu=ftg_fcu,
                fy=ftg_fy,
                cover_cm=4.0,
                phi_bot=int(_get_prefixed_val(pdata, prefix, "gb_phi_bot", 16)),
                phi_top=int(_get_prefixed_val(pdata, prefix, "gb_phi_top", 12)),
                phi_st=int(_get_prefixed_val(pdata, prefix, "gb_phi_st", 8)),
                phi_side=int(_get_prefixed_val(pdata, prefix, "gb_phi_side", 10)),
                stirrups_per_m=int(_get_prefixed_val(pdata, prefix, "gb_stirrups_m", 6)),
                user_overrides=gb_overrides,
            )
        except Exception:
            gb_analysis = {}

    drop_beams = pdata.get("fs_drop_beams") if isinstance(pdata.get("fs_drop_beams"), list) else []
    if drop_beams and fs_active_columns:
        try:
            rb_analysis = extract_roof_beams_and_models(
                active_columns=fs_active_columns,
                drop_beams=drop_beams,
                cantilevers=cantilevers,
                Lx_spans=lx_spans,
                Ly_spans=ly_spans,
                ts_cm=ts_cm,
                Wu_slab=wu_slab,
                Fcu=fcu,
                Fy=fy,
                b_unified=float(_get_prefixed_val(pdata, prefix, "rb_b_unified", 25.0)),
                has_wall=False,
                h_wall=0.0,
                t_wall=0.0,
                gamma_brick=1.80,
                phi_bot=int(_get_prefixed_val(pdata, prefix, "rb_phi_bot", 16)),
                phi_top=int(_get_prefixed_val(pdata, prefix, "rb_phi_top", 12)),
                phi_st=int(_get_prefixed_val(pdata, prefix, "rb_phi_st", 8)),
                phi_side=int(_get_prefixed_val(pdata, prefix, "rb_phi_side", 10)),
                stirrups_per_m=int(_get_prefixed_val(pdata, prefix, "rb_stirrups_m", 6)),
                user_overrides=pdata.get("rb_overrides") if isinstance(pdata.get("rb_overrides"), dict) else {},
                slab_bounds=slab_bounds,
            )
        except Exception:
            rb_analysis = {}

    iso_ftgs = ftg_analysis.get("isolated_footings", []) if isinstance(ftg_analysis, dict) else []
    comb_ftgs = ftg_analysis.get("combined_footings", []) if isinstance(ftg_analysis, dict) else []
    edge_straps = ftg_analysis.get("edge_strap_footings", []) if isinstance(ftg_analysis, dict) else []
    corner_straps = ftg_analysis.get("corner_strap_footings", []) if isinstance(ftg_analysis, dict) else []

    v_ftgs_rc = 0.0
    all_ftg_ts_cm: List[float] = []
    for f in iso_ftgs:
        lm = float(f.get("L_cm", 150.0)) / 100.0
        bm = float(f.get("B_cm", 150.0)) / 100.0
        t_cm = float(f.get("t_cm", 50.0))
        all_ftg_ts_cm.append(t_cm)
        v_ftgs_rc += lm * bm * (t_cm / 100.0)
    for cf in comb_ftgs:
        lcm = float(cf.get("Lc_cm", 300.0)) / 100.0
        bcm = float(cf.get("Bc_cm", 180.0)) / 100.0
        tc_cm = float(cf.get("tc_cm", 60.0))
        all_ftg_ts_cm.append(tc_cm)
        v_ftgs_rc += lcm * bcm * (tc_cm / 100.0)
    for sf in edge_straps:
        r9 = sf.get("calc_res", {})
        l1 = float(r9.get("L1", sf.get("L1", 2.0)))
        b1 = float(r9.get("B1", sf.get("B1", 2.0)))
        t1_cm = float(r9.get("t1_cm", sf.get("t1", 55.0)))
        l2 = float(r9.get("L2", sf.get("L2", 2.2)))
        b2 = float(r9.get("B2", sf.get("B2", 2.2)))
        t2_cm = float(r9.get("t2_cm", sf.get("t2", 50.0)))
        all_ftg_ts_cm.extend([t1_cm, t2_cm])
        v_ftgs_rc += (l1 * b1 * (t1_cm / 100.0)) + (l2 * b2 * (t2_cm / 100.0))
    for dsf in corner_straps:
        r10 = dsf.get("calc_res", {})
        rec10 = dsf.get("rec", {})
        l1x = float(r10.get("L1x", rec10.get("L1x", dsf.get("L1x", 2.3))))
        l1y = float(r10.get("L1y", rec10.get("L1y", dsf.get("L1y", 1.8))))
        t1_cm = float(r10.get("t1_cm", rec10.get("t1", dsf.get("t1", 60.0))))
        l2x = float(r10.get("L2x", rec10.get("L2x", dsf.get("L2x", 2.5))))
        l2y = float(r10.get("L2y", rec10.get("L2y", dsf.get("L2y", 2.5))))
        t2_cm = float(r10.get("t2_cm", rec10.get("t2", dsf.get("t2", 50.0))))
        all_ftg_ts_cm.extend([t1_cm, t2_cm])
        v_ftgs_rc += (l1x * l1y * (t1_cm / 100.0)) + (l2x * l2y * (t2_cm / 100.0))

    avg_ftg_t_m = (sum(all_ftg_ts_cm) / len(all_ftg_ts_cm) / 100.0) if all_ftg_ts_cm else 0.50

    gb_list = gb_analysis.get("ground_beams", []) if isinstance(gb_analysis, dict) else []
    gb_models = gb_analysis.get("models_dict", {}) if isinstance(gb_analysis, dict) else {}
    if gb_models:
        avg_gb_t_m = sum(float(m.get("t_cm", 60.0)) for m in gb_models.values()) / len(gb_models) / 100.0
        avg_gb_b_m = sum(float(m.get("b_cm", 25.0)) for m in gb_models.values()) / len(gb_models) / 100.0
    elif gb_list:
        avg_gb_t_m = sum(float(b.get("t_calc", 60.0)) for b in gb_list) / len(gb_list) / 100.0
        avg_gb_b_m = sum(float(b.get("b_cm", 25.0)) for b in gb_list) / len(gb_list) / 100.0
    else:
        avg_gb_t_m = 0.60
        avg_gb_b_m = 0.25

    v_gb_conc = float(gb_analysis.get("boq", {}).get("conc_vol_rc", 0.0)) if isinstance(gb_analysis, dict) else 0.0
    v_beams_1f = float(rb_analysis.get("boq", {}).get("conc_vol_rc", 0.0)) if isinstance(rb_analysis, dict) else 0.0
    v_beams_conc = v_beams_1f * num_floors

    cw_df_m = float(_get_prefixed_val(pdata, prefix, "cw_df_m", 1.50))
    cw_h_above_m = float(_get_prefixed_val(pdata, prefix, "cw_h_above_m", 0.60))
    cw_t_wall_m = float(_get_prefixed_val(pdata, prefix, "cw_t_wall_m", 0.25))
    cw_brick_l_cm = float(_get_prefixed_val(pdata, prefix, "cw_brick_l_cm", 25.0))
    cw_brick_w_cm = float(_get_prefixed_val(pdata, prefix, "cw_brick_w_cm", 12.0))
    cw_brick_h_cm = float(_get_prefixed_val(pdata, prefix, "cw_brick_h_cm", 6.0))
    cw_t_pc_ftg_cm = float(_get_prefixed_val(pdata, prefix, "cw_t_pc_ftg_cm", 10.0))
    cw_t_pc_gb_cm = float(_get_prefixed_val(pdata, prefix, "cw_t_pc_gb_cm", 10.0))
    cw_t_rc_floor_cm = float(_get_prefixed_val(pdata, prefix, "cw_t_rc_floor_cm", 15.0))
    cw_col_h_clear_m = float(_get_prefixed_val(pdata, prefix, "cw_col_h_clear_m", 3.00))
    cw_sidewalk_w_m = float(_get_prefixed_val(pdata, prefix, "cw_sidewalk_w_m", 1.00))
    cw_t_pc_ground_slab_cm = float(_get_prefixed_val(pdata, prefix, "cw_t_pc_ground_slab_cm", 10.0))
    cw_pc_ground_incl_sidewalk = bool(_get_prefixed_val(pdata, prefix, "cw_pc_ground_incl_sidewalk", False))
    cw_t_rc_ground_slab_cm = float(_get_prefixed_val(pdata, prefix, "cw_t_rc_ground_slab_cm", 15.0))
    cw_rc_ground_incl_sidewalk = bool(_get_prefixed_val(pdata, prefix, "cw_rc_ground_incl_sidewalk", False))
    cw_qty_factor = float(_get_prefixed_val(pdata, prefix, "cw_qty_factor", 1.20))

    gb_lvl_cw = str(_get_prefixed_val(pdata, prefix, "gb_level_type", "Above Footing Level"))
    t_pc_cw_m = cw_t_pc_ftg_cm / 100.0
    if "At Footing Level" in gb_lvl_cw:
        sub_gb_top_from_bot = t_pc_cw_m + max(avg_ftg_t_m, avg_gb_t_m)
    else:
        sub_gb_top_from_bot = min(cw_df_m, t_pc_cw_m + avg_ftg_t_m + avg_gb_t_m)
    auto_h_wall_m = round(max(0.20, (cw_df_m - sub_gb_top_from_bot) + cw_h_above_m), 2)
    cw_h_wall_m = float(_get_prefixed_val(pdata, prefix, "cw_h_wall_m", auto_h_wall_m))

    h_neck_sub = max(0.0, cw_df_m - t_pc_cw_m - avg_ftg_t_m)
    auto_col_h_from_ftg_m = round(
        max(0.50, h_neck_sub + cw_h_above_m + (cw_t_rc_floor_cm / 100.0) + (cw_col_h_clear_m * num_floors)),
        2,
    )
    saved_col_h_ftg = float(_get_prefixed_val(pdata, prefix, "cw_col_h_from_ftg_m", 0.0))
    cw_col_h_from_ftg_m = saved_col_h_ftg if saved_col_h_ftg > 0.0 else auto_col_h_from_ftg_m

    # Prompt #50 & #53: SA-4 & SA-6 cover building footprint ONLY; SA-5 & SA-7 cover external walkways
    sidewalk_area_m2 = ((bldg_perim_m * cw_sidewalk_w_m) + (4.0 * (cw_sidewalk_w_m ** 2))) if cw_sidewalk_w_m > 0.0 else 0.0
    pc_ground_area_m2 = bldg_footprint_m2
    v_pc_ground_slab = pc_ground_area_m2 * (cw_t_pc_ground_slab_cm / 100.0)
    v_pc_walkway_slab = sidewalk_area_m2 * (cw_t_pc_ground_slab_cm / 100.0)
    rc_ground_area_m2 = bldg_footprint_m2
    v_rc_ground_slab = rc_ground_area_m2 * (cw_t_rc_ground_slab_cm / 100.0)
    v_rc_walkway_slab = sidewalk_area_m2 * (cw_t_rc_ground_slab_cm / 100.0)

    is_gb_at_ftg = ("At Footing Level" in gb_lvl_cw)
    L_gb_net_m = sum(float(b.get("clear_span_m", b.get("span_m", 0.0))) for b in gb_list)
    if L_gb_net_m <= 0.0 and gb_models:
        L_gb_net_m = sum(float(m.get("total_len_m", 0.0)) for m in gb_models.values())

    pc_end_deduct_m = 0.20 if (is_gb_at_ftg and cw_t_pc_ftg_cm > 0) else 0.0
    if gb_list:
        L_gb_conc_m = sum(
            float(b.get("clear_span_ftg_m", b.get("clear_span_m", 0.0)))
            if is_gb_at_ftg
            else float(b.get("clear_span_m", b.get("span_m", 0.0)))
            for b in gb_list
        )
        area_pc_gb_m2 = sum(
            (
                max(0.0, float(b.get("clear_span_ftg_m", b.get("clear_span_m", 0.0))) - pc_end_deduct_m)
                if is_gb_at_ftg
                else float(b.get("clear_span_m", b.get("span_m", 0.0)))
            ) * ((float(b.get("b_cm", avg_gb_b_m * 100.0)) + 20.0) / 100.0)
            for b in gb_list
        )
    else:
        L_gb_conc_m = L_gb_net_m
        area_pc_gb_m2 = L_gb_net_m * (avg_gb_b_m + 0.20)

    # Prompt #52: SA-8 = مكعب خرسانة الأعمدة للدور الواحد × عدد الأدوار (بنفس فلسفة SA-7)
    v_cols_1f = col_plan_area_1f * cw_col_h_clear_m
    v_cols_conc = v_cols_1f * num_floors

    pc_proj_exc_m = 0.20 if cw_t_pc_ftg_cm > 0 else 0.0
    ftg_exc_area_m2 = 0.0
    ftg_boq_exc_area_m2 = 0.0
    ftg_sides_area_m2 = 0.0
    ftg_top_area_m2 = 0.0

    for f in iso_ftgs:
        lf = float(f.get("L_cm", 150.0)) / 100.0
        bf = float(f.get("B_cm", 150.0)) / 100.0
        tf = float(f.get("t_cm", 50.0)) / 100.0
        ftg_exc_area_m2 += (lf + 0.20) * (bf + 0.20)
        ftg_boq_exc_area_m2 += (lf + pc_proj_exc_m) * (bf + pc_proj_exc_m)
        ftg_sides_area_m2 += 2.0 * (lf + bf) * tf
        ftg_top_area_m2 += lf * bf
    for cf in comb_ftgs:
        lcf = float(cf.get("Lc_cm", 300.0)) / 100.0
        bcf = float(cf.get("Bc_cm", 180.0)) / 100.0
        tcf = float(cf.get("tc_cm", 60.0)) / 100.0
        ftg_exc_area_m2 += (lcf + 0.20) * (bcf + 0.20)
        ftg_boq_exc_area_m2 += (lcf + pc_proj_exc_m) * (bcf + pc_proj_exc_m)
        ftg_sides_area_m2 += 2.0 * (lcf + bcf) * tcf
        ftg_top_area_m2 += lcf * bcf
    for sf in edge_straps:
        r9 = sf.get("calc_res", {})
        l1 = float(r9.get("L1", sf.get("L1", 2.0)))
        b1 = float(r9.get("B1", sf.get("B1", 2.0)))
        t1 = float(r9.get("t1_cm", sf.get("t1", 55.0))) / 100.0
        l2 = float(r9.get("L2", sf.get("L2", 2.2)))
        b2 = float(r9.get("B2", sf.get("B2", 2.2)))
        t2 = float(r9.get("t2_cm", sf.get("t2", 50.0))) / 100.0
        ftg_exc_area_m2 += (l1 + 0.20) * (b1 + 0.20) + (l2 + 0.20) * (b2 + 0.20)
        ftg_boq_exc_area_m2 += (l1 + pc_proj_exc_m) * (b1 + pc_proj_exc_m) + (l2 + pc_proj_exc_m) * (b2 + pc_proj_exc_m)
        ftg_sides_area_m2 += 2.0 * (l1 + b1) * t1 + 2.0 * (l2 + b2) * t2
        ftg_top_area_m2 += (l1 * b1) + (l2 * b2)
    for dsf in corner_straps:
        r10 = dsf.get("calc_res", {})
        rec10 = dsf.get("rec", {})
        l1x = float(r10.get("L1x", rec10.get("L1x", dsf.get("L1x", 2.3))))
        l1y = float(r10.get("L1y", rec10.get("L1y", dsf.get("L1y", 1.8))))
        t1 = float(r10.get("t1_cm", dsf.get("t1", 60.0))) / 100.0
        l2x = float(r10.get("L2x", rec10.get("L2x", dsf.get("L2x", 2.5))))
        l2y = float(r10.get("L2y", rec10.get("L2y", dsf.get("L2y", 2.5))))
        t2 = float(r10.get("t2_cm", dsf.get("t2", 50.0))) / 100.0
        ftg_exc_area_m2 += (l1x + 0.20) * (l1y + 0.20) + (l2x + 0.20) * (l2y + 0.20)
        ftg_boq_exc_area_m2 += (l1x + pc_proj_exc_m) * (l1y + pc_proj_exc_m) + (l2x + pc_proj_exc_m) * (l2y + pc_proj_exc_m)
        ftg_sides_area_m2 += 2.0 * (l1x + l1y) * t1 + 2.0 * (l2x + l2y) * t2
        ftg_top_area_m2 += (l1x * l1y) + (l2x * l2y)

    if ftg_boq_exc_area_m2 <= 0.0:
        ftg_boq_exc_area_m2 = ftg_exc_area_m2

    v_ftgs_exc_by_vol = ftg_boq_exc_area_m2 * cw_df_m
    v_pc_ftg_floor = ftg_exc_area_m2 * (cw_t_pc_ftg_cm / 100.0)
    v_pc_gb = area_pc_gb_m2 * (cw_t_pc_gb_cm / 100.0)
    v_rc_floor = bldg_footprint_m2 * (cw_t_rc_floor_cm / 100.0)

    n_gb_spans = len(gb_list)
    if gb_list:
        trench_pc_deduct = 0.20 if cw_t_pc_ftg_cm > 0 else 0.0
        L_gb_trench_outside = sum(
            max(0.0, float(b.get("clear_span_ftg_m", b.get("clear_span_m", 0.0))) - trench_pc_deduct)
            for b in gb_list
        )
    else:
        L_gb_trench_outside = max(0.0, L_gb_net_m - n_gb_spans * 0.80)
    v_gb_trench_exc = L_gb_trench_outside * (avg_gb_b_m + 0.20) * min(cw_df_m, avg_gb_t_m + 0.20)
    v_excavation = (ftg_exc_area_m2 * cw_df_m) + v_gb_trench_exc

    v_col_necks_sub = col_plan_area_1f * h_neck_sub
    v_sub_conc_below_ngl = v_ftgs_rc + v_pc_ftg_floor + v_gb_conc + v_pc_gb + v_col_necks_sub
    v_backfill_sub = max(0.0, v_excavation - v_sub_conc_below_ngl)

    walls_plan_area_m2 = L_gb_net_m * cw_t_wall_m
    net_fill_area_above_m2 = max(0.0, bldg_footprint_m2 - walls_plan_area_m2 - col_plan_area_1f)
    v_backfill_above = net_fill_area_above_m2 * cw_h_above_m

    v_masonry_m3 = L_gb_net_m * cw_t_wall_m * cw_h_wall_m
    v_one_brick = ((cw_brick_l_cm + 1.0) / 100.0) * ((cw_brick_w_cm + 1.0) / 100.0) * ((cw_brick_h_cm + 1.0) / 100.0)
    n_bricks_total = int(math.ceil(v_masonry_m3 / max(1e-6, v_one_brick))) if v_masonry_m3 > 0 else 0

    if gb_list:
        gb_sides_area_m2 = sum(
            2.0
            * (
                float(b.get("clear_span_ftg_m", b.get("clear_span_m", 0.0)))
                if is_gb_at_ftg
                else float(b.get("clear_span_m", b.get("span_m", 0.0)))
            )
            * (float(b.get("exec_t_cm", b.get("t_calc", avg_gb_t_m * 100.0))) / 100.0)
            for b in gb_list
        )
    else:
        gb_sides_area_m2 = 2.0 * L_gb_conc_m * avg_gb_t_m
    masonry_sides_area_m2 = 2.0 * L_gb_net_m * cw_h_wall_m
    area_damp_proof_m2 = ftg_sides_area_m2 + ftg_top_area_m2 + gb_sides_area_m2 + masonry_sides_area_m2

    # Live basic & additional structural items exclusively from data/boq_templates_master.json
    from utils.boq_master import (
        get_master_additional_items,
        get_master_basic_items,
    )
    from utils.template_manager import MOD1_CORE_CODE_MAP

    master_basic_sa = get_master_basic_items("structural")
    master_add_sm = get_master_additional_items("structural")
    master_sm_map = {str(it["code"]).upper(): it for it in master_add_sm if it.get("code")}

    # Exact geometric quantity mappings for SA-1 .. SA-12 (Prompt #53)
    sa_net_qty_map: Dict[str, float] = {
        "SA-1": round(v_ftgs_exc_by_vol, 2),
        "SA-2": round(v_backfill_sub + v_backfill_above, 2),
        "SA-3": round(v_pc_ftg_floor + v_pc_gb, 2),
        "SA-4": round(v_pc_ground_slab, 2),
        "SA-5": round(v_pc_walkway_slab, 2),
        "SA-6": round(v_rc_ground_slab, 2),
        "SA-7": round(v_rc_walkway_slab, 2),
        "SA-8": round(v_ftgs_rc + v_gb_conc, 2),
        "SA-9": round(v_slabs_conc + v_beams_conc, 2),
        "SA-10": round(v_cols_conc, 2),
        "SA-11": float(n_bricks_total),
        "SA-12": round(area_damp_proof_m2, 2),
    }
    sa_legacy_exc_id_map: Dict[str, str] = {
        "SA-1": "auto_excavation",
        "SA-2": "auto_5",
        "SA-3": "auto_4",
        "SA-4": "auto_pc_ground_slab",
        "SA-5": "auto_pc_walkway_slab",
        "SA-6": "auto_rc_ground_slab",
        "SA-7": "auto_rc_walkway_slab",
        "SA-8": "auto_3",
        "SA-9": "auto_1",
        "SA-10": "auto_2",
        "SA-11": "auto_6",
        "SA-12": "auto_9",
    }

    # Project-isolated rates (mod1_project_rates > legacy cw_rate_* > master DB unit_rate)
    proj_rates_saved = pdata.get("mod1_project_rates")
    if not isinstance(proj_rates_saved, dict):
        proj_rates_saved = {}
    proj_rates_norm = {
        str(k).strip().upper(): round(max(0.0, _parse_num(v, 0.0)), 2)
        for k, v in proj_rates_saved.items()
        if str(k).strip()
    }

    deleted_codes_raw = pdata.get("mod1_deleted_boq_codes") or []
    deleted_codes_set = {str(c).strip().upper() for c in deleted_codes_raw if str(c).strip()} if isinstance(deleted_codes_raw, list) else set()
    exc_ids = _get_prefixed_val(pdata, prefix, "cw_permanently_excluded_boq_ids", [])
    exc_set = set(exc_ids) if isinstance(exc_ids, list) else set()

    rows_out: List[Dict[str, Any]] = []
    for db_it in master_basic_sa:
        sa_code = str(db_it.get("code") or "").strip().upper()
        if not sa_code or sa_code in deleted_codes_set:
            continue
        slot_code = str(db_it.get("canonical_slot") or sa_code).strip().upper()
        legacy_exc_id = sa_legacy_exc_id_map.get(slot_code, "")
        if legacy_exc_id and legacy_exc_id in exc_set:
            continue

        db_rate = round(float(db_it.get("unit_rate", db_it.get("unit_price", 0.0)) or 0.0), 2)
        if sa_code in proj_rates_norm:
            u_price = proj_rates_norm[sa_code]
        elif slot_code in proj_rates_norm:
            u_price = proj_rates_norm[slot_code]
        else:
            rk = (MOD1_CORE_CODE_MAP.get(slot_code) or MOD1_CORE_CODE_MAP.get(sa_code) or {}).get("rate_key")
            u_price = round(float(_get_prefixed_val(pdata, prefix, rk, db_rate)), 2) if rk else db_rate

        net_q = float(sa_net_qty_map.get(slot_code, 0.0) or 0.0)
        tot_q = round(net_q * cw_qty_factor, 2)
        tot_cost = round(tot_q * u_price, 2)

        rows_out.append({
            "db_code": sa_code,
            "item_type": str(db_it.get("item_type") or "أساسي إنشاءات").strip(),
            "clean_name": str(db_it.get("name") or db_it.get("category") or sa_code).strip(),
            "desc": str(db_it.get("description") or "").strip(),
            "unit": str(db_it.get("unit") or "").strip(),
            "tot_qty_num": tot_q,
            "u_price": u_price,
            "tot_cost_num": tot_cost,
            "is_total": False,
        })

    # Selected SM-# additional structural items for this project
    sel_sm_raw = pdata.get("mod1_selected_sm_codes") or []
    sm_qtys_raw = pdata.get("mod1_sm_quantities") or {}
    if isinstance(sel_sm_raw, list) and sel_sm_raw:
        sm_qtys_norm = {
            str(k).strip().upper(): round(max(0.0, _parse_num(v, 0.0)), 2)
            for k, v in (sm_qtys_raw.items() if isinstance(sm_qtys_raw, dict) else [])
        }
        seen_sm = set()
        for raw_sm in sel_sm_raw:
            sm_code = str(raw_sm or "").strip().upper()
            if not sm_code or sm_code in seen_sm or sm_code in deleted_codes_set or sm_code not in master_sm_map:
                continue
            seen_sm.add(sm_code)
            sm_it = master_sm_map[sm_code]
            db_rate = round(float(sm_it.get("unit_rate", sm_it.get("unit_price", 0.0)) or 0.0), 2)
            u_price = proj_rates_norm.get(sm_code, db_rate)
            tot_q = round(float(sm_qtys_norm.get(sm_code, 0.0) or 0.0), 2)
            tot_cost = round(tot_q * u_price, 2)
            rows_out.append({
                "db_code": sm_code,
                "item_type": str(sm_it.get("item_type") or "إضافي إنشاءات").strip(),
                "clean_name": str(sm_it.get("name") or sm_it.get("category") or sm_code).strip(),
                "desc": str(sm_it.get("description") or "").strip(),
                "unit": str(sm_it.get("unit") or "").strip(),
                "tot_qty_num": tot_q,
                "u_price": u_price,
                "tot_cost_num": tot_cost,
                "is_total": False,
                "is_manual": True,
            })

    return normalize_rows_to_boq_df(rows_out, default_cat_hint=CAT_MOD1)


def _compute_mod15_boq_from_saved_project_data(project_name: str, pdata: Dict[str, Any]) -> pd.DataFrame:
    """
    حساب جدول الحصر والتكلفة لـ Module 15 في بيئة معزولة تماماً (Isolated Session Snapshot)
    للمشاريع المحفوظة مسبقاً في profiles.json دون المساس بحالة المشروع النشط الحالي.
    """
    try:
        import modules.module_15_masonry_plaster as m15_mod
    except Exception:
        return pd.DataFrame(columns=UNIFIED_BOQ_COLUMNS)

    # Snapshot all m15-related keys in st.session_state so active state is untouched
    # (Exclude legacy Agreement & W.O widget/state keys during Module 15 BOQ hydration)
    def _is_m15_masonry_key(key_name: str) -> bool:
        if key_name.startswith(("m15_agr_", "m15_wo_", "m15_agreement_wo")):
            return False
        return key_name.startswith("m15_") or key_name.startswith("_m15_")

    saved_keys_backup: Dict[str, Any] = {}
    existed_keys = set()
    keys_to_guard = [
        k for k in list(st.session_state.keys())
        if _is_m15_masonry_key(k) or k in ("cfg", "module_15_data", "_active_profile_name")
    ]
    for k in keys_to_guard:
        existed_keys.add(k)
        saved_keys_backup[k] = st.session_state[k]

    try:
        # Clear m15_* masonry keys temporarily and inject target project's cfg
        for k in list(st.session_state.keys()):
            if _is_m15_masonry_key(k) or k == "module_15_data":
                st.session_state.pop(k, None)

        temp_cfg = dict(pdata)
        st.session_state["cfg"] = temp_cfg
        st.session_state["_active_profile_name"] = project_name

        m15_nested = temp_cfg.get("module_15_masonry_plaster", {})
        if isinstance(m15_nested, dict):
            st.session_state["module_15_data"] = dict(m15_nested)
            if "plaster_qty_factor" in m15_nested:
                st.session_state["m15_plaster_qty_factor"] = float(m15_nested.get("plaster_qty_factor", 1.00) or 1.00)
            if "item_descriptions" in m15_nested and isinstance(m15_nested["item_descriptions"], dict):
                st.session_state["m15_item_descriptions"] = dict(m15_nested["item_descriptions"])

        m15_mod._init_state()
        rule_k = st.session_state.get("m15_plaster_deduction_rule", "ecp")
        boq_res = m15_mod._compute_plaster_boq_data(rule_key=rule_k)
        items_list = boq_res.get("boq_items_list", [])
        return normalize_rows_to_boq_df(items_list)
    except Exception:
        return pd.DataFrame(columns=UNIFIED_BOQ_COLUMNS)
    finally:
        # Restore exact original st.session_state
        for k in list(st.session_state.keys()):
            if _is_m15_masonry_key(k) or k in ("cfg", "module_15_data", "_active_profile_name"):
                if k not in existed_keys:
                    st.session_state.pop(k, None)
        for k, v in saved_keys_backup.items():
            st.session_state[k] = v


DEFAULT_EMPTY_BOQ_BANNER_TITLE = "المقايسة الهندسية الموحدة وحصر الكميات والتكلفة"


def _extract_project_data_and_modules(pinfo: Any) -> Tuple[Dict[str, Any], Optional[set], set]:
    """Extract `(pdata, enabled_set_or_none, deleted_idxs)` from a saved project entry."""
    if not isinstance(pinfo, dict):
        return {}, None, set()
    pdata = pinfo.get("data", pinfo) if isinstance(pinfo.get("data"), dict) else pinfo
    if not isinstance(pdata, dict):
        return {}, None, set()

    trash = pdata.get("deleted_modules_trash", {})
    deleted_idxs = {int(k) for k in trash.keys() if str(k).isdigit()} if isinstance(trash, dict) else set()

    enabled_raw = pdata.get("enabled_modules")
    if not isinstance(enabled_raw, list) or len(enabled_raw) == 0:
        for alt_k in ("active_modules", "modules"):
            alt_v = pdata.get(alt_k)
            if isinstance(alt_v, list) and len(alt_v) > 0:
                enabled_raw = alt_v
                break

    if isinstance(enabled_raw, list) and len(enabled_raw) > 0:
        enabled_tokens = set()
        for x in enabled_raw:
            if isinstance(x, bool):
                continue
            if isinstance(x, int):
                if x not in deleted_idxs:
                    enabled_tokens.add(x)
            else:
                xs = str(x).strip().lower()
                if xs.isdigit():
                    xi = int(xs)
                    if xi not in deleted_idxs:
                        enabled_tokens.add(xi)
                elif xs:
                    enabled_tokens.add(xs)
        return pdata, enabled_tokens, deleted_idxs

    return pdata, None, deleted_idxs


def project_has_module_1(pinfo: Any) -> bool:
    """Return True strictly when the saved project has Module 1 (idx 0) enabled."""
    pdata, enabled_tokens, deleted_idxs = _extract_project_data_and_modules(pinfo)
    if not pdata:
        return False
    if 0 in deleted_idxs:
        return False
    if enabled_tokens is not None:
        return (0 in enabled_tokens) or bool(enabled_tokens.intersection({"module1", "mod1", "module_1"}))
    # Legacy fallback when enabled_modules list is absent
    return bool(
        ("mod1_boq_saved" in pdata)
        or (isinstance(pdata.get("module1"), dict) and pdata["module1"])
        or (isinstance(pdata.get("mod1"), dict) and pdata["mod1"])
        or (pdata.get("fs_n_lx") is not None)
    )


def project_has_module_15(pinfo: Any) -> bool:
    """Return True strictly when the saved project has Module 15 (idx 14) enabled."""
    pdata, enabled_tokens, deleted_idxs = _extract_project_data_and_modules(pinfo)
    if not pdata:
        return False
    if 14 in deleted_idxs:
        return False
    if enabled_tokens is not None:
        return (14 in enabled_tokens) or bool(enabled_tokens.intersection({"module15", "mod15", "module_15"}))
    # Legacy fallback when enabled_modules list is absent
    m15 = pdata.get("module_15_masonry_plaster")
    return bool(
        ("mod15_boq_saved" in pdata)
        or (isinstance(pdata.get("module15"), dict) and pdata["module15"])
        or (isinstance(pdata.get("mod15"), dict) and pdata["mod15"])
        or (isinstance(m15, dict) and bool(m15.get("col_placed")))
    )


def get_projects_with_module1(all_projects: Dict[str, Any]) -> List[str]:
    """Return sorted project names that strictly include Module 1."""
    if not isinstance(all_projects, dict):
        return []
    return sorted([pname for pname, pinfo in all_projects.items() if project_has_module_1(pinfo)])


def get_projects_with_module15(all_projects: Dict[str, Any]) -> List[str]:
    """Return sorted project names that strictly include Module 15."""
    if not isinstance(all_projects, dict):
        return []
    return sorted([pname for pname, pinfo in all_projects.items() if project_has_module_15(pinfo)])


def hydrate_all_projects_boq_registries() -> Tuple[Dict[str, Dict[str, Any]], Dict[str, Dict[str, Any]]]:
    """
    مزامنة وتجهيز قواميس المشاريع:
      - st.session_state["mod1_projects"][project_name] = {"boq_df": df, "updated_at": timestamp}
      - st.session_state["mod15_projects"][project_name] = {"boq_df": df, "updated_at": timestamp}
    لكافة المشاريع المحفوظة والمحسوبة في النظام، مع التصفية الصارمة حسب الموديول الفعلي.
    """
    mod1_reg: Dict[str, Dict[str, Any]] = st.session_state.setdefault("mod1_projects", {})
    mod15_reg: Dict[str, Dict[str, Any]] = st.session_state.setdefault("mod15_projects", {})

    all_projects = S.get_all_projects()
    eligible_m1 = set(get_projects_with_module1(all_projects))
    eligible_m15 = set(get_projects_with_module15(all_projects))

    # Prune deleted or non-matching projects from memory registries
    for stale_k in [k for k in list(mod1_reg.keys()) if k not in eligible_m1]:
        mod1_reg.pop(stale_k, None)
    for stale_k in [k for k in list(mod15_reg.keys()) if k not in eligible_m15]:
        mod15_reg.pop(stale_k, None)

    for pname, pinfo in all_projects.items():
        if not isinstance(pinfo, dict):
            continue
        pdata = pinfo.get("data", {})
        if not isinstance(pdata, dict):
            continue

        proj_ts = str(pinfo.get("updated_at") or pinfo.get("last_used_at") or pinfo.get("created_at") or _now_ts())
        proj_floors = _get_project_num_floors(pdata)

        # ── 1. Module 1 Projects (strictly enabled idx 0) ──
        if pname in eligible_m1:
            mem_entry = mod1_reg.get(pname)
            disk_saved = pdata.get("mod1_boq_saved")
            _mem_valid = (
                isinstance(mem_entry, dict)
                and isinstance(mem_entry.get("boq_df"), pd.DataFrame)
                and len(mem_entry["boq_df"]) > 0
                and bool(mem_entry.get("sa_schema_v3_walkways", False))
                and int(mem_entry.get("num_floors", 0) or 0) == proj_floors
            )
            _disk_valid = (
                isinstance(disk_saved, dict)
                and isinstance(disk_saved.get("records"), list)
                and len(disk_saved["records"]) > 0
                and bool(disk_saved.get("sa_schema_v3_walkways", False))
                and int(disk_saved.get("num_floors", 0) or 0) == proj_floors
            )
            if _mem_valid:
                # Re-sync metadata (name/description/unit/type) live from data/boq_templates_master.json
                mem_entry["boq_df"] = normalize_rows_to_boq_df(mem_entry["boq_df"], default_cat_hint=CAT_MOD1)
                mem_entry["num_floors"] = proj_floors
            elif _disk_valid:
                df_disk = normalize_rows_to_boq_df(disk_saved["records"], default_cat_hint=CAT_MOD1)
                ts_disk = str(disk_saved.get("updated_at") or proj_ts)
                mod1_reg[pname] = {
                    "boq_df": df_disk,
                    "updated_at": ts_disk,
                    "_sig": str(disk_saved.get("sig") or _compute_df_signature(df_disk)),
                    "num_floors": proj_floors,
                    "sa_schema_v3_walkways": True,
                }
            else:
                df_calc = _compute_mod1_boq_from_saved_project_data(pname, pdata)
                save_mod1_project_boq(pname, df_calc, updated_at_override=proj_ts, persist_disk=True, num_floors=proj_floors)

        # ── 2. Module 15 Projects (strictly enabled idx 14) ──
        if pname in eligible_m15:
            mem_entry15 = mod15_reg.get(pname)
            disk_saved15 = pdata.get("mod15_boq_saved")
            if isinstance(mem_entry15, dict) and isinstance(mem_entry15.get("boq_df"), pd.DataFrame):
                # Re-sync metadata (name/description/unit/type) live from data/boq_templates_master.json
                mem_entry15["boq_df"] = normalize_rows_to_boq_df(mem_entry15["boq_df"], default_cat_hint=CAT_MOD15)
                mem_entry15["num_floors"] = proj_floors
            elif isinstance(disk_saved15, dict) and isinstance(disk_saved15.get("records"), list):
                df_disk15 = normalize_rows_to_boq_df(disk_saved15["records"], default_cat_hint=CAT_MOD15)
                ts_disk15 = str(disk_saved15.get("updated_at") or proj_ts)
                mod15_reg[pname] = {
                    "boq_df": df_disk15,
                    "updated_at": ts_disk15,
                    "_sig": str(disk_saved15.get("sig") or _compute_df_signature(df_disk15)),
                    "num_floors": proj_floors,
                }
            else:
                df_calc15 = _compute_mod15_boq_from_saved_project_data(pname, pdata)
                save_mod15_project_boq(pname, df_calc15, updated_at_override=proj_ts, persist_disk=True)
                if pname in mod15_reg and isinstance(mod15_reg[pname], dict):
                    mod15_reg[pname]["num_floors"] = proj_floors

    return mod1_reg, mod15_reg


# ═══════════════════════════════════════════════════════════════════════════════
#  4. SMART AUTO-MATCH & MERGE ENGINE (PD.CONCAT + SEQUENTIAL RENUMBERING)
# ═══════════════════════════════════════════════════════════════════════════════

def _normalize_project_base_name(name: str) -> str:
    """تطبيع اسم المشروع لاستخلاص الجذر الأساسي للربط الذكي (Auto-Match)."""
    if not name or name == NONE_OPTION:
        return ""
    s = str(name).strip().lower()
    # Remove common copy/discipline tags in parentheses or trailing dashes
    s = re.sub(
        r"[\(\[\{]\s*(?:نسخة|نسخه|copy|مباني|تشطيبات|محارة|خرسانة|خرسانه|انشائي|إنشائي|مستورد|finishing|masonry|plastering|concrete|structural|module\s*\d+|موديول\s*\d+|\d+)\s*[\)\]\}]",
        " ",
        s,
        flags=re.IGNORECASE,
    )
    s = re.sub(
        r"(?:[-–_]\s*|\s+)(?:مباني|تشطيبات|محارة|خرسانة|خرسانه|انشائي|إنشائي|finishing|masonry|plastering|concrete|structural|module\s*\d+|موديول\s*\d+)\s*$",
        "",
        s,
        flags=re.IGNORECASE,
    )
    s = re.sub(r"\s+", " ", s).strip(" -–_")
    return s


def find_auto_matched_mod15_project(mod1_selected: str, mod15_project_names: List[str]) -> Tuple[str, str]:
    """
    البحث الذكي عن مشروع مطابق في قائمة Module 15 عند اختيار مشروع في قائمة Module 1.
    يُرجع: (matched_project_name_or_NONE, match_mode: 'exact' | 'smart' | 'none')
    """
    if not mod1_selected or mod1_selected == NONE_OPTION or not mod15_project_names:
        return NONE_OPTION, "none"

    # 1. Exact name match
    if mod1_selected in mod15_project_names:
        return mod1_selected, "exact"

    # 2. Case-insensitive exact match
    m1_clean = mod1_selected.strip().lower()
    for cand in mod15_project_names:
        if cand.strip().lower() == m1_clean:
            return cand, "exact"

    # 3. Normalized root-name match (e.g. "Control room (نسخة)" <-> "Control room (مباني)")
    base_m1 = _normalize_project_base_name(mod1_selected)
    if base_m1 and len(base_m1) >= 3:
        for cand in mod15_project_names:
            base_cand = _normalize_project_base_name(cand)
            if base_cand and base_cand == base_m1:
                return cand, "smart"

    return NONE_OPTION, "none"


def _is_valid_proj_selection(val: Any) -> bool:
    s = str(val or "").strip()
    return bool(s) and s not in (NONE_OPTION, UNSELECTED_PLACEHOLDER)


def _aggregate_module_projects_boq(
    project_names: List[str],
    reg: Dict[str, Dict[str, Any]],
    cat_label: str,
    master_code_map: Dict[str, Dict[str, Any]],
    unit_rate_overrides: Optional[Dict[str, float]] = None,
) -> Tuple[pd.DataFrame, str, List[str]]:
    """
    تجميع بنود المقايسة عبر عدة مشاريع مختارة لنفس الموديول (Module 1 أو Module 15):
      - تجميع البنود المتطابقة حسب كود البند (كود البند) أو اسم البند عند غياب الكود.
      - جمع الكمية الإجمالية (Sum of Quantities) عبر جميع المشاريع المختارة.
      - حساب الإجمالي المالي الدقيق كمجموع (project_qty * project_unit_rate).
      - حساب فئة السعر الفعلية/المرجّحة ومؤشر انحراف السعر مقارنة بقاعدة البيانات المرجعية.
    """
    valid_projs: List[str] = []
    seen_p = set()
    for p in project_names:
        if _is_valid_proj_selection(p) and p in reg and p not in seen_p:
            seen_p.add(p)
            valid_projs.append(p)

    if not valid_projs:
        return pd.DataFrame(columns=INTEGRATED_BOQ_COLUMNS), "—", []

    grouped: Dict[str, Dict[str, Any]] = {}
    order_keys: List[str] = []
    latest_ts = "—"

    for pname in valid_projs:
        entry = reg.get(pname, {})
        ts_p = str(entry.get("updated_at") or "").strip()
        if ts_p and (latest_ts == "—" or ts_p > latest_ts):
            latest_ts = ts_p
        df_p = normalize_rows_to_boq_df(entry.get("boq_df"), default_cat_hint=cat_label)
        if df_p.empty:
            continue
        for _, r in df_p.iterrows():
            code_u = str(r.get(COL_CODE) or "").strip().upper()
            item_nm = str(r.get(COL_ITEM) or "").strip()
            grp_key = code_u if code_u else f"NAME::{item_nm.lower()}"
            qty_v = _parse_num(r.get(COL_QTY), 0.0)
            rate_v = _parse_num(r.get(COL_PRICE), 0.0)
            tot_v = _parse_num(r.get(COL_TOTAL), round(qty_v * rate_v, 2))
            if tot_v <= 0.0 and qty_v > 0.0 and rate_v > 0.0:
                tot_v = round(qty_v * rate_v, 2)

            if grp_key not in grouped:
                order_keys.append(grp_key)
                grouped[grp_key] = {
                    "code": code_u,
                    "type": str(r.get(COL_TYPE) or _infer_type_from_code(code_u, cat_label)).strip(),
                    "cat": cat_label,
                    "item": item_nm,
                    "desc": str(r.get(COL_DESC) or "").strip(),
                    "unit": str(r.get(COL_UNIT) or "").strip(),
                    "qty_sum": 0.0,
                    "cost_sum": 0.0,
                    "rates_seen": [],
                    "first_idx": len(order_keys),
                }
            g = grouped[grp_key]
            g["qty_sum"] += qty_v
            g["cost_sum"] += tot_v
            if rate_v > 0.0:
                g["rates_seen"].append(rate_v)
            if not g["desc"] and str(r.get(COL_DESC) or "").strip():
                g["desc"] = str(r.get(COL_DESC) or "").strip()

    overrides_clean: Dict[str, float] = {}
    if isinstance(unit_rate_overrides, dict):
        for ok, ov in unit_rate_overrides.items():
            oku = str(ok or "").strip().upper()
            if not oku:
                continue
            try:
                ovf = round(float(ov), 2)
                if ovf >= 0.0:
                    overrides_clean[oku] = ovf
            except Exception:
                pass

    rows_out: List[Dict[str, Any]] = []
    for k in order_keys:
        g = grouped[k]
        code_u = g["code"]
        qty_sum = round(g["qty_sum"], 2)
        cost_sum = round(g["cost_sum"], 2)
        m_meta = master_code_map.get(code_u, {}) if code_u else {}
        m_rate = float(m_meta.get("unit_price", 0.0) or 0.0) if m_meta else None

        if code_u and code_u in overrides_clean:
            eff_rate = overrides_clean[code_u]
            cost_sum = round(qty_sum * eff_rate, 2)
        elif qty_sum > 0.0:
            eff_rate = round(cost_sum / qty_sum, 2)
        elif g["rates_seen"]:
            eff_rate = round(sum(g["rates_seen"]) / len(g["rates_seen"]), 2)
        elif m_rate and m_rate > 0.0:
            eff_rate = round(m_rate, 2)
        else:
            eff_rate = 0.0

        _, var_label = _compute_price_variance(eff_rate, m_rate)

        rows_out.append({
            COL_SEQ: g["first_idx"],
            COL_CODE: code_u,
            COL_TYPE: g["type"],
            COL_CAT: g["cat"],
            COL_ITEM: g["item"],
            COL_DESC: g["desc"],
            COL_UNIT: g["unit"],
            COL_QTY: qty_sum,
            COL_PRICE: eff_rate,
            COL_VAR: var_label,
            COL_TOTAL: cost_sum,
        })

    rows_out.sort(key=lambda x: _boq_code_sort_key(x[COL_CODE], int(x[COL_SEQ])))
    for idx_s, row_d in enumerate(rows_out, start=1):
        row_d[COL_SEQ] = idx_s

    if not rows_out:
        return pd.DataFrame(columns=INTEGRATED_BOQ_COLUMNS), latest_ts, valid_projs
    return pd.DataFrame(rows_out, columns=INTEGRATED_BOQ_COLUMNS), latest_ts, valid_projs


def merge_integrated_boq(
    master_project_name: str,
    mod1_project_name: Any,
    mod15_project_name: Any,
    mod1_reg: Dict[str, Dict[str, Any]],
    mod15_reg: Dict[str, Dict[str, Any]],
    unit_rate_overrides: Optional[Dict[str, float]] = None,
) -> Dict[str, Any]:
    """
    تجميع ودمج جداول الحصر والتكلفة عبر مشروع واحد أو عدة مشاريع مختارة من:
      - Module 1 (SA-# & SM-#)
      - Module 15 (FA-# & FM-#)
    بترتيب هندسي قياسي (SA-# -> SM-# -> FA-# -> FM-#) مع حساب الكميات المجمعة
    وفئات الأسعار الفعلية ومؤشر السعر مقارنة بقاعدة البيانات المرجعية.
    """
    mod1_list = list(mod1_project_name) if isinstance(mod1_project_name, (list, tuple)) else [mod1_project_name]
    mod15_list = list(mod15_project_name) if isinstance(mod15_project_name, (list, tuple)) else [mod15_project_name]

    master_code_map, _ = _load_master_boq_rate_map()

    df_mod1_agg, mod1_ts, used_m1 = _aggregate_module_projects_boq(
        mod1_list, mod1_reg, CAT_MOD1, master_code_map, unit_rate_overrides=unit_rate_overrides
    )
    df_mod15_agg, mod15_ts, used_m15 = _aggregate_module_projects_boq(
        mod15_list, mod15_reg, CAT_MOD15, master_code_map, unit_rate_overrides=unit_rate_overrides
    )

    frames_to_concat: List[pd.DataFrame] = []
    if not df_mod1_agg.empty:
        frames_to_concat.append(df_mod1_agg[INTEGRATED_BOQ_COLUMNS])
    if not df_mod15_agg.empty:
        frames_to_concat.append(df_mod15_agg[INTEGRATED_BOQ_COLUMNS])

    if frames_to_concat:
        integrated_df = pd.concat(frames_to_concat, ignore_index=True)
        # Canonical engineering sort: SA-# -> SM-# -> FA-# -> FM-#
        sort_keys = [
            _boq_code_sort_key(row[COL_CODE], idx_i)
            for idx_i, (_, row) in enumerate(integrated_df.iterrows(), start=1)
        ]
        integrated_df["_sort_key"] = sort_keys
        integrated_df = integrated_df.sort_values(by="_sort_key", kind="mergesort").drop(columns=["_sort_key"]).reset_index(drop=True)
        integrated_df[COL_SEQ] = list(range(1, len(integrated_df) + 1))
        integrated_df = integrated_df[INTEGRATED_BOQ_COLUMNS]
    else:
        integrated_df = pd.DataFrame(columns=INTEGRATED_BOQ_COLUMNS)

    df_mod1_clean = df_mod1_agg[UNIFIED_BOQ_COLUMNS].copy() if not df_mod1_agg.empty else pd.DataFrame(columns=UNIFIED_BOQ_COLUMNS)
    df_mod15_clean = df_mod15_agg[UNIFIED_BOQ_COLUMNS].copy() if not df_mod15_agg.empty else pd.DataFrame(columns=UNIFIED_BOQ_COLUMNS)

    if not df_mod1_clean.empty:
        df_mod1_clean = df_mod1_clean.reset_index(drop=True)
        df_mod1_clean[COL_SEQ] = list(range(1, len(df_mod1_clean) + 1))
    if not df_mod15_clean.empty:
        df_mod15_clean = df_mod15_clean.reset_index(drop=True)
        df_mod15_clean[COL_SEQ] = list(range(1, len(df_mod15_clean) + 1))

    mod1_cost = round(float(df_mod1_clean[COL_TOTAL].sum()) if not df_mod1_clean.empty else 0.0, 2)
    mod15_cost = round(float(df_mod15_clean[COL_TOTAL].sum()) if not df_mod15_clean.empty else 0.0, 2)
    grand_total_cost = round(mod1_cost + mod15_cost, 2)

    mod1_pct = round((mod1_cost / grand_total_cost) * 100.0, 2) if grand_total_cost > 0 else 0.0
    mod15_pct = round((mod15_cost / grand_total_cost) * 100.0, 2) if grand_total_cost > 0 else 0.0

    clean_master = (master_project_name or "").strip() or DEFAULT_EMPTY_BOQ_BANNER_TITLE
    mod1_label = " + ".join(used_m1) if used_m1 else None
    mod15_label = " + ".join(used_m15) if used_m15 else None

    # ── Build Ordered Per-Project BOQ Packages (مشروع مشروع) ──
    ordered_proj_names: List[str] = []
    for p_nm in used_m1:
        if p_nm not in ordered_proj_names:
            ordered_proj_names.append(p_nm)
    for p_nm in used_m15:
        if p_nm not in ordered_proj_names:
            ordered_proj_names.append(p_nm)

    ordered_projects: List[Dict[str, Any]] = []
    for p_nm in ordered_proj_names:
        has_p_m1 = p_nm in used_m1
        has_p_m15 = p_nm in used_m15

        df_p_m1 = pd.DataFrame(columns=INTEGRATED_BOQ_COLUMNS)
        ts_p_m1 = "—"
        if has_p_m1:
            df_p_m1, ts_p_m1, _ = _aggregate_module_projects_boq(
                [p_nm], mod1_reg, CAT_MOD1, master_code_map, unit_rate_overrides=unit_rate_overrides
            )

        df_p_m15 = pd.DataFrame(columns=INTEGRATED_BOQ_COLUMNS)
        ts_p_m15 = "—"
        if has_p_m15:
            df_p_m15, ts_p_m15, _ = _aggregate_module_projects_boq(
                [p_nm], mod15_reg, CAT_MOD15, master_code_map, unit_rate_overrides=unit_rate_overrides
            )

        p_frames: List[pd.DataFrame] = []
        if not df_p_m1.empty:
            p_frames.append(df_p_m1[INTEGRATED_BOQ_COLUMNS])
        if not df_p_m15.empty:
            p_frames.append(df_p_m15[INTEGRATED_BOQ_COLUMNS])

        if p_frames:
            p_items_df = pd.concat(p_frames, ignore_index=True)
            p_sort_keys = [
                _boq_code_sort_key(row[COL_CODE], idx_k)
                for idx_k, (_, row) in enumerate(p_items_df.iterrows(), start=1)
            ]
            p_items_df["_sort_key"] = p_sort_keys
            p_items_df = (
                p_items_df.sort_values(by="_sort_key", kind="mergesort")
                .drop(columns=["_sort_key"])
                .reset_index(drop=True)
            )
            p_items_df[COL_SEQ] = list(range(1, len(p_items_df) + 1))
            p_items_df = p_items_df[INTEGRATED_BOQ_COLUMNS]
        else:
            p_items_df = pd.DataFrame(columns=INTEGRATED_BOQ_COLUMNS)

        p_struct_sub = round(float(df_p_m1[COL_TOTAL].sum()) if not df_p_m1.empty else 0.0, 2)
        p_finish_sub = round(float(df_p_m15[COL_TOTAL].sum()) if not df_p_m15.empty else 0.0, 2)
        p_grand = round(p_struct_sub + p_finish_sub, 2)
        p_ts = max([t for t in (ts_p_m1, ts_p_m15) if t and t != "—"], default="—")

        p_floors = None
        if has_p_m1 and isinstance(mod1_reg.get(p_nm), dict) and mod1_reg[p_nm].get("num_floors"):
            p_floors = int(mod1_reg[p_nm]["num_floors"])
        elif has_p_m15 and isinstance(mod15_reg.get(p_nm), dict) and mod15_reg[p_nm].get("num_floors"):
            p_floors = int(mod15_reg[p_nm]["num_floors"])
        if not p_floors or p_floors < 1:
            try:
                _all_p_fl = S.get_all_projects()
                if p_nm in _all_p_fl:
                    p_floors = _get_project_num_floors(_all_p_fl[p_nm].get("data", {}))
            except Exception:
                pass
        p_floors = max(1, int(p_floors or 1))

        ordered_projects.append({
            "name": p_nm,
            "num_floors": p_floors,
            "has_mod1": has_p_m1,
            "has_mod15": has_p_m15,
            "structural_subtotal": p_struct_sub,
            "finishing_subtotal": p_finish_sub,
            "project_grand_total": p_grand,
            "items_count": int(len(p_items_df)),
            "structural_count": int(len(df_p_m1)),
            "finishing_count": int(len(df_p_m15)),
            "updated_at": p_ts,
            "items_df": p_items_df,
        })

    return {
        "master_project_name": clean_master,
        "generated_at": _now_ts(),
        "mod1_project": mod1_label,
        "mod15_project": mod15_label,
        "mod1_projects": used_m1,
        "mod15_projects": used_m15,
        "ordered_projects": ordered_projects,
        "mod1_updated_at": mod1_ts,
        "mod15_updated_at": mod15_ts,
        "mod1_count": int(len(df_mod1_clean)),
        "mod15_count": int(len(df_mod15_clean)),
        "total_count": int(sum(p["items_count"] for p in ordered_projects)),
        "mod1_cost": mod1_cost,
        "mod15_cost": mod15_cost,
        "grand_total_cost": grand_total_cost,
        "mod1_pct": mod1_pct,
        "mod15_pct": mod15_pct,
        "integrated_df": integrated_df,
        "mod1_df": df_mod1_clean,
        "mod15_df": df_mod15_clean,
    }


# ═══════════════════════════════════════════════════════════════════════════════
#  5. AUDIO COMPLETION CHIME NOTIFICATION
# ═══════════════════════════════════════════════════════════════════════════════

def play_integrated_boq_completion_sound(nonce: str = "") -> None:
    """تشغيل تنبيه صوتي احترافي متناغم فور اكتمال تجميع وحساب المقايسة الشاملة."""
    def _host_chime():
        try:
            import winsound
            winsound.Beep(880, 95)
            time.sleep(0.03)
            winsound.Beep(1175, 145)
        except Exception:
            pass

    threading.Thread(target=_host_chime, daemon=True).start()

    try:
        tok = nonce or str(int(time.time() * 1000))
        html_audio = f"""<!DOCTYPE html><html><head><meta charset="utf-8"></head>
        <body style="margin:0;padding:0;overflow:hidden;background:transparent;">
        <!-- m16-chime-{tok} -->
        <script>
        (function() {{
            try {{
                var pWin = window.parent || window;
                if (pWin.__m16_last_chime_tok === "{tok}") return;
                pWin.__m16_last_chime_tok = "{tok}";
                var AudioCtx = pWin.AudioContext || pWin.webkitAudioContext || window.AudioContext || window.webkitAudioContext;
                if (!AudioCtx) return;
                var ctx = new AudioCtx();
                if (ctx.state === 'suspended') {{ ctx.resume().catch(function(){{}}); }}
                var now = ctx.currentTime + 0.01;
                var notes = [
                    {{ freq: 587.33, start: 0.00, dur: 0.14, gain: 0.22 }},
                    {{ freq: 880.00, start: 0.11, dur: 0.16, gain: 0.26 }},
                    {{ freq: 1174.66, start: 0.22, dur: 0.28, gain: 0.30 }}
                ];
                notes.forEach(function(n) {{
                    var osc = ctx.createOscillator();
                    var g = ctx.createGain();
                    osc.type = 'triangle';
                    osc.frequency.setValueAtTime(n.freq, now + n.start);
                    g.gain.setValueAtTime(0.0001, now + n.start);
                    g.gain.linearRampToValueAtTime(n.gain, now + n.start + 0.02);
                    g.gain.exponentialRampToValueAtTime(0.0001, now + n.start + n.dur);
                    osc.connect(g);
                    g.connect(ctx.destination);
                    osc.start(now + n.start);
                    osc.stop(now + n.start + n.dur + 0.01);
                }});
            }} catch(e) {{}}
        }})();
        </script></body></html>"""
        render_html_iframe(html_audio, height=1, width=1)
    except Exception:
        pass


# ═══════════════════════════════════════════════════════════════════════════════
#  6. PROFESSIONAL 3-SHEET EXCEL EXPORT ENGINE
# ═══════════════════════════════════════════════════════════════════════════════

def format_master_excel_filename(master_project_name: str) -> str:
    """تنسيق اسم ملف الـ Excel ليكون بصيغة {Master_Project_Name}_Integrated_BOQ.xlsx أو Integrated_Survey_BOQ.xlsx عند ترك العنوان فارغاً."""
    raw = (master_project_name or "").strip()
    if not raw or raw == DEFAULT_EMPTY_BOQ_BANNER_TITLE:
        return "Integrated_Survey_BOQ.xlsx"
    safe = re.sub(r'[\\/:*?"<>|]+', "_", raw)
    safe = re.sub(r"\s+", "_", safe).strip("_- ")
    if not safe:
        return "Integrated_Survey_BOQ.xlsx"
    # Avoid duplicating suffix if user already wrote "..._Integrated_BOQ"
    safe_stripped = re.sub(r"(?i)[_-]*integrated[_-]*boq$", "", safe).strip("_- ")
    base = safe_stripped if safe_stripped else safe
    return f"{base}_Integrated_BOQ.xlsx"


def _build_cross_project_comparison_matrix(
    ordered_projects: List[Dict[str, Any]],
    selected_cat_filter: str = "الكل (All Categories)",
    search_query: str = "",
) -> Dict[str, Any]:
    """
    بناء مصفوفة مقارنة وتجميع البنود والتكاليف عبر المشاريع المختارة (Prompt #68):
      - كل بند فريد يظهر كصف واحد مرتب بالترتيب الهندسي القياسي (SA-# -> SM-# -> FA-# -> FM-#).
      - لكل مشروع عمودان: (الكمية، التكلفة) مع احتساب مضاعفة الأدوار وأي تخصيص لفئات الأسعار.
      - أعمدة الإجمالي المجمع عبر جميع المشاريع: (إجمالي الكمية، إجمالي التكلفة) + صف الإجمالي العام.
    """
    project_names: List[str] = [
        str(p.get("name") or f"Project {idx + 1}")
        for idx, p in enumerate(ordered_projects)
    ]
    n_proj = len(project_names)
    q_str = (search_query or "").strip().lower()

    items_map: Dict[str, Dict[str, Any]] = {}
    insertion_order: Dict[str, int] = {}

    for p_idx, proj in enumerate(ordered_projects):
        df_raw: pd.DataFrame = proj.get("items_df", pd.DataFrame(columns=INTEGRATED_BOQ_COLUMNS))
        if not isinstance(df_raw, pd.DataFrame) or df_raw.empty:
            continue

        if selected_cat_filter == CAT_MOD1:
            df_p = df_raw[df_raw[COL_CAT] == CAT_MOD1]
        elif selected_cat_filter == CAT_MOD15:
            df_p = df_raw[df_raw[COL_CAT] == CAT_MOD15]
        else:
            df_p = df_raw

        if q_str and not df_p.empty:
            mask_p = (
                df_p[COL_CODE].astype(str).str.lower().str.contains(q_str, regex=False, na=False)
                | df_p[COL_ITEM].astype(str).str.lower().str.contains(q_str, regex=False, na=False)
                | df_p[COL_DESC].astype(str).str.lower().str.contains(q_str, regex=False, na=False)
            )
            df_p = df_p[mask_p]

        for _, r in df_p.iterrows():
            code_raw = str(r.get(COL_CODE, "") or "").strip().upper()
            cat_val = str(r.get(COL_CAT, "") or "")
            type_str = str(r.get(COL_TYPE, "") or _infer_type_from_code(code_raw, cat_val)).strip()
            item_str = str(r.get(COL_ITEM, "") or "").strip()
            unit_str = str(r.get(COL_UNIT, "") or "").strip()
            qty_val = round(_parse_num(r.get(COL_QTY), 0.0), 2)
            cost_val = round(_parse_num(r.get(COL_TOTAL), 0.0), 2)

            key = code_raw if code_raw else f"__NAME__:{item_str.lower()}|{unit_str.lower()}"
            if key not in items_map:
                insertion_order[key] = len(insertion_order) + 1
                items_map[key] = {
                    "key": key,
                    "code": code_raw,
                    "type": type_str or _infer_type_from_code(code_raw, cat_val),
                    "item": item_str,
                    "unit": unit_str,
                    "cat": cat_val,
                    "per_project": [
                        {"qty": 0.0, "cost": 0.0, "present": False}
                        for _ in range(n_proj)
                    ],
                }
            entry = items_map[key]
            if not entry["item"] and item_str:
                entry["item"] = item_str
            if not entry["unit"] and unit_str:
                entry["unit"] = unit_str
            if not entry["type"] and type_str:
                entry["type"] = type_str

            cell_p = entry["per_project"][p_idx]
            cell_p["qty"] = round(cell_p["qty"] + qty_val, 2)
            cell_p["cost"] = round(cell_p["cost"] + cost_val, 2)
            cell_p["present"] = True

    sorted_entries = sorted(
        items_map.values(),
        key=lambda e: _boq_code_sort_key(e["code"], insertion_order.get(e["key"], 9999)),
    )

    rows: List[Dict[str, Any]] = []
    project_total_costs: List[float] = [0.0 for _ in range(n_proj)]
    grand_total_cost = 0.0

    for seq_i, entry in enumerate(sorted_entries, start=1):
        tot_q = round(sum(pp["qty"] for pp in entry["per_project"]), 2)
        tot_c = round(sum(pp["cost"] for pp in entry["per_project"]), 2)
        for p_idx in range(n_proj):
            project_total_costs[p_idx] = round(
                project_total_costs[p_idx] + entry["per_project"][p_idx]["cost"], 2
            )
        grand_total_cost = round(grand_total_cost + tot_c, 2)
        rows.append({
            "seq": seq_i,
            "code": entry["code"],
            "type": entry["type"],
            "item": entry["item"],
            "unit": entry["unit"],
            "cat": entry["cat"],
            "per_project": entry["per_project"],
            "total_qty": tot_q,
            "total_cost": tot_c,
        })

    return {
        "project_names": project_names,
        "rows": rows,
        "project_total_costs": project_total_costs,
        "grand_total_cost": grand_total_cost,
    }


def build_integrated_boq_excel_bytes(result: Dict[str, Any]) -> bytes:
    """
    توليد ملف Excel احترافي (RTL) مكون من 3 أوراق عمل (Sheets):
      1. Summary: ملخص التكاليف والنسب المئوية لكل قسم + بيانات المشروع المجمع
      2. Integrated BOQ: الجدول المجمع الشامل لكافة البنود بترقيم متسلسل
      3. Detailed Breakdown: تفصيل بنود كل موديول على حدة مع الإجمالي الفرعي لكل موديول
    """
    import openpyxl
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter

    wb = openpyxl.Workbook()
    try:
        wb.calculation.calcMode = "auto"
        wb.calculation.fullCalcOnLoad = True
    except Exception:
        pass

    master_name = str(result.get("master_project_name") or "Master Project")
    gen_at = str(result.get("generated_at") or _now_ts())
    mod1_proj = str(result.get("mod1_project") or "بدون / None")
    mod15_proj = str(result.get("mod15_project") or "بدون / None")
    mod1_ts = str(result.get("mod1_updated_at") or "—")
    mod15_ts = str(result.get("mod15_updated_at") or "—")
    mod1_cnt = int(result.get("mod1_count", 0))
    mod15_cnt = int(result.get("mod15_count", 0))
    tot_cnt = int(result.get("total_count", 0))
    mod1_cost = float(result.get("mod1_cost", 0.0))
    mod15_cost = float(result.get("mod15_cost", 0.0))
    grand_cost = float(result.get("grand_total_cost", 0.0))
    mod1_pct = float(result.get("mod1_pct", 0.0))
    mod15_pct = float(result.get("mod15_pct", 0.0))

    integrated_df: pd.DataFrame = result.get("integrated_df", pd.DataFrame(columns=INTEGRATED_BOQ_COLUMNS))
    mod1_df: pd.DataFrame = result.get("mod1_df", pd.DataFrame(columns=UNIFIED_BOQ_COLUMNS))
    mod15_df: pd.DataFrame = result.get("mod15_df", pd.DataFrame(columns=UNIFIED_BOQ_COLUMNS))
    ordered_projects: List[Dict[str, Any]] = list(result.get("ordered_projects") or [])

    # Shared Palette & Borders
    thin_border_side = Side(border_style="thin", color="CBD5E1")
    med_navy_side = Side(border_style="medium", color="1E3A8A")
    gold_med_side = Side(border_style="medium", color="F59E0B")
    double_bottom_side = Side(border_style="double", color="065F46")

    cell_border = Border(left=thin_border_side, right=thin_border_side, top=thin_border_side, bottom=thin_border_side)
    header_border = Border(left=thin_border_side, right=thin_border_side, top=med_navy_side, bottom=med_navy_side)
    total_border = Border(left=thin_border_side, right=thin_border_side, top=gold_med_side, bottom=double_bottom_side)

    title_fill = PatternFill(start_color="0F172A", end_color="0F172A", fill_type="solid")
    sub_banner_fill = PatternFill(start_color="1E293B", end_color="1E293B", fill_type="solid")
    hdr_fill = PatternFill(start_color="0F766E", end_color="0F766E", fill_type="solid")
    proj_hdr_fill = PatternFill(start_color="1E3A5F", end_color="1E3A5F", fill_type="solid")
    proj_sub_fill = PatternFill(start_color="0F766E", end_color="0F766E", fill_type="solid")
    mod1_section_fill = PatternFill(start_color="0369A1", end_color="0369A1", fill_type="solid")
    mod15_section_fill = PatternFill(start_color="C2410C", end_color="C2410C", fill_type="solid")
    mod1_row_fill = PatternFill(start_color="F0F9FF", end_color="F0F9FF", fill_type="solid")
    mod15_row_fill = PatternFill(start_color="FFF7ED", end_color="FFF7ED", fill_type="solid")
    subtotal_fill = PatternFill(start_color="E2E8F0", end_color="E2E8F0", fill_type="solid")
    grand_fill = PatternFill(start_color="065F46", end_color="065F46", fill_type="solid")

    title_font = Font(name="Calibri", size=14, bold=True, color="F8FAFC")
    sub_banner_font = Font(name="Calibri", size=10, bold=True, color="BAE6FD")
    hdr_font = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
    section_font = Font(name="Calibri", size=12, bold=True, color="FFFFFF")
    proj_sub_font = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
    proj_sub_amt_font = Font(name="Calibri", size=12, bold=True, color="FDE047")
    body_font = Font(name="Calibri", size=10, bold=False, color="0F172A")
    body_bold_font = Font(name="Calibri", size=10, bold=True, color="0F172A")
    mod1_cat_font = Font(name="Calibri", size=10, bold=True, color="0369A1")
    mod15_cat_font = Font(name="Calibri", size=10, bold=True, color="C2410C")
    subtotal_font = Font(name="Calibri", size=11, bold=True, color="1E293B")
    grand_font = Font(name="Calibri", size=12, bold=True, color="FFFFFF")
    grand_amt_font = Font(name="Calibri", size=13, bold=True, color="FDE047")

    align_center = Alignment(horizontal="center", vertical="center", wrap_text=True)
    align_right = Alignment(horizontal="right", vertical="center", wrap_text=True)
    align_left = Alignment(horizontal="left", vertical="center", wrap_text=True)

    # ══════════════════════════════════════════════════════════════════════
    #  Create all 4 sheets in canonical tab order:
    #    1. البيان المجمع (Consolidated Summary — driven by Sheet 2 formulas)
    #    2. المقايسة الهندسية الموحدة (Primary Unified BOQ — Single Source of Truth)
    #    3. مقارنة البنود عبر المشاريع (Cross-Project Comparison Matrix — live SUMIFS -> Sheet 2)
    #    4. Detailed Breakdown (Per-Module Breakdown — linked to Sheet 2 cells)
    # ══════════════════════════════════════════════════════════════════════
    ws1 = wb.active
    ws1.title = "البيان المجمع"
    ws1.views.sheetView[0].rightToLeft = True

    s2_title = "المقايسة الهندسية الموحدة"
    s2_ref = f"'{s2_title}'"
    ws2 = wb.create_sheet(title=s2_title)
    ws2.views.sheetView[0].rightToLeft = True

    ws4 = wb.create_sheet(title="مقارنة البنود عبر المشاريع")
    ws4.views.sheetView[0].rightToLeft = True

    ws3 = wb.create_sheet(title="Detailed Breakdown")
    ws3.views.sheetView[0].rightToLeft = True

    # ══════════════════════════════════════════════════════════════════════
    #  POPULATE SHEET 2 FIRST: المقايسة الهندسية الموحدة (Source of Truth)
    # ══════════════════════════════════════════════════════════════════════
    _xl_code_to_slot = _build_db_code_to_slot_map()

    s2_headers = [
        COL_SEQ,
        COL_CODE,
        COL_TYPE,
        COL_ITEM,
        COL_DESC,
        COL_UNIT,
        "كمية الدور",
        "عدد الأدوار",
        "إجمالي الكمية",
        COL_PRICE,
        COL_TOTAL,
    ]
    n_cols_s2 = len(s2_headers)  # 11 columns (A..K)
    last_col_s2 = get_column_letter(n_cols_s2)

    ws2.merge_cells(f"A1:{last_col_s2}1")
    ws2["A1"] = f"📊 المقايسة الهندسية الموحدة (مشروع مشروع) — {master_name}"
    ws2["A1"].fill = title_fill
    ws2["A1"].font = title_font
    ws2["A1"].alignment = align_center
    ws2.row_dimensions[1].height = 34

    ws2.merge_cells(f"A2:{last_col_s2}2")
    ws2["A2"] = f"عدد المشاريع: {len(ordered_projects)}   │   إجمالي عدد البنود: {tot_cnt} بند   │   تاريخ التجميع: {gen_at}"
    ws2["A2"].fill = sub_banner_fill
    ws2["A2"].font = sub_banner_font
    ws2["A2"].alignment = align_center
    ws2.row_dimensions[2].height = 23

    proj_coords: List[Dict[str, Any]] = []
    m1_s2_rows: List[Dict[str, Any]] = []
    m15_s2_rows: List[Dict[str, Any]] = []

    for p_idx, p_pkg in enumerate(ordered_projects, start=1):
        p_nm = str(p_pkg.get("name") or "")
        p_df: pd.DataFrame = p_pkg.get("items_df", pd.DataFrame(columns=INTEGRATED_BOQ_COLUMNS))
        p_tot = float(p_pkg.get("project_grand_total", 0.0))
        p_st = float(p_pkg.get("structural_subtotal", 0.0))
        p_fn = float(p_pkg.get("finishing_subtotal", 0.0))

        ws2.append([])
        ws2.row_dimensions[ws2.max_row].height = 10

        p_hdr_r = ws2.max_row + 1
        p_fl = max(1, int(p_pkg.get("num_floors", 1) or 1))
        ws2.append([f"🏗️ المشروع ({p_idx}): {p_nm}  │  عدد الأدوار: {p_fl} دور  —  ({len(p_df)} بند)"] + [""] * (n_cols_s2 - 1))
        ws2.merge_cells(start_row=p_hdr_r, start_column=1, end_row=p_hdr_r, end_column=n_cols_s2)
        ws2.row_dimensions[p_hdr_r].height = 28
        for c_i in range(1, n_cols_s2 + 1):
            pc = ws2.cell(row=p_hdr_r, column=c_i)
            pc.fill = proj_hdr_fill
            pc.font = section_font
            pc.alignment = align_right
            pc.border = header_border

        ws2.append(s2_headers)
        col_hr = ws2.max_row
        ws2.row_dimensions[col_hr].height = 28
        for c_i in range(1, n_cols_s2 + 1):
            hc = ws2.cell(row=col_hr, column=c_i)
            hc.fill = hdr_fill
            hc.font = hdr_font
            hc.border = header_border
            hc.alignment = align_center

        first_data_rn = ws2.max_row + 1
        for _, row in p_df.iterrows():
            cat_val = str(row.get(COL_CAT, ""))
            code_str = str(row.get(COL_CODE, "") or "").strip().upper()
            is_m1 = (cat_val == CAT_MOD1) or code_str.startswith(("SA-", "SM-"))
            type_str = str(row.get(COL_TYPE, ""))
            item_str = str(row.get(COL_ITEM, ""))
            desc_str = str(row.get(COL_DESC) or "")
            unit_str = str(row.get(COL_UNIT, ""))
            tot_q_val = float(row.get(COL_QTY, 0.0))
            u_price_val = float(row.get(COL_PRICE, 0.0))
            fl_q_val, row_fl_cnt, _ = _resolve_row_floor_breakdown(
                code_str, tot_q_val, p_fl, _xl_code_to_slot
            )
            rn = ws2.max_row + 1
            ws2.append([
                int(row.get(COL_SEQ, 0)),
                code_str,
                type_str,
                item_str,
                desc_str,
                unit_str,
                fl_q_val,
                int(row_fl_cnt),
                f"=ROUND(G{rn}*H{rn},2)",
                u_price_val,
                f"=ROUND(I{rn}*J{rn},2)",
            ])
            est_lines = max(1, math.ceil(len(desc_str) / 68.0))
            ws2.row_dimensions[rn].height = max(24, min(78, est_lines * 18 + 8))
            r_fill = mod1_row_fill if is_m1 else mod15_row_fill
            for c_idx in range(1, n_cols_s2 + 1):
                c = ws2.cell(row=rn, column=c_idx)
                c.fill = r_fill
                c.border = cell_border
                if c_idx in (4, 5):
                    c.font = body_bold_font if c_idx == 4 else body_font
                    c.alignment = align_right
                elif c_idx == 8:
                    c.font = body_bold_font
                    c.alignment = align_center
                    c.number_format = "0"
                elif c_idx in (7, 9, 10):
                    c.font = body_bold_font if c_idx == 9 else body_font
                    c.alignment = align_center
                    c.number_format = "#,##0.00"
                elif c_idx == 11:
                    c.font = body_bold_font
                    c.alignment = align_center
                    c.number_format = "#,##0.00"
                else:
                    c.font = body_bold_font if c_idx in (1, 2) else body_font
                    c.alignment = align_center

            row_meta = {
                "s2_row": rn,
                "project": p_nm,
                "code": code_str,
                "type": type_str,
                "item": item_str,
                "desc": desc_str,
                "unit": unit_str,
            }
            if is_m1:
                m1_s2_rows.append(row_meta)
            else:
                m15_s2_rows.append(row_meta)

        last_data_rn = ws2.max_row

        # Per-Project Subtotal Row (live Excel SUM formula on Col K)
        has_rows_p = last_data_rn >= first_data_rn
        sub_total_expr = f"=SUM(K{first_data_rn}:K{last_data_rn})" if has_rows_p else 0.0
        ws2.append([
            "∑",
            "",
            "",
            f"مجموع تكلفة أعمال مشروع ({p_nm})",
            f"إجمالي تكلفة كافة بنود مشروع ({p_nm})",
            "ج.م",
            "",
            "",
            "",
            f"{len(p_df)} بند",
            sub_total_expr,
        ])
        sub_r2 = ws2.max_row
        ws2.row_dimensions[sub_r2].height = 29
        for c_idx in range(1, n_cols_s2 + 1):
            c = ws2.cell(row=sub_r2, column=c_idx)
            c.fill = proj_sub_fill
            c.font = proj_sub_amt_font if c_idx == 11 else proj_sub_font
            c.border = header_border
            c.alignment = align_right if c_idx in (4, 5) else align_center
            if c_idx == 11:
                c.number_format = "#,##0.00"

        proj_coords.append({
            "p_idx": p_idx,
            "name": p_nm,
            "num_floors": p_fl,
            "items_count": int(len(p_df)),
            "first_r": first_data_rn,
            "last_r": last_data_rn,
            "has_rows": has_rows_p,
            "sub_r": sub_r2,
        })

    # Consolidated Multi-Project Summary Section at bottom of Sheet 2 (live formula-linked)
    ws2.append([])
    ws2.row_dimensions[ws2.max_row].height = 12
    cs_hdr_r = ws2.max_row + 1
    ws2.append(["📊 البيان المجمع لإجماليات المشاريع المختارة"] + [""] * (n_cols_s2 - 1))
    ws2.merge_cells(start_row=cs_hdr_r, start_column=1, end_row=cs_hdr_r, end_column=n_cols_s2)
    ws2.row_dimensions[cs_hdr_r].height = 30
    for c_i in range(1, n_cols_s2 + 1):
        cc = ws2.cell(row=cs_hdr_r, column=c_i)
        cc.fill = title_fill
        cc.font = section_font
        cc.alignment = align_center
        cc.border = header_border

    for pc in proj_coords:
        p_idx = pc["p_idx"]
        p_fl_s2 = pc["num_floors"]
        ws2.append([
            p_idx,
            "",
            "",
            f"{pc['name']} (عدد الأدوار: {p_fl_s2} دور)",
            f"مرتبط تلقائياً بإجمالي المشروع في الخلية K{pc['sub_r']}",
            "ج.م",
            "",
            p_fl_s2,
            "",
            f"{pc['items_count']} بند",
            f"=K{pc['sub_r']}",
        ])
        sr_n = ws2.max_row
        ws2.row_dimensions[sr_n].height = 26
        for c_idx in range(1, n_cols_s2 + 1):
            c = ws2.cell(row=sr_n, column=c_idx)
            c.fill = subtotal_fill
            c.font = body_bold_font if c_idx in (1, 4, 8, 11) else body_font
            c.border = cell_border
            c.alignment = align_right if c_idx in (4, 5) else align_center
            if c_idx == 8:
                c.number_format = "0"
            elif c_idx == 11:
                c.number_format = "#,##0.00"

    # Grand Total Row on Sheet 2: =SUM(K{sub_r_1}, K{sub_r_2}, ...) — never double-counting
    gt2_formula = (
        "=SUM(" + ",".join(f"K{pc['sub_r']}" for pc in proj_coords) + ")"
        if proj_coords
        else 0.0
    )
    ws2.append([
        "🏆",
        "TOTAL",
        "",
        "الإجمالي الكلي لجميع المشاريع المختارة",
        "مجموع إجماليات كافة المشاريع المختارة (يتحدث تلقائياً عند أي تعديل)",
        "ج.م (EGP)",
        "",
        "",
        "",
        f"{len(proj_coords)} مشروع │ {tot_cnt} بند",
        gt2_formula,
    ])
    gt_row2 = ws2.max_row
    ws2.row_dimensions[gt_row2].height = 34
    for c_idx in range(1, n_cols_s2 + 1):
        c = ws2.cell(row=gt_row2, column=c_idx)
        c.fill = grand_fill
        c.font = grand_amt_font if c_idx == 11 else grand_font
        c.border = total_border
        c.alignment = align_right if c_idx in (4, 5) else align_center
        if c_idx == 11:
            c.number_format = "#,##0.00"

    # Prompt #59: Compact column widths for Landscape A4 fit (A..K = 11 columns)
    int_widths = [7, 11, 16, 34, 52, 11, 12, 10, 13, 14, 18]
    for idx_w, w_val in enumerate(int_widths, start=1):
        ws2.column_dimensions[get_column_letter(idx_w)].width = w_val
    ws2.page_setup.orientation = ws2.ORIENTATION_LANDSCAPE
    ws2.page_setup.paperSize = ws2.PAPERSIZE_A4
    ws2.sheet_properties.pageSetUpPr.fitToPage = True
    ws2.page_setup.fitToWidth = 1
    ws2.page_setup.fitToHeight = 0

    # ══════════════════════════════════════════════════════════════════════
    #  POPULATE SHEET 1: البيان المجمع (Live Cross-Sheet Formulas -> Sheet 2)
    # ══════════════════════════════════════════════════════════════════════
    ws1.merge_cells("A1:H1")
    ws1["A1"] = f"📑 البيان المجمع لإجماليات المشاريع المختارة — {master_name}"
    ws1["A1"].fill = title_fill
    ws1["A1"].font = title_font
    ws1["A1"].alignment = align_center
    ws1.row_dimensions[1].height = 36

    ws1.merge_cells("A2:H2")
    ws1["A2"] = f"تاريخ التجميع: {gen_at}   │   عدد المشاريع المختارة: {len(proj_coords)}   │   مرتبط ديناميكياً بورقة «{s2_title}»"
    ws1["A2"].fill = sub_banner_fill
    ws1["A2"].font = sub_banner_font
    ws1["A2"].alignment = align_center
    ws1.row_dimensions[2].height = 24

    ws1.append([])  # Row 3 spacer
    ws1.row_dimensions[3].height = 10

    sum_headers = [
        "م",
        "اسم المشروع",
        "عدد الأدوار",
        "عدد البنود",
        "إجمالي الأعمال الإنشائية (ج.م)",
        "إجمالي أعمال التشطيبات والمباني (ج.م)",
        "إجمالي تكلفة المشروع (ج.م)",
        "النسبة من الإجمالي (%)",
    ]
    ws1.append(sum_headers)  # Row 4
    ws1.row_dimensions[4].height = 30
    for c_idx in range(1, 9):
        cell = ws1.cell(row=4, column=c_idx)
        cell.fill = hdr_fill
        cell.font = hdr_font
        cell.border = header_border
        cell.alignment = align_center

    first_sum_r = 5
    gt_row1 = first_sum_r + max(1, len(proj_coords))
    if proj_coords:
        for pc in proj_coords:
            p_idx = pc["p_idx"]
            r_num = ws1.max_row + 1
            if pc["has_rows"]:
                fr, lr = pc["first_r"], pc["last_r"]
                st_formula = f'=SUMIFS({s2_ref}!K{fr}:K{lr},{s2_ref}!B{fr}:B{lr},"S*")'
                fn_formula = f'=SUMIFS({s2_ref}!K{fr}:K{lr},{s2_ref}!B{fr}:B{lr},"F*")'
            else:
                st_formula = 0.0
                fn_formula = 0.0
            tot_formula = f"={s2_ref}!K{pc['sub_r']}"
            pct_formula = f"=IF($G${gt_row1}=0,0,G{r_num}/$G${gt_row1})"

            ws1.append([
                p_idx,
                pc["name"],
                int(pc["num_floors"]),
                int(pc["items_count"]),
                st_formula,
                fn_formula,
                tot_formula,
                pct_formula,
            ])
            ws1.row_dimensions[r_num].height = 28
            r_fill = mod1_row_fill if p_idx % 2 == 1 else mod15_row_fill
            for c_idx in range(1, 9):
                c = ws1.cell(row=r_num, column=c_idx)
                c.fill = r_fill
                c.border = cell_border
                c.font = body_bold_font if c_idx in (1, 2, 3, 7) else body_font
                c.alignment = align_right if c_idx == 2 else align_center
                if c_idx in (3, 4):
                    c.number_format = "0"
                elif c_idx in (5, 6, 7):
                    c.number_format = "#,##0.00"
                elif c_idx == 8:
                    c.number_format = "0.00%"
    else:
        ws1.append(["—", "لا توجد مشاريع مختارة", 0, 0, 0.0, 0.0, 0.0, 0.0])

    last_sum_r = ws1.max_row
    ws1.append([
        "🏆",
        "الإجمالي الكلي لجميع المشاريع المختارة",
        "—",
        f"=SUM(D{first_sum_r}:D{last_sum_r})",
        f"=SUM(E{first_sum_r}:E{last_sum_r})",
        f"=SUM(F{first_sum_r}:F{last_sum_r})",
        f"=SUM(G{first_sum_r}:G{last_sum_r})",
        f"=SUM(H{first_sum_r}:H{last_sum_r})",
    ])
    gt_row1 = ws1.max_row
    ws1.row_dimensions[gt_row1].height = 34
    for c_idx in range(1, 9):
        c = ws1.cell(row=gt_row1, column=c_idx)
        c.fill = grand_fill
        c.font = grand_amt_font if c_idx == 7 else grand_font
        c.border = total_border
        c.alignment = align_right if c_idx == 2 else align_center
        if c_idx == 4:
            c.number_format = "0"
        elif c_idx in (5, 6, 7):
            c.number_format = "#,##0.00"
        elif c_idx == 8:
            c.number_format = "0.00%"

    sum_widths = [10, 40, 14, 15, 26, 28, 26, 22]
    for idx_w, w_val in enumerate(sum_widths, start=1):
        ws1.column_dimensions[get_column_letter(idx_w)].width = w_val

    # ══════════════════════════════════════════════════════════════════════
    #  POPULATE SHEET 3: Detailed Breakdown (11 Cols, Live Links -> Sheet 2)
    # ══════════════════════════════════════════════════════════════════════
    n_cols_s3 = len(s2_headers)  # 11 columns (A..K) matching Sheet 2
    last_col_s3 = get_column_letter(n_cols_s3)

    ws3.merge_cells(f"A1:{last_col_s3}1")
    ws3["A1"] = f"🔍 التفصيل الهندسي المستقل لبنود كل موديول (Detailed Breakdown) — {master_name}"
    ws3["A1"].fill = title_fill
    ws3["A1"].font = title_font
    ws3["A1"].alignment = align_center
    ws3.row_dimensions[1].height = 34

    def _write_linked_breakdown_section(
        sec_title: str,
        sec_fill: PatternFill,
        row_tint_fill: PatternFill,
        linked_rows: List[Dict[str, Any]],
        subtotal_label: str,
    ) -> int:
        ws3.append([])
        ws3.row_dimensions[ws3.max_row].height = 10

        sec_row_idx = ws3.max_row + 1
        ws3.append([sec_title] + [""] * (n_cols_s3 - 1))
        ws3.merge_cells(start_row=sec_row_idx, start_column=1, end_row=sec_row_idx, end_column=n_cols_s3)
        ws3.row_dimensions[sec_row_idx].height = 28
        for c_i in range(1, n_cols_s3 + 1):
            sc = ws3.cell(row=sec_row_idx, column=c_i)
            sc.fill = sec_fill
            sc.font = section_font
            sc.alignment = align_right
            sc.border = header_border

        ws3.append(s2_headers)
        hdr_r = ws3.max_row
        ws3.row_dimensions[hdr_r].height = 28
        for c_i in range(1, n_cols_s3 + 1):
            hc = ws3.cell(row=hdr_r, column=c_i)
            hc.fill = hdr_fill
            hc.font = hdr_font
            hc.border = header_border
            hc.alignment = align_center

        sec_first_r = ws3.max_row + 1
        if not linked_rows:
            ws3.append(["—", "—", "—", "لا توجد بنود مدرجة في هذا القسم", "—", "—", 0.0, 0, 0.0, 0.0, 0.0])
            er = ws3.max_row
            ws3.row_dimensions[er].height = 24
            for c_i in range(1, n_cols_s3 + 1):
                ec = ws3.cell(row=er, column=c_i)
                ec.font = body_font
                ec.border = cell_border
                ec.alignment = align_center
            sub_formula: Any = 0.0
        else:
            for seq_i, r_meta in enumerate(linked_rows, start=1):
                s2_r = r_meta["s2_row"]
                d_txt = str(r_meta.get("desc") or "")
                ws3.append([
                    seq_i,
                    f"={s2_ref}!B{s2_r}",
                    f"={s2_ref}!C{s2_r}",
                    f"={s2_ref}!D{s2_r}",
                    f"={s2_ref}!E{s2_r}",
                    f"={s2_ref}!F{s2_r}",
                    f"={s2_ref}!G{s2_r}",
                    f"={s2_ref}!H{s2_r}",
                    f"={s2_ref}!I{s2_r}",
                    f"={s2_ref}!J{s2_r}",
                    f"={s2_ref}!K{s2_r}",
                ])
                rr = ws3.max_row
                est_l = max(1, math.ceil(len(d_txt) / 68.0))
                ws3.row_dimensions[rr].height = max(24, min(78, est_l * 18 + 8))
                for c_i in range(1, n_cols_s3 + 1):
                    dc = ws3.cell(row=rr, column=c_i)
                    dc.fill = row_tint_fill
                    dc.border = cell_border
                    if c_i in (4, 5):
                        dc.font = body_bold_font if c_i == 4 else body_font
                        dc.alignment = align_right
                    elif c_i == 8:
                        dc.font = body_bold_font
                        dc.alignment = align_center
                        dc.number_format = "0"
                    elif c_i in (7, 9, 10, 11):
                        dc.font = body_bold_font if c_i in (9, 11) else body_font
                        dc.alignment = align_center
                        dc.number_format = "#,##0.00"
                    else:
                        dc.font = body_bold_font if c_i in (1, 2) else body_font
                        dc.alignment = align_center
            sec_last_r = ws3.max_row
            sub_formula = f"=SUM(K{sec_first_r}:K{sec_last_r})"

        ws3.append([
            "∑",
            "",
            "",
            subtotal_label,
            f"مرتبط تلقائياً بورقة «{s2_title}»   │   عدد البنود: {len(linked_rows)}",
            "ج.م (EGP)",
            "",
            "",
            "",
            "",
            sub_formula,
        ])
        sub_r = ws3.max_row
        ws3.row_dimensions[sub_r].height = 28
        for c_i in range(1, n_cols_s3 + 1):
            sbc = ws3.cell(row=sub_r, column=c_i)
            sbc.fill = subtotal_fill
            sbc.font = subtotal_font
            sbc.border = header_border
            sbc.alignment = align_right if c_i in (4, 5) else align_center
            if c_i == 11:
                sbc.number_format = "#,##0.00"
        return sub_r

    sub1_r3 = _write_linked_breakdown_section(
        sec_title=f"🟦 أولاً: {CAT_MOD1} — المشاريع المصدر: ({mod1_proj}) — آخر تحديث: {mod1_ts}",
        sec_fill=mod1_section_fill,
        row_tint_fill=mod1_row_fill,
        linked_rows=m1_s2_rows,
        subtotal_label="إجمالي أعمال تحت الأرض والهيكل الخرساني (Module 1 Subtotal)",
    )

    sub2_r3 = _write_linked_breakdown_section(
        sec_title=f"🟠 ثانياً: {CAT_MOD15} — المشاريع المصدر: ({mod15_proj}) — آخر تحديث: {mod15_ts}",
        sec_fill=mod15_section_fill,
        row_tint_fill=mod15_row_fill,
        linked_rows=m15_s2_rows,
        subtotal_label="إجمالي أعمال المباني والتشطيبات (Module 15 Subtotal)",
    )

    ws3.append([])
    ws3.row_dimensions[ws3.max_row].height = 10
    ws3.append([
        "🏆",
        "TOTAL",
        "",
        "إجمالي تكلفة المقايسة الهندسية الموحدة (Grand Total Cost)",
        "مجموع إجمالي (Module 1 + Module 15) — مرتبط ديناميكياً",
        "ج.م (EGP)",
        "",
        "",
        "",
        "",
        f"=K{sub1_r3}+K{sub2_r3}",
    ])
    gt3 = ws3.max_row
    ws3.row_dimensions[gt3].height = 34
    for c_i in range(1, n_cols_s3 + 1):
        gc = ws3.cell(row=gt3, column=c_i)
        gc.fill = grand_fill
        gc.font = grand_amt_font if c_i == 11 else grand_font
        gc.border = total_border
        gc.alignment = align_right if c_i in (4, 5) else align_center
        if c_i == 11:
            gc.number_format = "#,##0.00"

    for idx_w, w_val in enumerate(int_widths, start=1):
        ws3.column_dimensions[get_column_letter(idx_w)].width = w_val
    ws3.page_setup.orientation = ws3.ORIENTATION_LANDSCAPE
    ws3.page_setup.paperSize = ws3.PAPERSIZE_A4
    ws3.sheet_properties.pageSetUpPr.fitToPage = True
    ws3.page_setup.fitToWidth = 1
    ws3.page_setup.fitToHeight = 0

    # ══════════════════════════════════════════════════════════════════════
    #  POPULATE SHEET 4: مقارنة البنود عبر المشاريع (Live SUMIFS -> Sheet 2)
    # ══════════════════════════════════════════════════════════════════════
    matrix_xl = _build_cross_project_comparison_matrix(ordered_projects=ordered_projects)
    mx_rows: List[Dict[str, Any]] = matrix_xl["rows"]
    n_proj_xl = len(proj_coords)
    n_cols_s4 = 5 + (2 * n_proj_xl) + 2
    last_col_s4 = get_column_letter(n_cols_s4)

    mx_tot_qty_hdr_fill = PatternFill(start_color="B45309", end_color="B45309", fill_type="solid")
    mx_tot_cost_hdr_fill = PatternFill(start_color="047857", end_color="047857", fill_type="solid")
    mx_tot_qty_cell_fill = PatternFill(start_color="FEF3C7", end_color="FEF3C7", fill_type="solid")
    mx_tot_cost_cell_fill = PatternFill(start_color="D1FAE5", end_color="D1FAE5", fill_type="solid")
    mx_proj_hdr_fills = [
        PatternFill(start_color="0369A1", end_color="0369A1", fill_type="solid"),
        PatternFill(start_color="4338CA", end_color="4338CA", fill_type="solid"),
        PatternFill(start_color="0F766E", end_color="0F766E", fill_type="solid"),
        PatternFill(start_color="9A3412", end_color="9A3412", fill_type="solid"),
        PatternFill(start_color="6B21A8", end_color="6B21A8", fill_type="solid"),
        PatternFill(start_color="0E7490", end_color="0E7490", fill_type="solid"),
    ]

    ws4.merge_cells(f"A1:{last_col_s4}1")
    ws4["A1"] = f"🧮 جدول مقارنة وتجميع البنود والتكاليف عبر المشاريع — {master_name}"
    ws4["A1"].fill = title_fill
    ws4["A1"].font = title_font
    ws4["A1"].alignment = align_center
    ws4.row_dimensions[1].height = 34

    ws4.merge_cells(f"A2:{last_col_s4}2")
    ws4["A2"] = (
        f"عدد المشاريع: {n_proj_xl}   │   عدد البنود الفريدة: {len(mx_rows)} بند   │   "
        f"مرتبط ديناميكياً بورقة «{s2_title}» (يتحدث تلقائياً عند تعديل الكميات أو الأدوار أو فئات الأسعار)"
    )
    ws4["A2"].fill = sub_banner_fill
    ws4["A2"].font = sub_banner_font
    ws4["A2"].alignment = align_center
    ws4.row_dimensions[2].height = 24

    ws4.append([])  # Row 3 spacer
    ws4.row_dimensions[3].height = 10

    s4_headers: List[str] = [
        "مسلسل",
        "كود البند",
        "نوع البند",
        "اسم البند",
        "وحدة القياس",
    ]
    for pc in proj_coords:
        s4_headers.append(f"{pc['name']} - الكمية")
        s4_headers.append(f"{pc['name']} - التكلفة")
    s4_headers.append("إجمالي الكمية (جميع المشاريع)")
    s4_headers.append("إجمالي التكلفة (جميع المشاريع)")

    s4_widths: List[float] = [7, 10, 14, 34, 10]
    for _ in range(n_proj_xl):
        s4_widths.extend([12, 14])
    s4_widths.extend([13, 15])

    max_hdr_lines_s4 = 2
    for hdr_txt, col_w in zip(s4_headers, s4_widths):
        eff_chars_per_line = max(8.0, float(col_w) * 0.85)
        est_lines_h = max(1, math.ceil(len(str(hdr_txt or "")) / eff_chars_per_line))
        if est_lines_h > max_hdr_lines_s4:
            max_hdr_lines_s4 = est_lines_h

    ws4.append(s4_headers)  # Row 4
    ws4.row_dimensions[4].height = max(42, min(80, max_hdr_lines_s4 * 16 + 10))
    mx_hdr_align = Alignment(horizontal="center", vertical="center", wrap_text=True)
    mx_group_div_side = Side(border_style="medium", color="2C3E50")

    def _mx_cell_border(c_idx: int, top_s: Side, bot_s: Side) -> Border:
        is_grp_left = (c_idx == n_cols_s4 - 1) or (
            6 <= c_idx < n_cols_s4 - 1 and (c_idx - 6) % 2 == 0
        )
        is_grp_right = (c_idx == 5) or (
            6 <= c_idx < n_cols_s4 - 1 and (c_idx - 6) % 2 == 1
        )
        return Border(
            left=mx_group_div_side if is_grp_left else thin_border_side,
            right=mx_group_div_side if is_grp_right else thin_border_side,
            top=top_s,
            bottom=bot_s,
        )

    for c_idx in range(1, n_cols_s4 + 1):
        hc = ws4.cell(row=4, column=c_idx)
        hc.font = hdr_font
        hc.border = _mx_cell_border(c_idx, med_navy_side, med_navy_side)
        hc.alignment = mx_hdr_align
        if c_idx <= 5:
            hc.fill = hdr_fill
        elif c_idx == n_cols_s4 - 1:
            hc.fill = mx_tot_qty_hdr_fill
        elif c_idx == n_cols_s4:
            hc.fill = mx_tot_cost_hdr_fill
        else:
            p_pair_idx = (c_idx - 6) // 2
            hc.fill = mx_proj_hdr_fills[p_pair_idx % len(mx_proj_hdr_fills)]

    first_r4 = 5
    has_mx_rows = bool(mx_rows)
    if not has_mx_rows:
        empty_row_4: List[Any] = ["—", "—", "—", "لا توجد بنود مدرجة عبر المشاريع المختارة", "—"]
        empty_row_4.extend([0.0] * (2 * n_proj_xl + 2))
        ws4.append(empty_row_4)
        er4 = ws4.max_row
        ws4.row_dimensions[er4].height = 24
        for c_idx in range(1, n_cols_s4 + 1):
            ec = ws4.cell(row=er4, column=c_idx)
            ec.font = body_font
            ec.border = cell_border
            ec.alignment = align_center
    else:
        for r_item in mx_rows:
            r_num = ws4.max_row + 1
            code_v = str(r_item.get("code") or "").strip().upper()
            type_v = str(r_item.get("type") or "")
            item_v = str(r_item.get("item") or "")
            unit_v = str(r_item.get("unit") or "")
            is_m1_row = (r_item.get("cat") == CAT_MOD1) or code_v.startswith(("SA-", "SM-"))

            row_vals: List[Any] = [
                int(r_item["seq"]),
                code_v,
                type_v,
                item_v,
                unit_v,
            ]
            qty_refs: List[str] = []
            cost_refs: List[str] = []
            for p_idx, pc in enumerate(proj_coords):
                q_col_let = get_column_letter(6 + 2 * p_idx)
                c_col_let = get_column_letter(7 + 2 * p_idx)
                qty_refs.append(f"{q_col_let}{r_num}")
                cost_refs.append(f"{c_col_let}{r_num}")
                if pc["has_rows"]:
                    fr, lr = pc["first_r"], pc["last_r"]
                    if code_v:
                        q_formula = f"=SUMIFS({s2_ref}!$I${fr}:$I${lr},{s2_ref}!$B${fr}:$B${lr},$B{r_num})"
                        c_formula = f"=SUMIFS({s2_ref}!$K${fr}:$K${lr},{s2_ref}!$B${fr}:$B${lr},$B{r_num})"
                    else:
                        q_formula = f"=SUMIFS({s2_ref}!$I${fr}:$I${lr},{s2_ref}!$D${fr}:$D${lr},$D{r_num})"
                        c_formula = f"=SUMIFS({s2_ref}!$K${fr}:$K${lr},{s2_ref}!$D${fr}:$D${lr},$D{r_num})"
                    row_vals.append(q_formula)
                    row_vals.append(c_formula)
                else:
                    row_vals.append(0.0)
                    row_vals.append(0.0)

            tot_q_expr = f"=SUM({','.join(qty_refs)})" if qty_refs else 0.0
            tot_c_expr = f"=SUM({','.join(cost_refs)})" if cost_refs else 0.0
            row_vals.append(tot_q_expr)
            row_vals.append(tot_c_expr)

            ws4.append(row_vals)
            ws4.row_dimensions[r_num].height = 24
            base_r_fill = mod1_row_fill if is_m1_row else mod15_row_fill
            for c_idx in range(1, n_cols_s4 + 1):
                c = ws4.cell(row=r_num, column=c_idx)
                c.border = _mx_cell_border(c_idx, thin_border_side, thin_border_side)
                if c_idx == n_cols_s4 - 1:
                    c.fill = mx_tot_qty_cell_fill
                    c.font = body_bold_font
                    c.alignment = align_center
                    c.number_format = "#,##0.00"
                elif c_idx == n_cols_s4:
                    c.fill = mx_tot_cost_cell_fill
                    c.font = body_bold_font
                    c.alignment = align_center
                    c.number_format = "#,##0.00"
                elif c_idx == 4:
                    c.fill = base_r_fill
                    c.font = body_bold_font
                    c.alignment = align_left
                elif c_idx >= 6:
                    c.fill = base_r_fill
                    c.font = body_bold_font if (c_idx - 6) % 2 == 1 else body_font
                    c.alignment = align_center
                    c.number_format = "#,##0.00"
                else:
                    c.fill = base_r_fill
                    c.font = body_bold_font if c_idx in (1, 2) else body_font
                    c.alignment = align_center

    last_r4 = ws4.max_row
    gt_vals_4: List[Any] = [
        "🏆",
        "TOTAL",
        "",
        "الإجمالي العام (Grand Total)",
        "ج.م (EGP)",
    ]
    for p_idx in range(n_proj_xl):
        c_col_let = get_column_letter(7 + 2 * p_idx)
        gt_vals_4.append("—")
        gt_vals_4.append(f"=SUM({c_col_let}{first_r4}:{c_col_let}{last_r4})" if has_mx_rows else 0.0)

    tc_col_let = get_column_letter(n_cols_s4)
    gt_vals_4.append("—")
    gt_vals_4.append(f"=SUM({tc_col_let}{first_r4}:{tc_col_let}{last_r4})" if has_mx_rows else 0.0)

    ws4.append(gt_vals_4)
    gt_r4 = ws4.max_row
    ws4.row_dimensions[gt_r4].height = 34
    for c_idx in range(1, n_cols_s4 + 1):
        gc = ws4.cell(row=gt_r4, column=c_idx)
        gc.fill = grand_fill
        gc.border = _mx_cell_border(c_idx, gold_med_side, double_bottom_side)
        is_cost_sum_col = (c_idx == n_cols_s4) or (c_idx >= 6 and c_idx < n_cols_s4 - 1 and (c_idx - 6) % 2 == 1)
        gc.font = grand_amt_font if is_cost_sum_col else grand_font
        gc.alignment = align_right if c_idx == 4 else align_center
        if is_cost_sum_col:
            gc.number_format = "#,##0.00"

    for idx_w, w_val in enumerate(s4_widths, start=1):
        ws4.column_dimensions[get_column_letter(idx_w)].width = w_val
    ws4.page_setup.orientation = ws4.ORIENTATION_LANDSCAPE
    ws4.page_setup.paperSize = ws4.PAPERSIZE_A4
    ws4.sheet_properties.pageSetUpPr.fitToPage = True
    ws4.page_setup.fitToWidth = 1
    ws4.page_setup.fitToHeight = 0

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf.getvalue()


# ═══════════════════════════════════════════════════════════════════════════════
#  7. UI / UX RENDERING ENGINE (INPUTS + COLLAPSED-BY-DEFAULT OUTPUTS)
# ═══════════════════════════════════════════════════════════════════════════════

def _compact_html(raw_html: str) -> str:
    """إزالة المسافات البادئة والأسطر الفارغة لمنع Markdown من تفسير وسوم HTML المتداخلة كـ Code Block."""
    return "\n".join(line.strip() for line in str(raw_html or "").splitlines() if line.strip())


def _render_integrated_html_table(
    df_view: pd.DataFrame,
    master_project_name: str,
    filter_label: str,
    filtered_total_cost: float,
    prefix: str = "",
) -> None:
    """
    عرض «المقايسة الهندسية الموحدة» بنفس الهوية البصرية ونظام التمرير الكامل لـ Module 1 و Module 15:
      - ترويسة زرقاء داكنة (Navy Gradient) مع شريط علوي وأسفل بحدود Teal.
      - صف عناوين الأعمدة بلون Slate-Teal موحد (#0f766e) ونص أبيض عريض.
      - شريط تمرير عمودي بنفسجي ملكي (#7c3aed) على الحافة اليمنى للجدول.
      - أسهم تمرير عائمة بنفسجية (#mod16-boq-margin-arrows) محصورة بين مرساتي أعلى وأسفل الجدول.
      - صف الإجمالي العام الزمردي/الذهبي البارز (إجمالي تكلفة المقايسة الهندسية الموحدة).
    """
    above_cnt = 0
    below_cnt = 0
    rows_html_parts: List[str] = []

    if df_view.empty:
        rows_html_parts.append(
            """
            <tr class="boq-row boq-even-row">
                <td class="boq-td" colspan="10" style="padding:24px; text-align:center; color:#94a3b8; font-weight:800; font-size:0.92rem;">
                    لا توجد بنود مطابقة لمعيار التصفية المحدد حالياً.
                </td>
            </tr>
            """
        )
    else:
        for idx_r, (_, r) in enumerate(df_view.iterrows()):
            row_cls = "boq-even-row" if idx_r % 2 == 0 else "boq-odd-row"
            seq_v = _html_mod.escape(str(r.get(COL_SEQ, idx_r + 1)))
            code_raw = str(r.get(COL_CODE, "") or "").strip().upper()
            code_esc = _html_mod.escape(code_raw or "—")
            type_esc = _html_mod.escape(str(r.get(COL_TYPE, "") or _infer_type_from_code(code_raw)))
            item_esc = _html_mod.escape(str(r.get(COL_ITEM, "")))
            desc_esc = _html_mod.escape(str(r.get(COL_DESC, "")))
            unit_esc = _html_mod.escape(str(r.get(COL_UNIT, "")))
            qty_v = f"{float(r.get(COL_QTY, 0.0)):,.2f}"
            price_v = f"{float(r.get(COL_PRICE, 0.0)):,.2f}"
            tot_v = f"{float(r.get(COL_TOTAL, 0.0)):,.2f}"
            var_raw = str(r.get(COL_VAR, "") or "⚪ مطابق (0%)")
            var_esc = _html_mod.escape(var_raw)

            if "🔴" in var_raw or "أعلى" in var_raw:
                var_cls = "var-pill-above"
                above_cnt += 1
            elif "🟢" in var_raw or "أقل" in var_raw:
                var_cls = "var-pill-below"
                below_cnt += 1
            else:
                var_cls = "var-pill-neutral"

            if code_raw.startswith("SM-"):
                code_cls = "m16-code-chip m16-code-sm"
                type_cls = "m16-type-pill m16-type-sm"
            elif code_raw.startswith("FA-"):
                code_cls = "m16-code-chip m16-code-fa"
                type_cls = "m16-type-pill m16-type-fa"
            elif code_raw.startswith("FM-"):
                code_cls = "m16-code-chip m16-code-fm"
                type_cls = "m16-type-pill m16-type-fm"
            else:
                code_cls = "m16-code-chip m16-code-sa"
                type_cls = "m16-type-pill m16-type-sa"

            rows_html_parts.append(
                f"""
                <tr class="boq-row {row_cls}">
                    <td class="boq-td cell-seq"><div class="cell-center-wrap">{seq_v}</div></td>
                    <td class="boq-td cell-code"><div class="cell-center-wrap"><span class="{code_cls}" dir="ltr">{code_esc}</span></div></td>
                    <td class="boq-td cell-type"><div class="cell-center-wrap"><span class="{type_cls}">{type_esc}</span></div></td>
                    <td class="boq-td cell-name"><div class="cell-cat-wrap" dir="auto">{item_esc}</div></td>
                    <td class="boq-td cell-desc"><div class="desc-readonly" dir="auto">{desc_esc}</div></td>
                    <td class="boq-td cell-unit"><div class="cell-center-wrap">{unit_esc}</div></td>
                    <td class="boq-td cell-qty"><div class="cell-center-wrap"><span class="boq-locked-qty" dir="ltr">{qty_v}</span></div></td>
                    <td class="boq-td cell-uprice"><div class="cell-center-wrap"><span class="boq-uprice-val" dir="ltr">{price_v}</span></div></td>
                    <td class="boq-td cell-variance"><div class="cell-center-wrap"><span class="boq-var-pill {var_cls}">{var_esc}</span></div></td>
                    <td class="boq-td cell-tcost"><div class="cell-center-wrap" dir="ltr">{tot_v}</div></td>
                </tr>
                """
            )

    master_esc = _html_mod.escape(master_project_name)
    filter_esc = _html_mod.escape(filter_label)
    tot_fmt = f"{filtered_total_cost:,.2f}"
    n_rows = int(len(df_view))

    if above_cnt > 0 and below_cnt == 0:
        var_sum_cls = "boq-var-summary-above"
        var_sum_txt = f"🔴 {above_cnt} بند أعلى من قاعدة الأسعار"
    elif below_cnt > 0 and above_cnt == 0:
        var_sum_cls = "boq-var-summary-below"
        var_sum_txt = f"🟢 {below_cnt} بند أقل من قاعدة الأسعار"
    elif above_cnt > 0 and below_cnt > 0:
        var_sum_cls = "boq-var-summary-active"
        var_sum_txt = f"🔴 {above_cnt} أعلى │ 🟢 {below_cnt} أقل"
    else:
        var_sum_cls = "boq-var-summary-neutral"
        var_sum_txt = "⚪ الأسعار مطابقة لقاعدة البيانات"

    tbody_joined = "".join(rows_html_parts)
    grand_total_row_html = f"""
        <tr class="boq-row boq-total-row">
            <td class="boq-td cell-seq"><div class="cell-center-wrap" style="font-size:1.05rem;">🏆</div></td>
            <td class="boq-td" colspan="4" style="padding:10px 12px; text-align:right;">
                <span class="boq-total-label">إجمالي تكلفة المقايسة الهندسية الموحدة</span>
            </td>
            <td class="boq-td cell-unit"><div class="cell-center-wrap">ج.م</div></td>
            <td class="boq-td cell-qty"><div class="cell-center-wrap">{n_rows} بند</div></td>
            <td class="boq-td cell-uprice"><div class="cell-center-wrap">—</div></td>
            <td class="boq-td cell-variance"><div class="cell-center-wrap">{filter_esc}</div></td>
            <td class="boq-td cell-tcost"><div class="cell-center-wrap"><span class="boq-tcost-val" dir="ltr">{tot_fmt} ج.م</span></div></td>
        </tr>
    """

    mod16_boq_html = f"""<!DOCTYPE html>
<html lang="ar" dir="rtl">
<head>
<meta charset="utf-8">
<style>
  * {{ box-sizing: border-box !important; }}
  html, body {{
    margin: 0; padding: 0; width: 100%; max-width: 100%;
    overflow-x: hidden !important; background: transparent;
    font-family: 'Segoe UI', Tahoma, Geneva, Verdana, sans-serif; color: #f8fafc;
  }}
  #mod16-unified-boq-root {{
    box-sizing: border-box !important; width: 100% !important; max-width: 100% !important;
    margin: 0 !important; padding: 0 !important; overflow-x: hidden !important; direction: rtl;
  }}
  .boq-top-banner {{
    box-sizing: border-box !important; width: 100% !important; max-width: 100% !important;
    margin: 0 0 8px 0 !important;
    background: linear-gradient(90deg, #0f172a 0%, #1e3a5f 100%);
    border: 2px solid #0d9488;
    border-right: 6px solid #14b8a6;
    border-bottom: 2px solid #0d9488;
    border-radius: 10px;
    padding: 8px 14px;
    box-shadow: 0 4px 16px rgba(13, 148, 136, 0.25);
    overflow: hidden;
  }}
  .boq-top-flex {{ display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 6px 10px; width: 100%; }}
  .boq-title-group {{ display: flex; align-items: center; flex-wrap: wrap; gap: 6px 8px; min-width: 0; max-width: 100%; }}
  .boq-main-title {{ font-weight: 900; font-size: 0.88rem; color: #ffffff; text-shadow: 0 1px 2px rgba(0,0,0,0.45); }}
  .boq-var-summary-badge {{ font-size: 0.68rem; font-weight: 800; padding: 2px 9px; border-radius: 999px; white-space: nowrap; direction: rtl; }}
  .boq-var-summary-active {{ background: rgba(30,41,59,0.92); border: 1px solid rgba(251,191,36,0.60); color: #fef08a; }}
  .boq-var-summary-above {{ background: rgba(220,38,38,0.22); border: 1px solid rgba(248,113,113,0.65); color: #fecaca; }}
  .boq-var-summary-below {{ background: rgba(22,163,74,0.22); border: 1px solid rgba(74,222,128,0.65); color: #bbf7d0; }}
  .boq-var-summary-neutral {{ background: rgba(100,116,139,0.22); border: 1px solid rgba(148,163,184,0.45); color: #cbd5e1; }}

  /* Right-Edge Royal-Purple Scrollbar — strictly contained inside bordered frame */
  .boq-table-wrapper {{
    box-sizing: border-box !important; width: 100% !important; max-width: 100% !important;
    margin: 0 !important;
    max-height: 560px;
    border: 2px solid #0d9488; border-radius: 10px;
    background: #0c1929; box-shadow: 0 8px 26px rgba(15, 23, 42, 0.55);
    overflow-x: hidden !important; overflow-y: auto !important; direction: ltr !important; position: relative;
  }}
  .boq-table-wrapper::-webkit-scrollbar {{ width: 12px; height: 12px; }}
  .boq-table-wrapper::-webkit-scrollbar-track {{ background: rgba(124, 58, 237, 0.12); border-radius: 6px; }}
  .boq-table-wrapper::-webkit-scrollbar-thumb {{ background: #7c3aed; border-radius: 6px; border: 2px solid #ede9fe; }}
  .boq-table-wrapper::-webkit-scrollbar-thumb:hover {{ background: #6d28d9; }}

  table#m16-boq-table {{
    box-sizing: border-box !important; width: 100% !important; max-width: 100% !important;
    table-layout: fixed;
    border-collapse: collapse; border-spacing: 0; direction: rtl !important; background: #0c1929;
  }}
  thead.boq-thead tr.boq-header-row {{ height: 42px; }}
  th.boq-th {{
    box-sizing: border-box; position: sticky; top: 0; z-index: 35;
    padding: 6px 4px; vertical-align: middle; text-align: center;
    background: #0f766e !important;
    background-image: linear-gradient(180deg, #0f766e 0%, #115e59 100%) !important;
    border-bottom: 2px solid #2dd4bf; border-left: 1px solid rgba(255,255,255,0.22);
    user-select: text; overflow: hidden; word-wrap: break-word; overflow-wrap: break-word;
    direction: rtl !important;
  }}
  th.boq-th:last-child {{ border-left: none; }}
  th.boq-th .th-main-title {{ display: block; font-size: 0.72rem; font-weight: 800 !important; color: #ffffff !important; text-shadow: 0 1px 2px rgba(0,0,0,0.45); line-height: 1.25; }}
  th.boq-th .th-sub-title {{ display: block; font-size: 0.58rem; font-weight: 700 !important; color: #ccfbf1 !important; margin-top: 1px; line-height: 1.15; }}

  tr.boq-row {{ transition: background-color 0.12s ease; min-height: 32px; }}
  tr.boq-even-row {{ background-color: #102033; }}
  tr.boq-odd-row {{ background-color: #162a42; }}
  tr.boq-row:hover:not(.boq-total-row) {{ background-color: #1e3a5f; }}
  td.boq-td {{
    box-sizing: border-box; position: relative; vertical-align: middle;
    border-bottom: 1px solid rgba(148,163,184,0.22); border-left: 1px solid rgba(148,163,184,0.16);
    overflow: hidden; word-wrap: break-word; overflow-wrap: break-word; direction: rtl !important;
  }}
  td.boq-td:last-child {{ border-left: none; }}

  .cell-center-wrap {{ display: flex; align-items: center; justify-content: center; text-align: center; width: 100%; height: 100%; padding: 4px 3px; white-space: normal; word-wrap: break-word; user-select: text; }}
  .cell-cat-wrap {{ font-size: 0.72rem; font-weight: 800; color: #f1f5f9; text-align: start; unicode-bidi: plaintext; padding: 5px 7px; line-height: 1.4; }}
  .desc-readonly {{ width: 100%; min-height: 26px; padding: 5px 7px; text-align: start; unicode-bidi: plaintext; font-size: 0.70rem; font-weight: 700; color: #f8fafc; line-height: 1.48; white-space: pre-wrap; word-wrap: break-word; }}
  td.cell-seq .cell-center-wrap {{ font-size: 0.72rem; font-weight: 900; color: #e2e8f0; }}
  td.cell-unit .cell-center-wrap {{ font-size: 0.70rem; font-weight: 700; color: #cbd5e1; }}
  td.cell-qty .boq-locked-qty {{ background: rgba(15,23,42,0.68); border: 1px solid rgba(148,163,184,0.32); border-radius: 5px; padding: 2px 7px; font-size: 0.72rem; font-weight: 800; color: #fde047; font-family: Consolas, monospace; }}
  td.cell-uprice .boq-uprice-val {{ background: rgba(15,23,42,0.75); border: 1px solid rgba(56,189,248,0.45); border-radius: 5px; padding: 2px 7px; font-size: 0.72rem; font-weight: 800; color: #7dd3fc; font-family: Consolas, monospace; }}
  td.cell-tcost .cell-center-wrap {{ font-size: 0.74rem; font-weight: 900; color: #34d399; font-family: Consolas, monospace; text-shadow: 0 0 6px rgba(52,211,153,0.28); }}

  .m16-code-chip {{ display: inline-block; padding: 2px 6px; border-radius: 5px; background: rgba(15,23,42,0.88); font-size: 0.68rem; font-weight: 900; white-space: nowrap; font-family: Consolas, monospace; }}
  .m16-code-sa {{ border: 1px solid rgba(45,212,191,0.70); color: #99f6e4; }}
  .m16-code-sm {{ border: 1px solid rgba(56,189,248,0.75); color: #bae6fd; }}
  .m16-code-fa {{ border: 1px solid rgba(251,146,60,0.75); color: #fed7aa; }}
  .m16-code-fm {{ border: 1px solid rgba(192,132,252,0.75); color: #e9d5ff; }}

  .m16-type-pill {{ display: inline-block; padding: 2px 6px; border-radius: 999px; font-size: 0.62rem; font-weight: 800; white-space: nowrap; }}
  .m16-type-sa {{ background: rgba(13,148,136,0.24); border: 1px solid rgba(45,212,191,0.55); color: #99f6e4; }}
  .m16-type-sm {{ background: rgba(2,132,199,0.24); border: 1px solid rgba(56,189,248,0.60); color: #bae6fd; }}
  .m16-type-fa {{ background: rgba(234,88,12,0.24); border: 1px solid rgba(251,146,60,0.60); color: #fed7aa; }}
  .m16-type-fm {{ background: rgba(147,51,234,0.24); border: 1px solid rgba(192,132,252,0.60); color: #e9d5ff; }}

  .boq-var-pill {{ display: inline-flex; align-items: center; justify-content: center; padding: 2px 7px; border-radius: 999px; font-size: 0.63rem; font-weight: 800; white-space: nowrap; direction: rtl; }}
  .var-pill-above {{ background: rgba(220,38,38,0.20); border: 1px solid rgba(248,113,113,0.65); color: #fecaca; }}
  .var-pill-below {{ background: rgba(22,163,74,0.22); border: 1px solid rgba(74,222,128,0.65); color: #bbf7d0; }}
  .var-pill-neutral {{ background: rgba(100,116,139,0.22); border: 1px solid rgba(148,163,184,0.45); color: #cbd5e1; }}

  /* Prompt #59: Ultra-compact styling for Floor Qty, Floors Count, and Total Qty columns */
  .cell-fl-qty, .cell-fl-cnt, .cell-qty {{ padding-left: 3px !important; padding-right: 3px !important; }}
  .m16-fl-qty-val {{ font-family: Consolas, monospace; font-size: 0.78rem; font-weight: 700; color: #cbd5e1; white-space: nowrap; }}
  .m16-fl-pill {{ display: inline-flex; align-items: center; justify-content: center; min-width: 24px; padding: 1px 6px; border-radius: 999px; font-family: Consolas, monospace; font-size: 0.76rem; font-weight: 900; white-space: nowrap; }}
  .m16-fl-multi {{ background: rgba(245, 158, 11, 0.24); border: 1px solid rgba(251, 191, 36, 0.72); color: #fde68a; }}
  .m16-fl-one {{ background: rgba(100, 116, 139, 0.20); border: 1px solid rgba(148, 163, 184, 0.42); color: #cbd5e1; }}

  /* Vibrant Emerald & Gold Grand Total Row */
  tr.boq-total-row {{
    box-sizing: border-box !important; width: 100% !important; max-width: 100% !important;
    background: linear-gradient(90deg, #065f46 0%, #047857 50%, #059669 100%) !important;
    border-top: 3px solid #f59e0b !important;
    border-bottom: 3px solid #f59e0b !important;
    box-shadow: 0 4px 14px rgba(5, 150, 105, 0.28) !important;
  }}
  tr.boq-total-row td.boq-td {{
    box-sizing: border-box !important; max-width: 100% !important; overflow: hidden !important;
    background: transparent !important;
    border-top: 3px solid #f59e0b !important; border-bottom: 3px solid #f59e0b !important;
    border-left: 1px solid rgba(255, 255, 255, 0.20) !important;
    padding-top: 11px !important; padding-bottom: 11px !important;
  }}
  tr.boq-total-row td.boq-td:last-child {{ border-left: none !important; }}
  tr.boq-total-row .boq-total-label {{
    font-size: 16.5px !important; font-weight: 800 !important; color: #ffffff !important;
    letter-spacing: 0.2px; text-shadow: 0 1px 2px rgba(0, 0, 0, 0.35);
  }}
  tr.boq-total-row td.cell-unit .cell-center-wrap,
  tr.boq-total-row td.cell-qty .cell-center-wrap,
  tr.boq-total-row td.cell-uprice .cell-center-wrap,
  tr.boq-total-row td.cell-variance .cell-center-wrap {{
    font-size: 13px !important; font-weight: 800 !important; color: #ecfdf5 !important;
  }}
  tr.boq-total-row td.cell-tcost .cell-center-wrap,
  tr.boq-total-row .boq-tcost-val {{
    font-size: clamp(14.5px, 1.35vw, 18px) !important; font-weight: 900 !important; color: #fde047 !important;
    text-shadow: 0 1px 2px rgba(0, 0, 0, 0.35); white-space: nowrap;
  }}
</style>
</head>
<body>
<div id="mod16-unified-boq-root" dir="rtl">
    <div class="boq-top-banner">
        <div class="boq-top-flex">
            <div class="boq-title-group">
                <span class="boq-main-title">📑 المقايسة الهندسية الموحدة: <span style="color:#fde047;">{master_esc}</span></span>
                <span class="boq-var-summary-badge boq-var-summary-active">{filter_esc} ({n_rows} بند)</span>
                <span class="boq-var-summary-badge {var_sum_cls}">{var_sum_txt}</span>
            </div>
        </div>
    </div>
    <div class="boq-table-wrapper" id="mod16-boq-table-wrapper">
        <table id="m16-boq-table" dir="rtl">
            <colgroup>
                <col style="width: 4.0%;">
                <col style="width: 6.5%;">
                <col style="width: 8.5%;">
                <col style="width: 12.5%;">
                <col style="width: 26.5%;">
                <col style="width: 6.0%;">
                <col style="width: 8.0%;">
                <col style="width: 8.5%;">
                <col style="width: 9.0%;">
                <col style="width: 10.5%;">
            </colgroup>
            <thead class="boq-thead">
                <tr class="boq-header-row">
                    <th class="boq-th"><span class="th-main-title">م</span><span class="th-sub-title">No.</span></th>
                    <th class="boq-th"><span class="th-main-title">كود البند</span><span class="th-sub-title">(SA/SM/FA/FM)</span></th>
                    <th class="boq-th"><span class="th-main-title">نوع البند</span><span class="th-sub-title">(النوع)</span></th>
                    <th class="boq-th"><span class="th-main-title">اسم البند</span><span class="th-sub-title">(Item Name)</span></th>
                    <th class="boq-th"><span class="th-main-title">توصيف البند الهندسي</span><span class="th-sub-title">(Description)</span></th>
                    <th class="boq-th"><span class="th-main-title">وحدة القياس</span><span class="th-sub-title">(Unit)</span></th>
                    <th class="boq-th"><span class="th-main-title">الكمية</span><span class="th-sub-title">(Quantity)</span></th>
                    <th class="boq-th"><span class="th-main-title">فئة السعر</span><span class="th-sub-title">(ج.م)</span></th>
                    <th class="boq-th"><span class="th-main-title">مؤشر السعر</span><span class="th-sub-title">(vs Master DB)</span></th>
                    <th class="boq-th"><span class="th-main-title">الإجمالي</span><span class="th-sub-title">(ج.م)</span></th>
                </tr>
            </thead>
            <tbody>
                {tbody_joined}
                {grand_total_row_html}
            </tbody>
        </table>
    </div>
</div>
<script>
(function() {{
    const rootEl = document.getElementById('mod16-unified-boq-root');
    const scroller = document.getElementById('mod16-boq-table-wrapper');
    function updateIframeHeight() {{
        try {{
            if (!rootEl) return;
            const h = Math.ceil(rootEl.getBoundingClientRect().height) + 8;
            if (window.frameElement && h > 100) {{
                window.frameElement.style.height = h + 'px';
            }}
        }} catch (e) {{}}
    }}
    try {{
        const pWin = window.parent || window;
        pWin.__m16BoqScrollApi = {{
            scrollToTop: function() {{
                if (!scroller) return;
                try {{ scroller.scrollTo({{ top: 0, behavior: 'smooth' }}); }} catch (e) {{ scroller.scrollTop = 0; }}
                setTimeout(function() {{ scroller.scrollTop = 0; }}, 180);
            }},
            scrollToBottom: function() {{
                if (!scroller) return;
                const dest = scroller.scrollHeight;
                try {{ scroller.scrollTo({{ top: dest, behavior: 'smooth' }}); }} catch (e) {{ scroller.scrollTop = dest; }}
                setTimeout(function() {{ scroller.scrollTop = scroller.scrollHeight; }}, 180);
            }}
        }};
    }} catch (e) {{}}
    if (typeof ResizeObserver !== 'undefined' && rootEl) {{
        new ResizeObserver(updateIframeHeight).observe(rootEl);
    }}
    updateIframeHeight();
    setTimeout(updateIframeHeight, 120);
}})();
</script>
</body>
</html>"""

    # ── Top Boundary Anchor + Strict Containment & Right-Edge Royal-Purple Scrollbar CSS ──
    st.markdown(
        """
        <style>
        div[data-testid="stElementContainer"]:has(#mod16-unified-boq-top-anchor),
        div[data-testid="stElementContainer"]:has(#mod16-unified-boq-bottom-anchor),
        div[data-testid="element-container"]:has(#mod16-unified-boq-top-anchor),
        div[data-testid="element-container"]:has(#mod16-unified-boq-bottom-anchor) {
            height: 0 !important; min-height: 0 !important; margin: 0 !important;
            padding: 0 !important; overflow: hidden !important; line-height: 0 !important;
        }
        div[class*="m16_boq_table_wrap"],
        div[class*="m16_boq_table_wrap"] > div,
        div[class*="m16_boq_table_wrap"] iframe,
        #mod16-unified-boq-wrapper {
            box-sizing: border-box !important;
            width: 100% !important;
            max-width: 100% !important;
            margin-left: 0 !important;
            margin-right: 0 !important;
            overflow-x: hidden !important;
        }
        #mod16-unified-boq-wrapper [data-testid="stDataFrameResizable"],
        #mod16-unified-boq-wrapper .dvn-scroller,
        div[class*="m16_boq_table_wrap"] [data-testid="stDataFrameResizable"],
        div[class*="m16_boq_table_wrap"] .dvn-scroller {
            direction: ltr !important;
            box-sizing: border-box !important;
            max-width: 100% !important;
        }
        #mod16-unified-boq-wrapper [role="columnheader"],
        #mod16-unified-boq-wrapper [role="gridcell"],
        div[class*="m16_boq_table_wrap"] [role="columnheader"],
        div[class*="m16_boq_table_wrap"] [role="gridcell"] {
            direction: rtl !important; unicode-bidi: plaintext !important;
        }
        #mod16-unified-boq-wrapper .dvn-scroller::-webkit-scrollbar,
        div[class*="m16_boq_table_wrap"] .dvn-scroller::-webkit-scrollbar {
            width: 12px !important; height: 12px !important;
        }
        #mod16-unified-boq-wrapper .dvn-scroller::-webkit-scrollbar-track,
        div[class*="m16_boq_table_wrap"] .dvn-scroller::-webkit-scrollbar-track {
            background-color: rgba(124, 58, 237, 0.12) !important;
        }
        #mod16-unified-boq-wrapper .dvn-scroller::-webkit-scrollbar-thumb,
        div[class*="m16_boq_table_wrap"] .dvn-scroller::-webkit-scrollbar-thumb {
            background-color: #7c3aed !important; border-radius: 6px !important;
            border: 2px solid #ede9fe !important; background-clip: content-box !important;
        }
        #mod16-unified-boq-wrapper .dvn-scroller::-webkit-scrollbar-thumb:hover,
        div[class*="m16_boq_table_wrap"] .dvn-scroller::-webkit-scrollbar-thumb:hover {
            background-color: #6d28d9 !important;
        }
        </style>
        <div id="mod16-unified-boq-top-anchor" style="height:0;margin:0;padding:0;line-height:0;overflow:hidden;"></div>
        """,
        unsafe_allow_html=True,
    )

    _boq_iframe_h = min(650, max(320, 195 + n_rows * 52))
    with st.container(key=f"{prefix}m16_boq_table_wrap"):
        render_html_iframe(mod16_boq_html, height=_boq_iframe_h, scrolling=False)

    st.markdown(
        '<div id="mod16-unified-boq-bottom-anchor" style="height:0;margin:0;padding:0;line-height:0;overflow:hidden;"></div>',
        unsafe_allow_html=True,
    )

    # ── Boundary-Clamped Royal-Violet Floating Margin Arrows (#mod16-boq-margin-arrows) ──
    _m16_arrows_ver = f"{n_rows}_{int(round(filtered_total_cost))}"
    components.html(
        f"""
        <!-- mod16_ver: {_m16_arrows_ver} -->
        <script>
        (function() {{
          try {{
            const pWin = window.parent || window;
            const pDoc = pWin.document || document;
            if (typeof pWin.__m16BoqArrowsCleanup === 'function') {{
              try {{ pWin.__m16BoqArrowsCleanup(); }} catch (eC) {{}}
            }}
            const STYLE_ID = 'mod16-boq-margin-arrows-css-v1';
            if (!pDoc.getElementById(STYLE_ID)) {{
              const stEl = pDoc.createElement('style');
              stEl.id = STYLE_ID;
              stEl.textContent =
                '#mod16-boq-margin-arrows{{' +
                'position:fixed;top:0;transform:none;z-index:9989;' +
                'display:flex;flex-direction:column;align-items:center;gap:5px;' +
                'background:rgba(30,17,58,0.92);padding:4px 2px;border-radius:6px;' +
                'border:1px solid #a78bfa;box-shadow:0 4px 12px rgba(109,40,217,0.35);' +
                'backdrop-filter:blur(5px);direction:rtl;' +
                'opacity:0;visibility:hidden;pointer-events:none;' +
                'transition:opacity 0.15s ease,visibility 0.15s ease;}}' +
                '#mod16-boq-margin-arrows.mod16-arrows-visible{{' +
                'opacity:1;visibility:visible;pointer-events:auto;}}' +
                '#mod16-boq-margin-arrows button.mod16-boq-arrow-btn{{' +
                'width:18px;height:28px;min-width:18px;min-height:28px;padding:0;margin:0;' +
                'font-size:12px;font-weight:900;line-height:1;background:linear-gradient(135deg,#6d28d9 0%,#7c3aed 100%) !important;' +
                'color:#ffffff !important;border:2px solid #ddd6fe !important;border-radius:4px;cursor:pointer;' +
                'display:flex;align-items:center;justify-content:center;' +
                'box-shadow:0 4px 12px rgba(109,40,217,0.35) !important;' +
                'transition:transform 0.13s ease,background 0.13s ease,box-shadow 0.13s ease,border-color 0.13s ease;' +
                'user-select:none;outline:none;}}' +
                '#mod16-boq-margin-arrows button.mod16-boq-arrow-btn:hover{{' +
                'background:linear-gradient(135deg,#5b21b6 0%,#6d28d9 100%) !important;border-color:#fde047 !important;transform:scale(1.06);}}' +
                '#mod16-boq-margin-arrows button.mod16-boq-arrow-btn:active{{' +
                'background:linear-gradient(135deg,#5b21b6 0%,#6d28d9 100%) !important;border-color:#fde047 !important;transform:scale(0.94);}}';
              (pDoc.head || pDoc.documentElement).appendChild(stEl);
            }}
            const stale = pDoc.getElementById('mod16-boq-margin-arrows');
            if (stale) stale.remove();

            const bar = pDoc.createElement('div');
            bar.id = 'mod16-boq-margin-arrows';
            bar.setAttribute('dir', 'rtl');
            bar.innerHTML =
              '<button type="button" id="mod16-boq-up-btn" class="mod16-boq-arrow-btn" title="العودة إلى أعلى المقايسة الهندسية الموحدة" aria-label="العودة إلى أعلى المقايسة الهندسية الموحدة">⬆️</button>' +
              '<button type="button" id="mod16-boq-down-btn" class="mod16-boq-arrow-btn" title="الانتقال إلى نهاية المقايسة الهندسية الموحدة" aria-label="الانتقال إلى نهاية المقايسة الهندسية الموحدة">⬇️</button>';
            pDoc.body.appendChild(bar);

            function getMainScroller() {{
              return (
                pDoc.querySelector('section[data-testid="stMain"]') ||
                pDoc.querySelector('[data-testid="stAppViewContainer"]') ||
                pDoc.scrollingElement || pDoc.documentElement
              );
            }}
            function getFloatingSidebarInnerLeft(vw) {{
              let minLeft = vw - 8;
              try {{
                ['ecp-floating-calc-fab', 'ecp-scroll-top-fab', 'ecp-scroll-bottom-fab', 'ecp-toggle-sidebar-fab', 'ecp-exit-project-fab'].forEach(function(fid) {{
                  const el = pDoc.getElementById(fid);
                  if (!el) return;
                  const r = el.getBoundingClientRect();
                  if (r && r.width > 0 && r.height > 0 && r.left > vw * 0.5 && r.left < minLeft) minLeft = r.left;
                }});
              }} catch (e) {{}}
              return minLeft;
            }}
            function hideBar() {{
              bar.classList.remove('mod16-arrows-visible');
              bar.style.opacity = '0'; bar.style.visibility = 'hidden'; bar.style.pointerEvents = 'none';
            }}
            function showBar() {{
              bar.classList.add('mod16-arrows-visible');
              bar.style.opacity = '1'; bar.style.visibility = 'visible'; bar.style.pointerEvents = 'auto';
            }}
            function updatePosition() {{
              try {{
                const topAnchor = pDoc.getElementById('mod16-unified-boq-top-anchor');
                const bottomAnchor = pDoc.getElementById('mod16-unified-boq-bottom-anchor');
                if (!topAnchor || !bottomAnchor || !pDoc.contains(topAnchor) || !pDoc.contains(bottomAnchor)) {{ hideBar(); return; }}
                const wrapEl = pDoc.querySelector('div[class*="m16_boq_table_wrap"]');
                const wrapRect = wrapEl ? wrapEl.getBoundingClientRect() : null;
                if (!wrapRect || wrapRect.height < 40 || wrapRect.width < 120) {{ hideBar(); return; }}

                const topRect = topAnchor.getBoundingClientRect();
                const bottomRect = bottomAnchor.getBoundingClientRect();
                const vw = pWin.innerWidth || pDoc.documentElement.clientWidth || 1280;
                const vh = pWin.innerHeight || pDoc.documentElement.clientHeight || 800;

                if (bottomRect.top <= 40 || topRect.bottom >= vh - 40) {{ hideBar(); return; }}

                const barW = bar.offsetWidth || 24;
                const barH = bar.offsetHeight || 70;
                const minTop = topRect.top + 12;
                const maxTop = bottomRect.top - barH - 12;
                if (maxTop < minTop - 4) {{ hideBar(); return; }}

                const visTop = Math.max(topRect.top, 56);
                const visBot = Math.min(bottomRect.top, vh - 16);
                const idealTop = ((visTop + visBot) / 2) - (barH / 2);
                const clampedTop = Math.max(minTop, Math.min(maxTop, idealTop));

                const iframeEl = wrapEl ? (wrapEl.querySelector('iframe') || wrapEl) : null;
                const tableRect = iframeEl ? iframeEl.getBoundingClientRect() : wrapRect;
                const expEl = wrapEl ? wrapEl.closest('[data-testid="stExpander"]') : null;
                const outerRect = expEl ? expEl.getBoundingClientRect() : null;
                const fabLeft = getFloatingSidebarInnerLeft(vw);
                const maxRightBoundary = Math.min(vw - 6, fabLeft - 8);
                let baseLeft = tableRect.right + 6;
                if (baseLeft + barW > maxRightBoundary) {{
                  baseLeft = Math.max(tableRect.right + 3, maxRightBoundary - barW);
                }}
                const halfNudge = Math.round(barW * 0.5);
                let leftPos = baseLeft - halfNudge;
                if (outerRect && outerRect.right > tableRect.right + 4) {{
                  const corridorMid = Math.round(((tableRect.right + outerRect.right) / 2) - (barW / 2));
                  leftPos = corridorMid;
                }}
                leftPos = Math.max(tableRect.right + 3, Math.min(leftPos, maxRightBoundary - barW));
                if (leftPos + barW > vw - 2) {{
                  leftPos = Math.max(4, vw - barW - 4);
                }}

                bar.style.top = Math.round(clampedTop) + 'px';
                bar.style.left = Math.round(leftPos) + 'px';
                bar.style.right = 'auto';
                showBar();
              }} catch (e) {{ hideBar(); }}
            }}
            function scrollTableAndPage(dir) {{
              try {{
                const api = pWin.__m16BoqScrollApi;
                if (api) {{
                  if (dir === 'up' && typeof api.scrollToTop === 'function') api.scrollToTop();
                  if (dir === 'down' && typeof api.scrollToBottom === 'function') api.scrollToBottom();
                }}
                const wrapEl = pDoc.querySelector('div[class*="m16_boq_table_wrap"]');
                if (wrapEl) {{
                  const dvn = wrapEl.querySelector('.dvn-scroller');
                  if (dvn) {{
                    const dDest = (dir === 'up') ? 0 : dvn.scrollHeight;
                    try {{ dvn.scrollTo({{ top: dDest, behavior: 'smooth' }}); }} catch (eD) {{ dvn.scrollTop = dDest; }}
                    setTimeout(function() {{ dvn.scrollTop = (dir === 'up') ? 0 : dvn.scrollHeight; }}, 180);
                  }}
                }}
                const anchor = pDoc.getElementById(
                  dir === 'up' ? 'mod16-unified-boq-top-anchor' : 'mod16-unified-boq-bottom-anchor'
                );
                if (anchor && typeof anchor.scrollIntoView === 'function') {{
                  try {{
                    anchor.scrollIntoView({{
                      behavior: 'smooth',
                      block: (dir === 'up') ? 'start' : 'end'
                    }});
                  }} catch (eV) {{}}
                }}
                const sc = getMainScroller();
                if (sc && anchor) {{
                  const scRect = sc.getBoundingClientRect ? sc.getBoundingClientRect() : {{ top: 0 }};
                  const aRect = anchor.getBoundingClientRect();
                  const vh = pWin.innerHeight || pDoc.documentElement.clientHeight || 800;
                  const offset = (dir === 'up') ? 64 : (vh - 48);
                  const targetTop = Math.max(0, Math.round((sc.scrollTop || 0) + (aRect.top - scRect.top) - offset));
                  try {{ sc.scrollTo({{ top: targetTop, behavior: 'smooth' }}); }} catch (eS) {{ sc.scrollTop = targetTop; }}
                }}
              }} catch (e) {{}}
            }}
            const upBtn = bar.querySelector('#mod16-boq-up-btn');
            const downBtn = bar.querySelector('#mod16-boq-down-btn');
            if (upBtn) upBtn.addEventListener('click', function(ev) {{ ev.preventDefault(); ev.stopPropagation(); scrollTableAndPage('up'); }});
            if (downBtn) downBtn.addEventListener('click', function(ev) {{ ev.preventDefault(); ev.stopPropagation(); scrollTableAndPage('down'); }});

            let rafPending = false;
            const scheduleUpdate = function() {{
              if (rafPending) return;
              rafPending = true;
              (pWin.requestAnimationFrame || function(fn) {{ return setTimeout(fn, 16); }})(function() {{
                rafPending = false;
                updatePosition();
              }});
            }};
            const mainSc = getMainScroller();
            if (mainSc) mainSc.addEventListener('scroll', scheduleUpdate, {{ passive: true }});
            pWin.addEventListener('scroll', scheduleUpdate, {{ passive: true }});
            pWin.addEventListener('resize', scheduleUpdate, {{ passive: true }});
            const mo = new MutationObserver(scheduleUpdate);
            if (pDoc.body) mo.observe(pDoc.body, {{ childList: true, subtree: true, attributes: true, attributeFilter: ['open', 'style', 'class'] }});

            pWin.__m16BoqArrowsCleanup = function() {{
              try {{
                if (mainSc) mainSc.removeEventListener('scroll', scheduleUpdate);
                pWin.removeEventListener('scroll', scheduleUpdate);
                pWin.removeEventListener('resize', scheduleUpdate);
                mo.disconnect();
                const cur = pDoc.getElementById('mod16-boq-margin-arrows');
                if (cur) cur.remove();
              }} catch (e) {{}}
            }};
            updatePosition();
            setTimeout(updatePosition, 120);
            setTimeout(updatePosition, 350);
          }} catch (e) {{}}
        }})();
        </script>
        """,
        height=0,
    )


def _render_per_project_boq_tables(
    ordered_projects: List[Dict[str, Any]],
    master_project_name: str,
    selected_cat_filter: str,
    search_query: str,
    prefix: str = "",
) -> List[Dict[str, Any]]:
    """
    عرض «المقايسة الهندسية الموحدة» بأسلوب (مشروع مشروع):
      - لكل مشروع مختار: ترويسة المشروع (Navy Gradient) + جدول بنوده (SA/SM/FA/FM)
        بصف عناوين Slate-Teal (#0f766e) وشريط تمرير بنفسجي ملكي (#7c3aed) على الحافة اليمنى
        وشريط مجموع تكلفة أعمال المشروع أسفل الجدول مباشرة.
      - متحكم أسهم تمرير عائم واحد (#mod16-boq-margin-arrows) يلتصق تلقائياً بجدول المشروع
        الظاهر حالياً فقط بين مرساتي #mod16-proj-top-{idx} و #mod16-proj-bottom-{idx} دون أي تداخل.
    يعيد قائمة ملخصات المشاريع بعد تطبيق الفلتر لاستخدامها في «البيان المجمع لإجماليات المشاريع».
    """
    master_esc = _html_mod.escape(master_project_name)
    filter_esc = _html_mod.escape(selected_cat_filter)
    q_str = (search_query or "").strip().lower()

    # Main section header for «المقايسة الهندسية الموحدة»
    st.markdown(
        _compact_html(f"""
        <div dir="rtl" style="
            background: linear-gradient(90deg, #0f172a 0%, #1e3a5f 100%);
            border: 2px solid #0d9488;
            border-right: 6px solid #14b8a6;
            border-radius: 10px;
            padding: 10px 16px;
            margin: 6px 0 14px 0;
            box-shadow: 0 4px 16px rgba(13, 148, 136, 0.25);
            display: flex;
            justify-content: space-between;
            align-items: center;
            flex-wrap: wrap;
            gap: 8px;
        ">
            <div style="font-size: 1.02rem; font-weight: 900; color: #ffffff;">
                📑 المقايسة الهندسية الموحدة: <span style="color:#fde047;">{master_esc}</span>
            </div>
            <div style="display:flex; align-items:center; gap:8px; flex-wrap:wrap;">
                <span style="background:rgba(15,23,42,0.75); border:1px solid #2dd4bf; color:#99f6e4; border-radius:999px; padding:2px 10px; font-size:0.76rem; font-weight:800;">
                    عدد المشاريع: {len(ordered_projects)}
                </span>
                <span style="background:rgba(30,41,59,0.92); border:1px solid rgba(251,191,36,0.60); color:#fef08a; border-radius:999px; padding:2px 10px; font-size:0.76rem; font-weight:800;">
                    التصفية: {filter_esc}
                </span>
            </div>
        </div>
        """),
        unsafe_allow_html=True,
    )

    # Shared containment & right-edge royal-purple scrollbar CSS for all per-project wrappers
    st.markdown(
        """
        <style>
        div[data-testid="stElementContainer"]:has([id^="mod16-proj-top-"]),
        div[data-testid="stElementContainer"]:has([id^="mod16-proj-bottom-"]),
        div[data-testid="element-container"]:has([id^="mod16-proj-top-"]),
        div[data-testid="element-container"]:has([id^="mod16-proj-bottom-"]) {
            height: 0 !important; min-height: 0 !important; margin: 0 !important;
            padding: 0 !important; overflow: hidden !important; line-height: 0 !important;
        }
        div[class*="m16_proj_boq_wrap_"],
        div[class*="m16_proj_boq_wrap_"] > div,
        div[class*="m16_proj_boq_wrap_"] iframe {
            box-sizing: border-box !important;
            width: 100% !important;
            max-width: 100% !important;
            margin-left: 0 !important;
            margin-right: 0 !important;
            overflow-x: hidden !important;
        }
        div[class*="m16_proj_boq_wrap_"] [data-testid="stDataFrameResizable"],
        div[class*="m16_proj_boq_wrap_"] .dvn-scroller {
            direction: ltr !important;
            box-sizing: border-box !important;
            max-width: 100% !important;
        }
        div[class*="m16_proj_boq_wrap_"] [role="columnheader"],
        div[class*="m16_proj_boq_wrap_"] [role="gridcell"] {
            direction: rtl !important; unicode-bidi: plaintext !important;
        }
        div[class*="m16_proj_boq_wrap_"] .dvn-scroller::-webkit-scrollbar {
            width: 12px !important; height: 12px !important;
        }
        div[class*="m16_proj_boq_wrap_"] .dvn-scroller::-webkit-scrollbar-track {
            background-color: rgba(124, 58, 237, 0.12) !important;
        }
        div[class*="m16_proj_boq_wrap_"] .dvn-scroller::-webkit-scrollbar-thumb {
            background-color: #7c3aed !important; border-radius: 6px !important;
            border: 2px solid #ede9fe !important; background-clip: content-box !important;
        }
        div[class*="m16_proj_boq_wrap_"] .dvn-scroller::-webkit-scrollbar-thumb:hover {
            background-color: #6d28d9 !important;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )

    filtered_project_summaries: List[Dict[str, Any]] = []

    for idx, proj in enumerate(ordered_projects):
        p_name = str(proj.get("name") or f"Project {idx + 1}")
        p_name_esc = _html_mod.escape(p_name)
        df_proj_raw: pd.DataFrame = proj.get("items_df", pd.DataFrame(columns=INTEGRATED_BOQ_COLUMNS)).copy()

        if selected_cat_filter == CAT_MOD1:
            df_proj = df_proj_raw[df_proj_raw[COL_CAT] == CAT_MOD1].copy()
        elif selected_cat_filter == CAT_MOD15:
            df_proj = df_proj_raw[df_proj_raw[COL_CAT] == CAT_MOD15].copy()
        else:
            df_proj = df_proj_raw.copy()

        if q_str and not df_proj.empty:
            mask_p = (
                df_proj[COL_CODE].astype(str).str.lower().str.contains(q_str, regex=False, na=False)
                | df_proj[COL_ITEM].astype(str).str.lower().str.contains(q_str, regex=False, na=False)
                | df_proj[COL_DESC].astype(str).str.lower().str.contains(q_str, regex=False, na=False)
            )
            df_proj = df_proj[mask_p].copy()

        if not df_proj.empty:
            df_proj = df_proj.reset_index(drop=True)
            df_proj[COL_SEQ] = list(range(1, len(df_proj) + 1))

        p_struct_sub = round(
            float(df_proj[df_proj[COL_CAT] == CAT_MOD1][COL_TOTAL].sum()) if not df_proj.empty else 0.0, 2
        )
        p_finish_sub = round(
            float(df_proj[df_proj[COL_CAT] == CAT_MOD15][COL_TOTAL].sum()) if not df_proj.empty else 0.0, 2
        )
        p_grand_sub = round(p_struct_sub + p_finish_sub, 2)
        n_rows_p = int(len(df_proj))

        p_floors = max(1, int(proj.get("num_floors", 1) or 1))
        filtered_project_summaries.append({
            "index": idx + 1,
            "name": p_name,
            "num_floors": p_floors,
            "items_count": n_rows_p,
            "structural_subtotal": p_struct_sub,
            "finishing_subtotal": p_finish_sub,
            "project_grand_total": p_grand_sub,
        })

        above_cnt = 0
        below_cnt = 0
        _ui_code_to_slot = _build_db_code_to_slot_map()
        rows_html_parts: List[str] = []
        if df_proj.empty:
            rows_html_parts.append(
                """
                <tr class="boq-row boq-even-row">
                    <td class="boq-td" colspan="11" style="padding:20px; text-align:center; color:#94a3b8; font-weight:800; font-size:0.88rem;">
                        لا توجد بنود مطابقة لمعيار التصفية المحدد داخل هذا المشروع.
                    </td>
                </tr>
                """
            )
        else:
            for idx_r, (_, r) in enumerate(df_proj.iterrows()):
                row_cls = "boq-even-row" if idx_r % 2 == 0 else "boq-odd-row"
                seq_v = _html_mod.escape(str(r.get(COL_SEQ, idx_r + 1)))
                code_raw = str(r.get(COL_CODE, "") or "").strip().upper()
                code_esc = _html_mod.escape(code_raw or "—")
                type_esc = _html_mod.escape(str(r.get(COL_TYPE, "") or _infer_type_from_code(code_raw)))
                item_esc = _html_mod.escape(str(r.get(COL_ITEM, "")))
                desc_esc = _html_mod.escape(str(r.get(COL_DESC, "")))
                unit_esc = _html_mod.escape(str(r.get(COL_UNIT, "")))
                tot_q_num = float(r.get(COL_QTY, 0.0))
                fl_q_num, row_fl_num, tot_q_disp = _resolve_row_floor_breakdown(
                    code_raw, tot_q_num, p_floors, _ui_code_to_slot
                )
                fl_qty_v = f"{fl_q_num:,.2f}"
                tot_qty_v = f"{tot_q_disp:,.2f}"
                price_v = f"{float(r.get(COL_PRICE, 0.0)):,.2f}"
                tot_v = f"{float(r.get(COL_TOTAL, 0.0)):,.2f}"
                var_raw = str(r.get(COL_VAR, "") or "⚪ مطابق (0%)")
                fl_badge_cls = "m16-fl-pill m16-fl-multi" if row_fl_num > 1 else "m16-fl-pill m16-fl-one"

                if "🔴" in var_raw or "أعلى" in var_raw:
                    above_cnt += 1
                elif "🟢" in var_raw or "أقل" in var_raw:
                    below_cnt += 1

                if code_raw.startswith("SM-"):
                    code_cls = "m16-code-chip m16-code-sm"
                    type_cls = "m16-type-pill m16-type-sm"
                elif code_raw.startswith("FA-"):
                    code_cls = "m16-code-chip m16-code-fa"
                    type_cls = "m16-type-pill m16-type-fa"
                elif code_raw.startswith("FM-"):
                    code_cls = "m16-code-chip m16-code-fm"
                    type_cls = "m16-type-pill m16-type-fm"
                else:
                    code_cls = "m16-code-chip m16-code-sa"
                    type_cls = "m16-type-pill m16-type-sa"

                rows_html_parts.append(
                    f"""
                    <tr class="boq-row {row_cls}">
                        <td class="boq-td cell-seq"><div class="cell-center-wrap">{seq_v}</div></td>
                        <td class="boq-td cell-code"><div class="cell-center-wrap"><span class="{code_cls}" dir="ltr">{code_esc}</span></div></td>
                        <td class="boq-td cell-type"><div class="cell-center-wrap"><span class="{type_cls}">{type_esc}</span></div></td>
                        <td class="boq-td cell-name"><div class="cell-cat-wrap" dir="auto">{item_esc}</div></td>
                        <td class="boq-td cell-desc"><div class="desc-readonly" dir="auto">{desc_esc}</div></td>
                        <td class="boq-td cell-unit"><div class="cell-center-wrap">{unit_esc}</div></td>
                        <td class="boq-td cell-fl-qty"><div class="cell-center-wrap"><span class="m16-fl-qty-val" dir="ltr">{fl_qty_v}</span></div></td>
                        <td class="boq-td cell-fl-cnt"><div class="cell-center-wrap"><span class="{fl_badge_cls}" dir="ltr">{row_fl_num}</span></div></td>
                        <td class="boq-td cell-qty"><div class="cell-center-wrap"><span class="boq-locked-qty" dir="ltr">{tot_qty_v}</span></div></td>
                        <td class="boq-td cell-uprice"><div class="cell-center-wrap"><span class="boq-uprice-val" dir="ltr">{price_v}</span></div></td>
                        <td class="boq-td cell-tcost"><div class="cell-center-wrap" dir="ltr">{tot_v}</div></td>
                    </tr>
                    """
                )

        if above_cnt > 0 and below_cnt == 0:
            var_sum_cls = "boq-var-summary-above"
            var_sum_txt = f"🔴 {above_cnt} بند أعلى من قاعدة الأسعار"
        elif below_cnt > 0 and above_cnt == 0:
            var_sum_cls = "boq-var-summary-below"
            var_sum_txt = f"🟢 {below_cnt} بند أقل من قاعدة الأسعار"
        elif above_cnt > 0 and below_cnt > 0:
            var_sum_cls = "boq-var-summary-active"
            var_sum_txt = f"🔴 {above_cnt} أعلى │ 🟢 {below_cnt} أقل"
        else:
            var_sum_cls = "boq-var-summary-neutral"
            var_sum_txt = "⚪ الأسعار مطابقة لقاعدة البيانات"

        scope_badges: List[str] = []
        if proj.get("has_mod1"):
            scope_badges.append("🟦 إنشائي (SA/SM)")
        if proj.get("has_mod15"):
            scope_badges.append("🟠 مباني وتشطيبات (FA/FM)")
        scope_str = " + ".join(scope_badges) if scope_badges else "بنود المشروع"

        tbody_joined = "".join(rows_html_parts)
        proj_html = f"""<!DOCTYPE html>
<html lang="ar" dir="rtl">
<head>
<meta charset="utf-8">
<style>
  * {{ box-sizing: border-box !important; }}
  html, body {{
    margin: 0; padding: 0; width: 100%; max-width: 100%;
    overflow-x: hidden !important; background: transparent;
    font-family: 'Segoe UI', Tahoma, Geneva, Verdana, sans-serif; color: #f8fafc;
  }}
  #mod16-project-boq-wrapper-{idx} {{
    box-sizing: border-box !important; width: 100% !important; max-width: 100% !important;
    margin: 0 !important; padding: 0 !important; overflow-x: hidden !important; direction: rtl;
  }}
  .boq-top-banner {{
    box-sizing: border-box !important; width: 100% !important; max-width: 100% !important;
    margin: 0 !important;
    background: linear-gradient(90deg, #0f172a 0%, #1e3a5f 100%);
    border: 2px solid #0d9488;
    border-right: 6px solid #14b8a6;
    border-bottom: 2px solid #0d9488;
    border-radius: 10px 10px 0 0;
    padding: 9px 14px;
    box-shadow: 0 4px 14px rgba(13, 148, 136, 0.22);
    overflow: hidden;
  }}
  .boq-top-flex {{ display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 6px 10px; width: 100%; }}
  .boq-title-group {{ display: flex; align-items: center; flex-wrap: wrap; gap: 6px 8px; min-width: 0; max-width: 100%; }}
  .boq-main-title {{ font-weight: 900; font-size: 0.92rem; color: #ffffff; text-shadow: 0 1px 2px rgba(0,0,0,0.45); }}
  .boq-var-summary-badge {{ font-size: 0.68rem; font-weight: 800; padding: 2px 9px; border-radius: 999px; white-space: nowrap; direction: rtl; }}
  .boq-var-summary-active {{ background: rgba(30,41,59,0.92); border: 1px solid rgba(251,191,36,0.60); color: #fef08a; }}
  .boq-var-summary-above {{ background: rgba(220,38,38,0.22); border: 1px solid rgba(248,113,113,0.65); color: #fecaca; }}
  .boq-var-summary-below {{ background: rgba(22,163,74,0.22); border: 1px solid rgba(74,222,128,0.65); color: #bbf7d0; }}
  .boq-var-summary-neutral {{ background: rgba(100,116,139,0.22); border: 1px solid rgba(148,163,184,0.45); color: #cbd5e1; }}

  .boq-table-wrapper {{
    box-sizing: border-box !important; width: 100% !important; max-width: 100% !important;
    margin: 0 !important;
    max-height: 460px;
    border-left: 2px solid #0d9488;
    border-right: 2px solid #0d9488;
    background: #0c1929;
    overflow-x: hidden !important; overflow-y: auto !important; direction: ltr !important; position: relative;
  }}
  .boq-table-wrapper::-webkit-scrollbar {{ width: 12px; height: 12px; }}
  .boq-table-wrapper::-webkit-scrollbar-track {{ background: rgba(124, 58, 237, 0.12); border-radius: 6px; }}
  .boq-table-wrapper::-webkit-scrollbar-thumb {{ background: #7c3aed; border-radius: 6px; border: 2px solid #ede9fe; }}
  .boq-table-wrapper::-webkit-scrollbar-thumb:hover {{ background: #6d28d9; }}

  table.m16-proj-table {{
    box-sizing: border-box !important; width: 100% !important; max-width: 100% !important;
    table-layout: fixed;
    border-collapse: collapse; border-spacing: 0; direction: rtl !important; background: #0c1929;
  }}
  thead.boq-thead tr.boq-header-row {{ height: 42px; }}
  th.boq-th {{
    box-sizing: border-box; position: sticky; top: 0; z-index: 35;
    padding: 6px 4px; vertical-align: middle; text-align: center;
    background: #0f766e !important;
    background-image: linear-gradient(180deg, #0f766e 0%, #115e59 100%) !important;
    border-bottom: 2px solid #2dd4bf; border-left: 1px solid rgba(255,255,255,0.22);
    user-select: text; overflow: hidden; word-wrap: break-word; overflow-wrap: break-word;
    direction: rtl !important;
  }}
  th.boq-th:last-child {{ border-left: none; }}
  th.boq-th .th-main-title {{ display: block; font-size: 0.72rem; font-weight: 800 !important; color: #ffffff !important; text-shadow: 0 1px 2px rgba(0,0,0,0.45); line-height: 1.25; }}
  th.boq-th .th-sub-title {{ display: block; font-size: 0.58rem; font-weight: 700 !important; color: #ccfbf1 !important; margin-top: 1px; line-height: 1.15; }}

  tr.boq-row {{ transition: background-color 0.12s ease; min-height: 32px; }}
  tr.boq-even-row {{ background-color: #102033; }}
  tr.boq-odd-row {{ background-color: #162a42; }}
  tr.boq-row:hover {{ background-color: #1e3a5f; }}
  td.boq-td {{
    box-sizing: border-box; position: relative; vertical-align: middle;
    border-bottom: 1px solid rgba(148,163,184,0.22); border-left: 1px solid rgba(148,163,184,0.16);
    overflow: hidden; word-wrap: break-word; overflow-wrap: break-word; direction: rtl !important;
  }}
  td.boq-td:last-child {{ border-left: none; }}

  .cell-center-wrap {{ display: flex; align-items: center; justify-content: center; text-align: center; width: 100%; height: 100%; padding: 4px 3px; white-space: normal; word-wrap: break-word; user-select: text; }}
  .cell-cat-wrap {{ font-size: 0.72rem; font-weight: 800; color: #f1f5f9; text-align: start; unicode-bidi: plaintext; padding: 5px 7px; line-height: 1.4; }}
  .desc-readonly {{ width: 100%; min-height: 26px; padding: 5px 7px; text-align: start; unicode-bidi: plaintext; font-size: 0.70rem; font-weight: 700; color: #f8fafc; line-height: 1.48; white-space: pre-wrap; word-wrap: break-word; }}
  td.cell-seq .cell-center-wrap {{ font-size: 0.72rem; font-weight: 900; color: #e2e8f0; }}
  td.cell-unit .cell-center-wrap {{ font-size: 0.70rem; font-weight: 700; color: #cbd5e1; }}
  td.cell-qty .boq-locked-qty {{ background: rgba(15,23,42,0.68); border: 1px solid rgba(148,163,184,0.32); border-radius: 5px; padding: 2px 7px; font-size: 0.72rem; font-weight: 800; color: #fde047; font-family: Consolas, monospace; }}
  td.cell-uprice .boq-uprice-val {{ background: rgba(15,23,42,0.75); border: 1px solid rgba(56,189,248,0.45); border-radius: 5px; padding: 2px 7px; font-size: 0.72rem; font-weight: 800; color: #7dd3fc; font-family: Consolas, monospace; }}
  td.cell-tcost .cell-center-wrap {{ font-size: 0.74rem; font-weight: 900; color: #34d399; font-family: Consolas, monospace; text-shadow: 0 0 6px rgba(52,211,153,0.28); }}

  .m16-code-chip {{ display: inline-block; padding: 2px 6px; border-radius: 5px; background: rgba(15,23,42,0.88); font-size: 0.68rem; font-weight: 900; white-space: nowrap; font-family: Consolas, monospace; }}
  .m16-code-sa {{ border: 1px solid rgba(45,212,191,0.70); color: #99f6e4; }}
  .m16-code-sm {{ border: 1px solid rgba(56,189,248,0.75); color: #bae6fd; }}
  .m16-code-fa {{ border: 1px solid rgba(251,146,60,0.75); color: #fed7aa; }}
  .m16-code-fm {{ border: 1px solid rgba(192,132,252,0.75); color: #e9d5ff; }}

  .m16-type-pill {{ display: inline-block; padding: 2px 6px; border-radius: 999px; font-size: 0.62rem; font-weight: 800; white-space: nowrap; }}
  .m16-type-sa {{ background: rgba(13,148,136,0.24); border: 1px solid rgba(45,212,191,0.55); color: #99f6e4; }}
  .m16-type-sm {{ background: rgba(2,132,199,0.24); border: 1px solid rgba(56,189,248,0.60); color: #bae6fd; }}
  .m16-type-fa {{ background: rgba(234,88,12,0.24); border: 1px solid rgba(251,146,60,0.60); color: #fed7aa; }}
  .m16-type-fm {{ background: rgba(147,51,234,0.24); border: 1px solid rgba(192,132,252,0.60); color: #e9d5ff; }}

  .boq-var-pill {{ display: inline-flex; align-items: center; justify-content: center; padding: 2px 7px; border-radius: 999px; font-size: 0.63rem; font-weight: 800; white-space: nowrap; direction: rtl; }}
  .var-pill-above {{ background: rgba(220,38,38,0.20); border: 1px solid rgba(248,113,113,0.65); color: #fecaca; }}
  .var-pill-below {{ background: rgba(22,163,74,0.22); border: 1px solid rgba(74,222,128,0.65); color: #bbf7d0; }}
  .var-pill-neutral {{ background: rgba(100,116,139,0.22); border: 1px solid rgba(148,163,184,0.45); color: #cbd5e1; }}

  /* Prompt #59: Ultra-compact styling for Floor Qty, Floors Count, and Total Qty columns */
  .cell-fl-qty, .cell-fl-cnt, .cell-qty {{ padding-left: 3px !important; padding-right: 3px !important; }}
  .m16-fl-qty-val {{ font-family: Consolas, monospace; font-size: 0.78rem; font-weight: 700; color: #cbd5e1; white-space: nowrap; }}
  .m16-fl-pill {{ display: inline-flex; align-items: center; justify-content: center; min-width: 24px; padding: 1px 6px; border-radius: 999px; font-family: Consolas, monospace; font-size: 0.76rem; font-weight: 900; white-space: nowrap; }}
  .m16-fl-multi {{ background: rgba(245, 158, 11, 0.24); border: 1px solid rgba(251, 191, 36, 0.72); color: #fde68a; }}
  .m16-fl-one {{ background: rgba(100, 116, 139, 0.20); border: 1px solid rgba(148, 163, 184, 0.42); color: #cbd5e1; }}

  /* Per-Project Subtotal Bar Directly Beneath Project Table */
  .proj-subtotal-bar {{
    box-sizing: border-box !important;
    width: 100% !important;
    max-width: 100% !important;
    background: linear-gradient(90deg, #1e3a5f 0%, #0f766e 100%);
    border: 2px solid #0d9488;
    border-top: 2px solid #14b8a6;
    border-bottom: 2px solid #14b8a6;
    border-radius: 0 0 10px 10px;
    padding: 10px 16px;
    display: flex;
    justify-content: space-between;
    align-items: center;
    flex-wrap: wrap;
    gap: 8px;
    direction: rtl;
    box-shadow: 0 4px 14px rgba(15, 118, 110, 0.28);
  }}
  .proj-subtotal-label {{
    color: #ffffff;
    font-size: 15.5px;
    font-weight: 900;
    text-shadow: 0 1px 2px rgba(0,0,0,0.35);
  }}
  .proj-subtotal-meta {{
    color: #ccfbf1;
    font-size: 12px;
    font-weight: 700;
    margin-right: 10px;
  }}
  .proj-subtotal-amount {{
    color: #fde047;
    font-size: 17px;
    font-weight: 900;
    font-family: Consolas, monospace;
    text-shadow: 0 1px 2px rgba(0,0,0,0.40);
    white-space: nowrap;
  }}
</style>
</head>
<body>
<div id="mod16-project-boq-wrapper-{idx}" dir="rtl">
    <div class="boq-top-banner">
        <div class="boq-top-flex">
            <div class="boq-title-group">
                <span class="boq-main-title">🏗️ المشروع ({idx + 1}): <span style="color:#fde047;">{p_name_esc}</span></span>
                <span class="boq-var-summary-badge" style="background:rgba(245,158,11,0.22); border:1px solid #f59e0b; color:#fde68a;">🏢 عدد الأدوار: {p_floors} دور</span>
                <span class="boq-var-summary-badge boq-var-summary-active">{scope_str} ({n_rows_p} بند)</span>
                <span class="boq-var-summary-badge {var_sum_cls}">{var_sum_txt}</span>
            </div>
        </div>
    </div>
    <div class="boq-table-wrapper" id="mod16-proj-scroller-{idx}">
        <table class="m16-proj-table" dir="rtl">
            <colgroup>
                <col style="width: 3.0%;">
                <col style="width: 6.0%;">
                <col style="width: 8.0%;">
                <col style="width: 13.0%;">
                <col style="width: 24.0%;">
                <col style="width: 5.5%;">
                <col style="width: 7.0%;">
                <col style="width: 5.5%;">
                <col style="width: 7.5%;">
                <col style="width: 9.5%;">
                <col style="width: 11.0%;">
            </colgroup>
            <thead class="boq-thead">
                <tr class="boq-header-row">
                    <th class="boq-th"><span class="th-main-title">مسلسل</span><span class="th-sub-title">No.</span></th>
                    <th class="boq-th"><span class="th-main-title">كود البند</span><span class="th-sub-title">(Code)</span></th>
                    <th class="boq-th"><span class="th-main-title">نوع البند</span><span class="th-sub-title">(Type)</span></th>
                    <th class="boq-th"><span class="th-main-title">اسم البند</span><span class="th-sub-title">(Item Name)</span></th>
                    <th class="boq-th"><span class="th-main-title">توصيف البند الهندسي</span><span class="th-sub-title">(Description)</span></th>
                    <th class="boq-th"><span class="th-main-title">وحدة القياس</span><span class="th-sub-title">(Unit)</span></th>
                    <th class="boq-th"><span class="th-main-title">كمية الدور</span><span class="th-sub-title">(1 Floor)</span></th>
                    <th class="boq-th"><span class="th-main-title">عدد الأدوار</span><span class="th-sub-title">(Floors)</span></th>
                    <th class="boq-th"><span class="th-main-title">إجمالي الكمية</span><span class="th-sub-title">(Total Qty)</span></th>
                    <th class="boq-th"><span class="th-main-title">فئة السعر</span><span class="th-sub-title">(ج.م)</span></th>
                    <th class="boq-th"><span class="th-main-title">السعر الإجمالي</span><span class="th-sub-title">(ج.م)</span></th>
                </tr>
            </thead>
            <tbody>
                {tbody_joined}
            </tbody>
        </table>
    </div>
    <div class="proj-subtotal-bar">
        <div>
            <span class="proj-subtotal-label">∑ مجموع تكلفة أعمال مشروع ({p_name_esc})</span>
            <span class="proj-subtotal-meta">│ إنشائي: {p_struct_sub:,.2f} ج.م │ تشطيبات ومباني: {p_finish_sub:,.2f} ج.م</span>
        </div>
        <span class="proj-subtotal-amount" dir="ltr">{p_grand_sub:,.2f} ج.م</span>
    </div>
</div>
<script>
(function() {{
    const rootEl = document.getElementById('mod16-project-boq-wrapper-{idx}');
    const scroller = document.getElementById('mod16-proj-scroller-{idx}');
    function updateIframeHeight() {{
        try {{
            if (!rootEl) return;
            const h = Math.ceil(rootEl.getBoundingClientRect().height) + 8;
            if (window.frameElement && h > 100) {{
                window.frameElement.style.height = h + 'px';
            }}
        }} catch (e) {{}}
    }}
    try {{
        const pWin = window.parent || window;
        pWin.__m16ProjScrollApis = pWin.__m16ProjScrollApis || {{}};
        pWin.__m16ProjScrollApis[{idx}] = {{
            scrollToTop: function() {{
                if (!scroller) return;
                try {{ scroller.scrollTo({{ top: 0, behavior: 'smooth' }}); }} catch (e) {{ scroller.scrollTop = 0; }}
                setTimeout(function() {{ scroller.scrollTop = 0; }}, 180);
            }},
            scrollToBottom: function() {{
                if (!scroller) return;
                const dest = scroller.scrollHeight;
                try {{ scroller.scrollTo({{ top: dest, behavior: 'smooth' }}); }} catch (e) {{ scroller.scrollTop = dest; }}
                setTimeout(function() {{ scroller.scrollTop = scroller.scrollHeight; }}, 180);
            }}
        }};
    }} catch (e) {{}}
    if (typeof ResizeObserver !== 'undefined' && rootEl) {{
        new ResizeObserver(updateIframeHeight).observe(rootEl);
    }}
    updateIframeHeight();
    setTimeout(updateIframeHeight, 120);
}})();
</script>
</body>
</html>"""

        st.markdown(
            f'<div id="mod16-proj-top-{idx}" style="height:0;margin:0;padding:0;line-height:0;overflow:hidden;"></div>',
            unsafe_allow_html=True,
        )
        _proj_iframe_h = min(590, max(230, 155 + n_rows_p * 48))
        with st.container(key=f"{prefix}m16_proj_boq_wrap_{idx}"):
            render_html_iframe(proj_html, height=_proj_iframe_h, scrolling=False)
        st.markdown(
            f'<div id="mod16-proj-bottom-{idx}" style="height:0;margin:0;padding:0;line-height:0;overflow:hidden;"></div>'
            '<div style="height:18px;"></div>',
            unsafe_allow_html=True,
        )

    # Single active-in-view floating royal-violet margin arrows controller (never overlaps across tables)
    n_projs = len(ordered_projects)
    _m16_multi_arrows_ver = f"{n_projs}_{sum(p['items_count'] for p in filtered_project_summaries)}"
    components.html(
        f"""
        <!-- mod16_multi_ver: {_m16_multi_arrows_ver} -->
        <script>
        (function() {{
          try {{
            const pWin = window.parent || window;
            const pDoc = pWin.document || document;
            if (typeof pWin.__m16BoqArrowsCleanup === 'function') {{
              try {{ pWin.__m16BoqArrowsCleanup(); }} catch (eC) {{}}
            }}
            const STYLE_ID = 'mod16-boq-margin-arrows-css-v1';
            if (!pDoc.getElementById(STYLE_ID)) {{
              const stEl = pDoc.createElement('style');
              stEl.id = STYLE_ID;
              stEl.textContent =
                '#mod16-boq-margin-arrows{{' +
                'position:fixed;top:0;transform:none;z-index:9989;' +
                'display:flex;flex-direction:column;align-items:center;gap:5px;' +
                'background:rgba(30,17,58,0.92);padding:4px 2px;border-radius:6px;' +
                'border:1px solid #a78bfa;box-shadow:0 4px 12px rgba(109,40,217,0.35);' +
                'backdrop-filter:blur(5px);direction:rtl;' +
                'opacity:0;visibility:hidden;pointer-events:none;' +
                'transition:opacity 0.15s ease,visibility 0.15s ease;}}' +
                '#mod16-boq-margin-arrows.mod16-arrows-visible{{' +
                'opacity:1;visibility:visible;pointer-events:auto;}}' +
                '#mod16-boq-margin-arrows button.mod16-boq-arrow-btn{{' +
                'width:18px;height:28px;min-width:18px;min-height:28px;padding:0;margin:0;' +
                'font-size:12px;font-weight:900;line-height:1;background:linear-gradient(135deg,#6d28d9 0%,#7c3aed 100%) !important;' +
                'color:#ffffff !important;border:2px solid #ddd6fe !important;border-radius:4px;cursor:pointer;' +
                'display:flex;align-items:center;justify-content:center;' +
                'box-shadow:0 4px 12px rgba(109,40,217,0.35) !important;' +
                'transition:transform 0.13s ease,background 0.13s ease,box-shadow 0.13s ease,border-color 0.13s ease;' +
                'user-select:none;outline:none;}}' +
                '#mod16-boq-margin-arrows button.mod16-boq-arrow-btn:hover{{' +
                'background:linear-gradient(135deg,#5b21b6 0%,#6d28d9 100%) !important;border-color:#fde047 !important;transform:scale(1.06);}}' +
                '#mod16-boq-margin-arrows button.mod16-boq-arrow-btn:active{{' +
                'background:linear-gradient(135deg,#5b21b6 0%,#6d28d9 100%) !important;border-color:#fde047 !important;transform:scale(0.94);}}';
              (pDoc.head || pDoc.documentElement).appendChild(stEl);
            }}
            const stale = pDoc.getElementById('mod16-boq-margin-arrows');
            if (stale) stale.remove();

            const bar = pDoc.createElement('div');
            bar.id = 'mod16-boq-margin-arrows';
            bar.setAttribute('dir', 'rtl');
            bar.innerHTML =
              '<button type="button" id="mod16-boq-up-btn" class="mod16-boq-arrow-btn" title="العودة إلى أعلى جدول المشروع" aria-label="العودة إلى أعلى جدول المشروع">⬆️</button>' +
              '<button type="button" id="mod16-boq-down-btn" class="mod16-boq-arrow-btn" title="الانتقال إلى نهاية جدول المشروع" aria-label="الانتقال إلى نهاية جدول المشروع">⬇️</button>';
            pDoc.body.appendChild(bar);

            const totalProjs = {n_projs};
            let activeIdx = -1;

            function getMainScroller() {{
              return (
                pDoc.querySelector('section[data-testid="stMain"]') ||
                pDoc.querySelector('[data-testid="stAppViewContainer"]') ||
                pDoc.scrollingElement || pDoc.documentElement
              );
            }}
            function getFloatingSidebarInnerLeft(vw) {{
              let minLeft = vw - 8;
              try {{
                ['ecp-floating-calc-fab', 'ecp-scroll-top-fab', 'ecp-scroll-bottom-fab', 'ecp-toggle-sidebar-fab', 'ecp-exit-project-fab'].forEach(function(fid) {{
                  const el = pDoc.getElementById(fid);
                  if (!el) return;
                  const r = el.getBoundingClientRect();
                  if (r && r.width > 0 && r.height > 0 && r.left > vw * 0.5 && r.left < minLeft) minLeft = r.left;
                }});
              }} catch (e) {{}}
              return minLeft;
            }}
            function hideBar() {{
              bar.classList.remove('mod16-arrows-visible');
              bar.style.opacity = '0'; bar.style.visibility = 'hidden'; bar.style.pointerEvents = 'none';
            }}
            function showBar() {{
              bar.classList.add('mod16-arrows-visible');
              bar.style.opacity = '1'; bar.style.visibility = 'visible'; bar.style.pointerEvents = 'auto';
            }}
            function updatePosition() {{
              try {{
                const vw = pWin.innerWidth || pDoc.documentElement.clientWidth || 1280;
                const vh = pWin.innerHeight || pDoc.documentElement.clientHeight || 800;
                const barW = bar.offsetWidth || 24;
                const barH = bar.offsetHeight || 70;
                let bestIdx = -1;
                let bestVisH = 0;
                let bestData = null;

                for (let k = 0; k < totalProjs; k++) {{
                  const topA = pDoc.getElementById('mod16-proj-top-' + k);
                  const botA = pDoc.getElementById('mod16-proj-bottom-' + k);
                  if (!topA || !botA || !pDoc.contains(topA) || !pDoc.contains(botA)) continue;
                  const wrapEl = pDoc.querySelector('div[class*="m16_proj_boq_wrap_' + k + '"]');
                  if (!wrapEl) continue;
                  const wrapRect = wrapEl.getBoundingClientRect();
                  if (!wrapRect || wrapRect.height < 40 || wrapRect.width < 120) continue;

                  const topR = topA.getBoundingClientRect();
                  const botR = botA.getBoundingClientRect();
                  if (botR.top <= 40 || topR.bottom >= vh - 40) continue;

                  const visTop = Math.max(topR.top, 56);
                  const visBot = Math.min(botR.top, vh - 16);
                  const visH = Math.max(0, visBot - visTop);
                  if (visH > bestVisH) {{
                    bestVisH = visH;
                    bestIdx = k;
                    bestData = {{ topR: topR, botR: botR, wrapEl: wrapEl, wrapRect: wrapRect, visTop: visTop, visBot: visBot }};
                  }}
                }}

                if (bestIdx < 0 || !bestData) {{ activeIdx = -1; hideBar(); return; }}
                activeIdx = bestIdx;

                const minTop = bestData.topR.top + 12;
                const maxTop = bestData.botR.top - barH - 12;
                if (maxTop < minTop - 4) {{ hideBar(); return; }}

                const idealTop = ((bestData.visTop + bestData.visBot) / 2) - (barH / 2);
                const clampedTop = Math.max(minTop, Math.min(maxTop, idealTop));

                const iframeEl = bestData.wrapEl.querySelector('iframe') || bestData.wrapEl;
                const tableRect = iframeEl.getBoundingClientRect();
                const expEl = bestData.wrapEl.closest('[data-testid="stExpander"]');
                const outerRect = expEl ? expEl.getBoundingClientRect() : null;
                const fabLeft = getFloatingSidebarInnerLeft(vw);
                const maxRightBoundary = Math.min(vw - 6, fabLeft - 8);
                let baseLeft = tableRect.right + 6;
                if (baseLeft + barW > maxRightBoundary) {{
                  baseLeft = Math.max(tableRect.right + 3, maxRightBoundary - barW);
                }}
                let leftPos = baseLeft - Math.round(barW * 0.5);
                if (outerRect && outerRect.right > tableRect.right + 4) {{
                  leftPos = Math.round(((tableRect.right + outerRect.right) / 2) - (barW / 2));
                }}
                leftPos = Math.max(tableRect.right + 3, Math.min(leftPos, maxRightBoundary - barW));
                if (leftPos + barW > vw - 2) leftPos = Math.max(4, vw - barW - 4);

                bar.style.top = Math.round(clampedTop) + 'px';
                bar.style.left = Math.round(leftPos) + 'px';
                bar.style.right = 'auto';
                showBar();
              }} catch (e) {{ hideBar(); }}
            }}
            function scrollActiveProject(dir) {{
              try {{
                if (activeIdx < 0) return;
                const apis = pWin.__m16ProjScrollApis || {{}};
                const api = apis[activeIdx];
                if (api) {{
                  if (dir === 'up' && typeof api.scrollToTop === 'function') api.scrollToTop();
                  if (dir === 'down' && typeof api.scrollToBottom === 'function') api.scrollToBottom();
                }}
                const anchor = pDoc.getElementById(
                  (dir === 'up' ? 'mod16-proj-top-' : 'mod16-proj-bottom-') + activeIdx
                );
                if (anchor && typeof anchor.scrollIntoView === 'function') {{
                  try {{
                    anchor.scrollIntoView({{ behavior: 'smooth', block: (dir === 'up') ? 'start' : 'end' }});
                  }} catch (eV) {{}}
                }}
              }} catch (e) {{}}
            }}
            const upBtn = bar.querySelector('#mod16-boq-up-btn');
            const downBtn = bar.querySelector('#mod16-boq-down-btn');
            if (upBtn) upBtn.addEventListener('click', function(ev) {{ ev.preventDefault(); ev.stopPropagation(); scrollActiveProject('up'); }});
            if (downBtn) downBtn.addEventListener('click', function(ev) {{ ev.preventDefault(); ev.stopPropagation(); scrollActiveProject('down'); }});

            let rafPending = false;
            const scheduleUpdate = function() {{
              if (rafPending) return;
              rafPending = true;
              (pWin.requestAnimationFrame || function(fn) {{ return setTimeout(fn, 16); }})(function() {{
                rafPending = false;
                updatePosition();
              }});
            }};
            const mainSc = getMainScroller();
            if (mainSc) mainSc.addEventListener('scroll', scheduleUpdate, {{ passive: true }});
            pWin.addEventListener('scroll', scheduleUpdate, {{ passive: true }});
            pWin.addEventListener('resize', scheduleUpdate, {{ passive: true }});
            const mo = new MutationObserver(scheduleUpdate);
            if (pDoc.body) mo.observe(pDoc.body, {{ childList: true, subtree: true, attributes: true, attributeFilter: ['open', 'style', 'class'] }});

            pWin.__m16BoqArrowsCleanup = function() {{
              try {{
                if (mainSc) mainSc.removeEventListener('scroll', scheduleUpdate);
                pWin.removeEventListener('scroll', scheduleUpdate);
                pWin.removeEventListener('resize', scheduleUpdate);
                mo.disconnect();
                const cur = pDoc.getElementById('mod16-boq-margin-arrows');
                if (cur) cur.remove();
              }} catch (e) {{}}
            }};
            updatePosition();
            setTimeout(updatePosition, 120);
            setTimeout(updatePosition, 350);
          }} catch (e) {{}}
        }})();
        </script>
        """,
        height=0,
    )

    return filtered_project_summaries


def _render_cross_project_comparison_matrix(
    ordered_projects: List[Dict[str, Any]],
    selected_cat_filter: str = "الكل (All Categories)",
    search_query: str = "",
) -> None:
    """
    Prompt #68: عرض «جدول مقارنة وتجميع البنود والتكاليف عبر المشاريع» أسفل جداول المشاريع
    مباشرةً، بحيث يظهر كل بند فريد كصف مع زوج أعمدة (الكمية، التكلفة) لكل مشروع مختار،
    وأعمدة الإجمالي المجمع عبر جميع المشاريع، وصف الإجمالي العام (Grand Total) في الأسفل.
    """
    if not ordered_projects:
        return

    matrix = _build_cross_project_comparison_matrix(
        ordered_projects=ordered_projects,
        selected_cat_filter=selected_cat_filter,
        search_query=search_query,
    )
    project_names: List[str] = matrix["project_names"]
    rows: List[Dict[str, Any]] = matrix["rows"]
    proj_totals: List[float] = matrix["project_total_costs"]
    grand_total: float = matrix["grand_total_cost"]

    if not project_names:
        return

    # Subtle alternating header gradients for each project column pair
    _proj_hdr_bgs = [
        "linear-gradient(180deg, #0369a1 0%, #075985 100%)",
        "linear-gradient(180deg, #4338ca 0%, #3730a3 100%)",
        "linear-gradient(180deg, #0f766e 0%, #115e59 100%)",
        "linear-gradient(180deg, #b45309 0%, #92400e 100%)",
        "linear-gradient(180deg, #7e22ce 0%, #6b21a8 100%)",
        "linear-gradient(180deg, #0e7490 0%, #155e75 100%)",
    ]

    colgroup_parts: List[str] = [
        '<col style="width:46px;">',
        '<col style="width:68px;">',
        '<col style="width:96px;">',
        '<col style="width:210px;">',
        '<col style="width:64px;">',
    ]
    dyn_th_parts: List[str] = []
    for p_idx, p_nm in enumerate(project_names):
        p_nm_esc = _html_mod.escape(p_nm)
        p_bg = _proj_hdr_bgs[p_idx % len(_proj_hdr_bgs)]
        colgroup_parts.append('<col style="width:86px;">')
        colgroup_parts.append('<col style="width:104px;">')
        dyn_th_parts.append(
            f'<th class="m16-mx-th m16-mx-p-qty m16-mx-grp-start" style="background:{p_bg};">{p_nm_esc} - الكمية</th>'
            f'<th class="m16-mx-th m16-mx-p-cost m16-mx-grp-end" style="background:{p_bg};">{p_nm_esc} - التكلفة</th>'
        )
    colgroup_parts.append('<col style="width:92px;">')
    colgroup_parts.append('<col style="width:112px;">')
    colgroup_html = "".join(colgroup_parts)
    dyn_th_html = "".join(dyn_th_parts)
    min_table_px = 46 + 68 + 96 + 210 + 64 + (len(project_names) * (86 + 104)) + 92 + 112

    total_cols = 5 + (2 * len(project_names)) + 2
    tbody_parts: List[str] = []
    if not rows:
        tbody_parts.append(
            f"""
            <tr class="m16-mx-even">
                <td class="m16-mx-td" colspan="{total_cols}" style="padding:20px; text-align:center; color:#94a3b8; font-weight:800; font-size:0.86rem;">
                    لا توجد بنود مطابقة لمعيار التصفية المحدد عبر المشاريع المختارة.
                </td>
            </tr>
            """
        )
    else:
        for idx_r, r in enumerate(rows):
            row_cls = "m16-mx-even" if idx_r % 2 == 0 else "m16-mx-odd"
            code_raw = str(r["code"] or "").strip().upper()
            code_esc = _html_mod.escape(code_raw or "—")
            type_esc = _html_mod.escape(str(r["type"] or ""))
            item_esc = _html_mod.escape(str(r["item"] or ""))
            unit_esc = _html_mod.escape(str(r["unit"] or ""))

            if code_raw.startswith("SM-"):
                code_cls, type_cls = "m16-mx-chip m16-mx-sm", "m16-mx-pill m16-mx-p-sm"
            elif code_raw.startswith("FA-"):
                code_cls, type_cls = "m16-mx-chip m16-mx-fa", "m16-mx-pill m16-mx-p-fa"
            elif code_raw.startswith("FM-"):
                code_cls, type_cls = "m16-mx-chip m16-mx-fm", "m16-mx-pill m16-mx-p-fm"
            else:
                code_cls, type_cls = "m16-mx-chip m16-mx-sa", "m16-mx-pill m16-mx-p-sa"

            p_cells: List[str] = []
            for pp in r["per_project"]:
                if pp["present"] and (abs(pp["qty"]) > 1e-9 or abs(pp["cost"]) > 1e-9):
                    q_disp = f"{pp['qty']:,.2f}"
                    c_disp = f"{pp['cost']:,.2f}"
                    q_cls = "m16-mx-num m16-mx-qty-active"
                    c_cls = "m16-mx-num m16-mx-cost-active"
                elif pp["present"]:
                    q_disp = "0.00"
                    c_disp = "0.00"
                    q_cls = "m16-mx-num m16-mx-muted"
                    c_cls = "m16-mx-num m16-mx-muted"
                else:
                    q_disp = "-"
                    c_disp = "0.00"
                    q_cls = "m16-mx-num m16-mx-muted"
                    c_cls = "m16-mx-num m16-mx-muted"
                p_cells.append(
                    f'<td class="m16-mx-td {q_cls} m16-mx-grp-start" dir="ltr">{q_disp}</td>'
                    f'<td class="m16-mx-td {c_cls} m16-mx-grp-end" dir="ltr">{c_disp}</td>'
                )

            p_cells_html = "".join(p_cells)
            tot_q_str = f"{r['total_qty']:,.2f}"
            tot_c_str = f"{r['total_cost']:,.2f}"

            tbody_parts.append(
                f"""
                <tr class="m16-mx-row {row_cls}">
                    <td class="m16-mx-td m16-mx-seq">{r['seq']}</td>
                    <td class="m16-mx-td m16-mx-code"><span class="{code_cls}" dir="ltr">{code_esc}</span></td>
                    <td class="m16-mx-td m16-mx-type"><span class="{type_cls}">{type_esc}</span></td>
                    <td class="m16-mx-td m16-mx-item" dir="ltr">{item_esc}</td>
                    <td class="m16-mx-td m16-mx-unit m16-mx-grp-end">{unit_esc}</td>
                    {p_cells_html}
                    <td class="m16-mx-td m16-mx-num m16-mx-tot-qty m16-mx-grp-start" dir="ltr">{tot_q_str}</td>
                    <td class="m16-mx-td m16-mx-num m16-mx-tot-cost" dir="ltr">{tot_c_str}</td>
                </tr>
                """
            )

    tfoot_proj_parts: List[str] = []
    for pt in proj_totals:
        tfoot_proj_parts.append(
            '<td class="m16-mx-tf-td m16-mx-tf-dash m16-mx-grp-start">—</td>'
            f'<td class="m16-mx-tf-td m16-mx-tf-proj-cost m16-mx-grp-end" dir="ltr">{pt:,.2f}</td>'
        )
    tfoot_proj_html = "".join(tfoot_proj_parts)

    tbody_html = "".join(tbody_parts)
    matrix_html = f"""
    <style>
    .m16-mx-card {{
        box-sizing: border-box;
        width: 100%;
        max-width: 100%;
        margin: 14px 0 18px 0;
        border: 2px solid #38bdf8;
        border-radius: 12px;
        overflow: hidden;
        background: #0c1929;
        box-shadow: 0 8px 26px rgba(15, 23, 42, 0.55);
        direction: rtl;
        font-family: 'Segoe UI', Tahoma, Geneva, Verdana, sans-serif;
    }}
    .m16-mx-banner {{
        background: linear-gradient(90deg, #0f172a 0%, #1e3a5f 60%, #0f4c5c 100%);
        border-bottom: 2px solid #38bdf8;
        padding: 11px 16px;
        display: flex;
        justify-content: space-between;
        align-items: center;
        flex-wrap: wrap;
        gap: 8px;
    }}
    .m16-mx-title {{
        font-size: 1.00rem;
        font-weight: 900;
        color: #ffffff;
    }}
    .m16-mx-meta {{
        display: flex;
        align-items: center;
        gap: 8px;
        flex-wrap: wrap;
        font-size: 0.78rem;
        font-weight: 800;
    }}
    .m16-mx-badge {{
        background: rgba(15, 23, 42, 0.78);
        border: 1px solid #38bdf8;
        color: #bae6fd;
        border-radius: 999px;
        padding: 2px 10px;
    }}
    .m16-mx-scroll {{
        width: 100%;
        max-width: 100%;
        max-height: 520px;
        overflow-x: auto;
        overflow-y: auto;
        direction: rtl;
        background: #0c1929;
    }}
    .m16-mx-scroll::-webkit-scrollbar {{
        width: 11px;
        height: 11px;
    }}
    .m16-mx-scroll::-webkit-scrollbar-track {{
        background: rgba(124, 58, 237, 0.14);
    }}
    .m16-mx-scroll::-webkit-scrollbar-thumb {{
        background: #7c3aed;
        border-radius: 6px;
        border: 2px solid #ede9fe;
    }}
    .m16-mx-scroll::-webkit-scrollbar-thumb:hover {{
        background: #6d28d9;
    }}
    table.m16-mx-table {{
        width: max(100%, {min_table_px}px);
        table-layout: fixed;
        border-collapse: collapse;
        direction: rtl;
        background: #0c1929;
    }}
    table.m16-mx-table thead tr {{
        height: auto !important;
        min-height: 48px !important;
    }}
    th.m16-mx-th {{
        position: sticky;
        top: 0;
        z-index: 20;
        padding: 8px 5px !important;
        height: auto !important;
        min-height: 48px !important;
        text-align: center !important;
        vertical-align: middle !important;
        color: #ffffff;
        font-size: 0.73rem;
        font-weight: 900;
        line-height: 1.35 !important;
        background: linear-gradient(180deg, #0f766e 0%, #115e59 100%);
        border-bottom: 2px solid #2dd4bf;
        border-left: 1px solid rgba(255, 255, 255, 0.22);
        white-space: normal !important;
        word-wrap: break-word !important;
        overflow-wrap: break-word !important;
        word-break: break-word !important;
        overflow: visible;
    }}
    th.m16-mx-th:last-child {{
        border-left: none;
    }}
    th.m16-mx-th-tot-qty {{
        background: linear-gradient(180deg, #b45309 0%, #92400e 100%) !important;
        color: #fef08a !important;
    }}
    th.m16-mx-th-tot-cost {{
        background: linear-gradient(180deg, #047857 0%, #065f46 100%) !important;
        color: #fef08a !important;
    }}
    tr.m16-mx-even {{ background-color: #102033; }}
    tr.m16-mx-odd {{ background-color: #162a42; }}
    tr.m16-mx-row:hover {{ background-color: #1e3a5f; }}
    td.m16-mx-td {{
        padding: 5px 6px;
        vertical-align: middle;
        border-bottom: 1px solid rgba(148, 163, 184, 0.20);
        border-left: 1px solid rgba(148, 163, 184, 0.16);
        font-size: 0.75rem;
        color: #f1f5f9;
        white-space: nowrap;
        overflow: hidden;
    }}
    td.m16-mx-td:last-child {{ border-left: none; }}
    td.m16-mx-seq {{ text-align: center; font-weight: 900; color: #e2e8f0; }}
    td.m16-mx-code {{ text-align: center; }}
    td.m16-mx-type {{ text-align: center; white-space: normal; line-height: 1.25; }}
    td.m16-mx-item {{
        text-align: left;
        direction: ltr;
        font-weight: 800;
        color: #f8fafc;
        white-space: normal;
        word-wrap: break-word;
        overflow-wrap: break-word;
        line-height: 1.35;
    }}
    td.m16-mx-unit {{ text-align: center; font-weight: 700; color: #cbd5e1; }}
    td.m16-mx-num {{
        text-align: center;
        font-family: Consolas, monospace;
        font-size: 0.76rem;
        white-space: nowrap;
    }}
    td.m16-mx-qty-active {{ font-weight: 800; color: #bae6fd; }}
    td.m16-mx-cost-active {{ font-weight: 800; color: #a7f3d0; }}
    td.m16-mx-muted {{ color: #64748b; font-weight: 600; }}
    td.m16-mx-tot-qty {{
        font-weight: 900;
        color: #fde047;
        background: rgba(180, 83, 9, 0.16);
    }}
    td.m16-mx-tot-cost {{
        font-weight: 900;
        color: #34d399;
        background: rgba(5, 150, 105, 0.18);
        font-size: 0.82rem;
    }}
    .m16-mx-chip {{
        display: inline-block;
        padding: 2px 7px;
        border-radius: 5px;
        background: rgba(15, 23, 42, 0.88);
        font-size: 0.70rem;
        font-weight: 900;
        font-family: Consolas, monospace;
    }}
    .m16-mx-sa {{ border: 1px solid rgba(45, 212, 191, 0.70); color: #99f6e4; }}
    .m16-mx-sm {{ border: 1px solid rgba(56, 189, 248, 0.75); color: #bae6fd; }}
    .m16-mx-fa {{ border: 1px solid rgba(251, 146, 60, 0.75); color: #fed7aa; }}
    .m16-mx-fm {{ border: 1px solid rgba(192, 132, 252, 0.75); color: #e9d5ff; }}
    .m16-mx-pill {{
        display: inline-block;
        padding: 2px 7px;
        border-radius: 999px;
        font-size: 0.66rem;
        font-weight: 800;
    }}
    .m16-mx-p-sa {{ background: rgba(13, 148, 136, 0.24); border: 1px solid rgba(45, 212, 191, 0.55); color: #99f6e4; }}
    .m16-mx-p-sm {{ background: rgba(2, 132, 199, 0.24); border: 1px solid rgba(56, 189, 248, 0.60); color: #bae6fd; }}
    .m16-mx-p-fa {{ background: rgba(234, 88, 12, 0.24); border: 1px solid rgba(251, 146, 60, 0.60); color: #fed7aa; }}
    .m16-mx-p-fm {{ background: rgba(147, 51, 234, 0.24); border: 1px solid rgba(192, 132, 252, 0.60); color: #e9d5ff; }}
    tfoot tr.m16-mx-tfoot-row {{
        background: linear-gradient(90deg, #065f46 0%, #047857 50%, #059669 100%);
        border-top: 3px solid #f59e0b;
    }}
    td.m16-mx-tf-td {{
        padding: 11px 8px;
        text-align: center;
        vertical-align: middle;
        border-left: 1px solid rgba(255, 255, 255, 0.20);
        font-weight: 900;
        color: #ffffff;
        white-space: nowrap;
    }}
    td.m16-mx-tf-td:last-child {{ border-left: none; }}
    td.m16-mx-tf-label {{
        text-align: right;
        padding-right: 14px;
        font-size: 0.90rem;
        color: #ffffff;
    }}
    td.m16-mx-tf-dash {{
        color: #a7f3d0;
        font-size: 0.80rem;
    }}
    td.m16-mx-tf-proj-cost {{
        font-family: Consolas, monospace;
        font-size: 0.86rem;
        color: #fde047;
    }}
    td.m16-mx-tf-grand {{
        font-family: Consolas, monospace;
        font-size: 0.96rem;
        color: #fde047;
        background: rgba(6, 78, 59, 0.72);
    }}
    /* Prompt #70: Full-height vertical group divider lines between project pairs & totals (RTL) */
    th.m16-mx-grp-start {{ border-right: 2.5px solid #cbd5e1 !important; }}
    th.m16-mx-grp-end {{ border-left: 2.5px solid #cbd5e1 !important; }}
    td.m16-mx-grp-start {{ border-right: 2.5px solid #94a3b8 !important; }}
    td.m16-mx-grp-end {{ border-left: 2.5px solid #94a3b8 !important; }}
    tfoot td.m16-mx-grp-start {{ border-right: 2.5px solid #e2e8f0 !important; }}
    tfoot td.m16-mx-grp-end {{ border-left: 2.5px solid #e2e8f0 !important; }}
    </style>
    <div class="m16-mx-card" dir="rtl">
        <div class="m16-mx-banner">
            <div class="m16-mx-title">
                🧮 جدول مقارنة وتجميع البنود والتكاليف عبر المشاريع (Cross-Project Item Comparison &amp; Consolidation Matrix)
            </div>
            <div class="m16-mx-meta">
                <span class="m16-mx-badge">عدد المشاريع: {len(project_names)}</span>
                <span class="m16-mx-badge">عدد البنود الفريدة: {len(rows)}</span>
            </div>
        </div>
        <div class="m16-mx-scroll">
            <table class="m16-mx-table">
                <colgroup>{colgroup_html}</colgroup>
                <thead>
                    <tr>
                        <th class="m16-mx-th">مسلسل</th>
                        <th class="m16-mx-th">كود البند</th>
                        <th class="m16-mx-th">نوع البند</th>
                        <th class="m16-mx-th">اسم البند</th>
                        <th class="m16-mx-th m16-mx-grp-end">وحدة القياس</th>
                        {dyn_th_html}
                        <th class="m16-mx-th m16-mx-th-tot-qty m16-mx-grp-start">إجمالي الكمية (جميع المشاريع)</th>
                        <th class="m16-mx-th m16-mx-th-tot-cost">إجمالي التكلفة (جميع المشاريع)</th>
                    </tr>
                </thead>
                <tbody>
                    {tbody_html}
                </tbody>
                <tfoot>
                    <tr class="m16-mx-tfoot-row">
                        <td class="m16-mx-tf-td m16-mx-tf-label m16-mx-grp-end" colspan="5">🏆 الإجمالي العام (Grand Total)</td>
                        {tfoot_proj_html}
                        <td class="m16-mx-tf-td m16-mx-tf-dash m16-mx-grp-start">—</td>
                        <td class="m16-mx-tf-td m16-mx-tf-grand" dir="ltr">{grand_total:,.2f} ج.م</td>
                    </tr>
                </tfoot>
            </table>
        </div>
    </div>
    """
    st.markdown(_compact_html(matrix_html), unsafe_allow_html=True)


def _render_consolidated_projects_summary_table(
    project_summaries: List[Dict[str, Any]],
) -> None:
    """
    عرض «البيان المجمع لإجماليات المشاريع المختارة» في نهاية القسم أسفل آخر جدول مشروع،
    متبوعاً بشريط الإجمالي الكلي الزمردي والذهبي البارز (الإجمالي الكلي لجميع المشاريع المختارة).
    """
    if not project_summaries:
        return

    tot_struct = round(sum(float(p["structural_subtotal"]) for p in project_summaries), 2)
    tot_finish = round(sum(float(p["finishing_subtotal"]) for p in project_summaries), 2)
    all_projects_grand_total = round(sum(float(p["project_grand_total"]) for p in project_summaries), 2)
    tot_items_all = sum(int(p["items_count"]) for p in project_summaries)

    rows_parts: List[str] = []
    for idx_s, p in enumerate(project_summaries):
        row_bg = "#102033" if idx_s % 2 == 0 else "#162a42"
        p_nm_esc = _html_mod.escape(str(p["name"]))
        st_v = float(p["structural_subtotal"])
        fn_v = float(p["finishing_subtotal"])
        gr_v = float(p["project_grand_total"])
        p_fl_row = max(1, int(p.get("num_floors", 1) or 1))
        rows_parts.append(
            f"""
            <tr style="background:{row_bg}; border-bottom:1px solid rgba(148,163,184,0.22);">
                <td style="padding:10px 8px; text-align:center; font-weight:900; color:#e2e8f0; border-left:1px solid rgba(148,163,184,0.18);">{p['index']}</td>
                <td dir="auto" style="padding:10px 12px; text-align:right; font-weight:800; color:#f8fafc; font-size:0.90rem; border-left:1px solid rgba(148,163,184,0.18);">{p_nm_esc} <span style="color:#94a3b8; font-size:0.76rem; font-weight:700;">({p['items_count']} بند)</span></td>
                <td style="padding:10px 8px; text-align:center; font-weight:900; color:#fde68a; font-size:0.88rem; border-left:1px solid rgba(148,163,184,0.18);">{p_fl_row} دور</td>
                <td dir="ltr" style="padding:10px 10px; text-align:center; font-weight:800; color:#7dd3fc; font-family:Consolas,monospace; font-size:0.90rem; border-left:1px solid rgba(148,163,184,0.18);">{st_v:,.2f}</td>
                <td dir="ltr" style="padding:10px 10px; text-align:center; font-weight:800; color:#fdba74; font-family:Consolas,monospace; font-size:0.90rem; border-left:1px solid rgba(148,163,184,0.18);">{fn_v:,.2f}</td>
                <td dir="ltr" style="padding:10px 12px; text-align:center; font-weight:900; color:#34d399; font-family:Consolas,monospace; font-size:0.94rem;">{gr_v:,.2f}</td>
            </tr>
            """
        )

    tbody_sum = "".join(rows_parts)
    summary_html = f"""
    <div dir="rtl" style="
        box-sizing: border-box;
        width: 100%;
        max-width: 100%;
        margin: 8px 0 16px 0;
        border: 2px solid #f59e0b;
        border-radius: 12px;
        overflow: hidden;
        background: #0c1929;
        box-shadow: 0 8px 26px rgba(15, 23, 42, 0.55);
    ">
        <div style="
            background: linear-gradient(90deg, #0f172a 0%, #1e3a5f 70%, #0f172a 100%);
            border-bottom: 2px solid #f59e0b;
            padding: 11px 16px;
            display: flex;
            justify-content: space-between;
            align-items: center;
            flex-wrap: wrap;
            gap: 8px;
        ">
            <div style="font-size: 1.00rem; font-weight: 900; color: #fde047;">
                📊 البيان المجمع لإجماليات المشاريع المختارة
            </div>
            <div style="font-size: 0.80rem; font-weight: 800; color: #e2e8f0;">
                عدد المشاريع: <b style="color:#fde047;">{len(project_summaries)}</b> │ إجمالي البنود: <b style="color:#6ee7b7;">{tot_items_all}</b>
            </div>
        </div>
        <table style="width:100%; border-collapse:collapse; direction:rtl; font-family:'Segoe UI',Tahoma,sans-serif;">
            <thead>
                <tr style="background:linear-gradient(180deg, #0f766e 0%, #115e59 100%); border-bottom:2px solid #2dd4bf;">
                    <th style="width:6%; padding:10px 6px; text-align:center; color:#ffffff; font-size:0.82rem; font-weight:900; border-left:1px solid rgba(255,255,255,0.22);">م</th>
                    <th style="width:29%; padding:10px 12px; text-align:right; color:#ffffff; font-size:0.82rem; font-weight:900; border-left:1px solid rgba(255,255,255,0.22);">اسم المشروع</th>
                    <th style="width:11%; padding:10px 6px; text-align:center; color:#fde68a; font-size:0.82rem; font-weight:900; border-left:1px solid rgba(255,255,255,0.22);">عدد الأدوار</th>
                    <th style="width:18%; padding:10px 8px; text-align:center; color:#ffffff; font-size:0.82rem; font-weight:900; border-left:1px solid rgba(255,255,255,0.22);">إجمالي الأعمال الإنشائية (ج.م)</th>
                    <th style="width:18%; padding:10px 8px; text-align:center; color:#ffffff; font-size:0.82rem; font-weight:900; border-left:1px solid rgba(255,255,255,0.22);">إجمالي أعمال التشطيبات والمباني (ج.م)</th>
                    <th style="width:18%; padding:10px 8px; text-align:center; color:#ffffff; font-size:0.82rem; font-weight:900;">إجمالي تكلفة المشروع (ج.م)</th>
                </tr>
            </thead>
            <tbody>
                {tbody_sum}
            </tbody>
        </table>
        <div style="
            box-sizing: border-box;
            width: 100%;
            background: linear-gradient(90deg, #065f46 0%, #047857 50%, #059669 100%);
            border-top: 3px solid #f59e0b;
            border-bottom: 3px solid #f59e0b;
            padding: 13px 18px;
            display: flex;
            justify-content: space-between;
            align-items: center;
            flex-wrap: wrap;
            gap: 10px;
            direction: rtl;
            box-shadow: 0 4px 14px rgba(5, 150, 105, 0.28);
        ">
            <div>
                <span style="font-size:16.5px; font-weight:900; color:#ffffff; text-shadow:0 1px 2px rgba(0,0,0,0.35);">
                    🏆 الإجمالي الكلي لجميع المشاريع المختارة
                </span>
                <span style="font-size:12.5px; font-weight:800; color:#ecfdf5; margin-right:10px;">
                    (إنشائي: {tot_struct:,.2f} ج.م │ تشطيبات ومباني: {tot_finish:,.2f} ج.م)
                </span>
            </div>
            <span dir="ltr" style="font-size:18px; font-weight:900; color:#fde047; font-family:Consolas,monospace; text-shadow:0 1px 2px rgba(0,0,0,0.35); white-space:nowrap;">
                {all_projects_grand_total:,.2f} ج.م
            </span>
        </div>
    </div>
    """
    st.markdown(_compact_html(summary_html), unsafe_allow_html=True)


def render_integrated_boq_module(show_master_db: bool = False, is_project_mode: bool = False) -> None:
    """
    نقطة الدخول الرئيسية لعرض المقايسة الهندسية الموحدة لعدة مشروعات
    (Integrated Survey & Cost Estimate) سواء كشاشة مستقلة على مستوى التطبيق
    (`is_project_mode=False`) أو داخل مشروع محفوظ مفعّل به Module 16 (`is_project_mode=True`).
    """
    active_proj = S.get_active_project_name() or "Master Project"
    raw_prefix = S.get_safe_profile_filename_prefix(active_proj)
    prefix = f"{raw_prefix}p_" if is_project_mode else "central_m16_"
    scope_marker = f"proj::{active_proj}" if is_project_mode else "central_shortcut"

    # ═══════════════════════════════════════════════════════════════════════════
    #  0. قاعدة البيانات المركزية الموحدة للبنود وفئات الأسعار (VERY FIRST SECTION)
    #     Unified Central "Items & Unit Rate Database" — Single Source of Truth
    #     Shared live across Module 1, Module 15, and Module 16
    # ═══════════════════════════════════════════════════════════════════════════
    try:
        from utils.template_manager import (
            is_master_boq_hard_error_locked as _is_m16_master_boq_hard_locked,
            load_master_templates as _load_m16_master_templates,
            render_master_template_manager_ui as _render_m16_master_tpl_ui,
            render_locked_sections_gate as _render_m16_locked_sections_gate,
        )
        if _is_m16_master_boq_hard_locked():
            if not show_master_db:
                from modules.central_tools import redirect_to_master_db_screen
                redirect_to_master_db_screen()
                return
            _render_m16_master_tpl_ui(
                module_key="mod16",
                default_category_hint="إنشاءات وتشطيبات",
            )
            st.divider()
            _render_m16_locked_sections_gate(
                "mod16",
                [
                    "⚙️ أ. مدخلات وإعدادات الدمج للمقايسة الشاملة (Integration Inputs & Multi-Project Scoping)",
                    "📊 ب. المخرجات والتقارير للمقايسة التجميعية الشاملة (Integrated BOQ Outputs & Excel Export)",
                ],
            )
            return

        _load_m16_master_templates()
        if show_master_db:
            _render_m16_master_tpl_ui(
                module_key="mod16",
                default_category_hint="إنشاءات وتشطيبات",
            )
            st.divider()
    except Exception as _m16_master_err:
        st.warning(f"⚠️ تعذر تحميل قاعدة بيانات البنود وفئات الأسعار المركزية: {_m16_master_err}")

    # 1. Hydrate registries from session_state & profiles.json (strictly filtered by Module 1 / Module 15)
    mod1_reg, mod15_reg = hydrate_all_projects_boq_registries()

    all_saved_projects = S.get_all_projects()
    mod1_names = get_projects_with_module1(all_saved_projects)
    mod15_names = get_projects_with_module15(all_saved_projects)

    max_m1_count = max(1, len(mod1_names))
    max_m15_count = max(1, len(mod15_names))

    mod1_options = [UNSELECTED_PLACEHOLDER] + mod1_names
    mod15_options = [UNSELECTED_PLACEHOLDER] + mod15_names

    # State keys scoped to active project vs central shortcut so they never collide
    k_master_name = f"{prefix}multi_boq_custom_title"
    k_c1 = f"{prefix}mod16_m1_project_count"
    k_c15 = f"{prefix}mod16_m15_project_count"
    k_overrides = f"{prefix}m16_unit_rate_overrides"
    k_overrides_ver = f"{prefix}m16_overrides_ver"
    k_result = f"{prefix}m16_generated_result"
    k_exp_open = f"{prefix}m16_outputs_is_open"
    k_exp_ver = f"{prefix}m16_outputs_exp_ver"
    k_gen_feedback = f"{prefix}m16_gen_feedback"
    k_last_proj_marker = f"{prefix}_m16_last_scope_marker"

    if k_exp_ver not in st.session_state:
        st.session_state[k_exp_ver] = 0
    if k_overrides_ver not in st.session_state:
        st.session_state[k_overrides_ver] = 0

    def _clean_saved_proj_list(raw_list: Any, valid_pool: List[str]) -> List[str]:
        out_l: List[str] = []
        if isinstance(raw_list, (list, tuple)):
            for x in raw_list:
                xs = str(x or "").strip()
                if _is_valid_proj_selection(xs) and xs in valid_pool and xs not in out_l:
                    out_l.append(xs)
        elif isinstance(raw_list, str) and _is_valid_proj_selection(raw_list) and raw_list in valid_pool:
            out_l.append(raw_list)
        return out_l

    def _clean_overrides_dict(raw_ov: Any) -> Dict[str, float]:
        out_ov: Dict[str, float] = {}
        if isinstance(raw_ov, dict):
            try:
                from utils.template_manager import remap_legacy_sa_project_rates as _remap_m16_ov
                src_ov, _ = _remap_m16_ov(raw_ov)
            except Exception:
                src_ov = raw_ov
            for ok, ov in src_ov.items():
                oku = str(ok or "").strip().upper()
                if not oku:
                    continue
                try:
                    ovf = round(float(ov), 2)
                    if ovf >= 0.0:
                        out_ov[oku] = ovf
                except Exception:
                    pass
        return out_ov

    # Detect fresh entry or project switch
    entering_m16 = (
        st.session_state.get(k_last_proj_marker) != scope_marker
        or k_c1 not in st.session_state
        or k_c15 not in st.session_state
    )
    if entering_m16:
        st.session_state[k_last_proj_marker] = scope_marker

        if is_project_mode:
            saved_title = str(S.cfg_val("m16_master_project_name", "") or "").strip()
            st.session_state[k_master_name] = saved_title
            st.session_state[k_overrides] = _clean_overrides_dict(S.cfg_val("m16_unit_rate_overrides", {}))

            has_saved_m16 = any(
                S.cfg_val(k, None) is not None
                for k in ("m16_m1_selected_projects", "m16_m15_selected_projects", "m16_m1_project_count", "m16_m15_project_count")
            )
            saved_m1_list = _clean_saved_proj_list(
                S.cfg_val("m16_m1_selected_projects", None)
                or S.cfg_val("m16_calc_mod1_proj", None)
                or S.cfg_val("m16_sel_mod1_proj", None),
                mod1_names,
            )
            saved_m15_list = _clean_saved_proj_list(
                S.cfg_val("m16_m15_selected_projects", None)
                or S.cfg_val("m16_calc_mod15_proj", None)
                or S.cfg_val("m16_sel_mod15_proj", None),
                mod15_names,
            )

            # Smart defaults ONLY on brand-new project that has never saved selections
            if not has_saved_m16 and not saved_m1_list and not saved_m15_list:
                if active_proj in mod1_names:
                    saved_m1_list = [active_proj]
                if active_proj in mod15_names:
                    saved_m15_list = [active_proj]

            saved_c1 = S.cfg_val("m16_m1_project_count", None)
            saved_c15 = S.cfg_val("m16_m15_project_count", None)
            init_c1 = int(saved_c1) if isinstance(saved_c1, (int, float)) else max(1 if mod1_names else 0, len(saved_m1_list))
            init_c15 = int(saved_c15) if isinstance(saved_c15, (int, float)) else max(1 if mod15_names else 0, len(saved_m15_list))
        else:
            st.session_state[k_master_name] = ""
            st.session_state[k_overrides] = {}
            saved_m1_list = [active_proj] if active_proj in mod1_names else ([mod1_names[0]] if mod1_names else [])
            saved_m15_list = []
            if saved_m1_list:
                matched_init, _ = find_auto_matched_mod15_project(saved_m1_list[0], mod15_names)
                if _is_valid_proj_selection(matched_init) and matched_init in mod15_names:
                    saved_m15_list = [matched_init]
                elif active_proj in mod15_names:
                    saved_m15_list = [active_proj]
            elif active_proj in mod15_names:
                saved_m15_list = [active_proj]
            init_c1 = max(1 if mod1_names else 0, len(saved_m1_list))
            init_c15 = max(1 if mod15_names else 0, len(saved_m15_list))

        init_c1 = max(0, min(max_m1_count, init_c1))
        init_c15 = max(0, min(max_m15_count, init_c15))

        st.session_state[k_c1] = init_c1
        st.session_state[k_c15] = init_c15

        for idx_i in range(max(20, max_m1_count)):
            val_i = saved_m1_list[idx_i] if idx_i < len(saved_m1_list) else UNSELECTED_PLACEHOLDER
            st.session_state[f"{prefix}mod16_m1_proj_select_{idx_i}"] = val_i if val_i in mod1_options else UNSELECTED_PLACEHOLDER
        for idx_j in range(max(20, max_m15_count)):
            val_j = saved_m15_list[idx_j] if idx_j < len(saved_m15_list) else UNSELECTED_PLACEHOLDER
            st.session_state[f"{prefix}mod16_m15_proj_select_{idx_j}"] = val_j if val_j in mod15_options else UNSELECTED_PLACEHOLDER

        st.session_state[k_exp_open] = bool(saved_m1_list or saved_m15_list)
        st.session_state[k_exp_ver] = int(st.session_state.get(k_exp_ver, 0)) + 1
        k_computed_sig = f"{prefix}m16_computed_selection_sig"
        if is_project_mode and bool(S.cfg_val("m16_has_calculated", False)) and (saved_m1_list or saved_m15_list):
            st.session_state[k_computed_sig] = (tuple(saved_m1_list), tuple(saved_m15_list))
        else:
            st.session_state[k_computed_sig] = None
    else:
        k_computed_sig = f"{prefix}m16_computed_selection_sig"
        st.session_state.setdefault(k_computed_sig, None)
        st.session_state.setdefault(k_master_name, "")
        st.session_state.setdefault(k_overrides, {})
        if k_exp_open not in st.session_state:
            st.session_state[k_exp_open] = True
        # Always clamp counts if eligible project counts changed
        st.session_state[k_c1] = max(
            0, min(max_m1_count, int(st.session_state.get(k_c1, 1) or 0))
        )
        st.session_state[k_c15] = max(
            0, min(max_m15_count, int(st.session_state.get(k_c15, 1) or 0))
        )

    def _on_master_name_change() -> None:
        if is_project_mode:
            S.cfg_set("m16_master_project_name", str(st.session_state.get(k_master_name, "") or "").strip())
            S.save_settings()

    def _collect_current_selections() -> Tuple[List[str], List[str], List[str], List[str]]:
        c1 = max(0, min(max_m1_count, int(st.session_state.get(k_c1, 1) or 0)))
        c15 = max(0, min(max_m15_count, int(st.session_state.get(k_c15, 1) or 0)))

        raw_m1: List[str] = []
        for idx_i in range(c1):
            v = str(st.session_state.get(f"{prefix}mod16_m1_proj_select_{idx_i}", UNSELECTED_PLACEHOLDER) or "").strip()
            if _is_valid_proj_selection(v) and v in mod1_names:
                raw_m1.append(v)

        raw_m15: List[str] = []
        for idx_j in range(c15):
            v = str(st.session_state.get(f"{prefix}mod16_m15_proj_select_{idx_j}", UNSELECTED_PLACEHOLDER) or "").strip()
            if _is_valid_proj_selection(v) and v in mod15_names:
                raw_m15.append(v)

        dedup_m1: List[str] = []
        dup_m1: List[str] = []
        for p in raw_m1:
            if p in dedup_m1:
                if p not in dup_m1:
                    dup_m1.append(p)
            else:
                dedup_m1.append(p)

        dedup_m15: List[str] = []
        dup_m15: List[str] = []
        for p in raw_m15:
            if p in dedup_m15:
                if p not in dup_m15:
                    dup_m15.append(p)
            else:
                dedup_m15.append(p)

        return dedup_m1, dedup_m15, dup_m1, dup_m15

    def _on_generate_btn_click() -> None:
        sel_m1_list, sel_m15_list, _, _ = _collect_current_selections()
        cur_master = str(st.session_state.get(k_master_name, "") or "").strip()
        cur_ov = _clean_overrides_dict(st.session_state.get(k_overrides, {}))
        if not sel_m1_list and not sel_m15_list:
            st.session_state[k_gen_feedback] = ("warn_no_proj", None)
        else:
            effective_title = cur_master if cur_master else DEFAULT_EMPTY_BOQ_BANNER_TITLE
            merged_res = merge_integrated_boq(
                master_project_name=effective_title,
                mod1_project_name=sel_m1_list,
                mod15_project_name=sel_m15_list,
                mod1_reg=mod1_reg,
                mod15_reg=mod15_reg,
                unit_rate_overrides=cur_ov,
            )
            st.session_state[k_result] = merged_res
            st.session_state[k_computed_sig] = (tuple(sel_m1_list), tuple(sel_m15_list))
            st.session_state[k_exp_open] = True
            st.session_state[k_exp_ver] = int(st.session_state.get(k_exp_ver, 0)) + 1
            if is_project_mode:
                S.cfg_set("m16_has_calculated", True)
                S.cfg_set("m16_m1_project_count", int(st.session_state.get(k_c1, 1) or 0))
                S.cfg_set("m16_m15_project_count", int(st.session_state.get(k_c15, 1) or 0))
                S.cfg_set("m16_m1_selected_projects", sel_m1_list)
                S.cfg_set("m16_m15_selected_projects", sel_m15_list)
                S.cfg_set("m16_calc_mod1_proj", sel_m1_list[0] if sel_m1_list else NONE_OPTION)
                S.cfg_set("m16_calc_mod15_proj", sel_m15_list[0] if sel_m15_list else NONE_OPTION)
                S.cfg_set("m16_calc_master_name", cur_master)
                S.cfg_set("m16_calc_generated_at", merged_res["generated_at"])
                S.cfg_set("m16_master_project_name", cur_master)
                S.cfg_set("m16_unit_rate_overrides", cur_ov)
                S.save_settings()
            st.session_state[k_gen_feedback] = ("ok", merged_res)

    # Custom scoped styling for Module 16 two-state Red/Green action button (Prompt #64) & Excel button
    st.markdown(
        _compact_html("""
        <style>
        div[class*="m16_btn_generate_red"],
        div[class*="m16_btn_generate_green"] {
            margin-top: 14px !important;
        }
        div[class*="m16_btn_generate_red"] button {
            min-height: 50px !important;
            background: #DC3545 !important;
            border: 2px solid #f87171 !important;
            border-radius: 10px !important;
            box-shadow: 0 6px 20px rgba(220, 53, 69, 0.42) !important;
            transition: all 0.2s ease-in-out !important;
            direction: rtl !important;
        }
        div[class*="m16_btn_generate_red"] button:hover {
            background: #BB2D3B !important;
            border-color: #fecaca !important;
            box-shadow: 0 8px 26px rgba(220, 53, 69, 0.62) !important;
            transform: translateY(-1.5px) !important;
        }
        div[class*="m16_btn_generate_red"] button p,
        div[class*="m16_btn_generate_red"] button span {
            font-size: 17px !important;
            font-weight: 700 !important;
            color: #ffffff !important;
            letter-spacing: 0.3px !important;
        }
        div[class*="m16_btn_generate_green"] button {
            min-height: 50px !important;
            background: #198754 !important;
            border: 2px solid #4ade80 !important;
            border-radius: 10px !important;
            box-shadow: 0 6px 20px rgba(25, 135, 84, 0.40) !important;
            transition: all 0.2s ease-in-out !important;
            direction: rtl !important;
        }
        div[class*="m16_btn_generate_green"] button:hover {
            background: #157347 !important;
            border-color: #86efac !important;
            box-shadow: 0 8px 26px rgba(25, 135, 84, 0.58) !important;
            transform: translateY(-1.5px) !important;
        }
        div[class*="m16_btn_generate_green"] button p,
        div[class*="m16_btn_generate_green"] button span {
            font-size: 17px !important;
            font-weight: 700 !important;
            color: #ffffff !important;
            letter-spacing: 0.3px !important;
        }
        div[class*="m16_btn_export_xl"] button {
            min-height: 46px !important;
            background: linear-gradient(135deg, #1e3a8a 0%, #0369a1 55%, #0f766e 100%) !important;
            border: 2px solid #38bdf8 !important;
            border-radius: 10px !important;
            box-shadow: 0 5px 18px rgba(56, 189, 248, 0.35) !important;
        }
        div[class*="m16_btn_export_xl"] button:hover {
            border-color: #fde047 !important;
            box-shadow: 0 7px 24px rgba(56, 189, 248, 0.60) !important;
            transform: translateY(-1px) !important;
        }
        div[class*="m16_btn_export_xl"] button p,
        div[class*="m16_btn_export_xl"] button span {
            font-size: 15.5px !important;
            font-weight: 900 !important;
            color: #ffffff !important;
        }
        </style>
        """),
        unsafe_allow_html=True,
    )

    # ═══════════════════════════════════════════════════════════════════════════
    #  أ. قسم المدخلات وإعدادات الدمج (INPUTS SECTION — DYNAMIC MULTI-PROJECT)
    # ═══════════════════════════════════════════════════════════════════════════
    st.markdown(
        '<div class="input-section-header">⚙️ أ. مدخلات وإعدادات الدمج للمقايسة الشاملة (Integration Inputs & Multi-Project Scoping)</div>',
        unsafe_allow_html=True,
    )

    with st.container(border=True):
        # 1. Integrated BOQ Title (Prompt #49: Empty default "" with Arabic placeholder — never pre-filled)
        master_project_name = st.text_input(
            "🏷️ اسم جدول الحصر والتكلفة:",
            key=k_master_name,
            on_change=_on_master_name_change,
            placeholder="أدخل عنوان المقايسة الهندسية الموحدة هنا (اختياري)...",
            help="العنوان الرسمي لجدول الحصر والتكلفة المجمع الذي سيظهر في ترويسة «المقايسة الهندسية الموحدة» وفي عنوان واسم ملف التصدير Excel (اتركه فارغاً لاستخدام العنوان القياسي).",
        )

        st.markdown("<div style='margin-top:8px;'></div>", unsafe_allow_html=True)

        # ── Prompt #46: Modal Preview Dialog & Compact "👁️ Preview" Buttons Styling ──
        st.markdown(
            """
            <style>
            div[class*="preview_mod1_"] button,
            div[class*="preview_mod15_"] button {
                background: linear-gradient(135deg, #0f172a 0%, #134e4a 100%) !important;
                border: 1.5px solid #2dd4bf !important;
                color: #f0fdfa !important;
                font-weight: 800 !important;
                font-size: 0.84rem !important;
                border-radius: 8px !important;
                min-height: 40px !important;
                padding: 0.35rem 0.5rem !important;
                white-space: nowrap !important;
                transition: all 0.18s ease !important;
            }
            div[class*="preview_mod1_"] button *,
            div[class*="preview_mod15_"] button * {
                color: #f0fdfa !important;
                font-weight: 800 !important;
                font-size: 0.84rem !important;
                white-space: nowrap !important;
            }
            div[class*="preview_mod1_"] button:hover:not(:disabled),
            div[class*="preview_mod15_"] button:hover:not(:disabled) {
                background: linear-gradient(135deg, #0d9488 0%, #0f766e 100%) !important;
                border-color: #99f6e4 !important;
                box-shadow: 0 3px 12px rgba(45, 212, 191, 0.38) !important;
                transform: translateY(-1px) !important;
            }
            div[class*="preview_mod1_"] button:disabled,
            div[class*="preview_mod15_"] button:disabled {
                background: rgba(30, 41, 59, 0.55) !important;
                border: 1.5px solid rgba(148, 163, 184, 0.25) !important;
                opacity: 0.50 !important;
                cursor: not-allowed !important;
            }
            </style>
            """,
            unsafe_allow_html=True,
        )

        @st.dialog("معاينة مخطط المشروع", width="large")
        def _open_project_preview_dialog(project_name: str, module_scope: str) -> None:
            import html
            from utils.preview_cache import (
                extract_project_preview_summary,
                get_project_preview_path,
                is_preview_schema_current,
            )

            info = extract_project_preview_summary(project_name, module_scope)
            thumb_path = get_project_preview_path(project_name, module_scope) if is_preview_schema_current() else None
            if not thumb_path:
                with st.spinner("جاري تجهيز المعاينة المصغرة..."):
                    try:
                        from utils.preview_thumbnails import ensure_project_thumbnail
                        thumb_path = ensure_project_thumbnail(project_name, module_scope)
                    except Exception:
                        thumb_path = None
            is_m15 = (info["scope"] == "mod15")
            accent = "#fb923c" if is_m15 else "#38bdf8"
            badge_bg = "rgba(234, 88, 12, 0.22)" if is_m15 else "rgba(2, 132, 199, 0.22)"
            scope_icon = "🟠" if is_m15 else "🟦"

            st.markdown(
                f"""
                <div dir="rtl" style="
                    background: linear-gradient(135deg, #0f172a 0%, #1e293b 65%, #134e4a 100%);
                    border: 1.5px solid {accent};
                    border-right: 6px solid {accent};
                    border-radius: 12px;
                    padding: 12px 16px;
                    margin-bottom: 12px;
                    box-shadow: 0 6px 20px rgba(0,0,0,0.35);
                ">
                    <div style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:8px;">
                        <div style="font-size:1.15rem; font-weight:900; color:#fde047;">
                            🏗️ معاينة المشروع: {html.escape(str(project_name))}
                        </div>
                        <span style="background:{badge_bg}; color:{accent}; border:1px solid {accent}; padding:3px 12px; border-radius:14px; font-size:0.84rem; font-weight:800;">
                            {scope_icon} {html.escape(info['scope_label'])}
                        </span>
                    </div>
                    <div style="display:flex; flex-wrap:wrap; gap:14px; margin-top:8px; font-size:0.86rem; color:#e2e8f0; font-weight:700;">
                        <span>📐 الأبعاد: <b style="color:#ffffff;">{info['dim_x_m']:.2f} × {info['dim_y_m']:.2f} م</b> ({info['area_m2']:,.1f} م²)</span>
                        <span>│</span>
                        <span>#️⃣ المحاور: <b style="color:#ffffff;">{info['n_axes_x']} × {info['n_axes_y']}</b></span>
                        <span>│</span>
                        <span>🧱 {html.escape(str(info['elements_label']))}: <b style="color:#ffffff;">{html.escape(str(info['elements_count']))}</b></span>
                        <span>│</span>
                        <span>📋 بنود المقايسة: <b style="color:#4ade80;">{info['boq_items_count']} بند</b></span>
                    </div>
                </div>
                """,
                unsafe_allow_html=True,
            )

            if thumb_path:
                st.image(thumb_path, caption="مخطط المسقط الأفقي للمشروع", use_container_width=True)
            else:
                st.markdown(
                    f"""
                    <div dir="rtl" style="
                        background: linear-gradient(135deg, rgba(15, 23, 42, 0.94) 0%, rgba(30, 41, 59, 0.94) 100%);
                        border: 1.5px solid #475569;
                        border-radius: 12px;
                        padding: 16px 20px;
                        margin-top: 4px;
                    ">
                        <div style="font-size:1.0rem; font-weight:900; color:#38bdf8; margin-bottom:10px;">
                            📊 بطاقة الملخص الهندسي السريع للمشروع (Engineering Spec Summary)
                        </div>
                        <div style="display:grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap:10px; font-size:0.9rem; color:#f1f5f9;">
                            <div style="background:rgba(15,23,42,0.65); border:1px solid rgba(148,163,184,0.25); border-radius:8px; padding:10px 12px;">
                                <div style="color:#94a3b8; font-size:0.8rem;">الأبعاد الكلية (X × Y)</div>
                                <div style="font-weight:900; color:#fde047; margin-top:2px;">{info['dim_x_m']:.2f} م × {info['dim_y_m']:.2f} م (مسطح {info['area_m2']:,.2f} م²)</div>
                            </div>
                            <div style="background:rgba(15,23,42,0.65); border:1px solid rgba(148,163,184,0.25); border-radius:8px; padding:10px 12px;">
                                <div style="color:#94a3b8; font-size:0.8rem;">عدد المحاور (X / Y)</div>
                                <div style="font-weight:900; color:#7dd3fc; margin-top:2px;">{info['n_axes_x']} محور أفقي × {info['n_axes_y']} محور رأسي</div>
                            </div>
                            <div style="background:rgba(15,23,42,0.65); border:1px solid rgba(148,163,184,0.25); border-radius:8px; padding:10px 12px;">
                                <div style="color:#94a3b8; font-size:0.8rem;">{html.escape(str(info['elements_label']))}</div>
                                <div style="font-weight:900; color:#ffffff; margin-top:2px;">{html.escape(str(info['elements_count']))}</div>
                            </div>
                            <div style="background:rgba(15,23,42,0.65); border:1px solid rgba(148,163,184,0.25); border-radius:8px; padding:10px 12px;">
                                <div style="color:#94a3b8; font-size:0.8rem;">{html.escape(str(info['extra_metric_label'] or 'بنود المقايسة النشطة'))}</div>
                                <div style="font-weight:900; color:#4ade80; margin-top:2px;">{html.escape(str(info['extra_metric_value'] or info['boq_items_count']))} │ {info['boq_items_count']} بند</div>
                            </div>
                        </div>
                        <div style="margin-top:12px; background:rgba(245,158,11,0.14); border:1.5px solid rgba(245,158,11,0.55); border-right:5px solid #f59e0b; border-radius:8px; padding:10px 14px; color:#fef3c7; font-size:0.88rem; font-weight:700;">
                            ℹ️ لا توجد صورة معاينة محفوظة لهذا المشروع بعد — افتح المشروع واضغط حفظ لتوليد المعاينة المصغرة تلقائياً
                        </div>
                    </div>
                    """,
                    unsafe_allow_html=True,
                )

        # 2. Dynamic Multi-Project Count Inputs & Stacked Selectboxes (Side-by-Side Columns in RTL)
        col_mod1, col_mod15 = st.columns(2, gap="medium")

        with col_mod1:
            st.markdown(
                """
                <div dir="rtl" style="background:linear-gradient(135deg, rgba(12,25,44,0.92), rgba(15,41,66,0.92)); border:1.5px solid #38bdf8; border-right:5px solid #0284c7; border-radius:9px; padding:8px 12px; margin-bottom:8px;">
                    <div style="font-size:0.90rem; font-weight:900; color:#7dd3fc;">🟦 المصدر الأول: مشروع الأعمال الخرسانية — Select Module 1 Project</div>
                </div>
                """,
                unsafe_allow_html=True,
            )
            mod1_count = st.number_input(
                "عدد مشاريع الأعمال الخرسانية المطلوب حصرها (Module 1)",
                min_value=0,
                max_value=max_m1_count,
                step=1,
                key=k_c1,
                help=f"حدد عدد مشاريع الأعمال الخرسانية المطلوب دمج كمياتها وتكاليفها في المقايسة الموحدة (الحد الأقصى المتاح: {len(mod1_names)} مشروع).",
            )
            # Prompt #49: Mutual exclusion across Module 1 dropdowns (prevent duplicate project selection)
            selected_m1_by_slot: Dict[int, str] = {}
            seen_m1_slots: set = set()
            for idx_pre in range(int(mod1_count)):
                k_pre = f"{prefix}mod16_m1_proj_select_{idx_pre}"
                cur_v = str(st.session_state.get(k_pre, UNSELECTED_PLACEHOLDER) or "").strip()
                if _is_valid_proj_selection(cur_v) and cur_v in mod1_names and cur_v not in seen_m1_slots:
                    selected_m1_by_slot[idx_pre] = cur_v
                    seen_m1_slots.add(cur_v)
                else:
                    st.session_state[k_pre] = UNSELECTED_PLACEHOLDER
                    selected_m1_by_slot[idx_pre] = UNSELECTED_PLACEHOLDER

            for i in range(int(mod1_count)):
                k_sel_i = f"{prefix}mod16_m1_proj_select_{i}"
                taken_m1_other = {
                    v for idx_o, v in selected_m1_by_slot.items()
                    if idx_o != i and _is_valid_proj_selection(v)
                }
                available_m1_opts_i = [UNSELECTED_PLACEHOLDER] + [
                    p for p in mod1_names if p not in taken_m1_other
                ]
                if st.session_state.get(k_sel_i) not in available_m1_opts_i:
                    st.session_state[k_sel_i] = UNSELECTED_PLACEHOLDER
                col_dd_1, col_prev_1 = st.columns([4.3, 1.0], gap="small")
                with col_dd_1:
                    sel_m1_val = st.selectbox(
                        f"مشروع الأعمال الخرسانية ({i + 1})",
                        options=available_m1_opts_i,
                        key=k_sel_i,
                        help="اختر مشروعاً من المشاريع المحفوظة التي تحتوي على Module 1 ليتم تجميع بنوده (SA-# & SM-#) تلقائياً.",
                    )
                selected_m1_by_slot[i] = sel_m1_val
                with col_prev_1:
                    st.markdown("<div style='height: 28px;'></div>", unsafe_allow_html=True)
                    is_m1_unselected = not _is_valid_proj_selection(sel_m1_val)
                    if st.button(
                        "👁️ Preview",
                        key=f"{prefix}preview_mod1_{i}",
                        disabled=is_m1_unselected,
                        use_container_width=True,
                        help="معاينة مخطط المسقط الأفقي للمشروع المختار" if not is_m1_unselected else "اختر مشروعاً أولاً لتفعيل المعاينة",
                    ):
                        _open_project_preview_dialog(str(sel_m1_val), "mod1")

        with col_mod15:
            st.markdown(
                """
                <div dir="rtl" style="background:linear-gradient(135deg, rgba(39,19,10,0.92), rgba(59,26,12,0.92)); border:1.5px solid #fb923c; border-right:5px solid #ea580c; border-radius:9px; padding:8px 12px; margin-bottom:8px;">
                    <div style="font-size:0.90rem; font-weight:900; color:#fdba74;">🟠 المصدر الثاني: مشروع أعمال المباني والتشطيبات — Select Module 15 Project</div>
                </div>
                """,
                unsafe_allow_html=True,
            )
            mod15_count = st.number_input(
                "عدد مشاريع أعمال المباني والتشطيبات المطلوب حصرها (Module 15)",
                min_value=0,
                max_value=max_m15_count,
                step=1,
                key=k_c15,
                help=f"حدد عدد مشاريع أعمال المباني والتشطيبات المطلوب دمج كمياتها وتكاليفها في المقايسة الموحدة (الحد الأقصى المتاح: {len(mod15_names)} مشروع).",
            )
            # Prompt #49: Mutual exclusion across Module 15 dropdowns (prevent duplicate project selection)
            selected_m15_by_slot: Dict[int, str] = {}
            seen_m15_slots: set = set()
            for idx_pre15 in range(int(mod15_count)):
                k_pre15 = f"{prefix}mod16_m15_proj_select_{idx_pre15}"
                cur_v15 = str(st.session_state.get(k_pre15, UNSELECTED_PLACEHOLDER) or "").strip()
                if _is_valid_proj_selection(cur_v15) and cur_v15 in mod15_names and cur_v15 not in seen_m15_slots:
                    selected_m15_by_slot[idx_pre15] = cur_v15
                    seen_m15_slots.add(cur_v15)
                else:
                    st.session_state[k_pre15] = UNSELECTED_PLACEHOLDER
                    selected_m15_by_slot[idx_pre15] = UNSELECTED_PLACEHOLDER

            for j in range(int(mod15_count)):
                k_sel_j = f"{prefix}mod16_m15_proj_select_{j}"
                taken_m15_other = {
                    v for idx_o, v in selected_m15_by_slot.items()
                    if idx_o != j and _is_valid_proj_selection(v)
                }
                available_m15_opts_j = [UNSELECTED_PLACEHOLDER] + [
                    p for p in mod15_names if p not in taken_m15_other
                ]
                if st.session_state.get(k_sel_j) not in available_m15_opts_j:
                    st.session_state[k_sel_j] = UNSELECTED_PLACEHOLDER
                col_dd_15, col_prev_15 = st.columns([4.3, 1.0], gap="small")
                with col_dd_15:
                    sel_m15_val = st.selectbox(
                        f"مشروع أعمال المباني والتشطيبات ({j + 1})",
                        options=available_m15_opts_j,
                        key=k_sel_j,
                        help="اختر مشروعاً من المشاريع المحفوظة التي تحتوي على Module 15 ليتم تجميع بنوده (FA-# & FM-#) تلقائياً.",
                    )
                selected_m15_by_slot[j] = sel_m15_val
                with col_prev_15:
                    st.markdown("<div style='height: 28px;'></div>", unsafe_allow_html=True)
                    is_m15_unselected = not _is_valid_proj_selection(sel_m15_val)
                    if st.button(
                        "👁️ Preview",
                        key=f"{prefix}preview_mod15_{j}",
                        disabled=is_m15_unselected,
                        use_container_width=True,
                        help="معاينة مخطط المسقط الأفقي للمشروع المختار" if not is_m15_unselected else "اختر مشروعاً أولاً لتفعيل المعاينة",
                    ):
                        _open_project_preview_dialog(str(sel_m15_val), "mod15")

        selected_m1_projects, selected_m15_projects, dup_m1_list, dup_m15_list = _collect_current_selections()

        # Auto-persist Module 16 project counts, selections & title in Project Mode
        if is_project_mode:
            _cur_c1_int = int(mod1_count)
            _cur_c15_int = int(mod15_count)
            _cur_title_s = str(master_project_name or "").strip()
            _need_save = (
                S.cfg_val("m16_m1_project_count", None) != _cur_c1_int
                or S.cfg_val("m16_m15_project_count", None) != _cur_c15_int
                or list(S.cfg_val("m16_m1_selected_projects", []) or []) != selected_m1_projects
                or list(S.cfg_val("m16_m15_selected_projects", []) or []) != selected_m15_projects
                or str(S.cfg_val("m16_master_project_name", "") or "").strip() != _cur_title_s
            )
            if _need_save:
                S.cfg_set("m16_m1_project_count", _cur_c1_int)
                S.cfg_set("m16_m15_project_count", _cur_c15_int)
                S.cfg_set("m16_m1_selected_projects", list(selected_m1_projects))
                S.cfg_set("m16_m15_selected_projects", list(selected_m15_projects))
                S.cfg_set("m16_calc_mod1_proj", selected_m1_projects[0] if selected_m1_projects else NONE_OPTION)
                S.cfg_set("m16_calc_mod15_proj", selected_m15_projects[0] if selected_m15_projects else NONE_OPTION)
                S.cfg_set("m16_master_project_name", _cur_title_s)
                S.save_settings()

        if dup_m1_list or dup_m15_list:
            dup_parts: List[str] = []
            if dup_m1_list:
                dup_parts.append(f"Module 1: {', '.join(dup_m1_list)}")
            if dup_m15_list:
                dup_parts.append(f"Module 15: {', '.join(dup_m15_list)}")
            st.warning(
                f"⚠️ **تنبيه تكرار اختيار المشروع:** تم تكرار اختيار ({' │ '.join(dup_parts)}). "
                "تم استبعاد التكرار تلقائياً لضمان عدم احتساب الكميات والتكاليف مرتين."
            )

        # 3. Data Status Indicator Panel (Multi-Project Summary Cards)
        def _build_multi_status_card_html(
            mod_title: str,
            accent_hex: str,
            sel_list: List[str],
            reg_dict: Dict[str, Dict[str, Any]],
        ) -> str:
            if not sel_list:
                return f"""
                <div dir="rtl" style="flex:1; min-width:260px; background:rgba(15,23,42,0.75); border:1.5px dashed #475569; border-right:5px solid #64748b; border-radius:10px; padding:10px 14px;">
                    <div style="font-size:0.86rem; font-weight:900; color:#94a3b8;">⚪ {mod_title}</div>
                    <div style="font-size:0.82rem; font-weight:700; color:#cbd5e1; margin-top:4px;">الحالة: لم يتم اختيار مشروع بعد</div>
                </div>
                """
            total_items_raw = 0
            total_sub_cost = 0.0
            latest_ts = "—"
            for sp in sel_list:
                entry = reg_dict.get(sp, {})
                df_e = entry.get("boq_df")
                ts_e = str(entry.get("updated_at") or "").strip()
                if ts_e and (latest_ts == "—" or ts_e > latest_ts):
                    latest_ts = ts_e
                if isinstance(df_e, pd.DataFrame) and not df_e.empty:
                    total_items_raw += len(df_e)
                    total_sub_cost += float(df_e[COL_TOTAL].sum())

            projs_esc = _html_mod.escape(" + ".join(sel_list))
            ts_esc = _html_mod.escape(latest_ts)
            n_p = len(sel_list)

            if total_items_raw > 0:
                return f"""
                <div dir="rtl" style="flex:1; min-width:260px; background:linear-gradient(135deg, rgba(6,78,59,0.38) 0%, rgba(15,23,42,0.92) 100%); border:1.5px solid #10b981; border-right:6px solid {accent_hex}; border-radius:10px; padding:10px 14px;">
                    <div style="display:flex; justify-content:space-between; align-items:center; gap:8px; flex-wrap:wrap;">
                        <span style="font-size:0.86rem; font-weight:900; color:#f8fafc;">{mod_title} ({n_p} مشروع): <span style="color:#fde047;">«{projs_esc}»</span></span>
                        <span style="background:rgba(16,185,129,0.25); color:#6ee7b7; border:1px solid #10b981; border-radius:12px; padding:1px 9px; font-size:0.76rem; font-weight:900;">✅ جاهز ({total_items_raw} بند)</span>
                    </div>
                    <div style="display:flex; justify-content:space-between; align-items:center; gap:10px; flex-wrap:wrap; margin-top:6px; font-size:0.80rem; color:#cbd5e1; font-weight:700;">
                        <span>🕒 آخر تحديث: <b dir="ltr" style="color:#bae6fd; font-family:Consolas,monospace;">{ts_esc}</b></span>
                        <span>💰 إجمالي القسم: <b dir="ltr" style="color:#34d399; font-family:Consolas,monospace;">{total_sub_cost:,.2f}</b> ج.م</span>
                    </div>
                </div>
                """
            return f"""
            <div dir="rtl" style="flex:1; min-width:260px; background:rgba(120,53,15,0.28); border:1.5px solid #f59e0b; border-right:6px solid #f59e0b; border-radius:10px; padding:10px 14px;">
                <div style="font-size:0.86rem; font-weight:900; color:#fde68a;">⚠️ {mod_title}: «{projs_esc}»</div>
                <div style="font-size:0.80rem; font-weight:700; color:#fed7aa; margin-top:4px;">لا توجد بنود مفعلة حالياً (0 بند) — آخر تحديث: <span dir="ltr">{ts_esc}</span></div>
            </div>
            """

        card_m1_html = _compact_html(_build_multi_status_card_html("Module 1 (الهيكل والأساسات)", "#38bdf8", selected_m1_projects, mod1_reg))
        card_m15_html = _compact_html(_build_multi_status_card_html("Module 15 (المباني والتشطيبات)", "#fb923c", selected_m15_projects, mod15_reg))

        st.markdown(
            _compact_html(f"""
            <div dir="rtl" style="margin:8px 0 10px 0;">
                <div style="font-size:0.86rem; font-weight:800; color:#93c5fd; margin-bottom:6px;">
                    📡 لوحة التحقق من جاهزية مصادر البيانات المختارة (Data Status Indicator):
                </div>
                <div dir="ltr" style="display:flex; direction:ltr; flex-wrap:wrap; gap:12px;">
                    {card_m1_html}
                    {card_m15_html}
                </div>
            </div>
            """),
            unsafe_allow_html=True,
        )

        # 4. Two-State Dirty/Clean Action Button (Prompt #64 & #66 spacing)
        st.markdown('<div style="height: 16px;"></div>', unsafe_allow_html=True)
        cur_sel_sig = (tuple(selected_m1_projects), tuple(selected_m15_projects))
        last_computed_sig = st.session_state.get(k_computed_sig, None)
        is_integrated_survey_dirty = (
            (not (selected_m1_projects or selected_m15_projects))
            or (last_computed_sig != cur_sel_sig)
        )

        if is_integrated_survey_dirty:
            st.button(
                "اضغط هنا لبدء عملية الحسابات للمشاريع",
                key=f"{prefix}m16_btn_generate_red",
                type="primary",
                use_container_width=True,
                on_click=_on_generate_btn_click,
                help="اضغط لتنفيذ تجميع وحسابات المشاريع المختارة وإظهار المقايسة الهندسية الموحدة والبيان المجمع.",
            )
        else:
            st.button(
                "تم تجميع وحفظ المقايسة الشاملة",
                key=f"{prefix}m16_btn_generate_green",
                type="primary",
                use_container_width=True,
                on_click=_on_generate_btn_click,
                help="تم تجميع وحفظ المقايسة الشاملة للمشاريع المختارة بنجاح — اضغط لإعادة التحديث عند الحاجة.",
            )

    # ── Process Explicit Action Trigger Feedback ──
    gen_feedback = st.session_state.pop(k_gen_feedback, None)
    if isinstance(gen_feedback, tuple) and len(gen_feedback) == 2:
        fb_status, fb_payload = gen_feedback
        if fb_status == "warn_no_proj":
            st.warning("⚠️ يرجى اختيار مشروع واحد على الأقل من قائمة (Module 1) أو قائمة (Module 15) قبل تنفيذ التجميع.")
        elif fb_status == "warn_no_title":
            st.warning("⚠️ يرجى إدخال اسم جدول الحصر والتكلفة المجمع (Integrated BOQ Title) أولاً.")
        elif fb_status == "ok" and isinstance(fb_payload, dict):
            chime_tok = f"{int(time.time() * 1000)}"
            play_integrated_boq_completion_sound(nonce=chime_tok)
            _center_msg_esc = _html_mod.escape(
                f"✅ تم تجميع وحساب المقايسة الشاملة «{fb_payload['master_project_name']}» بنجاح ({fb_payload['total_count']} بند)!"
            )
            st.markdown(
                _compact_html(f"""
                <style>
                @keyframes m16CenterToast_{chime_tok} {{
                    0%   {{ opacity: 0; transform: translate(-50%, -50%) scale(0.92); visibility: visible; }}
                    10%  {{ opacity: 1; transform: translate(-50%, -50%) scale(1.0);  visibility: visible; }}
                    85%  {{ opacity: 1; transform: translate(-50%, -50%) scale(1.0);  visibility: visible; }}
                    100% {{ opacity: 0; transform: translate(-50%, -50%) scale(0.95); visibility: hidden; }}
                }}
                .m16-center-toast-{chime_tok} {{
                    position: fixed;
                    top: 50%;
                    left: 50%;
                    transform: translate(-50%, -50%);
                    z-index: 9999999;
                    pointer-events: none;
                    max-width: 78vw;
                    background: linear-gradient(135deg, rgba(6, 78, 59, 0.97) 0%, rgba(16, 185, 129, 0.96) 50%, rgba(4, 120, 87, 0.97) 100%);
                    border: 2.5px solid #34d399;
                    border-radius: 14px;
                    padding: 18px 34px;
                    text-align: center;
                    direction: rtl;
                    color: #ffffff;
                    font-size: 1.25rem;
                    font-weight: 800;
                    line-height: 1.55;
                    box-shadow: 0 16px 44px rgba(0, 0, 0, 0.65), 0 0 28px rgba(16, 185, 129, 0.55);
                    text-shadow: 0 1px 4px rgba(0, 0, 0, 0.55);
                    animation: m16CenterToast_{chime_tok} 2.0s ease-in-out forwards;
                }}
                </style>
                <div dir="rtl" class="m16-center-toast-{chime_tok}">{_center_msg_esc}</div>
                """),
                unsafe_allow_html=True,
            )
            st.success(
                f"✅ اكتمل تجميع جدول الحصر والتكلفة المجمع **«{fb_payload['master_project_name']}»** بنجاح — "
                f"إجمالي عدد البنود: **{fb_payload['total_count']} بند** │ التكلفة الإجمالية الكلية: **{fb_payload['grand_total_cost']:,.2f} ج.م**"
            )

    # Prompt #64: Strict Output Section Gating — hide ALL downstream outputs while inputs are dirty/uncalculated
    if is_integrated_survey_dirty:
        return

    # ── Dynamic Live Aggregation across all currently selected Module 1 & Module 15 projects ──
    cur_overrides = _clean_overrides_dict(st.session_state.get(k_overrides, {}))
    live_result: Optional[Dict[str, Any]] = None
    if selected_m1_projects or selected_m15_projects:
        effective_live_title = (master_project_name or "").strip() or DEFAULT_EMPTY_BOQ_BANNER_TITLE
        live_result = merge_integrated_boq(
            master_project_name=effective_live_title,
            mod1_project_name=selected_m1_projects,
            mod15_project_name=selected_m15_projects,
            mod1_reg=mod1_reg,
            mod15_reg=mod15_reg,
            unit_rate_overrides=cur_overrides,
        )
        st.session_state[k_result] = live_result
    else:
        st.session_state.pop(k_result, None)

    # ═══════════════════════════════════════════════════════════════════════════
    #  ب. قسم المخرجات والتقارير (Integrated BOQ Outputs & Excel Export)
    # ═══════════════════════════════════════════════════════════════════════════
    st.markdown("<div style='margin-top:8px;'></div>", unsafe_allow_html=True)

    is_exp_open = bool(st.session_state.get(k_exp_open, True))
    cur_exp_ver = int(st.session_state.get(k_exp_ver, 0))
    dyn_exp_key = f"{prefix}m16_outputs_expander_v{cur_exp_ver}"

    def _on_outputs_expander_toggle() -> None:
        st.session_state[k_exp_open] = bool(st.session_state.get(dyn_exp_key, False))

    with st.expander(
        "📊 ب. المخرجات والتقارير للمقايسة التجميعية الشاملة (Integrated BOQ Outputs & Excel Export)",
        expanded=is_exp_open,
        key=dyn_exp_key,
        on_change=_on_outputs_expander_toggle,
    ):
        if not isinstance(live_result, dict):
            st.info(
                "💡 اختر مشروعاً واحداً على الأقل من قوائم **Module 1** أو **Module 15** أعلاه ليتم تجميع وعرض "
                "**«المقايسة الهندسية الموحدة»** وتحديث الكميات والتكاليف تلقائياً."
            )
        else:
            res_master = live_result["master_project_name"]
            res_m1_cost = float(live_result["mod1_cost"])
            res_m15_cost = float(live_result["mod15_cost"])
            res_grand = float(live_result["grand_total_cost"])
            res_m1_pct = float(live_result["mod1_pct"])
            res_m15_pct = float(live_result["mod15_pct"])
            res_m1_cnt = int(live_result["mod1_count"])
            res_m15_cnt = int(live_result["mod15_count"])
            res_tot_cnt = int(live_result["total_count"])
            res_m1_src = live_result.get("mod1_project") or "لم يتم اختيار مشروع"
            res_m15_src = live_result.get("mod15_project") or "لم يتم اختيار مشروع"
            df_integrated: pd.DataFrame = live_result["integrated_df"]

            # ── 1. KPI Summary Metrics Cards ──
            st.markdown(
                _compact_html(f"""
                <div dir="rtl" style="display:grid; grid-template-columns:repeat(auto-fit, minmax(250px, 1fr)); gap:12px; margin:4px 0 12px 0;">
                    <div style="background:linear-gradient(135deg, #0c192c 0%, #0f2942 100%); border:1.5px solid #38bdf8; border-right:6px solid #0284c7; border-radius:12px; padding:14px 16px; box-shadow:0 4px 14px rgba(0,0,0,0.35);">
                        <div style="font-size:0.84rem; font-weight:800; color:#7dd3fc;">🟦 إجمالي تكلفة أعمال Module 1 ({len(selected_m1_projects)} مشروع)</div>
                        <div style="font-size:1.45rem; font-weight:900; color:#f8fafc; margin:6px 0 4px 0; font-family:Consolas,monospace;" dir="ltr">
                            {res_m1_cost:,.2f} <span style="font-size:0.88rem; color:#93c5fd;">EGP</span>
                        </div>
                        <div style="display:flex; justify-content:space-between; align-items:center; font-size:0.80rem; color:#cbd5e1; font-weight:700; gap:6px; flex-wrap:wrap;">
                            <span>النسبة من المقايسة: <b style="color:#38bdf8;">{res_m1_pct:.2f}%</b></span>
                            <span>({res_m1_cnt} بند │ {_html_mod.escape(str(res_m1_src))})</span>
                        </div>
                    </div>
                    <div style="background:linear-gradient(135deg, #27130a 0%, #3b1a0c 100%); border:1.5px solid #fb923c; border-right:6px solid #ea580c; border-radius:12px; padding:14px 16px; box-shadow:0 4px 14px rgba(0,0,0,0.35);">
                        <div style="font-size:0.84rem; font-weight:800; color:#fdba74;">🟠 إجمالي تكلفة أعمال Module 15 ({len(selected_m15_projects)} مشروع)</div>
                        <div style="font-size:1.45rem; font-weight:900; color:#f8fafc; margin:6px 0 4px 0; font-family:Consolas,monospace;" dir="ltr">
                            {res_m15_cost:,.2f} <span style="font-size:0.88rem; color:#fed7aa;">EGP</span>
                        </div>
                        <div style="display:flex; justify-content:space-between; align-items:center; font-size:0.80rem; color:#cbd5e1; font-weight:700; gap:6px; flex-wrap:wrap;">
                            <span>النسبة من المقايسة: <b style="color:#fb923c;">{res_m15_pct:.2f}%</b></span>
                            <span>({res_m15_cnt} بند │ {_html_mod.escape(str(res_m15_src))})</span>
                        </div>
                    </div>
                    <div style="background:linear-gradient(135deg, #052e16 0%, #064e3b 60%, #065f46 100%); border:2px solid #34d399; border-right:7px solid #fde047; border-radius:12px; padding:14px 16px; box-shadow:0 6px 20px rgba(16,185,129,0.30);">
                        <div style="font-size:0.86rem; font-weight:900; color:#6ee7b7;">🏆 إجمالي تكلفة المقايسة الهندسية الموحدة</div>
                        <div style="font-size:1.60rem; font-weight:900; color:#fde047; margin:6px 0 4px 0; font-family:Consolas,monospace;" dir="ltr">
                            {res_grand:,.2f} <span style="font-size:0.90rem; color:#ecfdf5;">ج.م (EGP)</span>
                        </div>
                        <div style="display:flex; justify-content:space-between; align-items:center; font-size:0.80rem; color:#d1fae5; font-weight:800;">
                            <span>إجمالي البنود المجمّعة: <b>{res_tot_cnt} بند</b></span>
                            <span>🕒 {live_result['generated_at']}</span>
                        </div>
                    </div>
                </div>
                """),
                unsafe_allow_html=True,
            )

            # Visual Cost Distribution Bar
            if res_grand > 0:
                w1 = max(0.0, min(100.0, res_m1_pct))
                w15 = max(0.0, min(100.0, 100.0 - w1))
                st.markdown(
                    _compact_html(f"""
                    <div dir="rtl" style="background:#0f172a; border:1px solid rgba(148,163,184,0.3); border-radius:9px; padding:8px 14px; margin-bottom:12px;">
                        <div style="display:flex; justify-content:space-between; font-size:0.78rem; font-weight:800; margin-bottom:5px;">
                            <span style="color:#7dd3fc;">🟦 الهيكل الخرساني والأساسات (Module 1): {res_m1_pct:.2f}%</span>
                            <span style="color:#fdba74;">🟠 المباني والتشطيبات (Module 15): {res_m15_pct:.2f}%</span>
                        </div>
                        <div style="width:100%; height:11px; background:#1e293b; border-radius:6px; overflow:hidden; display:flex;">
                            <div style="width:{w1:.2f}%; background:linear-gradient(90deg,#0284c7,#38bdf8); height:100%;"></div>
                            <div style="width:{w15:.2f}%; background:linear-gradient(90deg,#ea580c,#fb923c); height:100%;"></div>
                        </div>
                    </div>
                    """),
                    unsafe_allow_html=True,
                )

            # ── 1.5 Project-Specific Unit Rate Overrides (100% isolated from Central DB) ──
            if isinstance(df_integrated, pd.DataFrame) and not df_integrated.empty:
                n_ov = len(cur_overrides)
                ov_badge = f" ({n_ov} بند مخصص)" if n_ov > 0 else ""
                with st.expander(
                    f"💰 تخصيص فئات الأسعار لهذا المشروع فقط (Project-Specific Unit Rate Overrides){ov_badge}",
                    expanded=False,
                ):
                    st.caption(
                        "🔒 أي تعديل في فئات الأسعار هنا يُحفظ داخل هذا المشروع فقط ولا يؤثر إطلاقاً على قاعدة البيانات المركزية أو على المشاريع الأصلية."
                    )
                    base_res_no_ov = merge_integrated_boq(
                        master_project_name=res_master,
                        mod1_project_name=selected_m1_projects,
                        mod15_project_name=selected_m15_projects,
                        mod1_reg=mod1_reg,
                        mod15_reg=mod15_reg,
                        unit_rate_overrides=None,
                    )
                    base_rate_by_code: Dict[str, float] = {}
                    base_df = base_res_no_ov.get("integrated_df")
                    if isinstance(base_df, pd.DataFrame) and not base_df.empty:
                        for _, br in base_df.iterrows():
                            bcu = str(br.get(COL_CODE) or "").strip().upper()
                            if bcu:
                                base_rate_by_code[bcu] = round(_parse_num(br.get(COL_PRICE), 0.0), 2)

                    ov_rows: List[Dict[str, Any]] = []
                    for _, r_it in df_integrated.iterrows():
                        cu_it = str(r_it.get(COL_CODE) or "").strip().upper()
                        if not cu_it:
                            continue
                        base_r = base_rate_by_code.get(cu_it, round(_parse_num(r_it.get(COL_PRICE), 0.0), 2))
                        cur_r = cur_overrides.get(cu_it, base_r)
                        ov_rows.append({
                            "كود البند": cu_it,
                            "اسم البند": str(r_it.get(COL_ITEM) or "").strip(),
                            "الوحدة": str(r_it.get(COL_UNIT) or "").strip(),
                            "السعر الافتراضي / المصدر (ج.م)": base_r,
                            "فئة السعر لهذا المشروع (ج.م)": round(float(cur_r), 2),
                        })
                    if ov_rows:
                        df_ov_edit = pd.DataFrame(ov_rows)
                        ov_ver = int(st.session_state.get(k_overrides_ver, 0))
                        edited_ov_df = st.data_editor(
                            df_ov_edit,
                            key=f"{prefix}m16_rate_ov_editor_v{ov_ver}",
                            use_container_width=True,
                            hide_index=True,
                            disabled=["كود البند", "اسم البند", "الوحدة", "السعر الافتراضي / المصدر (ج.م)"],
                            column_config={
                                "السعر الافتراضي / المصدر (ج.م)": st.column_config.NumberColumn(format="%.2f"),
                                "فئة السعر لهذا المشروع (ج.م)": st.column_config.NumberColumn(min_value=0.0, step=1.0, format="%.2f"),
                            },
                        )
                        new_overrides: Dict[str, float] = {}
                        for _, er in edited_ov_df.iterrows():
                            ecu = str(er.get("كود البند") or "").strip().upper()
                            if not ecu:
                                continue
                            b_val = round(_parse_num(er.get("السعر الافتراضي / المصدر (ج.م)"), 0.0), 2)
                            e_val = round(_parse_num(er.get("فئة السعر لهذا المشروع (ج.م)"), b_val), 2)
                            if abs(e_val - b_val) >= 0.005:
                                new_overrides[ecu] = e_val

                        c_ov1, c_ov2 = st.columns([1.4, 2.6])
                        with c_ov1:
                            if st.button(
                                "🔄 استعادة الأسعار الافتراضية للمشروع",
                                key=f"{prefix}m16_btn_reset_ov",
                                disabled=(len(cur_overrides) == 0),
                                use_container_width=True,
                            ):
                                st.session_state[k_overrides] = {}
                                st.session_state[k_overrides_ver] = ov_ver + 1
                                if is_project_mode:
                                    S.cfg_set("m16_unit_rate_overrides", {})
                                    S.save_settings()
                                st.rerun()

                        if new_overrides != cur_overrides:
                            st.session_state[k_overrides] = dict(new_overrides)
                            if is_project_mode:
                                S.cfg_set("m16_unit_rate_overrides", dict(new_overrides))
                                S.save_settings()
                            st.rerun()

            # ── 2. Interactive Category Filter & Upgraded «المقايسة الهندسية الموحدة» Table ──
            filter_options = [
                "الكل (All Categories)",
                CAT_MOD1,
                CAT_MOD15,
            ]
            f_col1, f_col2 = st.columns([2.2, 1.8], gap="medium")
            with f_col1:
                selected_cat_filter = st.radio(
                    "🔍 تصفية الجدول التجميعي حسب القسم / المرحلة (Filter by Category):",
                    options=filter_options,
                    horizontal=True,
                    key=f"{prefix}m16_cat_filter_radio",
                )
            with f_col2:
                search_query = st.text_input(
                    "🔎 بحث سريع في كود أو اسم أو توصيف البند (اختياري):",
                    value="",
                    key=f"{prefix}m16_item_search_q",
                    placeholder="اكتب كلمة أو كود للبحث الفوري (مثل: SA-1، FA-2، خرسانة، محارة)...",
                )

            ordered_projects_live = list(live_result.get("ordered_projects") or [])
            proj_summaries_filtered = _render_per_project_boq_tables(
                ordered_projects=ordered_projects_live,
                master_project_name=res_master,
                selected_cat_filter=selected_cat_filter,
                search_query=search_query,
                prefix=prefix,
            )

            _render_cross_project_comparison_matrix(
                ordered_projects=ordered_projects_live,
                selected_cat_filter=selected_cat_filter,
                search_query=search_query,
            )

            _render_consolidated_projects_summary_table(proj_summaries_filtered)

            # ── 3. Professional 4-Sheet Excel Export (Synced With Per-Project + Cross-Project Matrix + Consolidated Summary) ──
            excel_filename = format_master_excel_filename(res_master)

            _xl_banner_slot = st.empty()
            _xl_dl_clicked = st.button(
                f"📥 تصدير المقايسة الهندسية الموحدة إلى ملف Excel المنسق ({excel_filename}) — [البيان المجمع | المقايسة الهندسية الموحدة | مقارنة البنود عبر المشاريع | Detailed Breakdown]",
                key=f"{prefix}m16_btn_export_xl",
                use_container_width=True,
                type="primary",
                help="تحميل ملف Excel منسق يحتوي على جداول كل مشروع على حدة وجدول مقارنة وتجميع البنود عبر المشاريع والبيان المجمع لإجماليات المشاريع والإجمالي الكلي.",
            )

            if _xl_dl_clicked:
                import base64 as _b64_xl
                import streamlit.components.v1 as _st_comp_xl

                _b_nonce = int(time.time() * 1000)
                # Stage 1 (Frame 1): Show centered green banner FIRST before building workbook or sleeping
                _xl_banner_slot.markdown(
                    _compact_html(f"""
                    <style>
                    #ecp-running-man-overlay,
                    div[data-testid="stStatusWidget"],
                    div[data-testid="stStatusWidget"]:has(svg),
                    div[data-testid="stStatusWidget"]:has(button),
                    div[data-testid="stStatusWidget"]:not(:empty) {{
                        display: none !important;
                        visibility: hidden !important;
                        opacity: 0 !important;
                    }}
                    .m16-xl-center-banner-{_b_nonce} {{
                        position: fixed !important;
                        top: 50% !important;
                        left: 50% !important;
                        transform: translate(-50%, -50%) !important;
                        z-index: 99999999 !important;
                        background: linear-gradient(135deg, #157347 0%, #198754 100%) !important;
                        color: #ffffff !important;
                        border: 2px solid #86efac !important;
                        border-radius: 12px !important;
                        padding: 18px 30px !important;
                        font-size: 19px !important;
                        font-weight: 600 !important;
                        line-height: 1.55 !important;
                        text-align: center !important;
                        direction: rtl !important;
                        box-shadow: 0 14px 36px rgba(0, 0, 0, 0.45), 0 0 22px rgba(25, 135, 84, 0.45) !important;
                        max-width: min(92vw, 620px) !important;
                        pointer-events: none !important;
                    }}
                    </style>
                    <div class="m16-xl-center-banner-{_b_nonce}" data-m16-xl-banner="1" dir="rtl" role="status" aria-live="polite">
                        ✅ جاري تحميل ملف الإكسيل قابل للتعديل والحصر للتكلفة ديناميكياً...
                    </div>
                    """),
                    unsafe_allow_html=True,
                )
                _t0_xl_banner = time.time()
                excel_bytes = build_integrated_boq_excel_bytes(live_result)
                _rem_wait = 2.0 - (time.time() - _t0_xl_banner)
                if _rem_wait > 0:
                    time.sleep(_rem_wait)

                # Stage 2: Auto-trigger browser Save As / Open download once (guarded by unique nonce) & clear banner
                _xl_b64_str = _b64_xl.b64encode(excel_bytes).decode("ascii")
                _xl_fn_js = json.dumps(str(excel_filename), ensure_ascii=False)
                _st_comp_xl.html(
                    f"""
                    <script>
                    (function() {{
                        try {{
                            var pWin = window.parent || window;
                            var nonceKey = "m16_xl_dl_{_b_nonce}";
                            pWin.__m16XlDlFired = pWin.__m16XlDlFired || {{}};
                            if (pWin.__m16XlDlFired[nonceKey]) return;
                            pWin.__m16XlDlFired[nonceKey] = true;
                            pWin.__ecpSuppressLoadingUntil = 0;
                            try {{
                                if (pWin.document && pWin.document.body) {{
                                    pWin.document.body.classList.remove('ecp-xl-export-active');
                                }}
                            }} catch (eCls) {{}}

                            var b64 = "{_xl_b64_str}";
                            var binStr = atob(b64);
                            var len = binStr.length;
                            var bytes = new Uint8Array(len);
                            for (var i = 0; i < len; i++) {{
                                bytes[i] = binStr.charCodeAt(i);
                            }}
                            var blob = new Blob([bytes], {{
                                type: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
                            }});
                            var url = (pWin.URL || URL).createObjectURL(blob);
                            var targetDoc = (pWin.document && pWin.document.body) ? pWin.document : document;
                            var a = targetDoc.createElement("a");
                            a.href = url;
                            a.download = {_xl_fn_js};
                            a.style.display = "none";
                            targetDoc.body.appendChild(a);
                            a.click();
                            setTimeout(function() {{
                                try {{ targetDoc.body.removeChild(a); }} catch (e1) {{}}
                                try {{ (pWin.URL || URL).revokeObjectURL(url); }} catch (e2) {{}}
                            }}, 1500);
                        }} catch (err) {{}}
                    }})();
                    </script>
                    """,
                    height=0,
                    width=0,
                )
                _xl_banner_slot.empty()
