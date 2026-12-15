"""
modules/settings.py
-------------------
Persistent multi-profile user-settings layer for the ECP 203 Dashboard.

Strategy
--------
* A unified JSON file (profiles.json) lives next to app.py.
* Each profile represents a distinct flat / apartment design with its own spans,
  loads, thicknesses, columns, footing settings, and quantity survey data.
* On app run:
    - load_settings() reads profiles.json (migrating user_settings.json if needed).
    - Merges active profile's data into st.session_state["cfg"].
    - Every widget uses st.session_state["cfg"]["<key>"] as default value,
      and saves immediately to the active profile in profiles.json.
* Provides full CRUD operations for profiles:
    - create_profile, rename_profile, delete_profile, duplicate_profile,
      set_active_profile, get_all_profiles, get_profile_summary.
"""

import json
import os
import re
import sys
import io
import time
import shutil
import wave
import struct
import math
import base64
from datetime import datetime
import streamlit as st

# ── Paths to settings & profiles files ──────────────────────────────────────
if getattr(sys, "frozen", False):
    BASE_DIR = os.path.dirname(sys.executable)
else:
    BASE_DIR = os.path.dirname(os.path.dirname(__file__))

PROFILES_FILE = os.path.join(BASE_DIR, "profiles.json")
PROFILES_BAK_FILE = os.path.join(BASE_DIR, "profiles.json.bak")
SETTINGS_FILE = os.path.join(BASE_DIR, "user_settings.json")
PROJECT_IMAGES_CACHE_DIR = os.path.join(BASE_DIR, ".cache", "project_images")
_PROFILES_CACHE = None


def _offload_nested_image_b64(nested_dict: dict) -> bool:
    """Offload large uploaded_image_b64 (>4KB) from profiles.json to .cache/project_images/ to speed up disk & state I/O."""
    if not isinstance(nested_dict, dict):
        return False
    raw_b64 = nested_dict.get("uploaded_image_b64")
    if not isinstance(raw_b64, str) or len(raw_b64) <= 4096:
        # If user cleared image ("" while cache_ref existed and m15_uploaded_image_name is empty), clear ref too
        if raw_b64 == "" and not nested_dict.get("uploaded_image_name") and nested_dict.get("uploaded_image_cache_ref"):
            nested_dict.pop("uploaded_image_cache_ref", None)
            return True
        return False
    try:
        import hashlib
        os.makedirs(PROJECT_IMAGES_CACHE_DIR, exist_ok=True)
        digest = hashlib.sha1(raw_b64.encode("utf-8")).hexdigest()
        fname = f"{digest}.b64"
        fpath = os.path.join(PROJECT_IMAGES_CACHE_DIR, fname)
        if not os.path.exists(fpath):
            with open(fpath, "w", encoding="utf-8") as cf:
                cf.write(raw_b64)
        nested_dict["uploaded_image_cache_ref"] = fname
        nested_dict["uploaded_image_b64"] = ""
        return True
    except Exception:
        return False


def _resolve_nested_image_b64(nested_dict: dict, default_val: str = "") -> str:
    """Resolve uploaded_image_b64 either inline or from .cache/project_images/."""
    if not isinstance(nested_dict, dict):
        return default_val
    inline_val = str(nested_dict.get("uploaded_image_b64") or "")
    if inline_val:
        return inline_val
    ref_fname = str(nested_dict.get("uploaded_image_cache_ref") or "").strip()
    if ref_fname:
        fpath = os.path.join(PROJECT_IMAGES_CACHE_DIR, os.path.basename(ref_fname))
        if os.path.exists(fpath):
            try:
                with open(fpath, "r", encoding="utf-8") as cf:
                    return cf.read()
            except Exception:
                pass
    return default_val

# ── Factory / ECP 203 Default Values ────────────────────────────────────────
ECP_DEFAULTS: dict = {
    # App-level Navigation
    "selected_module_idx": 0,

    # Profile metadata inside cfg
    "apartment_name": "flat 1",

    # Module 1 – Rectangular Columns
    "col_Pu_input":      160.0,
    "col_Safety_Factor": 1.20,
    "col_b":             30,
    "col_H_clear":       300,
    "col_K_index":       1,        # index into [0.50, 0.70, 1.00, 1.20, 2.00] -> 0.70
    "col_Fcu":           250,
    "col_Fy":            4000,
    "col_Fyk":           2400,
    "col_mu_target":     1.0,
    "col_Phi_index":     3,        # index into [12, 16, 18, 20, 25] -> 20mm
    "col_Phi_st_index":  1,        # index into [6, 8, 10] -> 8mm

    # Module 2 – Isolated Footings
    "ftg_bc":            30,
    "ftg_tc":            50,
    "ftg_Pu":            160.0,
    "ftg_Wf_est":        10.0,
    "ftg_q_all":         1.5,
    "ftg_Df":            1.5,
    "ftg_gamma_soil":    1.8,
    "ftg_Fcu":           250,
    "ftg_Fy":            4000,
    "ftg_cover":         7,
    "ftg_Phi_index":     2,        # index into [12, 16, 18, 22, 25] -> 18mm
    # L, B, t_rc are derived at runtime and saved when the user overrides them
    "ftg_L_override":    None,
    "ftg_B_override":    None,
    "ftg_trc_override":  None,

    # Module 7 – Two-Column Footings (Isolated or Combined)
    "tcf_P1":           80.0,       # ton – Service load Column 1
    "tcf_P2":           120.0,      # ton – Service load Column 2
    "tcf_c1":           40,         # cm – Column 1 dim parallel to link axis
    "tcf_b1":           40,         # cm – Column 1 dim perpendicular
    "tcf_c2":           50,         # cm – Column 2 dim parallel to link axis
    "tcf_b2":           40,         # cm – Column 2 dim perpendicular
    "tcf_S":            4.0,        # m  – Center-to-center spacing
    "tcf_q_net":        1.5,        # kg/cm² – Net allowable soil bearing capacity
    "tcf_Fcu":          250,        # kg/cm² – Concrete characteristic strength
    "tcf_Fy":           4000,       # kg/cm² – Steel yield strength
    "tcf_cover":        7,          # cm – Concrete cover
    "tcf_Phi_index":    1,          # index into [12, 16, 18, 22, 25] -> 16mm
    # Override dimensions (computed at runtime, None = use auto)
    "tcf_L1_ov":        None,
    "tcf_B1_ov":        None,
    "tcf_t1_ov":        None,
    "tcf_L2_ov":        None,
    "tcf_B2_ov":        None,
    "tcf_t2_ov":        None,
    "tcf_Lc_ov":        None,
    "tcf_Bc_ov":        None,
    "tcf_tc_ov":        None,

    # Module 3 – Flat Slabs (dynamic multi-span)
    "fs_n_lx":           2,
    "fs_n_ly":           2,
    "slab_bc":           30,
    "slab_tc":           50,
    "slab_SDL":          0.15,
    "slab_wall_load":    0.50,
    "slab_LL":           0.25,
    "slab_gamma_c":      2.5,
    "slab_Fcu":          250,
    "slab_Fy":           4000,
    "slab_cover":                  1.5,      # Net concrete cover in cm (15 mm)
    "slab_ts_initial":             20,       # Initial thickness in cm
    "slab_n_floors":               1,        # Number of floors for column load calculation
    "slab_col_safety_factor":      1.10,     # Factor of safety & Columns weight for vertical load calculation
    "slab_bottom_mesh_dia_idx":    2,        # index into BAR_DIA -> 12mm
    "slab_n_btm_mesh":             5,        # number of bars per meter for bottom base mesh
    "slab_top_mesh_dia_idx":       1,        # index into BAR_DIA -> 10mm
    "slab_n_top_mesh":             5,        # number of bars per meter for top base mesh
    "slab_col_extra_dia_idx":      2,        # index into BAR_DIA -> 12mm
    "slab_strip_top_extra_dia_idx": 2,       # index into BAR_DIA -> 12mm
    "slab_strip_bottom_extra_dia_idx": 2,    # index into BAR_DIA -> 12mm
    "slab_Phi_index":              2,        # index into BAR_DIA -> 12mm
    # Dynamic span values (up to 10 each)
    "fs_lx_0": 6.0, "fs_lx_1": 6.0, "fs_lx_2": 6.0, "fs_lx_3": 6.0, "fs_lx_4": 6.0,
    "fs_lx_5": 6.0, "fs_lx_6": 6.0, "fs_lx_7": 6.0, "fs_lx_8": 6.0, "fs_lx_9": 6.0,
    "fs_ly_0": 6.0, "fs_ly_1": 6.0, "fs_ly_2": 6.0, "fs_ly_3": 6.0, "fs_ly_4": 6.0,
    "fs_ly_5": 6.0, "fs_ly_6": 6.0, "fs_ly_7": 6.0, "fs_ly_8": 6.0, "fs_ly_9": 6.0,
    # Cantilevers
    "fs_cant_left":   0.0,
    "fs_cant_right":  0.0,
    "fs_cant_bottom": 0.0,
    "fs_cant_top":    0.0,
    "fs_removed_cols": [],
    "fs_void_panels": [],
    "fs_col_transforms": {},
    "fs_edge_columns": {},
    "fs_zero_col_mode": False,
    "fs_placed_cols": None,
    "fs_col_props": {},
    "fs_new_col_b": 30.0,
    "fs_new_col_t": 50.0,
    "fs_new_col_dir": "اتجاه Y",
    "fs_new_col_sx": "متمركز على المحور (Centered)",
    "fs_new_col_sy": "متمركز على المحور (Centered)",
    "fs_beam_b_cm": 25.0,
    "fs_beam_t_cm": 60.0,
    "fs_beam_dia_main": 16,
    "fs_show_panel_labels": True,
    "fs_show_col_labels": True,
    "fs_show_beam_labels": True,
    "_schema_mod8_removed": True,
    "cw_df_m": 1.50,
    "cw_h_above_m": 0.60,
    "cw_t_wall_m": 0.25,
    "cw_brick_l_cm": 25.0,
    "cw_brick_w_cm": 12.0,
    "cw_brick_h_cm": 6.0,
    "cw_t_pc_ftg_cm": 10.0,
    "cw_t_pc_gb_cm": 10.0,
    "cw_t_rc_floor_cm": 15.0,
    "cw_col_h_clear_m": 3.00,
    "cw_col_h_from_ftg_m": 0.0,
    "cw_sidewalk_w_m": 1.00,
    "cw_qty_factor": 1.20,
    "cw_rate_excavation": 85.0,
    "cw_rate_slabs_beams": 4500.0,
    "cw_rate_cols": 4800.0,
    "cw_rate_ftgs_gb": 4400.0,
    "cw_rate_pc": 2200.0,
    "cw_rate_backfill": 120.0,
    "cw_rate_bricks": 2.5,
    "cw_rate_interlock": 220.0,
    "cw_rate_curbs": 160.0,
    "cw_rate_damp_proof": 95.0,
    "cw_rate_waterproof": 170.0,
    "cw_rate_thermal": 130.0,
    "cw_rate_roof_tiles": 150.0,
    "cw_item_descriptions": {},

    # Customs Module – Concrete Survey, Flat Slabs & Material Prices
    "cs_n_types": 2,
    "cs_col_h": 300.0,
    "cs_t_slab": 20.0,
    "cs_fcu": 350.0,
    "cs_fs_n_slabs": 1,
    "cs_fs_ts": 20.0,
    "cs_fs_fcu": 350.0,
    "cs_fs_phi_btm": 12,
    "cs_fs_nb_btm": 6,
    "cs_fs_phi_top": 10,
    "cs_fs_nb_top": 6,
    "cs_fs_phi_btm_x": 12,
    "cs_fs_phi_btm_y": 12,
    "cs_fs_nb_btm_x": 6,
    "cs_fs_nb_btm_y": 6,
    "cs_fs_phi_top_x": 10,
    "cs_fs_phi_top_y": 10,
    "cs_fs_nb_top_x": 6,
    "cs_fs_nb_top_y": 6,
    "cs_fs_phi_top_add": 12,
    "cs_fs_add_top_lx": 3.0,
    "cs_fs_add_top_ly": 2.5,
    "cs_fs_n_top_add_x": 0,
    "cs_fs_n_top_add_y": 0,
    "cs_fs_phi_btm_add": 12,
    "cs_fs_add_btm_lx": 4.0,
    "cs_fs_add_btm_ly": 3.0,
    "cs_fs_n_btm_add_x": 0,
    "cs_fs_n_btm_add_y": 0,
    "cs_price_steel": 40000.0,
    "cs_price_cement": 4000.0,
    "cs_price_gravel": 600.0,
    "cs_price_sand": 200.0,
    "cs_price_labor": 2000.0,
    "cs_project_name": "مشروع حصر خرسانات ومقايسة مالية",
    # Module – Ground Slab (Slab on Grade - SOG)
    "gs_lx":                   30.0,     # Total length in meters
    "gs_ly":                   20.0,     # Total width in meters
    "gs_ts":                   20.0,     # Slab thickness in cm
    "gs_cover":                4.0,      # Clear cover in cm
    "gs_fcu":                  300.0,    # fcu in kg/cm²
    "gs_fy":                   4200.0,   # fy in kg/cm² (420 N/mm²)
    "gs_ks":                   5.0,      # Modulus of subgrade reaction in kg/cm³
    "gs_q_all":                1.5,      # Allowable soil bearing capacity in kg/cm²
    "gs_h_base":               20.0,     # Subbase gravel layer thickness in cm
    "gs_w_ll":                 2.5,      # Uniform live load in ton/m²
    "gs_p_wheel":              4.0,      # Forklift wheel point load in ton
    "gs_wheel_b":              20.0,     # Wheel contact width in cm
    "gs_wheel_l":              25.0,     # Wheel contact length in cm
    "gs_p_post":               3.5,      # Rack post point load in ton
    "gs_post_bp":              15.0,     # Post base plate width in cm
    "gs_post_tp":              15.0,     # Post base plate length in cm
    "gs_rebar_mesh_type":      "شبكة علوية وسفلية (Double Mesh)",
    "gs_phi_mesh":             10,       # Rebar mesh diameter in mm
    "gs_mesh_spacing":         20.0,     # Rebar mesh spacing in cm
    "gs_joint_spacing_x":      4.5,      # Contraction joint spacing in X (m)
    "gs_joint_spacing_y":      4.5,      # Contraction joint spacing in Y (m)
    "gs_dowel_phi":            20,       # Dowel bar diameter in mm
    "gs_dowel_len":            45.0,     # Dowel bar length in cm
    "gs_dowel_spacing":        30.0,     # Dowel bar spacing in cm

    # Typography / Fixed Font Sizes (in pixels)
    "font_size_inputs":  14,
    "font_size_outputs": 14,

    # Module 9 – Strap Footing (قاعدة الجار والشداد)
    # Primary storage: nested dict "module_9_strap_footing" written to profiles.json.
    # Standard metric units: ton · kg · cm · m · kg/cm² · ton·m per ECP 203 standards.
    "module_9_strap_footing": {
        "S":             5.0,     # m (المسافة المحورية بين الأعمدة)
        "edge_clearance": 0.0,   # m (المسافة لحد الجار)
        "a1":            30.0,    # cm (عمق عمود الجار)
        "b1":            60.0,    # cm (عرض عمود الجار)
        "a2":            40.0,    # cm (عمق العمود الداخلي)
        "b2":            50.0,    # cm (عرض العمود الداخلي)
        "P1_w":          80.0,    # ton (حمل تشغيلي لعمود الجار)
        "P1_u":          120.0,   # ton (أقصى حمل لعمود الجار)
        "P2_w":          120.0,   # ton (حمل تشغيلي للعمود الداخلي)
        "P2_u":          180.0,   # ton (أقصى حمل للعمود الداخلي)
        "col_weight_factor": 1.00, # معامل وزن الأعمدة (افتراضي = 1.00)
        "q_all_net":     1.50,    # kg/cm² (إجهاد التربة الصافي المسموح به)
        "fcu":           250.0,   # kg/cm² (رتبة الخرسانة)
        "fy":            4000.0,  # kg/cm² (إجهاد خضوع حديد التسليح)
        "t_pc":          10.0,    # cm (سماكة الخرسانة العادية)
        "strap_b":       40.0,    # cm (عرض كمرة الشداد)
        "strap_D":       100.0,   # cm (عمق كمرة الشداد)
        "L1_override":   2.20,    # m (طول قاعدة الجار المفروض)
        "B1_ov":         0.0,     # m (0 = تلقائي)
        "t1_ov":         50.0,    # cm (سماكة قاعدة الجار)
        "L2_ov":         0.0,     # m (0 = تلقائي)
        "B2_ov":         0.0,     # m (0 = تلقائي)
        "t2_ov":         50.0,    # cm (سماكة القاعدة الداخلية)
        "long_bar_dia":  22,      # mm (قطر الحديد الطولي)
        "stirrup_dia":   10,      # mm (قطر الكانات)
        "stirrup_per_m": 5,       # كانات/م (عدد الكانات في المتر)
        "stirrup_spacing": 20,    # cm (مسافة الكانات)
        "trans_bar_dia": 16,      # mm (قطر حديد القواعد العرضي)
        "final_B1":      None,
        "final_L2":      None,
        "final_B2":      None,
        "is_calculated": False,
    },
    # Flat aliases kept for backward compatibility with profiles saved before v9
    "m9_S":              5.0,
    "m9_edge_clearance": 0.0,
    "m9_a1":             30.0,
    "m9_b1":             60.0,
    "m9_a2":             40.0,
    "m9_b2":             50.0,
    "m9_P1_w":           80.0,
    "m9_P1_u":           120.0,
    "m9_P2_w":           120.0,
    "m9_P2_u":           180.0,
    "m9_q_all_net":      1.50,
    "m9_fcu":            250.0,
    "m9_fy":             4000.0,
    "m9_t_pc":           10.0,
    "m9_strap_b":        40.0,
    "m9_strap_D":        100.0,
    "m9_L1_ov":          2.20,
    "m9_B1_ov":          0.0,
    "m9_t1_ov":          50.0,
    "m9_L2_ov":          0.0,
    "m9_B2_ov":          0.0,
    "m9_t2_ov":          50.0,
    "m9_long_bar_dia":   22,
    "m9_stirrup_dia":    10,
    "m9_stirrup_per_m":  5,
    "m9_stirrup_spacing": 20,
    "m9_trans_bar_dia":  16,

    # Module 12 – Brick & Plastering Survey (حصر أعمال الطوب والمحارة)
    "module_12_brick_survey": {
        "x_axes": [0.0, 4.0, 8.0],
        "y_axes": [0.0, 3.0, 6.0],
        "col_placed": [],
        "col_removed": [],
        "col_dirs": {},
        "col_shifts": {},
        "col_shifted": {},
        "wall_thickness": {},
        "wall_removed": [],
        "default_wall_height": 3.0,
        "wall_heights": {},
        "windows": {},
        "doors": {},
        "next_op_id": 1,
        "window_types": [],
        "door_types": [],
        "brick_type": "الطوب الأحمر الطفلي",
        "brick_size": "25×12×6",
        "mortar_thickness_cm": 1.0,
        "brick_custom_l": 25.0,
        "brick_custom_w": 12.0,
        "brick_custom_h": 6.0,
    },

}


def _get_now_str(with_seconds: bool = False) -> str:
    """Return formatted current timestamp."""
    fmt = "%Y-%m-%d %H:%M:%S" if with_seconds else "%Y-%m-%d %H:%M"
    return datetime.now().strftime(fmt)


def _parse_timestamp_for_sort(ts_str: str) -> float:
    """Parse timestamp string to float (unix epoch) for exact, reliable sort comparison."""
    if not ts_str or not isinstance(ts_str, str):
        return 0.0
    ts = ts_str.strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d"):
        try:
            return datetime.strptime(ts, fmt).timestamp()
        except Exception:
            pass
    return 0.0


def sort_profiles_dict_by_mru(profiles_dict: dict) -> dict:
    """Sort dictionary of profiles by recently used descending (last_used_at -> updated_at -> created_at)."""
    if not isinstance(profiles_dict, dict) or not profiles_dict:
        return {}

    def _sort_key(item):
        pname, pinfo = item
        if not isinstance(pinfo, dict):
            return 0.0
        ts = pinfo.get("last_used_at") or pinfo.get("updated_at") or pinfo.get("created_at") or ""
        return _parse_timestamp_for_sort(ts)

    return dict(sorted(profiles_dict.items(), key=_sort_key, reverse=True))


def _sanitize_for_json(val):
    """Convert numpy scalars and other non-standard types to JSON-serializable primitives."""
    if hasattr(val, "item") and not isinstance(val, (list, tuple, dict, set)):
        return val.item()
    if isinstance(val, (int, float, str, bool)) or val is None:
        return val
    if isinstance(val, (list, tuple)):
        return [_sanitize_for_json(x) for x in val]
    if isinstance(val, set):
        return [_sanitize_for_json(x) for x in sorted(val, key=lambda x: str(x))]
    if isinstance(val, dict):
        return {str(k): _sanitize_for_json(v) for k, v in val.items()}
    return str(val)


# ═══════════════════════════════════════════════════════════════════════════════
#  PROFILES JSON ENGINE
# ═══════════════════════════════════════════════════════════════════════════════

def _migrate_user_settings_if_needed() -> dict:
    """
    If profiles.json doesn't exist:
    - If user_settings.json exists, migrate it as 'flat 1'.
    - Else create default profiles data with 'flat 1'.
    """
    # STRICT SAFETY GUARD: Never run or overwrite if profiles.json or backup exists!
    if os.path.exists(PROFILES_FILE) and os.path.getsize(PROFILES_FILE) > 20:
        return {}
    if os.path.exists(PROFILES_BAK_FILE) and os.path.getsize(PROFILES_BAK_FILE) > 20:
        return {}

    migrated_data = dict(ECP_DEFAULTS)
    has_old_settings = False
    
    if os.path.exists(SETTINGS_FILE):
        try:
            with open(SETTINGS_FILE, "r", encoding="utf-8") as f:
                saved = json.load(f)
            if isinstance(saved, dict):
                for k, v in saved.items():
                    migrated_data[k] = v
                has_old_settings = True
        except Exception:
            pass

    default_profile_name = "flat 1"
    migrated_data["apartment_name"] = default_profile_name
    
    now_str = _get_now_str()
    initial_profiles = {
        "active_profile": default_profile_name,
        "profiles": {
            default_profile_name: {
                "name": default_profile_name,
                "description": "النموذج الافتراضي المحفوظ" if has_old_settings else "نموذج شقة رقم 1",
                "created_at": now_str,
                "updated_at": now_str,
                "data": migrated_data,
            }
        }
    }
    save_profiles_data(initial_profiles)
    return initial_profiles


def _sanitize_tcf_values(pdata_dict: dict) -> bool:
    """Sanitize Module 7 legacy keys if needed."""
    if not isinstance(pdata_dict, dict):
        return False
    modified = False
    # Legacy key migrations (lowercase to uppercase)
    if "tcf_fcu" in pdata_dict:
        val = pdata_dict.pop("tcf_fcu")
        if "tcf_Fcu" not in pdata_dict:
            pdata_dict["tcf_Fcu"] = val if (val and val >= 100) else 250
        modified = True
    if "tcf_fy" in pdata_dict:
        val = pdata_dict.pop("tcf_fy")
        if "tcf_Fy" not in pdata_dict:
            pdata_dict["tcf_Fy"] = val if (val and val >= 1000) else 4000
        modified = True
    return modified


# ── Module 9 state factory & migration helpers ───────────────────────────────
_M9_CFG_MAP = {
    # cfg key          : module_9_data key
    "m9_S":              "S",
    "m9_edge_clearance": "edge_clearance",
    "m9_a1":             "a1",
    "m9_b1":             "b1",
    "m9_a2":             "a2",
    "m9_b2":             "b2",
    "m9_P1_w":           "P1_w",
    "m9_P1_u":           "P1_u",
    "m9_P2_w":           "P2_w",
    "m9_P2_u":           "P2_u",
    "m9_q_all_net":      "q_all_net",
    "m9_fcu":            "fcu",
    "m9_fy":             "fy",
    "m9_t_pc":           "t_pc",
    "m9_strap_b":        "strap_b",
    "m9_strap_D":        "strap_D",
    "m9_L1_ov":          "L1_override",
    "m9_B1_ov":          "B1_ov",
    "m9_t1_ov":          "t1_ov",
    "m9_L2_ov":          "L2_ov",
    "m9_B2_ov":          "B2_ov",
    "m9_t2_ov":          "t2_ov",
    "m9_long_bar_dia":   "long_bar_dia",
    "m9_stirrup_dia":    "stirrup_dia",
    "m9_stirrup_per_m":  "stirrup_per_m",
    "m9_stirrup_spacing": "stirrup_spacing",
    "m9_trans_bar_dia":  "trans_bar_dia",
}

def get_default_module_9_state() -> dict:
    """
    Factory returning canonical default schema for module_9_strap_footing.
    Used for new project initialization and backward compatibility migrations.
    Units strictly follow ECP 203 metric standard: ton · kg · cm · m · kg/cm² · ton·m
    """
    return {
        "S":             5.0,     # m (المسافة المحورية بين الأعمدة)
        "edge_clearance": 0.0,   # m (المسافة لحد الجار)
        "a1":            30.0,    # cm (عمق عمود الجار)
        "b1":            60.0,    # cm (عرض عمود الجار)
        "a2":            40.0,    # cm (عمق العمود الداخلي)
        "b2":            50.0,    # cm (عرض العمود الداخلي)
        "P1_w":          80.0,    # ton (حمل تشغيلي لعمود الجار)
        "P1_u":          120.0,   # ton (أقصى حمل لعمود الجار)
        "P2_w":          120.0,   # ton (حمل تشغيلي للعمود الداخلي)
        "P2_u":          180.0,   # ton (أقصى حمل للعمود الداخلي)
        "col_weight_factor": 1.00, # معامل وزن الأعمدة (افتراضي = 1.00)
        "q_all_net":     1.50,    # kg/cm² (إجهاد التربة الصافي المسموح به)
        "fcu":           250.0,   # kg/cm² (رتبة الخرسانة)
        "fy":            4000.0,  # kg/cm² (إجهاد خضوع حديد التسليح)
        "t_pc":          10.0,    # cm (سماكة الخرسانة العادية)
        "strap_b":       40.0,    # cm (عرض كمرة الشداد)
        "strap_D":       100.0,   # cm (عمق كمرة الشداد)
        "L1_override":   2.20,    # m (طول قاعدة الجار المفروض)
        "L1_ov":         2.20,
        "B1_ov":         0.0,     # m (0 = تلقائي)
        "t1_ov":         50.0,    # cm (سماكة قاعدة الجار)
        "L2_ov":         0.0,     # m (0 = تلقائي)
        "B2_ov":         0.0,     # m (0 = تلقائي)
        "t2_ov":         50.0,    # cm (سماكة القاعدة الداخلية)
        "long_bar_dia":  22,      # mm (قطر الحديد الطولي)
        "stirrup_dia":   10,      # mm (قطر الكانات)
        "stirrup_per_m": 5,       # كانات/م (عدد الكانات في المتر)
        "stirrup_spacing": 20,    # cm (مسافة الكانات)
        "trans_bar_dia": 16,      # mm (قطر حديد القواعد العرضي)
        "final_B1":      None,
        "final_L2":      None,
        "final_B2":      None,
        "is_calculated": False,
    }

get_default_strap_footing_state = get_default_module_9_state
_M9_FALLBACK = get_default_module_9_state()
_M9_NESTED_SCHEMA = get_default_module_9_state()


def get_default_module_10_state() -> dict:
    """
    Factory returning canonical default schema for module_10_diagonal_strap.
    Used for new project initialization and backward compatibility migrations.
    Units strictly follow ECP 203 metric standard: ton · kg · cm · m · kg/cm² · ton·m
    """
    return {
        "edge_clearance_x": 0.0,  # m (المسافة لحد الجار الرأسي X=0)
        "edge_clearance_y": 0.0,  # m (المسافة لحد الجار الأفقي Y=0)
        "a1": 30.0,               # cm (بعد عمود الركن في اتجاه X)
        "b1": 60.0,               # cm (بعد عمود الركن في اتجاه Y)
        "X2": 4.50,               # m (إحداثي X لمركز العمود الداخلي)
        "Y2": 3.80,               # m (إحداثي Y لمركز العمود الداخلي)
        "a2": 40.0,               # cm (بعد العمود الداخلي في اتجاه X)
        "b2": 50.0,               # cm (بعد العمود الداخلي في اتجاه Y)
        "P1_w": 80.0,             # ton (حمل تشغيلي لعمود الركن)
        "P1_u": 120.0,            # ton (أقصى حمل لعمود الركن C1)
        "P2_w": 120.0,            # ton (حمل تشغيلي للعمود الداخلي)
        "P2_u": 180.0,            # ton (أقصى حمل للعمود الداخلي C2)
        "col_weight_factor": 1.00,# معامل وزن الأعمدة
        "q_all_net": 1.50,        # kg/cm² (إجهاد التربة الصافي المسموح به)
        "fcu": 250.0,             # kg/cm² (رتبة الخرسانة)
        "fy": 4000.0,             # kg/cm² (إجهاد خضوع حديد التسليح)
        "t_pc": 10.0,             # cm (سماكة الخرسانة العادية)
        "strap_b": 40.0,          # cm (عرض كمرة الشداد المائل)
        "strap_D": 170.0,         # cm (عمق كمرة الشداد المائل)
        "L1x": 2.95,              # m (بعد قاعدة الركن في اتجاه X)
        "L1y": 2.75,              # m (بعد قاعدة الركن في اتجاه Y)
        "t1": 80.0,               # cm (سماكة قاعدة الركن)
        "L2x": 2.85,              # m (بعد القاعدة الداخلية في اتجاه X)
        "L2y": 2.85,              # m (بعد القاعدة الداخلية في اتجاه Y)
        "t2": 60.0,               # cm (سماكة القاعدة الداخلية)
        "long_bar_dia": 22,       # mm (قطر الحديد الطولي للشداد)
        "stirrup_dia": 10,        # mm (قطر الكانات)
        "stirrup_per_m": 5,       # كانات/م
        "stirrup_spacing": 20.0,  # cm
        "trans_bar_dia": 16,      # mm (قطر حديد القواعد)
        "is_manual_override": False,
        "is_calculated": False,
    }

get_default_diagonal_strap_state = get_default_module_10_state
_M10_FALLBACK = get_default_module_10_state()


def get_default_module_11_state() -> dict:
    """
    Factory returning canonical default schema for module_11_ground_beam.
    Used for new project initialization and backward compatibility migrations.
    Units strictly follow ECP 203 metric standard: ton · kg · cm · m · kg/cm² · ton·m
    """
    return {
        "level_type": "Above Footing Level (أعلى منسوب القواعد / رقاب الأعمدة)",
        "support_condition": "Simply Supported (حر من الطرفين)",
        "L_m": 5.00,             # m (البحر الصافي للكمرة الأرضية)
        "b_cm": 25.0,            # cm (عرض قطاع الميدة)
        "t_cm": 60.0,            # cm (العمق التنفيذي المختار)
        "t_calc_cm": 60.0,       # cm (العمق التصميمي المحسوب)
        "auto_sync_depth": True, # المزامنة التلقائية مع العمق المحسوب
        "cover_cm": 4.0,         # cm (الغطاء الخرساني للأساسات)
        # At Footing Level params
        "t_footing_cm": 60.0,    # cm (عمق القاعدة المجاورة)
        "delta_settlement_mm": 10.0, # mm (الهبوط التفاضلي المتوقع)
        "q_all_soil": 1.50,      # kg/cm² (جهد التربة المسموح به)
        "soil_contact_type": "Clay / Medium Dense Sand (تربة طينية / رملية متوسطة)",
        "h_backfill_m": 1.0,     # m (ارتفاع الردم فوق الميدة)
        "has_wall_at_footing": True,
        # Wall & Masonry Loads (Both Levels)
        "has_wall": True,        # يوجد حائط طوب محمل على الميدة
        "h_wall_m": 3.00,        # m (ارتفاع حائط الدور الأرضي)
        "t_wall_cm": 12.0,       # cm (سماكة الحائط)
        "gamma_brick": 1.80,     # ton/m³ (كثافة الطوب والمونة)
        "w_add_dl": 0.0,         # ton/m (حمل ميت إضافي)
        "w_add_ll": 0.0,         # ton/m (حمل حي إضافي)
        # Materials
        "fcu": 250.0,            # kg/cm² (رتبة الخرسانة)
        "fy": 4000.0,            # kg/cm² (إجهاد خضوع حديد التسليح الرئيسي)
        "fy_stirrup": 2400.0,    # kg/cm² (إجهاد خضوع حديد الكانات)
        # Reinforcement
        "phi_bot_mm": 16,        # mm (قطر الحديد السفلي)
        "phi_top_mm": 12,        # mm (قطر الحديد العلوي)
        "phi_stirrup_mm": 8,     # mm (قطر الكانات)
        "stirrups_per_m": 6,     # عدد الكانات في المتر
        "n_stirrup_branches": 2, # عدد فروع الكانة (2 أو 4)
        "phi_side_mm": 10,       # mm (قطر براندات الانكماش الجانبية)
        "is_calculated": True,
    }

get_default_ground_beam_state = get_default_module_11_state
_M11_FALLBACK = get_default_module_11_state()


def get_default_module_12_state() -> dict:
    """
    Factory returning canonical default schema for module_12_brick_survey.
    Used for new project initialization and backward compatibility migrations.
    """
    return {
        "x_axes": [0.0, 4.0, 8.0],
        "y_axes": [0.0, 3.0, 6.0],
        "col_length_cm": 60.0,
        "col_width_cm": 30.0,
        "col_placed": [],
        "col_removed": [],
        "col_dirs": {},
        "col_shifts": {},
        "col_shifted": {},
        "wall_thickness": {},
        "wall_removed": [],
        "default_wall_height": 3.0,
        "parapet_wall_height": 1.0,
        "parapet_walls": [],
        "wall_heights": {},
        "windows": {},
        "doors": {},
        "next_op_id": 1,
        # نماذج الشبابيك: [{id, label, w_cm, h_cm, sill_cm}, ...]
        "window_types": [],
        # نماذج الأبواب: [{id, label, w_cm, h_cm}, ...]
        "door_types": [],
        # حصر الطوب — BOQ only (لا يُستخدم في الحسابات الإنشائية)
        "brick_type": "الطوب الأحمر الطفلي",
        "brick_size": "25×12×6",
        "mortar_thickness_cm": 1.0,
        "brick_custom_l": 25.0,
        "brick_custom_w": 12.0,
        "brick_custom_h": 6.0,
        # أوجه المحارة المحددة لكل حائط: {"i1,j1,i2,j2": ["أعلى" | "أسفل" | "يمين" | "يسار"]}
        "plaster_faces": {},
        "col_props": {},
        "deleted_cols_history": {},
        # أسعار الخامات ومصنعيات المباني (EGP)
        "price_brick_per_thousand": 2500.0,
        "price_sand_per_m3": 200.0,
        "price_cement_per_ton": 4000.0,
    }


get_default_brick_survey_state = get_default_module_12_state
_M12_FALLBACK = get_default_module_12_state()


def get_default_module_15_state() -> dict:
    """
    Factory returning canonical default schema for module_15_masonry_plaster.
    Starts with NO walls and NO columns by default.
    """
    return {
        "x_axes": [0.0, 4.0, 8.0],
        "y_axes": [0.0, 3.0, 6.0],
        "col_length_cm": 60.0,
        "col_width_cm": 25.0,
        "new_col_b": 25.0,
        "new_col_t": 60.0,
        "col_placed": [],
        "col_removed": [],
        "col_dirs": {},
        "col_shifts": {},
        "col_shifted": {},
        "walls_placed": [],
        "wall_thickness": {},
        "wall_removed": [],
        "default_wall_height": 3.0,
        "parapet_wall_height": 1.0,
        "parapet_walls": [],
        "wall_heights": {},
        "windows": {},
        "doors": {},
        "next_op_id": 1,
        "window_types": [],
        "door_types": [],
        "brick_type": "الطوب الأحمر الطفلي",
        "brick_size": "25×12×6",
        "mortar_thickness_cm": 1.0,
        "brick_custom_l": 25.0,
        "brick_custom_w": 12.0,
        "brick_custom_h": 6.0,
        "plaster_faces": {},
        "col_props": {},
        "deleted_cols_history": {},
        "price_brick_per_thousand": 2500.0,
        "price_sand_per_m3": 200.0,
        "price_cement_per_ton": 4000.0,
        "price_plaster_labor_per_m2": 70.0,
        "uploaded_image_b64": "",
        "uploaded_image_name": "",
        "uploaded_image_type": "image/png",
        "uploaded_image_size_kb": 0.0,
        "uploaded_image_w": None,
        "uploaded_image_h": None,
        "named_spaces": [],
        "merged_wall_label_style": "single",
        "item_descriptions": {},
        "plaster_qty_factor": 1.00,
        "manual_boq_items": [],
        "mod15_project_rates": {},
        "mod15_selected_fm_codes": [],
        "mod15_fm_quantities": {},
        "mod15_deleted_boq_codes": [],
        "mod15_saved_row_cache": {},
    }

get_default_masonry_plaster_state = get_default_module_15_state
_M15_FALLBACK = get_default_module_15_state()



def _parse_m12_coord_tuple(val):
    """Safely parse coordinates from tuple, list, or string format into an int tuple."""
    if isinstance(val, (tuple, list)):
        try:
            return tuple(int(x) for x in val)
        except (ValueError, TypeError):
            return None
    if isinstance(val, str):
        cleaned = val.strip("()[] \t\r\n")
        if cleaned:
            try:
                parts = tuple(int(x.strip()) for x in cleaned.split(",") if x.strip())
                return parts if parts else None
            except (ValueError, TypeError):
                return None
    return None


def _serialize_module_12_state(state: dict) -> dict:
    """Convert Python set and tuple-keyed session state into JSON-serializable primitives."""
    x_axes = [float(x) for x in state.get("m12_x_axes", [0.0, 4.0, 8.0])]
    y_axes = [float(y) for y in state.get("m12_y_axes", [0.0, 3.0, 6.0])]
    col_length_cm = float(state.get("m12_col_length_cm", 60.0))
    col_width_cm = float(state.get("m12_col_width_cm", 30.0))

    col_placed = []
    for item in state.get("m12_col_placed", set()):
        t = _parse_m12_coord_tuple(item)
        if t and len(t) == 2:
            col_placed.append(list(t))

    col_removed = []
    for item in state.get("m12_col_removed", set()):
        t = _parse_m12_coord_tuple(item)
        if t and len(t) == 2:
            col_removed.append(list(t))

    col_dirs = {}
    for k, v in state.get("m12_col_dirs", {}).items():
        t = _parse_m12_coord_tuple(k)
        if t and len(t) == 2:
            col_dirs[f"{t[0]},{t[1]}"] = str(v)

    col_shifts = {}
    for k, v in state.get("m12_col_shifts", {}).items():
        t = _parse_m12_coord_tuple(k)
        if t and len(t) == 2 and isinstance(v, dict):
            col_shifts[f"{t[0]},{t[1]}"] = {
                "shift_x": str(v.get("shift_x", "متمركز على المحور (Centered)")),
                "shift_y": str(v.get("shift_y", "متمركز على المحور (Centered)")),
            }

    col_shifted = {}
    for k, v in state.get("m12_col_shifted", {}).items():
        t = _parse_m12_coord_tuple(k)
        if t and len(t) == 2:
            col_shifted[f"{t[0]},{t[1]}"] = [float(v[0]), float(v[1])]

    wall_thickness = {}
    for k, v in state.get("m12_wall_thickness", {}).items():
        t = _parse_m12_coord_tuple(k)
        if t and len(t) == 4:
            wall_thickness[f"{t[0]},{t[1]},{t[2]},{t[3]}"] = int(v)

    wall_removed = []
    for item in state.get("m12_wall_removed", set()):
        t = _parse_m12_coord_tuple(item)
        if t and len(t) == 4:
            wall_removed.append(list(t))

    default_wall_height = float(state.get("m12_default_wall_height", state.get("m12_default_h_input", 3.0)))
    parapet_wall_height = float(state.get("m12_parapet_wall_height", state.get("m12_parapet_h_input", 1.0)))

    parapet_walls = []
    for item in state.get("m12_parapet_walls", set()):
        t = _parse_m12_coord_tuple(item)
        if t and len(t) == 4:
            parapet_walls.append(list(t))

    wall_heights = {}
    for k, v in state.get("m12_wall_heights", {}).items():
        t = _parse_m12_coord_tuple(k)
        if t and len(t) == 4:
            wall_heights[f"{t[0]},{t[1]},{t[2]},{t[3]}"] = float(v)

    windows = {}
    for k, win_list in state.get("m12_windows", {}).items():
        t = _parse_m12_coord_tuple(k)
        if t and len(t) == 4 and isinstance(win_list, list):
            clean_wins = []
            for w in win_list:
                wd = dict(w)
                wd["id"] = str(wd.get("id", ""))
                wd["name"] = str(wd.get("name", ""))
                wd["type_label"] = str(wd.get("type_label", "W1"))
                wd["w_m"] = float(wd.get("w_m", 1.0))
                wd["h_m"] = float(wd.get("h_m", 1.2))
                wd["pos_m"] = float(wd.get("pos_m", 0.0))
                wd["sill_m"] = float(wd.get("sill_m", 0.9))
                wd["removed"] = bool(wd.get("removed", False))
                clean_wins.append(wd)
            windows[f"{t[0]},{t[1]},{t[2]},{t[3]}"] = clean_wins

    doors = {}
    for k, door_list in state.get("m12_doors", {}).items():
        t = _parse_m12_coord_tuple(k)
        if t and len(t) == 4 and isinstance(door_list, list):
            clean_doors = []
            for d in door_list:
                dd = dict(d)
                dd["id"] = str(dd.get("id", ""))
                dd["name"] = str(dd.get("name", ""))
                dd["type_label"] = str(dd.get("type_label", "D1"))
                dd["w_m"] = float(dd.get("w_m", 0.9))
                dd["h_m"] = float(dd.get("h_m", 2.1))
                dd["pos_m"] = float(dd.get("pos_m", 0.0))
                dd["leaf_dir"] = str(dd.get("leaf_dir", "أعلى"))
                dd["hinge_dir"] = str(dd.get("hinge_dir", "يسار"))
                dd["removed"] = bool(dd.get("removed", False))
                clean_doors.append(dd)
            doors[f"{t[0]},{t[1]},{t[2]},{t[3]}"] = clean_doors


    next_op_id = int(state.get("m12_next_op_id", 1))

    # نماذج الشبابيك والأبواب
    window_types = []
    for wt in state.get("m12_window_types", []):
        window_types.append({
            "id": str(wt.get("id", "")),
            "label": str(wt.get("label", "")),
            "w_cm": float(wt.get("w_cm", 100.0)),
            "h_cm": float(wt.get("h_cm", 120.0)),
            "sill_cm": float(wt.get("sill_cm", 90.0)),
        })

    door_types = []
    for dt in state.get("m12_door_types", []):
        door_types.append({
            "id": str(dt.get("id", "")),
            "label": str(dt.get("label", "")),
            "w_cm": float(dt.get("w_cm", 90.0)),
            "h_cm": float(dt.get("h_cm", 210.0)),
        })

    # بيانات الطوب — BOQ فقط
    brick_type = str(state.get("m12_brick_type", "الطوب الأحمر الطفلي"))
    brick_size = str(state.get("m12_brick_size", "25×12×6"))
    mortar_thickness_cm = float(state.get("m12_mortar_thickness_cm", 1.0))
    brick_custom_l = float(state.get("m12_brick_custom_l", 25.0))
    brick_custom_w = float(state.get("m12_brick_custom_w", 12.0))
    brick_custom_h = float(state.get("m12_brick_custom_h", 6.0))

    plaster_faces = {}
    for k, v in state.get("m12_plaster_faces", {}).items():
        t = _parse_m12_coord_tuple(k)
        if t and len(t) == 4 and isinstance(v, (list, tuple, set)):
            plaster_faces[f"{t[0]},{t[1]},{t[2]},{t[3]}"] = [str(face) for face in v]

    return {
        "x_axes": x_axes,
        "y_axes": y_axes,
        "col_length_cm": col_length_cm,
        "col_width_cm": col_width_cm,
        "col_placed": col_placed,
        "col_removed": col_removed,
        "col_dirs": col_dirs,
        "col_shifts": col_shifts,
        "col_shifted": col_shifted,
        "wall_thickness": wall_thickness,
        "wall_removed": wall_removed,
        "default_wall_height": default_wall_height,
        "parapet_wall_height": parapet_wall_height,
        "parapet_walls": parapet_walls,
        "wall_heights": wall_heights,
        "windows": windows,
        "doors": doors,
        "next_op_id": next_op_id,
        "window_types": window_types,
        "door_types": door_types,
        "brick_type": brick_type,
        "brick_size": brick_size,
        "mortar_thickness_cm": mortar_thickness_cm,
        "brick_custom_l": brick_custom_l,
        "brick_custom_w": brick_custom_w,
        "brick_custom_h": brick_custom_h,
        "plaster_faces": plaster_faces,
        "price_brick_per_thousand": float(state.get("m12_price_brick_per_thousand", 2500.0)),
        "price_sand_per_m3": float(state.get("m12_price_sand_per_m3", 200.0)),
        "price_cement_per_ton": float(state.get("m12_price_cement_per_ton", 4000.0)),
        "uploaded_image_b64": str(state.get("m12_uploaded_image_b64", "")),
        "uploaded_image_name": str(state.get("m12_uploaded_image_name", "")),
        "uploaded_image_type": str(state.get("m12_uploaded_image_type", "image/png")),
        "col_props": {
            f"{_parse_m12_coord_tuple(k)[0]},{_parse_m12_coord_tuple(k)[1]}": dict(v)
            for k, v in state.get("m12_col_props", {}).items()
            if _parse_m12_coord_tuple(k) and len(_parse_m12_coord_tuple(k)) == 2 and isinstance(v, dict)
        },
        "deleted_cols_history": {
            f"{_parse_m12_coord_tuple(k)[0]},{_parse_m12_coord_tuple(k)[1]}": dict(v)
            for k, v in state.get("m12_deleted_cols_history", {}).items()
            if _parse_m12_coord_tuple(k) and len(_parse_m12_coord_tuple(k)) == 2 and isinstance(v, dict)
        },
    }



def _deserialize_module_12_state(data: dict) -> dict:
    """Convert JSON-stored dict back into tuple-keyed and set session state items."""
    schema = get_default_module_12_state()
    if not isinstance(data, dict):
        data = dict(schema)

    x_axes = [float(x) for x in data.get("x_axes", schema["x_axes"])]
    y_axes = [float(y) for y in data.get("y_axes", schema["y_axes"])]
    if len(x_axes) < 2:
        x_axes = list(schema["x_axes"])
    if len(y_axes) < 2:
        y_axes = list(schema["y_axes"])

    col_length_cm = float(data.get("col_length_cm", schema.get("col_length_cm", 60.0)))
    col_width_cm = float(data.get("col_width_cm", schema.get("col_width_cm", 30.0)))

    col_plc = set()
    for item in data.get("col_placed", []):
        t = _parse_m12_coord_tuple(item)
        if t and len(t) == 2:
            col_plc.add(t)

    col_rem = set()
    for item in data.get("col_removed", []):
        t = _parse_m12_coord_tuple(item)
        if t and len(t) == 2:
            col_rem.add(t)

    col_dirs = {}
    for k, v in data.get("col_dirs", {}).items():
        t = _parse_m12_coord_tuple(k)
        if t and len(t) == 2:
            col_dirs[t] = str(v)

    col_shifts = {}
    for k, v in data.get("col_shifts", {}).items():
        t = _parse_m12_coord_tuple(k)
        if t and len(t) == 2 and isinstance(v, dict):
            col_shifts[t] = {
                "shift_x": str(v.get("shift_x", "متمركز على المحور (Centered)")),
                "shift_y": str(v.get("shift_y", "متمركز على المحور (Centered)")),
            }

    col_shifted = {}
    for k, v in data.get("col_shifted", {}).items():
        t = _parse_m12_coord_tuple(k)
        if t and len(t) == 2:
            col_shifted[t] = (float(v[0]), float(v[1]))

    wall_thick = {}
    for k, v in data.get("wall_thickness", {}).items():
        t = _parse_m12_coord_tuple(k)
        if t and len(t) == 4:
            wall_thick[t] = int(v)

    wall_rem = set()
    for item in data.get("wall_removed", []):
        t = _parse_m12_coord_tuple(item)
        if t and len(t) == 4:
            wall_rem.add(t)

    def_h = float(data.get("default_wall_height", schema["default_wall_height"]))
    parapet_h = float(data.get("parapet_wall_height", schema.get("parapet_wall_height", 1.0)))

    parapet_walls = set()
    for item in data.get("parapet_walls", []):
        t = _parse_m12_coord_tuple(item)
        if t and len(t) == 4:
            parapet_walls.add(t)

    wall_heights = {}
    for k, v in data.get("wall_heights", {}).items():
        t = _parse_m12_coord_tuple(k)
        if t and len(t) == 4:
            wall_heights[t] = float(v)

    windows = {}
    for k, win_list in data.get("windows", {}).items():
        t = _parse_m12_coord_tuple(k)
        if t and len(t) == 4 and isinstance(win_list, list):
            windows[t] = [dict(w) for w in win_list]

    doors = {}
    for k, door_list in data.get("doors", {}).items():
        t = _parse_m12_coord_tuple(k)
        if t and len(t) == 4 and isinstance(door_list, list):
            doors[t] = [dict(d) for d in door_list]

    next_op_id = int(data.get("next_op_id", 1))

    # نماذج الشبابيك والأبواب
    window_types = []
    for wt in data.get("window_types", []):
        if isinstance(wt, dict):
            window_types.append({
                "id": str(wt.get("id", "")),
                "label": str(wt.get("label", "")),
                "w_cm": float(wt.get("w_cm", 100.0)),
                "h_cm": float(wt.get("h_cm", 120.0)),
                "sill_cm": float(wt.get("sill_cm", 90.0)),
            })

    door_types = []
    for dt in data.get("door_types", []):
        if isinstance(dt, dict):
            door_types.append({
                "id": str(dt.get("id", "")),
                "label": str(dt.get("label", "")),
                "w_cm": float(dt.get("w_cm", 90.0)),
                "h_cm": float(dt.get("h_cm", 210.0)),
            })

    # بيانات الطوب — BOQ فقط
    brick_type = str(data.get("brick_type", schema.get("brick_type", "الطوب الأحمر الطفلي")))
    brick_size = str(data.get("brick_size", schema.get("brick_size", "25×12×6")))
    mortar_thickness_cm = float(data.get("mortar_thickness_cm", schema.get("mortar_thickness_cm", 1.0)))
    brick_custom_l = float(data.get("brick_custom_l", schema.get("brick_custom_l", 25.0)))
    brick_custom_w = float(data.get("brick_custom_w", schema.get("brick_custom_w", 12.0)))
    brick_custom_h = float(data.get("brick_custom_h", schema.get("brick_custom_h", 6.0)))

    plaster_faces = {}
    for k, v in data.get("plaster_faces", {}).items():
        t = _parse_m12_coord_tuple(k)
        if t and len(t) == 4 and isinstance(v, list):
            plaster_faces[t] = [str(face) for face in v]

    col_props = {}
    for k, v in data.get("col_props", {}).items():
        t = _parse_m12_coord_tuple(k)
        if t and len(t) == 2 and isinstance(v, dict):
            col_props[t] = dict(v)

    deleted_cols_history = {}
    for k, v in data.get("deleted_cols_history", {}).items():
        t = _parse_m12_coord_tuple(k)
        if t and len(t) == 2 and isinstance(v, dict):
            deleted_cols_history[t] = dict(v)

    return {
        "m12_x_axes": x_axes,
        "m12_y_axes": y_axes,
        "m12_col_length_cm": col_length_cm,
        "m12_col_width_cm": col_width_cm,
        "m12_col_placed": col_plc,
        "m12_col_removed": col_rem,
        "m12_col_dirs": col_dirs,
        "m12_col_shifts": col_shifts,
        "m12_col_shifted": col_shifted,
        "m12_col_props": col_props,
        "m12_deleted_cols_history": deleted_cols_history,
        "m12_wall_thickness": wall_thick,
        "m12_wall_removed": wall_rem,
        "m12_default_wall_height": def_h,
        "m12_parapet_wall_height": parapet_h,
        "m12_parapet_walls": parapet_walls,
        "m12_wall_heights": wall_heights,
        "m12_windows": windows,
        "m12_doors": doors,
        "m12_next_op_id": next_op_id,
        "m12_window_types": window_types,
        "m12_door_types": door_types,
        "m12_brick_type": brick_type,
        "m12_brick_size": brick_size,
        "m12_mortar_thickness_cm": mortar_thickness_cm,
        "m12_brick_custom_l": brick_custom_l,
        "m12_brick_custom_w": brick_custom_w,
        "m12_brick_custom_h": brick_custom_h,
        "m12_plaster_faces": plaster_faces,
        "m12_price_brick_per_thousand": float(data.get("price_brick_per_thousand", schema.get("price_brick_per_thousand", 2500.0))),
        "m12_price_sand_per_m3": float(data.get("price_sand_per_m3", schema.get("price_sand_per_m3", 200.0))),
        "m12_price_cement_per_ton": float(data.get("price_cement_per_ton", schema.get("price_cement_per_ton", 4000.0))),
        "m12_uploaded_image_b64": _resolve_nested_image_b64(data, str(schema.get("uploaded_image_b64", ""))),
        "m12_uploaded_image_name": str(data.get("uploaded_image_name", "")),
        "m12_uploaded_image_type": str(data.get("uploaded_image_type", "image/png")),
    }



def migrate_remove_module_8_in_project_dict(pdata_dict: dict) -> bool:
    """
    Legacy migration stub: all current modules (0..12, 14) use fixed canonical indices
    (where idx 7 = Module 8 Raft Foundations, idx 8 = Module 9 Ground Slabs,
    idx 9 = Module 10 Circular Tank, idx 10 = Module 11 Standalone Flat Slabs).
    Never decrement indices > 7 or strip idx 7.
    """
    if not isinstance(pdata_dict, dict):
        return False
    if not pdata_dict.get("_schema_mod8_removed", False):
        pdata_dict["_schema_mod8_removed"] = True
    return False


migrate_module_8_in_project_dict = migrate_remove_module_8_in_project_dict



def migrate_module_12_in_project_dict(pdata_dict: dict) -> bool:
    """
    Seamless migration patch for Module 12 (Brick & Plastering Survey):
    Inspects if 'module_12_brick_survey' exists in project dictionary.
    If missing, appends default schema.
    Fills any missing keys if schema was updated.
    Returns True if pdata_dict was modified.
    """
    if not isinstance(pdata_dict, dict):
        return False

    modified = False
    schema = get_default_module_12_state()
    nested = pdata_dict.get("module_12_brick_survey")

    if not isinstance(nested, dict):
        pdata_dict["module_12_brick_survey"] = dict(schema)
        modified = True
    else:
        for k, v in schema.items():
            if k not in nested:
                nested[k] = v
                modified = True

        if not isinstance(nested.get("x_axes"), list) or len(nested.get("x_axes", [])) < 2:
            nested["x_axes"] = schema["x_axes"]
            modified = True
        if not isinstance(nested.get("y_axes"), list) or len(nested.get("y_axes", [])) < 2:
            nested["y_axes"] = schema["y_axes"]
            modified = True

        # ─── إذا لم تكن col_placed موجودة أو كانت None يتم تهيئتها كقائمة فارغة [] بدون أعمدة ───
        if "col_placed" not in nested or nested.get("col_placed") is None:
            nested["col_placed"] = []
            modified = True

        if _offload_nested_image_b64(nested):
            modified = True

    return modified


def migrate_module_15_in_project_dict(pdata_dict: dict) -> bool:
    """
    Seamless migration patch for Module 15 (Masonry & Plastering Survey):
    Inspects if 'module_15_masonry_plaster' exists in project dictionary.
    If missing, appends default schema.
    Fills any missing keys if schema was updated.
    Returns True if pdata_dict was modified.
    """
    if not isinstance(pdata_dict, dict):
        return False

    modified = False
    schema = get_default_module_15_state()
    nested = pdata_dict.get("module_15_masonry_plaster")

    if not isinstance(nested, dict):
        pdata_dict["module_15_masonry_plaster"] = dict(schema)
        modified = True
    else:
        for k, v in schema.items():
            if k not in nested:
                nested[k] = v
                modified = True

        if not isinstance(nested.get("x_axes"), list) or len(nested.get("x_axes", [])) < 2:
            nested["x_axes"] = schema["x_axes"]
            modified = True
        if not isinstance(nested.get("y_axes"), list) or len(nested.get("y_axes", [])) < 2:
            nested["y_axes"] = schema["y_axes"]
            modified = True

        if "col_placed" not in nested or nested.get("col_placed") is None:
            nested["col_placed"] = []
            modified = True

        if _offload_nested_image_b64(nested):
            modified = True

    return modified


def get_default_module_16_state() -> dict:
    """Factory returning canonical default schema for module_16_integrated_boq."""
    return {
        "m16_master_project_name": "",
        "m16_m1_project_count": 1,
        "m16_m15_project_count": 1,
        "m16_m1_selected_projects": [],
        "m16_m15_selected_projects": [],
        "m16_unit_rate_overrides": {},
    }


def migrate_module_16_in_project_dict(pdata_dict: dict) -> bool:
    """
    Seamless idempotent migration patch for Module 16 (Integrated Survey and Cost Estimate):
    Ensures per-project Module 16 persistence fields (`m16_unit_rate_overrides`, etc.)
    exist cleanly without altering existing saved selections or auto-enabling Module 16 on old projects.
    """
    if not isinstance(pdata_dict, dict):
        return False

    modified = False
    if not pdata_dict.get("_schema_mod16_added", False):
        pdata_dict["_schema_mod16_added"] = True
        modified = True
    if "m16_unit_rate_overrides" not in pdata_dict or not isinstance(pdata_dict.get("m16_unit_rate_overrides"), dict):
        pdata_dict["m16_unit_rate_overrides"] = {}
        modified = True
    return modified


def _is_additional_boq_code(code: Any) -> bool:
    cu = str(code or "").strip().upper()
    return cu.startswith(("SM-", "FM-"))


def _is_additional_boq_record(rec: Any) -> bool:
    if not isinstance(rec, dict):
        return False
    code_u = str(
        rec.get("كود البند")
        or rec.get("db_code")
        or rec.get("code")
        or ""
    ).strip().upper()
    if code_u.startswith(("SM-", "FM-")):
        return True
    item_type = str(
        rec.get("نوع البند")
        or rec.get("item_type")
        or ""
    ).strip().lower()
    if any(tok in item_type for tok in ("إضافي", "اضافي", "additional", "custom")):
        return True
    if bool(rec.get("is_manual", False)):
        return True
    return False


def _purge_additional_from_target_dict(target: dict) -> bool:
    """
    Purge legacy project-level SM-# / FM-# additional items from a project dict (or nested m15 dict),
    strictly preserving all basic items (SA-# / FA-#), their computed quantities, and SA-#/FA-# rates.
    NEVER touches `data/boq_templates_master.json`.
    """
    if not isinstance(target, dict):
        return False
    changed = False

    # 1. Clear legacy selected/added additional item lists & quantities
    for list_k in (
        "mod1_selected_sm_codes",
        "mod15_selected_fm_codes",
        "mod1_added_items",
        "mod15_added_items",
        "added_items",
        "custom_items",
        "extra_boq_items",
        "extra_items",
        "cw_manual_boq_items",
        "manual_boq_items",
    ):
        if list_k in target and isinstance(target[list_k], list) and len(target[list_k]) > 0:
            target[list_k] = []
            changed = True

    # Also clear any project-prefixed legacy manual BOQ item lists
    for k in list(target.keys()):
        if isinstance(k, str) and (
            k.endswith("_cw_manual_boq_items")
            or k.endswith("_manual_boq_items")
        ):
            if isinstance(target[k], list) and len(target[k]) > 0:
                target[k] = []
                changed = True

    for qty_k in ("mod1_sm_quantities", "mod15_fm_quantities"):
        if qty_k in target and isinstance(target[qty_k], dict) and len(target[qty_k]) > 0:
            target[qty_k] = {}
            changed = True

    # 2. Remove SM-# / FM-# codes from deleted-items restoration lists (keep SA-# / FA-# intact)
    for del_k in (
        "mod1_deleted_boq_codes",
        "mod15_deleted_boq_codes",
        "mod1_deleted_items",
        "mod15_deleted_items",
    ):
        if del_k in target and isinstance(target[del_k], list) and target[del_k]:
            cleaned_del = [c for c in target[del_k] if not _is_additional_boq_code(c)]
            if len(cleaned_del) != len(target[del_k]):
                target[del_k] = cleaned_del
                changed = True

    # 3. Remove SM-# / FM-# entries from deleted row caches (keep SA-# / FA-# intact)
    for cache_k in ("mod1_deleted_row_cache", "mod15_saved_row_cache"):
        if cache_k in target and isinstance(target[cache_k], dict) and target[cache_k]:
            cleaned_cache = {
                k: v for k, v in target[cache_k].items()
                if not _is_additional_boq_code(k)
            }
            if len(cleaned_cache) != len(target[cache_k]):
                target[cache_k] = cleaned_cache
                changed = True

    # 4. Remove ONLY SM-# / FM-# rate overrides from project rate dicts (keep all SA-# / FA-# rates)
    for rate_k in ("mod1_project_rates", "mod15_project_rates", "custom_rates"):
        if rate_k in target and isinstance(target[rate_k], dict) and target[rate_k]:
            cleaned_rates = {
                k: v for k, v in target[rate_k].items()
                if not _is_additional_boq_code(k)
            }
            if len(cleaned_rates) != len(target[rate_k]):
                target[rate_k] = cleaned_rates
                changed = True

    # 5. Strip SM-# / FM-# records from saved BOQ snapshots (keep all SA-# / FA-# & computed quantities)
    for snap_k in ("mod1_boq_saved", "mod15_boq_saved"):
        snap = target.get(snap_k)
        if isinstance(snap, dict) and isinstance(snap.get("records"), list) and snap["records"]:
            cleaned_recs = [r for r in snap["records"] if not _is_additional_boq_record(r)]
            if len(cleaned_recs) != len(snap["records"]):
                snap["records"] = cleaned_recs
                snap.pop("sig", None)
                changed = True

    return changed


def purge_legacy_additional_items_from_project_dict(pdata_dict: dict) -> bool:
    """
    One-time idempotent migration (Prompt #40) that purges legacy project-level SM-# & FM-#
    additional items from a single project's data dict while keeping all SA-# / FA-# basic items,
    their computed quantities, and `data/boq_templates_master.json` 100% untouched.
    """
    if not isinstance(pdata_dict, dict):
        return False
    if pdata_dict.get("_schema_legacy_additional_purged_v40", False):
        return False

    _purge_additional_from_target_dict(pdata_dict)
    m15_nested = pdata_dict.get("module_15_masonry_plaster")
    if isinstance(m15_nested, dict):
        _purge_additional_from_target_dict(m15_nested)

    pdata_dict["_schema_legacy_additional_purged_v40"] = True
    return True


def _clear_project_boq_session_keys() -> None:
    """Clear per-project Module 1 & Module 15 BOQ session keys on project switch or legacy purge."""
    for _k in (
        "mod1_selected_sm_codes",
        "mod1_sm_quantities",
        "mod1_deleted_boq_codes",
        "mod1_deleted_row_cache",
        "mod1_project_rates",
        "mod1_added_items",
        "mod15_selected_fm_codes",
        "mod15_fm_quantities",
        "mod15_deleted_boq_codes",
        "mod15_saved_row_cache",
        "mod15_project_rates",
        "mod15_added_items",
    ):
        st.session_state.pop(_k, None)


def purge_legacy_additional_items_from_projects() -> dict:
    """
    Safe, idempotent cleanup routine (Prompt #40) operating EXCLUSIVELY on saved project files
    (`profiles.json` and `user_settings.json`) and active project session states.
    Explicitly NEVER opens, modifies, or touches `data/boq_templates_master.json`.
    """
    summary = {"projects_checked": 0, "projects_purged": 0, "user_settings_purged": False}

    # 1. Clean all projects in profiles.json (via load_profiles_data / save_profiles_data)
    data = load_profiles_data()
    profiles = data.get("profiles", {}) if isinstance(data, dict) else {}
    modified = False
    for _pname, pinfo in profiles.items():
        if not isinstance(pinfo, dict):
            continue
        pdata_dict = pinfo.get("data")
        if not isinstance(pdata_dict, dict):
            continue
        summary["projects_checked"] += 1
        if purge_legacy_additional_items_from_project_dict(pdata_dict):
            summary["projects_purged"] += 1
            modified = True

    if modified:
        save_profiles_data(data)

    # 2. Clean legacy SM-# / FM-# entries in user_settings.json if present (never touching data/boq_templates_master.json)
    try:
        if os.path.isfile(SETTINGS_FILE):
            with open(SETTINGS_FILE, "r", encoding="utf-8") as sf:
                us_data = json.load(sf)
            if isinstance(us_data, dict) and not us_data.get("_schema_legacy_additional_purged_v40", False):
                us_changed = _purge_additional_from_target_dict(us_data)
                m15_us = us_data.get("module_15_masonry_plaster")
                if isinstance(m15_us, dict) and _purge_additional_from_target_dict(m15_us):
                    us_changed = True
                us_data["_schema_legacy_additional_purged_v40"] = True
                if us_changed:
                    with open(SETTINGS_FILE, "w", encoding="utf-8") as sf_out:
                        json.dump(us_data, sf_out, ensure_ascii=False, indent=2)
                    summary["user_settings_purged"] = True
    except Exception:
        pass

    # 3. Clear any stale legacy SM-# / FM-# session_state entries & cached Module 16 registries
    try:
        if summary["projects_purged"] > 0 or summary["user_settings_purged"]:
            _clear_project_boq_session_keys()
            st.session_state.pop("mod1_projects", None)
            st.session_state.pop("mod15_projects", None)
    except Exception:
        pass

    return summary


def get_default_project_state(project_name: str = "", owner_name: str = "") -> dict:
    """Return fresh default project state with all module schemas initialized."""
    d = dict(ECP_DEFAULTS)
    d["_schema_mod8_removed"] = True
    d["_schema_mod16_added"] = True
    d["_schema_legacy_additional_purged_v40"] = True
    # Zero Column State: new projects start with axes only (no auto-placed columns)
    d["fs_zero_col_mode"] = True
    d["fs_placed_cols"] = []
    d["fs_col_props"] = {}
    d["fs_removed_cols"] = []
    d["fs_col_transforms"] = {}
    d["fs_edge_columns"] = {}
    d["fs_drop_beams"] = []
    d["module_9_strap_footing"] = get_default_module_9_state()
    d["module_10_diagonal_strap"] = get_default_module_10_state()
    d["module_11_ground_beam"] = get_default_module_11_state()
    d["module_12_brick_survey"] = get_default_module_12_state()
    d["module_15_masonry_plaster"] = get_default_module_15_state()
    if project_name:
        d["apartment_name"] = project_name
        d["cs_project_name"] = project_name
    if owner_name:
        d["cs_owner_name"] = owner_name
    return d

init_new_project = get_default_project_state


def migrate_module_11_in_project_dict(pdata_dict: dict) -> bool:
    """
    Seamless migration patch for Module 11 (Ground Beam Design & Detailing):
    Inspects if 'module_11_ground_beam' exists in project dictionary.
    If missing, appends default schema.
    Fills any missing keys if schema was updated.
    Returns True if pdata_dict was modified.
    """
    if not isinstance(pdata_dict, dict):
        return False

    modified = False
    schema = get_default_module_11_state()
    nested = pdata_dict.get("module_11_ground_beam")

    if not isinstance(nested, dict):
        pdata_dict["module_11_ground_beam"] = dict(schema)
        modified = True
    else:
        for k, v in schema.items():
            if k not in nested:
                nested[k] = v
                modified = True

        if float(nested.get("b_cm", 0)) < 15.0:
            nested["b_cm"] = schema["b_cm"]
            modified = True
        if float(nested.get("t_cm", 0)) < 25.0:
            nested["t_cm"] = schema["t_cm"]
            modified = True
        if float(nested.get("L_m", 0)) < 1.0:
            nested["L_m"] = schema["L_m"]
            modified = True
        if float(nested.get("q_all_soil", 1.50)) >= 5.0:
            nested["q_all_soil"] = round(float(nested["q_all_soil"]) / 10.0, 2)
            modified = True

    return modified


def migrate_module_10_in_project_dict(pdata_dict: dict) -> bool:
    """
    Seamless migration patch for Module 10 (Corner Footing with Diagonal Strap):
    Inspects if 'module_10_diagonal_strap' exists in project dictionary.
    If missing, appends default schema.
    Fills any missing keys if schema was updated.
    Returns True if pdata_dict was modified.
    """
    if not isinstance(pdata_dict, dict):
        return False

    modified = False
    schema = get_default_module_10_state()
    nested = pdata_dict.get("module_10_diagonal_strap")

    if not isinstance(nested, dict):
        pdata_dict["module_10_diagonal_strap"] = dict(schema)
        modified = True
    else:
        for k, v in schema.items():
            if k not in nested:
                nested[k] = v
                modified = True

        # Guard against corrupted dimensions (< 1.0m)
        for dim_k in ("L1x", "L1y", "L2x", "L2y"):
            if float(nested.get(dim_k, 0)) < 1.0:
                nested[dim_k] = schema[dim_k]
                modified = True
        for thk_k in ("t1", "t2"):
            if float(nested.get(thk_k, 0)) < 30.0:
                nested[thk_k] = schema[thk_k]
                modified = True
        if float(nested.get("strap_D", 0)) < 50.0:
            nested["strap_D"] = schema["strap_D"]
            modified = True

    return modified


def migrate_module_9_in_project_dict(pdata_dict: dict) -> bool:
    """
    Seamless migration patch for backward compatibility:
    Inspects if 'module_9_strap_footing' exists in project dictionary.
    If missing (e.g. older project files), appends default schema,
    migrating any legacy flat m9_* keys.
    Fills any missing keys if schema was updated.
    Automatically migrates legacy SI units (kN, MPa, m) to metric (ton, kg, cm, kg/cm²).
    Returns True if pdata_dict was modified.
    """
    if not isinstance(pdata_dict, dict):
        return False

    modified = False
    schema = get_default_module_9_state()
    nested = pdata_dict.get("module_9_strap_footing")

    if not isinstance(nested, dict):
        nested = dict(schema)
        # Migrate from any flat keys previously stored
        for cfg_key, m9_key in _M9_CFG_MAP.items():
            val = pdata_dict.get(cfg_key)
            if val is not None:
                nested[m9_key] = val
        if "m9_L1_ov" in pdata_dict and pdata_dict["m9_L1_ov"] is not None:
            nested["L1_override"] = pdata_dict["m9_L1_ov"]
            nested["L1_ov"] = pdata_dict["m9_L1_ov"]
        pdata_dict["module_9_strap_footing"] = nested
        modified = True
    else:
        for k, v in schema.items():
            if k not in nested:
                nested[k] = v
                modified = True
        for cfg_key, m9_key in _M9_CFG_MAP.items():
            val = pdata_dict.get(cfg_key)
            if val is not None and m9_key not in nested:
                nested[m9_key] = val
                modified = True

    # Automatic Unit Conversion Migration (kN -> ton, MPa -> kg/cm², m -> cm)
    if nested.get("P1_w", 0) >= 300:
        nested["P1_w"] = round(float(nested["P1_w"]) / 10.0, 1)
        nested["P1_u"] = round(float(nested.get("P1_u", 1200.0)) / 10.0, 1)
        nested["P2_w"] = round(float(nested.get("P2_w", 1200.0)) / 10.0, 1)
        nested["P2_u"] = round(float(nested.get("P2_u", 1800.0)) / 10.0, 1)
        modified = True
    if nested.get("q_all_net", 0) >= 20:
        nested["q_all_net"] = round(float(nested["q_all_net"]) / 100.0, 2)
        modified = True
    if 0 < nested.get("fcu", 0) <= 100:
        nested["fcu"] = round(float(nested["fcu"]) * 10.0, 0)
        modified = True
    if 0 < nested.get("fy", 0) <= 1000:
        nested["fy"] = round(float(nested["fy"]) * 10.0, 0)
        modified = True
    if 0 < nested.get("a1", 0) <= 2.0:
        nested["a1"] = round(float(nested["a1"]) * 100.0, 0)
        modified = True
    if 0 < nested.get("b1", 0) <= 2.0:
        nested["b1"] = round(float(nested["b1"]) * 100.0, 0)
        modified = True
    if 0 < nested.get("a2", 0) <= 2.0:
        nested["a2"] = round(float(nested["a2"]) * 100.0, 0)
        modified = True
    if 0 < nested.get("b2", 0) <= 2.0:
        nested["b2"] = round(float(nested["b2"]) * 100.0, 0)
        modified = True
    if 0 < nested.get("strap_b", 0) <= 2.0:
        nested["strap_b"] = round(float(nested["strap_b"]) * 100.0, 0)
        modified = True
    if 0 < nested.get("strap_D", 0) <= 3.0:
        nested["strap_D"] = round(float(nested["strap_D"]) * 100.0, 0)
        modified = True
    if 0 < nested.get("t_pc", 0) <= 1.0:
        nested["t_pc"] = round(float(nested["t_pc"]) * 100.0, 0)
        modified = True
    if 0 < nested.get("t1_ov", 0) <= 2.0:
        nested["t1_ov"] = round(float(nested["t1_ov"]) * 100.0, 0)
        modified = True
    if 0 < nested.get("t2_ov", 0) <= 2.0:
        nested["t2_ov"] = round(float(nested["t2_ov"]) * 100.0, 0)
        modified = True
    if nested.get("stirrup_spacing", 0) > 50:
        nested["stirrup_spacing"] = round(float(nested["stirrup_spacing"]) / 10.0, 0)
        modified = True

    if "stirrup_per_m" not in nested:
        old_s = float(nested.get("stirrup_spacing", 20.0))
        if old_s > 0:
            nested["stirrup_per_m"] = max(4, min(12, int(round(100.0 / old_s))))
        else:
            nested["stirrup_per_m"] = 5
        nested["stirrup_spacing"] = round(100.0 / float(nested["stirrup_per_m"]), 2)
        modified = True
    elif "stirrup_spacing" not in nested:
        nested["stirrup_spacing"] = round(100.0 / float(nested.get("stirrup_per_m", 5)), 2)
        modified = True

    # Keep aliases synchronized
    if nested.get("L1_override") is not None:
        nested["L1_ov"] = nested["L1_override"]
    elif nested.get("L1_ov") is not None:
        nested["L1_override"] = nested["L1_ov"]

    # Also keep flat mirror keys in pdata_dict for legacy readers
    for cfg_key, m9_key in _M9_CFG_MAP.items():
        if m9_key in nested:
            pdata_dict[cfg_key] = nested[m9_key]

    return modified


_PROFILES_CACHE_SIG = None


def _get_profiles_file_sig():
    """Return (st_mtime_ns, st_size) for PROFILES_FILE or None if missing."""
    try:
        st_info = os.stat(PROFILES_FILE)
        return (st_info.st_mtime_ns, st_info.st_size)
    except OSError:
        return None


def load_profiles_data() -> dict:
    """
    Ultra-resilient read for profiles.json with Windows file-lock retry,
    automatic backup recovery, and mtime/size-validated in-memory caching to guarantee zero data loss.
    """
    global _PROFILES_CACHE, _PROFILES_CACHE_SIG

    # Fast path: reuse validated in-memory cache when profiles.json is unchanged on disk
    file_sig = _get_profiles_file_sig()
    if (
        file_sig is not None
        and _PROFILES_CACHE is not None
        and _PROFILES_CACHE_SIG == file_sig
        and isinstance(_PROFILES_CACHE.get("profiles"), dict)
        and len(_PROFILES_CACHE["profiles"]) > 0
    ):
        return _PROFILES_CACHE

    # If neither primary file nor backup exists, attempt first-time migration
    if not os.path.exists(PROFILES_FILE) and not os.path.exists(PROFILES_BAK_FILE):
        migrated = _migrate_user_settings_if_needed()
        if migrated and isinstance(migrated.get("profiles"), dict) and migrated["profiles"]:
            _PROFILES_CACHE = migrated
            _PROFILES_CACHE_SIG = _get_profiles_file_sig()
            return migrated

    data = None

    # 1. Attempt reading PROFILES_FILE with retries (guards against Windows file locking)
    for attempt in range(5):
        if os.path.exists(PROFILES_FILE):
            try:
                with open(PROFILES_FILE, "r", encoding="utf-8") as f:
                    content = f.read().strip()
                    if content:
                        candidate = json.loads(content)
                        if isinstance(candidate, dict) and isinstance(candidate.get("profiles"), dict) and len(candidate["profiles"]) > 0:
                            data = candidate
                            break
            except Exception:
                time.sleep(0.04)
        else:
            time.sleep(0.04)

    # 2. If primary file read failed, attempt loading from rolling backup
    if data is None and os.path.exists(PROFILES_BAK_FILE):
        try:
            with open(PROFILES_BAK_FILE, "r", encoding="utf-8") as f:
                content = f.read().strip()
                if content:
                    candidate = json.loads(content)
                    if isinstance(candidate, dict) and isinstance(candidate.get("profiles"), dict) and len(candidate["profiles"]) > 0:
                        data = candidate
                        # Restore primary file from valid backup
                        try:
                            shutil.copy2(PROFILES_BAK_FILE, PROFILES_FILE)
                        except Exception:
                            pass
        except Exception:
            pass

    # 3. If both failed, use in-memory cache if available
    if data is None and _PROFILES_CACHE is not None and isinstance(_PROFILES_CACHE.get("profiles"), dict) and len(_PROFILES_CACHE["profiles"]) > 0:
        data = dict(_PROFILES_CACHE)

    # 4. If still None (brand new or unreadable), return fallback without wiping disk
    if data is None or not isinstance(data.get("profiles"), dict) or not data["profiles"]:
        if not os.path.exists(PROFILES_FILE):
            return _migrate_user_settings_if_needed()
        return {"active_profile": "flat 1", "profiles": {"flat 1": {"name": "flat 1", "data": dict(ECP_DEFAULTS)}}}

    # Ensure active_profile is valid
    if "active_profile" not in data or data["active_profile"] not in data["profiles"]:
        first_name = list(data["profiles"].keys())[0]
        data["active_profile"] = first_name

    # Auto-enable newly added modules and sanitize units across all existing projects
    modified = False
    for pname, pinfo in data["profiles"].items():
        pdata_dict = pinfo.get("data", {}) if isinstance(pinfo, dict) else {}
        trash = pdata_dict.get("deleted_modules_trash", {})
        deleted_indices = [int(k) for k in trash.keys()] if isinstance(trash, dict) else []

        # Sanitize old kN/MPa/mm units in tcf_ keys if present
        if _sanitize_tcf_values(pdata_dict):
            modified = True

        available_indices = [m["idx"] for m in ALL_MODULES if m["idx"] not in deleted_indices]
        all_module_indices = {m["idx"] for m in ALL_MODULES}

        # Auto-migrate legacy module 13 (old Module 14) -> 14 (Module 15) if present
        if "enabled_modules" in pdata_dict and isinstance(pdata_dict["enabled_modules"], list):
            if 13 in pdata_dict["enabled_modules"] and 14 not in pdata_dict["enabled_modules"]:
                pdata_dict["enabled_modules"] = [14 if i == 13 else i for i in pdata_dict["enabled_modules"]]
                modified = True
            elif 13 in pdata_dict["enabled_modules"] and 14 in pdata_dict["enabled_modules"]:
                pdata_dict["enabled_modules"] = [i for i in pdata_dict["enabled_modules"] if i != 13]
                modified = True

        if pdata_dict.get("selected_module_idx") == 13:
            pdata_dict["selected_module_idx"] = 14
            modified = True

        # ── Module 8 / 13-Modules schema migration ───────────────────
        if migrate_module_8_in_project_dict(pdata_dict):
            modified = True

        if "enabled_modules" in pdata_dict and isinstance(pdata_dict["enabled_modules"], list):
            cleaned_enabled = sorted(list(set(
                int(i) for i in pdata_dict["enabled_modules"]
                if int(i) in all_module_indices and int(i) not in deleted_indices
            )))
            if not cleaned_enabled and available_indices:
                cleaned_enabled = [available_indices[0]]

            if cleaned_enabled != pdata_dict["enabled_modules"]:
                pdata_dict["enabled_modules"] = cleaned_enabled
                modified = True
        elif "enabled_modules" not in pdata_dict:
            pdata_dict["enabled_modules"] = [m["idx"] for m in ALL_MODULES if m["idx"] not in deleted_indices]
            modified = True

        # ── Module 9 backward-compatibility migration ────────────────
        if migrate_module_9_in_project_dict(pdata_dict):
            modified = True

        # ── Module 10 backward-compatibility migration ───────────────
        if migrate_module_10_in_project_dict(pdata_dict):
            modified = True

        # ── Module 11 backward-compatibility migration ───────────────
        if migrate_module_11_in_project_dict(pdata_dict):
            modified = True

        # ── Module 12 backward-compatibility migration ───────────────
        if migrate_module_12_in_project_dict(pdata_dict):
            modified = True

        # ── Module 15 backward-compatibility migration ───────────────
        if migrate_module_15_in_project_dict(pdata_dict):
            modified = True

        # ── Module 16 backward-compatibility migration ───────────────
        if migrate_module_16_in_project_dict(pdata_dict):
            modified = True

        # ── Prompt #40: One-time purge of legacy SM-# / FM-# project items ──
        if purge_legacy_additional_items_from_project_dict(pdata_dict):
            modified = True

        # ── Ensure last_used_at is populated for MRU sorting ─────────
        if isinstance(pinfo, dict):
            if "last_used_at" not in pinfo or not pinfo.get("last_used_at"):
                pinfo["last_used_at"] = pinfo.get("updated_at") or pinfo.get("created_at") or _get_now_str()
                modified = True

    if modified:
        save_profiles_data(data)
        return _PROFILES_CACHE if _PROFILES_CACHE is not None else data

    _PROFILES_CACHE = data
    _PROFILES_CACHE_SIG = _get_profiles_file_sig()
    return data


def save_profiles_data(data: dict) -> bool:
    """
    Atomic, fail-safe save for profiles.json with automatic backup maintenance,
    Windows concurrency retry loops, and cache synchronization to prevent data corruption.
    """
    global _PROFILES_CACHE, _PROFILES_CACHE_SIG
    if not data or not isinstance(data, dict):
        return False

    profiles_dict = data.get("profiles", {})
    if not isinstance(profiles_dict, dict) or len(profiles_dict) == 0:
        # Strict protection: NEVER overwrite disk with an empty profiles dict!
        return False

    try:
        prev_profiles = _PROFILES_CACHE.get("profiles", {}) if isinstance(_PROFILES_CACHE, dict) else {}
        clean_data = {
            "active_profile": str(data.get("active_profile", list(profiles_dict.keys())[0])),
            "profiles": {}
        }
        for pname, pinfo in profiles_dict.items():
            raw_pdata = pinfo.get("data", {})
            prev_pinfo = prev_profiles.get(pname)
            # Reuse already-sanitized dict for untouched projects to avoid walking 25 unchanged projects
            if isinstance(prev_pinfo, dict) and raw_pdata is prev_pinfo.get("data"):
                sanitized_pdata = raw_pdata
            else:
                sanitized_pdata = {str(k): _sanitize_for_json(v) for k, v in raw_pdata.items()}
                for _img_mod_k in ("module_15_masonry_plaster", "module_12_brick_survey"):
                    if isinstance(sanitized_pdata.get(_img_mod_k), dict):
                        _offload_nested_image_b64(sanitized_pdata[_img_mod_k])
            clean_data["profiles"][str(pname)] = {
                "name": str(pinfo.get("name", pname)),
                "description": str(pinfo.get("description", "")),
                "created_at": str(pinfo.get("created_at", _get_now_str())),
                "updated_at": str(pinfo.get("updated_at", _get_now_str())),
                "last_used_at": str(pinfo.get("last_used_at", pinfo.get("updated_at", _get_now_str()))),
                "data": sanitized_pdata
            }

        # Keep profiles ordered by MRU (Recently Used)
        clean_data["profiles"] = sort_profiles_dict_by_mru(clean_data["profiles"])

        # 1. Update in-memory cache immediately
        _PROFILES_CACHE = clean_data

        # 2. Maintain rolling backup before modifying primary file
        if os.path.exists(PROFILES_FILE) and os.path.getsize(PROFILES_FILE) > 20:
            try:
                shutil.copy2(PROFILES_FILE, PROFILES_BAK_FILE)
            except Exception:
                pass

        # 3. Atomic write via temp file with Windows retry loop (use json.dumps for C-accelerated serialization)
        serialized_json = json.dumps(clean_data, indent=2, ensure_ascii=False)
        temp_file = PROFILES_FILE + f".tmp_{os.getpid()}"
        with open(temp_file, "w", encoding="utf-8") as f:
            f.write(serialized_json)
            f.flush()
            try:
                os.fsync(f.fileno())
            except Exception:
                pass

        replaced = False
        for _ in range(5):
            try:
                if os.path.exists(PROFILES_FILE):
                    os.replace(temp_file, PROFILES_FILE)
                else:
                    os.rename(temp_file, PROFILES_FILE)
                replaced = True
                break
            except Exception:
                time.sleep(0.03)

        if not replaced:
            with open(PROFILES_FILE, "w", encoding="utf-8") as f:
                f.write(serialized_json)

        # Cleanup temp file if it somehow lingers
        if os.path.exists(temp_file):
            try:
                os.remove(temp_file)
            except Exception:
                pass

        _PROFILES_CACHE_SIG = _get_profiles_file_sig()
        return True
    except Exception:
        _PROFILES_CACHE_SIG = None
        try:
            with open(PROFILES_FILE, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2, ensure_ascii=False)
            _PROFILES_CACHE_SIG = _get_profiles_file_sig()
            return True
        except Exception:
            return False


def get_all_profiles() -> dict:
    """Return dictionary of all profiles: {profile_name: profile_dict}, sorted by recently used (MRU)."""
    pdata = load_profiles_data()
    return sort_profiles_dict_by_mru(pdata.get("profiles", {}))


def get_active_profile_name() -> str:
    """Return the name of the currently active profile."""
    if "_active_profile_name" in st.session_state and st.session_state["_active_profile_name"]:
        return str(st.session_state["_active_profile_name"])
    pdata = load_profiles_data()
    active = pdata.get("active_profile", "flat 1")
    st.session_state["_active_profile_name"] = active
    return active


def get_active_profile() -> dict:
    """Return active profile dict {name, description, created_at, updated_at, data}."""
    active_name = get_active_profile_name()
    profiles = get_all_profiles()
    if active_name in profiles:
        return profiles[active_name]
    if profiles:
        first_name = list(profiles.keys())[0]
        return profiles[first_name]
    return {
        "name": "flat 1",
        "description": "",
        "created_at": _get_now_str(),
        "updated_at": _get_now_str(),
        "data": dict(ECP_DEFAULTS),
    }


def _clear_widget_cache():
    """
    Comprehensively clear Streamlit widget session state and calculation caches
    so loaded project values refresh cleanly without cross-project state leakage.
    Uses strict whitelist approach: preserves ONLY system keys and wipes all widget/temp keys.
    """
    preserve_keys = {
        "_active_profile_name",
        "cfg",
        "current_project",
        "_settings_loaded_from_file",
        "_last_save_ok",
        "nav_view",
        "in_module",
        "_app_session_started",
        "selected_module_idx",
        "module_9_data",
        "module_10_data",
        "module_11_data",
        "module_12_data",
        "module_15_data",
    }
    keys_to_del = [
        k for k in list(st.session_state.keys())
        if k not in preserve_keys and not k.startswith("m12_") and not k.startswith("m15_") and not k.startswith("_confirm_")
    ]
    for k in keys_to_del:
        del st.session_state[k]

    # Clear calculation caches so that previous project calculations are never reused
    try:
        st.cache_data.clear()
    except Exception:
        pass


def _ensure_module9_state(cfg: dict | None = None) -> None:
    """
    Build/refresh session_state["module_9_data"] safely:
    1. Inspects if 'module_9_strap_footing' exists, migrating if missing.
    2. Populates session_state["module_9_data"] without KeyError.
    3. Keeps session_state["current_project"] synchronized.
    """
    if cfg is None:
        cfg = st.session_state.get("cfg", {})

    migrate_module_9_in_project_dict(cfg)

    nested = cfg.get("module_9_strap_footing")
    if not isinstance(nested, dict):
        nested = get_default_module_9_state()
        cfg["module_9_strap_footing"] = nested

    # If flat m9_* keys were passed with non-default values, sync them into nested
    schema_defaults = get_default_module_9_state()
    for cfg_key, m9_key in _M9_CFG_MAP.items():
        val = cfg.get(cfg_key)
        if val is not None and cfg_key in cfg:
            default_val = schema_defaults.get(m9_key)
            if val != default_val and nested.get(m9_key) == default_val:
                nested[m9_key] = val
    if cfg.get("m9_L1_ov") is not None and cfg["m9_L1_ov"] != 2.20 and nested.get("L1_override") == 2.20:
        nested["L1_override"] = cfg["m9_L1_ov"]
        nested["L1_ov"] = cfg["m9_L1_ov"]

    existing = st.session_state.get("module_9_data")
    if not isinstance(existing, dict) or not existing:
        st.session_state["module_9_data"] = dict(nested)
    else:
        for k, v in nested.items():
            if k not in existing:
                existing[k] = v
        st.session_state["module_9_data"] = existing

    # Keep cfg and current_project synchronized
    cfg["module_9_strap_footing"] = st.session_state["module_9_data"]
    st.session_state["current_project"] = cfg


def _ensure_module10_state(cfg: dict | None = None) -> None:
    """
    Build/refresh session_state["module_10_data"] safely:
    1. Inspects if 'module_10_diagonal_strap' exists, migrating if missing.
    2. Populates session_state["module_10_data"] without KeyError.
    3. Keeps session_state["current_project"] synchronized.
    """
    if cfg is None:
        cfg = st.session_state.get("cfg", {})

    migrate_module_10_in_project_dict(cfg)

    nested = cfg.get("module_10_diagonal_strap")
    if not isinstance(nested, dict):
        nested = get_default_module_10_state()
        cfg["module_10_diagonal_strap"] = nested

    existing = st.session_state.get("module_10_data")
    if not isinstance(existing, dict) or not existing:
        st.session_state["module_10_data"] = dict(nested)
    else:
        for k, v in nested.items():
            if k not in existing:
                existing[k] = v
        st.session_state["module_10_data"] = existing

    # Keep cfg and current_project synchronized
    cfg["module_10_diagonal_strap"] = st.session_state["module_10_data"]
    st.session_state["current_project"] = cfg


def _ensure_module11_state(cfg: dict | None = None) -> None:
    """
    Build/refresh session_state["module_11_data"] safely:
    1. Inspects if 'module_11_ground_beam' exists, migrating if missing.
    2. Populates session_state["module_11_data"] without KeyError.
    3. Keeps session_state["current_project"] synchronized.
    """
    if cfg is None:
        cfg = st.session_state.get("cfg", {})

    migrate_module_11_in_project_dict(cfg)

    nested = cfg.get("module_11_ground_beam")
    if not isinstance(nested, dict):
        nested = get_default_module_11_state()
        cfg["module_11_ground_beam"] = nested

    existing = st.session_state.get("module_11_data")
    if not isinstance(existing, dict) or not existing:
        st.session_state["module_11_data"] = dict(nested)
    else:
        for k, v in nested.items():
            if k not in existing:
                existing[k] = v
        st.session_state["module_11_data"] = existing

    # Keep cfg and current_project synchronized
    cfg["module_11_ground_beam"] = st.session_state["module_11_data"]
    st.session_state["current_project"] = cfg


def _clear_m12_session_keys() -> None:
    """Clear all m12_*, _m12_*, and module_12_data keys from st.session_state."""
    for k in list(st.session_state.keys()):
        if k.startswith("m12_") or k.startswith("_m12_") or k == "module_12_data":
            del st.session_state[k]


def _ensure_module12_state(cfg: dict | None = None) -> None:
    """
    Build/refresh session_state for Module 12 safely:
    1. Inspects if 'module_12_brick_survey' exists in cfg, migrating if missing.
    2. Populates session_state m12_* variables from the active project.
    3. Keeps session_state['current_project'] and cfg synchronized.
    """
    if cfg is None:
        cfg = st.session_state.get("cfg", {})

    migrate_module_12_in_project_dict(cfg)

    nested = cfg.get("module_12_brick_survey")
    if not isinstance(nested, dict):
        nested = get_default_module_12_state()
        cfg["module_12_brick_survey"] = nested

    # If Module 12 session state is ALREADY active, preserve live user edits and do not clobber session_state
    if "m12_x_axes" in st.session_state:
        if "m12_col_length_cm" not in st.session_state:
            st.session_state["m12_col_length_cm"] = float(nested.get("col_length_cm", 60.0))
        if "m12_col_width_cm" not in st.session_state:
            st.session_state["m12_col_width_cm"] = float(nested.get("col_width_cm", 30.0))
        if "m12_parapet_wall_height" not in st.session_state:
            st.session_state["m12_parapet_wall_height"] = float(nested.get("parapet_wall_height", 1.0))
        if "m12_parapet_h_input" not in st.session_state:
            st.session_state["m12_parapet_h_input"] = float(st.session_state["m12_parapet_wall_height"])
        if "m12_default_wall_height" not in st.session_state:
            st.session_state["m12_default_wall_height"] = float(nested.get("default_wall_height", 3.0))
        if "m12_default_h_input" not in st.session_state:
            st.session_state["m12_default_h_input"] = float(st.session_state["m12_default_wall_height"])
        if "m12_parapet_walls" not in st.session_state:
            pw = set()
            for item in nested.get("parapet_walls", []):
                t = _parse_m12_coord_tuple(item)
                if t and len(t) == 4:
                    pw.add(t)
            st.session_state["m12_parapet_walls"] = pw
        if "m12_col_shifts" not in st.session_state:
            cs = {}
            for k, v in nested.get("col_shifts", {}).items():
                t = _parse_m12_coord_tuple(k)
                if t and len(t) == 2 and isinstance(v, dict):
                    cs[t] = {
                        "shift_x": str(v.get("shift_x", "متمركز على المحور (Centered)")),
                        "shift_y": str(v.get("shift_y", "متمركز على المحور (Centered)")),
                    }
            st.session_state["m12_col_shifts"] = cs
        if "m12_price_brick_per_thousand" not in st.session_state:
            st.session_state["m12_price_brick_per_thousand"] = float(nested.get("price_brick_per_thousand", 2500.0))
        if "m12_price_sand_per_m3" not in st.session_state:
            st.session_state["m12_price_sand_per_m3"] = float(nested.get("price_sand_per_m3", 200.0))
        if "m12_price_cement_per_ton" not in st.session_state:
            st.session_state["m12_price_cement_per_ton"] = float(nested.get("price_cement_per_ton", 4000.0))
        cfg["module_12_brick_survey"] = st.session_state.get("module_12_data", nested)
        st.session_state["current_project"] = cfg
        return

    deserialized = _deserialize_module_12_state(nested)
    for k, v in deserialized.items():
        st.session_state[k] = v

    # Set axis count and inputs in session state so Streamlit widgets render correctly
    st.session_state["m12_n_x"] = len(deserialized["m12_x_axes"])
    st.session_state["m12_n_y"] = len(deserialized["m12_y_axes"])
    for idx, xv in enumerate(deserialized["m12_x_axes"]):
        st.session_state[f"m12_x_val_{idx}"] = float(xv)
    for idx, yv in enumerate(deserialized["m12_y_axes"]):
        st.session_state[f"m12_y_val_{idx}"] = float(yv)
    for idx in range(len(deserialized["m12_x_axes"]) - 1):
        sp = round(deserialized["m12_x_axes"][idx+1] - deserialized["m12_x_axes"][idx], 2)
        st.session_state[f"m12_x_sp_{idx}"] = float(sp)
    for idx in range(len(deserialized["m12_y_axes"]) - 1):
        sp = round(deserialized["m12_y_axes"][idx+1] - deserialized["m12_y_axes"][idx], 2)
        st.session_state[f"m12_y_sp_{idx}"] = float(sp)
    st.session_state["_m12_synced_x_axes"] = list(deserialized["m12_x_axes"])
    st.session_state["_m12_synced_y_axes"] = list(deserialized["m12_y_axes"])
    st.session_state["_m12_synced_nx"] = len(deserialized["m12_x_axes"])
    st.session_state["_m12_synced_ny"] = len(deserialized["m12_y_axes"])
    st.session_state["m12_default_h_input"] = float(deserialized["m12_default_wall_height"])
    st.session_state["m12_parapet_h_input"] = float(deserialized.get("m12_parapet_wall_height", 1.0))

    st.session_state["module_12_data"] = nested
    cfg["module_12_brick_survey"] = nested
    st.session_state["current_project"] = cfg


def reset_module_12_state(cfg: dict | None = None) -> None:
    """
    Reset Module 12 state to standard ECP defaults, clear session state and persist immediately.
    """
    if cfg is None:
        cfg = st.session_state.get("cfg", {})
    cfg["_m12_reset_v1_done"] = True
    def_m12 = get_default_module_12_state()
    _clear_m12_session_keys()
    cfg["module_12_brick_survey"] = dict(def_m12)
    st.session_state["module_12_data"] = dict(def_m12)
    _ensure_module12_state(cfg)
    save_settings()


def _serialize_module_15_state(state: dict) -> dict:
    """Convert Python set and tuple-keyed session state of Module 15 into JSON-serializable primitives."""
    x_axes = [float(x) for x in state.get("m15_x_axes", [0.0, 4.0, 8.0])]
    y_axes = [float(y) for y in state.get("m15_y_axes", [0.0, 3.0, 6.0])]
    col_width_cm = float(state.get("m15_new_col_b", state.get("m15_col_width_cm", 25.0)))
    col_length_cm = float(state.get("m15_new_col_t", state.get("m15_col_length_cm", 60.0)))

    col_placed = []
    for item in state.get("m15_col_placed", set()):
        t = _parse_m12_coord_tuple(item)
        if t and len(t) == 2:
            col_placed.append(list(t))

    col_removed = []
    for item in state.get("m15_col_removed", set()):
        t = _parse_m12_coord_tuple(item)
        if t and len(t) == 2:
            col_removed.append(list(t))

    col_dirs = {}
    for k, v in state.get("m15_col_dirs", {}).items():
        t = _parse_m12_coord_tuple(k)
        if t and len(t) == 2:
            col_dirs[f"{t[0]},{t[1]}"] = str(v)

    col_shifts = {}
    for k, v in state.get("m15_col_shifts", {}).items():
        t = _parse_m12_coord_tuple(k)
        if t and len(t) == 2 and isinstance(v, dict):
            col_shifts[f"{t[0]},{t[1]}"] = {
                "shift_x": str(v.get("shift_x", "متمركز على المحور (Centered)")),
                "shift_y": str(v.get("shift_y", "متمركز على المحور (Centered)")),
            }

    col_shifted = {}
    for k, v in state.get("m15_col_shifted", {}).items():
        t = _parse_m12_coord_tuple(k)
        if t and len(t) == 2:
            col_shifted[f"{t[0]},{t[1]}"] = [float(v[0]), float(v[1])]

    walls_placed = []
    for item in state.get("m15_walls_placed", []):
        t = _parse_m12_coord_tuple(item)
        if t and len(t) == 4:
            walls_placed.append(list(t))

    wall_thickness = {}
    for k, v in state.get("m15_wall_thickness", {}).items():
        t = _parse_m12_coord_tuple(k)
        if t and len(t) == 4:
            wall_thickness[f"{t[0]},{t[1]},{t[2]},{t[3]}"] = int(v)

    wall_removed = []
    for item in state.get("m15_wall_removed", set()):
        t = _parse_m12_coord_tuple(item)
        if t and len(t) == 4:
            wall_removed.append(list(t))

    default_wall_height = float(state.get("m15_default_wall_height", state.get("m15_default_h_input", 3.0)))
    parapet_wall_height = float(state.get("m15_parapet_wall_height", state.get("m15_parapet_h_input", 1.0)))

    parapet_walls = []
    for item in state.get("m15_parapet_walls", set()):
        t = _parse_m12_coord_tuple(item)
        if t and len(t) == 4:
            parapet_walls.append(list(t))

    wall_heights = {}
    for k, v in state.get("m15_wall_heights", {}).items():
        t = _parse_m12_coord_tuple(k)
        if t and len(t) == 4:
            wall_heights[f"{t[0]},{t[1]},{t[2]},{t[3]}"] = float(v)

    windows = {}
    for k, win_list in state.get("m15_windows", {}).items():
        t = _parse_m12_coord_tuple(k)
        if t and len(t) == 4 and isinstance(win_list, list):
            clean_wins = []
            for w in win_list:
                wd = dict(w)
                wd["id"] = str(wd.get("id", ""))
                wd["name"] = str(wd.get("name", ""))
                wd["type_label"] = str(wd.get("type_label", "W1"))
                wd["w_m"] = float(wd.get("w_m", 1.0))
                wd["h_m"] = float(wd.get("h_m", 1.2))
                wd["pos_m"] = float(wd.get("pos_m", 0.0))
                wd["sill_m"] = float(wd.get("sill_m", 0.9))
                wd["removed"] = bool(wd.get("removed", False))
                clean_wins.append(wd)
            windows[f"{t[0]},{t[1]},{t[2]},{t[3]}"] = clean_wins

    doors = {}
    for k, door_list in state.get("m15_doors", {}).items():
        t = _parse_m12_coord_tuple(k)
        if t and len(t) == 4 and isinstance(door_list, list):
            clean_doors = []
            for d in door_list:
                dd = dict(d)
                dd["id"] = str(dd.get("id", ""))
                dd["name"] = str(dd.get("name", ""))
                dd["type_label"] = str(dd.get("type_label", "D1"))
                dd["w_m"] = float(dd.get("w_m", 0.9))
                dd["h_m"] = float(dd.get("h_m", 2.1))
                dd["pos_m"] = float(dd.get("pos_m", 0.0))
                dd["leaf_dir"] = str(dd.get("leaf_dir", "أعلى"))
                dd["hinge_dir"] = str(dd.get("hinge_dir", "يسار"))
                dd["removed"] = bool(dd.get("removed", False))
                clean_doors.append(dd)
            doors[f"{t[0]},{t[1]},{t[2]},{t[3]}"] = clean_doors

    next_op_id = int(state.get("m15_next_op_id", 1))

    window_types = []
    for wt in state.get("m15_window_types", []):
        window_types.append({
            "id": str(wt.get("id", "")),
            "label": str(wt.get("label", "")),
            "w_cm": float(wt.get("w_cm", 100.0)),
            "h_cm": float(wt.get("h_cm", 120.0)),
            "sill_cm": float(wt.get("sill_cm", 90.0)),
        })

    door_types = []
    for dt in state.get("m15_door_types", []):
        door_types.append({
            "id": str(dt.get("id", "")),
            "label": str(dt.get("label", "")),
            "w_cm": float(dt.get("w_cm", 90.0)),
            "h_cm": float(dt.get("h_cm", 210.0)),
        })

    brick_type = str(state.get("m15_brick_type", "الطوب الأحمر الطفلي"))
    brick_size = str(state.get("m15_brick_size", "25×12×6"))
    mortar_thickness_cm = float(state.get("m15_mortar_thickness_cm", 1.0))
    brick_custom_l = float(state.get("m15_brick_custom_l", 25.0))
    brick_custom_w = float(state.get("m15_brick_custom_w", 12.0))
    brick_custom_h = float(state.get("m15_brick_custom_h", 6.0))

    plaster_faces = {}
    for k, v in state.get("m15_plaster_faces", {}).items():
        t = _parse_m12_coord_tuple(k)
        if t and len(t) == 4 and isinstance(v, (list, tuple, set)):
            plaster_faces[f"{t[0]},{t[1]},{t[2]},{t[3]}"] = [str(face) for face in v]

    col_props = {}
    for k, v in state.get("m15_col_props", {}).items():
        t = _parse_m12_coord_tuple(k)
        if t and len(t) == 2 and isinstance(v, dict):
            col_props[f"{t[0]},{t[1]}"] = dict(v)

    deleted_cols_history = {}
    for k, v in state.get("m15_deleted_cols_history", {}).items():
        t = _parse_m12_coord_tuple(k)
        if t and len(t) == 2 and isinstance(v, dict):
            deleted_cols_history[f"{t[0]},{t[1]}"] = dict(v)

    price_brick = float(state.get("m15_price_brick_per_thousand", 2500.0))
    price_sand = float(state.get("m15_price_sand_per_m3", 200.0))
    price_cement = float(state.get("m15_price_cement_per_ton", 4000.0))
    price_plaster_labor = float(state.get("m15_price_plaster_labor_per_m2", 70.0))
    uploaded_image_b64 = str(state.get("m15_uploaded_image_b64", ""))
    uploaded_image_name = str(state.get("m15_uploaded_image_name", ""))
    uploaded_image_type = str(state.get("m15_uploaded_image_type", "image/png"))
    uploaded_image_size_kb = float(state.get("m15_uploaded_image_size_kb", 0.0))
    uploaded_image_w = state.get("m15_uploaded_image_w", None)
    uploaded_image_h = state.get("m15_uploaded_image_h", None)
    raw_spaces = state.get("m15_named_spaces", [])
    clean_spaces = []
    if isinstance(raw_spaces, list):
        for s in raw_spaces:
            if isinstance(s, dict):
                s_copy = dict(s)
                s_copy["cells"] = [list(c) for c in s.get("cells", [])]
                walls_copy = {}
                for d_k, d_list in s.get("walls", {}).items():
                    cleaned_w = []
                    if isinstance(d_list, list):
                        for w_item in d_list:
                            t_wk = _parse_m12_coord_tuple(w_item.get("wk"))
                            if t_wk and len(t_wk) == 4:
                                cleaned_w.append({"wk": list(t_wk), "face": str(w_item.get("face", ""))})
                    walls_copy[d_k] = cleaned_w
                s_copy["walls"] = walls_copy
                clean_spaces.append(s_copy)

    return {
        "x_axes": x_axes,
        "y_axes": y_axes,
        "col_length_cm": col_length_cm,
        "col_width_cm": col_width_cm,
        "new_col_b": col_width_cm,
        "new_col_t": col_length_cm,
        "col_placed": col_placed,
        "col_removed": col_removed,
        "col_dirs": col_dirs,
        "col_shifts": col_shifts,
        "col_shifted": col_shifted,
        "walls_placed": walls_placed,
        "wall_thickness": wall_thickness,
        "wall_removed": wall_removed,
        "default_wall_height": default_wall_height,
        "parapet_wall_height": parapet_wall_height,
        "parapet_walls": parapet_walls,
        "wall_heights": wall_heights,
        "windows": windows,
        "doors": doors,
        "next_op_id": next_op_id,
        "window_types": window_types,
        "door_types": door_types,
        "brick_type": brick_type,
        "brick_size": brick_size,
        "mortar_thickness_cm": mortar_thickness_cm,
        "brick_custom_l": brick_custom_l,
        "brick_custom_w": brick_custom_w,
        "brick_custom_h": brick_custom_h,
        "plaster_faces": plaster_faces,
        "col_props": col_props,
        "deleted_cols_history": deleted_cols_history,
        "price_brick_per_thousand": price_brick,
        "price_sand_per_m3": price_sand,
        "price_cement_per_ton": price_cement,
        "price_plaster_labor_per_m2": price_plaster_labor,
        "uploaded_image_b64": uploaded_image_b64,
        "uploaded_image_name": uploaded_image_name,
        "uploaded_image_type": uploaded_image_type,
        "uploaded_image_size_kb": uploaded_image_size_kb,
        "uploaded_image_w": uploaded_image_w,
        "uploaded_image_h": uploaded_image_h,
        "named_spaces": clean_spaces,
        "merged_wall_label_style": str(state.get("m15_merged_wall_label_style", "single")),
        "item_descriptions": dict(state.get("m15_item_descriptions", {})),
        "plaster_qty_factor": float(state.get("m15_plaster_qty_factor", state.get("m15_input_plaster_qty_factor", 1.00))),
        "manual_boq_items": [dict(x) for x in state.get("m15_manual_boq_items", []) if isinstance(x, dict)],
        "mod15_project_rates": {
            str(k).strip().upper(): round(float(v), 2)
            for k, v in (state.get("mod15_project_rates") or {}).items()
            if str(k).strip()
        } if isinstance(state.get("mod15_project_rates"), dict) else {},
        "mod15_selected_fm_codes": [
            str(c).strip().upper()
            for c in (state.get("mod15_selected_fm_codes") or [])
            if str(c).strip().upper().startswith("FM-")
        ] if isinstance(state.get("mod15_selected_fm_codes"), list) else [],
        "mod15_fm_quantities": {
            str(k).strip().upper(): round(max(0.0, float(v)), 2)
            for k, v in (state.get("mod15_fm_quantities") or {}).items()
            if str(k).strip().upper().startswith("FM-")
        } if isinstance(state.get("mod15_fm_quantities"), dict) else {},
        "mod15_deleted_boq_codes": [
            str(c).strip().upper()
            for c in (state.get("mod15_deleted_boq_codes") or [])
            if str(c).strip().upper().startswith(("FA-", "FM-"))
        ] if isinstance(state.get("mod15_deleted_boq_codes"), list) else [],
        "mod15_saved_row_cache": {
            str(k).strip().upper(): {
                "qty": round(max(0.0, float(v.get("qty", 0.0))), 2),
                "unit_price": round(max(0.0, float(v.get("unit_price", 0.0))), 2),
            }
            for k, v in (state.get("mod15_saved_row_cache") or {}).items()
            if str(k).strip().upper().startswith(("FA-", "FM-")) and isinstance(v, dict)
        } if isinstance(state.get("mod15_saved_row_cache"), dict) else {},
    }


def _deserialize_module_15_state(data: dict) -> dict:
    """Convert JSON-stored dict back into tuple-keyed and set session state items for Module 15."""
    schema = get_default_module_15_state()
    if not isinstance(data, dict):
        data = dict(schema)

    x_axes = [float(x) for x in data.get("x_axes", schema["x_axes"])]
    y_axes = [float(y) for y in data.get("y_axes", schema["y_axes"])]
    if len(x_axes) < 2:
        x_axes = list(schema["x_axes"])
    if len(y_axes) < 2:
        y_axes = list(schema["y_axes"])

    col_width_cm = float(data.get("new_col_b", data.get("col_width_cm", schema.get("col_width_cm", 25.0))))
    col_length_cm = float(data.get("new_col_t", data.get("col_length_cm", schema.get("col_length_cm", 60.0))))

    col_plc = set()
    for item in data.get("col_placed", []):
        t = _parse_m12_coord_tuple(item)
        if t and len(t) == 2:
            col_plc.add(t)

    col_rem = set()
    for item in data.get("col_removed", []):
        t = _parse_m12_coord_tuple(item)
        if t and len(t) == 2:
            col_rem.add(t)

    col_dirs = {}
    for k, v in data.get("col_dirs", {}).items():
        t = _parse_m12_coord_tuple(k)
        if t and len(t) == 2:
            col_dirs[t] = str(v)

    col_shifts = {}
    for k, v in data.get("col_shifts", {}).items():
        t = _parse_m12_coord_tuple(k)
        if t and len(t) == 2 and isinstance(v, dict):
            col_shifts[t] = {
                "shift_x": str(v.get("shift_x", "متمركز على المحور (Centered)")),
                "shift_y": str(v.get("shift_y", "متمركز على المحور (Centered)")),
            }

    col_shifted = {}
    for k, v in data.get("col_shifted", {}).items():
        t = _parse_m12_coord_tuple(k)
        if t and len(t) == 2:
            col_shifted[t] = (float(v[0]), float(v[1]))

    walls_placed = []
    for item in data.get("walls_placed", []):
        t = _parse_m12_coord_tuple(item)
        if t and len(t) == 4:
            walls_placed.append(t)

    wall_thick = {}
    for k, v in data.get("wall_thickness", {}).items():
        t = _parse_m12_coord_tuple(k)
        if t and len(t) == 4:
            wall_thick[t] = int(v)

    wall_rem = set()
    for item in data.get("wall_removed", []):
        t = _parse_m12_coord_tuple(item)
        if t and len(t) == 4:
            wall_rem.add(t)

    def_h = float(data.get("default_wall_height", schema["default_wall_height"]))
    parapet_h = float(data.get("parapet_wall_height", schema.get("parapet_wall_height", 1.0)))

    parapet_walls = set()
    for item in data.get("parapet_walls", []):
        t = _parse_m12_coord_tuple(item)
        if t and len(t) == 4:
            parapet_walls.add(t)

    wall_heights = {}
    for k, v in data.get("wall_heights", {}).items():
        t = _parse_m12_coord_tuple(k)
        if t and len(t) == 4:
            wall_heights[t] = float(v)

    windows = {}
    for k, win_list in data.get("windows", {}).items():
        t = _parse_m12_coord_tuple(k)
        if t and len(t) == 4 and isinstance(win_list, list):
            windows[t] = [dict(w) for w in win_list]

    doors = {}
    for k, door_list in data.get("doors", {}).items():
        t = _parse_m12_coord_tuple(k)
        if t and len(t) == 4 and isinstance(door_list, list):
            doors[t] = [dict(d) for d in door_list]

    next_op_id = int(data.get("next_op_id", 1))

    window_types = []
    for wt in data.get("window_types", []):
        if isinstance(wt, dict):
            window_types.append({
                "id": str(wt.get("id", "")),
                "label": str(wt.get("label", "")),
                "w_cm": float(wt.get("w_cm", 100.0)),
                "h_cm": float(wt.get("h_cm", 120.0)),
                "sill_cm": float(wt.get("sill_cm", 90.0)),
            })

    door_types = []
    for dt in data.get("door_types", []):
        if isinstance(dt, dict):
            door_types.append({
                "id": str(dt.get("id", "")),
                "label": str(dt.get("label", "")),
                "w_cm": float(dt.get("w_cm", 90.0)),
                "h_cm": float(dt.get("h_cm", 210.0)),
            })

    brick_type = str(data.get("brick_type", schema.get("brick_type", "الطوب الأحمر الطفلي")))
    brick_size = str(data.get("brick_size", schema.get("brick_size", "25×12×6")))
    mortar_thickness_cm = float(data.get("mortar_thickness_cm", schema.get("mortar_thickness_cm", 1.0)))
    brick_custom_l = float(data.get("brick_custom_l", schema.get("brick_custom_l", 25.0)))
    brick_custom_w = float(data.get("brick_custom_w", schema.get("brick_custom_w", 12.0)))
    brick_custom_h = float(data.get("brick_custom_h", schema.get("brick_custom_h", 6.0)))

    plaster_faces = {}
    for k, v in data.get("plaster_faces", {}).items():
        t = _parse_m12_coord_tuple(k)
        if t and len(t) == 4 and isinstance(v, (list, tuple, set)):
            plaster_faces[t] = [str(face) for face in v]

    col_props = {}
    for k, v in data.get("col_props", {}).items():
        t = _parse_m12_coord_tuple(k)
        if t and len(t) == 2 and isinstance(v, dict):
            col_props[t] = dict(v)

    deleted_cols_history = {}
    for k, v in data.get("deleted_cols_history", {}).items():
        t = _parse_m12_coord_tuple(k)
        if t and len(t) == 2 and isinstance(v, dict):
            deleted_cols_history[t] = dict(v)

    price_brick = float(data.get("price_brick_per_thousand", schema.get("price_brick_per_thousand", 2500.0)))
    price_sand = float(data.get("price_sand_per_m3", schema.get("price_sand_per_m3", 200.0)))
    price_cement = float(data.get("price_cement_per_ton", schema.get("price_cement_per_ton", 4000.0)))
    price_plaster_labor = float(data.get("price_plaster_labor_per_m2", schema.get("price_plaster_labor_per_m2", 70.0)))
    uploaded_image_b64 = _resolve_nested_image_b64(data, str(schema.get("uploaded_image_b64", "")))
    uploaded_image_name = str(data.get("uploaded_image_name", schema.get("uploaded_image_name", "")))
    uploaded_image_type = str(data.get("uploaded_image_type", schema.get("uploaded_image_type", "image/png")))
    uploaded_image_size_kb = float(data.get("uploaded_image_size_kb", schema.get("uploaded_image_size_kb", 0.0)))
    uploaded_image_w = data.get("uploaded_image_w", schema.get("uploaded_image_w", None))
    uploaded_image_h = data.get("uploaded_image_h", schema.get("uploaded_image_h", None))

    named_spaces = []
    for s in data.get("named_spaces", []):
        if isinstance(s, dict):
            s_copy = dict(s)
            s_copy["cells"] = [_parse_m12_coord_tuple(c) or tuple(c) for c in s.get("cells", [])]
            walls_copy = {}
            for d_k, d_list in s.get("walls", {}).items():
                cleaned_w = []
                if isinstance(d_list, list):
                    for w_item in d_list:
                        t_wk = _parse_m12_coord_tuple(w_item.get("wk"))
                        if t_wk and len(t_wk) == 4:
                            cleaned_w.append({"wk": t_wk, "face": str(w_item.get("face", ""))})
                walls_copy[d_k] = cleaned_w
            s_copy["walls"] = walls_copy
            named_spaces.append(s_copy)

    return {
        "m15_x_axes": x_axes,
        "m15_y_axes": y_axes,
        "m15_col_length_cm": col_length_cm,
        "m15_col_width_cm": col_width_cm,
        "m15_new_col_b": col_width_cm,
        "m15_new_col_t": col_length_cm,
        "m15_new_col_model": f"C({int(col_width_cm)}x{int(col_length_cm)})",
        "m15_col_placed": col_plc,
        "m15_col_removed": col_rem,
        "m15_col_dirs": col_dirs,
        "m15_col_shifts": col_shifts,
        "m15_col_shifted": col_shifted,
        "m15_walls_placed": walls_placed,
        "m15_wall_thickness": wall_thick,
        "m15_wall_removed": wall_rem,
        "m15_default_wall_height": def_h,
        "m15_parapet_wall_height": parapet_h,
        "m15_parapet_walls": parapet_walls,
        "m15_wall_heights": wall_heights,
        "m15_windows": windows,
        "m15_doors": doors,
        "m15_next_op_id": next_op_id,
        "m15_window_types": window_types,
        "m15_door_types": door_types,
        "m15_brick_type": brick_type,
        "m15_brick_size": brick_size,
        "m15_mortar_thickness_cm": mortar_thickness_cm,
        "m15_brick_custom_l": brick_custom_l,
        "m15_brick_custom_w": brick_custom_w,
        "m15_brick_custom_h": brick_custom_h,
        "m15_plaster_faces": plaster_faces,
        "m15_col_props": col_props,
        "m15_deleted_cols_history": deleted_cols_history,
        "m15_price_brick_per_thousand": price_brick,
        "m15_price_sand_per_m3": price_sand,
        "m15_price_cement_per_ton": price_cement,
        "m15_price_plaster_labor_per_m2": price_plaster_labor,
        "m15_uploaded_image_b64": uploaded_image_b64,
        "m15_uploaded_image_name": uploaded_image_name,
        "m15_uploaded_image_type": uploaded_image_type,
        "m15_uploaded_image_size_kb": uploaded_image_size_kb,
        "m15_uploaded_image_w": uploaded_image_w,
        "m15_uploaded_image_h": uploaded_image_h,
        "m15_named_spaces": named_spaces,
        "m15_merged_wall_label_style": str(data.get("merged_wall_label_style", schema.get("merged_wall_label_style", "single"))),
        "m15_item_descriptions": dict(data.get("item_descriptions", {})),
        "m15_plaster_qty_factor": float(data.get("plaster_qty_factor", schema.get("plaster_qty_factor", 1.00))),
        "m15_input_plaster_qty_factor": float(data.get("plaster_qty_factor", schema.get("plaster_qty_factor", 1.00))),
        "m15_manual_boq_items": [dict(x) for x in data.get("manual_boq_items", []) if isinstance(x, dict)],
        "mod15_project_rates": {
            str(k).strip().upper(): round(float(v), 2)
            for k, v in (data.get("mod15_project_rates") or {}).items()
            if str(k).strip()
        } if isinstance(data.get("mod15_project_rates"), dict) else {},
        "mod15_selected_fm_codes": [
            str(c).strip().upper()
            for c in (data.get("mod15_selected_fm_codes") or [])
            if str(c).strip().upper().startswith("FM-")
        ] if isinstance(data.get("mod15_selected_fm_codes"), list) else [],
        "mod15_fm_quantities": {
            str(k).strip().upper(): round(max(0.0, float(v)), 2)
            for k, v in (data.get("mod15_fm_quantities") or {}).items()
            if str(k).strip().upper().startswith("FM-")
        } if isinstance(data.get("mod15_fm_quantities"), dict) else {},
        "mod15_deleted_boq_codes": [
            str(c).strip().upper()
            for c in (data.get("mod15_deleted_boq_codes") or [])
            if str(c).strip().upper().startswith(("FA-", "FM-"))
        ] if isinstance(data.get("mod15_deleted_boq_codes"), list) else [],
        "mod15_saved_row_cache": {
            str(k).strip().upper(): {
                "qty": round(max(0.0, float(v.get("qty", 0.0))), 2),
                "unit_price": round(max(0.0, float(v.get("unit_price", 0.0))), 2),
            }
            for k, v in (data.get("mod15_saved_row_cache") or {}).items()
            if str(k).strip().upper().startswith(("FA-", "FM-")) and isinstance(v, dict)
        } if isinstance(data.get("mod15_saved_row_cache"), dict) else {},
    }


def _ensure_module15_state(cfg: dict | None = None) -> None:
    """Build/refresh session_state for Module 15 safely."""
    if cfg is None:
        cfg = st.session_state.get("cfg", {})

    nested = cfg.get("module_15_masonry_plaster")
    if not isinstance(nested, dict):
        nested = get_default_module_15_state()
        cfg["module_15_masonry_plaster"] = nested

    if "m15_x_axes" in st.session_state:
        _ss_x = list(st.session_state.get("m15_x_axes", []))
        _ss_y = list(st.session_state.get("m15_y_axes", []))
        _disk_x = list(nested.get("x_axes", [0.0, 4.0, 8.0]))
        _disk_y = list(nested.get("y_axes", [0.0, 3.0, 6.0]))
        _ss_is_stale_or_truncated = (
            len(_ss_x) <= 3
            and len(_ss_y) <= 3
            and len(st.session_state.get("m15_col_placed", [])) <= 3
            and not st.session_state.get("m15_walls_placed")
            and (
                len(_disk_x) > 3
                or len(_disk_y) > 3
                or len(nested.get("col_placed", [])) > 3
                or bool(nested.get("walls_placed"))
            )
        )
        if _ss_is_stale_or_truncated:
            _next_gv = int(st.session_state.get("_m15_grid_ver", 0)) + 1
            _clear_m15_session_keys()
            st.session_state["_m15_grid_ver"] = _next_gv

    if "m15_x_axes" in st.session_state:
        cfg["module_15_masonry_plaster"] = st.session_state.get("module_15_data", nested)
        st.session_state["current_project"] = cfg
        if "m15_new_col_b" not in st.session_state:
            st.session_state["m15_new_col_b"] = float(nested.get("new_col_b", nested.get("col_width_cm", 25.0)))
        if "m15_new_col_t" not in st.session_state:
            st.session_state["m15_new_col_t"] = float(nested.get("new_col_t", nested.get("col_length_cm", 60.0)))
        if "m15_col_width_cm" not in st.session_state:
            st.session_state["m15_col_width_cm"] = st.session_state["m15_new_col_b"]
        if "m15_col_length_cm" not in st.session_state:
            st.session_state["m15_col_length_cm"] = st.session_state["m15_new_col_t"]
        if "m15_new_col_model" not in st.session_state:
            st.session_state["m15_new_col_model"] = f"C({int(st.session_state['m15_new_col_b'])}x{int(st.session_state['m15_new_col_t'])})"
        if "m15_named_spaces" not in st.session_state:
            st.session_state["m15_named_spaces"] = _deserialize_module_15_state(nested).get("m15_named_spaces", [])
        if "m15_price_brick_per_thousand" not in st.session_state:
            st.session_state["m15_price_brick_per_thousand"] = float(nested.get("price_brick_per_thousand", 2500.0))
        if "m15_price_sand_per_m3" not in st.session_state:
            st.session_state["m15_price_sand_per_m3"] = float(nested.get("price_sand_per_m3", 200.0))
        if "m15_price_cement_per_ton" not in st.session_state:
            st.session_state["m15_price_cement_per_ton"] = float(nested.get("price_cement_per_ton", 4000.0))
        if "m15_price_plaster_labor_per_m2" not in st.session_state:
            st.session_state["m15_price_plaster_labor_per_m2"] = float(nested.get("price_plaster_labor_per_m2", 70.0))
        if "m15_item_descriptions" not in st.session_state:
            st.session_state["m15_item_descriptions"] = dict(nested.get("item_descriptions", {}))
        if "m15_plaster_qty_factor" not in st.session_state:
            st.session_state["m15_plaster_qty_factor"] = float(nested.get("plaster_qty_factor", 1.00))
        if "m15_input_plaster_qty_factor" not in st.session_state:
            st.session_state["m15_input_plaster_qty_factor"] = float(nested.get("plaster_qty_factor", 1.00))
        if "m15_manual_boq_items" not in st.session_state:
            st.session_state["m15_manual_boq_items"] = [dict(x) for x in nested.get("manual_boq_items", []) if isinstance(x, dict)]
        return

    deserialized = _deserialize_module_15_state(nested)
    for k, v in deserialized.items():
        st.session_state[k] = v

    st.session_state["m15_n_x"] = len(deserialized["m15_x_axes"])
    st.session_state["m15_n_y"] = len(deserialized["m15_y_axes"])
    for idx, xv in enumerate(deserialized["m15_x_axes"]):
        st.session_state[f"m15_x_val_{idx}"] = float(xv)
    for idx, yv in enumerate(deserialized["m15_y_axes"]):
        st.session_state[f"m15_y_val_{idx}"] = float(yv)
    for idx in range(len(deserialized["m15_x_axes"]) - 1):
        sp = round(deserialized["m15_x_axes"][idx+1] - deserialized["m15_x_axes"][idx], 2)
        st.session_state[f"m15_x_sp_{idx}"] = float(sp)
    for idx in range(len(deserialized["m15_y_axes"]) - 1):
        sp = round(deserialized["m15_y_axes"][idx+1] - deserialized["m15_y_axes"][idx], 2)
        st.session_state[f"m15_y_sp_{idx}"] = float(sp)
    _gv = int(st.session_state.get("_m15_grid_ver", 0))
    st.session_state[f"m15_n_v_axes_v{_gv}"] = len(deserialized["m15_x_axes"])
    st.session_state[f"m15_n_h_axes_v{_gv}"] = len(deserialized["m15_y_axes"])
    for idx in range(len(deserialized["m15_x_axes"]) - 1):
        sp = round(deserialized["m15_x_axes"][idx+1] - deserialized["m15_x_axes"][idx], 2)
        st.session_state[f"m15_x_sp_{idx}_v{_gv}"] = float(sp)
    for idx in range(len(deserialized["m15_y_axes"]) - 1):
        sp = round(deserialized["m15_y_axes"][idx+1] - deserialized["m15_y_axes"][idx], 2)
        st.session_state[f"m15_y_sp_{idx}_v{_gv}"] = float(sp)
    st.session_state["_m15_synced_x_axes"] = list(deserialized["m15_x_axes"])
    st.session_state["_m15_synced_y_axes"] = list(deserialized["m15_y_axes"])
    st.session_state["_m15_synced_nx"] = len(deserialized["m15_x_axes"])
    st.session_state["_m15_synced_ny"] = len(deserialized["m15_y_axes"])
    st.session_state["m15_default_h_input"] = float(deserialized["m15_default_wall_height"])
    st.session_state["m15_parapet_h_input"] = float(deserialized.get("m15_parapet_wall_height", 1.0))

    st.session_state["module_15_data"] = nested
    cfg["module_15_masonry_plaster"] = nested
    st.session_state["current_project"] = cfg


def _clear_m15_session_keys() -> None:
    """Clear all m15_*, _m15_*, and module_15_data keys from st.session_state (excluding Agreement & W.O keys in Module 16)."""
    for k in list(st.session_state.keys()):
        if k.startswith(("m15_agr_", "m15_wo_", "m15_agreement_wo")):
            continue
        if k.startswith("m15_") or k.startswith("_m15_") or k in ("module_15_data", "mod15_project_rates", "mod15_selected_fm_codes", "mod15_fm_quantities", "mod15_deleted_boq_codes", "mod15_saved_row_cache", "mod15_pending_delete_row", "mod15_play_delete_beep", "mod15_show_delete_red_banner"):
            del st.session_state[k]


def reset_module_15_state(cfg: dict | None = None) -> None:
    """
    Reset Module 15 state to standard ECP defaults, clear session state and persist immediately.
    """
    if cfg is None:
        cfg = st.session_state.get("cfg", {})
    cfg["_m15_reset_v1_done"] = True
    def_m15 = get_default_module_15_state()
    _clear_m15_session_keys()
    cfg["module_15_masonry_plaster"] = dict(def_m15)
    st.session_state["module_15_data"] = dict(def_m15)
    _ensure_module15_state(cfg)
    save_settings()



def set_active_profile(profile_name: str, clear_cache: bool = True) -> None:
    """Switch active profile, load its data into cfg, and clear widget session cache."""
    pdata = load_profiles_data()
    profiles = pdata.get("profiles", {})
    if profile_name not in profiles:
        return

    # Ensure any live changes in current active profile are committed before switching
    # (Skip redundant disk write when launching directly from Projects Manager screen where no module inputs were edited)
    current_active = st.session_state.get("_active_profile_name")
    if (
        current_active
        and current_active != profile_name
        and current_active in profiles
        and "cfg" in st.session_state
        and st.session_state.get("nav_view") == "module"
    ):
        try:
            save_settings()
        except Exception:
            pass

    now_full = _get_now_str(with_seconds=True)
    is_same_active_in_mem = (
        current_active == profile_name
        and pdata.get("active_profile") == profile_name
        and isinstance(st.session_state.get("cfg"), dict)
        and bool(st.session_state.get("_settings_loaded_from_file"))
    )

    prev_last_used = str(profiles[profile_name].get("last_used_at", "")) if profile_name in profiles else ""
    pdata["active_profile"] = profile_name
    if profile_name in profiles:
        profiles[profile_name]["last_used_at"] = now_full

    # Fast re-open path when re-entering the already-active loaded project without switching profiles:
    # avoids redundant 3.2MB fsync disk write, preserves st.cache_data, and keeps prepared module state intact.
    if is_same_active_in_mem:
        if prev_last_used[:16] != now_full[:16]:
            save_profiles_data(pdata)
        profile_cfg = profiles[profile_name].get("data", {})
        cur_cfg = st.session_state["cfg"]
        cur_cfg["apartment_name"] = profile_name
        cur_cfg["cs_project_name"] = profile_name
        cur_cfg["deleted_modules_trash"] = profile_cfg.get("deleted_modules_trash", {})
        cur_cfg["enabled_modules"] = get_project_enabled_modules(profile_name)
        st.session_state["current_project"] = cur_cfg
        _sync_master_templates_and_project_boq(cur_cfg)
        return

    save_profiles_data(pdata)

    st.session_state["_active_profile_name"] = profile_name

    # Merge target profile's data with defaults
    new_cfg = dict(ECP_DEFAULTS)
    new_cfg["module_9_strap_footing"] = get_default_module_9_state()
    new_cfg["module_10_diagonal_strap"] = get_default_module_10_state()
    new_cfg["module_11_ground_beam"] = get_default_module_11_state()
    new_cfg["module_12_brick_survey"] = get_default_module_12_state()
    new_cfg["module_15_masonry_plaster"] = get_default_module_15_state()
    profile_cfg = profiles[profile_name].get("data", {})
    for k, v in profile_cfg.items():
        new_cfg[k] = v
    new_cfg["apartment_name"] = profile_name
    new_cfg["cs_project_name"] = profile_name

    # Ensure deleted_modules_trash and enabled_modules are explicitly present in session
    trash = profile_cfg.get("deleted_modules_trash", {})
    new_cfg["deleted_modules_trash"] = trash
    new_cfg["enabled_modules"] = get_project_enabled_modules(profile_name)

    migrate_module_9_in_project_dict(new_cfg)
    migrate_module_10_in_project_dict(new_cfg)
    migrate_module_11_in_project_dict(new_cfg)
    migrate_module_12_in_project_dict(new_cfg)
    migrate_module_15_in_project_dict(new_cfg)

    st.session_state["cfg"] = new_cfg
    st.session_state["current_project"] = new_cfg
    st.session_state["selected_module_idx"] = int(new_cfg.get("selected_module_idx", 0))
    st.session_state["_settings_loaded_from_file"] = True

    # Wipe old Module 9, 10, 11, 12 & 15 session data so the new project's values are loaded cleanly
    st.session_state.pop("module_9_data", None)
    st.session_state.pop("module_10_data", None)
    st.session_state.pop("module_11_data", None)
    st.session_state.pop("module_12_data", None)
    st.session_state.pop("module_15_data", None)
    _clear_m12_session_keys()
    _clear_m15_session_keys()
    _clear_project_boq_session_keys()
    if clear_cache:
        _clear_widget_cache()
    _ensure_module9_state(new_cfg)
    _ensure_module10_state(new_cfg)
    _ensure_module11_state(new_cfg)
    _ensure_module12_state(new_cfg)
    _ensure_module15_state(new_cfg)
    _sync_master_templates_and_project_boq(new_cfg)


def _sync_master_templates_and_project_boq(cfg_dict: dict) -> None:
    """Auto-load shared Master BOQ Store into session_state and isolate per-project project_boq."""
    import copy as _copy_mod
    try:
        from utils.template_manager import load_master_templates
        load_master_templates()
    except Exception:
        pass
    try:
        raw_pboq = cfg_dict.get("project_boq") if isinstance(cfg_dict, dict) else None
        st.session_state["project_boq"] = _copy_mod.deepcopy(raw_pboq) if isinstance(raw_pboq, dict) else {}
    except Exception:
        pass



def create_project(
    project_name: str,
    owner_name: str = "",
    copy_from: str = None,
    description: str = "",
    enabled_modules: list = None,
) -> str:
    """Create a new project with clean defaults or cloned from an existing project."""
    name = (project_name or "").strip()
    if not name:
        # Generate auto-incremented name like 'مشروع 1', 'مشروع 2'
        projects = get_all_projects()
        idx = len(projects) + 1
        while f"مشروع {idx}" in projects:
            idx += 1
        name = f"مشروع {idx}"

    pdata = load_profiles_data()
    profiles = pdata.get("profiles", {})

    # Ensure uniqueness
    base_name = name
    counter = 2
    while name in profiles:
        name = f"{base_name} ({counter})"
        counter += 1

    # Populate data
    if copy_from and copy_from in profiles:
        src_data = dict(profiles[copy_from].get("data", {}))
        new_data = dict(ECP_DEFAULTS)
        new_data.update(src_data)
        if not description:
            description = f"نسخة من {copy_from}"
    else:
        new_data = get_default_project_state(project_name=name, owner_name=owner_name)

    # Ensure clean isolated default schema for module_8, module_9, module_10, module_11 & module_12
    migrate_module_8_in_project_dict(new_data)
    migrate_module_9_in_project_dict(new_data)
    migrate_module_10_in_project_dict(new_data)
    migrate_module_11_in_project_dict(new_data)
    migrate_module_12_in_project_dict(new_data)
    migrate_module_15_in_project_dict(new_data)
    migrate_module_16_in_project_dict(new_data)

    all_module_indices = {m["idx"] for m in ALL_MODULES}
    # Apply enabled_modules if provided or inherited
    if enabled_modules is not None and isinstance(enabled_modules, list):
        valid_mods = [int(i) for i in enabled_modules if int(i) in all_module_indices]
        new_data["enabled_modules"] = sorted(list(set(valid_mods))) if valid_mods else [ALL_MODULES[0]["idx"]]
        new_data["selected_module_idx"] = new_data["enabled_modules"][0]
    elif copy_from and copy_from in profiles and "enabled_modules" in src_data:
        new_data["enabled_modules"] = src_data["enabled_modules"]
        if new_data.get("selected_module_idx") not in new_data["enabled_modules"] and new_data["enabled_modules"]:
            new_data["selected_module_idx"] = new_data["enabled_modules"][0]
    elif "enabled_modules" not in new_data:
        new_data["enabled_modules"] = [m["idx"] for m in ALL_MODULES]
        new_data["selected_module_idx"] = new_data["enabled_modules"][0]

    new_data["apartment_name"] = name
    new_data["cs_project_name"] = name
    if owner_name:
        new_data["cs_owner_name"] = owner_name.strip()

    now_str = _get_now_str()
    now_full = _get_now_str(with_seconds=True)

    profiles[name] = {
        "name": name,
        "description": description or f"مشروع {name}",
        "created_at": now_str,
        "updated_at": now_str,
        "last_used_at": now_full,
        "data": new_data,
    }
    pdata["profiles"] = profiles
    pdata["active_profile"] = name
    save_profiles_data(pdata)

    set_active_project(name, clear_cache=True)
    return name

create_profile = create_project


def rename_project(old_name: str, new_name: str) -> bool:
    """Rename an existing project without losing data, and keep active state & Module 16 links synchronized."""
    new_clean = (new_name or "").strip()
    if not new_clean or old_name == new_clean:
        return False

    pdata = load_profiles_data()
    profiles = pdata.get("profiles", {})
    if old_name not in profiles:
        return False

    # Check if target name already exists
    if new_clean in profiles and new_clean != old_name:
        return False

    old_pref = get_safe_profile_filename_prefix(old_name)
    new_pref = get_safe_profile_filename_prefix(new_clean)

    pinfo = profiles.pop(old_name)
    pinfo["name"] = new_clean
    pinfo["updated_at"] = _get_now_str()
    pinfo["last_used_at"] = _get_now_str(with_seconds=True)
    proj_data = pinfo.setdefault("data", {})
    proj_data["apartment_name"] = new_clean
    proj_data["cs_project_name"] = new_clean

    # Migrate project-prefixed keys if prefix changed
    if old_pref and new_pref and old_pref != new_pref:
        for k in list(proj_data.keys()):
            if k.startswith(old_pref):
                suffix = k[len(old_pref):]
                new_k = f"{new_pref}{suffix}"
                if new_k not in proj_data:
                    proj_data[new_k] = proj_data[k]

    profiles[new_clean] = pinfo

    # Update Module 16 source references across all projects so links stay intact
    for _p_key, _p_entry in profiles.items():
        if not isinstance(_p_entry, dict):
            continue
        _pd = _p_entry.get("data")
        if not isinstance(_pd, dict):
            continue
        for _ref_k in ("m16_sel_mod1_proj", "m16_sel_mod15_proj", "m16_calc_mod1_proj", "m16_calc_mod15_proj"):
            if _pd.get(_ref_k) == old_name:
                _pd[_ref_k] = new_clean

    pdata["profiles"] = profiles

    # Update active profile if old_name was active on disk OR in current session_state
    was_active = (
        pdata.get("active_profile") == old_name
        or st.session_state.get("_active_profile_name") == old_name
    )
    if was_active:
        pdata["active_profile"] = new_clean
        st.session_state["_active_profile_name"] = new_clean
        if "cfg" in st.session_state and isinstance(st.session_state["cfg"], dict):
            st.session_state["cfg"]["apartment_name"] = new_clean
            st.session_state["cfg"]["cs_project_name"] = new_clean
        if "current_project" in st.session_state and isinstance(st.session_state["current_project"], dict):
            st.session_state["current_project"]["apartment_name"] = new_clean
            st.session_state["current_project"]["cs_project_name"] = new_clean

    # Update in-memory Module 16 BOQ registries if present
    for _reg_key in ("mod1_projects", "mod15_projects"):
        _reg = st.session_state.get(_reg_key)
        if isinstance(_reg, dict) and old_name in _reg:
            _reg[new_clean] = _reg.pop(old_name)

    ok = save_profiles_data(pdata)
    _clear_widget_cache()
    return bool(ok)

rename_profile = rename_project


def delete_project(project_name: str) -> bool:
    """Delete a project. If it is the active project, switch to another."""
    pdata = load_profiles_data()
    profiles = pdata.get("profiles", {})
    if project_name not in profiles:
        return False

    profiles.pop(project_name)

    if not profiles:
        # Recreate a clean default project in Zero Column State
        now_str = _get_now_str()
        def_name = "مشروع 1"
        def_data = get_default_project_state(project_name=def_name)
        profiles[def_name] = {
            "name": def_name,
            "description": "مشروع افتراضي 1",
            "created_at": now_str,
            "updated_at": now_str,
            "data": def_data,
        }
        pdata["active_profile"] = def_name
    elif pdata.get("active_profile") == project_name:
        pdata["active_profile"] = list(profiles.keys())[0]

    pdata["profiles"] = profiles
    save_profiles_data(pdata)

    # Wipe from session state so save_settings never resurrects it
    if st.session_state.get("_active_profile_name") == project_name:
        st.session_state["_active_profile_name"] = None

    target_active = pdata["active_profile"]
    set_active_project(target_active, clear_cache=True)
    return True

delete_profile = delete_project


def duplicate_project(source_name: str, new_name: str = None) -> str:
    """Clone an existing project with a new name."""
    if not new_name:
        new_name = f"{source_name} (نسخة)"
    return create_project(new_name, copy_from=source_name)

duplicate_profile = duplicate_project


# ── PROJECT MODULE CUSTOMIZATION DEFINITIONS & HELPERS ───────────────────────
ALL_MODULES = [
    {"idx": 0, "key": "flat_slab", "name": "🟦 Module 1 — Integrated Structural Design (التصميم الإنشائي المتكامل)", "short": "Module 1"},
    {"idx": 1, "key": "columns", "name": "🏛️ Module 2 — Rectangular Columns (الأعمدة المستطيلة)", "short": "Module 2"},
    {"idx": 2, "key": "footings", "name": "🪸 Module 3 — Isolated Footings (القواعد المنفصلة ECP 203)", "short": "Module 3"},
    {"idx": 3, "key": "two_col_footings", "name": "📐 Module 4: Two-columns combined footings (تصميم قاعدة مشتركة لعمودين)", "short": "Module 4"},
    {"idx": 4, "key": "strap_footing", "name": "🔗 Module 5: Reinforced Concrete Strap Footing (قواعد الشدادات - الجار)", "short": "Module 5"},
    {"idx": 5, "key": "diagonal_strap_footing", "name": "📐 Module 6: Corner Footing with Diagonal Strap (قاعدة جار ركن بشداد مائل)", "short": "Module 6"},
    {"idx": 6, "key": "ground_beam", "name": "🧱 Module 7: Ground Beam Design & Detailing (تصميم وتفاصيل الميدات والسملات)", "short": "Module 7"},
    {"idx": 7, "key": "raft_foundations", "name": "🏗️ Module 8: Raft Foundations (اللبشة المسلحة)", "short": "Module 8"},
    {"idx": 8, "key": "ground_slab", "name": "🏗️ Module 9 — Ground Slabs (بلاطات الأرضيات الخرسانية SOG)", "short": "Module 9"},
    {"idx": 9, "key": "circular_tank_foundations", "name": "🛢️ Module 10: Circular Tank Foundations (قواعد الخزانات الدائرية)", "short": "Module 10"},
    {"idx": 10, "key": "standalone_flat_slab", "name": "🏢 Module 11: Standalone - Flat Slabs (البلاطة اللاكمرية المستقلة)", "short": "Module 11"},
    {"idx": 11, "key": "steel_bars", "name": "⚙️ Module 12 — Steel Rebar Dimensions & Weights (أقطار وأوزان حديد التسليح)", "short": "Module 12"},
    {"idx": 12, "key": "concrete_survey", "name": "📊 Module 13 — Concrete Quantity Survey (حصر الكميات الخرسانية)", "short": "Module 13"},
    {"idx": 14, "key": "masonry_plaster", "name": "🧱 Module 15: Masonry & Plastering Works (اعمال المباني والمحارة)", "short": "Module 15"},
    {"idx": 15, "key": "module_16", "name": "📊 16 - Integrated Survey & Cost Estimate (المقايسة الهندسية الموحدة - مشروع محفوظ)", "short": "Module 16"},
]


def get_project_enabled_modules(project_name: str) -> list:
    """
    Return list of enabled module indices (0..5) for the given project.
    Strictly excludes any module currently present in deleted_modules_trash.
    Defaults to all non-deleted modules if not specifically configured.
    """
    profiles = get_all_projects()
    pinfo = profiles.get(project_name, {})
    data = pinfo.get("data", {}) if pinfo else {}

    trash = data.get("deleted_modules_trash", {})
    deleted_indices = [int(k) for k in trash.keys()] if isinstance(trash, dict) else []
    available_indices = [m["idx"] for m in ALL_MODULES if m["idx"] not in deleted_indices]

    if not available_indices:
        return []

    enabled = data.get("enabled_modules", None)
    if isinstance(enabled, list) and len(enabled) > 0:
        valid_indices = [
            int(i) for i in enabled
            if isinstance(i, (int, float, str)) and str(i).isdigit() and int(i) in available_indices
        ]
        if valid_indices:
            return sorted(list(set(valid_indices)))

    return available_indices


def set_project_enabled_modules(project_name: str, enabled_indices: list) -> bool:
    """
    Save enabled module indices for a project into profiles.json.
    Guarantees that deleted modules (in deleted_modules_trash) can NEVER be re-enabled.
    """
    pdata = load_profiles_data()
    profiles = pdata.get("profiles", {})
    if project_name not in profiles:
        return False

    project_data = profiles[project_name].get("data", {})
    trash = project_data.get("deleted_modules_trash", {})
    deleted_indices = [int(k) for k in trash.keys()] if isinstance(trash, dict) else []
    available_indices = [m["idx"] for m in ALL_MODULES if m["idx"] not in deleted_indices]

    valid_indices = sorted(list(set([
        int(i) for i in enabled_indices if int(i) in available_indices
    ])))
    if not valid_indices and available_indices:
        valid_indices = [available_indices[0]]

    if "data" not in profiles[project_name]:
        profiles[project_name]["data"] = {}
    profiles[project_name]["data"]["enabled_modules"] = valid_indices

    # If previously selected module is no longer enabled, switch selection to first enabled module
    curr_mod_sel = profiles[project_name]["data"].get("selected_module_idx")
    if curr_mod_sel not in valid_indices:
        profiles[project_name]["data"]["selected_module_idx"] = valid_indices[0]

    profiles[project_name]["updated_at"] = _get_now_str()

    ok = save_profiles_data(pdata)
    if ok and project_name == get_active_project_name() and "cfg" in st.session_state:
        st.session_state["cfg"]["enabled_modules"] = valid_indices
        if st.session_state.get("selected_module_idx") not in valid_indices:
            st.session_state["selected_module_idx"] = valid_indices[0]
            st.session_state["cfg"]["selected_module_idx"] = valid_indices[0]
        if "current_project" in st.session_state and isinstance(st.session_state["current_project"], dict):
            st.session_state["current_project"]["enabled_modules"] = valid_indices
            st.session_state["current_project"]["selected_module_idx"] = valid_indices[0]
    return ok


def get_project_summary(project_name: str) -> dict:
    """
    Extract geometric & design summary metrics for a project
    to render on the project management cards.
    Accurately detects whether the project is in Flat Slab, Concrete Survey, or Ground Slab mode.
    """
    profiles = get_all_projects()
    pinfo = profiles.get(project_name, {})
    data = pinfo.get("data", {}) if pinfo else {}

    mod_idx = int(data.get("selected_module_idx", 0))

    if mod_idx in (12, 5):
        # ── Module 13: Concrete Survey & Takeoff (حصر الخرسانات) ──
        n_col_types = int(data.get("cs_n_types", 1))
        n_cols_active = sum(int(data.get(f"cs_ncols_{i}", 0)) for i in range(n_col_types))
        n_cols_total = n_cols_active

        n_slabs = int(data.get("cs_fs_n_slabs", 1))
        slab_areas = []
        for i in range(n_slabs):
            slx = float(data.get(f"cs_fs_lx_{i}", 0.0))
            sly = float(data.get(f"cs_fs_ly_{i}", 0.0))
            srep = int(data.get(f"cs_fs_n_rep_{i}", 1))
            slab_areas.append(slx * sly * srep)
        area = sum(slab_areas) if slab_areas else 0.0
        total_w = float(data.get("cs_fs_lx_0", 0.0))
        total_h = float(data.get("cs_fs_ly_0", 0.0))
        n_lx = n_slabs
        n_ly = 1
        ts = float(data.get("cs_fs_ts", data.get("cs_t_slab", 20.0)))
        floors = 1
        module_name = "Concrete Quantity Survey"

    elif mod_idx in (8, 3):
        # ── Module 9: Ground Slab (البلاطات الأرضية) ──
        total_w = float(data.get("gs_lx", 30.0))
        total_h = float(data.get("gs_ly", 20.0))
        area = total_w * total_h
        n_cols_active = 0
        n_cols_total = 0
        n_lx = 1
        n_ly = 1
        ts = float(data.get("gs_ts", 20.0))
        floors = 1
        module_name = "Ground Slabs"

    elif mod_idx == 1:
        # ── Module 2: Rectangular Columns ──
        total_w = 0.0
        total_h = 0.0
        area = 0.0
        n_cols_active = 1
        n_cols_total = 1
        n_lx = 1
        n_ly = 1
        ts = 0.0
        floors = 1
        module_name = "Rectangular Columns"

    elif mod_idx == 2:
        # ── Module 3: Isolated Footings ──
        total_w = 0.0
        total_h = 0.0
        area = 0.0
        n_cols_active = 1
        n_cols_total = 1
        n_lx = 1
        n_ly = 1
        ts = 0.0
        floors = 1
        module_name = "Isolated Footings"

    elif mod_idx == 3:
        # ── Module 4: Two-columns combined footings ──
        total_w = 0.0
        total_h = 0.0
        area = 0.0
        n_cols_active = 2
        n_cols_total = 2
        n_lx = 1
        n_ly = 1
        ts = 0.0
        floors = 1
        module_name = "Two-columns combined footings"

    elif mod_idx == 4:
        # ── Module 5: Strap Footing ──
        total_w = 0.0
        total_h = 0.0
        area = 0.0
        n_cols_active = 2
        n_cols_total = 2
        n_lx = 1
        n_ly = 1
        ts = 0.0
        floors = 1
        module_name = "Reinforced Concrete Strap Footing"

    elif mod_idx == 5:
        # ── Module 6: Corner Footing with Diagonal Strap ──
        total_w = 0.0
        total_h = 0.0
        area = 0.0
        n_cols_active = 2
        n_cols_total = 2
        n_lx = 1
        n_ly = 1
        ts = 0.0
        floors = 1
        module_name = "Corner Footing with Diagonal Strap"

    elif mod_idx == 6:
        # ── Module 7: Ground Beam Design & Detailing ──
        total_w = 0.0
        total_h = 0.0
        area = 0.0
        n_cols_active = 0
        n_cols_total = 0
        n_lx = 1
        n_ly = 1
        ts = 0.0
        floors = 1
        module_name = "Ground Beam Design & Detailing"

    elif mod_idx == 7:
        # ── Module 8: Raft Foundations ──
        total_w = 0.0
        total_h = 0.0
        area = 0.0
        n_cols_active = 0
        n_cols_total = 0
        n_lx = 1
        n_ly = 1
        ts = 0.0
        floors = 1
        module_name = "Raft Foundations"

    elif mod_idx == 9:
        # ── Module 10: Circular Tank Foundations ──
        total_w = 0.0
        total_h = 0.0
        area = 0.0
        n_cols_active = 0
        n_cols_total = 0
        n_lx = 1
        n_ly = 1
        ts = 0.0
        floors = 1
        module_name = "Circular Tank Foundations"

    elif mod_idx == 10:
        # ── Module 11: Standalone - Flat Slabs ──
        n_lx = int(data.get("fs_n_lx", 2))
        n_ly = int(data.get("fs_n_ly", 2))
        lx_spans = [float(data.get(f"fs_lx_{i}", 6.0)) for i in range(n_lx)]
        ly_spans = [float(data.get(f"fs_ly_{j}", 6.0)) for j in range(n_ly)]
        c_left = float(data.get("fs_cant_left", 0.0))
        c_right = float(data.get("fs_cant_right", 0.0))
        c_btm = float(data.get("fs_cant_bottom", 0.0))
        c_top = float(data.get("fs_cant_top", 0.0))
        total_w = sum(lx_spans) + c_left + c_right
        total_h = sum(ly_spans) + c_btm + c_top
        area = total_w * total_h
        removed_cols = data.get("fs_removed_cols", [])
        removed_list = removed_cols if isinstance(removed_cols, list) else []
        if bool(data.get("fs_zero_col_mode", False)) or isinstance(data.get("fs_placed_cols"), list):
            placed_cols = data.get("fs_placed_cols") or []
            placed_list = placed_cols if isinstance(placed_cols, list) else []
            n_cols_total = len(placed_list)
            n_cols_active = len([c for c in placed_list if c not in removed_list])
        else:
            n_cols_total = (n_lx + 1) * (n_ly + 1)
            n_cols_active = max(0, n_cols_total - len(removed_list))
        ts = float(data.get("slab_ts_initial", 20.0))
        floors = int(data.get("slab_n_floors", 1))
        module_name = "Standalone - Flat Slabs"

    elif mod_idx in (11, 4):
        # ── Module 12: Steel Rebar ──
        total_w = 0.0
        total_h = 0.0
        area = 0.0
        n_cols_active = 0
        n_cols_total = 0
        n_lx = 1
        n_ly = 1
        ts = 0.0
        floors = 1
        module_name = "Steel Rebar"

    elif mod_idx in (14, 13):
        # ── Module 15: Masonry & Plastering Works (اعمال المباني والمحارة) ──
        m15 = data.get("module_15_masonry_plaster", {})
        xs = m15.get("x_axes", [0.0, 4.0, 8.0])
        ys = m15.get("y_axes", [0.0, 3.0, 6.0])
        total_w = float(xs[-1] - xs[0]) if len(xs) >= 2 else 0.0
        total_h = float(ys[-1] - ys[0]) if len(ys) >= 2 else 0.0
        area = total_w * total_h
        n_cols_total = len(m15.get("col_placed", []))
        n_cols_active = max(0, n_cols_total - len(m15.get("col_removed", [])))
        n_lx = max(len(xs) - 1, 1)
        n_ly = max(len(ys) - 1, 1)
        ts = float(m15.get("default_wall_height", 3.0))
        floors = 1
        module_name = "Masonry & Plastering Works"

    elif mod_idx == 15:
        # ── Module 16: Integrated Survey and Cost Estimated Table ──
        total_w = 0.0
        total_h = 0.0
        area = 0.0
        n_cols_active = 0
        n_cols_total = 0
        n_lx = 1
        n_ly = 1
        ts = 0.0
        floors = 1
        module_name = "Integrated Survey and Cost Estimated Table"

    else:
        # ── Module 1: Flat Slabs & General Grid ──
        n_lx = int(data.get("fs_n_lx", 2))
        n_ly = int(data.get("fs_n_ly", 2))

        lx_spans = [float(data.get(f"fs_lx_{i}", 6.0)) for i in range(n_lx)]
        ly_spans = [float(data.get(f"fs_ly_{j}", 6.0)) for j in range(n_ly)]

        c_left = float(data.get("fs_cant_left", 0.0))
        c_right = float(data.get("fs_cant_right", 0.0))
        c_btm = float(data.get("fs_cant_bottom", 0.0))
        c_top = float(data.get("fs_cant_top", 0.0))

        total_w = sum(lx_spans) + c_left + c_right
        total_h = sum(ly_spans) + c_btm + c_top
        area = total_w * total_h

        removed_cols = data.get("fs_removed_cols", [])
        removed_list = removed_cols if isinstance(removed_cols, list) else []
        if bool(data.get("fs_zero_col_mode", False)) or isinstance(data.get("fs_placed_cols"), list):
            placed_cols = data.get("fs_placed_cols") or []
            placed_list = placed_cols if isinstance(placed_cols, list) else []
            n_cols_total = len(placed_list)
            n_cols_active = len([c for c in placed_list if c not in removed_list])
        else:
            n_cols_total = (n_lx + 1) * (n_ly + 1)
            n_cols_active = max(0, n_cols_total - len(removed_list))

        ts = float(data.get("slab_ts_initial", 20.0))
        floors = int(data.get("slab_n_floors", 1))
        module_name = "Integrated Structural Design"

    # Project name is the project's primary identity
    p_name = pinfo.get("name", project_name)
    owner_name = str(data.get("cs_owner_name", "")).strip()

    return {
        "name": p_name,
        "project_name": p_name,
        "owner_name": owner_name,
        "description": pinfo.get("description", ""),
        "created_at": pinfo.get("created_at", ""),
        "updated_at": pinfo.get("updated_at", ""),
        "last_used_at": pinfo.get("last_used_at", pinfo.get("updated_at", "")),
        "n_lx": n_lx,
        "n_ly": n_ly,
        "total_w": total_w,
        "total_h": total_h,
        "area": area,
        "n_cols_active": n_cols_active,
        "n_cols_total": n_cols_total,
        "ts": ts,
        "floors": floors,
        "module_idx": mod_idx,
        "module_name": module_name,
    }

get_profile_summary = get_project_summary


def get_safe_profile_filename_prefix(project_name: str = None) -> str:
    """
    Generate a clean, sanitized prefix for exported files (PNG, PDF, HTML, DXF)
    e.g. 'Villa_Shorouk_' or 'Tower_Al_Amal_' to ensure outputs are distinct.
    """
    name = project_name or get_active_project_name()
    clean = re.sub(r'[\s/\\:*?"<>|]+', '_', name).strip('_')
    return f"{clean}_" if clean else "Project_"

get_safe_project_filename_prefix = get_safe_profile_filename_prefix


def _clone_project_with_inline_images(pinfo: dict) -> dict:
    """Ensure exported backup JSONs remain 100% self-contained by re-inlining cached images."""
    if not isinstance(pinfo, dict):
        return pinfo
    out = dict(pinfo)
    if isinstance(out.get("data"), dict):
        d_copy = dict(out["data"])
        for mk in ("module_15_masonry_plaster", "module_12_brick_survey"):
            if isinstance(d_copy.get(mk), dict):
                m_copy = dict(d_copy[mk])
                resolved = _resolve_nested_image_b64(m_copy, "")
                if resolved:
                    m_copy["uploaded_image_b64"] = resolved
                d_copy[mk] = m_copy
        out["data"] = d_copy
    return out


def export_project_json(project_name: str) -> str:
    """Return a standalone JSON export string for a single project."""
    projects = get_all_projects()
    if project_name not in projects:
        return ""
    pinfo = _clone_project_with_inline_images(projects[project_name])
    export_payload = {
        "version": "1.0",
        "type": "single_project",
        "exported_at": _get_now_str(),
        "project": pinfo,
    }
    return json.dumps(export_payload, indent=2, ensure_ascii=False)

export_profile_json = export_project_json


def export_all_projects_json() -> str:
    """Return a full backup JSON export string containing all projects."""
    pdata = load_profiles_data()
    exported_profs = {
        k: _clone_project_with_inline_images(v)
        for k, v in pdata.get("profiles", {}).items()
    }
    export_payload = {
        "version": "1.0",
        "type": "all_projects",
        "exported_at": _get_now_str(),
        "active_project": pdata.get("active_profile", "مشروع 1"),
        "projects": exported_profs,
    }
    return json.dumps(export_payload, indent=2, ensure_ascii=False)

export_all_profiles_json = export_all_projects_json


def import_project_json(json_content: str, overwrite: bool = False) -> tuple:
    """
    Import projects from a JSON string.
    Supports single_project, all_projects, raw project dicts, or legacy profiles/settings.
    Returns (success: bool, message: str).
    """
    try:
        data = json.loads(json_content)
    except Exception as e:
        return False, f"فشل قراءة ملف الـ JSON: {e}"

    if not isinstance(data, dict):
        return False, "تنسيق الملف غير صالح: المحتوى ليس كائناً صحيحاً (JSON Object)."

    pdata = load_profiles_data()
    existing_profiles = pdata.get("profiles", {})
    imported_count = 0
    now_str = _get_now_str()

    # Case A: Full backup package with "projects" or "profiles" dict
    items_dict = data.get("projects") or data.get("profiles")
    if items_dict and isinstance(items_dict, dict):
        for pname, pinfo in items_dict.items():
            if not isinstance(pinfo, dict):
                continue
            target_name = pname
            if target_name in existing_profiles and not overwrite:
                target_name = f"{pname} (مستورد)"
                counter = 2
                while target_name in existing_profiles:
                    target_name = f"{pname} (مستورد {counter})"
                    counter += 1

            new_profile_entry = {
                "name": target_name,
                "description": pinfo.get("description", "مستورد من ملف خارجي"),
                "created_at": pinfo.get("created_at", now_str),
                "updated_at": now_str,
                "data": pinfo.get("data", {}),
            }
            new_profile_entry["data"]["apartment_name"] = target_name
            new_profile_entry["data"]["cs_project_name"] = target_name
            existing_profiles[target_name] = new_profile_entry
            imported_count += 1

    # Case B: Single project / profile container
    elif (data.get("type") in ("single_project", "single_profile")) and (data.get("project") or data.get("profile")):
        pinfo = data.get("project") or data.get("profile")
        orig_name = pinfo.get("name", "Project Imported")
        target_name = orig_name
        if target_name in existing_profiles and not overwrite:
            target_name = f"{orig_name} (مستورد)"
            counter = 2
            while target_name in existing_profiles:
                target_name = f"{orig_name} (مستورد {counter})"
                counter += 1

        new_profile_entry = {
            "name": target_name,
            "description": pinfo.get("description", "مستورد من ملف خارجي"),
            "created_at": pinfo.get("created_at", now_str),
            "updated_at": now_str,
            "data": pinfo.get("data", {}),
        }
        new_profile_entry["data"]["apartment_name"] = target_name
        new_profile_entry["data"]["cs_project_name"] = target_name
        existing_profiles[target_name] = new_profile_entry
        pdata["active_profile"] = target_name
        imported_count += 1

    # Case C: Raw single project dict (contains 'name' and 'data')
    elif "name" in data and "data" in data and isinstance(data["data"], dict):
        orig_name = data.get("name", "Project Imported")
        target_name = orig_name
        if target_name in existing_profiles and not overwrite:
            target_name = f"{orig_name} (مستورد)"
            counter = 2
            while target_name in existing_profiles:
                target_name = f"{orig_name} (مستورد {counter})"
                counter += 1

        new_profile_entry = {
            "name": target_name,
            "description": data.get("description", "مستورد من ملف خارجي"),
            "created_at": data.get("created_at", now_str),
            "updated_at": now_str,
            "data": data.get("data", {}),
        }
        new_profile_entry["data"]["apartment_name"] = target_name
        new_profile_entry["data"]["cs_project_name"] = target_name
        existing_profiles[target_name] = new_profile_entry
        pdata["active_profile"] = target_name
        imported_count += 1

    # Case D: Raw flat settings dict (e.g. legacy user_settings.json)
    elif "fs_n_lx" in data or "slab_bc" in data or "col_Pu_input" in data:
        orig_name = str(data.get("cs_project_name") or data.get("apartment_name") or f"مشروع {len(existing_profiles) + 1}")
        target_name = orig_name
        if target_name in existing_profiles and not overwrite:
            target_name = f"{orig_name} (مستورد)"
            counter = 2
            while target_name in existing_profiles:
                target_name = f"{orig_name} (مستورد {counter})"
                counter += 1

        new_profile_entry = {
            "name": target_name,
            "description": "مستورد من ملف إعدادات",
            "created_at": now_str,
            "updated_at": now_str,
            "data": data,
        }
        new_profile_entry["data"]["apartment_name"] = target_name
        new_profile_entry["data"]["cs_project_name"] = target_name
        existing_profiles[target_name] = new_profile_entry
        pdata["active_profile"] = target_name
        imported_count += 1

    else:
        return False, "لم يتم التعرف على بنية ملف المشروع (تأكد من اختيار ملف JSON صالح)."

    if imported_count > 0:
        for p_entry in existing_profiles.values():
            if isinstance(p_entry, dict) and "data" in p_entry and isinstance(p_entry["data"], dict):
                migrate_module_9_in_project_dict(p_entry["data"])
                migrate_module_10_in_project_dict(p_entry["data"])
                migrate_module_11_in_project_dict(p_entry["data"])
                migrate_module_12_in_project_dict(p_entry["data"])
                migrate_module_15_in_project_dict(p_entry["data"])
        pdata["profiles"] = existing_profiles
        save_profiles_data(pdata)
        set_active_project(pdata.get("active_profile", list(existing_profiles.keys())[0]))
        return True, f"تم استيراد {imported_count} مشروع بنجاح وتحديث قائمة المشاريع."

    return False, "لم يتم العثور على مشاريع صالحة للاستيراد داخل الملف."

import_profile_json = import_project_json
get_all_projects = get_all_profiles
get_active_project_name = get_active_profile_name
get_active_project = get_active_profile
set_active_project = set_active_profile
sort_projects_by_recently_used = sort_profiles_dict_by_mru



# ═══════════════════════════════════════════════════════════════════════════════
#  INTEGRATED SETTINGS LOAD / SAVE / RESET
# ═══════════════════════════════════════════════════════════════════════════════

def load_settings() -> None:
    """
    Read active project from profiles.json → merge into st.session_state["cfg"].
    Guarantees that every project has completely isolated, independent settings.
    Never falls back to project 'flat 1' if another project is selected.
    Loads and normalizes Module 9, 10 & 11 sub-dictionaries cleanly.
    """
    data = load_profiles_data()
    profiles = data.get("profiles", {})
    active_name = get_active_project_name()

    if active_name not in profiles:
        active_name = list(profiles.keys())[0] if profiles else "flat 1"
        set_active_project(active_name, clear_cache=False)

    pinfo = profiles.get(active_name, {})
    pdata_dict = pinfo.get("data", {}) if pinfo else {}

    # Merge project data over defaults
    cfg = dict(ECP_DEFAULTS)
    for k, v in pdata_dict.items():
        cfg[k] = v

    cfg["apartment_name"] = active_name
    cfg["cs_project_name"] = active_name

    # Set file-loaded flag
    if pdata_dict:
        st.session_state["_settings_loaded_from_file"] = True
    else:
        st.session_state["_settings_loaded_from_file"] = False

    if not isinstance(cfg.get("fs_col_transforms"), dict):
        cfg["fs_col_transforms"] = {}
    if not isinstance(cfg.get("fs_edge_columns"), dict):
        cfg["fs_edge_columns"] = {}

    migrate_module_9_in_project_dict(cfg)
    migrate_module_10_in_project_dict(cfg)
    migrate_module_11_in_project_dict(cfg)
    migrate_module_12_in_project_dict(cfg)
    migrate_module_15_in_project_dict(cfg)

    st.session_state["cfg"] = cfg
    st.session_state["current_project"] = cfg
    st.session_state["_active_profile_name"] = active_name
    if "_fs_grid_ver" in cfg:
        st.session_state["_fs_grid_ver"] = int(cfg["_fs_grid_ver"])
    # Always default to the main projects screen on fresh app startup / new session
    if "nav_view" not in st.session_state:
        st.session_state["nav_view"] = "profile_manager"
    cfg["nav_view"] = "profile_manager"
    # Ensure Module 9, 10, 11, 12 & 15 session state is always populated correctly on app load
    _ensure_module9_state(cfg)
    _ensure_module10_state(cfg)
    _ensure_module11_state(cfg)
    _ensure_module12_state(cfg)
    _ensure_module15_state(cfg)
    _sync_master_templates_and_project_boq(cfg)



def save_settings() -> None:
    """
    Write st.session_state["cfg"] into active project inside profiles.json immediately.
    Guarantees instant persistence on widget modification and keeps Project Name synced.
    Never overwrites or drops enabled_modules or deleted_modules_trash.
    """
    cfg = st.session_state.get("cfg", {})
    if not cfg:
        return

    # Keep current live nav_view in memory session_state
    cfg["nav_view"] = st.session_state.get("nav_view", "module")

    # ── Persist Module 9 data: write nested dict + flat alias mirror ─────────
    m9 = st.session_state.get("module_9_data", {})
    if m9:
        # Primary storage: canonical nested dict
        nested_snap = {k: v for k, v in m9.items()}
        cfg["module_9_strap_footing"] = nested_snap

        # Flat alias mirror (backward compat for old readers)
        for cfg_key, m9_key in _M9_CFG_MAP.items():
            if m9_key in m9:
                cfg[cfg_key] = m9[m9_key]
        # Keep L1_ov in sync with L1_override
        if "L1_override" in m9:
            cfg["m9_L1_ov"] = m9["L1_override"]
    # ── End Module 9 persistence ─────────────────────────────────────────────

    # ── Persist Module 10 data: write nested dict ───────────────────────────
    m10 = st.session_state.get("module_10_data", {})
    if m10:
        cfg["module_10_diagonal_strap"] = {k: v for k, v in m10.items()}
    # ── End Module 10 persistence ────────────────────────────────────────────

    # ── Persist Module 11 data: write nested dict ───────────────────────────
    m11 = st.session_state.get("module_11_data", {})
    if m11:
        cfg["module_11_ground_beam"] = {k: v for k, v in m11.items()}
    # ── End Module 11 persistence ────────────────────────────────────────────

    # ── Persist Module 12 data: write nested dict ───────────────────────────
    if "m12_x_axes" in st.session_state:
        m12_serialized = _serialize_module_12_state(st.session_state)
        cfg["module_12_brick_survey"] = m12_serialized
        st.session_state["module_12_data"] = m12_serialized
    elif "module_12_data" in st.session_state and isinstance(st.session_state["module_12_data"], dict):
        cfg["module_12_brick_survey"] = dict(st.session_state["module_12_data"])
    # ── End Module 12 persistence ────────────────────────────────────────────

    # ── Persist Module 15 data: write nested dict ───────────────────────────
    if "m15_x_axes" in st.session_state:
        m15_serialized = _serialize_module_15_state(st.session_state)
        cfg["module_15_masonry_plaster"] = m15_serialized
        st.session_state["module_15_data"] = m15_serialized
    elif "module_15_data" in st.session_state and isinstance(st.session_state["module_15_data"], dict):
        cfg["module_15_masonry_plaster"] = dict(st.session_state["module_15_data"])

    if "module_15_masonry_plaster" in cfg and isinstance(cfg["module_15_masonry_plaster"], dict):
        if "m15_price_cement_per_ton" in st.session_state:
            cfg["module_15_masonry_plaster"]["price_cement_per_ton"] = float(st.session_state["m15_price_cement_per_ton"])
        if "m15_price_brick_per_thousand" in st.session_state:
            cfg["module_15_masonry_plaster"]["price_brick_per_thousand"] = float(st.session_state["m15_price_brick_per_thousand"])
        if "m15_price_sand_per_m3" in st.session_state:
            cfg["module_15_masonry_plaster"]["price_sand_per_m3"] = float(st.session_state["m15_price_sand_per_m3"])
        if "m15_price_plaster_labor_per_m2" in st.session_state:
            cfg["module_15_masonry_plaster"]["price_plaster_labor_per_m2"] = float(st.session_state["m15_price_plaster_labor_per_m2"])
        if "m15_item_descriptions" in st.session_state and isinstance(st.session_state["m15_item_descriptions"], dict):
            cfg["module_15_masonry_plaster"]["item_descriptions"] = dict(st.session_state["m15_item_descriptions"])
        if "m15_plaster_qty_factor" in st.session_state:
            cfg["module_15_masonry_plaster"]["plaster_qty_factor"] = float(st.session_state["m15_plaster_qty_factor"])
        elif "m15_input_plaster_qty_factor" in st.session_state:
            cfg["module_15_masonry_plaster"]["plaster_qty_factor"] = float(st.session_state["m15_input_plaster_qty_factor"])
        if "m15_manual_boq_items" in st.session_state and isinstance(st.session_state["m15_manual_boq_items"], list):
            cfg["module_15_masonry_plaster"]["manual_boq_items"] = [dict(x) for x in st.session_state["m15_manual_boq_items"] if isinstance(x, dict)]
        if "mod15_project_rates" in st.session_state and isinstance(st.session_state["mod15_project_rates"], dict):
            cfg["module_15_masonry_plaster"]["mod15_project_rates"] = {
                str(k).strip().upper(): round(float(v), 2)
                for k, v in st.session_state["mod15_project_rates"].items()
                if str(k).strip()
            }
        if "mod15_selected_fm_codes" in st.session_state and isinstance(st.session_state["mod15_selected_fm_codes"], list):
            cfg["module_15_masonry_plaster"]["mod15_selected_fm_codes"] = [
                str(c).strip().upper()
                for c in st.session_state["mod15_selected_fm_codes"]
                if str(c).strip().upper().startswith("FM-")
            ]
        if "mod15_fm_quantities" in st.session_state and isinstance(st.session_state["mod15_fm_quantities"], dict):
            cfg["module_15_masonry_plaster"]["mod15_fm_quantities"] = {
                str(k).strip().upper(): round(max(0.0, float(v)), 2)
                for k, v in st.session_state["mod15_fm_quantities"].items()
                if str(k).strip().upper().startswith("FM-")
            }
        if "mod15_deleted_boq_codes" in st.session_state and isinstance(st.session_state["mod15_deleted_boq_codes"], list):
            cfg["module_15_masonry_plaster"]["mod15_deleted_boq_codes"] = [
                str(c).strip().upper()
                for c in st.session_state["mod15_deleted_boq_codes"]
                if str(c).strip().upper().startswith(("FA-", "FM-"))
            ]
        if "mod15_saved_row_cache" in st.session_state and isinstance(st.session_state["mod15_saved_row_cache"], dict):
            cfg["module_15_masonry_plaster"]["mod15_saved_row_cache"] = {
                str(k).strip().upper(): {
                    "qty": round(max(0.0, float(v.get("qty", 0.0))), 2),
                    "unit_price": round(max(0.0, float(v.get("unit_price", 0.0))), 2),
                }
                for k, v in st.session_state["mod15_saved_row_cache"].items()
                if str(k).strip().upper().startswith(("FA-", "FM-")) and isinstance(v, dict)
            }
    # ── End Module 15 persistence ────────────────────────────────────────────

    # ── Persist Module 8 (Raft Foundations) & Unified Structural_Payload ────
    if "module_8_raft" in st.session_state and isinstance(st.session_state["module_8_raft"], dict):
        cfg["module_8_raft"] = dict(st.session_state["module_8_raft"])
    for _sp_k in ("Structural_Payload", "Structural_Payload_mod1", "Structural_Payload_mod11"):
        if _sp_k in st.session_state and isinstance(st.session_state[_sp_k], dict):
            cfg[_sp_k] = st.session_state[_sp_k]
    # ── End Module 8 persistence ─────────────────────────────────────────────

    active_name = get_active_project_name()
    pdata = load_profiles_data()
    profiles = pdata.get("profiles", {})

    if not active_name or active_name not in profiles:
        active_name = pdata.get("active_profile")
        if not active_name or active_name not in profiles:
            if profiles:
                active_name = list(profiles.keys())[0]
            else:
                return

    # Always keep cfg's internal project name fields aligned with active_name
    # (Never pop/overwrite profiles keys inside save_settings — renaming is strictly via rename_project)
    cfg["apartment_name"] = active_name
    cfg["cs_project_name"] = active_name

    clean_cfg = {k: _sanitize_for_json(v) for k, v in cfg.items()}
    clean_cfg["nav_view"] = st.session_state.get("nav_view", cfg.get("nav_view", "module"))

    # CRITICAL: enabled_modules and deleted_modules_trash must NEVER be overwritten with stale cfg values.
    # Pull authoritative values from existing_data in profiles.json if they exist.
    clean_cfg.pop("enabled_modules", None)
    clean_cfg.pop("deleted_modules_trash", None)

    existing_data = profiles[active_name].get("data", {})
    if "enabled_modules" in existing_data:
        clean_cfg["enabled_modules"] = existing_data["enabled_modules"]
    elif "enabled_modules" in cfg:
        clean_cfg["enabled_modules"] = cfg["enabled_modules"]

    if "deleted_modules_trash" in existing_data:
        clean_cfg["deleted_modules_trash"] = existing_data["deleted_modules_trash"]
    elif "deleted_modules_trash" in cfg:
        clean_cfg["deleted_modules_trash"] = cfg["deleted_modules_trash"]

    # ── STRUCTURAL DATA INTEGRITY SAFEGUARD ──────────────────────────────────────
    # Prevent code reloads, widget desyncs, or stale cfg instances from wiping out
    # custom project geometry, spans, columns, beams, voids, or overrides.
    if isinstance(existing_data, dict) and existing_data:
        has_rich_existing_geometry = (
            int(existing_data.get("fs_n_lx", 2) or 2) > 2
            or int(existing_data.get("fs_n_ly", 2) or 2) > 2
            or bool(existing_data.get("fs_placed_cols"))
            or bool(existing_data.get("fs_building_columns"))
            or bool(existing_data.get("fs_drop_beams"))
            or bool(existing_data.get("fs_void_panels"))
            or bool(existing_data.get("fs_col_transforms"))
            or bool(existing_data.get("rb_overrides"))
            or bool(existing_data.get("gb_overrides"))
            or bool(existing_data.get("ftg_overrides"))
            or bool(existing_data.get("confirmed_manual_footings"))
        )
        is_clean_cfg_default_geometry = (
            int(clean_cfg.get("fs_n_lx", 2) or 2) == 2
            and int(clean_cfg.get("fs_n_ly", 2) or 2) == 2
            and not clean_cfg.get("fs_placed_cols")
            and not clean_cfg.get("fs_building_columns")
            and not clean_cfg.get("fs_void_panels")
        )

        # 1. If clean_cfg is trying to silently clobber rich existing geometry with bare defaults (e.g. after reload)
        _explicit_clears = st.session_state.get("_explicit_cleared_cfg_keys", set())
        if not isinstance(_explicit_clears, set):
            _explicit_clears = set(_explicit_clears) if _explicit_clears else set()
        if has_rich_existing_geometry and is_clean_cfg_default_geometry:
            for geom_key in (
                "fs_n_lx", "fs_n_ly", "fs_cant_left", "fs_cant_right", "fs_cant_bottom", "fs_cant_top",
                "fs_zero_col_mode", "fs_placed_cols", "fs_removed_cols", "fs_col_props", "fs_col_transforms",
                "fs_edge_columns", "fs_void_panels", "fs_building_columns", "fs_drop_beams",
                "rb_overrides", "gb_overrides", "ftg_overrides", "confirmed_manual_footings", "_fs_grid_ver",
                "slab_bc", "slab_tc", "slab_ts_initial", "slab_n_floors", "slab_col_safety_factor",
                "slab_SDL", "slab_wall_load", "slab_LL", "slab_gamma_c", "slab_Fcu", "slab_Fy", "slab_cover",
                "slab_bottom_mesh_dia_idx", "slab_n_btm_mesh", "slab_top_mesh_dia_idx", "slab_n_top_mesh",
                "slab_col_extra_dia_idx", "slab_strip_top_extra_dia_idx", "slab_strip_bottom_extra_dia_idx",
                "fs_new_col_b", "fs_new_col_t", "fs_new_col_dir", "fs_new_col_sx", "fs_new_col_sy",
                "fs_beam_b_cm", "fs_beam_t_cm", "fs_beam_dia_main",
                "gb_b_unified", "gb_phi_bot", "gb_phi_top", "gb_phi_st", "gb_stirrups_m",
                "gb_h_wall", "gb_t_wall", "gb_axial_tie_ratio", "gb_level_type", "gb_has_wall",
                "cw_item_descriptions", "sfs_cw_item_descriptions", "cw_qty_factor", "sfs_cw_qty_factor"
            ):
                if geom_key in _explicit_clears:
                    continue
                if geom_key in existing_data and existing_data[geom_key] is not None:
                    clean_cfg[geom_key] = existing_data[geom_key]
                    if "cfg" in st.session_state:
                        st.session_state["cfg"][geom_key] = existing_data[geom_key]

            for ek, ev in existing_data.items():
                if (ek.startswith("fs_lx_") or ek.startswith("fs_ly_")) and ev is not None:
                    clean_cfg[ek] = ev
                    if "cfg" in st.session_state:
                        st.session_state["cfg"][ek] = ev

        # 2. Always retain existing structural calculation and override keys that might not be in clean_cfg
        for ek, ev in existing_data.items():
            if ek in _explicit_clears:
                continue
            if ek not in clean_cfg or clean_cfg[ek] is None:
                clean_cfg[ek] = ev
            elif ek in ("fs_building_columns", "fs_drop_beams", "rb_overrides", "gb_overrides", "ftg_overrides", "confirmed_manual_footings", "fs_void_panels", "fs_col_transforms", "cw_item_descriptions", "sfs_cw_item_descriptions") and not clean_cfg[ek] and ev:
                clean_cfg[ek] = ev
                if "cfg" in st.session_state:
                    st.session_state["cfg"][ek] = ev

    # ── Guard: If data has not changed, do not touch disk to prevent false git dirty status ──
    prev_data = profiles.get(active_name, {}).get("data", {})
    if prev_data == clean_cfg and pdata.get("active_profile") == active_name:
        return

    profiles[active_name]["data"] = clean_cfg
    profiles[active_name]["updated_at"] = _get_now_str()
    profiles[active_name]["last_used_at"] = _get_now_str(with_seconds=True)
    pdata["profiles"] = profiles
    pdata["active_profile"] = active_name

    ok = save_profiles_data(pdata)
    st.session_state["_last_save_ok"] = ok


    # Also keep user_settings.json in sync for legacy compatibility
    try:
        with open(SETTINGS_FILE, "w", encoding="utf-8") as f:
            json.dump(clean_cfg, f, indent=2, ensure_ascii=False)
    except Exception:
        pass

    # Prompt #47: Auto-refresh lightweight floor-plan preview thumbnail whenever Module 1 or Module 15 project data is saved
    try:
        sel_mod_i = int(clean_cfg.get("selected_module_idx", -1) if clean_cfg.get("selected_module_idx") is not None else -1)
        if sel_mod_i in (0, 14):
            from utils.preview_thumbnails import ensure_project_thumbnail
            ensure_project_thumbnail(
                active_name,
                "mod15" if sel_mod_i == 14 else "mod1",
                project_data=clean_cfg,
                force=True,
            )
    except Exception:
        pass


def reset_settings() -> None:
    """
    Reset the active profile's configuration to standard ECP defaults.
    """
    active_name = get_active_profile_name()
    cfg = get_default_project_state(project_name=active_name)
    _clear_m12_session_keys()
    _clear_m15_session_keys()
    cfg["module_12_brick_survey"] = get_default_module_12_state()
    cfg["module_15_masonry_plaster"] = get_default_module_15_state()
    st.session_state["cfg"] = cfg
    _ensure_module12_state(cfg)
    _ensure_module15_state(cfg)
    save_settings()
    _clear_widget_cache()
    _ensure_module12_state(cfg)
    _ensure_module15_state(cfg)


def reset_font_sizes() -> None:
    """Reset font sizes to fixed 14px."""
    cfg = st.session_state.get("cfg", {})
    cfg["font_size_inputs"] = 14
    cfg["font_size_outputs"] = 14
    st.session_state["cfg"] = cfg
    save_settings()


def render_font_controls() -> None:
    """No-op: Font sizes are fixed at 14px."""
    pass


def cfg_val(key: str, default=None):
    """Convenience getter: returns the current value for a settings key, properly preserving 0/False."""
    if "cfg" not in st.session_state:
        load_settings()
    cfg_dict = st.session_state.get("cfg", {})
    if key in cfg_dict and cfg_dict[key] is not None:
        return cfg_dict[key]
    if key in ECP_DEFAULTS and ECP_DEFAULTS[key] is not None:
        return ECP_DEFAULTS[key]
    return default


def cfg_set(key: str, value) -> None:
    """Set a value in cfg and immediately persist to disk."""
    if "cfg" not in st.session_state:
        load_settings()
    st.session_state["cfg"][key] = value
    _clears = st.session_state.setdefault("_explicit_cleared_cfg_keys", set())
    if not isinstance(_clears, set):
        _clears = set(_clears) if _clears else set()
        st.session_state["_explicit_cleared_cfg_keys"] = _clears
    if value is None or (isinstance(value, (dict, list)) and len(value) == 0):
        _clears.add(key)
    else:
        _clears.discard(key)
    save_settings()
    widget_key = f"w_{key}"
    for wk in list(st.session_state.keys()):
        if wk == widget_key or wk.endswith(f"_{widget_key}") or f"w_{key}_v" in wk:
            try:
                if isinstance(st.session_state[wk], float):
                    st.session_state[wk] = float(value)
                elif isinstance(st.session_state[wk], int):
                    st.session_state[wk] = int(round(float(value)))
                else:
                    st.session_state[wk] = value
            except Exception:
                pass


get_setting = cfg_val
set_setting = cfg_set
set_cfg_val = cfg_set


# ── Widget helpers ──────────────────────────────────────────────────────────

def _make_on_change(cfg_key: str, widget_key: str, force_int: bool = False):
    """Return a callback that syncs widget session_state → cfg → disk."""
    def _cb():
        val = st.session_state.get(widget_key)
        if val is not None:
            if "cfg" not in st.session_state:
                load_settings()
            if force_int:
                try:
                    val = int(round(float(val)))
                except (ValueError, TypeError):
                    pass
            st.session_state["cfg"][cfg_key] = val
            save_settings()
    return _cb


def number_input(label: str, cfg_key: str, **kwargs):
    """
    Drop-in replacement for st.number_input that persists the value.
    'value' is overridden by cfg if a saved value exists.
    Supports explicit 'key' in kwargs for versioned/reactive widget keys.
    """
    widget_key = kwargs.pop("key", f"w_{cfg_key}")
    saved = cfg_val(cfg_key)
    if saved is not None:
        kwargs["value"] = saved

    bounds_keys = ("min_value", "max_value", "step")
    all_numeric = ("value", "min_value", "max_value", "step")

    is_explicit_float = any(
        isinstance(kwargs.get(k), float)
        for k in bounds_keys
        if kwargs.get(k) is not None
    )
    is_explicit_int = any(
        isinstance(kwargs.get(k), int)
        for k in bounds_keys
        if kwargs.get(k) is not None
    )

    if is_explicit_float:
        for k in all_numeric:
            if k in kwargs and kwargs[k] is not None:
                try:
                    kwargs[k] = float(kwargs[k])
                except (ValueError, TypeError):
                    pass
    elif is_explicit_int:
        for k in all_numeric:
            if k in kwargs and kwargs[k] is not None:
                try:
                    kwargs[k] = int(round(float(kwargs[k])))
                except (ValueError, TypeError):
                    pass
    elif isinstance(kwargs.get("value"), float):
        for k in all_numeric:
            if k in kwargs and kwargs[k] is not None:
                try:
                    kwargs[k] = float(kwargs[k])
                except (ValueError, TypeError):
                    pass

    _force_int = is_explicit_int and not is_explicit_float

    val = st.number_input(
        label,
        key=widget_key,
        on_change=_make_on_change(cfg_key, widget_key, force_int=_force_int),
        **kwargs,
    )
    if val is not None:
        val_clean = int(round(float(val))) if _force_int else val
        if "cfg" in st.session_state and st.session_state["cfg"].get(cfg_key) != val_clean:
            st.session_state["cfg"][cfg_key] = val_clean
            save_settings()
    return val


def integer_input(label: str, cfg_key: str, **kwargs):
    """
    Convenience wrapper around number_input strictly for pure-integer fields.
    Supports explicit 'key' in kwargs for versioned/reactive widget keys.
    """
    kwargs.setdefault("step", 1)
    for k in ("min_value", "max_value", "step", "value"):
        if k in kwargs and kwargs[k] is not None:
            try:
                kwargs[k] = int(round(float(kwargs[k])))
            except (ValueError, TypeError):
                pass
    saved = cfg_val(cfg_key)
    if saved is not None:
        try:
            kwargs["value"] = int(round(float(saved)))
        except (ValueError, TypeError):
            pass

    widget_key = kwargs.pop("key", f"w_{cfg_key}")
    val = st.number_input(
        label,
        key=widget_key,
        on_change=_make_on_change(cfg_key, widget_key, force_int=True),
        **kwargs,
    )
    if val is not None:
        try:
            val_clean = int(round(float(val)))
        except (ValueError, TypeError):
            val_clean = val
        if "cfg" in st.session_state and st.session_state["cfg"].get(cfg_key) != val_clean:
            st.session_state["cfg"][cfg_key] = val_clean
            save_settings()
    return val


def selectbox(label: str, cfg_key=None, options=None, **kwargs):
    """
    Drop-in replacement for st.selectbox that persists the index.
    Robustly handles (label, cfg_key, options) or (label, options, cfg_key).
    """
    if options is None and "options" in kwargs:
        options = kwargs.pop("options")
    if cfg_key is None and "cfg_key" in kwargs:
        cfg_key = kwargs.pop("cfg_key")

    if isinstance(cfg_key, (list, tuple)) and isinstance(options, str):
        cfg_key, options = options, cfg_key
    elif isinstance(cfg_key, (list, tuple)) and options is None:
        options = cfg_key
        cfg_key = f"sb_{abs(hash(label))}"

    if not isinstance(cfg_key, str):
        cfg_key = str(cfg_key)
    if options is None:
        options = []
    options = list(options)

    widget_key = f"w_{cfg_key}"
    saved_index = cfg_val(cfg_key)
    if saved_index is not None and len(options) > 0:
        try:
            saved_index = max(0, min(int(saved_index), len(options) - 1))
            kwargs["index"] = saved_index
        except (ValueError, TypeError):
            pass

    def _cb():
        chosen = st.session_state.get(widget_key)
        if chosen is not None and chosen in options:
            if "cfg" not in st.session_state:
                load_settings()
            st.session_state["cfg"][cfg_key] = options.index(chosen)
            save_settings()

    res = st.selectbox(label, options=options, key=widget_key, on_change=_cb, **kwargs)
    if res in options:
        idx = options.index(res)
        if "cfg" in st.session_state and st.session_state["cfg"].get(cfg_key) != idx:
            st.session_state["cfg"][cfg_key] = idx
            save_settings()
    return res


def radio(label: str, cfg_key=None, options=None, **kwargs):
    """
    Drop-in replacement for st.radio that persists the index.
    Robustly handles (label, cfg_key, options) or (label, options, cfg_key).
    """
    if options is None and "options" in kwargs:
        options = kwargs.pop("options")
    if cfg_key is None and "cfg_key" in kwargs:
        cfg_key = kwargs.pop("cfg_key")

    if isinstance(cfg_key, (list, tuple)) and isinstance(options, str):
        cfg_key, options = options, cfg_key
    elif isinstance(cfg_key, (list, tuple)) and options is None:
        options = cfg_key
        cfg_key = f"rad_{abs(hash(label))}"

    if not isinstance(cfg_key, str):
        cfg_key = str(cfg_key)
    if options is None:
        options = []
    options = list(options)

    widget_key = f"w_{cfg_key}"
    saved_index = cfg_val(cfg_key)
    if saved_index is not None and len(options) > 0:
        try:
            saved_index = max(0, min(int(saved_index), len(options) - 1))
            kwargs["index"] = saved_index
        except (ValueError, TypeError):
            pass

    def _cb():
        chosen = st.session_state.get(widget_key)
        if chosen is not None and chosen in options:
            if "cfg" not in st.session_state:
                load_settings()
            st.session_state["cfg"][cfg_key] = options.index(chosen)
            save_settings()

    res = st.radio(label, options=options, key=widget_key, on_change=_cb, **kwargs)
    if res in options:
        idx = options.index(res)
        if "cfg" in st.session_state and st.session_state["cfg"].get(cfg_key) != idx:
            st.session_state["cfg"][cfg_key] = idx
            save_settings()
    return res


def text_input(label: str, cfg_key: str, **kwargs):
    """Drop-in replacement for st.text_input that persists the text value."""
    widget_key = f"w_{cfg_key}"
    saved = cfg_val(cfg_key)
    if saved is not None:
        kwargs["value"] = str(saved)

    res = st.text_input(
        label,
        key=widget_key,
        on_change=_make_on_change(cfg_key, widget_key),
        **kwargs,
    )
    if res is not None and "cfg" in st.session_state and st.session_state["cfg"].get(cfg_key) != res:
        st.session_state["cfg"][cfg_key] = res
        save_settings()
    return res


def checkbox(label: str, cfg_key: str, **kwargs):
    """Drop-in replacement for st.checkbox that persists the boolean value."""
    widget_key = f"w_{cfg_key}"
    saved = cfg_val(cfg_key)
    if saved is not None:
        kwargs["value"] = bool(saved)

    res = st.checkbox(
        label,
        key=widget_key,
        on_change=_make_on_change(cfg_key, widget_key),
        **kwargs,
    )
    if res is not None and "cfg" in st.session_state and st.session_state["cfg"].get(cfg_key) != res:
        st.session_state["cfg"][cfg_key] = res
        save_settings()
    return res


def toggle(label: str, cfg_key: str, default: bool = False, **kwargs):
    """Drop-in replacement for st.toggle that persists the boolean value."""
    widget_key = f"w_{cfg_key}"
    saved = cfg_val(cfg_key)
    if saved is not None:
        kwargs["value"] = bool(saved)
    elif "value" not in kwargs:
        kwargs["value"] = bool(default)

    res = st.toggle(
        label,
        key=widget_key,
        on_change=_make_on_change(cfg_key, widget_key),
        **kwargs,
    )
    if res is not None and "cfg" in st.session_state and st.session_state["cfg"].get(cfg_key) != res:
        st.session_state["cfg"][cfg_key] = res
        save_settings()
    return res


# ═══════════════════════════════════════════════════════════════════════════════
#  MODULE SOFT-DELETE / RESTORE SYSTEM
# ═══════════════════════════════════════════════════════════════════════════════

# Key prefixes/patterns that belong to each module.
# Used to snapshot a module's data before soft-deleting it.
MODULE_DATA_KEY_PREFIXES = {
    0: [  # Module 1 — Integrated Structural Design (Flat Slabs)
        "fs_n_lx", "fs_n_ly",
        "fs_lx_", "fs_ly_",
        "fs_cant_left", "fs_cant_right", "fs_cant_bottom", "fs_cant_top",
        "fs_removed_cols", "fs_void_panels",
        "fs_zero_col_mode", "fs_placed_cols", "fs_col_props",
        "fs_col_transforms", "fs_edge_columns", "fs_new_col_",
        "fs_col_pu_int", "fs_col_pu_edge", "fs_col_pu_corner",
        "fs_col_tot_pu_int", "fs_col_tot_pu_edge", "fs_col_tot_pu_corner",
        "fs_building_columns", "fs_col_b", "fs_col_c", "fs_Lx_spans", "fs_Ly_spans",
        "slab_bc", "slab_tc", "slab_SDL", "slab_wall_load", "slab_LL",
        "slab_gamma_c", "slab_Fcu", "slab_Fy", "slab_cover",
        "slab_ts_initial", "slab_n_floors",
        "slab_bottom_mesh_dia_idx", "slab_n_btm_mesh",
        "slab_top_mesh_dia_idx", "slab_n_top_mesh",
        "slab_col_extra_dia_idx", "slab_strip_top_extra_dia_idx",
        "slab_strip_bottom_extra_dia_idx", "slab_Phi_index",
        "mod1_boq_saved", "Structural_Payload_mod1",
    ],
    1: [  # Module 2 — Rectangular Columns
        "col_Pu_input", "col_Safety_Factor", "col_b", "col_H_clear",
        "col_K_index", "col_Fcu", "col_Fy", "col_Fyk",
        "col_mu_target", "col_Phi_index", "col_Phi_st_index",
    ],
    2: [  # Module 3 — Isolated Footings
        "ftg_bc", "ftg_tc", "ftg_Pu", "ftg_Wf_est", "ftg_q_all",
        "ftg_Df", "ftg_gamma_soil", "ftg_Fcu", "ftg_Fy", "ftg_cover",
        "ftg_Phi_index", "ftg_L_override", "ftg_B_override", "ftg_trc_override",
    ],
    3: [  # Module 4 — Two-columns combined footings
        "tcf_P1", "tcf_P2", "tcf_c1", "tcf_b1", "tcf_c2", "tcf_b2",
        "tcf_S", "tcf_q_net", "tcf_Fcu", "tcf_Fy", "tcf_cover", "tcf_Phi_index",
        "tcf_L1_ov", "tcf_B1_ov", "tcf_t1_ov",
        "tcf_L2_ov", "tcf_B2_ov", "tcf_t2_ov",
        "tcf_Lc_ov", "tcf_Bc_ov", "tcf_tc_ov",
    ],
    4: [  # Module 5 — Strap Footings
        "module_9_strap_footing", "m9_", "m5_",
    ],
    5: [  # Module 6 — Corner Footing with Diagonal Strap
        "module_10_diagonal_strap", "m10_", "m6_",
    ],
    6: [  # Module 7 — Ground Beam Design & Detailing
        "module_11_ground_beam", "m11_", "m7_", "gb_",
    ],
    7: [  # Module 8 — Raft Foundations (اللبشة المسلحة)
        "module_8_raft", "raft_", "m8_",
    ],
    8: [  # Module 9 — Ground Slabs
        "gs_lx", "gs_ly", "gs_ts", "gs_cover", "gs_fcu", "gs_fy",
        "gs_ks", "gs_q_all", "gs_h_base", "gs_w_ll", "gs_p_wheel",
        "gs_wheel_b", "gs_wheel_l", "gs_p_post", "gs_post_bp", "gs_post_tp",
        "gs_rebar_mesh_type", "gs_phi_mesh", "gs_mesh_spacing",
        "gs_joint_spacing_x", "gs_joint_spacing_y",
        "gs_dowel_phi", "gs_dowel_len", "gs_dowel_spacing",
    ],
    9: [  # Module 10 — Circular Tank Foundations (قواعد الخزانات الدائرية)
        "module_10_tank", "tank_", "m10_tank_",
    ],
    10: [  # Module 11 — Standalone - Flat Slabs
        "m13_", "m11_", "fs_", "slab_", "Structural_Payload_mod11",
    ],
    11: [  # Module 12 — Steel Rebar Dimensions & Weights (no persistent keys)
    ],
    12: [  # Module 13 — Concrete Quantity Survey
        "cs_n_types", "cs_col_h", "cs_t_slab", "cs_fcu",
        "cs_fs_n_slabs", "cs_fs_ts", "cs_fs_fcu",
        "cs_fs_phi_btm", "cs_fs_nb_btm", "cs_fs_phi_top", "cs_fs_nb_top",
        "cs_fs_phi_btm_x", "cs_fs_phi_btm_y", "cs_fs_nb_btm_x", "cs_fs_nb_btm_y",
        "cs_fs_phi_top_x", "cs_fs_phi_top_y", "cs_fs_nb_top_x", "cs_fs_nb_top_y",
        "cs_fs_phi_top_add", "cs_fs_add_top_lx", "cs_fs_add_top_ly",
        "cs_fs_n_top_add_x", "cs_fs_n_top_add_y",
        "cs_fs_phi_btm_add", "cs_fs_add_btm_lx", "cs_fs_add_btm_ly",
        "cs_fs_n_btm_add_x", "cs_fs_n_btm_add_y",
        "cs_price_steel", "cs_price_cement", "cs_price_gravel",
        "cs_price_sand", "cs_price_labor",
        "cs_project_name", "cs_owner_name",
        # Dynamic per-column-type, per-slab, and elements takeoff keys
        "cs_", "surv_", "custom_takeoff_rows",
    ],
    14: [  # Module 15 — Masonry & Plastering Works (اعمال المباني والمحارة)
        "module_15_masonry_plaster", "m15_", "_m15_", "module_15_data", "mod15_boq_saved",
        "mod15_project_rates", "mod15_selected_fm_codes", "mod15_fm_quantities",
        "mod15_deleted_boq_codes", "mod15_saved_row_cache",
    ],
    15: [  # Module 16 — Integrated Survey and Cost Estimated Table
        "module_16_integrated_boq", "m16_", "_m16_",
    ],
}

# Dependency map: which modules DEPEND ON a given module.
# Engineering Load-Path & Functional Dependency Map
# Key = module index; Value = list of (required_idx, relationship_description)
#
# Rules:
# 1. Module 1 (Integrated Structural Design - idx 0) calls and requires:
#    - Module 2: Rectangular Columns (idx 1)
#    - Module 3: Isolated Footings (idx 2)
#    - Module 4: Two-columns combined footings (idx 3)
#    - Module 5: Strap Footings (idx 4)
#    - Module 6: Diagonal Strap Footings (idx 5)
#    - Module 7: Ground Beam Design & Detailing (idx 6)
# 2. Modules 2, 3, 4, 5, 6, 7 do NOT depend on Module 1 (they run independent calculations).
# 3. Modules 8, 9, 10, 11, 12, 13, 14 are 100% standalone with 0 dependencies.
FUNCTIONAL_DEPENDENCIES: dict[int, list] = {
    0: [  # Module 1 — Integrated Structural Design -> Requires Modules 2, 3, 4, 5, 6, 7
        (1, "مرتبط بالأعمدة المستطيلة (Module 2): يغذي الأعمدة بالأحمال وتعتمد قطاعاتها وحسابات القص الثاقب عليها"),
        (2, "مرتبط بالقواعد المنفصلة (Module 3): يستدعي معادلات تصميم القواعد المنفصلة للأعمدة"),
        (3, "مرتبط بالقواعد المشتركة لعمودين (Module 4): يستدعي معادلات تصميم القواعد المشتركة عند تقارب الأعمدة"),
        (4, "مرتبط بقواعد الشدادات (Module 5): يستدعي معادلات تصميم قواعد الجار والشدادات"),
        (5, "مرتبط بقواعد الشداد المائل (Module 6): يستدعي معادلات تصميم قواعد الجار الركنية ذات الشداد المائل"),
        (6, "مرتبط بالميدات والسملات (Module 7): يستدعي معادلات وتفاصيل الميدات والكمرات الأرضية لشبكة أساسات المبنى"),
    ],
    1: [],  # Module 2 — Columns: Independent manual load input (Pu)
    2: [],  # Module 3 — Isolated Footings: Independent
    3: [],  # Module 4 — Two-columns combined footings: Independent
    4: [],  # Module 5 — Strap Footings: Independent
    5: [],  # Module 6 — Diagonal Strap Footings: Independent
    6: [],  # Module 7 — Ground Beam: Independent manual single-beam calculator
    7: [],  # Module 8 — Raft Foundations: 100% Standalone
    8: [],  # Module 9 — Ground Slabs: 100% Standalone
    9: [],  # Module 10 — Circular Tank Foundations: 100% Standalone
    10: [], # Module 11 — Standalone - Flat Slabs: 100% Standalone
    11: [], # Module 12 — Steel Rebar: 100% Standalone
    12: [], # Module 13 — Concrete Quantity Survey: 100% Standalone
    14: [], # Module 15 — Masonry & Plastering Works: 100% Standalone
    15: [], # Module 16 — Integrated Survey and Cost Estimated Table: 100% Standalone
}

MODULE_1_REQUIRED_SUBMODULES: set[int] = {1, 2, 3, 4, 5, 6}
LINKED_MODULE_INDICES: set[int] = {0, 1, 2, 3, 4, 5, 6}
UNLINKED_MODULE_INDICES: set[int] = {7, 8, 9, 10, 11, 12, 14, 15}


def validate_new_project_module_selection(selected_indices: list) -> tuple[bool, list[dict]]:
    """
    Validates a list of selected module indices for a NEW project.
    Enforces functional engineering dependencies:
      - If Module 1 (idx 0) is selected, its required sub-modules (Modules 2, 3, 4, 5, 6, 7) must also be selected.
      - If Module 1 is not selected, any other modules (2..14) can be selected in any combination.
      - Standalone modules (Modules 8..14) have 0 dependencies and can be selected alone.
    Returns:
      (is_valid: bool, violations: list[dict])
    """
    if not selected_indices:
        return False, [{"message": "يرجى اختيار موديول واحد على الأقل للمشروع الجديد."}]

    all_module_indices = {m["idx"] for m in ALL_MODULES}
    selected_set = set(int(i) for i in selected_indices if int(i) in all_module_indices)
    if not selected_set:
        return False, [{"message": "يرجى اختيار موديول واحد على الأقل للمشروع الجديد."}]

    violations = []
    seen_pairs = set()

    for midx in selected_set:
        forward_deps = FUNCTIONAL_DEPENDENCIES.get(midx, [])
        for dep_idx, relationship in forward_deps:
            if dep_idx not in selected_set:
                pair_key = (midx, dep_idx)
                if pair_key not in seen_pairs:
                    seen_pairs.add(pair_key)
                    m_a = next((m for m in ALL_MODULES if m["idx"] == midx), None)
                    m_b = next((m for m in ALL_MODULES if m["idx"] == dep_idx), None)
                    name_a = m_a["name"] if m_a else f"Module {midx}"
                    name_b = m_b["name"] if m_b else f"Module {dep_idx}"
                    violations.append({
                        "module_a_idx": midx,
                        "module_a_name": name_a,
                        "module_b_idx": dep_idx,
                        "module_b_name": name_b,
                        "relationship": relationship,
                        "message": f"الموديول «{name_a}» يتطلب وجود «{name_b}» في المشروع الجديد لاستدعاء معادلاته الإنشائية.",
                    })

    is_valid = len(violations) == 0
    return is_valid, violations


def get_module_data_keys(project_data: dict, module_idx: int) -> dict:
    """
    Extract all data keys belonging to a specific module from a project's data dict.
    Returns a dict {key: value} snapshot of that module's data.
    Uses prefix matching to capture dynamic keys (e.g. cs_name_0, fs_lx_0..9).
    """
    if module_idx not in MODULE_DATA_KEY_PREFIXES:
        return {}

    prefixes = MODULE_DATA_KEY_PREFIXES[module_idx]
    snapshot = {}

    for key, value in project_data.items():
        # Skip system keys that must never be snapshotted
        if key in ("enabled_modules", "deleted_modules_trash",
                   "apartment_name", "cs_project_name", "selected_module_idx"):
            continue
        for prefix in prefixes:
            if key == prefix or (prefix.endswith("_") and key.startswith(prefix)):
                snapshot[key] = value
                break

    return snapshot


def check_module_dependencies(project_name: str, module_idx: int) -> list:
    """
    Check which active (non-deleted) modules DEPEND ON module_idx within a project.
    Determines if deleting module_idx alone would break any remaining active module.

    Rules:
      1. Module 1 (idx 0) has NO dependents -> can be deleted alone (returns []).
      2. Modules 2, 3, 4, 5, 6 (idx 1..5) are required by Module 1:
         If Module 1 is currently active in project_name, returns Module 1 as a dependent.
         If Module 1 is already deleted / not present, returns [].
      3. Modules 7..14 (idx 6..13) are standalone and have NO dependents -> returns [].
    """
    trash = get_deleted_modules_trash(project_name)
    deleted_indices = [int(k) for k in trash.keys()] if isinstance(trash, dict) else []

    # Available (non-deleted) modules in the project
    available_indices = [m["idx"] for m in ALL_MODULES if m["idx"] not in deleted_indices]

    if module_idx not in available_indices or module_idx in deleted_indices:
        return []

    dependent_modules = []

    # Check which active modules DEPEND ON module_idx
    for other_idx in available_indices:
        if other_idx != module_idx:
            for req_idx, rel in FUNCTIONAL_DEPENDENCIES.get(other_idx, []):
                if req_idx == module_idx:
                    dep_info = next((m for m in ALL_MODULES if m["idx"] == other_idx), None)
                    dep_name = dep_info["name"] if dep_info else f"Module {other_idx}"
                    dependent_modules.append({
                        "idx": other_idx,
                        "name": dep_name,
                        "relationship": rel,
                    })

    return dependent_modules


def get_deleted_modules_trash(project_name: str) -> dict:
    """
    Return the deleted_modules_trash dict for a project.
    Structure: {str(module_idx): {"deleted_at": str, "module_idx": int,
                                   "module_name": str, "snapshot": dict}}
    Returns empty dict if no modules have been deleted.
    """
    profiles = get_all_projects()
    pinfo = profiles.get(project_name, {})
    data = pinfo.get("data", {}) if pinfo else {}
    trash = data.get("deleted_modules_trash", {})
    return trash if isinstance(trash, dict) else {}


def generate_alarm_wav_bytes() -> bytes:
    """
    Generates the unified standardized sharp whistle WAV buffer in memory:
    Carrier: 2550 Hz with 36 Hz Trill vibrato modulation.
    """
    sample_rate = 22050
    duration = 0.38
    n_samples = int(sample_rate * duration)
    buf = io.BytesIO()
    with wave.open(buf, 'wb') as wav_file:
        wav_file.setnchannels(1)
        wav_file.setsampwidth(2)
        wav_file.setframerate(sample_rate)
        samples = bytearray()
        for i in range(n_samples):
            t = i / sample_rate
            # 2550 Hz carrier with 36 Hz trill modulation (amplitude 190 Hz)
            f = 2550.0 + 190.0 * math.sin(2.0 * math.pi * 36.0 * t)
            # Smooth envelope to avoid clicks
            env = math.sin(math.pi * (i / n_samples))
            val = int(32000.0 * env * math.sin(2.0 * math.pi * f * t))
            val = max(-32768, min(32767, val))
            samples.extend(val.to_bytes(2, byteorder='little', signed=True))
        wav_file.writeframes(samples)
    return buf.getvalue()


ALARM_WAV_BYTES: bytes = generate_alarm_wav_bytes()
ALARM_WAV_B64: str = base64.b64encode(ALARM_WAV_BYTES).decode('ascii')


_LAST_WHISTLE_TIMESTAMP: float = 0.0


def play_warning_sound(force: bool = False) -> None:
    """
    Centralized Warning Sound mechanism for ALL warning messages across the application:
    Emits exactly ONE single sharp whistle (2600 Hz pure piercing tone, 0.28s).
    Strictly locked by 2-second debounces across Python session_state, module globals,
    browser window.top, and browser sessionStorage to guarantee only ONE sound per warning event.
    """
    global _LAST_WHISTLE_TIMESTAMP
    now = time.time()
    last_sess = 0.0
    try:
        if hasattr(st, "session_state"):
            last_sess = float(st.session_state.get("_last_whistle_time", 0.0))
    except Exception:
        pass
    last = max(_LAST_WHISTLE_TIMESTAMP, getattr(st, "_last_whistle_time", 0.0), last_sess)
    if not force and (now - last < 2.0):
        return
    _LAST_WHISTLE_TIMESTAMP = now
    st._last_whistle_time = now
    try:
        if hasattr(st, "session_state"):
            st.session_state["_last_whistle_time"] = now
    except Exception:
        pass

    try:
        from modules.iframe_helper import render_html_iframe
        force_js = "true" if force else "false"
        js_code = f"""
        <html>
        <head><meta charset="utf-8"></head>
        <body style="margin:0;padding:0;overflow:hidden;background:transparent;">
        <script>
        (function() {{
            try {{
                var now = Date.now();
                var force = {force_js};
                if (!force) {{
                    // 1. Guard against duplicate play in parent window / React re-mounts
                    try {{
                        if (window.top && window.top !== window) {{
                            var topLast = window.top.__last_warning_whistle || 0;
                            if (now - topLast < 2000) return;
                            window.top.__last_warning_whistle = now;
                        }}
                    }} catch(e) {{}}

                    // 2. Guard against duplicate play across iframe contexts via sessionStorage
                    try {{
                        var sessLast = parseInt(sessionStorage.getItem('__last_whistle_ts') || '0');
                        if (now - sessLast < 2000) return;
                        sessionStorage.setItem('__last_whistle_ts', now.toString());
                    }} catch(e) {{}}
                }} else {{
                    try {{ if (window.top) window.top.__last_warning_whistle = now; }} catch(e) {{}}
                    try {{ sessionStorage.setItem('__last_whistle_ts', now.toString()); }} catch(e) {{}}
                }}

                // 3. Synthesize exactly ONE single sharp whistle
                var AudioCtx = window.AudioContext || window.webkitAudioContext;
                if (!AudioCtx) return;
                var ctx = new AudioCtx();
                if (ctx.state === 'suspended') {{ ctx.resume(); }}

                var t = ctx.currentTime;
                var dur = 0.28;
                var osc = ctx.createOscillator();
                var gain = ctx.createGain();

                // 2600 Hz pure sharp carrier
                osc.type = 'sine';
                osc.frequency.setValueAtTime(2600.0, t);

                // Clean sharp attack and smooth exponential decay (single whistle)
                gain.gain.setValueAtTime(0.0001, t);
                gain.gain.linearRampToValueAtTime(0.35, t + 0.015);
                gain.gain.exponentialRampToValueAtTime(0.0001, t + dur);

                osc.connect(gain);
                gain.connect(ctx.destination);

                osc.start(t);
                osc.stop(t + dur);
            }} catch(e) {{}}
        }})();
        </script>
        </body>
        </html>
        """
        render_html_iframe(js_code, height=1, width=1)
    except Exception:
        pass


def play_strong_whistle_siren() -> None:
    """
    Emits a high-priority, loud, two-burst emergency warning whistle / siren.
    Combines:
    1. Browser Web Audio API dual-carrier whistle (2450 Hz + 2720 Hz beating with 26 Hz pea flutter)
       with compression & high gain (0.95) for maximum piercing volume.
    2. Host OS beep on Windows (winsound 2200Hz -> 2700Hz) in a background thread as parallel guarantee.
    """
    import threading
    def _host_beep():
        try:
            import winsound
            winsound.Beep(2200, 160)
            time.sleep(0.06)
            winsound.Beep(2700, 380)
        except Exception:
            pass
    threading.Thread(target=_host_beep, daemon=True).start()

    try:
        from modules.iframe_helper import render_html_iframe
        js_code = """
        <html>
        <head><meta charset="utf-8"></head>
        <body style="margin:0;padding:0;overflow:hidden;background:transparent;">
        <script>
        (function() {
            try {
                var AudioCtx = window.AudioContext || window.webkitAudioContext;
                if (!AudioCtx) return;
                var ctx = new AudioCtx();
                if (ctx.state === 'suspended') {
                    ctx.resume();
                }

                var t0 = ctx.currentTime + 0.02;

                var compressor = ctx.createDynamicsCompressor();
                compressor.threshold.setValueAtTime(-12, t0);
                compressor.knee.setValueAtTime(4, t0);
                compressor.ratio.setValueAtTime(12, t0);
                compressor.attack.setValueAtTime(0.002, t0);
                compressor.release.setValueAtTime(0.15, t0);
                compressor.connect(ctx.destination);

                var masterGain = ctx.createGain();
                masterGain.gain.setValueAtTime(0.95, t0);
                masterGain.connect(compressor);

                function playWhistleBlast(startTime, duration, peakGain) {
                    var osc1 = ctx.createOscillator();
                    var osc2 = ctx.createOscillator();
                    var blastGain = ctx.createGain();

                    osc1.type = 'triangle';
                    osc1.frequency.setValueAtTime(2450, startTime);
                    osc1.frequency.linearRampToValueAtTime(2600, startTime + duration);

                    osc2.type = 'sine';
                    osc2.frequency.setValueAtTime(2720, startTime);
                    osc2.frequency.linearRampToValueAtTime(2880, startTime + duration);

                    var lfo = ctx.createOscillator();
                    var lfoGain = ctx.createGain();
                    lfo.type = 'sine';
                    lfo.frequency.setValueAtTime(26, startTime);
                    lfoGain.gain.setValueAtTime(85, startTime);
                    lfo.connect(osc1.frequency);
                    lfo.connect(osc2.frequency);

                    blastGain.gain.setValueAtTime(0.0001, startTime);
                    blastGain.gain.linearRampToValueAtTime(peakGain, startTime + 0.02);
                    blastGain.gain.setValueAtTime(peakGain, startTime + duration - 0.04);
                    blastGain.gain.exponentialRampToValueAtTime(0.0001, startTime + duration);

                    osc1.connect(blastGain);
                    osc2.connect(blastGain);
                    blastGain.connect(masterGain);

                    lfo.start(startTime);
                    osc1.start(startTime);
                    osc2.start(startTime);

                    lfo.stop(startTime + duration);
                    osc1.stop(startTime + duration);
                    osc2.stop(startTime + duration);
                }

                // Blast 1: 0.16s sharp warning chirp
                playWhistleBlast(t0, 0.16, 0.85);
                // Blast 2: 0.45s sustained piercing high-volume blast
                playWhistleBlast(t0 + 0.22, 0.45, 0.98);
            } catch(e) {
                console.warn("Audio whistle error:", e);
            }
        })();
        </script>
        </body>
        </html>
        """
        render_html_iframe(js_code, height=1, width=1)
    except Exception:
        pass


play_system_delete_blocked_sound = play_warning_sound
play_sharp_whistle_alert = play_warning_sound


def play_delete_confirmation_whistle(token: str = "") -> None:
    """
    Emits the warning whistle once immediately before / when a delete confirmation dialog or card
    is displayed to the user across ANY module.

    Guarantees:
    - Sounds strictly ONCE per confirmation prompt instance (using a token stored in session_state).
    - Prevents repeating on subsequent re-renders while the user is looking at the confirmation dialog.
    - Sounds BEFORE the confirmation prompt, and NEVER after deletion.
    - Token can be any identifier (e.g., 'del_wall_(0,0,1,0)', 'del_col_1_2', 'del_proj_MyProj', etc.).
    """
    try:
        if not hasattr(st, "session_state"):
            play_warning_sound(force=True)
            return
        last_token = st.session_state.get("_last_del_confirm_whistle_token")
        if token and last_token == token:
            # Already whistled for this confirmation instance
            return
        if token:
            st.session_state["_last_del_confirm_whistle_token"] = token
        play_warning_sound(force=True)
    except Exception:
        play_warning_sound()


def _install_unified_warning_hook() -> None:
    """
    Installs a global automatic hook on st.warning and st.error so that any warning or error
    displayed across ANY module automatically plays the single sharp whistle sound.
    Includes a 2.0s debounce to guarantee strictly one sound per user interaction.
    Excludes post-deletion status / trash notifications so no whistle sounds after deletion.
    """
    if getattr(st, "_unified_whistle_hooked", False):
        return
    _orig_st_warning = st.warning
    _orig_st_error = st.error

    def _trigger_debounced_whistle():
        now = time.time()
        last_sess = 0.0
        try:
            if hasattr(st, "session_state"):
                last_sess = float(st.session_state.get("_last_whistle_time", 0.0))
        except Exception:
            pass
        last = max(_LAST_WHISTLE_TIMESTAMP, getattr(st, "_last_whistle_time", 0.0), last_sess)
        if now - last >= 2.0:
            play_warning_sound()

    def _is_post_deletion_msg(body) -> bool:
        try:
            s = str(body)
            # Never whistle for messages indicating something is already deleted or in trash
            if any(k in s for k in ["محذوف حالياً", "محذوف —", "محذوف -", "تم الحذف بنجاح", "تم حذف", "تمت عملية الحذف", "سجل المحذوفات"]):
                return True
        except Exception:
            pass
        return False

    def _hooked_st_warning(body, *args, **kwargs):
        if not _is_post_deletion_msg(body):
            _trigger_debounced_whistle()
        return _orig_st_warning(body, *args, **kwargs)

    def _hooked_st_error(body, *args, **kwargs):
        if not _is_post_deletion_msg(body):
            _trigger_debounced_whistle()
        return _orig_st_error(body, *args, **kwargs)

    st.warning = _hooked_st_warning
    st.error = _hooked_st_error
    st._unified_whistle_hooked = True


_install_unified_warning_hook()


def soft_delete_module(project_name: str, module_idx: int) -> bool:
    """
    Soft-delete a module from a project:
      0. BACKEND SECURITY: Enforce zero-dependency rule (strictly blocks delete if dependencies exist).
      1. Snapshot all module-specific data keys into deleted_modules_trash.
      2. Remove the module index from enabled_modules.
      3. Switch selected_module_idx to a remaining active module if needed.
      4. Atomically persist to profiles.json.

    Returns True on success, False on failure / blocked.
    """
    # ── 0. Strict Backend Enforcement: Block Deletion if Dependencies Exist ──
    deps = check_module_dependencies(project_name, module_idx)
    if deps:
        # Emit centralized warning sound & reject deletion
        play_warning_sound()
        return False

    pdata = load_profiles_data()
    profiles = pdata.get("profiles", {})
    if project_name not in profiles:
        return False

    pinfo = profiles[project_name]
    project_data = pinfo.get("data", {})


    # ── 1. Build snapshot ────────────────────────────────────────────────────
    snapshot = get_module_data_keys(project_data, module_idx)

    # ── 2. Record in trash ───────────────────────────────────────────────────
    trash = project_data.get("deleted_modules_trash", {})
    if not isinstance(trash, dict):
        trash = {}

    mod_info = next((m for m in ALL_MODULES if m["idx"] == module_idx), None)
    mod_name = mod_info["name"] if mod_info else f"Module {module_idx}"

    trash[str(module_idx)] = {
        "deleted_at": _get_now_str(),
        "module_idx": module_idx,
        "module_name": mod_name,
        "snapshot": snapshot,
    }
    project_data["deleted_modules_trash"] = trash

    # ── 3. Remove from enabled_modules ───────────────────────────────────────
    curr_enabled = project_data.get("enabled_modules", [m["idx"] for m in ALL_MODULES])
    if not isinstance(curr_enabled, list):
        curr_enabled = [m["idx"] for m in ALL_MODULES]

    deleted_str_keys = set(trash.keys())
    new_enabled = [i for i in curr_enabled if i != module_idx and str(i) not in deleted_str_keys]
    if not new_enabled:
        remaining = [m["idx"] for m in ALL_MODULES if str(m["idx"]) not in deleted_str_keys]
        new_enabled = [remaining[0]] if remaining else []
    project_data["enabled_modules"] = new_enabled

    # ── 4. Redirect selected_module_idx if the deleted one was active ────────
    if int(project_data.get("selected_module_idx", 0)) == module_idx:
        project_data["selected_module_idx"] = new_enabled[0] if new_enabled else 0

    pinfo["data"] = project_data
    pinfo["updated_at"] = _get_now_str()
    profiles[project_name] = pinfo
    pdata["profiles"] = profiles

    ok = save_profiles_data(pdata)

    # If deleting from the active project, immediately sync session state
    if ok and project_name == get_active_project_name():
        cfg = st.session_state.get("cfg", {})
        cfg["enabled_modules"] = new_enabled
        cfg["deleted_modules_trash"] = trash
        if int(st.session_state.get("selected_module_idx", 0)) == module_idx:
            fallback_idx = new_enabled[0] if new_enabled else 0
            st.session_state["selected_module_idx"] = fallback_idx
            cfg["selected_module_idx"] = fallback_idx
        st.session_state["cfg"] = cfg
        _clear_widget_cache()

    return ok


def validate_batch_module_deletion(project_name: str, module_indices_to_delete: list[int]) -> tuple[bool, list[str], list[str]]:
    """
    Validates whether a batch of module indices can be safely deleted together from project_name.

    Enforces the 3 structural engineering dependency rules:
      1. Module 1 (idx 0 - Integrated Structural Design) CAN be deleted alone without deleting
         Modules 2, 3, 4, 5, 6, or 7 (its sub-modules continue operating as standalone modules).
      2. Modules 2, 3, 4, 5, 6, 7 (idx 1..6) CANNOT be deleted alone while Module 1 remains active
         in the project, because Module 1 calls their design equations and routines.
         They can only be deleted if Module 1 is ALSO included in the deletion batch (or was already deleted).
      3. Standalone Modules 8..14 (idx 7..13) have 0 dependencies and can be deleted freely at any time.
      4. At least one module must remain in the project (cannot delete 100% of modules).

    Returns:
      (is_valid: bool, violations: list[str], linked_pairs: list[str])
    """
    trash = get_deleted_modules_trash(project_name)
    deleted_indices = [int(k) for k in trash.keys()] if isinstance(trash, dict) else []
    active_indices = [m["idx"] for m in ALL_MODULES if m["idx"] not in deleted_indices]

    to_del_set = set(int(i) for i in module_indices_to_delete if int(i) in active_indices)
    if not to_del_set:
        return False, ["يرجى اختيار موديول واحد على الأقل للحذف."], []

    remaining_set = set(active_indices) - to_del_set
    if len(remaining_set) == 0:
        return False, ["لا يمكن حذف جميع موديولات المشروع بالكامل. يجب الإبقاء على موديول واحد نشط على الأقل في المشروع."], []

    violations = []
    linked_pairs = []

    # Check rule: Does any module remaining active depend on a module being deleted?
    for midx in sorted(remaining_set):
        deps = FUNCTIONAL_DEPENDENCIES.get(midx, [])
        for req_idx, rel_desc in deps:
            if req_idx in to_del_set:
                m_remaining = next((m for m in ALL_MODULES if m["idx"] == midx), None)
                m_deleted = next((m for m in ALL_MODULES if m["idx"] == req_idx), None)
                name_remaining = m_remaining["name"] if m_remaining else f"Module {midx + 1}"
                name_deleted = m_deleted["name"] if m_deleted else f"Module {req_idx + 1}"
                violations.append(
                    f"لا يمكن حذف «{name_deleted}» بمفرده دون حذف «{name_remaining}» معه؛ "
                    f"لأن «{name_remaining}» سيبقى نشطاً في المشروع ويعتمد عليه ويستدعي معادلاته الإنشائية وحساباته. "
                    f"الحل: يمكنك إما تحديد «{name_remaining}» لحذفهما معاً في نفس الدفعة، أو إلغاء تحديد «{name_deleted}» من الحذف."
                )

    # Informative tags for valid deletion confirmation dialog
    if len(violations) == 0:
        deleted_submods = to_del_set & MODULE_1_REQUIRED_SUBMODULES
        if 0 in to_del_set and deleted_submods:
            sub_names = [next((m["short"] for m in ALL_MODULES if m["idx"] == idx), f"Module {idx+1}") for idx in sorted(deleted_submods)]
            linked_pairs.append(f"حذف مشترك متوافق: سيتم حذف Module 1 مع الموديولات التابعة المحددة ({', '.join(sub_names)}) بنجاح دون تعارض.")
        elif 0 in to_del_set and not deleted_submods:
            linked_pairs.append("حذف Module 1 منفرداً: سيتم حذف Module 1 بنجاح، وستظل موديولات الأعمدة والقواعد والميدات (Modules 2, 3, 4, 5, 6, 7) نشطة وتعمل بصورة مستقلة تماماً.")

    is_valid = len(violations) == 0
    return is_valid, violations, linked_pairs


def soft_delete_modules_batch(project_name: str, module_indices: list[int]) -> tuple[bool, str]:
    """
    Soft-delete multiple modules together in a single atomic transaction:
      1. Validates batch dependencies via validate_batch_module_deletion.
      2. Snapshots each module into deleted_modules_trash.
      3. Updates enabled_modules.
      4. Adjusts selected_module_idx if needed.
      5. Atomically saves to profiles.json and syncs session_state.
    Returns (success: bool, message: str).
    """
    is_valid, violations, _ = validate_batch_module_deletion(project_name, module_indices)
    if not is_valid:
        play_warning_sound()
        return False, " | ".join(violations)

    pdata = load_profiles_data()
    profiles = pdata.get("profiles", {})
    if project_name not in profiles:
        return False, "المشروع غير موجود."

    pinfo = profiles[project_name]
    project_data = pinfo.get("data", {})
    trash = project_data.get("deleted_modules_trash", {})
    if not isinstance(trash, dict):
        trash = {}

    to_del_set = set(int(i) for i in module_indices)
    now_str = _get_now_str()

    for midx in to_del_set:
        snapshot = get_module_data_keys(project_data, midx)
        mod_info = next((m for m in ALL_MODULES if m["idx"] == midx), None)
        mod_name = mod_info["name"] if mod_info else f"Module {midx}"
        trash[str(midx)] = {
            "deleted_at": now_str,
            "module_idx": midx,
            "module_name": mod_name,
            "snapshot": snapshot,
        }

    project_data["deleted_modules_trash"] = trash

    curr_enabled = project_data.get("enabled_modules", [m["idx"] for m in ALL_MODULES])
    if not isinstance(curr_enabled, list):
        curr_enabled = [m["idx"] for m in ALL_MODULES]

    deleted_str_keys = set(trash.keys())
    new_enabled = [i for i in curr_enabled if i not in to_del_set and str(i) not in deleted_str_keys]
    if not new_enabled:
        remaining = [m["idx"] for m in ALL_MODULES if str(m["idx"]) not in deleted_str_keys]
        new_enabled = [remaining[0]] if remaining else []
    project_data["enabled_modules"] = new_enabled

    # Redirect selected_module_idx if current was deleted
    if int(project_data.get("selected_module_idx", 0)) in to_del_set:
        project_data["selected_module_idx"] = new_enabled[0] if new_enabled else 0

    pinfo["data"] = project_data
    pinfo["updated_at"] = now_str
    profiles[project_name] = pinfo
    pdata["profiles"] = profiles

    ok = save_profiles_data(pdata)

    if ok and project_name == get_active_project_name():
        cfg = st.session_state.get("cfg", {})
        cfg["enabled_modules"] = new_enabled
        cfg["deleted_modules_trash"] = trash
        if int(st.session_state.get("selected_module_idx", 0)) in to_del_set:
            fallback_idx = new_enabled[0] if new_enabled else 0
            st.session_state["selected_module_idx"] = fallback_idx
            cfg["selected_module_idx"] = fallback_idx
        st.session_state["cfg"] = cfg
        _clear_widget_cache()

    if ok:
        return True, "تم حذف الموديولات المحددة وحفظ بياناتها في سلة المحذوفات بنجاح."
    return False, "فشل حفظ بيانات المشروع."


def restore_module(project_name: str, module_idx: int) -> tuple:
    """
    Restore a soft-deleted module:
      1. Find the module's snapshot in deleted_modules_trash.
      2. Re-apply snapshot data keys back into project data.
      3. Add module index back to enabled_modules.
      4. Remove module from trash.
      5. Atomically persist to profiles.json.

    Returns (success: bool, message: str).
    """
    pdata = load_profiles_data()
    profiles = pdata.get("profiles", {})
    if project_name not in profiles:
        return False, f"المشروع «{project_name}» غير موجود."

    pinfo = profiles[project_name]
    project_data = pinfo.get("data", {})
    trash = project_data.get("deleted_modules_trash", {})

    if not isinstance(trash, dict) or str(module_idx) not in trash:
        mod_info = next((m for m in ALL_MODULES if m["idx"] == module_idx), None)
        mod_name = mod_info["name"] if mod_info else f"Module {module_idx}"
        return False, f"الموديول «{mod_name}» غير موجود في قائمة المحذوفات."

    trash_entry = trash[str(module_idx)]
    snapshot = trash_entry.get("snapshot", {})

    # ── 1. Re-apply snapshot data ─────────────────────────────────────────────
    for key, value in snapshot.items():
        project_data[key] = value

    # ── 2. Remove from trash FIRST so get_project_enabled_modules sees it as restored
    del trash[str(module_idx)]
    project_data["deleted_modules_trash"] = trash

    # ── 3. Add back to enabled_modules ───────────────────────────────────────
    enabled = project_data.get("enabled_modules", [])
    if not isinstance(enabled, list):
        enabled = []
    if module_idx not in enabled:
        enabled.append(module_idx)
    enabled = sorted(list(set([int(i) for i in enabled if str(i) not in trash])))
    project_data["enabled_modules"] = enabled

    pinfo["data"] = project_data
    pinfo["updated_at"] = _get_now_str()
    profiles[project_name] = pinfo
    pdata["profiles"] = profiles

    ok = save_profiles_data(pdata)

    # Sync active project session state if needed
    if ok and project_name == get_active_project_name():
        cfg = st.session_state.get("cfg", {})
        for key, value in snapshot.items():
            cfg[key] = value
        cfg["enabled_modules"] = enabled
        cfg["deleted_modules_trash"] = trash
        st.session_state["cfg"] = cfg
        _clear_widget_cache()

    mod_info = next((m for m in ALL_MODULES if m["idx"] == module_idx), None)
    mod_name = mod_info["name"] if mod_info else f"Module {module_idx}"
    if ok:
        return True, f"تم استعادة الموديول «{mod_name}» وبياناته بنجاح."
    return False, "فشل حفظ البيانات على القرص."

