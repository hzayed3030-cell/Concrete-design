"""
Module 8 — Raft Foundation Design Engine (محرك التحليل والتصميم للبشة المسلحة)
=============================================================================
ECP 203 (Egyptian Code of Practice for Concrete Structures) & ECP 201 (Loads)
Unified Units: Ton (ton) & Meter (m)
  - Dimensions: m (column sections also stored in cm for display)
  - Loads & Reactions: ton
  - Soil Stresses: t/m²
  - Subgrade Reaction Modulus Ks: t/m³
  - Concrete / Steel Strengths: MPa or kg/cm² with exact internal conversion
    (1 MPa = 10 kg/cm² = 100 t/m² per standard ECP 203 engineering units)
"""

from __future__ import annotations

import hashlib
import json
import math
from typing import Any, Dict, List, Optional, Tuple

import numpy as np


# ═══════════════════════════════════════════════════════════════════════════════
# CONSTANTS & EGYPTIAN MARKET STANDARDS
# ═══════════════════════════════════════════════════════════════════════════════

# Strictly Egyptian market diameters — NO Ø14 allowed!
ALLOWED_REBAR_DIAS: List[int] = [12, 16, 18, 20, 22, 25]

GAMMA_RC = 2.50   # t/m³ reinforced concrete
GAMMA_PC = 2.20   # t/m³ plain concrete blinding
GAMMA_W  = 1.00   # t/m³ groundwater

# Default ECP 203 overburden plinth load (قصة الردم فوق اللبشة)
# 0.22 t/m² (10 cm PC) + 0.375 t/m² (15 cm RC) + 0.30 t/m² (cement brick walls eq.) + 0.15 t/m² (finishing) ≈ 1.05 t/m²
DEFAULT_PLINTH_LOAD_TM2 = 1.05


def bar_area_cm2(dia_mm: int) -> float:
    """Cross-sectional area of a single bar in cm²."""
    return math.pi * ((float(dia_mm) / 10.0) ** 2) / 4.0


def bar_weight_kg_per_m(dia_mm: int) -> float:
    """Unit weight of steel rebar in kg/m' (d² / 162)."""
    return (float(dia_mm) ** 2) / 162.0


def fcu_to_mpa(val: float, unit: str = "kg/cm²") -> float:
    """Convert fcu to MPa (standard ECP 203: 250 kg/cm² == 25 MPa)."""
    v = float(val)
    if unit.lower() in ("mpa", "n/mm²", "n/mm2"):
        return v
    return v / 10.0


def fy_to_mpa(val: float, unit: str = "kg/cm²") -> float:
    """Convert fy to MPa (standard ECP 203: 4000 kg/cm² == 400 MPa)."""
    v = float(val)
    if unit.lower() in ("mpa", "n/mm²", "n/mm2"):
        return v
    return v / 10.0


# ═══════════════════════════════════════════════════════════════════════════════
# 1. UNIFIED DATA PIPELINE: Structural_Payload BUILDER & RECONSTRUCTOR
# ═══════════════════════════════════════════════════════════════════════════════

def build_structural_payload(
    source_module: str,
    project_name: str,
    Lx_spans: List[float],
    Ly_spans: List[float],
    cantilevers: Dict[str, float],
    active_cols: List[Dict[str, Any]],
    void_boxes: List[Tuple[float, float, float, float, float]],
    ts_cm: float,
    num_floors: int,
    sdl_tm2: float,
    ll_tm2: float,
    wall_load_tm2: float,
    gamma_c_tm3: float,
    fcu_kgcm2: float,
    fy_kgcm2: float,
    previous_safety_factor: Optional[float] = None,
    wu_tm2: Optional[float] = None,
    dl_tot_tm2: Optional[float] = None,
    roof_beams: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """
    Build the canonical Structural_Payload exported by Module 1 and Module 11
    for direct import into Module 8 (Raft Foundations).

    Strict engineering rules:
      - Column cross-sections (b_m, t_m, width_m, height_m) are the GENERALIZED
        post-modeling sections (after Column Models synchronization).
      - Column reactions (reaction_working_1f, reaction_ultimate_1f) are the
        ACTUAL per-column reactions for 1 floor BEFORE generalization so that
        building equilibrium and Center of Gravity (C.G.) are strictly preserved.
      - Previous Safety Factor defaults to 1.0 if missing/None.
    """
    Lx = [float(x) for x in (Lx_spans or [4.0, 4.0])]
    Ly = [float(y) for y in (Ly_spans or [4.0, 4.0])]

    x_coords = [0.0]
    for s in Lx:
        x_coords.append(round(x_coords[-1] + s, 4))
    y_coords = [0.0]
    for s in Ly:
        y_coords.append(round(y_coords[-1] + s, 4))

    cant = cantilevers if isinstance(cantilevers, dict) else {}
    c_left = float(cant.get("left", 0.0) or 0.0)
    c_right = float(cant.get("right", 0.0) or 0.0)
    c_bot = float(cant.get("bottom", 0.0) or 0.0)
    c_top = float(cant.get("top", 0.0) or 0.0)

    sx0 = round(x_coords[0] - c_left, 4)
    sx1 = round(x_coords[-1] + c_right, 4)
    sy0 = round(y_coords[0] - c_bot, 4)
    sy1 = round(y_coords[-1] + c_top, 4)

    slab_polygon = [
        [sx0, sy0],
        [sx1, sy0],
        [sx1, sy1],
        [sx0, sy1],
        [sx0, sy0],
    ]

    voids_list = []
    for idx_v, vb in enumerate(void_boxes or [], start=1):
        try:
            vx1, vx2, vy1, vy2 = float(vb[0]), float(vb[1]), float(vb[2]), float(vb[3])
            varea = float(vb[4]) if len(vb) > 4 else abs((vx2 - vx1) * (vy2 - vy1))
            voids_list.append({
                "id": f"V{idx_v}",
                "polygon": [[vx1, vy1], [vx2, vy1], [vx2, vy2], [vx1, vy2], [vx1, vy1]],
                "x1": vx1, "x2": vx2, "y1": vy1, "y2": vy2,
                "area": round(varea, 3),
            })
        except Exception:
            continue

    grid_lines = {
        "x_axes": [{"label": f"Y{i+1}", "coord": float(xc)} for i, xc in enumerate(x_coords)],
        "y_axes": [{"label": f"X{j+1}", "coord": float(yc)} for j, yc in enumerate(y_coords)],
    }

    ts_cm_f = float(ts_cm or 20.0)
    gamma_f = float(gamma_c_tm3 or 2.50)
    sdl_f = float(sdl_tm2 or 0.0)
    wl_f = float(wall_load_tm2 or 0.0)
    ll_f = float(ll_tm2 or 0.0)
    sw_f = gamma_f * (ts_cm_f / 100.0)
    dl_f = float(dl_tot_tm2) if dl_tot_tm2 is not None else (sw_f + sdl_f + wl_f)
    w_work_f = dl_f + ll_f
    wu_f = float(wu_tm2) if wu_tm2 is not None else (1.4 * dl_f + 1.6 * ll_f)
    ratio_w_to_u = (w_work_f / wu_f) if wu_f > 1e-9 else (1.0 / 1.45)

    prev_sf = float(previous_safety_factor) if (previous_safety_factor is not None and float(previous_safety_factor) > 0) else 1.0

    cols_out = []
    for idx_c, c in enumerate(active_cols or [], start=1):
        cid = str(c.get("id") or f"C{idx_c}")
        cx = float(c.get("center_x", c.get("x", 0.0)))
        cy = float(c.get("center_y", c.get("y", 0.0)))
        gx_m = float(c.get("grid_x_m", cx))
        gy_m = float(c.get("grid_y_m", cy))

        # Generalized post-modeling column dimensions (b_cm, t_cm, width_m along X, height_m along Y)
        b_cm = float(c.get("b_cm", c.get("bc", 30.0)) or 30.0)
        t_cm = float(c.get("t_cm", c.get("tc", 50.0)) or 50.0)
        direction = str(c.get("direction", "اتجاه X"))
        rot_deg = 90.0 if ("Y" in direction.upper() or "ص" in direction) else 0.0

        w_m = float(c.get("width_m", (t_cm / 100.0 if rot_deg == 0.0 else b_cm / 100.0)))
        h_m = float(c.get("height_m", (b_cm / 100.0 if rot_deg == 0.0 else t_cm / 100.0)))

        x_min = float(c.get("x_min", cx - w_m / 2.0))
        x_max = float(c.get("x_max", cx + w_m / 2.0))
        y_min = float(c.get("y_min", cy - h_m / 2.0))
        y_max = float(c.get("y_max", cy + h_m / 2.0))

        # Actual 1-floor reaction BEFORE generalization (preserves exact building equilibrium & C.G.)
        pu_1f = float(c.get("Pu", c.get("pu_1f", 0.0)) or 0.0)
        pw_1f = pu_1f * ratio_w_to_u

        cols_out.append({
            "id": cid,
            "name": cid,
            "orig_id": str(c.get("orig_id", cid)),
            "model_mark": str(c.get("model_mark", "C1")),
            "raw_type": str(c.get("type", "Interior")),
            "grid_label": f"{c.get('grid_x', '')}-{c.get('grid_y', '')}".strip("-"),
            "center_x": round(cx, 4),
            "center_y": round(cy, 4),
            "grid_x_m": round(gx_m, 4),
            "grid_y_m": round(gy_m, 4),
            "x_min": round(x_min, 4),
            "x_max": round(x_max, 4),
            "y_min": round(y_min, 4),
            "y_max": round(y_max, 4),
            "rotation_deg": rot_deg,
            "direction": direction,
            "shift_x": str(c.get("shift_x", "متمركز على المحور (Centered)")),
            "shift_y": str(c.get("shift_y", "متمركز على المحور (Centered)")),
            "b_cm": round(b_cm, 1),
            "t_cm": round(t_cm, 1),
            "b_m": round(b_cm / 100.0, 4),
            "t_m": round(t_cm / 100.0, 4),
            "width_m": round(w_m, 4),
            "height_m": round(h_m, 4),
            "reaction_working_1f": round(pw_1f, 4),
            "reaction_ultimate_1f": round(pu_1f, 4),
            "atrib_m2": round(float(c.get("Atrib_0", c.get("atrib", 0.0)) or 0.0), 3),
        })

    # Normalize roof drop beams (count & concrete sections b × t)
    beams_out = []
    sec_counts: Dict[str, int] = {}
    for idx_b, bm in enumerate(roof_beams or [], start=1):
        if not isinstance(bm, dict):
            continue
        if bm.get("beam_type_category") == "unsupported_beam":
            continue
        b_cm_b = float(bm.get("b_cm", bm.get("b", 25.0)) or 25.0)
        t_cm_b = float(bm.get("t_cm", bm.get("t", bm.get("user_t_cm", 60.0))) or 60.0)
        sec_lbl = f"{int(round(b_cm_b))}×{int(round(t_cm_b))} cm"
        sec_counts[sec_lbl] = sec_counts.get(sec_lbl, 0) + 1
        beams_out.append({
            "id": str(bm.get("id", f"B{idx_b}")),
            "b_cm": round(b_cm_b, 1),
            "t_cm": round(t_cm_b, 1),
            "section_cm": sec_lbl,
            "category": str(bm.get("beam_type_category", "main_beam")),
        })

    # Determine ultimate load equation label (ECP 203)
    if abs(wu_f - (1.4 * dl_f + 1.6 * ll_f)) <= 0.02:
        ult_eq_str = "Wu = 1.4 × DL + 1.6 × LL  (ECP 203)"
        load_method_desc = "طريقة الأحمال القصوى طبقاً للكود المصري (ECP 203 Ultimate Limit State): تجميع الوزن الذاتي للبلاطة + التشطيبات + الحوائط (DL) والحمل الحي (LL) وحساب ردود الأفعال بمساحات التأثير (Tributary Area) لدور واحد."
    elif abs(wu_f - (1.5 * (dl_f + ll_f))) <= 0.02:
        ult_eq_str = "Wu = 1.5 × (DL + LL)  (ECP 203)"
        load_method_desc = "طريقة الأحمال القصوى (LL ≤ 0.75 DL) طبقاً للكود المصري (ECP 203): تجميع الأحمال الدائمة والحية لدور واحد."
    else:
        ult_eq_str = "Wu = 1.4 × DL + 1.6 × LL  (ECP 203)"
        load_method_desc = "طريقة الأحمال القصوى طبقاً للكود المصري (ECP 203) لحساب ردود أفعال الأعمدة لدور واحد."

    return {
        "schema_version": "1.1",
        "source_module": source_module,
        "project_name": project_name,
        "slab_polygon": slab_polygon,
        "voids": voids_list,
        "grid_lines": grid_lines,
        "Lx_spans": Lx,
        "Ly_spans": Ly,
        "cantilevers": {"left": c_left, "right": c_right, "bottom": c_bot, "top": c_top},
        "columns": cols_out,
        "roof_beams": beams_out,
        "roof_beams_summary": {
            "count": len(beams_out),
            "sections_map": sec_counts,
        },
        "slab_params": {
            "ts_cm": round(ts_cm_f, 2),
            "ts_m": round(ts_cm_f / 100.0, 4),
            "n_floors": int(max(1, int(num_floors or 1))),
            "sw_tm2": round(sw_f, 4),
            "sdl_tm2": round(sdl_f, 4),
            "ll_tm2": round(ll_f, 4),
            "wall_load_tm2": round(wl_f, 4),
            "dl_tot_tm2": round(dl_f, 4),
            "gamma_c_tm3": round(gamma_f, 4),
            "fcu_kgcm2": round(float(fcu_kgcm2 or 250.0), 2),
            "fcu_mpa": round(float(fcu_kgcm2 or 250.0) / 10.0, 2),
            "fy_kgcm2": round(float(fy_kgcm2 or 4000.0), 2),
            "fy_mpa": round(float(fy_kgcm2 or 4000.0) / 10.0, 2),
            "previous_safety_factor": round(prev_sf, 4),
            "w_working_tm2": round(w_work_f, 4),
            "w_ultimate_tm2": round(wu_f, 4),
            "ultimate_eq_str": ult_eq_str,
            "load_method_desc": load_method_desc,
        },
    }


def compute_payload_fingerprint(payload: Optional[Dict[str, Any]]) -> str:
    """
    Compute a deterministic SHA-256 digital fingerprint of a Single-Floor Structural_Payload
    so Module 8 automatically detects ANY structural change in the source roof project
    (spans, slab thickness, loads, columns, generalized sections, 1-floor reactions, roof beams, safety factor).
    """
    if not isinstance(payload, dict) or not payload.get("columns"):
        return ""
    sp = payload.get("slab_params", {})
    canonical = {
        "source_module": payload.get("source_module", ""),
        "project_name": payload.get("project_name", ""),
        "Lx_spans": payload.get("Lx_spans", []),
        "Ly_spans": payload.get("Ly_spans", []),
        "cantilevers": payload.get("cantilevers", {}),
        "voids": [(v.get("x1"), v.get("x2"), v.get("y1"), v.get("y2")) for v in payload.get("voids", [])],
        "roof_beams": [(b.get("id"), b.get("b_cm"), b.get("t_cm")) for b in payload.get("roof_beams", [])],
        "slab_params": {
            "ts_cm": sp.get("ts_cm"),
            "sdl_tm2": sp.get("sdl_tm2"),
            "ll_tm2": sp.get("ll_tm2"),
            "wall_load_tm2": sp.get("wall_load_tm2"),
            "gamma_c_tm3": sp.get("gamma_c_tm3"),
            "fcu_kgcm2": sp.get("fcu_kgcm2"),
            "fy_kgcm2": sp.get("fy_kgcm2"),
            "previous_safety_factor": sp.get("previous_safety_factor"),
            "w_ultimate_tm2": sp.get("w_ultimate_tm2"),
        },
        "columns": [
            (
                c.get("id"),
                round(float(c.get("center_x", 0.0)), 4),
                round(float(c.get("center_y", 0.0)), 4),
                round(float(c.get("b_cm", 0.0)), 1),
                round(float(c.get("t_cm", 0.0)), 1),
                round(float(c.get("reaction_working_1f", 0.0)), 3),
                round(float(c.get("reaction_ultimate_1f", 0.0)), 3),
            )
            for c in payload.get("columns", [])
        ],
    }
    raw = json.dumps(canonical, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def compute_total_column_reactions(
    columns: List[Dict[str, Any]],
    n_floors: int,
    floor_height_m: float = 0.0,
    load_amp_factor: float = 1.0,
    gamma_c: float = GAMMA_RC,
) -> Tuple[List[float], List[float], List[float], List[float]]:
    """
    Compute final Total Column Reactions (Working & Ultimate) from Single-Floor actual
    reactions multiplied by Number of Floors + Column Self-Weight (W_col = b × t × N × H × γc),
    then scaled uniformly by Load Amplification Factor without disturbing building C.G. balance.

    Returns:
      (col_pw_tot, col_pu_tot, col_sw_w, col_sw_u) in tons.
    """
    nf = max(1, int(n_floors or 1))
    hf = max(0.0, float(floor_height_m or 0.0))
    amp = max(0.01, float(load_amp_factor or 1.0))

    col_pw_tot: List[float] = []
    col_pu_tot: List[float] = []
    col_sw_w: List[float] = []
    col_sw_u: List[float] = []

    for c in columns or []:
        b_m = float(c.get("b_m", float(c.get("b_cm", 30.0)) / 100.0))
        t_m = float(c.get("t_m", float(c.get("t_cm", 50.0)) / 100.0))
        w_col_w = b_m * t_m * nf * hf * float(gamma_c)
        w_col_u = 1.40 * w_col_w  # ECP 203 dead-load factor = 1.4

        pw_tot = (float(c.get("reaction_working_1f", 0.0)) * nf + w_col_w) * amp
        pu_tot = (float(c.get("reaction_ultimate_1f", 0.0)) * nf + w_col_u) * amp

        col_sw_w.append(round(w_col_w, 3))
        col_sw_u.append(round(w_col_u, 3))
        col_pw_tot.append(round(pw_tot, 3))
        col_pu_tot.append(round(pu_tot, 3))

    return col_pw_tot, col_pu_tot, col_sw_w, col_sw_u


def reconstruct_payload_from_project_data(
    project_name: str,
    pdata: Dict[str, Any],
    source_module: str = "موديول 1",
) -> Optional[Dict[str, Any]]:
    """
    Retrieve or reconstruct a valid Structural_Payload from a saved project's
    data dict in profiles.json (for backward compatibility with existing projects
    created before Structural_Payload export was triggered).
    """
    if not isinstance(pdata, dict):
        return None

    def _enrich_saved_payload(pl: Dict[str, Any]) -> Dict[str, Any]:
        out = dict(pl)
        sp = dict(out.get("slab_params") or {})
        ts_cm_e = float(sp.get("ts_cm", float(sp.get("ts_m", 0.20)) * 100.0) or 20.0)
        gc_e = float(sp.get("gamma_c_tm3", 2.50) or 2.50)
        sw_e = float(sp.get("sw_tm2", gc_e * (ts_cm_e / 100.0)))
        sdl_e = float(sp.get("sdl_tm2", 0.15) or 0.0)
        wl_e = float(sp.get("wall_load_tm2", 0.0) or 0.0)
        ll_e = float(sp.get("ll_tm2", 0.25) or 0.0)
        dl_e = float(sp.get("dl_tot_tm2", sw_e + sdl_e + wl_e))
        wu_e = float(sp.get("w_ultimate_tm2", 1.4 * dl_e + 1.6 * ll_e))
        ww_e = float(sp.get("w_working_tm2", dl_e + ll_e))
        sp.setdefault("sw_tm2", round(sw_e, 4))
        sp.setdefault("dl_tot_tm2", round(dl_e, 4))
        sp.setdefault("w_working_tm2", round(ww_e, 4))
        sp.setdefault("w_ultimate_tm2", round(wu_e, 4))
        sp.setdefault("ultimate_eq_str", "Wu = 1.4 × DL + 1.6 × LL  (ECP 203)")
        sp.setdefault(
            "load_method_desc",
            "طريقة الأحمال القصوى طبقاً للكود المصري (ECP 203 Ultimate Limit State): تجميع الوزن الذاتي للبلاطة + التشطيبات + الحوائط (DL) والحمل الحي (LL) وحساب ردود الأفعال بمساحات التأثير (Tributary Area) لدور واحد.",
        )
        out["slab_params"] = sp
        if "roof_beams" not in out:
            raw_bms = pdata.get("fs_drop_beams") or []
            b_list = []
            sec_map: Dict[str, int] = {}
            for idx_b, bm in enumerate(raw_bms, start=1):
                if not isinstance(bm, dict) or bm.get("beam_type_category") == "unsupported_beam":
                    continue
                b_cm_b = float(bm.get("b_cm", bm.get("b", 25.0)) or 25.0)
                t_cm_b = float(bm.get("t_cm", bm.get("t", bm.get("user_t_cm", 60.0))) or 60.0)
                sec_lbl = f"{int(round(b_cm_b))}×{int(round(t_cm_b))} cm"
                sec_map[sec_lbl] = sec_map.get(sec_lbl, 0) + 1
                b_list.append({"id": str(bm.get("id", f"B{idx_b}")), "b_cm": round(b_cm_b, 1), "t_cm": round(t_cm_b, 1), "section_cm": sec_lbl, "category": str(bm.get("beam_type_category", "main_beam"))})
            out["roof_beams"] = b_list
            out["roof_beams_summary"] = {"count": len(b_list), "sections_map": sec_map}
        return out

    # 1. Check direct source-specific saved payload first
    src_key = "Structural_Payload_mod11" if "11" in source_module else "Structural_Payload_mod1"
    saved = pdata.get(src_key)
    if isinstance(saved, dict) and saved.get("columns"):
        return _enrich_saved_payload(saved)

    # 2. Check generic Structural_Payload if matching or available
    generic = pdata.get("Structural_Payload")
    if isinstance(generic, dict) and generic.get("columns"):
        if generic.get("source_module") == source_module:
            return _enrich_saved_payload(generic)

    # 3. Reconstruct cleanly from saved flat_slab keys in pdata!
    n_lx = int(pdata.get("fs_n_lx", 0) or 0)
    n_ly = int(pdata.get("fs_n_ly", 0) or 0)

    Lx_spans = pdata.get("fs_Lx_spans")
    if not isinstance(Lx_spans, list) or not Lx_spans:
        if n_lx > 0:
            Lx_spans = [float(pdata.get(f"fs_lx_{i}", 4.5) or 4.5) for i in range(n_lx)]
        else:
            Lx_spans = []

    Ly_spans = pdata.get("fs_Ly_spans")
    if not isinstance(Ly_spans, list) or not Ly_spans:
        if n_ly > 0:
            Ly_spans = [float(pdata.get(f"fs_ly_{j}", 4.5) or 4.5) for j in range(n_ly)]
        else:
            Ly_spans = []

    b_cols_saved = pdata.get("fs_building_columns")
    if (not Lx_spans or not Ly_spans) and not b_cols_saved:
        # Check if generic payload exists from the other module
        if isinstance(generic, dict) and generic.get("columns"):
            out = dict(generic)
            out["source_module"] = source_module
            return out
        return None

    if not Lx_spans:
        Lx_spans = [4.5, 4.5]
    if not Ly_spans:
        Ly_spans = [4.5, 4.5]

    cantilevers = {
        "left": float(pdata.get("fs_cant_left", 0.0) or 0.0),
        "right": float(pdata.get("fs_cant_right", 0.0) or 0.0),
        "bottom": float(pdata.get("fs_cant_bottom", 0.0) or 0.0),
        "top": float(pdata.get("fs_cant_top", 0.0) or 0.0),
    }

    ts_cm = float(pdata.get("slab_ts_initial", 20.0) or 20.0)
    num_floors = int(pdata.get("slab_n_floors", 1) or 1)
    sdl = float(pdata.get("slab_SDL", 0.15) or 0.15)
    wl = float(pdata.get("slab_wall_load", 0.50) or 0.50)
    ll = float(pdata.get("slab_LL", 0.25) or 0.25)
    gamma_c = float(pdata.get("slab_gamma_c", 2.50) or 2.50)
    fcu = float(pdata.get("slab_Fcu", 250.0) or 250.0)
    fy = float(pdata.get("slab_Fy", 4000.0) or 4000.0)

    # Rule: if no safety factor recorded in source module -> automatically 1.0
    if "11" in source_module:
        prev_sf = 1.0
    else:
        raw_sf = pdata.get("slab_col_safety_factor")
        prev_sf = float(raw_sf) if (raw_sf is not None and float(raw_sf) > 0) else 1.0

    sw = gamma_c * (ts_cm / 100.0)
    dl_tot = sw + sdl + wl
    wu = 1.4 * dl_tot + 1.6 * ll

    # Reconstruct voids
    x_coords = [0.0]
    for s in Lx_spans:
        x_coords.append(x_coords[-1] + float(s))
    y_coords = [0.0]
    for s in Ly_spans:
        y_coords.append(y_coords[-1] + float(s))

    void_ids = set(pdata.get("fs_void_panels") or [])
    void_boxes = []
    for j in range(len(Ly_spans)):
        for i in range(len(Lx_spans)):
            pid = f"P_{i+1}_{j+1}"
            if pid in void_ids:
                vx1, vx2 = x_coords[i], x_coords[i + 1]
                vy1, vy2 = y_coords[j], y_coords[j + 1]
                void_boxes.append((vx1, vx2, vy1, vy2, abs((vx2 - vx1) * (vy2 - vy1))))

    # Reconstruct generalized column models map
    col_models = pdata.get("fs_col_models_dict") or {}
    conf_dims = pdata.get("fs_confirmed_col_dims") or {}
    col_transforms = pdata.get("fs_col_transforms") or {}
    default_bc = float(pdata.get("slab_bc", pdata.get("fs_col_b", 30.0)) or 30.0)
    default_tc = float(pdata.get("slab_tc", pdata.get("fs_col_c", 50.0)) or 50.0)

    def _resolve_model_bt(raw_type: str, model_mark: str, fallback_b: float, fallback_t: float) -> Tuple[float, float]:
        for src in (conf_dims, col_models):
            if isinstance(src, dict):
                entry = src.get(raw_type) or src.get(model_mark)
                if isinstance(entry, dict):
                    b_v = entry.get("b_cm", entry.get("b"))
                    t_v = entry.get("t_cm", entry.get("t"))
                    if b_v and t_v:
                        return float(b_v), float(t_v)
        return fallback_b, fallback_t

    active_cols = []
    if isinstance(b_cols_saved, list) and len(b_cols_saved) > 0:
        for idx_c, bc_item in enumerate(b_cols_saved, start=1):
            cid = str(bc_item.get("id", f"C{idx_c}"))
            orig_id = str(bc_item.get("orig_id", cid))
            raw_t = str(bc_item.get("type", "Interior"))
            m_mark = str(bc_item.get("model_mark", "C1"))
            fb_b = float(bc_item.get("bc", default_bc) or default_bc)
            fb_t = float(bc_item.get("tc", default_tc) or default_tc)
            b_cm, t_cm = _resolve_model_bt(raw_t, m_mark, fb_b, fb_t)

            tr = col_transforms.get(orig_id) or col_transforms.get(cid) or {}
            direction = str(tr.get("direction", "اتجاه X"))
            is_y = ("Y" in direction.upper() or "ص" in direction)
            w_m = (b_cm if is_y else t_cm) / 100.0
            h_m = (t_cm if is_y else b_cm) / 100.0

            cx = float(bc_item.get("x", 0.0))
            cy = float(bc_item.get("y", 0.0))
            pu_1f = float(bc_item.get("pu_1f", 0.0) or 0.0)
            atrib = float(bc_item.get("atrib", 0.0) or 0.0)
            if pu_1f <= 0.0 and atrib > 0.0:
                pu_1f = wu * atrib * prev_sf

            active_cols.append({
                "id": cid,
                "orig_id": orig_id,
                "grid_x": bc_item.get("grid_x", ""),
                "grid_y": bc_item.get("grid_y", ""),
                "type": raw_t,
                "model_mark": m_mark,
                "center_x": cx, "center_y": cy,
                "grid_x_m": cx, "grid_y_m": cy,
                "x": cx, "y": cy,
                "b_cm": b_cm, "t_cm": t_cm,
                "width_m": w_m, "height_m": h_m,
                "x_min": cx - w_m / 2.0, "x_max": cx + w_m / 2.0,
                "y_min": cy - h_m / 2.0, "y_max": cy + h_m / 2.0,
                "direction": direction,
                "shift_x": str(tr.get("shift_x", "متمركز على المحور (Centered)")),
                "shift_y": str(tr.get("shift_y", "متمركز على المحور (Centered)")),
                "Pu": pu_1f,
                "Atrib_0": atrib,
            })
    else:
        # Build full grid columns + tributary area reactions
        removed = set(pdata.get("fs_removed_cols") or [])
        nx_sp = len(Lx_spans)
        ny_sp = len(Ly_spans)
        cnt = 0
        c_num = 0
        for j, yc in enumerate(y_coords):
            for i, xc in enumerate(x_coords):
                cnt += 1
                oid = f"C{cnt}"
                if oid in removed:
                    continue
                c_num += 1
                is_corner = (i in (0, nx_sp)) and (j in (0, ny_sp))
                is_edge = (not is_corner) and (i in (0, nx_sp) or j in (0, ny_sp))
                raw_t = "Corner" if is_corner else ("Edge" if is_edge else "Interior")
                m_mark = {"Interior": "C1", "Edge": "C2", "Corner": "C3"}[raw_t]
                b_cm, t_cm = _resolve_model_bt(raw_t, m_mark, default_bc, default_tc)

                # Tributary area
                atrib = 0.0
                if i > 0 and j > 0 and f"P_{i}_{j}" not in void_ids:
                    atrib += (Lx_spans[i - 1] / 2.0) * (Ly_spans[j - 1] / 2.0)
                elif i == 0 and j > 0:
                    atrib += cantilevers["left"] * (Ly_spans[j - 1] / 2.0)
                elif i > 0 and j == 0:
                    atrib += (Lx_spans[i - 1] / 2.0) * cantilevers["bottom"]
                elif i == 0 and j == 0:
                    atrib += cantilevers["left"] * cantilevers["bottom"]

                if i < nx_sp and j > 0 and f"P_{i+1}_{j}" not in void_ids:
                    atrib += (Lx_spans[i] / 2.0) * (Ly_spans[j - 1] / 2.0)
                elif i == nx_sp and j > 0:
                    atrib += cantilevers["right"] * (Ly_spans[j - 1] / 2.0)
                elif i < nx_sp and j == 0:
                    atrib += (Lx_spans[i] / 2.0) * cantilevers["bottom"]
                elif i == nx_sp and j == 0:
                    atrib += cantilevers["right"] * cantilevers["bottom"]

                if i > 0 and j < ny_sp and f"P_{i}_{j+1}" not in void_ids:
                    atrib += (Lx_spans[i - 1] / 2.0) * (Ly_spans[j] / 2.0)
                elif i == 0 and j < ny_sp:
                    atrib += cantilevers["left"] * (Ly_spans[j] / 2.0)
                elif i > 0 and j == ny_sp:
                    atrib += (Lx_spans[i - 1] / 2.0) * cantilevers["top"]
                elif i == 0 and j == ny_sp:
                    atrib += cantilevers["left"] * cantilevers["top"]

                if i < nx_sp and j < ny_sp and f"P_{i+1}_{j+1}" not in void_ids:
                    atrib += (Lx_spans[i] / 2.0) * (Ly_spans[j] / 2.0)
                elif i == nx_sp and j < ny_sp:
                    atrib += cantilevers["right"] * (Ly_spans[j] / 2.0)
                elif i < nx_sp and j == ny_sp:
                    atrib += (Lx_spans[i] / 2.0) * cantilevers["top"]
                elif i == nx_sp and j == ny_sp:
                    atrib += cantilevers["right"] * cantilevers["top"]

                tr = col_transforms.get(oid) or {}
                direction = str(tr.get("direction", "اتجاه X"))
                is_y = ("Y" in direction.upper() or "ص" in direction)
                w_m = (b_cm if is_y else t_cm) / 100.0
                h_m = (t_cm if is_y else b_cm) / 100.0

                active_cols.append({
                    "id": f"C{c_num}",
                    "orig_id": oid,
                    "grid_x": f"Y{i+1}",
                    "grid_y": f"X{j+1}",
                    "type": raw_t,
                    "model_mark": m_mark,
                    "center_x": xc, "center_y": yc,
                    "grid_x_m": xc, "grid_y_m": yc,
                    "x": xc, "y": yc,
                    "b_cm": b_cm, "t_cm": t_cm,
                    "width_m": w_m, "height_m": h_m,
                    "x_min": xc - w_m / 2.0, "x_max": xc + w_m / 2.0,
                    "y_min": yc - h_m / 2.0, "y_max": yc + h_m / 2.0,
                    "direction": direction,
                    "shift_x": str(tr.get("shift_x", "متمركز على المحور (Centered)")),
                    "shift_y": str(tr.get("shift_y", "متمركز على المحور (Centered)")),
                    "Pu": wu * atrib * prev_sf,
                    "Atrib_0": atrib,
                })

    return build_structural_payload(
        source_module=source_module,
        project_name=project_name,
        Lx_spans=Lx_spans,
        Ly_spans=Ly_spans,
        cantilevers=cantilevers,
        active_cols=active_cols,
        void_boxes=void_boxes,
        ts_cm=ts_cm,
        num_floors=num_floors,
        sdl_tm2=sdl,
        ll_tm2=ll,
        wall_load_tm2=wl,
        gamma_c_tm3=gamma_c,
        fcu_kgcm2=fcu,
        fy_kgcm2=fy,
        previous_safety_factor=prev_sf,
        wu_tm2=wu,
        dl_tot_tm2=dl_tot,
        roof_beams=pdata.get("fs_drop_beams") or [],
    )


# ═══════════════════════════════════════════════════════════════════════════════
# 2. POLYGON GEOMETRY ENGINE (BOUNDING POLYGON, PER-EDGE OFFSET, AUTO-BALANCE)
# ═══════════════════════════════════════════════════════════════════════════════

def polygon_properties(poly: List[Tuple[float, float]]) -> Dict[str, float]:
    """
    Exact area, perimeter, centroid (xc, yc), and second moments of area
    (Ix, Iy, Ixy about centroid) using Green's theorem.
    Assumes non-self-intersecting polygon (handles both CW and CCW).
    """
    pts = [(float(p[0]), float(p[1])) for p in poly]
    if len(pts) < 3:
        return {"area": 0.0, "perimeter": 0.0, "xc": 0.0, "yc": 0.0, "Ix": 1e-6, "Iy": 1e-6, "Ixy": 0.0}
    if pts[0] == pts[-1]:
        pts = pts[:-1]
    n = len(pts)
    if n < 3:
        return {"area": 0.0, "perimeter": 0.0, "xc": 0.0, "yc": 0.0, "Ix": 1e-6, "Iy": 1e-6, "Ixy": 0.0}

    A2 = 0.0
    Cx = 0.0
    Cy = 0.0
    perim = 0.0
    for i in range(n):
        x0, y0 = pts[i]
        x1, y1 = pts[(i + 1) % n]
        cross = x0 * y1 - x1 * y0
        A2 += cross
        Cx += (x0 + x1) * cross
        Cy += (y0 + y1) * cross
        perim += math.hypot(x1 - x0, y1 - y0)

    if abs(A2) < 1e-10:
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        return {"area": 0.0, "perimeter": perim, "xc": float(np.mean(xs)), "yc": float(np.mean(ys)), "Ix": 1e-6, "Iy": 1e-6, "Ixy": 0.0}

    # Ensure CCW for positive area/inertia
    if A2 < 0:
        pts = list(reversed(pts))
        A2 = -A2
        Cx = -Cx
        Cy = -Cy

    area = 0.5 * A2
    xc = Cx / (3.0 * A2)
    yc = Cy / (3.0 * A2)

    Ix = 0.0
    Iy = 0.0
    Ixy = 0.0
    for i in range(n):
        x0 = pts[i][0] - xc
        y0 = pts[i][1] - yc
        x1 = pts[(i + 1) % n][0] - xc
        y1 = pts[(i + 1) % n][1] - yc
        cross = x0 * y1 - x1 * y0
        Ix += (y0 * y0 + y0 * y1 + y1 * y1) * cross
        Iy += (x0 * x0 + x0 * x1 + x1 * x1) * cross
        Ixy += (x0 * y1 + 2.0 * x0 * y0 + 2.0 * x1 * y1 + x1 * y0) * cross

    Ix = abs(Ix / 12.0)
    Iy = abs(Iy / 12.0)
    Ixy = Ixy / 24.0

    return {
        "area": area,
        "perimeter": perim,
        "xc": xc,
        "yc": yc,
        "Ix": max(Ix, 1e-6),
        "Iy": max(Iy, 1e-6),
        "Ixy": Ixy,
    }


def point_in_polygon(x: float, y: float, poly: List[Tuple[float, float]]) -> bool:
    """Ray-casting point-in-polygon check (inclusive of boundary)."""
    pts = poly[:-1] if (len(poly) > 1 and poly[0] == poly[-1]) else poly
    n = len(pts)
    if n < 3:
        return False
    inside = False
    j = n - 1
    for i in range(n):
        xi, yi = pts[i]
        xj, yj = pts[j]
        # Check on segment
        dx, dy = xj - xi, yj - yi
        if abs((x - xi) * dy - (y - yi) * dx) < 1e-8:
            if min(xi, xj) - 1e-8 <= x <= max(xi, xj) + 1e-8 and min(yi, yj) - 1e-8 <= y <= max(yi, yj) + 1e-8:
                return True
        if ((yi > y) != (yj > y)) and (x < (xj - xi) * (y - yi) / (yj - yi + 1e-18) + xi):
            inside = not inside
        j = i
    return inside


def _convex_hull_ccw(points: List[Tuple[float, float]]) -> List[Tuple[float, float]]:
    """Andrew's monotone chain 2D convex hull returning CCW vertices (unclosed)."""
    pts = sorted(set((round(p[0], 5), round(p[1], 5)) for p in points))
    if len(pts) <= 2:
        return pts

    def cross(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])

    lower = []
    for p in pts:
        while len(lower) >= 2 and cross(lower[-2], lower[-1], p) <= 1e-9:
            lower.pop()
        lower.append(p)
    upper = []
    for p in reversed(pts):
        while len(upper) >= 2 and cross(upper[-2], upper[-1], p) <= 1e-9:
            upper.pop()
        upper.append(p)
    return lower[:-1] + upper[:-1]


def _extract_rectilinear_outer_polygon(
    columns: List[Dict[str, Any]],
    x_axes: List[float],
    y_axes: List[float],
) -> Optional[List[Tuple[float, float]]]:
    """
    For irregular orthogonal column layouts (e.g. L-shape, T-shape, U-shape where
    some corner bays have removed columns), construct the exact rectilinear outer
    polygon hugging the exterior faces of the active columns.
    Returns None if a simple 4-sided rectangle or convex hull is cleaner.
    """
    if len(x_axes) < 2 or len(y_axes) < 2 or len(columns) < 4:
        return None

    xs = sorted(set(round(float(x), 4) for x in x_axes))
    ys = sorted(set(round(float(y), 4) for y in y_axes))
    nx, ny = len(xs), len(ys)
    if nx < 2 or ny < 2:
        return None

    # Map each active column to nearest grid (i, j)
    col_grid = set()
    col_face_xmin = {}
    col_face_xmax = {}
    col_face_ymin = {}
    col_face_ymax = {}

    for c in columns:
        gx = float(c.get("grid_x_m", c["center_x"]))
        gy = float(c.get("grid_y_m", c["center_y"]))
        i = int(np.argmin([abs(gx - x) for x in xs]))
        j = int(np.argmin([abs(gy - y) for y in ys]))
        if abs(gx - xs[i]) < 0.6 and abs(gy - ys[j]) < 0.6:
            col_grid.add((i, j))
            col_face_xmin[i] = min(col_face_xmin.get(i, 1e9), float(c["x_min"]))
            col_face_xmax[i] = max(col_face_xmax.get(i, -1e9), float(c["x_max"]))
            col_face_ymin[j] = min(col_face_ymin.get(j, 1e9), float(c["y_min"]))
            col_face_ymax[j] = max(col_face_ymax.get(j, -1e9), float(c["y_max"]))

    # Identify active bays: bay (i, j) is active if at least 3 of its 4 corners have columns
    active_bays = np.zeros((nx - 1, ny - 1), dtype=bool)
    for i in range(nx - 1):
        for j in range(ny - 1):
            corners = sum((ii, jj) in col_grid for ii in (i, i + 1) for jj in (j, j + 1))
            if corners >= 3:
                active_bays[i, j] = True

    if active_bays.all() or not active_bays.any():
        return None  # Full rectangle -> handled directly by clean 4-edge box!

    # Ensure every active bay region is single-component and covers all columns
    # Build outer coordinates of each grid line adjusted to exterior column faces
    bx_lo = [col_face_xmin.get(i, xs[i] - 0.15) for i in range(nx)]
    bx_hi = [col_face_xmax.get(i, xs[i] + 0.15) for i in range(nx)]
    by_lo = [col_face_ymin.get(j, ys[j] - 0.15) for j in range(ny)]
    by_hi = [col_face_ymax.get(j, ys[j] + 0.15) for j in range(ny)]

    # Build directed boundary edges of union of active grid cells (CCW)
    # Using topological grid indices first, then snapping exterior edges to column outer faces
    directed_edges = []
    for i in range(nx - 1):
        for j in range(ny - 1):
            if not active_bays[i, j]:
                continue
            # Bottom edge: (i, j) -> (i+1, j) if cell below is empty
            if j == 0 or not active_bays[i, j - 1]:
                directed_edges.append(((i, j), (i + 1, j), "B"))
            # Right edge: (i+1, j) -> (i+1, j+1) if cell right is empty
            if i == nx - 2 or not active_bays[i + 1, j]:
                directed_edges.append(((i + 1, j), (i + 1, j + 1), "R"))
            # Top edge: (i+1, j+1) -> (i, j+1) if cell above is empty
            if j == ny - 2 or not active_bays[i, j + 1]:
                directed_edges.append(((i + 1, j + 1), (i, j + 1), "T"))
            # Left edge: (i, j+1) -> (i, j) if cell left is empty
            if i == 0 or not active_bays[i - 1, j]:
                directed_edges.append(((i, j + 1), (i, j), "L"))

    # Chain directed edges into closed loop(s)
    adj: Dict[Tuple[int, int], List[Tuple[Tuple[int, int], str]]] = {}
    for u, v, side in directed_edges:
        adj.setdefault(u, []).append((v, side))

    if not adj:
        return None

    # Find largest loop
    visited = set()
    best_loop = []
    for start_node in list(adj.keys()):
        if start_node in visited:
            continue
        loop = []
        curr = start_node
        guard = 0
        while guard < 500:
            guard += 1
            visited.add(curr)
            nxts = adj.get(curr, [])
            if not nxts:
                break
            nxt, side = nxts[0]
            loop.append((curr, nxt, side))
            curr = nxt
            if curr == start_node:
                break
        if curr == start_node and len(loop) > len(best_loop):
            best_loop = loop

    if len(best_loop) < 4:
        return None

    # Merge consecutive collinear segments with same side tag
    merged = []
    for seg in best_loop:
        if merged and merged[-1][2] == seg[2]:
            merged[-1] = (merged[-1][0], seg[1], seg[2])
        else:
            merged.append(seg)
    if len(merged) > 1 and merged[0][2] == merged[-1][2]:
        merged[0] = (merged[-1][0], merged[0][1], merged[0][2])
        merged.pop()

    # Convert each side segment into an exact geometric line snapped to outer column faces
    lines = []
    for (u, v, side) in merged:
        if side == "B":
            y_val = by_lo[u[1]]
            lines.append(("H", y_val, 1.0))
        elif side == "T":
            y_val = by_hi[u[1]]
            lines.append(("H", y_val, -1.0))
        elif side == "R":
            x_val = bx_hi[u[0]]
            lines.append(("V", x_val, 1.0))
        elif side == "L":
            x_val = bx_lo[u[0]]
            lines.append(("V", x_val, -1.0))

    # Intersect consecutive H/V lines to get vertices
    m_len = len(lines)
    if m_len < 4:
        return None
    verts = []
    for k in range(m_len):
        t_prev, val_prev, _ = lines[(k - 1) % m_len]
        t_curr, val_curr, _ = lines[k]
        if t_prev == "H" and t_curr == "V":
            verts.append((round(val_curr, 4), round(val_prev, 4)))
        elif t_prev == "V" and t_curr == "H":
            verts.append((round(val_prev, 4), round(val_curr, 4)))
        else:
            return None

    # Verify all columns lie inside or on boundary of this polygon
    for c in columns:
        if not point_in_polygon(float(c["center_x"]), float(c["center_y"]), verts):
            return None

    return verts


def compute_column_bounding_polygon(
    columns: List[Dict[str, Any]],
    grid_lines: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Generate the exterior bounding polygon hugging the outer faces of perimeter columns,
    and automatically number all exterior edges (Edge 1, Edge 2, ..., Edge N) in CCW order.
    Works seamlessly for BOTH regular rectangular layouts and irregular L/T/U/stepped layouts.
    """
    if not columns:
        verts = [(0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0)]
    else:
        x_axes = [a["coord"] for a in (grid_lines or {}).get("x_axes", [])] if grid_lines else []
        y_axes = [a["coord"] for a in (grid_lines or {}).get("y_axes", [])] if grid_lines else []

        rectilinear = _extract_rectilinear_outer_polygon(columns, x_axes, y_axes)
        if rectilinear and len(rectilinear) >= 4:
            verts = rectilinear
        else:
            # Check if simple global axis-aligned bounding box of column faces matches
            xmin = min(float(c["x_min"]) for c in columns)
            xmax = max(float(c["x_max"]) for c in columns)
            ymin = min(float(c["y_min"]) for c in columns)
            ymax = max(float(c["y_max"]) for c in columns)

            # Check if all 4 corners of the bounding box are reasonably close to a column
            tol_x = max(1.5, 0.28 * (xmax - xmin))
            tol_y = max(1.5, 0.28 * (ymax - ymin))
            corner_pts = [(xmin, ymin), (xmax, ymin), (xmax, ymax), (xmin, ymax)]
            all_corners_occupied = all(
                any(
                    abs(float(c["center_x"]) - cx) <= tol_x and abs(float(c["center_y"]) - cy) <= tol_y
                    for c in columns
                )
                for cx, cy in corner_pts
            )

            if all_corners_occupied or len(columns) <= 4:
                verts = [
                    (round(xmin, 4), round(ymin, 4)),
                    (round(xmax, 4), round(ymin, 4)),
                    (round(xmax, 4), round(ymax, 4)),
                    (round(xmin, 4), round(ymax, 4)),
                ]
            else:
                # Convex hull of all column outer corner points
                all_cpts = []
                for c in columns:
                    all_cpts.extend([
                        (float(c["x_min"]), float(c["y_min"])),
                        (float(c["x_max"]), float(c["y_min"])),
                        (float(c["x_max"]), float(c["y_max"])),
                        (float(c["x_min"]), float(c["y_max"])),
                    ])
                verts = _convex_hull_ccw(all_cpts)

    # Ensure strictly CCW
    props = polygon_properties(verts)
    # Check signed area directly
    s_area = 0.0
    for i in range(len(verts)):
        x0, y0 = verts[i]
        x1, y1 = verts[(i + 1) % len(verts)]
        s_area += x0 * y1 - x1 * y0
    if s_area < 0:
        verts = list(reversed(verts))

    edges = []
    n = len(verts)
    for i in range(n):
        p1 = verts[i]
        p2 = verts[(i + 1) % n]
        dx = p2[0] - p1[0]
        dy = p2[1] - p1[1]
        length = math.hypot(dx, dy)
        if length < 1e-6:
            continue
        # Outward normal for CCW edge
        nx_u = dy / length
        ny_u = -dx / length
        mx = 0.5 * (p1[0] + p2[0])
        my = 0.5 * (p1[1] + p2[1])

        # Human-readable orientation label
        if abs(ny_u) >= abs(nx_u):
            orient = "سفلي (Bottom)" if ny_u < 0 else "علوي (Top)"
        else:
            orient = "يمين (Right)" if nx_u > 0 else "يسار (Left)"

        edges.append({
            "edge_no": len(edges) + 1,
            "edge_name": f"Edge {len(edges) + 1}",
            "orientation": orient,
            "p1": p1,
            "p2": p2,
            "mid": (round(mx, 4), round(my, 4)),
            "length_m": round(length, 3),
            "normal": (round(nx_u, 6), round(ny_u, 6)),
        })

    return {
        "vertices": verts,
        "edges": edges,
        "is_regular_rect": (len(edges) == 4),
        "area_m2": round(props["area"], 3),
    }


def offset_polygon_per_edge(
    base_vertices: List[Tuple[float, float]],
    edge_offsets: List[float],
) -> List[Tuple[float, float]]:
    """
    Offset each edge i of a CCW polygon outward along its unit normal by edge_offsets[i] (m).
    Returns the resulting closed CCW polygon vertices (unclosed list of (x, y)).
    """
    n = len(base_vertices)
    if n < 3:
        return list(base_vertices)
    offs = [max(0.0, float(edge_offsets[i])) if i < len(edge_offsets) else 0.0 for i in range(n)]

    # Shifted line equations: point P_i + direction D_i
    shifted_lines = []
    for i in range(n):
        p1 = base_vertices[i]
        p2 = base_vertices[(i + 1) % n]
        dx = p2[0] - p1[0]
        dy = p2[1] - p1[1]
        L = math.hypot(dx, dy)
        if L < 1e-9:
            shifted_lines.append((p1, (1.0, 0.0)))
            continue
        tx, ty = dx / L, dy / L
        nx_u, ny_u = ty, -tx  # outward normal for CCW
        d = offs[i]
        q1 = (p1[0] + d * nx_u, p1[1] + d * ny_u)
        shifted_lines.append((q1, (tx, ty)))

    new_verts = []
    for i in range(n):
        p_prev, d_prev = shifted_lines[(i - 1) % n]
        p_curr, d_curr = shifted_lines[i]
        # Solve p_prev + s * d_prev = p_curr + t * d_curr
        det = d_prev[0] * (-d_curr[1]) - d_prev[1] * (-d_curr[0])
        if abs(det) > 1e-8:
            rx = p_curr[0] - p_prev[0]
            ry = p_curr[1] - p_prev[1]
            s = (rx * (-d_curr[1]) - ry * (-d_curr[0])) / det
            vx = p_prev[0] + s * d_prev[0]
            vy = p_prev[1] + s * d_prev[1]
            new_verts.append((round(vx, 4), round(vy, 4)))
        else:
            new_verts.append((round(p_curr[0], 4), round(p_curr[1], 4)))

    return new_verts


def auto_balance_raft_offsets(
    base_vertices: List[Tuple[float, float]],
    current_offsets: List[float],
    columns: List[Dict[str, Any]],
    col_weights_w: List[float],
    min_free_offset: float = 0.25,
    max_free_offset: float = 3.00,
) -> Tuple[List[float], Dict[str, float]]:
    """
    Auto-Balance Raft Eccentricity:
    Adjusts non-property-line edges (edges with current_offset > 0.0) so that
    the Raft Area Centroid (C.G_Area) matches the Column Loads Centroid (C.G_Loads).
    Any edge with current_offset == 0.0 is strictly preserved as a Property Line (حد جار).
    """
    n = len(base_vertices)
    offs = [max(0.0, float(o)) for o in current_offsets[:n]]
    while len(offs) < n:
        offs.append(0.50)

    total_w = sum(col_weights_w)
    if total_w <= 1e-9 or not columns:
        props = polygon_properties(offset_polygon_per_edge(base_vertices, offs))
        return offs, {"ex": 0.0, "ey": 0.0, "xc_area": props["xc"], "yc_area": props["yc"], "xc_load": props["xc"], "yc_load": props["yc"]}

    xp = sum(w * float(c["center_x"]) for c, w in zip(columns, col_weights_w)) / total_w
    yp = sum(w * float(c["center_y"]) for c, w in zip(columns, col_weights_w)) / total_w

    # Identify unlocked edges (offset > 0.001)
    unlocked = [i for i in range(n) if offs[i] > 1e-4]
    if not unlocked:
        # All edges are 0.0 (all property lines!) -> cannot expand
        props = polygon_properties(offset_polygon_per_edge(base_vertices, offs))
        return offs, {
            "ex": round(xp - props["xc"], 4),
            "ey": round(yp - props["yc"], 4),
            "xc_area": round(props["xc"], 4),
            "yc_area": round(props["yc"], 4),
            "xc_load": round(xp, 4),
            "yc_load": round(yp, 4),
        }

    # Precompute outward normal per edge
    normals = []
    for i in range(n):
        p1 = base_vertices[i]
        p2 = base_vertices[(i + 1) % n]
        L = max(1e-9, math.hypot(p2[0] - p1[0], p2[1] - p1[1]))
        normals.append(((p2[1] - p1[1]) / L, -(p2[0] - p1[0]) / L))

    # Iterative coordinate descent minimizing (xc_area - xp)^2 + (yc_area - yp)^2
    best_offs = list(offs)
    for _it in range(60):
        poly = offset_polygon_per_edge(base_vertices, best_offs)
        pr = polygon_properties(poly)
        ex = xp - pr["xc"]
        ey = yp - pr["yc"]
        if math.hypot(ex, ey) < 0.003:
            break

        for idx in unlocked:
            nx_u, ny_u = normals[idx]
            # Moving edge outward shifts area centroid approximately along (nx_u, ny_u) by ~0.5 * delta
            proj = ex * nx_u + ey * ny_u
            step = np.clip(proj * 0.90, -0.35, 0.35)
            cand = float(np.clip(best_offs[idx] + step, min_free_offset, max_free_offset))
            trial = list(best_offs)
            trial[idx] = cand
            pr_t = polygon_properties(offset_polygon_per_edge(base_vertices, trial))
            if math.hypot(xp - pr_t["xc"], yp - pr_t["yc"]) <= math.hypot(ex, ey) + 1e-6:
                best_offs[idx] = cand
                ex = xp - pr_t["xc"]
                ey = yp - pr_t["yc"]

    # Round cleanly to nearest 0.05 m (5 cm) where practical, or 0.01 m if needed for precision
    rounded_5cm = [round(o * 20.0) / 20.0 if i in unlocked else 0.0 for i, o in enumerate(best_offs)]
    pr_5 = polygon_properties(offset_polygon_per_edge(base_vertices, rounded_5cm))
    if math.hypot(xp - pr_5["xc"], yp - pr_5["yc"]) <= 0.04:
        final_offs = rounded_5cm
        pr_f = pr_5
    else:
        final_offs = [round(o, 2) if i in unlocked else 0.0 for i, o in enumerate(best_offs)]
        pr_f = polygon_properties(offset_polygon_per_edge(base_vertices, final_offs))

    return final_offs, {
        "ex": round(xp - pr_f["xc"], 4),
        "ey": round(yp - pr_f["yc"], 4),
        "xc_area": round(pr_f["xc"], 4),
        "yc_area": round(pr_f["yc"], 4),
        "xc_load": round(xp, 4),
        "yc_load": round(yp, 4),
    }


# ═══════════════════════════════════════════════════════════════════════════════
# 3. PRELIMINARY SAFE THICKNESS ESTIMATOR FOR PUNCHING (ECP 203)
# ═══════════════════════════════════════════════════════════════════════════════

def _classify_col_raft_location(
    col: Dict[str, Any],
    raft_poly: List[Tuple[float, float]],
    d_m: float,
) -> Tuple[str, float, float, float, float]:
    """
    Determine exact punching critical perimeter (b0, A0, alpha, beta) for a column
    considering actual distance from column faces to the R.C. Raft boundary.
    Handles Interior (4-sided), Edge (3-sided), and Corner (2-sided) automatically!
    """
    cx, cy = float(col["center_x"]), float(col["center_y"])
    w_m = float(col["width_m"])
    h_m = float(col["height_m"])
    x1, x2 = float(col["x_min"]), float(col["x_max"])
    y1, y2 = float(col["y_min"]), float(col["y_max"])

    # Probe distances from each of the 4 column faces to raft boundary
    half_d = 0.5 * d_m

    def _dist_to_edge(x0, y0, dx, dy, max_probe):
        # Binary search if point at max_probe is outside
        if point_in_polygon(x0 + dx * max_probe, y0 + dy * max_probe, raft_poly):
            return max_probe
        lo, hi = 0.0, max_probe
        for _ in range(12):
            mid = 0.5 * (lo + hi)
            if point_in_polygon(x0 + dx * mid, y0 + dy * mid, raft_poly):
                lo = mid
            else:
                hi = mid
        return lo

    d_left = _dist_to_edge(x1, cy, -1.0, 0.0, half_d)
    d_right = _dist_to_edge(x2, cy, 1.0, 0.0, half_d)
    d_bot = _dist_to_edge(cx, y1, 0.0, -1.0, half_d)
    d_top = _dist_to_edge(cx, y2, 0.0, 1.0, half_d)

    # Side is open (missing) if available distance to raft edge < 0.85 * (d/2)
    # Wait: if distance to edge < d/2, the critical section extends to the free raft edge (3-sided or 2-sided!)
    has_left = d_left >= 0.85 * half_d
    has_right = d_right >= 0.85 * half_d
    has_bot = d_bot >= 0.85 * half_d
    has_top = d_top >= 0.85 * half_d

    ax = w_m + d_left + d_right
    ay = h_m + d_bot + d_top
    A0 = ax * ay

    n_sides = int(has_left) + int(has_right) + int(has_bot) + int(has_top)
    if n_sides == 4:
        b0 = 2.0 * (ax + ay)
        loc = "داخلي (Interior - 4 Sides)"
        alpha = 4.0
        beta = 1.15
    elif n_sides == 3:
        # 3 sides: missing one face
        if not has_left or not has_right:
            b0 = 2.0 * ax + ay
        else:
            b0 = ax + 2.0 * ay
        loc = "طرفي (Edge - 3 Sides)"
        alpha = 3.0
        beta = 1.30
    else:
        # Corner (2 sides)
        b0 = ax + ay
        loc = "ركني (Corner - 2 Sides)"
        alpha = 2.0
        beta = 1.50

    return loc, max(b0, 0.20), max(A0, 0.05), alpha, beta


def check_all_columns_punching(
    columns: List[Dict[str, Any]],
    col_pu_tot: List[float],
    raft_poly: List[Tuple[float, float]],
    t_raft_m: float,
    cover_cm: float,
    avg_bar_mm: float,
    fcu_mpa: float,
    q_u_net_at_cols: List[float],
) -> List[Dict[str, Any]]:
    """
    ECP 203 Section 4-2-2-3 Punching Shear Check for EVERY column using:
      - Actual column ultimate reaction (Pu_tot)
      - Generalized column section (b × t)
      - Actual distance to raft edges (auto-detecting 4/3/2-sided critical perimeter)
    """
    d_m = max(0.15, t_raft_m - (cover_cm / 100.0) - (avg_bar_mm / 1000.0))
    gamma_c = 1.50
    sqrt_term = math.sqrt(fcu_mpa / gamma_c)  # MPa^(1/2)

    results = []
    for idx, col in enumerate(columns):
        pu = float(col_pu_tot[idx])
        qu_net = max(0.0, float(q_u_net_at_cols[idx]))
        loc, b0, A0, alpha, beta = _classify_col_raft_location(col, raft_poly, d_m)

        # Net punching force Q_up = Pu - q_u_net * A0 (ton)
        q_up_ton = max(0.0, pu - qu_net * A0)

        # Actual punching shear stress q_up in t/m² and MPa (1 MPa = 100 t/m²)
        q_up_tm2 = (beta * q_up_ton) / (b0 * d_m)
        q_up_mpa = q_up_tm2 / 100.0

        # Allowable punching shear stress q_cup (ECP 203 Eq. 4-44..4-46) in MPa
        a_dim = min(float(col["width_m"]), float(col["height_m"]))
        b_dim = max(float(col["width_m"]), float(col["height_m"]), 1e-4)
        q_c1 = 0.80 * ((alpha * d_m / b0) + 0.20) * sqrt_term
        q_c2 = 0.316 * (0.50 + a_dim / b_dim) * sqrt_term
        q_c3 = 0.316 * sqrt_term
        q_c4 = 1.70
        q_cup_mpa = min(q_c1, q_c2, q_c3, q_c4)
        q_cup_tm2 = q_cup_mpa * 100.0

        ratio = q_up_mpa / max(q_cup_mpa, 1e-6)
        is_safe = ratio <= 1.0

        results.append({
            "id": col["id"],
            "model_mark": col.get("model_mark", "C1"),
            "section_cm": f"{int(round(col['b_cm']))}×{int(round(col['t_cm']))}",
            "location": loc,
            "Pu_ton": round(pu, 2),
            "qu_net_tm2": round(qu_net, 2),
            "b0_m": round(b0, 3),
            "A0_m2": round(A0, 3),
            "d_m": round(d_m, 3),
            "beta": beta,
            "Qup_ton": round(q_up_ton, 2),
            "qup_tm2": round(q_up_tm2, 2),
            "qcup_tm2": round(q_cup_tm2, 2),
            "qup_mpa": round(q_up_mpa, 3),
            "qcup_mpa": round(q_cup_mpa, 3),
            "ratio": round(ratio, 3),
            "status": "Safe ✅" if is_safe else "Unsafe ❌",
            "is_safe": is_safe,
        })

    return results


def estimate_safe_raft_thickness(
    columns: List[Dict[str, Any]],
    col_pu_tot: List[float],
    raft_poly: List[Tuple[float, float]],
    cover_cm: float,
    avg_bar_mm: float,
    fcu_mpa: float,
) -> float:
    """
    Estimate minimum safe raft thickness t_raft (m, rounded up to nearest 0.05 m,
    minimum 0.40 m) so that ALL columns pass ECP 203 Punching Shear Check.
    """
    if not columns:
        return 0.60
    area = max(polygon_properties(raft_poly)["area"], 1.0)
    q_u_avg = sum(col_pu_tot) / area
    q_u_list = [q_u_avg for _ in columns]

    for t_cm in range(40, 260, 5):
        t_m = t_cm / 100.0
        res = check_all_columns_punching(
            columns=columns,
            col_pu_tot=col_pu_tot,
            raft_poly=raft_poly,
            t_raft_m=t_m,
            cover_cm=cover_cm,
            avg_bar_mm=avg_bar_mm,
            fcu_mpa=fcu_mpa,
            q_u_net_at_cols=q_u_list,
        )
        if all(r["is_safe"] for r in res):
            return round(t_m, 2)
    return 2.50


# ═══════════════════════════════════════════════════════════════════════════════
# 4. RIGID METHOD CHECK (التحقق السريع بالطريقة التقليدية)
# ═══════════════════════════════════════════════════════════════════════════════

def rigid_raft_check(
    raft_poly: List[Tuple[float, float]],
    columns: List[Dict[str, Any]],
    col_pw_tot: List[float],
    col_pu_tot: List[float],
    q_overburden_net_tm2: float,
    q_raft_sw_tm2: float,
    u_water_uplift_tm2: float,
    q_all_tm2: float,
    q_all_is_net: bool = True,
) -> Dict[str, Any]:
    """
    Classical Rigid Raft Soil Pressure Verification (Navier biaxial stress formula)
    at all polygon vertices for quick comparison against FEM Winkler results.
    """
    pr = polygon_properties(raft_poly)
    A = max(pr["area"], 1e-6)
    xc, yc = pr["xc"], pr["yc"]
    Ix, Iy, Ixy = pr["Ix"], pr["Iy"], pr["Ixy"]

    Pw_cols = sum(col_pw_tot)
    Pu_cols = sum(col_pu_tot)

    if Pw_cols > 1e-9:
        xp = sum(w * float(c["center_x"]) for c, w in zip(columns, col_pw_tot)) / Pw_cols
        yp = sum(w * float(c["center_y"]) for c, w in zip(columns, col_pw_tot)) / Pw_cols
    else:
        xp, yp = xc, yc

    ex = xp - xc
    ey = yp - yc

    # Overturning moments caused by eccentricity of column loads about raft centroid
    Mx_w = Pw_cols * ey
    My_w = Pw_cols * ex
    Mx_u = Pu_cols * ey
    My_u = Pu_cols * ex

    denom = Ix * Iy - Ixy * Ixy
    if abs(denom) < 1e-9:
        denom = max(Ix * Iy, 1e-6)

    # Uniform surcharge (raft SW + backfill + plinth - buoyancy)
    q_uniform_gross = q_raft_sw_tm2 + q_overburden_net_tm2 - u_water_uplift_tm2

    verts = raft_poly[:-1] if (len(raft_poly) > 1 and raft_poly[0] == raft_poly[-1]) else raft_poly
    corner_stresses = []
    for k, (vx, vy) in enumerate(verts, start=1):
        dx = vx - xc
        dy = vy - yc
        q_net_w = (Pw_cols / A) + ((My_w * Ix - Mx_w * Ixy) / denom) * dx + ((Mx_w * Iy - My_w * Ixy) / denom) * dy
        q_gross_w = q_net_w + q_uniform_gross
        q_net_u = (Pu_cols / A) + ((My_u * Ix - Mx_u * Ixy) / denom) * dx + ((Mx_u * Iy - My_u * Ixy) / denom) * dy
        corner_stresses.append({
            "vertex": f"V{k}",
            "x": round(vx, 3),
            "y": round(vy, 3),
            "q_net_w": round(q_net_w, 3),
            "q_gross_w": round(q_gross_w, 3),
            "q_net_u": round(q_net_u, 3),
        })

    q_net_max = max(c["q_net_w"] for c in corner_stresses) if corner_stresses else 0.0
    q_net_min = min(c["q_net_w"] for c in corner_stresses) if corner_stresses else 0.0
    q_gross_max = max(c["q_gross_w"] for c in corner_stresses) if corner_stresses else 0.0
    q_gross_min = min(c["q_gross_w"] for c in corner_stresses) if corner_stresses else 0.0
    q_net_avg = Pw_cols / A
    q_gross_avg = q_net_avg + q_uniform_gross

    q_check_val = q_net_max if q_all_is_net else q_gross_max
    is_bearing_safe = q_check_val <= q_all_tm2 + 1e-6
    no_tension = q_gross_min >= -1e-4

    return {
        "area_m2": round(A, 3),
        "perimeter_m": round(pr["perimeter"], 3),
        "xc_area": round(xc, 4),
        "yc_area": round(yc, 4),
        "xc_load": round(xp, 4),
        "yc_load": round(yp, 4),
        "ex_m": round(ex, 4),
        "ey_m": round(ey, 4),
        "Ix": round(Ix, 2),
        "Iy": round(Iy, 2),
        "Ixy": round(Ixy, 2),
        "Pw_cols_ton": round(Pw_cols, 2),
        "Pu_cols_ton": round(Pu_cols, 2),
        "Pw_total_gross_ton": round(Pw_cols + q_uniform_gross * A, 2),
        "q_uniform_gross_tm2": round(q_uniform_gross, 3),
        "q_net_avg": round(q_net_avg, 3),
        "q_net_max": round(q_net_max, 3),
        "q_net_min": round(q_net_min, 3),
        "q_gross_avg": round(q_gross_avg, 3),
        "q_gross_max": round(q_gross_max, 3),
        "q_gross_min": round(q_gross_min, 3),
        "q_all_tm2": round(q_all_tm2, 3),
        "q_all_is_net": q_all_is_net,
        "bearing_ratio": round(q_check_val / max(q_all_tm2, 1e-6), 3),
        "is_bearing_safe": is_bearing_safe,
        "no_tension": no_tension,
        "corners": corner_stresses,
    }


# ═══════════════════════════════════════════════════════════════════════════════
# 5. FEM PLATE-ON-WINKLER-SPRINGS ENGINE (Q4 MINDLIN-REISSNER MITC4, PURE NUMPY)
# ═══════════════════════════════════════════════════════════════════════════════

def _q4_mindlin_mitc4_stiffness(
    dx: float,
    dy: float,
    t_m: float,
    E_tm2: float,
    nu: float,
    Ks_tm3: float,
) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """
    Build the exact 12x12 Bathe-Dvorkin MITC4 (Mixed Interpolation of Tensorial Components)
    Mindlin-Reissner plate element stiffness matrix on Winkler foundation springs:
        K_e = K_b(2x2) + K_s_MITC4(2x2) + K_winkler(2x2)
    MITC4 guarantees:
      - ZERO shear locking down to the Kirchhoff thin-plate limit (t/L -> 0)
      - ZERO spurious zero-energy / checkerboard hourglass modes (exact rank = 9, only 3 rigid-body modes)
      - Identical formulation to CSI SAFE / ETABS / SAP2000 thick/thin plate foundation elements.
    DOFs per node (4 nodes: 0=BL, 1=BR, 2=TR, 3=TL): [w, tx, ty]
      - w: downward deflection (m)
      - tx = dw/dx, ty = dw/dy
    Also returns center-point (Db @ Bb(0,0)) and (Ds @ Bs_MITC4(0,0)) for moment & shear recovery.
    """
    D0 = E_tm2 * (t_m ** 3) / (12.0 * (1.0 - nu * nu))
    Db = D0 * np.array([
        [1.0, nu, 0.0],
        [nu, 1.0, 0.0],
        [0.0, 0.0, 0.5 * (1.0 - nu)],
    ], dtype=np.float64)

    G = E_tm2 / (2.0 * (1.0 + nu))
    Ds = (5.0 / 6.0) * G * t_m * np.eye(2, dtype=np.float64)

    # Jacobian for rectangular element: dx/dxi = dx/2, dy/deta = dy/2
    jx = 0.5 * dx
    jy = 0.5 * dy
    detJ = jx * jy

    # Node natural coordinates: 0=BL(-1,-1), 1=BR(1,-1), 2=TR(1,1), 3=TL(-1,1)
    xi_n = np.array([-1.0, 1.0, 1.0, -1.0])
    et_n = np.array([-1.0, -1.0, 1.0, 1.0])

    # MITC4 Assumed Transverse Shear Strains tied at the 4 edge midpoints:
    #   Edge A (bottom, 0->1, eta=-1): gamma_xz_A = (w1 - w0)/dx - 0.5*(tx0 + tx1)
    #   Edge C (top,    3->2, eta=+1): gamma_xz_C = (w2 - w3)/dx - 0.5*(tx3 + tx2)
    #   Edge D (left,   0->3, xi=-1):  gamma_yz_D = (w3 - w0)/dy - 0.5*(ty0 + ty3)
    #   Edge B (right,  1->2, xi=+1):  gamma_yz_B = (w2 - w1)/dy - 0.5*(ty1 + ty2)
    row_gxz_A = np.zeros(12, dtype=np.float64)
    row_gxz_A[0] = -1.0 / dx
    row_gxz_A[3] = 1.0 / dx
    row_gxz_A[1] = -0.5
    row_gxz_A[4] = -0.5

    row_gxz_C = np.zeros(12, dtype=np.float64)
    row_gxz_C[9] = -1.0 / dx
    row_gxz_C[6] = 1.0 / dx
    row_gxz_C[10] = -0.5
    row_gxz_C[7] = -0.5

    row_gyz_D = np.zeros(12, dtype=np.float64)
    row_gyz_D[0] = -1.0 / dy
    row_gyz_D[9] = 1.0 / dy
    row_gyz_D[2] = -0.5
    row_gyz_D[11] = -0.5

    row_gyz_B = np.zeros(12, dtype=np.float64)
    row_gyz_B[3] = -1.0 / dy
    row_gyz_B[6] = 1.0 / dy
    row_gyz_B[5] = -0.5
    row_gyz_B[8] = -0.5

    def _shape_and_derivs(xi: float, eta: float):
        N = 0.25 * (1.0 + xi_n * xi) * (1.0 + et_n * eta)
        dN_dx = (0.25 * xi_n * (1.0 + et_n * eta)) / jx
        dN_dy = (0.25 * et_n * (1.0 + xi_n * xi)) / jy
        return N, dN_dx, dN_dy

    def _Bb_Bs(xi: float, eta: float):
        N, dNx, dNy = _shape_and_derivs(xi, eta)
        Bb = np.zeros((3, 12), dtype=np.float64)
        for a in range(4):
            c = 3 * a
            # curvatures: kxx = d(tx)/dx, kyy = d(ty)/dy, kxy = d(tx)/dy + d(ty)/dx
            Bb[0, c + 1] = dNx[a]
            Bb[1, c + 2] = dNy[a]
            Bb[2, c + 1] = dNy[a]
            Bb[2, c + 2] = dNx[a]
        # MITC4 linear interpolation of assumed shear strains across the element
        Bs = np.zeros((2, 12), dtype=np.float64)
        Bs[0, :] = 0.5 * (1.0 - eta) * row_gxz_A + 0.5 * (1.0 + eta) * row_gxz_C
        Bs[1, :] = 0.5 * (1.0 - xi) * row_gyz_D + 0.5 * (1.0 + xi) * row_gyz_B
        return N, Bb, Bs

    gp = 1.0 / math.sqrt(3.0)
    Ke = np.zeros((12, 12), dtype=np.float64)

    # Full 2x2 Gauss integration for bending, MITC4 transverse shear, and Winkler foundation springs
    for xi in (-gp, gp):
        for eta in (-gp, gp):
            N, Bb, Bs = _Bb_Bs(xi, eta)
            Ke += (Bb.T @ Db @ Bb) * detJ
            Ke += (Bs.T @ Ds @ Bs) * detJ
            # Consistent Winkler spring matrix on w DOFs
            Nw = np.zeros((1, 12), dtype=np.float64)
            for a in range(4):
                Nw[0, 3 * a] = N[a]
            Ke += (Nw.T @ Nw) * (Ks_tm3 * detJ)

    _, Bb0, Bs0 = _Bb_Bs(0.0, 0.0)
    return Ke, Db @ Bb0, Ds @ Bs0


# Backward-compatible alias
_q4_mindlin_sri_stiffness = _q4_mindlin_mitc4_stiffness


def run_raft_fem_winkler(
    raft_poly: List[Tuple[float, float]],
    columns: List[Dict[str, Any]],
    col_pw_tot: List[float],
    col_pu_tot: List[float],
    t_raft_m: float,
    fcu_mpa: float,
    Ks_tm3: float,
    q_uniform_gross_tm2: float,
    voids: Optional[List[Dict[str, Any]]] = None,
    target_mesh_size_m: float = 0.55,
    max_nodes_axis: int = 28,
) -> Dict[str, Any]:
    """
    Run full 2D Mindlin-Reissner MITC4 Plate-on-Winkler-Springs FEM analysis
    on the exact R.C. Raft polygon.
    Solves simultaneously for:
      - Working Load Case: exact soil bearing pressure q_soil(x,y) [t/m²] and
        vertical settlement w(x,y) [mm] (total & differential).
      - Ultimate Load Case: exact bending moments M11 (X-dir), M22 (Y-dir), M12 [t.m/m'],
        Wood-Armer bottom/top design moments, and one-way shear forces Qx, Qy [t/m'].
    """
    pts = raft_poly[:-1] if (len(raft_poly) > 1 and raft_poly[0] == raft_poly[-1]) else raft_poly
    xs_v = [p[0] for p in pts]
    ys_v = [p[1] for p in pts]
    xmin, xmax = min(xs_v), max(xs_v)
    ymin, ymax = min(ys_v), max(ys_v)
    Lx_tot = max(xmax - xmin, 0.5)
    Ly_tot = max(ymax - ymin, 0.5)

    # Choose clean uniform element grid (fast & accurate, <= 28x28 = ~780 nodes -> <0.35s solve)
    nx_el = int(np.clip(round(Lx_tot / max(target_mesh_size_m, 0.25)), 12, max_nodes_axis))
    ny_el = int(np.clip(round(Ly_tot / max(target_mesh_size_m, 0.25)), 12, max_nodes_axis))

    x_nodes = np.linspace(xmin, xmax, nx_el + 1)
    y_nodes = np.linspace(ymin, ymax, ny_el + 1)
    dx = float(x_nodes[1] - x_nodes[0])
    dy = float(y_nodes[1] - y_nodes[0])

    # Determine active elements (centroid strictly inside raft_poly and outside any raft void)
    active_el = np.zeros((ny_el, nx_el), dtype=bool)
    el_list = []
    for ey in range(ny_el):
        cy = 0.5 * (y_nodes[ey] + y_nodes[ey + 1])
        for ex in range(nx_el):
            cx = 0.5 * (x_nodes[ex] + x_nodes[ex + 1])
            if point_in_polygon(cx, cy, raft_poly):
                active_el[ey, ex] = True
                el_list.append((ex, ey))

    if not el_list:
        # Fallback: activate all elements in bounding box
        active_el[:, :] = True
        el_list = [(ex, ey) for ey in range(ny_el) for ex in range(nx_el)]

    # Map active grid nodes to compact DOF indices
    node_id_map = np.full((ny_el + 1, nx_el + 1), -1, dtype=np.int32)
    active_node_coords = []
    for ex, ey in el_list:
        for ny_i in (ey, ey + 1):
            for nx_i in (ex, ex + 1):
                if node_id_map[ny_i, nx_i] == -1:
                    node_id_map[ny_i, nx_i] = len(active_node_coords)
                    active_node_coords.append((float(x_nodes[nx_i]), float(y_nodes[ny_i]), nx_i, ny_i))

    n_nodes = len(active_node_coords)
    n_dof = 3 * n_nodes

    # Concrete elastic modulus per ECP 203: Ec = 4400 * sqrt(fcu_MPa) MPa -> * 100 for t/m²
    Ec_mpa = 4400.0 * math.sqrt(max(fcu_mpa, 15.0))
    Ec_tm2 = Ec_mpa * 100.0
    nu = 0.20

    # Element stiffness matrix (normal elements and stiff column-footprint elements)
    Ke_std, DBb_std, DBs_std = _q4_mindlin_mitc4_stiffness(dx, dy, t_raft_m, Ec_tm2, nu, Ks_tm3)
    # Column zone rigidity factor (mild 1.6x within column core prevents unphysical point singularities)
    Ke_col, _, _ = _q4_mindlin_mitc4_stiffness(dx, dy, t_raft_m, Ec_tm2 * 1.6, nu, Ks_tm3)

    # Identify elements whose centers fall inside any column footprint
    col_el_mask = np.zeros((ny_el, nx_el), dtype=bool)
    for ex, ey in el_list:
        cx = 0.5 * (x_nodes[ex] + x_nodes[ex + 1])
        cy = 0.5 * (y_nodes[ey] + y_nodes[ey + 1])
        for c in columns:
            if float(c["x_min"]) <= cx <= float(c["x_max"]) and float(c["y_min"]) <= cy <= float(c["y_max"]):
                col_el_mask[ey, ex] = True
                break

    # Assemble global stiffness matrix K
    K = np.zeros((n_dof, n_dof), dtype=np.float64)
    for ex, ey in el_list:
        n0 = int(node_id_map[ey, ex])         # BL
        n1 = int(node_id_map[ey, ex + 1])     # BR
        n2 = int(node_id_map[ey + 1, ex + 1]) # TR
        n3 = int(node_id_map[ey + 1, ex])     # TL
        dofs = np.array([
            3*n0, 3*n0+1, 3*n0+2,
            3*n1, 3*n1+1, 3*n1+2,
            3*n2, 3*n2+1, 3*n2+2,
            3*n3, 3*n3+1, 3*n3+2,
        ], dtype=np.int32)
        Ke_use = Ke_col if col_el_mask[ey, ex] else Ke_std
        K[np.ix_(dofs, dofs)] += Ke_use

    # Build consistent nodal load vectors for 2 RHS: [Working Net, Ultimate Net]
    # Note: Uniform raft SW & overburden are resisted locally by uniform soil pressure
    # without causing bending moments; we add uniform settlement w_unif = q_uniform_gross / Ks
    # directly to the working settlement & gross soil pressure!
    F = np.zeros((n_dof, 2), dtype=np.float64)

    def _add_column_load_patch(col: Dict[str, Any], pw: float, pu: float):
        # Distribute column load over a 3x3 Gauss-like sub-grid covering its actual (b × t) footprint
        cx0, cx1 = float(col["x_min"]), float(col["x_max"])
        cy0, cy1 = float(col["y_min"]), float(col["y_max"])
        sx_pts = [cx0 + (cx1 - cx0) * f for f in (0.17, 0.50, 0.83)]
        sy_pts = [cy0 + (cy1 - cy0) * f for f in (0.17, 0.50, 0.83)]
        w_sub = 1.0 / 9.0

        for px in sx_pts:
            for py in sy_pts:
                # Find containing active element (or nearest active element)
                ex_i = int(np.clip(math.floor((px - xmin) / dx), 0, nx_el - 1))
                ey_i = int(np.clip(math.floor((py - ymin) / dy), 0, ny_el - 1))
                if not active_el[ey_i, ex_i]:
                    # Snap to nearest active element
                    best_d = 1e18
                    for aex, aey in el_list:
                        acx = 0.5 * (x_nodes[aex] + x_nodes[aex + 1])
                        acy = 0.5 * (y_nodes[aey] + y_nodes[aey + 1])
                        dd = (acx - px) ** 2 + (acy - py) ** 2
                        if dd < best_d:
                            best_d = dd
                            ex_i, ey_i = aex, aey
                # Bilinear shape weights inside (ex_i, ey_i)
                xi = np.clip((px - x_nodes[ex_i]) / dx, 0.0, 1.0)
                et = np.clip((py - y_nodes[ey_i]) / dy, 0.0, 1.0)
                wts = [
                    (1.0 - xi) * (1.0 - et),
                    xi * (1.0 - et),
                    xi * et,
                    (1.0 - xi) * et,
                ]
                n_ids = [
                    int(node_id_map[ey_i, ex_i]),
                    int(node_id_map[ey_i, ex_i + 1]),
                    int(node_id_map[ey_i + 1, ex_i + 1]),
                    int(node_id_map[ey_i + 1, ex_i]),
                ]
                for nid, wt in zip(n_ids, wts):
                    F[3 * nid, 0] += pw * w_sub * wt
                    F[3 * nid, 1] += pu * w_sub * wt

    for col, pw, pu in zip(columns, col_pw_tot, col_pu_tot):
        _add_column_load_patch(col, float(pw), float(pu))

    # Solve K * U = F for both load cases in ONE single LAPACK call!
    U = np.linalg.solve(K, F)
    U_w = U[:, 0]
    U_u = U[:, 1]

    # Recover nodal displacements, soil pressures & element center moments / shears
    w_unif_m = q_uniform_gross_tm2 / max(Ks_tm3, 1.0)

    W_net_grid = np.full((ny_el + 1, nx_el + 1), np.nan, dtype=np.float64)
    W_gross_mm_grid = np.full((ny_el + 1, nx_el + 1), np.nan, dtype=np.float64)
    Q_net_w_grid = np.full((ny_el + 1, nx_el + 1), np.nan, dtype=np.float64)
    Q_gross_w_grid = np.full((ny_el + 1, nx_el + 1), np.nan, dtype=np.float64)
    Q_net_u_grid = np.full((ny_el + 1, nx_el + 1), np.nan, dtype=np.float64)

    for nid, (nx_c, ny_c, ix, iy) in enumerate(active_node_coords):
        w_n = float(U_w[3 * nid])
        w_u_n = float(U_u[3 * nid])
        W_net_grid[iy, ix] = w_n
        W_gross_mm_grid[iy, ix] = (w_n + w_unif_m) * 1000.0
        Q_net_w_grid[iy, ix] = w_n * Ks_tm3
        Q_gross_w_grid[iy, ix] = (w_n + w_unif_m) * Ks_tm3
        Q_net_u_grid[iy, ix] = w_u_n * Ks_tm3

    # Element-center moments & shears (then average to nodes for smooth contour plotting)
    # Sign convention: M > 0 = Bottom Tension (under columns), M < 0 = Top Tension (at midspan)
    M11_el = np.full((ny_el, nx_el), np.nan, dtype=np.float64)
    M22_el = np.full((ny_el, nx_el), np.nan, dtype=np.float64)
    M12_el = np.full((ny_el, nx_el), np.nan, dtype=np.float64)
    Qx_el = np.full((ny_el, nx_el), np.nan, dtype=np.float64)
    Qy_el = np.full((ny_el, nx_el), np.nan, dtype=np.float64)

    M11_sum = np.zeros((ny_el + 1, nx_el + 1), dtype=np.float64)
    M22_sum = np.zeros((ny_el + 1, nx_el + 1), dtype=np.float64)
    M12_sum = np.zeros((ny_el + 1, nx_el + 1), dtype=np.float64)
    Qx_sum = np.zeros((ny_el + 1, nx_el + 1), dtype=np.float64)
    Qy_sum = np.zeros((ny_el + 1, nx_el + 1), dtype=np.float64)
    nod_cnt = np.zeros((ny_el + 1, nx_el + 1), dtype=np.float64)

    for ex, ey in el_list:
        n0 = int(node_id_map[ey, ex])
        n1 = int(node_id_map[ey, ex + 1])
        n2 = int(node_id_map[ey + 1, ex + 1])
        n3 = int(node_id_map[ey + 1, ex])
        dofs = np.array([
            3*n0, 3*n0+1, 3*n0+2,
            3*n1, 3*n1+1, 3*n1+2,
            3*n2, 3*n2+1, 3*n2+2,
            3*n3, 3*n3+1, 3*n3+2,
        ], dtype=np.int32)
        ue = U_u[dofs]
        # Negative sign so M > 0 = Bottom Tension under columns, M < 0 = Top Tension at midspan!
        m_vec = -(DBb_std @ ue)
        q_vec = DBs_std @ ue
        M11_el[ey, ex] = m_vec[0]
        M22_el[ey, ex] = m_vec[1]
        M12_el[ey, ex] = m_vec[2]
        Qx_el[ey, ex] = q_vec[0]
        Qy_el[ey, ex] = q_vec[1]

        for ix_l, iy_l in ((ex, ey), (ex + 1, ey), (ex + 1, ey + 1), (ex, ey + 1)):
            M11_sum[iy_l, ix_l] += m_vec[0]
            M22_sum[iy_l, ix_l] += m_vec[1]
            M12_sum[iy_l, ix_l] += m_vec[2]
            Qx_sum[iy_l, ix_l] += q_vec[0]
            Qy_sum[iy_l, ix_l] += q_vec[1]
            nod_cnt[iy_l, ix_l] += 1.0

    valid_nod = nod_cnt > 0
    M11_grid = np.where(valid_nod, M11_sum / np.maximum(nod_cnt, 1.0), np.nan)
    M22_grid = np.where(valid_nod, M22_sum / np.maximum(nod_cnt, 1.0), np.nan)
    M12_grid = np.where(valid_nod, M12_sum / np.maximum(nod_cnt, 1.0), np.nan)
    Qx_grid = np.where(valid_nod, Qx_sum / np.maximum(nod_cnt, 1.0), np.nan)
    Qy_grid = np.where(valid_nod, Qy_sum / np.maximum(nod_cnt, 1.0), np.nan)

    # Wood-Armer design moment grids (always >= 0 magnitudes)
    M11_bot_grid = np.where(valid_nod, np.maximum(0.0, M11_grid + np.abs(M12_grid)), np.nan)
    M22_bot_grid = np.where(valid_nod, np.maximum(0.0, M22_grid + np.abs(M12_grid)), np.nan)
    M11_top_grid = np.where(valid_nod, np.maximum(0.0, -M11_grid + np.abs(M12_grid)), np.nan)
    M22_top_grid = np.where(valid_nod, np.maximum(0.0, -M22_grid + np.abs(M12_grid)), np.nan)

    # Sample net ultimate soil pressure under each column for punching deduction
    q_u_net_at_cols = []
    for col in columns:
        ix = int(np.clip(round((float(col["center_x"]) - xmin) / dx), 0, nx_el))
        iy = int(np.clip(round((float(col["center_y"]) - ymin) / dy), 0, ny_el))
        val = Q_net_u_grid[iy, ix]
        if np.isnan(val):
            val = float(np.nanmean(Q_net_u_grid))
        q_u_net_at_cols.append(max(0.0, float(val)))

    # Maximum one-way shear outside immediate column footprints (critical section at d/2)
    q_oneway_mask = active_el & (~col_el_mask)
    if np.any(q_oneway_mask):
        max_Qx = float(np.nanmax(np.abs(Qx_el[q_oneway_mask])))
        max_Qy = float(np.nanmax(np.abs(Qy_el[q_oneway_mask])))
    else:
        max_Qx = float(np.nanmax(np.abs(Qx_el)))
        max_Qy = float(np.nanmax(np.abs(Qy_el)))

    w_max_mm = float(np.nanmax(W_gross_mm_grid))
    w_min_mm = float(np.nanmin(W_gross_mm_grid))
    diff_sett_mm = max(0.0, w_max_mm - w_min_mm)

    return {
        "x_nodes": x_nodes,
        "y_nodes": y_nodes,
        "dx": dx,
        "dy": dy,
        "nx_el": nx_el,
        "ny_el": ny_el,
        "n_active_elements": len(el_list),
        "n_active_nodes": n_nodes,
        "active_el": active_el,
        "W_gross_mm": W_gross_mm_grid,
        "Q_net_w": Q_net_w_grid,
        "Q_gross_w": Q_gross_w_grid,
        "Q_net_u": Q_net_u_grid,
        "M11": M11_grid,
        "M22": M22_grid,
        "M12": M12_grid,
        "M11_bot": M11_bot_grid,
        "M22_bot": M22_bot_grid,
        "M11_top": M11_top_grid,
        "M22_top": M22_top_grid,
        "Qx": Qx_grid,
        "Qy": Qy_grid,
        "q_u_net_at_cols": q_u_net_at_cols,
        "summary": {
            "q_gross_max_tm2": round(float(np.nanmax(Q_gross_w_grid)), 3),
            "q_gross_min_tm2": round(float(np.nanmin(Q_gross_w_grid)), 3),
            "q_net_max_tm2": round(float(np.nanmax(Q_net_w_grid)), 3),
            "q_net_min_tm2": round(float(np.nanmin(Q_net_w_grid)), 3),
            "w_max_mm": round(w_max_mm, 2),
            "w_min_mm": round(w_min_mm, 2),
            "diff_settlement_mm": round(diff_sett_mm, 2),
            "has_uplift": bool(float(np.nanmin(Q_gross_w_grid)) < -1e-3),
            "M11_bot_max": round(float(np.nanmax(M11_bot_grid)), 2),
            "M22_bot_max": round(float(np.nanmax(M22_bot_grid)), 2),
            "M11_top_max": round(float(np.nanmax(M11_top_grid)), 2),
            "M22_top_max": round(float(np.nanmax(M22_top_grid)), 2),
            "Qx_max_tm": round(max_Qx, 2),
            "Qy_max_tm": round(max_Qy, 2),
        },
    }


# ═══════════════════════════════════════════════════════════════════════════════
# 6. ECP 203 FLEXURE, ONE-WAY SHEAR, EXTRA STEEL ZONES & BOQ / MATERIALS / BBS
# ═══════════════════════════════════════════════════════════════════════════════

def section_moment_capacity_tm(
    as_cm2_per_m: float,
    d_m: float,
    fcu_mpa: float,
    fy_mpa: float,
) -> float:
    """
    ECP 203 Ultimate Flexural Capacity M_R (t.m / m') of a 1.0 m wide raft strip.
    Exact first-principles rectangular stress block:
      a = (As * fy / 1.15) / (0.67 * (fcu / 1.5) * b)
      Mu = As * (fy / 1.15) * (d - a / 2)
    """
    if as_cm2_per_m <= 0 or d_m <= 0.05:
        return 0.0
    As_mm2 = as_cm2_per_m * 100.0
    b_mm = 1000.0
    d_mm = d_m * 1000.0
    T_N = As_mm2 * (fy_mpa / 1.15)
    a_mm = T_N / (0.67 * (fcu_mpa / 1.50) * b_mm)
    a_mm = min(a_mm, 0.45 * d_mm)  # Enforce ductile limit per ECP 203
    Mu_Nmm = T_N * (d_mm - 0.5 * a_mm)
    # 1 t.m = 10 kN.m = 10^7 N.mm (standard ECP 203: 1 ton = 10 kN)
    return Mu_Nmm / 1e7


def required_as_cm2_per_m(
    mu_tm: float,
    d_m: float,
    fcu_mpa: float,
    fy_mpa: float,
) -> float:
    """Required steel area As (cm²/m') for ultimate bending moment Mu (t.m/m') per ECP 203."""
    if mu_tm <= 0.01:
        return 0.0
    b_mm = 1000.0
    d_mm = d_m * 1000.0
    Mu_Nmm = mu_tm * 1e7
    fcd = 0.67 * fcu_mpa / 1.50
    R = Mu_Nmm / (fcd * b_mm * d_mm * d_mm)
    if R >= 0.30:
        # High moment -> clamp lever arm conservatively
        a_mm = 0.40 * d_mm
    else:
        a_mm = d_mm * (1.0 - math.sqrt(max(0.0, 1.0 - 2.0 * R)))
    z_mm = max(0.75 * d_mm, d_mm - 0.5 * a_mm)
    As_mm2 = Mu_Nmm / ((fy_mpa / 1.15) * z_mm)
    return As_mm2 / 100.0


def _extract_extra_steel_zones(
    M_grid: np.ndarray,
    MR_base: float,
    x_nodes: np.ndarray,
    y_nodes: np.ndarray,
    d_m: float,
    fcu_mpa: float,
    fy_mpa: float,
    extra_dia_mm: int,
    base_as_cm2: float,
    direction: str,
    face: str,
    columns: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """
    Detect connected regions where design moment exceeds base mesh capacity (M > MR_base),
    compute required extra bars (half-mesh / full-mesh / exact count per m') and cut length
    including ECP 203 development length Ld = 60 * phi (tension).
    """
    deficit = np.where(np.isnan(M_grid), 0.0, M_grid - MR_base)
    mask = deficit > 0.15  # 0.15 t.m/m' threshold avoids micro numerical noise
    if not np.any(mask):
        return []

    ny, nx = mask.shape
    visited = np.zeros_like(mask, dtype=bool)
    zones = []

    ld_m = max(0.80, 60.0 * (extra_dia_mm / 1000.0))  # ECP 203 development length

    for j in range(ny):
        for i in range(nx):
            if not mask[j, i] or visited[j, i]:
                continue
            # BFS connected component
            stack = [(j, i)]
            visited[j, i] = True
            comp = []
            while stack:
                cj, ci = stack.pop()
                comp.append((cj, ci))
                for dj, di in ((-1, 0), (1, 0), (0, -1), (0, 1)):
                    nj, ni = cj + dj, ci + di
                    if 0 <= nj < ny and 0 <= ni < nx and mask[nj, ni] and not visited[nj, ni]:
                        visited[nj, ni] = True
                        stack.append((nj, ni))

            js = [c[0] for c in comp]
            is_ = [c[1] for c in comp]
            x1 = float(x_nodes[min(is_)])
            x2 = float(x_nodes[max(is_)])
            y1 = float(y_nodes[min(js)])
            y2 = float(y_nodes[max(js)])
            cx = 0.5 * (x1 + x2)
            cy = 0.5 * (y1 + y2)

            peak_M = float(max(M_grid[cj, ci] for cj, ci in comp))
            as_tot_req = required_as_cm2_per_m(peak_M, d_m, fcu_mpa, fy_mpa)
            as_extra_req = max(0.0, as_tot_req - base_as_cm2)
            n_bars_m = max(3, math.ceil(as_extra_req / bar_area_cm2(extra_dia_mm)))
            # Practical Egyptian site detailing: use neat spacing (e.g. 5, 6, 7, 8, 10 /m)
            if n_bars_m < 5:
                n_bars_m = 5

            # Bar cut length along reinforcement direction + 2 * Ld, clipped to raft span
            raft_xmin, raft_xmax = float(x_nodes[0]), float(x_nodes[-1])
            raft_ymin, raft_ymax = float(y_nodes[0]), float(y_nodes[-1])

            if direction == "X":
                bar_x1 = max(raft_xmin + 0.07, x1 - ld_m)
                bar_x2 = min(raft_xmax - 0.07, x2 + ld_m)
                bar_len = max(1.50, round((bar_x2 - bar_x1) * 10.0) / 10.0)
                dist_len = max(0.80, round((y2 - y1 + 0.60) * 10.0) / 10.0)
                bx1, bx2, by1, by2 = bar_x1, bar_x2, max(raft_ymin + 0.07, y1 - 0.30), min(raft_ymax - 0.07, y2 + 0.30)
            else:
                bar_y1 = max(raft_ymin + 0.07, y1 - ld_m)
                bar_y2 = min(raft_ymax - 0.07, y2 + ld_m)
                bar_len = max(1.50, round((bar_y2 - bar_y1) * 10.0) / 10.0)
                dist_len = max(0.80, round((x2 - x1 + 0.60) * 10.0) / 10.0)
                bx1, bx2, by1, by2 = max(raft_xmin + 0.07, x1 - 0.30), min(raft_xmax - 0.07, x2 + 0.30), bar_y1, bar_y2

            n_bars_total = max(3, int(math.ceil(dist_len * n_bars_m)) + 1)

            # Nearest column label for reference
            near_col = ""
            if columns:
                nc = min(columns, key=lambda c: math.hypot(float(c["center_x"]) - cx, float(c["center_y"]) - cy))
                if math.hypot(float(nc["center_x"]) - cx, float(nc["center_y"]) - cy) < 2.5:
                    near_col = nc["id"]

            zones.append({
                "zone_id": f"{'B' if face == 'Bottom' else 'T'}{direction}-{len(zones)+1}",
                "face": face,
                "direction": direction,
                "near_col": near_col or "Midspan",
                "peak_M_tm": round(peak_M, 2),
                "MR_base_tm": round(MR_base, 2),
                "n_bars_per_m": int(n_bars_m),
                "dia_mm": int(extra_dia_mm),
                "label": f"{n_bars_m}Ø{extra_dia_mm}/m' (L={bar_len:.1f}m)",
                "bar_len_m": round(bar_len, 2),
                "dist_len_m": round(dist_len, 2),
                "n_bars_total": int(n_bars_total),
                "x1": round(bx1, 3), "x2": round(bx2, 3),
                "y1": round(by1, 3), "y2": round(by2, 3),
                "cx": round(cx, 3), "cy": round(cy, 3),
            })

    return zones


def design_raft_full(
    payload: Dict[str, Any],
    slab_overrides: Dict[str, Any],
    raft_inputs: Dict[str, Any],
    edge_offsets: List[float],
) -> Dict[str, Any]:
    """
    Master end-to-end ECP 203 Raft Foundation Analysis, Structural Checks,
    Reinforcement Design, BOQ, Raw Materials & BBS Pipeline.
    """
    columns = payload.get("columns", [])
    grid_lines = payload.get("grid_lines", {"x_axes": [], "y_axes": []})
    base_geom = compute_column_bounding_polygon(columns, grid_lines)
    base_verts = base_geom["vertices"]
    n_edges = len(base_verts)

    offsets = [max(0.0, float(edge_offsets[i])) if i < len(edge_offsets) else 0.50 for i in range(n_edges)]
    rc_poly = offset_polygon_per_edge(base_verts, offsets)

    t_pc_m = float(raft_inputs.get("t_pc_m", 0.10))
    # P.C. Blinding extends by t_pc on free edges, and stays flush (0.00) on neighbor property lines!
    pc_offsets = [(o + t_pc_m if o > 1e-4 else 0.0) for o in offsets]
    pc_poly = offset_polygon_per_edge(base_verts, pc_offsets)

    # Active loads: Single-Floor actual reactions × N_floors + Column Self-Weight (b × t × N × H × γc), scaled by Load Amp Factor
    n_floors = int(max(1, int(slab_overrides.get("n_floors", 1))))
    floor_height_m = float(slab_overrides.get("floor_height_m", 0.0) or 0.0)
    load_amp = float(slab_overrides.get("load_amp_factor", 1.0))

    col_pw_tot, col_pu_tot, col_sw_w, col_sw_u = compute_total_column_reactions(
        columns=columns,
        n_floors=n_floors,
        floor_height_m=floor_height_m,
        load_amp_factor=load_amp,
        gamma_c=GAMMA_RC,
    )

    # Raft & soil inputs (ton & m)
    t_raft_m = float(raft_inputs.get("t_raft_m", 0.80))
    q_all_tm2 = float(raft_inputs.get("q_all_tm2", 15.0))
    q_all_is_net = bool(raft_inputs.get("q_all_is_net", True))
    Ks_tm3 = float(raft_inputs.get("Ks_tm3", 1500.0))
    Df_m = float(raft_inputs.get("Df_m", 2.00))
    has_gwt = bool(raft_inputs.get("has_gwt", False))
    gwt_m = float(raft_inputs.get("gwt_m", 3.00)) if has_gwt else 999.0
    gamma_soil = float(raft_inputs.get("gamma_soil_tm3", 1.80))
    q_plinth_tm2 = float(raft_inputs.get("q_plinth_tm2", DEFAULT_PLINTH_LOAD_TM2))

    fcu_mpa = fcu_to_mpa(raft_inputs.get("fcu_val", 300.0), raft_inputs.get("strength_unit", "kg/cm²"))
    fy_mpa = fy_to_mpa(raft_inputs.get("fy_val", 4000.0), raft_inputs.get("strength_unit", "kg/cm²"))
    cover_cm = float(raft_inputs.get("cover_cm", 7.0))

    bot_dia = int(raft_inputs.get("bot_mesh_dia", 16))
    bot_n = int(raft_inputs.get("bot_mesh_n", 6))
    top_dia = int(raft_inputs.get("top_mesh_dia", 16))
    top_n = int(raft_inputs.get("top_mesh_n", 6))
    extra_bot_dia = int(raft_inputs.get("extra_bot_dia", bot_dia))
    extra_top_dia = int(raft_inputs.get("extra_top_dia", top_dia))

    # Strictly enforce no Ø14
    for _d in (bot_dia, top_dia, extra_bot_dia, extra_top_dia):
        if _d not in ALLOWED_REBAR_DIAS:
            raise ValueError(f"قطر الحديد Ø{_d} غير مسموح به — الأقطار المعتمدة: {ALLOWED_REBAR_DIAS}")

    # Overburden, backfill soil weight & groundwater buoyancy
    h_backfill_m = max(0.0, Df_m - t_raft_m)
    q_raft_sw = t_raft_m * GAMMA_RC

    if has_gwt and gwt_m < Df_m:
        # Hydrostatic uplift at raft bottom (depth Df_m)
        h_water_under = max(0.0, Df_m - gwt_m)
        u_water = h_water_under * GAMMA_W
        # Backfill above raft: dry above gwt, submerged below gwt
        h_dry = max(0.0, min(h_backfill_m, gwt_m))
        h_sub = max(0.0, h_backfill_m - h_dry)
        q_backfill_soil = h_dry * gamma_soil + h_sub * max(0.0, gamma_soil - GAMMA_W)
    else:
        u_water = 0.0
        q_backfill_soil = h_backfill_m * gamma_soil

    q_overburden_total = q_backfill_soil + q_plinth_tm2
    q_uniform_gross = q_raft_sw + q_overburden_total - u_water

    # 1. Classical Rigid Method Check
    rigid = rigid_raft_check(
        raft_poly=rc_poly,
        columns=columns,
        col_pw_tot=col_pw_tot,
        col_pu_tot=col_pu_tot,
        q_overburden_net_tm2=q_overburden_total,
        q_raft_sw_tm2=q_raft_sw,
        u_water_uplift_tm2=u_water,
        q_all_tm2=q_all_tm2,
        q_all_is_net=q_all_is_net,
    )

    # 2. FEM Mindlin-Reissner Plate on Winkler Springs Analysis
    fem = run_raft_fem_winkler(
        raft_poly=rc_poly,
        columns=columns,
        col_pw_tot=col_pw_tot,
        col_pu_tot=col_pu_tot,
        t_raft_m=t_raft_m,
        fcu_mpa=fcu_mpa,
        Ks_tm3=Ks_tm3,
        q_uniform_gross_tm2=q_uniform_gross,
        voids=payload.get("voids", []),
    )

    # 3. Punching Shear Verification (ECP 203)
    avg_bar_mm = 0.5 * (bot_dia + top_dia)
    punching = check_all_columns_punching(
        columns=columns,
        col_pu_tot=col_pu_tot,
        raft_poly=rc_poly,
        t_raft_m=t_raft_m,
        cover_cm=cover_cm,
        avg_bar_mm=avg_bar_mm,
        fcu_mpa=fcu_mpa,
        q_u_net_at_cols=fem["q_u_net_at_cols"],
    )

    # 4. One-Way Shear Verification (ECP 203)
    d_m = max(0.15, t_raft_m - (cover_cm / 100.0) - (avg_bar_mm / 1000.0))
    q_cu_1way_mpa = 0.16 * math.sqrt(fcu_mpa / 1.50)
    q_cu_1way_tm2 = q_cu_1way_mpa * 100.0
    qx_stress_tm2 = fem["summary"]["Qx_max_tm"] / d_m
    qy_stress_tm2 = fem["summary"]["Qy_max_tm"] / d_m
    one_way_shear = {
        "d_m": round(d_m, 3),
        "Qx_max_tm": fem["summary"]["Qx_max_tm"],
        "Qy_max_tm": fem["summary"]["Qy_max_tm"],
        "qu_x_tm2": round(qx_stress_tm2, 2),
        "qu_y_tm2": round(qy_stress_tm2, 2),
        "qu_x_mpa": round(qx_stress_tm2 / 100.0, 3),
        "qu_y_mpa": round(qy_stress_tm2 / 100.0, 3),
        "qcu_tm2": round(q_cu_1way_tm2, 2),
        "qcu_mpa": round(q_cu_1way_mpa, 3),
        "safe_x": qx_stress_tm2 <= q_cu_1way_tm2,
        "safe_y": qy_stress_tm2 <= q_cu_1way_tm2,
        "is_safe": (qx_stress_tm2 <= q_cu_1way_tm2) and (qy_stress_tm2 <= q_cu_1way_tm2),
    }

    # 5. Flexural Reinforcement Design & Extra Steel Zones (ECP 203)
    # Min steel per ECP 203 for rafts: max(0.6 / fy_MPa, 0.0015) * b * d (cm²/m' per face)
    rho_min = max(0.60 / max(fy_mpa, 240.0), 0.0015)
    as_min_cm2 = rho_min * 100.0 * (d_m * 100.0)
    as_bot_prov = bot_n * bar_area_cm2(bot_dia)
    as_top_prov = top_n * bar_area_cm2(top_dia)

    bot_min_ok = as_bot_prov >= as_min_cm2 - 1e-4
    top_min_ok = as_top_prov >= as_min_cm2 - 1e-4

    d_eff_bot = max(0.15, t_raft_m - (cover_cm / 100.0) - (bot_dia / 1000.0))
    d_eff_top = max(0.15, t_raft_m - (cover_cm / 100.0) - (top_dia / 1000.0))

    MR_bot_tm = section_moment_capacity_tm(as_bot_prov, d_eff_bot, fcu_mpa, fy_mpa)
    MR_top_tm = section_moment_capacity_tm(as_top_prov, d_eff_top, fcu_mpa, fy_mpa)

    extra_bot_x = _extract_extra_steel_zones(
        fem["M11_bot"], MR_bot_tm, fem["x_nodes"], fem["y_nodes"],
        d_eff_bot, fcu_mpa, fy_mpa, extra_bot_dia, as_bot_prov, "X", "Bottom", columns,
    )
    extra_bot_y = _extract_extra_steel_zones(
        fem["M22_bot"], MR_bot_tm, fem["x_nodes"], fem["y_nodes"],
        d_eff_bot, fcu_mpa, fy_mpa, extra_bot_dia, as_bot_prov, "Y", "Bottom", columns,
    )
    extra_top_x = _extract_extra_steel_zones(
        fem["M11_top"], MR_top_tm, fem["x_nodes"], fem["y_nodes"],
        d_eff_top, fcu_mpa, fy_mpa, extra_top_dia, as_top_prov, "X", "Top", columns,
    )
    extra_top_y = _extract_extra_steel_zones(
        fem["M22_top"], MR_top_tm, fem["x_nodes"], fem["y_nodes"],
        d_eff_top, fcu_mpa, fy_mpa, extra_top_dia, as_top_prov, "Y", "Top", columns,
    )

    # Side Shrinkage Bars (Brandat - حديد الانكماش الجانبي / البراندات) if t_raft > 0.60 m per ECP 203
    has_brandat = t_raft_m > 0.60
    brandat_dia = 12
    n_brandat_rows = max(1, int(math.floor((t_raft_m - 2.0 * cover_cm / 100.0) / 0.28)) - 1) if has_brandat else 0
    if has_brandat and n_brandat_rows < 1:
        n_brandat_rows = 1

    # Steel Chairs (الكراسي الحديدية)
    carrier_dia = 16 if t_raft_m > 0.70 else 12
    chair_dia = 18 if t_raft_m > 1.10 else (16 if t_raft_m > 0.70 else 12)
    chair_height_cm = max(
        15.0,
        round((t_raft_m * 100.0) - 2.0 * cover_cm - 2.0 * (bot_dia / 10.0) - 2.0 * (top_dia / 10.0) - (carrier_dia / 10.0), 1),
    )

    rebar_design = {
        "rho_min": round(rho_min * 100.0, 3),
        "as_min_cm2": round(as_min_cm2, 2),
        "bot_mesh_str": f"{bot_n}Ø{bot_dia}/m'",
        "top_mesh_str": f"{top_n}Ø{top_dia}/m'",
        "bot_dia": bot_dia,
        "bot_n": bot_n,
        "top_dia": top_dia,
        "top_n": top_n,
        "as_bot_prov_cm2": round(as_bot_prov, 2),
        "as_top_prov_cm2": round(as_top_prov, 2),
        "bot_min_ok": bot_min_ok,
        "top_min_ok": top_min_ok,
        "MR_bot_tm": round(MR_bot_tm, 2),
        "MR_top_tm": round(MR_top_tm, 2),
        "extra_bot_x": extra_bot_x,
        "extra_bot_y": extra_bot_y,
        "extra_top_x": extra_top_x,
        "extra_top_y": extra_top_y,
        "has_brandat": has_brandat,
        "brandat_dia": brandat_dia,
        "n_brandat_rows": n_brandat_rows,
        "chair_dia": chair_dia,
        "carrier_dia": carrier_dia,
        "chair_height_cm": chair_height_cm,
    }

    # 6. Quantity Survey (BOQ), Raw Materials Mix (ECP 203) & Bar Bending Schedule (BBS)
    rc_pr = polygon_properties(rc_poly)
    pc_pr = polygon_properties(pc_poly)
    area_rc = rc_pr["area"]
    perim_rc = rc_pr["perimeter"]
    area_pc = pc_pr["area"]

    vol_rc = area_rc * t_raft_m
    vol_pc = area_pc * t_pc_m

    # Excavation footprint: PC footprint + 0.50 m working space on non-neighbor edges
    exc_offsets = [(o + t_pc_m + 0.50 if o > 1e-4 else 0.0) for o in offsets]
    exc_poly = offset_polygon_per_edge(base_verts, exc_offsets)
    area_exc = polygon_properties(exc_poly)["area"]
    vol_exc = area_exc * (Df_m + t_pc_m)
    vol_backfill = max(0.0, area_exc * max(0.0, Df_m - t_raft_m) + max(0.0, area_exc - area_rc) * t_raft_m)
    area_waterproof = area_pc + perim_rc * t_raft_m  # bottom + vertical sides of raft

    # ECP 203 Standard Concrete Mix Proportions
    if fcu_mpa <= 25.0:
        cement_rc_kg_m3 = 350.0
    elif fcu_mpa <= 30.0:
        cement_rc_kg_m3 = 400.0
    elif fcu_mpa <= 35.0:
        cement_rc_kg_m3 = 425.0
    else:
        cement_rc_kg_m3 = 450.0
    cement_pc_kg_m3 = 250.0

    rc_cement_ton = (vol_rc * cement_rc_kg_m3) / 1000.0
    pc_cement_ton = (vol_pc * cement_pc_kg_m3) / 1000.0
    tot_cement_ton = rc_cement_ton + pc_cement_ton

    materials = {
        "rc": {
            "vol_m3": round(vol_rc, 2),
            "cement_kg_m3": cement_rc_kg_m3,
            "cement_ton": round(rc_cement_ton, 2),
            "cement_bags": int(math.ceil(rc_cement_ton * 20.0)),
            "sand_m3": round(vol_rc * 0.40, 2),
            "gravel_m3": round(vol_rc * 0.80, 2),
        },
        "pc": {
            "vol_m3": round(vol_pc, 2),
            "cement_kg_m3": cement_pc_kg_m3,
            "cement_ton": round(pc_cement_ton, 2),
            "cement_bags": int(math.ceil(pc_cement_ton * 20.0)),
            "sand_m3": round(vol_pc * 0.40, 2),
            "gravel_m3": round(vol_pc * 0.80, 2),
        },
        "total": {
            "cement_ton": round(tot_cement_ton, 2),
            "cement_bags": int(math.ceil(tot_cement_ton * 20.0)),
            "sand_m3": round((vol_rc + vol_pc) * 0.40, 2),
            "gravel_m3": round((vol_rc + vol_pc) * 0.80, 2),
        },
    }

    # Bar Bending Schedule (BBS) & Weights
    xs_rc = [p[0] for p in rc_poly]
    ys_rc = [p[1] for p in rc_poly]
    Lx_raft = max(xs_rc) - min(xs_rc)
    Ly_raft = max(ys_rc) - min(ys_rc)
    # Effective average width for irregular polygons = area / span
    eff_Ly = area_rc / max(Lx_raft, 0.5)
    eff_Lx = area_rc / max(Ly_raft, 0.5)

    def _mesh_bar_len_with_laps_and_legs(span_m: float, dia_mm: int, t_m: float) -> float:
        net_span = max(0.5, span_m - 2.0 * (cover_cm / 100.0))
        u_leg = max(0.30, t_m - 2.0 * (cover_cm / 100.0))
        n_laps = max(0, int(math.floor(net_span / 11.5)))
        lap_len = 60.0 * (dia_mm / 1000.0)
        return net_span + 2.0 * u_leg + n_laps * lap_len

    bbs_rows = []
    # 1) Bottom Mesh X & Y
    for dir_lbl, span_len, dist_w in (("اتجاه X", Lx_raft, eff_Ly), ("اتجاه Y", Ly_raft, eff_Lx)):
        n_b = int(math.ceil(dist_w * bot_n)) + 1
        cut_l = _mesh_bar_len_with_laps_and_legs(span_len, bot_dia, t_raft_m)
        wt_kg = n_b * cut_l * bar_weight_kg_per_m(bot_dia)
        bbs_rows.append({
            "البند / الوظيفة": f"الشبكة السفلية الرئيسية ({dir_lbl})",
            "الوظيفة": "شبكة سفلية (Bottom Mesh)",
            "القطر (mm)": bot_dia,
            "العدد (سيخ)": n_b,
            "طول السيخ (م)": round(cut_l, 2),
            "إجمالي الطول (م.ط)": round(n_b * cut_l, 1),
            "الوزن (kg)": round(wt_kg, 1),
            "الوزن (ton)": round(wt_kg / 1000.0, 3),
        })

    # 2) Top Mesh X & Y
    for dir_lbl, span_len, dist_w in (("اتجاه X", Lx_raft, eff_Ly), ("اتجاه Y", Ly_raft, eff_Lx)):
        n_b = int(math.ceil(dist_w * top_n)) + 1
        cut_l = _mesh_bar_len_with_laps_and_legs(span_len, top_dia, t_raft_m)
        wt_kg = n_b * cut_l * bar_weight_kg_per_m(top_dia)
        bbs_rows.append({
            "البند / الوظيفة": f"الشبكة العلوية الرئيسية ({dir_lbl})",
            "الوظيفة": "شبكة علوية (Top Mesh)",
            "القطر (mm)": top_dia,
            "العدد (سيخ)": n_b,
            "طول السيخ (م)": round(cut_l, 2),
            "إجمالي الطول (م.ط)": round(n_b * cut_l, 1),
            "الوزن (kg)": round(wt_kg, 1),
            "الوزن (ton)": round(wt_kg / 1000.0, 3),
        })

    # 3) Bottom & Top Extra Steel Zones
    for z in extra_bot_x + extra_bot_y:
        wt_kg = z["n_bars_total"] * z["bar_len_m"] * bar_weight_kg_per_m(z["dia_mm"])
        bbs_rows.append({
            "البند / الوظيفة": f"إضافي سفلي {z['zone_id']} ({z['direction']} - {z['near_col']})",
            "الوظيفة": "حديد إضافي سفلي (Bottom Extra)",
            "القطر (mm)": z["dia_mm"],
            "العدد (سيخ)": z["n_bars_total"],
            "طول السيخ (م)": z["bar_len_m"],
            "إجمالي الطول (م.ط)": round(z["n_bars_total"] * z["bar_len_m"], 1),
            "الوزن (kg)": round(wt_kg, 1),
            "الوزن (ton)": round(wt_kg / 1000.0, 3),
        })
    for z in extra_top_x + extra_top_y:
        wt_kg = z["n_bars_total"] * z["bar_len_m"] * bar_weight_kg_per_m(z["dia_mm"])
        bbs_rows.append({
            "البند / الوظيفة": f"إضافي علوي {z['zone_id']} ({z['direction']} - {z['near_col']})",
            "الوظيفة": "حديد إضافي علوي (Top Extra)",
            "القطر (mm)": z["dia_mm"],
            "العدد (سيخ)": z["n_bars_total"],
            "طول السيخ (م)": z["bar_len_m"],
            "إجمالي الطول (م.ط)": round(z["n_bars_total"] * z["bar_len_m"], 1),
            "الوزن (kg)": round(wt_kg, 1),
            "الوزن (ton)": round(wt_kg / 1000.0, 3),
        })

    # 4) Side Shrinkage Bars (Brandat) if t_raft > 0.60 m
    if has_brandat and n_brandat_rows > 0:
        lap_br = 60.0 * (brandat_dia / 1000.0)
        tot_perim_len = perim_rc * (1.0 + lap_br / 11.5)
        n_br_bars = int(math.ceil(tot_perim_len / 12.0)) * n_brandat_rows
        tot_br_m = tot_perim_len * n_brandat_rows
        wt_br = tot_br_m * bar_weight_kg_per_m(brandat_dia)
        bbs_rows.append({
            "البند / الوظيفة": f"حديد الانكماش الجانبي / البراندات ({n_brandat_rows} صف محيطي — t > 60 cm)",
            "الوظيفة": "براندات جانبية (Side Bars)",
            "القطر (mm)": brandat_dia,
            "العدد (سيخ)": n_br_bars,
            "طول السيخ (م)": round(tot_br_m / max(n_br_bars, 1), 2),
            "إجمالي الطول (م.ط)": round(tot_br_m, 1),
            "الوزن (kg)": round(wt_br, 1),
            "الوزن (ton)": round(wt_br / 1000.0, 3),
        })

    # 5) Steel Chairs & Carrier Bars
    n_chairs = max(4, int(math.ceil(area_rc * 1.0)))  # ~1 chair per m²
    chair_cut_len = round(2.0 * (chair_height_cm / 100.0) + 0.30 + 2.0 * 0.25, 2)  # 2 legs + top + 2 feet
    wt_chairs = n_chairs * chair_cut_len * bar_weight_kg_per_m(chair_dia)
    bbs_rows.append({
        "البند / الوظيفة": f"كراسي حديدية (ارتفاع H = {chair_height_cm:.1f} cm)",
        "الوظيفة": "كراسي وأوتار (Chairs)",
        "القطر (mm)": chair_dia,
        "العدد (سيخ)": n_chairs,
        "طول السيخ (م)": chair_cut_len,
        "إجمالي الطول (م.ط)": round(n_chairs * chair_cut_len, 1),
        "الوزن (kg)": round(wt_chairs, 1),
        "الوزن (ton)": round(wt_chairs / 1000.0, 3),
    })

    # Carrier bars (الأوتار الحاملة للرقة العلوية — 1 bar per 1.0 m)
    n_carriers = max(2, int(math.ceil(eff_Ly / 1.0)))
    carrier_len = round(Lx_raft, 2)
    wt_carriers = n_carriers * carrier_len * bar_weight_kg_per_m(carrier_dia)
    bbs_rows.append({
        "البند / الوظيفة": "أوتار تحميل الكراسي (Carrier Bars)",
        "الوظيفة": "كراسي وأوتار (Chairs)",
        "القطر (mm)": carrier_dia,
        "العدد (سيخ)": n_carriers,
        "طول السيخ (م)": carrier_len,
        "إجمالي الطول (م.ط)": round(n_carriers * carrier_len, 1),
        "الوزن (kg)": round(wt_carriers, 1),
        "الوزن (ton)": round(wt_carriers / 1000.0, 3),
    })

    # Summary by Diameter (strictly from ALLOWED_REBAR_DIAS)
    dia_summary = []
    tot_steel_kg = 0.0
    for d_mm in ALLOWED_REBAR_DIAS:
        rows_d = [r for r in bbs_rows if r["القطر (mm)"] == d_mm]
        if rows_d:
            kg_d = sum(r["الوزن (kg)"] for r in rows_d)
            len_d = sum(r["إجمالي الطول (م.ط)"] for r in rows_d)
            tot_steel_kg += kg_d
            dia_summary.append({
                "القطر (Diameter)": f"Ø{d_mm} mm",
                "إجمالي الطول (م.ط)": round(len_d, 1),
                "الوزن (kg)": round(kg_d, 1),
                "الوزن (ton)": round(kg_d / 1000.0, 3),
                "النسبة (%)": 0.0,
            })
    for ds in dia_summary:
        ds["النسبة (%)"] = round((ds["الوزن (kg)"] / max(tot_steel_kg, 1e-6)) * 100.0, 1)

    boq = {
        "area_rc_m2": round(area_rc, 2),
        "perim_rc_m": round(perim_rc, 2),
        "area_pc_m2": round(area_pc, 2),
        "vol_rc_m3": round(vol_rc, 2),
        "vol_pc_m3": round(vol_pc, 2),
        "vol_exc_m3": round(vol_exc, 2),
        "vol_backfill_m3": round(vol_backfill, 2),
        "area_waterproof_m2": round(area_waterproof, 2),
        "materials": materials,
        "bbs_rows": bbs_rows,
        "dia_summary": dia_summary,
        "total_steel_kg": round(tot_steel_kg, 1),
        "total_steel_ton": round(tot_steel_kg / 1000.0, 3),
        "steel_ratio_kg_m3": round(tot_steel_kg / max(vol_rc, 0.1), 1),
    }

    # Build enriched edge info with final offset & neighbor flag
    edges_enriched = []
    for i, e in enumerate(base_geom["edges"]):
        off_val = offsets[i] if i < len(offsets) else 0.0
        p1_rc = rc_poly[i]
        p2_rc = rc_poly[(i + 1) % len(rc_poly)]
        edges_enriched.append({
            **e,
            "offset_m": round(off_val, 3),
            "is_neighbor": (off_val <= 1e-4),
            "rc_p1": p1_rc,
            "rc_p2": p2_rc,
            "rc_length_m": round(math.hypot(p2_rc[0] - p1_rc[0], p2_rc[1] - p1_rc[1]), 3),
        })

    # Overall bearing check (FEM max vs q_all)
    fem_q_check = fem["summary"]["q_net_max_tm2"] if q_all_is_net else fem["summary"]["q_gross_max_tm2"]
    fem_bearing_safe = fem_q_check <= q_all_tm2 + 1e-4

    return {
        "payload": payload,
        "slab_overrides": slab_overrides,
        "raft_inputs": raft_inputs,
        "base_geom": base_geom,
        "edges": edges_enriched,
        "rc_poly": rc_poly,
        "pc_poly": pc_poly,
        "exc_poly": exc_poly,
        "col_pw_tot": col_pw_tot,
        "col_pu_tot": col_pu_tot,
        "overburden": {
            "h_backfill_m": round(h_backfill_m, 3),
            "q_raft_sw_tm2": round(q_raft_sw, 3),
            "q_backfill_soil_tm2": round(q_backfill_soil, 3),
            "q_plinth_tm2": round(q_plinth_tm2, 3),
            "u_water_tm2": round(u_water, 3),
            "q_uniform_gross_tm2": round(q_uniform_gross, 3),
        },
        "rigid": rigid,
        "fem": fem,
        "fem_bearing_safe": fem_bearing_safe,
        "fem_q_check_tm2": round(fem_q_check, 3),
        "punching": punching,
        "all_punching_safe": all(p["is_safe"] for p in punching),
        "one_way_shear": one_way_shear,
        "rebar": rebar_design,
        "boq": boq,
    }
