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
from modules.iframe_helper import render_html_iframe


# ═══════════════════════════════════════════════════════════════════════════════
#  1. CONSTANTS & UNIFIED SCHEMA DEFINITIONS
# ═══════════════════════════════════════════════════════════════════════════════

CAT_MOD1 = "أعمال تحت الأرض والهيكل الخرساني (Module 1)"
CAT_MOD15 = "أعمال المباني والتشطيبات (Module 15)"
NONE_OPTION = "بدون / None"

COL_SEQ = "م / Item No."
COL_CAT = "القسم / المرحلة (Category)"
COL_ITEM = "البند (Item)"
COL_DESC = "توصيف البند (Description)"
COL_UNIT = "الوحدة (Unit)"
COL_QTY = "الكمية الإجمالية (Quantity)"
COL_PRICE = "سعر الوحدة (ج.م)"
COL_TOTAL = "إجمالي التكلفة (ج.م)"

UNIFIED_BOQ_COLUMNS: List[str] = [
    COL_SEQ,
    COL_ITEM,
    COL_DESC,
    COL_UNIT,
    COL_QTY,
    COL_PRICE,
    COL_TOTAL,
]

INTEGRATED_BOQ_COLUMNS: List[str] = [
    COL_SEQ,
    COL_CAT,
    COL_ITEM,
    COL_DESC,
    COL_UNIT,
    COL_QTY,
    COL_PRICE,
    COL_TOTAL,
]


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

def normalize_rows_to_boq_df(rows: Any) -> pd.DataFrame:
    """
    تحويل أي تمثيل لصفوف المقايسة (من Module 1 أو Module 15 أو سجلات محفوظة)
    إلى DataFrame قياسي موحد الأعمدة (UNIFIED_BOQ_COLUMNS) مع استبعاد صف الإجمالي.
    """
    if isinstance(rows, pd.DataFrame):
        if rows.empty:
            return pd.DataFrame(columns=UNIFIED_BOQ_COLUMNS)
        records_in = rows.to_dict(orient="records")
    elif isinstance(rows, list):
        records_in = rows
    else:
        return pd.DataFrame(columns=UNIFIED_BOQ_COLUMNS)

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
            or r.get("clean_name")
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
        desc = str(
            r.get(COL_DESC)
            or r.get("desc")
            or r.get("description")
            or r.get("توصيف البند")
            or r.get("details")
            or ""
        ).strip()
        if not desc:
            desc = "توريد وتركيب وتنفيذ البند طبقاً للمواصفات الفنية وأصول الصناعة المعتمدة والكود المصري."

        unit = str(r.get(COL_UNIT) or r.get("unit") or r.get("الوحدة (Unit)") or r.get("الوحدة") or "م² (m²)").strip()

        if COL_QTY in r:
            qty_val = _parse_num(r.get(COL_QTY), 0.0)
        elif "tot_qty_num" in r:
            qty_val = _parse_num(r.get("tot_qty_num"), 0.0)
        elif "tot_q" in r:
            qty_val = _parse_num(r.get("tot_q"), 0.0)
        else:
            qty_val = _parse_num(r.get("tot_qty"), 0.0)

        if COL_PRICE in r:
            u_price = _parse_num(r.get(COL_PRICE), 0.0)
        elif "u_price" in r:
            u_price = _parse_num(r.get("u_price"), 0.0)
        elif "unit_price_num" in r:
            u_price = _parse_num(r.get("unit_price_num"), 0.0)
        else:
            u_price = _parse_num(r.get("unit_price"), 0.0)

        if COL_TOTAL in r:
            tot_cost = _parse_num(r.get(COL_TOTAL), round(qty_val * u_price, 2))
        elif "tot_cost_num" in r:
            tot_cost = _parse_num(r.get("tot_cost_num"), round(qty_val * u_price, 2))
        elif "tot_cost" in r:
            tot_cost = _parse_num(r.get("tot_cost"), round(qty_val * u_price, 2))
        else:
            tot_cost = round(qty_val * u_price, 2)

        std_rows.append({
            COL_SEQ: seq_counter,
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
    payload = df[[COL_ITEM, COL_DESC, COL_UNIT, COL_QTY, COL_PRICE, COL_TOTAL]].to_dict(orient="records")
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


def save_mod1_project_boq(
    project_name: str,
    rows_data: Any,
    updated_at_override: Optional[str] = None,
    persist_disk: bool = True,
) -> pd.DataFrame:
    """
    حفظ جدول الحصر والتكلفة النهائي لـ Module 1 في:
      st.session_state["mod1_projects"][project_name] = {"boq_df": df, "updated_at": timestamp}
    وفي ملف التخزين المحلي للمشاريع (profiles.json).
    """
    if not project_name:
        return pd.DataFrame(columns=UNIFIED_BOQ_COLUMNS)

    df = normalize_rows_to_boq_df(rows_data)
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

    mod1_reg[project_name] = {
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

    df = normalize_rows_to_boq_df(rows_data)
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

    sidewalk_area_m2 = ((bldg_perim_m * cw_sidewalk_w_m) + (4.0 * (cw_sidewalk_w_m ** 2))) if cw_sidewalk_w_m > 0.0 else 0.0
    pc_ground_area_m2 = bldg_footprint_m2 + (sidewalk_area_m2 if cw_pc_ground_incl_sidewalk else 0.0)
    v_pc_ground_slab = pc_ground_area_m2 * (cw_t_pc_ground_slab_cm / 100.0)
    rc_ground_area_m2 = bldg_footprint_m2 + (sidewalk_area_m2 if cw_rc_ground_incl_sidewalk else 0.0)
    v_rc_ground_slab = rc_ground_area_m2 * (cw_t_rc_ground_slab_cm / 100.0)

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

    v_cols_conc = col_plan_area_1f * cw_col_h_from_ftg_m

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

    # Unit prices
    price_excavation = float(_get_prefixed_val(pdata, prefix, "cw_rate_excavation", 85.0))
    price_backfill = float(_get_prefixed_val(pdata, prefix, "cw_rate_backfill", 120.0))
    price_pc = float(_get_prefixed_val(pdata, prefix, "cw_rate_pc", 2200.0))
    price_pc_gslab = float(_get_prefixed_val(pdata, prefix, "cw_rate_pc_ground_slab", 2200.0))
    price_rc_gslab = float(_get_prefixed_val(pdata, prefix, "cw_rate_rc_ground_slab", 4400.0))
    price_ftgs_gb = float(_get_prefixed_val(pdata, prefix, "cw_rate_ftgs_gb", 4400.0))
    price_slabs_beams = float(_get_prefixed_val(pdata, prefix, "cw_rate_slabs_beams", 4500.0))
    price_cols = float(_get_prefixed_val(pdata, prefix, "cw_rate_cols", 4800.0))
    price_bricks = float(_get_prefixed_val(pdata, prefix, "cw_rate_bricks", 2.5))
    price_damp = float(_get_prefixed_val(pdata, prefix, "cw_rate_damp_proof", 95.0))

    pc_gslab_name = (
        "4- خرسانة عادية بكامل المبنى والرصيف الخارجي"
        if cw_pc_ground_incl_sidewalk
        else "4- خرسانة عادية بكامل المبنى (بدون الرصيف الخارجي)"
    )
    rc_gslab_name = (
        "5- خرسانة مسلحة بكامل المبنى والرصيف الخارجي"
        if cw_rc_ground_incl_sidewalk
        else "5- خرسانة مسلحة بكامل المبنى (بدون الرصيف الخارجي)"
    )

    basic_specs = [
        ("auto_excavation", "item_excavation", "1- الحفر بحجم القواعد في اي نوع تربة", round(v_ftgs_exc_by_vol, 2), "م³ (m³)", price_excavation),
        ("auto_5", "item_5", "2- اجمالي الردم (ردم فوق سطح الارض + ردم اسفل سطح الارض)", round(v_backfill_sub + v_backfill_above, 2), "م³ (m³)", price_backfill),
        ("auto_4", "item_4", "3- اجمالي الخرسانة العادية (اسفل القواعد المسلحة + اسفل السملات + اسفل بلاطة الارضية السلحة) واي خرسانة عادية اخري", round(v_pc_ftg_floor + v_pc_gb + v_rc_floor, 2), "م³ (m³)", price_pc),
        ("auto_pc_ground_slab", "item_pc_ground_slab", pc_gslab_name, round(v_pc_ground_slab, 2), "م³ (m³)", price_pc_gslab),
        ("auto_rc_ground_slab", "item_rc_ground_slab", rc_gslab_name, round(v_rc_ground_slab, 2), "م³ (m³)", price_rc_gslab),
        ("auto_3", "item_3", "6- اجمالي خرسانة مسحة للقواعد والسملات (قواعد + سملات + شدادات + قواعد مشتركة)", round(v_ftgs_rc + v_gb_conc, 2), "م³ (m³)", price_ftgs_gb),
        ("auto_1", "item_1", "7- اجمالي خرسانه مسلحة للسقف والكمرات (سقف + كمرات)", round(v_slabs_conc + v_beams_conc, 2), "م³ (m³)", price_slabs_beams),
        ("auto_2", "item_2", "8- اجمالي خرسانة مسلحة الاعمدة", round(v_cols_conc, 2), "م³ (m³)", price_cols),
        ("auto_6", "item_6", "9- الطوب الاسمنتي (قصة الرديم)", n_bricks_total, "طوبة (Brick)", price_bricks),
        ("auto_9", "item_9", "10- اجمالي عزل الرطوبة للقواعد المسلحة للسملات والقواعد المسلحة وطوب قصة الرديم", round(area_damp_proof_m2, 2), "م² (m²)", price_damp),
    ]

    exc_ids = _get_prefixed_val(pdata, prefix, "cw_permanently_excluded_boq_ids", [])
    exc_set = set(exc_ids) if isinstance(exc_ids, list) else set()

    desc_dict = _get_prefixed_val(pdata, prefix, "cw_item_descriptions", {})
    if not isinstance(desc_dict, dict):
        desc_dict = {}

    rows_out: List[Dict[str, Any]] = []
    for item_id, desc_key, name, net_q, unit, u_price in basic_specs:
        if item_id in exc_set:
            continue
        tot_q = round(float(net_q) * cw_qty_factor, 2)
        tot_cost = round(tot_q * float(u_price), 2)
        saved_d = str(desc_dict.get(desc_key) or desc_dict.get(name) or CW_DEFAULT_BASIC_DESCRIPTIONS.get(desc_key, "")).strip()
        rows_out.append({
            "clean_name": _clean_item_title(name),
            "desc": saved_d,
            "unit": unit,
            "tot_qty_num": tot_q,
            "u_price": float(u_price),
            "tot_cost_num": tot_cost,
            "is_total": False,
        })

    manual_raw = _get_prefixed_val(pdata, prefix, "cw_manual_boq_items", [])
    if isinstance(manual_raw, list):
        for m_pos, m_obj in enumerate(manual_raw):
            if not isinstance(m_obj, dict):
                continue
            m_uid = str(m_obj.get("uid", f"pos_{m_pos}")).strip() or f"pos_{m_pos}"
            item_id = f"manual_{m_uid}"
            if item_id in exc_set:
                continue
            raw_n = str(m_obj.get("name", f"بند يدوي {11 + m_pos}")).strip()
            net_q = round(float(m_obj.get("net_qty", 0.0) or 0.0), 2)
            unit = str(m_obj.get("unit", "م² (m²)")).strip() or "م² (m²)"
            u_price = round(float(m_obj.get("unit_price", 0.0) or 0.0), 2)
            tot_q = round(net_q * cw_qty_factor, 2)
            tot_cost = round(tot_q * u_price, 2)
            saved_d = str(
                desc_dict.get(item_id)
                or m_obj.get("description")
                or "توريد وتركيب وتنفيذ البند طبقاً للمواصفات الفنية وأصول الصناعة المعتمدة واشتراطات المهندس المشرف."
            ).strip()
            rows_out.append({
                "clean_name": f"{raw_n} (إدخال يدوي)",
                "desc": saved_d,
                "unit": unit,
                "tot_qty_num": tot_q,
                "u_price": u_price,
                "tot_cost_num": tot_cost,
                "is_total": False,
            })

    return normalize_rows_to_boq_df(rows_out)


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
    # (Exclude Agreement & W.O widget/state keys which now live in Module 16)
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


def hydrate_all_projects_boq_registries() -> Tuple[Dict[str, Dict[str, Any]], Dict[str, Dict[str, Any]]]:
    """
    مزامنة وتجهيز قواميس المشاريع:
      - st.session_state["mod1_projects"][project_name] = {"boq_df": df, "updated_at": timestamp}
      - st.session_state["mod15_projects"][project_name] = {"boq_df": df, "updated_at": timestamp}
    لكافة المشاريع المحفوظة والمحسوبة في النظام.
    """
    mod1_reg: Dict[str, Dict[str, Any]] = st.session_state.setdefault("mod1_projects", {})
    mod15_reg: Dict[str, Dict[str, Any]] = st.session_state.setdefault("mod15_projects", {})

    all_projects = S.get_all_projects()
    all_mod_indices = [m["idx"] for m in S.ALL_MODULES]

    # Prune deleted projects from memory registries
    for stale_k in [k for k in list(mod1_reg.keys()) if k not in all_projects]:
        mod1_reg.pop(stale_k, None)
    for stale_k in [k for k in list(mod15_reg.keys()) if k not in all_projects]:
        mod15_reg.pop(stale_k, None)

    for pname, pinfo in all_projects.items():
        if not isinstance(pinfo, dict):
            continue
        pdata = pinfo.get("data", {})
        if not isinstance(pdata, dict):
            continue

        trash = pdata.get("deleted_modules_trash", {})
        deleted_idxs = {int(k) for k in trash.keys() if str(k).isdigit()} if isinstance(trash, dict) else set()
        enabled_raw = pdata.get("enabled_modules")
        if isinstance(enabled_raw, list) and len(enabled_raw) > 0:
            enabled_set = {int(x) for x in enabled_raw if str(x).isdigit()} - deleted_idxs
        else:
            enabled_set = set(all_mod_indices) - deleted_idxs

        proj_ts = str(pinfo.get("updated_at") or pinfo.get("last_used_at") or pinfo.get("created_at") or _now_ts())

        # ── 1. Module 1 Projects (idx 0) ──
        has_mod1 = (0 in enabled_set) or ("mod1_boq_saved" in pdata)
        if has_mod1:
            mem_entry = mod1_reg.get(pname)
            disk_saved = pdata.get("mod1_boq_saved")
            if isinstance(mem_entry, dict) and isinstance(mem_entry.get("boq_df"), pd.DataFrame) and len(mem_entry["boq_df"]) > 0:
                pass  # Already live in session_state
            elif isinstance(disk_saved, dict) and isinstance(disk_saved.get("records"), list) and len(disk_saved["records"]) > 0:
                df_disk = normalize_rows_to_boq_df(disk_saved["records"])
                ts_disk = str(disk_saved.get("updated_at") or proj_ts)
                mod1_reg[pname] = {
                    "boq_df": df_disk,
                    "updated_at": ts_disk,
                    "_sig": str(disk_saved.get("sig") or _compute_df_signature(df_disk)),
                }
            else:
                df_calc = _compute_mod1_boq_from_saved_project_data(pname, pdata)
                save_mod1_project_boq(pname, df_calc, updated_at_override=proj_ts, persist_disk=True)

        # ── 2. Module 15 Projects (idx 14) ──
        has_mod15 = (14 in enabled_set) or ("mod15_boq_saved" in pdata)
        if has_mod15:
            mem_entry15 = mod15_reg.get(pname)
            disk_saved15 = pdata.get("mod15_boq_saved")
            if isinstance(mem_entry15, dict) and isinstance(mem_entry15.get("boq_df"), pd.DataFrame):
                pass  # Already live in session_state
            elif isinstance(disk_saved15, dict) and isinstance(disk_saved15.get("records"), list):
                df_disk15 = normalize_rows_to_boq_df(disk_saved15["records"])
                ts_disk15 = str(disk_saved15.get("updated_at") or proj_ts)
                mod15_reg[pname] = {
                    "boq_df": df_disk15,
                    "updated_at": ts_disk15,
                    "_sig": str(disk_saved15.get("sig") or _compute_df_signature(df_disk15)),
                }
            else:
                df_calc15 = _compute_mod15_boq_from_saved_project_data(pname, pdata)
                save_mod15_project_boq(pname, df_calc15, updated_at_override=proj_ts, persist_disk=True)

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


def merge_integrated_boq(
    master_project_name: str,
    mod1_project_name: str,
    mod15_project_name: str,
    mod1_reg: Dict[str, Dict[str, Any]],
    mod15_reg: Dict[str, Dict[str, Any]],
) -> Dict[str, Any]:
    """
    دمج جداول الحصر والتكلفة باستخدام pd.concat مع إضافة عمود «القسم / المرحلة (Category)»
    وإعادة ترقيم عمود التسلسل «م / Item No.» بشكل متتابع (1..N).
    """
    frames_to_concat: List[pd.DataFrame] = []

    df_mod1_clean = pd.DataFrame(columns=UNIFIED_BOQ_COLUMNS)
    mod1_ts = "—"
    if mod1_project_name and mod1_project_name != NONE_OPTION and mod1_project_name in mod1_reg:
        entry1 = mod1_reg[mod1_project_name]
        df_mod1_clean = normalize_rows_to_boq_df(entry1.get("boq_df")).copy()
        mod1_ts = str(entry1.get("updated_at") or "—")
        if not df_mod1_clean.empty:
            df1_cat = df_mod1_clean.copy()
            df1_cat[COL_CAT] = CAT_MOD1
            frames_to_concat.append(df1_cat[INTEGRATED_BOQ_COLUMNS])

    df_mod15_clean = pd.DataFrame(columns=UNIFIED_BOQ_COLUMNS)
    mod15_ts = "—"
    if mod15_project_name and mod15_project_name != NONE_OPTION and mod15_project_name in mod15_reg:
        entry15 = mod15_reg[mod15_project_name]
        df_mod15_clean = normalize_rows_to_boq_df(entry15.get("boq_df")).copy()
        mod15_ts = str(entry15.get("updated_at") or "—")
        if not df_mod15_clean.empty:
            df15_cat = df_mod15_clean.copy()
            df15_cat[COL_CAT] = CAT_MOD15
            frames_to_concat.append(df15_cat[INTEGRATED_BOQ_COLUMNS])

    if frames_to_concat:
        integrated_df = pd.concat(frames_to_concat, ignore_index=True)
        integrated_df[COL_SEQ] = list(range(1, len(integrated_df) + 1))
        integrated_df = integrated_df[INTEGRATED_BOQ_COLUMNS]
    else:
        integrated_df = pd.DataFrame(columns=INTEGRATED_BOQ_COLUMNS)

    # Re-ensure clean sequential numbering on individual breakdown DataFrames as well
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

    clean_master = (master_project_name or "").strip() or "Master Project - Integrated BOQ"

    return {
        "master_project_name": clean_master,
        "generated_at": _now_ts(),
        "mod1_project": mod1_project_name if mod1_project_name != NONE_OPTION else None,
        "mod15_project": mod15_project_name if mod15_project_name != NONE_OPTION else None,
        "mod1_updated_at": mod1_ts,
        "mod15_updated_at": mod15_ts,
        "mod1_count": int(len(df_mod1_clean)),
        "mod15_count": int(len(df_mod15_clean)),
        "total_count": int(len(integrated_df)),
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
    """تنسيق اسم ملف الـ Excel ليكون بصيغة {Master_Project_Name}_Integrated_BOQ.xlsx."""
    raw = (master_project_name or "").strip() or "Master_Project"
    safe = re.sub(r'[\\/:*?"<>|]+', "_", raw)
    safe = re.sub(r"\s+", "_", safe).strip("_- ")
    if not safe:
        safe = "Master_Project"
    # Avoid duplicating suffix if user already wrote "..._Integrated_BOQ"
    safe_stripped = re.sub(r"(?i)[_-]*integrated[_-]*boq$", "", safe).strip("_- ")
    base = safe_stripped if safe_stripped else safe
    return f"{base}_Integrated_BOQ.xlsx"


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

    # Shared Palette & Borders
    thin_border_side = Side(border_style="thin", color="CBD5E1")
    med_navy_side = Side(border_style="medium", color="1E3A8A")
    double_bottom_side = Side(border_style="double", color="065F46")

    cell_border = Border(left=thin_border_side, right=thin_border_side, top=thin_border_side, bottom=thin_border_side)
    header_border = Border(left=thin_border_side, right=thin_border_side, top=med_navy_side, bottom=med_navy_side)
    total_border = Border(left=thin_border_side, right=thin_border_side, top=thin_border_side, bottom=double_bottom_side)

    title_fill = PatternFill(start_color="0F172A", end_color="0F172A", fill_type="solid")
    sub_banner_fill = PatternFill(start_color="1E293B", end_color="1E293B", fill_type="solid")
    hdr_fill = PatternFill(start_color="1E3A8A", end_color="1E3A8A", fill_type="solid")
    mod1_section_fill = PatternFill(start_color="0369A1", end_color="0369A1", fill_type="solid")
    mod15_section_fill = PatternFill(start_color="C2410C", end_color="C2410C", fill_type="solid")
    mod1_row_fill = PatternFill(start_color="F0F9FF", end_color="F0F9FF", fill_type="solid")
    mod15_row_fill = PatternFill(start_color="FFF7ED", end_color="FFF7ED", fill_type="solid")
    subtotal_fill = PatternFill(start_color="E2E8F0", end_color="E2E8F0", fill_type="solid")
    grand_fill = PatternFill(start_color="D1FAE5", end_color="D1FAE5", fill_type="solid")

    title_font = Font(name="Calibri", size=14, bold=True, color="F8FAFC")
    sub_banner_font = Font(name="Calibri", size=10, bold=True, color="BAE6FD")
    hdr_font = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
    section_font = Font(name="Calibri", size=12, bold=True, color="FFFFFF")
    body_font = Font(name="Calibri", size=10, bold=False, color="0F172A")
    body_bold_font = Font(name="Calibri", size=10, bold=True, color="0F172A")
    mod1_cat_font = Font(name="Calibri", size=10, bold=True, color="0369A1")
    mod15_cat_font = Font(name="Calibri", size=10, bold=True, color="C2410C")
    subtotal_font = Font(name="Calibri", size=11, bold=True, color="1E293B")
    grand_font = Font(name="Calibri", size=12, bold=True, color="065F46")

    align_center = Alignment(horizontal="center", vertical="center", wrap_text=True)
    align_right = Alignment(horizontal="right", vertical="center", wrap_text=True)

    # ══════════════════════════════════════════════════════════════════════
    #  SHEET 1: Summary
    # ══════════════════════════════════════════════════════════════════════
    ws1 = wb.active
    ws1.title = "Summary"
    ws1.views.sheetView[0].rightToLeft = True

    ws1.merge_cells("A1:G1")
    ws1["A1"] = f"📑 المقايسة الهندسية التجميعية والتكلفة التقديرية — {master_name}"
    ws1["A1"].fill = title_fill
    ws1["A1"].font = title_font
    ws1["A1"].alignment = align_center
    ws1.row_dimensions[1].height = 36

    ws1.merge_cells("A2:G2")
    ws1["A2"] = f"تاريخ التجميع: {gen_at}   │   مصدر Module 1: {mod1_proj}   │   مصدر Module 15: {mod15_proj}"
    ws1["A2"].fill = sub_banner_fill
    ws1["A2"].font = sub_banner_font
    ws1["A2"].alignment = align_center
    ws1.row_dimensions[2].height = 24

    ws1.append([])  # Row 3 spacer
    ws1.row_dimensions[3].height = 10

    sum_headers = [
        "م (No.)",
        "القسم / المرحلة (Category)",
        "المشروع المصدر (Source Project)",
        "عدد البنود (Items Count)",
        "إجمالي التكلفة (ج.م)",
        "النسبة المئوية من المشروع (%)",
        "آخر تحديث للمصدر (Last Updated)",
    ]
    ws1.append(sum_headers)  # Row 4
    ws1.row_dimensions[4].height = 30
    for c_idx in range(1, 8):
        cell = ws1.cell(row=4, column=c_idx)
        cell.fill = hdr_fill
        cell.font = hdr_font
        cell.border = header_border
        cell.alignment = align_center

    summary_data_rows = [
        (1, CAT_MOD1, mod1_proj, mod1_cnt, mod1_cost, mod1_pct / 100.0, mod1_ts, mod1_row_fill, mod1_cat_font),
        (2, CAT_MOD15, mod15_proj, mod15_cnt, mod15_cost, mod15_pct / 100.0, mod15_ts, mod15_row_fill, mod15_cat_font),
    ]
    for seq_i, cat_lbl, src_p, cnt_v, cost_v, pct_ratio, ts_v, r_fill, c_font in summary_data_rows:
        ws1.append([seq_i, cat_lbl, src_p, cnt_v, cost_v, pct_ratio, ts_v])
        r_num = ws1.max_row
        ws1.row_dimensions[r_num].height = 28
        for c_idx in range(1, 8):
            c = ws1.cell(row=r_num, column=c_idx)
            c.fill = r_fill
            c.border = cell_border
            c.font = c_font if c_idx == 2 else (body_bold_font if c_idx in (5, 6) else body_font)
            c.alignment = align_right if c_idx in (2, 3) else align_center
            if c_idx == 5:
                c.number_format = "#,##0.00"
            elif c_idx == 6:
                c.number_format = "0.00%"

    # Grand Total Summary Row
    total_pct_ratio = 1.0 if grand_cost > 0 else 0.0
    ws1.append([
        "💰",
        "التكلفة الإجمالية الكلية للمشروع (Grand Total Cost)",
        master_name,
        tot_cnt,
        grand_cost,
        total_pct_ratio,
        gen_at,
    ])
    gt_row1 = ws1.max_row
    ws1.row_dimensions[gt_row1].height = 32
    for c_idx in range(1, 8):
        c = ws1.cell(row=gt_row1, column=c_idx)
        c.fill = grand_fill
        c.font = grand_font
        c.border = total_border
        c.alignment = align_right if c_idx in (2, 3) else align_center
        if c_idx == 5:
            c.number_format = "#,##0.00"
        elif c_idx == 6:
            c.number_format = "0.00%"

    sum_widths = [10, 44, 32, 20, 24, 26, 24]
    for idx_w, w_val in enumerate(sum_widths, start=1):
        ws1.column_dimensions[get_column_letter(idx_w)].width = w_val

    # ══════════════════════════════════════════════════════════════════════
    #  SHEET 2: Integrated BOQ
    # ══════════════════════════════════════════════════════════════════════
    ws2 = wb.create_sheet(title="Integrated BOQ")
    ws2.views.sheetView[0].rightToLeft = True

    ws2.merge_cells("A1:H1")
    ws2["A1"] = f"📊 الجدول التجميعي الشامل لحصر الكميات والتكاليف (Integrated BOQ) — {master_name}"
    ws2["A1"].fill = title_fill
    ws2["A1"].font = title_font
    ws2["A1"].alignment = align_center
    ws2.row_dimensions[1].height = 34

    ws2.merge_cells("A2:H2")
    ws2["A2"] = f"إجمالي عدد البنود المدمجة: {tot_cnt} بند   │   الإجمالي العام للمشروع: {grand_cost:,.2f} ج.م (EGP)"
    ws2["A2"].fill = sub_banner_fill
    ws2["A2"].font = sub_banner_font
    ws2["A2"].alignment = align_center
    ws2.row_dimensions[2].height = 23

    ws2.append(INTEGRATED_BOQ_COLUMNS)  # Row 3
    ws2.row_dimensions[3].height = 30
    for c_idx in range(1, 9):
        c = ws2.cell(row=3, column=c_idx)
        c.fill = hdr_fill
        c.font = hdr_font
        c.border = header_border
        c.alignment = align_center

    for _, row in integrated_df.iterrows():
        cat_val = str(row[COL_CAT])
        is_m1 = (cat_val == CAT_MOD1)
        desc_str = str(row[COL_DESC] or "")
        ws2.append([
            int(row[COL_SEQ]),
            cat_val,
            str(row[COL_ITEM]),
            desc_str,
            str(row[COL_UNIT]),
            float(row[COL_QTY]),
            float(row[COL_PRICE]),
            float(row[COL_TOTAL]),
        ])
        rn = ws2.max_row
        est_lines = max(1, math.ceil(len(desc_str) / 68.0))
        ws2.row_dimensions[rn].height = max(24, min(78, est_lines * 18 + 8))
        r_fill = mod1_row_fill if is_m1 else mod15_row_fill
        cat_f = mod1_cat_font if is_m1 else mod15_cat_font
        for c_idx in range(1, 9):
            c = ws2.cell(row=rn, column=c_idx)
            c.fill = r_fill
            c.border = cell_border
            if c_idx == 2:
                c.font = cat_f
                c.alignment = align_right
            elif c_idx in (3, 4):
                c.font = body_bold_font if c_idx == 3 else body_font
                c.alignment = align_right
            elif c_idx == 8:
                c.font = body_bold_font
                c.alignment = align_center
                c.number_format = "#,##0.00"
            elif c_idx in (6, 7):
                c.font = body_font
                c.alignment = align_center
                c.number_format = "#,##0.00"
            else:
                c.font = body_bold_font if c_idx == 1 else body_font
                c.alignment = align_center

    ws2.append([
        "💰",
        "الإجمالي العام (Grand Total)",
        "التكلفة الإجمالية الكلية للمشروع (Grand Total Cost)",
        f"شامل أعمال الهيكل الخرساني والأساسات ({mod1_cost:,.2f} ج.م) + أعمال المباني والتشطيبات ({mod15_cost:,.2f} ج.م)",
        "ج.م (EGP)",
        "",
        "",
        grand_cost,
    ])
    gt_row2 = ws2.max_row
    ws2.row_dimensions[gt_row2].height = 32
    for c_idx in range(1, 9):
        c = ws2.cell(row=gt_row2, column=c_idx)
        c.fill = grand_fill
        c.font = grand_font
        c.border = total_border
        c.alignment = align_right if c_idx in (2, 3, 4) else align_center
        if c_idx == 8:
            c.number_format = "#,##0.00"

    int_widths = [12, 38, 38, 65, 15, 20, 18, 22]
    for idx_w, w_val in enumerate(int_widths, start=1):
        ws2.column_dimensions[get_column_letter(idx_w)].width = w_val

    # ══════════════════════════════════════════════════════════════════════
    #  SHEET 3: Detailed Breakdown
    # ══════════════════════════════════════════════════════════════════════
    ws3 = wb.create_sheet(title="Detailed Breakdown")
    ws3.views.sheetView[0].rightToLeft = True

    ws3.merge_cells("A1:G1")
    ws3["A1"] = f"🔍 التفصيل الهندسي المستقل لبنود كل موديول (Detailed Breakdown) — {master_name}"
    ws3["A1"].fill = title_fill
    ws3["A1"].font = title_font
    ws3["A1"].alignment = align_center
    ws3.row_dimensions[1].height = 34

    def _write_module_breakdown_section(
        sec_title: str,
        sec_fill: PatternFill,
        row_tint_fill: PatternFill,
        df_sec: pd.DataFrame,
        subtotal_label: str,
        subtotal_val: float,
        share_pct: float,
    ) -> None:
        ws3.append([])
        ws3.row_dimensions[ws3.max_row].height = 10

        sec_row_idx = ws3.max_row + 1
        ws3.append([sec_title, "", "", "", "", "", ""])
        ws3.merge_cells(start_row=sec_row_idx, start_column=1, end_row=sec_row_idx, end_column=7)
        ws3.row_dimensions[sec_row_idx].height = 28
        for c_i in range(1, 8):
            sc = ws3.cell(row=sec_row_idx, column=c_i)
            sc.fill = sec_fill
            sc.font = section_font
            sc.alignment = align_right
            sc.border = header_border

        ws3.append(UNIFIED_BOQ_COLUMNS)
        hdr_r = ws3.max_row
        ws3.row_dimensions[hdr_r].height = 28
        for c_i in range(1, 8):
            hc = ws3.cell(row=hdr_r, column=c_i)
            hc.fill = hdr_fill
            hc.font = hdr_font
            hc.border = header_border
            hc.alignment = align_center

        if df_sec.empty:
            ws3.append(["—", "لا توجد بنود مدرجة في هذا القسم", "—", "—", 0.0, 0.0, 0.0])
            er = ws3.max_row
            ws3.row_dimensions[er].height = 24
            for c_i in range(1, 8):
                ec = ws3.cell(row=er, column=c_i)
                ec.font = body_font
                ec.border = cell_border
                ec.alignment = align_center
        else:
            for _, r_sec in df_sec.iterrows():
                d_txt = str(r_sec[COL_DESC] or "")
                ws3.append([
                    int(r_sec[COL_SEQ]),
                    str(r_sec[COL_ITEM]),
                    d_txt,
                    str(r_sec[COL_UNIT]),
                    float(r_sec[COL_QTY]),
                    float(r_sec[COL_PRICE]),
                    float(r_sec[COL_TOTAL]),
                ])
                rr = ws3.max_row
                est_l = max(1, math.ceil(len(d_txt) / 68.0))
                ws3.row_dimensions[rr].height = max(24, min(78, est_l * 18 + 8))
                for c_i in range(1, 8):
                    dc = ws3.cell(row=rr, column=c_i)
                    dc.fill = row_tint_fill
                    dc.border = cell_border
                    if c_i in (2, 3):
                        dc.font = body_bold_font if c_i == 2 else body_font
                        dc.alignment = align_right
                    elif c_i in (5, 6, 7):
                        dc.font = body_bold_font if c_i == 7 else body_font
                        dc.alignment = align_center
                        dc.number_format = "#,##0.00"
                    else:
                        dc.font = body_bold_font if c_i == 1 else body_font
                        dc.alignment = align_center

        ws3.append([
            "∑",
            subtotal_label,
            f"نسبة القسم من إجمالي المشروع: {share_pct:.2f}%   │   عدد البنود: {len(df_sec)}",
            "ج.م (EGP)",
            "",
            "",
            subtotal_val,
        ])
        sub_r = ws3.max_row
        ws3.row_dimensions[sub_r].height = 28
        for c_i in range(1, 8):
            sbc = ws3.cell(row=sub_r, column=c_i)
            sbc.fill = subtotal_fill
            sbc.font = subtotal_font
            sbc.border = header_border
            sbc.alignment = align_right if c_i in (2, 3) else align_center
            if c_i == 7:
                sbc.number_format = "#,##0.00"

    _write_module_breakdown_section(
        sec_title=f"🟦 أولاً: {CAT_MOD1} — المشروع المصدر: ({mod1_proj}) — آخر تحديث: {mod1_ts}",
        sec_fill=mod1_section_fill,
        row_tint_fill=mod1_row_fill,
        df_sec=mod1_df,
        subtotal_label="إجمالي أعمال تحت الأرض والهيكل الخرساني (Module 1 Subtotal)",
        subtotal_val=mod1_cost,
        share_pct=mod1_pct,
    )

    _write_module_breakdown_section(
        sec_title=f"🟠 ثانياً: {CAT_MOD15} — المشروع المصدر: ({mod15_proj}) — آخر تحديث: {mod15_ts}",
        sec_fill=mod15_section_fill,
        row_tint_fill=mod15_row_fill,
        df_sec=mod15_df,
        subtotal_label="إجمالي أعمال المباني والتشطيبات (Module 15 Subtotal)",
        subtotal_val=mod15_cost,
        share_pct=mod15_pct,
    )

    ws3.append([])
    ws3.row_dimensions[ws3.max_row].height = 10
    ws3.append([
        "🏆",
        "التكلفة الإجمالية الكلية للمشروع (Grand Total Cost)",
        f"مجموع (Module 1: {mod1_cost:,.2f} ج.م) + (Module 15: {mod15_cost:,.2f} ج.م)",
        "ج.م (EGP)",
        "",
        "",
        grand_cost,
    ])
    gt3 = ws3.max_row
    ws3.row_dimensions[gt3].height = 34
    for c_i in range(1, 8):
        gc = ws3.cell(row=gt3, column=c_i)
        gc.fill = grand_fill
        gc.font = grand_font
        gc.border = total_border
        gc.alignment = align_right if c_i in (2, 3) else align_center
        if c_i == 7:
            gc.number_format = "#,##0.00"

    det_widths = [12, 40, 68, 15, 20, 18, 22]
    for idx_w, w_val in enumerate(det_widths, start=1):
        ws3.column_dimensions[get_column_letter(idx_w)].width = w_val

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
) -> None:
    """عرض الجدول التجميعي التفاعلي بتنسيق هندسي متناسق (RTL) مع تحديث الإجمالي لحظياً."""
    rows_html_parts: List[str] = []
    if df_view.empty:
        rows_html_parts.append(
            """
            <tr>
                <td colspan="8" style="padding:22px; text-align:center; color:#94a3b8; font-weight:800; font-size:0.95rem;">
                    لا توجد بنود مطابقة لمعيار التصفية المحدد حالياً.
                </td>
            </tr>
            """
        )
    else:
        for idx_r, (_, r) in enumerate(df_view.iterrows()):
            seq_v = _html_mod.escape(str(r[COL_SEQ]))
            cat_v = str(r[COL_CAT])
            item_v = _html_mod.escape(str(r[COL_ITEM]))
            desc_v = _html_mod.escape(str(r[COL_DESC]))
            unit_v = _html_mod.escape(str(r[COL_UNIT]))
            qty_v = f"{float(r[COL_QTY]):,.2f}"
            price_v = f"{float(r[COL_PRICE]):,.2f}"
            tot_v = f"{float(r[COL_TOTAL]):,.2f}"

            is_m1 = (cat_v == CAT_MOD1)
            row_bg = "rgba(15, 23, 42, 0.92)" if idx_r % 2 == 0 else "rgba(30, 41, 59, 0.78)"
            if is_m1:
                cat_badge = (
                    '<span style="display:inline-block; background:rgba(2,132,199,0.22); color:#7dd3fc; '
                    'border:1px solid rgba(56,189,248,0.55); border-radius:6px; padding:3px 8px; '
                    'font-size:0.76rem; font-weight:800; line-height:1.35;">'
                    f'🟦 {_html_mod.escape(cat_v)}</span>'
                )
            else:
                cat_badge = (
                    '<span style="display:inline-block; background:rgba(234,88,12,0.22); color:#fdba74; '
                    'border:1px solid rgba(251,146,60,0.55); border-radius:6px; padding:3px 8px; '
                    'font-size:0.76rem; font-weight:800; line-height:1.35;">'
                    f'🟠 {_html_mod.escape(cat_v)}</span>'
                )

            rows_html_parts.append(
                f"""
                <tr style="background:{row_bg}; border-bottom:1px solid rgba(148,163,184,0.18);">
                    <td style="padding:8px 6px; text-align:center; font-weight:900; color:#f8fafc; border-left:1px solid rgba(148,163,184,0.18);">
                        <span style="background:rgba(56,189,248,0.16); border:1px solid rgba(56,189,248,0.4); border-radius:5px; padding:2px 7px; font-size:0.82rem;">{seq_v}</span>
                    </td>
                    <td style="padding:8px 8px; text-align:right; border-left:1px solid rgba(148,163,184,0.18);">{cat_badge}</td>
                    <td style="padding:8px 10px; text-align:right; font-weight:800; color:#f1f5f9; font-size:0.86rem; line-height:1.45; border-left:1px solid rgba(148,163,184,0.18);">{item_v}</td>
                    <td style="padding:8px 6px; text-align:center; font-weight:700; color:#cbd5e1; font-size:0.82rem; border-left:1px solid rgba(148,163,184,0.18);">{unit_v}</td>
                    <td style="padding:8px 6px; text-align:center; font-weight:800; color:#fde047; font-size:0.86rem; font-family:Consolas,monospace; border-left:1px solid rgba(148,163,184,0.18);">{qty_v}</td>
                    <td style="padding:8px 6px; text-align:center; font-weight:700; color:#93c5fd; font-size:0.84rem; font-family:Consolas,monospace; border-left:1px solid rgba(148,163,184,0.18);">{price_v}</td>
                    <td style="padding:8px 8px; text-align:center; font-weight:900; color:#34d399; font-size:0.88rem; font-family:Consolas,monospace; border-left:1px solid rgba(148,163,184,0.18);">{tot_v}</td>
                    <td style="padding:8px 10px; text-align:right; color:#cbd5e1; font-size:0.80rem; line-height:1.5;">{desc_v}</td>
                </tr>
                """
            )

    master_esc = _html_mod.escape(master_project_name)
    filter_esc = _html_mod.escape(filter_label)
    tot_fmt = f"{filtered_total_cost:,.2f}"
    tbody_joined = "".join(rows_html_parts)

    table_html = f"""
    <div dir="rtl" style="direction:rtl; border:2px solid #0284c7; border-radius:12px; overflow:hidden; background:#0f172a; box-shadow:0 8px 24px rgba(0,0,0,0.45); margin:8px 0 14px 0;">
        <div style="background:linear-gradient(135deg, #0b1329 0%, #1e3a8a 55%, #0f172a 100%); padding:12px 18px; border-bottom:2px solid #38bdf8; display:flex; flex-wrap:wrap; align-items:center; justify-content:space-between; gap:10px;">
            <div style="font-size:1.05rem; font-weight:900; color:#f8fafc;">
                📑 المقايسة الهندسية الموحدة: <span style="color:#fde047;">{master_esc}</span>
            </div>
            <div style="display:flex; align-items:center; gap:10px; flex-wrap:wrap;">
                <span style="background:rgba(56,189,248,0.18); color:#bae6fd; border:1px solid rgba(56,189,248,0.45); border-radius:8px; padding:3px 10px; font-size:0.80rem; font-weight:800;">
                    التصفية النشطة: {filter_esc} ({len(df_view)} بند)
                </span>
                <span style="background:rgba(16,185,129,0.22); color:#6ee7b7; border:1.5px solid #10b981; border-radius:8px; padding:3px 12px; font-size:0.86rem; font-weight:900;">
                    💰 الإجمالي المعروض: <span dir="ltr">{tot_fmt}</span> ج.م
                </span>
            </div>
        </div>
        <div style="overflow-x:auto; max-height:620px; overflow-y:auto;">
            <table style="width:100%; border-collapse:collapse; direction:rtl; font-family:'Segoe UI',Tahoma,sans-serif;">
                <thead>
                    <tr style="background:linear-gradient(180deg, #1e293b 0%, #0f172a 100%); border-bottom:2px solid #ea580c; position:sticky; top:0; z-index:2;">
                        <th style="width:5.5%; padding:10px 4px; text-align:center; color:#fb923c; font-size:0.80rem; font-weight:900; border-left:1px solid rgba(251,146,60,0.35);">م<br><span style="font-size:0.68rem; color:#fed7aa;">Item No.</span></th>
                        <th style="width:16.5%; padding:10px 6px; text-align:center; color:#fb923c; font-size:0.80rem; font-weight:900; border-left:1px solid rgba(251,146,60,0.35);">القسم / المرحلة<br><span style="font-size:0.68rem; color:#fed7aa;">(Category)</span></th>
                        <th style="width:19%; padding:10px 8px; text-align:center; color:#fb923c; font-size:0.80rem; font-weight:900; border-left:1px solid rgba(251,146,60,0.35);">البند<br><span style="font-size:0.68rem; color:#fed7aa;">(Item)</span></th>
                        <th style="width:7%; padding:10px 4px; text-align:center; color:#fb923c; font-size:0.80rem; font-weight:900; border-left:1px solid rgba(251,146,60,0.35);">الوحدة<br><span style="font-size:0.68rem; color:#fed7aa;">(Unit)</span></th>
                        <th style="width:8.5%; padding:10px 4px; text-align:center; color:#fb923c; font-size:0.80rem; font-weight:900; border-left:1px solid rgba(251,146,60,0.35);">الكمية<br><span style="font-size:0.68rem; color:#fed7aa;">الإجمالية</span></th>
                        <th style="width:8.5%; padding:10px 4px; text-align:center; color:#fb923c; font-size:0.80rem; font-weight:900; border-left:1px solid rgba(251,146,60,0.35);">سعر الوحدة<br><span style="font-size:0.68rem; color:#fed7aa;">(ج.م)</span></th>
                        <th style="width:10.5%; padding:10px 6px; text-align:center; color:#fb923c; font-size:0.80rem; font-weight:900; border-left:1px solid rgba(251,146,60,0.35);">إجمالي التكلفة<br><span style="font-size:0.68rem; color:#fed7aa;">(ج.م)</span></th>
                        <th style="width:24.5%; padding:10px 8px; text-align:center; color:#38bdf8; font-size:0.80rem; font-weight:900;">توصيف البند<br><span style="font-size:0.68rem; color:#bae6fd;">(Description)</span></th>
                    </tr>
                </thead>
                <tbody>
                    {tbody_joined}
                </tbody>
                <tfoot>
                    <tr style="background:linear-gradient(90deg, #064e3b 0%, #065f46 50%, #047857 100%); border-top:2.5px solid #34d399;">
                        <td style="padding:12px 6px; text-align:center; font-size:1.05rem;">💰</td>
                        <td colspan="3" style="padding:12px 12px; text-align:right; font-weight:900; color:#ecfdf5; font-size:0.95rem;">
                            إجمالي التكلفة للبنود المعروضة ({filter_esc})
                        </td>
                        <td colspan="2" style="padding:12px 6px; text-align:center; font-weight:800; color:#a7f3d0; font-size:0.85rem;">
                            {len(df_view)} بند معتمد
                        </td>
                        <td style="padding:12px 8px; text-align:center; font-weight:900; color:#fde047; font-size:1.02rem; font-family:Consolas,monospace;">
                            {tot_fmt}
                        </td>
                        <td style="padding:12px 10px; text-align:right; font-weight:700; color:#d1fae5; font-size:0.82rem;">
                            جنيه مصري (EGP) — يتحدث لحظياً حسب فلتر القسم
                        </td>
                    </tr>
                </tfoot>
            </table>
        </div>
    </div>
    """
    st.markdown(_compact_html(table_html), unsafe_allow_html=True)


def render_integrated_boq_module() -> None:
    """نقطة الدخول الرئيسية لعرض وتشغيل Module 16: Integrated Survey and Cost Estimated Table."""
    active_proj = S.get_active_project_name() or "Master Project"
    prefix = S.get_safe_profile_filename_prefix(active_proj)

    # 1. Hydrate registries from session_state & profiles.json
    mod1_reg, mod15_reg = hydrate_all_projects_boq_registries()

    mod1_names = list(mod1_reg.keys())
    mod15_names = list(mod15_reg.keys())

    mod1_options = [NONE_OPTION] + mod1_names
    mod15_options = [NONE_OPTION] + mod15_names

    # State keys scoped to active project so switching projects preserves clean state
    k_master_name = f"{prefix}m16_master_project_name"
    k_sel_m1 = f"{prefix}m16_sel_mod1_proj"
    k_sel_m15 = f"{prefix}m16_sel_mod15_proj"
    k_auto_match_badge = f"{prefix}m16_auto_match_info"
    k_result = f"{prefix}m16_generated_result"
    k_exp_open = f"{prefix}m16_outputs_is_open"
    k_exp_ver = f"{prefix}m16_outputs_exp_ver"
    k_needs_regen = f"{prefix}m16_needs_regen"
    k_gen_feedback = f"{prefix}m16_gen_feedback"

    if k_exp_ver not in st.session_state:
        st.session_state[k_exp_ver] = 0

    # Detect fresh entry into Module 16 (initial app load, returning from Projects Manager, or switching modules)
    entering_m16 = (k_sel_m1 not in st.session_state)
    if entering_m16:
        calc_m1 = S.cfg_val("m16_calc_mod1_proj", None)
        calc_m15 = S.cfg_val("m16_calc_mod15_proj", None)
        has_calc_flag = bool(S.cfg_val("m16_has_calculated", False))
        if not has_calc_flag and calc_m1 is None and calc_m15 is None:
            legacy_m1 = S.cfg_val("m16_sel_mod1_proj", "")
            legacy_m15 = S.cfg_val("m16_sel_mod15_proj", "")
            if legacy_m1 or legacy_m15:
                calc_m1 = legacy_m1
                calc_m15 = legacy_m15
                has_calc_flag = True

        has_valid_saved_calc = has_calc_flag and (
            (calc_m1 in mod1_options and calc_m1 != NONE_OPTION)
            or (calc_m15 in mod15_options and calc_m15 != NONE_OPTION)
        )

        if has_valid_saved_calc:
            eff_m1 = calc_m1 if calc_m1 in mod1_options else NONE_OPTION
            eff_m15 = calc_m15 if calc_m15 in mod15_options else NONE_OPTION
            saved_master = str(
                S.cfg_val("m16_calc_master_name", "") or S.cfg_val("m16_master_project_name", "")
            ).strip()
            eff_master = saved_master if saved_master else f"{active_proj} - Integrated BOQ"

            st.session_state[k_master_name] = eff_master
            st.session_state[k_sel_m1] = eff_m1
            st.session_state[k_sel_m15] = eff_m15
            st.session_state.pop(k_auto_match_badge, None)

            merged_init = merge_integrated_boq(
                master_project_name=eff_master,
                mod1_project_name=eff_m1,
                mod15_project_name=eff_m15,
                mod1_reg=mod1_reg,
                mod15_reg=mod15_reg,
            )
            saved_gen_ts = str(S.cfg_val("m16_calc_generated_at", "")).strip()
            if saved_gen_ts:
                merged_init["generated_at"] = saved_gen_ts

            st.session_state[k_result] = merged_init
            st.session_state[k_needs_regen] = False
            st.session_state[k_exp_open] = True
            st.session_state[k_exp_ver] = int(st.session_state.get(k_exp_ver, 0)) + 1
        else:
            saved_master = S.cfg_val("m16_master_project_name", "")
            st.session_state[k_master_name] = (
                str(saved_master).strip() if saved_master else f"{active_proj} - Integrated BOQ"
            )

            saved_m1 = S.cfg_val("m16_sel_mod1_proj", "")
            if saved_m1 in mod1_options:
                st.session_state[k_sel_m1] = saved_m1
            elif active_proj in mod1_names:
                st.session_state[k_sel_m1] = active_proj
            elif mod1_names:
                st.session_state[k_sel_m1] = mod1_names[0]
            else:
                st.session_state[k_sel_m1] = NONE_OPTION

            saved_m15 = S.cfg_val("m16_sel_mod15_proj", "")
            if saved_m15 in mod15_options:
                st.session_state[k_sel_m15] = saved_m15
            else:
                matched_init, mode_init = find_auto_matched_mod15_project(st.session_state[k_sel_m1], mod15_names)
                if matched_init != NONE_OPTION:
                    st.session_state[k_sel_m15] = matched_init
                    st.session_state[k_auto_match_badge] = (matched_init, mode_init)
                elif active_proj in mod15_names:
                    st.session_state[k_sel_m15] = active_proj
                else:
                    st.session_state[k_sel_m15] = NONE_OPTION

            st.session_state.pop(k_result, None)
            st.session_state[k_needs_regen] = False
            st.session_state[k_exp_open] = False
    else:
        if k_master_name not in st.session_state:
            saved_master = S.cfg_val("m16_master_project_name", "")
            st.session_state[k_master_name] = (
                str(saved_master).strip() if saved_master else f"{active_proj} - Integrated BOQ"
            )
        if st.session_state.get(k_sel_m1) not in mod1_options:
            st.session_state[k_sel_m1] = NONE_OPTION
        if st.session_state.get(k_sel_m15) not in mod15_options:
            st.session_state[k_sel_m15] = NONE_OPTION
        if k_exp_open not in st.session_state:
            st.session_state[k_exp_open] = False
        if k_needs_regen not in st.session_state:
            st.session_state[k_needs_regen] = False

    def _invalidate_outputs_on_source_change() -> None:
        st.session_state[k_needs_regen] = True
        st.session_state.pop(k_result, None)
        st.session_state[k_exp_open] = False
        st.session_state[k_exp_ver] = int(st.session_state.get(k_exp_ver, 0)) + 1

    def _on_mod1_selector_change() -> None:
        chosen_m1 = st.session_state.get(k_sel_m1, NONE_OPTION)
        if chosen_m1 and chosen_m1 != NONE_OPTION:
            matched_p, match_mode = find_auto_matched_mod15_project(chosen_m1, mod15_names)
            if matched_p != NONE_OPTION and matched_p in mod15_options:
                st.session_state[k_sel_m15] = matched_p
                st.session_state[k_auto_match_badge] = (matched_p, match_mode)
            else:
                st.session_state.pop(k_auto_match_badge, None)
        else:
            st.session_state.pop(k_auto_match_badge, None)
        _invalidate_outputs_on_source_change()

    def _on_mod15_selector_change() -> None:
        st.session_state.pop(k_auto_match_badge, None)
        _invalidate_outputs_on_source_change()

    def _on_master_name_change() -> None:
        S.cfg_set("m16_master_project_name", st.session_state.get(k_master_name, ""))

    def _on_generate_btn_click() -> None:
        cur_m1 = st.session_state.get(k_sel_m1, NONE_OPTION)
        cur_m15 = st.session_state.get(k_sel_m15, NONE_OPTION)
        cur_master = st.session_state.get(k_master_name, "")
        if cur_m1 == NONE_OPTION and cur_m15 == NONE_OPTION:
            st.session_state[k_gen_feedback] = ("warn_no_proj", None)
        elif not (cur_master or "").strip():
            st.session_state[k_gen_feedback] = ("warn_no_title", None)
        else:
            merged_res = merge_integrated_boq(
                master_project_name=cur_master,
                mod1_project_name=cur_m1,
                mod15_project_name=cur_m15,
                mod1_reg=mod1_reg,
                mod15_reg=mod15_reg,
            )
            st.session_state[k_result] = merged_res
            st.session_state[k_needs_regen] = False
            st.session_state[k_exp_open] = True
            st.session_state[k_exp_ver] = int(st.session_state.get(k_exp_ver, 0)) + 1
            S.cfg_set("m16_has_calculated", True)
            S.cfg_set("m16_calc_mod1_proj", cur_m1)
            S.cfg_set("m16_calc_mod15_proj", cur_m15)
            S.cfg_set("m16_calc_master_name", merged_res["master_project_name"])
            S.cfg_set("m16_calc_generated_at", merged_res["generated_at"])
            S.cfg_set("m16_master_project_name", merged_res["master_project_name"])
            S.cfg_set("m16_sel_mod1_proj", cur_m1)
            S.cfg_set("m16_sel_mod15_proj", cur_m15)
            S.save_settings()
            st.session_state[k_gen_feedback] = ("ok", merged_res)

    # Custom scoped styling for Module 16 action button (Green vs Red states) & cards
    st.markdown(
        _compact_html("""
        <style>
        div[class*="m16_btn_generate_green"] button {
            min-height: 48px !important;
            background: linear-gradient(135deg, #065f46 0%, #047857 50%, #059669 100%) !important;
            border: 2px solid #34d399 !important;
            border-radius: 10px !important;
            box-shadow: 0 6px 20px rgba(16, 185, 129, 0.38) !important;
            transition: all 0.2s ease-in-out !important;
        }
        div[class*="m16_btn_generate_green"] button:hover {
            background: linear-gradient(135deg, #047857 0%, #059669 50%, #10b981 100%) !important;
            border-color: #fde047 !important;
            box-shadow: 0 8px 26px rgba(52, 211, 153, 0.60) !important;
            transform: translateY(-1.5px) !important;
        }
        div[class*="m16_btn_generate_red"] button {
            min-height: 48px !important;
            background: linear-gradient(135deg, #7f1d1d 0%, #dc2626 50%, #991b1b 100%) !important;
            border: 2px solid #fca5a5 !important;
            border-radius: 10px !important;
            box-shadow: 0 6px 22px rgba(220, 38, 38, 0.55) !important;
            transition: all 0.2s ease-in-out !important;
        }
        div[class*="m16_btn_generate_red"] button:hover {
            background: linear-gradient(135deg, #991b1b 0%, #ef4444 50%, #dc2626 100%) !important;
            border-color: #fde047 !important;
            box-shadow: 0 8px 28px rgba(239, 68, 68, 0.75) !important;
            transform: translateY(-1.5px) !important;
        }
        div[class*="m16_btn_generate_green"] button p,
        div[class*="m16_btn_generate_green"] button span,
        div[class*="m16_btn_generate_red"] button p,
        div[class*="m16_btn_generate_red"] button span {
            font-size: 16px !important;
            font-weight: 900 !important;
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
    #  أ. قسم المدخلات وإعدادات الدمج (INPUTS SECTION)
    # ═══════════════════════════════════════════════════════════════════════════
    st.markdown(
        '<div class="input-section-header">⚙️ أ. مدخلات وإعدادات الدمج للمقايسة الشاملة (Integration Inputs & Project Scoping)</div>',
        unsafe_allow_html=True,
    )

    with st.container(border=True):
        # 1. Integrated BOQ Title
        master_project_name = st.text_input(
            "🏷️ اسم جدول الحصر والتكلفة المجمع (Integrated BOQ Title):",
            key=k_master_name,
            on_change=_on_master_name_change,
            placeholder="مثال: Control Room - Integrated BOQ",
            help="العنوان الرسمي لجدول الحصر والتكلفة المجمع الذي سيظهر في ترويسة الجدول على الشاشة وفي عنوان واسم ملف التصدير Excel.",
        )

        st.markdown("<div style='margin-top:6px;'></div>", unsafe_allow_html=True)

        # 2. Dual Project Selectors
        col_s1, col_s15 = st.columns(2, gap="medium")
        with col_s1:
            sel_mod1_proj = st.selectbox(
                "🟦 المصدر الأول — مشروع الأعمال الخرسانية والأساسات (Select Module 1 Project):",
                options=mod1_options,
                key=k_sel_m1,
                on_change=_on_mod1_selector_change,
                help="يستعرض ديناميكياً جميع المشاريع المحفوظة والمحسوبة داخل Module 1. عند اختيار مشروع يبحث النظام تلقائياً عن المشروع المطابق في Module 15.",
            )

        with col_s15:
            sel_mod15_proj = st.selectbox(
                "🟠 المصدر الثاني — مشروع أعمال المباني والتشطيبات (Select Module 15 Project):",
                options=mod15_options,
                key=k_sel_m15,
                on_change=_on_mod15_selector_change,
                help="يستعرض ديناميكياً جميع المشاريع المحفوظة والمحسوبة داخل Module 15، مع إمكانية التعديل اليدوي الحر.",
            )

        # Smart Auto-Match Feedback Pill (if auto-matched)
        auto_match_info = st.session_state.get(k_auto_match_badge)
        if (
            isinstance(auto_match_info, tuple)
            and len(auto_match_info) == 2
            and sel_mod15_proj == auto_match_info[0]
            and sel_mod15_proj != NONE_OPTION
        ):
            m_mode = auto_match_info[1]
            mode_txt = "تطابق تام بالاسم (Exact Match)" if m_mode == "exact" else "تطابق ذكي لاسم المشروع الأساسي (Smart Base-Name Match)"
            st.markdown(
                _compact_html(f"""
                <div dir="rtl" style="background:rgba(2,132,199,0.16); border:1px solid rgba(56,189,248,0.45); border-right:4px solid #38bdf8; border-radius:8px; padding:6px 12px; margin:4px 0 6px 0; font-size:0.84rem; color:#e0f2fe; font-weight:700;">
                    🔗 <b>الربط الذكي التلقائي (Auto-Match):</b> تم تحديد مشروع <b>«{_html_mod.escape(sel_mod15_proj)}»</b> تلقائياً في Module 15 ({mode_txt}) — يمكنك تغييره يدوياً في أي وقت.
                </div>
                """),
                unsafe_allow_html=True,
            )

        # 3. Data Status Indicator Panel (لوحة التحقق من الحالة)
        def _build_status_card_html(
            mod_title: str,
            accent_hex: str,
            sel_proj: str,
            reg_dict: Dict[str, Dict[str, Any]],
        ) -> str:
            if not sel_proj or sel_proj == NONE_OPTION:
                return f"""
                <div dir="rtl" style="flex:1; min-width:260px; background:rgba(15,23,42,0.75); border:1.5px dashed #475569; border-right:5px solid #64748b; border-radius:10px; padding:10px 14px;">
                    <div style="font-size:0.86rem; font-weight:900; color:#94a3b8;">⚪ {mod_title}</div>
                    <div style="font-size:0.82rem; font-weight:700; color:#cbd5e1; margin-top:4px;">الحالة: غير مضمّن في الدمج (بدون / None)</div>
                </div>
                """
            entry = reg_dict.get(sel_proj, {})
            df_e = entry.get("boq_df")
            ts_e = str(entry.get("updated_at") or "—")
            n_items = len(df_e) if isinstance(df_e, pd.DataFrame) else 0
            sub_cost = float(df_e[COL_TOTAL].sum()) if (isinstance(df_e, pd.DataFrame) and not df_e.empty) else 0.0
            proj_esc = _html_mod.escape(sel_proj)
            ts_esc = _html_mod.escape(ts_e)

            if n_items > 0:
                return f"""
                <div dir="rtl" style="flex:1; min-width:260px; background:linear-gradient(135deg, rgba(6,78,59,0.38) 0%, rgba(15,23,42,0.92) 100%); border:1.5px solid #10b981; border-right:6px solid {accent_hex}; border-radius:10px; padding:10px 14px;">
                    <div style="display:flex; justify-content:space-between; align-items:center; gap:8px; flex-wrap:wrap;">
                        <span style="font-size:0.88rem; font-weight:900; color:#f8fafc;">{mod_title}: <span style="color:#fde047;">«{proj_esc}»</span></span>
                        <span style="background:rgba(16,185,129,0.25); color:#6ee7b7; border:1px solid #10b981; border-radius:12px; padding:1px 9px; font-size:0.76rem; font-weight:900;">✅ جاهز ({n_items} بند)</span>
                    </div>
                    <div style="display:flex; justify-content:space-between; align-items:center; gap:10px; flex-wrap:wrap; margin-top:6px; font-size:0.80rem; color:#cbd5e1; font-weight:700;">
                        <span>🕒 آخر تحديث: <b dir="ltr" style="color:#bae6fd; font-family:Consolas,monospace;">{ts_esc}</b></span>
                        <span>💰 إجمالي القسم: <b dir="ltr" style="color:#34d399; font-family:Consolas,monospace;">{sub_cost:,.2f}</b> ج.م</span>
                    </div>
                </div>
                """
            return f"""
            <div dir="rtl" style="flex:1; min-width:260px; background:rgba(120,53,15,0.28); border:1.5px solid #f59e0b; border-right:6px solid #f59e0b; border-radius:10px; padding:10px 14px;">
                <div style="font-size:0.88rem; font-weight:900; color:#fde68a;">⚠️ {mod_title}: «{proj_esc}»</div>
                <div style="font-size:0.80rem; font-weight:700; color:#fed7aa; margin-top:4px;">لا توجد بنود مفعلة حالياً (0 بند) — آخر تحديث: <span dir="ltr">{ts_esc}</span></div>
            </div>
            """

        card_m1_html = _compact_html(_build_status_card_html("Module 1 (الهيكل والأساسات)", "#38bdf8", sel_mod1_proj, mod1_reg))
        card_m15_html = _compact_html(_build_status_card_html("Module 15 (المباني والتشطيبات)", "#fb923c", sel_mod15_proj, mod15_reg))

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

        # 4. Explicit Action Trigger Button (Dynamic Red/Green State)
        needs_regen = bool(st.session_state.get(k_needs_regen, False))
        gen_btn_label = (
            "🚀 اضغط هنا لتجميع وحساب المقايسة الشاملة (Generate Integrated Survey & Cost Table)"
            if needs_regen
            else "🚀 تجميع وحساب المقايسة الشاملة (Generate Integrated Survey & Cost Table)"
        )
        gen_btn_key = (
            f"{prefix}m16_btn_generate_red"
            if needs_regen
            else f"{prefix}m16_btn_generate_green"
        )
        st.button(
            gen_btn_label,
            key=gen_btn_key,
            type="primary",
            use_container_width=True,
            on_click=_on_generate_btn_click,
            help="دمج جداول الحصر والتكاليف من المصادر المحددة وإعادة ترقيم البنود وحساب المؤشرات المالية وفتح قسم المخرجات.",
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

    # Check if title changed after last generation so user knows outputs reflect last explicit run
    stored_result: Optional[Dict[str, Any]] = None if needs_regen else st.session_state.get(k_result)
    if isinstance(stored_result, dict):
        cur_m1_cmp = sel_mod1_proj if sel_mod1_proj != NONE_OPTION else None
        cur_m15_cmp = sel_mod15_proj if sel_mod15_proj != NONE_OPTION else None
        cur_master_cmp = (master_project_name or "").strip() or "Master Project - Integrated BOQ"
        if (
            stored_result.get("mod1_project") != cur_m1_cmp
            or stored_result.get("mod15_project") != cur_m15_cmp
            or stored_result.get("master_project_name") != cur_master_cmp
        ):
            st.info(
                "ℹ️ تم تعديل إعدادات المدخلات أعلاه — اضغط على زر **«تجميع وحساب المقايسة الشاملة»** لتحديث المخرجات والتقارير بالاختيارات الجديدة."
            )

    # ═══════════════════════════════════════════════════════════════════════════
    #  ب. قسم المخرجات والتقارير (OUTPUTS SECTION — HIDDEN WHEN SOURCE CHANGED)
    # ═══════════════════════════════════════════════════════════════════════════
    if not needs_regen:
        st.markdown("<div style='margin-top:8px;'></div>", unsafe_allow_html=True)

        is_exp_open = bool(st.session_state.get(k_exp_open, False))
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
            if not isinstance(stored_result, dict):
                st.info(
                    "💡 المخرجات مطوية وفي وضع الاستعداد افتراضياً — حدد مصادر البيانات أعلاه ثم اضغط على زر "
                    "**«🚀 تجميع وحساب المقايسة الشاملة (Generate Integrated Survey & Cost Table)»** لتوليد وعرض المقايسة الموحدة."
                )
            else:
                res_master = stored_result["master_project_name"]
                res_m1_cost = float(stored_result["mod1_cost"])
                res_m15_cost = float(stored_result["mod15_cost"])
                res_grand = float(stored_result["grand_total_cost"])
                res_m1_pct = float(stored_result["mod1_pct"])
                res_m15_pct = float(stored_result["mod15_pct"])
                res_m1_cnt = int(stored_result["mod1_count"])
                res_m15_cnt = int(stored_result["mod15_count"])
                res_tot_cnt = int(stored_result["total_count"])
                res_m1_src = stored_result.get("mod1_project") or "غير مضمّن (None)"
                res_m15_src = stored_result.get("mod15_project") or "غير مضمّن (None)"
                df_integrated: pd.DataFrame = stored_result["integrated_df"]

                # ── 1. KPI Summary Metrics Cards ──
                st.markdown(
                    _compact_html(f"""
                    <div dir="rtl" style="display:grid; grid-template-columns:repeat(auto-fit, minmax(250px, 1fr)); gap:12px; margin:4px 0 12px 0;">
                        <div style="background:linear-gradient(135deg, #0c192c 0%, #0f2942 100%); border:1.5px solid #38bdf8; border-right:6px solid #0284c7; border-radius:12px; padding:14px 16px; box-shadow:0 4px 14px rgba(0,0,0,0.35);">
                            <div style="font-size:0.84rem; font-weight:800; color:#7dd3fc;">🟦 إجمالي تكلفة أعمال Module 1 (الهيكل والأساسات)</div>
                            <div style="font-size:1.45rem; font-weight:900; color:#f8fafc; margin:6px 0 4px 0; font-family:Consolas,monospace;" dir="ltr">
                                {res_m1_cost:,.2f} <span style="font-size:0.88rem; color:#93c5fd;">EGP</span>
                            </div>
                            <div style="display:flex; justify-content:space-between; align-items:center; font-size:0.80rem; color:#cbd5e1; font-weight:700;">
                                <span>النسبة من المشروع: <b style="color:#38bdf8;">{res_m1_pct:.2f}%</b></span>
                                <span>({res_m1_cnt} بند │ {_html_mod.escape(str(res_m1_src))})</span>
                            </div>
                        </div>
                        <div style="background:linear-gradient(135deg, #27130a 0%, #3b1a0c 100%); border:1.5px solid #fb923c; border-right:6px solid #ea580c; border-radius:12px; padding:14px 16px; box-shadow:0 4px 14px rgba(0,0,0,0.35);">
                            <div style="font-size:0.84rem; font-weight:800; color:#fdba74;">🟠 إجمالي تكلفة أعمال Module 15 (المباني والتشطيبات)</div>
                            <div style="font-size:1.45rem; font-weight:900; color:#f8fafc; margin:6px 0 4px 0; font-family:Consolas,monospace;" dir="ltr">
                                {res_m15_cost:,.2f} <span style="font-size:0.88rem; color:#fed7aa;">EGP</span>
                            </div>
                            <div style="display:flex; justify-content:space-between; align-items:center; font-size:0.80rem; color:#cbd5e1; font-weight:700;">
                                <span>النسبة من المشروع: <b style="color:#fb923c;">{res_m15_pct:.2f}%</b></span>
                                <span>({res_m15_cnt} بند │ {_html_mod.escape(str(res_m15_src))})</span>
                            </div>
                        </div>
                        <div style="background:linear-gradient(135deg, #052e16 0%, #064e3b 60%, #065f46 100%); border:2px solid #34d399; border-right:7px solid #fde047; border-radius:12px; padding:14px 16px; box-shadow:0 6px 20px rgba(16,185,129,0.30);">
                            <div style="font-size:0.86rem; font-weight:900; color:#6ee7b7;">🏆 التكلفة الإجمالية الكلية للمشروع (Grand Total Cost)</div>
                            <div style="font-size:1.60rem; font-weight:900; color:#fde047; margin:6px 0 4px 0; font-family:Consolas,monospace;" dir="ltr">
                                {res_grand:,.2f} <span style="font-size:0.90rem; color:#ecfdf5;">ج.م (EGP)</span>
                            </div>
                            <div style="display:flex; justify-content:space-between; align-items:center; font-size:0.80rem; color:#d1fae5; font-weight:800;">
                                <span>إجمالي البنود المدمجة: <b>{res_tot_cnt} بند</b></span>
                                <span>🕒 {stored_result['generated_at']}</span>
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

                # ── 2. Interactive Category Filter & Integrated BOQ Table ──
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
                        "🔎 بحث سريع في اسم أو توصيف البند (اختياري):",
                        value="",
                        key=f"{prefix}m16_item_search_q",
                        placeholder="اكتب كلمة للبحث الفوري (مثل: خرسانة، حفر، سيراميك، محارة)...",
                    )

                df_filtered = df_integrated.copy()
                if selected_cat_filter == CAT_MOD1:
                    df_filtered = df_filtered[df_filtered[COL_CAT] == CAT_MOD1].copy()
                elif selected_cat_filter == CAT_MOD15:
                    df_filtered = df_filtered[df_filtered[COL_CAT] == CAT_MOD15].copy()

                if search_query and search_query.strip():
                    q_str = search_query.strip().lower()
                    mask_q = (
                        df_filtered[COL_ITEM].astype(str).str.lower().str.contains(q_str, regex=False, na=False)
                        | df_filtered[COL_DESC].astype(str).str.lower().str.contains(q_str, regex=False, na=False)
                    )
                    df_filtered = df_filtered[mask_q].copy()

                filtered_live_total = round(float(df_filtered[COL_TOTAL].sum()) if not df_filtered.empty else 0.0, 2)

                _render_integrated_html_table(
                    df_view=df_filtered,
                    master_project_name=res_master,
                    filter_label=selected_cat_filter,
                    filtered_total_cost=filtered_live_total,
                )

                # ── 3. Professional 3-Sheet Excel Export ──
                excel_bytes = build_integrated_boq_excel_bytes(stored_result)
                excel_filename = format_master_excel_filename(res_master)

                st.download_button(
                    label=f"📥 تصدير المقايسة الشاملة إلى ملف Excel المنسق ({excel_filename}) — [3 Sheets: Summary | Integrated BOQ | Detailed Breakdown]",
                    data=excel_bytes,
                    file_name=excel_filename,
                    mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    key=f"{prefix}m16_btn_export_xl",
                    use_container_width=True,
                    help="تحميل ملف Excel منسق يحتوي على 3 أوراق عمل: Summary (ملخص التكاليف والنسب) + Integrated BOQ (الجدول المجمع الشامل) + Detailed Breakdown (تفصيل كل موديول على حدة).",
                )

    # ═══════════════════════════════════════════════════════════════════════════
    #  ج. قسم الاتفاقية وأوامر الشغل (AGREEMENT & W.O — LAST SECTION IN MODULE 16)
    # ═══════════════════════════════════════════════════════════════════════════
    st.divider()
    from modules.m15_agreement_wo import render_m15_agreement_wo_section
    render_m15_agreement_wo_section()
