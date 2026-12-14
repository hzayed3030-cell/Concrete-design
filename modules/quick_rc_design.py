# -*- coding: utf-8 -*-
"""
Quick Preliminary RC Design (التصميم المبدئي السريع للأعمدة والقواعد — ECP 203)
=============================================================================

Decoupled structural engineering engine + full-screen Streamlit workspace for
rapid parametric design of tied rectangular RC columns and isolated footings
(PC & RC) in braced residential buildings according to ECP 203.

Units (strictly consistent with the Concrete Design application):
- Stresses (f_cu, f_y):                 kg/cm²
- Allowable soil bearing (q_all):       kg/cm²
- Area loads (W_D, LL, W_u):            ton/m²
- Slab & section dimensions (t_s, b, t, t_pc, t_rc): cm
- Heights, spans, footing plan (H_clear, L_x, L_y, L, B): m
- Axial loads (P_u, P_w):               ton
"""
from __future__ import annotations

import io
import math
from dataclasses import dataclass
from typing import Dict, List, Tuple

import pandas as pd
import streamlit as st


# ─────────────────────────────────────────────────────────────────────────────
# Constants & Column Definitions
# ─────────────────────────────────────────────────────────────────────────────
CONCRETE_DENSITY_TON_M3: float = 2.5
BRACED_EFFECTIVE_LENGTH_FACTOR: float = 0.80
ECP_BRACED_SLENDERNESS_LIMIT: float = 15.0
SPAN_STEP_M: float = 0.5
PC_THICKNESS_CM: int = 30
PC_OFFSET_M: float = 0.30
RC_COVER_CM: float = 7.0
MIN_RC_THICKNESS_CM: int = 40
MIN_PC_DIM_M: float = 1.00
MIN_RC_DIM_M: float = 0.80

LOCATION_SPECS: Dict[str, Dict[str, object]] = {
    "interior": {
        "tab_label": "🏢 عمود داخلي (Interior Column)",
        "sheet_name": "عمود داخلي - Interior",
        "title_ar": "عمود داخلي (Interior Column)",
        "lx_factor": 1.00,
        "ly_factor": 1.00,
        "alpha_pos": 1.00,
        "desc": "شريحة التحميل = 100% × 100% من البحور | معامل العزوم واللامركزية α = 1.00",
    },
    "edge": {
        "tab_label": "🧱 عمود طرفي / جانبي (Edge Column)",
        "sheet_name": "عمود طرفي - Edge",
        "title_ar": "عمود طرفي / جانبي (Edge Column)",
        "lx_factor": 0.50,
        "ly_factor": 1.00,
        "alpha_pos": 1.10,
        "desc": "شريحة التحميل = 50% (عمودي على الحافة) × 100% (موازي للحافة) | معامل العزوم α = 1.10",
    },
    "corner": {
        "tab_label": "📐 عمود ركني (Corner Column)",
        "sheet_name": "عمود ركني - Corner",
        "title_ar": "عمود ركني (Corner Column)",
        "lx_factor": 0.50,
        "ly_factor": 0.50,
        "alpha_pos": 1.15,
        "desc": "شريحة التحميل = 50% × 50% من البحور | معامل العزوم α = 1.15",
    },
}

# Unified table column names (ordered strictly by visual group)
COL_TRIB_DIMS = "شريحة التحميل (Lx × Ly م)"
COL_TRIB_AREA = "المساحة المحمولة (م²)"

COL_COL_CODE = "كود العمود"
COL_PU = "الحمل التصميمي Pu (طن)"
COL_COL_SEC = "قطاع العمود (b × t سم)"
COL_BUCKLING = "حالة الانبعاج (Buckling)"
COL_MAIN_REBAR = "التسليح الرئيسي"
COL_STIRRUPS = "الكانات"

COL_FTG_CODE = "كود القاعدة"
COL_PW = "الحمل التشغيلي Pw (طن)"
COL_PC_DIMS = "القاعدة العادية PC (L × B × t م)"
COL_RC_DIMS = "القاعدة المسلحة RC (L × B × t م)"
COL_FTG_REBAR = "تسليح القاعدة (سفلي)"

TRIBUTARY_COLS = [COL_TRIB_DIMS, COL_TRIB_AREA]
COLUMN_COLS = [
    COL_COL_CODE,
    COL_PU,
    COL_COL_SEC,
    COL_BUCKLING,
    COL_MAIN_REBAR,
    COL_STIRRUPS,
]
FOOTING_COLS = [
    COL_FTG_CODE,
    COL_PW,
    COL_PC_DIMS,
    COL_RC_DIMS,
    COL_FTG_REBAR,
]
ALL_DISPLAY_COLS = TRIBUTARY_COLS + COLUMN_COLS + FOOTING_COLS


# ─────────────────────────────────────────────────────────────────────────────
# Input Data Model
# ─────────────────────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class QuickRCInputs:
    n_floors: int = 5
    h_clear_m: float = 3.00
    ts_cm: float = 15.0
    dead_add_ton_m2: float = 0.35
    live_load_ton_m2: float = 0.25
    beams_col_ow_ton_m2: float = 0.15
    fcu_kg_cm2: float = 250.0
    fy_kg_cm2: float = 3600.0
    bar_dia_mm: int = 16
    col_width_cm: int = 30
    q_all_kg_cm2: float = 1.50
    l_min_m: float = 2.5
    l_max_m: float = 7.0
    span_step_m: float = SPAN_STEP_M

    @property
    def w_dead_ton_m2(self) -> float:
        return (self.ts_cm / 100.0) * CONCRETE_DENSITY_TON_M3 + self.dead_add_ton_m2 + self.beams_col_ow_ton_m2

    @property
    def w_ultimate_ton_m2(self) -> float:
        return 1.4 * self.w_dead_ton_m2 + 1.6 * self.live_load_ton_m2

    @property
    def w_working_ton_m2(self) -> float:
        return self.w_dead_ton_m2 + self.live_load_ton_m2

    @property
    def h_effective_cm(self) -> float:
        return BRACED_EFFECTIVE_LENGTH_FACTOR * self.h_clear_m * 100.0

    @property
    def q_all_ton_m2(self) -> float:
        return self.q_all_kg_cm2 * 10.0


# ─────────────────────────────────────────────────────────────────────────────
# Mathematical / Engineering Helpers
# ─────────────────────────────────────────────────────────────────────────────
def _ceil_to_int_step(value: float, step: int) -> int:
    """Round a positive value UP to the nearest multiple of integer ``step``."""
    return int(math.ceil((value - 1e-9) / step)) * step


def _ceil_to_float_step(value: float, step: float) -> float:
    """Round a positive value UP to the nearest multiple of float ``step``."""
    return round(math.ceil((value - 1e-9) / step) * step, 4)


def _bar_area_cm2(dia_mm: int) -> float:
    """Cross-sectional area of a single rebar in cm²."""
    d_cm = dia_mm / 10.0
    return math.pi * (d_cm ** 2) / 4.0


def _select_footing_mesh_rebar(as_req_cm2_m: float) -> Tuple[int, int, str]:
    """
    Select practical bottom mesh rebar per meter run (minimum 5 Φ 12 / م).
    Prefers 5 to 8 bars/m across diameters [12, 16, 18, 20, 22] mm.
    """
    min_as = 5.0 * _bar_area_cm2(12)
    target_as = max(as_req_cm2_m, min_as)

    for dia in (12, 16, 18, 20, 22, 25):
        n_bars = max(5, int(math.ceil((target_as - 1e-9) / _bar_area_cm2(dia))))
        if n_bars <= 8:
            return n_bars, dia, f"{n_bars} Φ {dia} / م"

    dia = 25
    n_bars = max(5, int(math.ceil((target_as - 1e-9) / _bar_area_cm2(dia))))
    return n_bars, dia, f"{n_bars} Φ {dia} / م"


def generate_span_combinations(l_min_m: float, l_max_m: float, step_m: float = SPAN_STEP_M) -> List[Tuple[float, float]]:
    """
    Generate non-duplicate bay combinations (L1, L2) with l_min <= L1 <= L2 <= l_max
    using integer step indexing to avoid floating-point drift.
    """
    if l_max_m < l_min_m or step_m <= 0:
        return []
    inv_step = round(1.0 / step_m)
    start_idx = int(round(l_min_m * inv_step))
    end_idx = int(round(l_max_m * inv_step))
    spans = [round(i / inv_step, 4) for i in range(start_idx, end_idx + 1)]
    combos: List[Tuple[float, float]] = []
    for i, l1 in enumerate(spans):
        for l2 in spans[i:]:
            combos.append((l1, l2))
    return combos


def design_single_column_and_footing(
    inputs: QuickRCInputs,
    l1_m: float,
    l2_m: float,
    location_key: str,
) -> Dict[str, object]:
    """
    Run ECP 203 braced column & isolated footing preliminary design for a single
    bay combination (L1, L2) and column position (interior / edge / corner).
    """
    spec = LOCATION_SPECS[location_key]
    lx_m = round(l1_m * float(spec["lx_factor"]), 4)
    ly_m = round(l2_m * float(spec["ly_factor"]), 4)
    alpha_pos = float(spec["alpha_pos"])

    # ── Step 2: Gravity Loads ────────────────────────────────────────────────
    a_trib_m2 = lx_m * ly_m
    p_u_ton = inputs.w_ultimate_ton_m2 * a_trib_m2 * inputs.n_floors * alpha_pos
    p_w_ton = inputs.w_working_ton_m2 * a_trib_m2 * inputs.n_floors * alpha_pos

    # ── Step 3: Braced Column Slenderness & Section Design (ECP 203) ─────────
    h_e_cm = inputs.h_effective_cm
    b_init = int(inputs.col_width_cm)
    lambda_init = h_e_cm / float(b_init)

    if lambda_init <= ECP_BRACED_SLENDERNESS_LIMIT + 1e-9:
        b_used = b_init
        buckling_status = "آمن - قصير"
        buckling_adjusted = False
    else:
        b_req = _ceil_to_int_step(h_e_cm / ECP_BRACED_SLENDERNESS_LIMIT, 5)
        b_used = max(b_init, b_req)
        buckling_status = "معدل للانبعاج"
        buckling_adjusted = True

    # Short tied column axial equation: Pu * 1000 = 0.35 * fcu * Ac + 0.67 * fy * Asc
    # Initial estimate with mu = 1% (Asc = 0.01 * Ac)
    denom_1pct = 0.35 * inputs.fcu_kg_cm2 + 0.67 * 0.01 * inputs.fy_kg_cm2
    a_c_req = (p_u_ton * 1000.0) / denom_1pct
    t_req = a_c_req / float(b_used)
    t_cm = max(b_used, 30, _ceil_to_int_step(t_req, 5))

    # Recalculate actual Ac and required Asc; enforce 0.8% <= mu <= 4.0%
    while True:
        a_c_cm2 = float(b_used * t_cm)
        a_sc_req = ((p_u_ton * 1000.0) - 0.35 * inputs.fcu_kg_cm2 * a_c_cm2) / (0.67 * inputs.fy_kg_cm2)
        a_sc_min = 0.008 * a_c_cm2
        a_sc_max = 0.04 * a_c_cm2
        a_sc_final = max(a_sc_req, a_sc_min)
        if a_sc_final <= a_sc_max + 1e-9:
            break
        t_cm += 5

    # Number of main bars: rounded UP to nearest even integer, min 6 bars
    n_bars_raw = int(math.ceil((a_sc_final - 1e-9) / _bar_area_cm2(inputs.bar_dia_mm)))
    n_bars = max(6, n_bars_raw)
    if n_bars % 2 != 0:
        n_bars += 1
    main_rebar_str = f"{n_bars} Φ {inputs.bar_dia_mm}"

    # Stirrups based on Pu
    if p_u_ton <= 120.0:
        stirrups_str = "5 Φ 8 / م"
    elif p_u_ton <= 200.0:
        stirrups_str = "6 Φ 8 / م"
    else:
        stirrups_str = "7 Φ 8 / م"

    # ── Step 4: Isolated Footing Design (PC & RC — ECP 203) ──────────────────
    b_m = b_used / 100.0
    t_m = t_cm / 100.0
    q_all_ton = inputs.q_all_ton_m2

    # Plain Concrete (PC) area with 10% own-weight allowance & equal projections
    a_pc_m2 = (p_w_ton * 1.10) / q_all_ton
    delta_m = t_m - b_m  # >= 0 since t_cm >= b_used
    b_pc_raw = (-delta_m + math.sqrt(delta_m ** 2 + 4.0 * a_pc_m2)) / 2.0
    l_pc_raw = b_pc_raw + delta_m

    b_pc_m = max(MIN_PC_DIM_M, _ceil_to_float_step(b_pc_raw, 0.05))
    l_pc_m = max(MIN_PC_DIM_M, _ceil_to_float_step(l_pc_raw, 0.05))
    t_pc_m = PC_THICKNESS_CM / 100.0

    # Reinforced Concrete (RC) plan dimensions
    l_rc_m = max(MIN_RC_DIM_M, round(l_pc_m - 2.0 * PC_OFFSET_M, 2))
    b_rc_m = max(MIN_RC_DIM_M, round(b_pc_m - 2.0 * PC_OFFSET_M, 2))

    # Ultimate bearing pressure under RC footing (ton/m²)
    q_u_ton_m2 = p_u_ton / (l_rc_m * b_rc_m)

    # Cantilever projections from column faces (m)
    c_l_m = max(0.0, (l_rc_m - t_m) / 2.0)
    c_b_m = max(0.0, (b_rc_m - b_m) / 2.0)
    c_max_m = max(c_l_m, c_b_m)

    # Cantilever bending moments per meter strip (ton.m / m)
    m_u_l = 0.5 * q_u_ton_m2 * (c_l_m ** 2)
    m_u_b = 0.5 * q_u_ton_m2 * (c_b_m ** 2)
    m_u_max = max(m_u_l, m_u_b)

    # Initial depth from bending (ECP 203 C1 = 4.5 for economical under-reinforced footing)
    if m_u_max > 0:
        d_moment_cm = 4.5 * math.sqrt((m_u_max * 1e5) / (inputs.fcu_kg_cm2 * 100.0))
    else:
        d_moment_cm = 0.0

    t_rc_cm = max(MIN_RC_THICKNESS_CM, _ceil_to_int_step(d_moment_cm + RC_COVER_CM, 5))

    # ECP 203 allowable shear stresses (kg/cm², gamma_c = 1.5)
    # 1 MPa = 10 kg/cm²; sqrt(fcu_MPa / 1.5) * 10 = sqrt(10 * fcu_kg_cm2 / 1.5)
    sqrt_term = math.sqrt((10.0 * inputs.fcu_kg_cm2) / 1.5)
    q_cu_1way = 0.16 * sqrt_term  # One-way beam shear limit (kg/cm²)
    col_aspect = b_used / float(t_cm)  # <= 1.0
    q_cup_cap = 16.0  # 1.6 MPa = 16.0 kg/cm² (ECP 203-2018 cap)

    # Iterate t_rc_cm (+5 cm) until both Two-Way Punching & One-Way Shear pass
    while t_rc_cm <= 250:
        d_cm = t_rc_cm - RC_COVER_CM
        d_m = d_cm / 100.0

        # Two-way punching shear at d/2 from column face (4-sided interior of footing, alpha = 4)
        a_p_m = min(t_m + d_m, l_rc_m)
        b_p_m = min(b_m + d_m, b_rc_m)
        q_up_ton = max(0.0, p_u_ton - q_u_ton_m2 * a_p_m * b_p_m)
        b_o_cm = 2.0 * (a_p_m + b_p_m) * 100.0
        q_up_stress = (q_up_ton * 1000.0) / (b_o_cm * d_cm) if (b_o_cm > 0 and d_cm > 0) else 0.0

        q_cup_1 = 0.8 * ((4.0 * d_cm / b_o_cm) + 0.2) * sqrt_term
        q_cup_2 = 0.316 * (0.5 + col_aspect) * sqrt_term
        q_cup_3 = 0.316 * sqrt_term
        q_cup_allow = min(q_cup_1, q_cup_2, q_cup_3, q_cup_cap)

        # One-way shear at d/2 from column face (per 1.0 m strip)
        c_shear_m = max(0.0, c_max_m - 0.5 * d_m)
        q_u1_ton_m = q_u_ton_m2 * c_shear_m
        q_u1_stress = (q_u1_ton_m * 1000.0) / (100.0 * d_cm) if d_cm > 0 else 0.0

        if q_up_stress <= q_cup_allow + 1e-9 and q_u1_stress <= q_cu_1way + 1e-9:
            break
        t_rc_cm += 5

    d_final_cm = t_rc_cm - RC_COVER_CM
    t_rc_m = t_rc_cm / 100.0

    # Bottom mesh reinforcement per meter run (ECP 203, J = 0.826, min 0.15% bd & min 5 Φ 12 / م)
    as_flex_cm2_m = (m_u_max * 1e5) / (0.826 * inputs.fy_kg_cm2 * d_final_cm) if m_u_max > 0 else 0.0
    as_code_min_cm2_m = 0.0015 * 100.0 * d_final_cm
    ftg_n_bars, ftg_dia, ftg_rebar_str = _select_footing_mesh_rebar(max(as_flex_cm2_m, as_code_min_cm2_m))

    return {
        "lx_m": lx_m,
        "ly_m": ly_m,
        "a_trib_m2": round(a_trib_m2, 2),
        "p_u_ton": round(p_u_ton, 1),
        "p_w_ton": round(p_w_ton, 1),
        "b_used_cm": b_used,
        "t_cm": t_cm,
        "buckling_status": buckling_status,
        "buckling_adjusted": buckling_adjusted,
        "n_bars": n_bars,
        "bar_dia_mm": inputs.bar_dia_mm,
        "main_rebar": main_rebar_str,
        "stirrups": stirrups_str,
        "l_pc_m": l_pc_m,
        "b_pc_m": b_pc_m,
        "t_pc_m": t_pc_m,
        "l_rc_m": l_rc_m,
        "b_rc_m": b_rc_m,
        "t_rc_m": t_rc_m,
        "t_rc_cm": t_rc_cm,
        "ftg_n_bars": ftg_n_bars,
        "ftg_dia_mm": ftg_dia,
        "ftg_rebar": ftg_rebar_str,
        # Keys used for clean model grouping (C1, C2... and F1, F2...)
        "_col_sig": (b_used, t_cm, n_bars, inputs.bar_dia_mm, stirrups_str),
        "_ftg_sig": (l_pc_m, b_pc_m, t_pc_m, l_rc_m, b_rc_m, t_rc_cm, ftg_rebar_str),
    }


def generate_parametric_schedule(inputs: QuickRCInputs, location_key: str) -> pd.DataFrame:
    """
    Generate the complete unified DataFrame for a given column location
    ('interior', 'edge', or 'corner'), with model codes C1..Ck and F1..Fm
    grouped by identical design sections/reinforcement and sorted by size.
    """
    combos = generate_span_combinations(inputs.l_min_m, inputs.l_max_m, inputs.span_step_m)
    if not combos:
        return pd.DataFrame(columns=["_lx_val", "_ly_val"] + ALL_DISPLAY_COLS)

    raw_rows = [
        design_single_column_and_footing(inputs, l1, l2, location_key)
        for (l1, l2) in combos
    ]

    # Assign engineering model codes C1, C2, ... sorted by (area, n_bars, stirrups)
    unique_col_sigs = sorted(
        {r["_col_sig"] for r in raw_rows},
        key=lambda s: (s[0] * s[1], s[0], s[1], s[2], s[4]),
    )
    col_code_map = {sig: f"C{idx}" for idx, sig in enumerate(unique_col_sigs, start=1)}

    # Assign engineering model codes F1, F2, ... sorted by (PC area, RC thickness, rebar)
    unique_ftg_sigs = sorted(
        {r["_ftg_sig"] for r in raw_rows},
        key=lambda s: (round(s[0] * s[1], 4), s[5], s[6]),
    )
    ftg_code_map = {sig: f"F{idx}" for idx, sig in enumerate(unique_ftg_sigs, start=1)}

    records = []
    for r in raw_rows:
        records.append(
            {
                "_lx_val": r["lx_m"],
                "_ly_val": r["ly_m"],
                COL_TRIB_DIMS: f"{r['lx_m']:.2f} × {r['ly_m']:.2f}",
                COL_TRIB_AREA: r["a_trib_m2"],
                COL_COL_CODE: col_code_map[r["_col_sig"]],
                COL_PU: r["p_u_ton"],
                COL_COL_SEC: f"{r['b_used_cm']} × {r['t_cm']}",
                COL_BUCKLING: r["buckling_status"],
                COL_MAIN_REBAR: r["main_rebar"],
                COL_STIRRUPS: r["stirrups"],
                COL_FTG_CODE: ftg_code_map[r["_ftg_sig"]],
                COL_PW: r["p_w_ton"],
                COL_PC_DIMS: f"{r['l_pc_m']:.2f} × {r['b_pc_m']:.2f} × {r['t_pc_m']:.2f}",
                COL_RC_DIMS: f"{r['l_rc_m']:.2f} × {r['b_rc_m']:.2f} × {r['t_rc_m']:.2f}",
                COL_FTG_REBAR: r["ftg_rebar"],
            }
        )

    return pd.DataFrame(records)


def generate_all_schedules(inputs: QuickRCInputs) -> Dict[str, pd.DataFrame]:
    """Generate all 3 parametric schedules (interior, edge, corner)."""
    return {
        loc_key: generate_parametric_schedule(inputs, loc_key)
        for loc_key in ("interior", "edge", "corner")
    }


# ─────────────────────────────────────────────────────────────────────────────
# Pandas Styler (Color-Coded Unified Table)
# ─────────────────────────────────────────────────────────────────────────────
def style_unified_schedule(df: pd.DataFrame):
    """
    Apply subtle, high-contrast Pandas Styler background tinting separating
    Tributary Info (light gray), Column Design (soft blue #eef6ff),
    and Footing Design (soft green/teal #eefaf3) on the same horizontal row.
    """
    display_df = df[ALL_DISPLAY_COLS].copy()

    def _highlight_buckling(col: pd.Series) -> List[str]:
        styles = []
        for val in col:
            if "معدل" in str(val):
                styles.append("background-color: #fef3c7; color: #92400e; font-weight: 700;")
            else:
                styles.append("background-color: #eef6ff; color: #166534; font-weight: 600;")
        return styles

    styler = (
        display_df.style
        .set_properties(
            subset=TRIBUTARY_COLS,
            **{
                "background-color": "#f3f4f6",
                "color": "#111827",
                "font-weight": "600",
                "text-align": "center",
            },
        )
        .set_properties(
            subset=COLUMN_COLS,
            **{
                "background-color": "#eef6ff",
                "color": "#0f172a",
                "text-align": "center",
            },
        )
        .set_properties(
            subset=[COL_COL_CODE, COL_COL_SEC, COL_MAIN_REBAR],
            **{"font-weight": "700"},
        )
        .set_properties(
            subset=FOOTING_COLS,
            **{
                "background-color": "#eefaf3",
                "color": "#064e3b",
                "text-align": "center",
            },
        )
        .set_properties(
            subset=[COL_FTG_CODE, COL_RC_DIMS, COL_FTG_REBAR],
            **{"font-weight": "700"},
        )
        .apply(_highlight_buckling, subset=[COL_BUCKLING])
        .format(
            {
                COL_TRIB_AREA: "{:.2f}",
                COL_PU: "{:.1f}",
                COL_PW: "{:.1f}",
            }
        )
    )
    return styler


# ─────────────────────────────────────────────────────────────────────────────
# Excel Workbook Exporter (.xlsx with 3 formatted sheets)
# ─────────────────────────────────────────────────────────────────────────────
def build_quick_rc_excel_bytes(
    inputs: QuickRCInputs,
    schedules: Dict[str, pd.DataFrame],
) -> bytes:
    """
    Export all 3 tabs (Interior, Edge, Corner) into separate formatted sheets
    inside a single downloadable Excel (.xlsx) workbook.
    """
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    # Remove default sheet; we'll create our 3 named sheets cleanly
    wb.remove(wb.active)

    thin_border_side = Side(style="thin", color="CBD5E1")
    cell_border = Border(
        left=thin_border_side,
        right=thin_border_side,
        top=thin_border_side,
        bottom=thin_border_side,
    )

    title_fill = PatternFill("solid", fgColor="1E293B")
    subtitle_fill = PatternFill("solid", fgColor="F8FAFC")

    grp_trib_fill = PatternFill("solid", fgColor="D1D5DB")
    grp_col_fill = PatternFill("solid", fgColor="BFDBFE")
    grp_ftg_fill = PatternFill("solid", fgColor="A7F3D0")

    hdr_trib_fill = PatternFill("solid", fgColor="E5E7EB")
    hdr_col_fill = PatternFill("solid", fgColor="DBEAFE")
    hdr_ftg_fill = PatternFill("solid", fgColor="D1FAE5")

    row_trib_fill = PatternFill("solid", fgColor="F3F4F6")
    row_col_fill = PatternFill("solid", fgColor="EEF6FF")
    row_ftg_fill = PatternFill("solid", fgColor="EEFAF3")
    row_warn_fill = PatternFill("solid", fgColor="FEF3C7")

    font_title = Font(name="Calibri", size=14, bold=True, color="FFFFFF")
    font_sub = Font(name="Calibri", size=10, bold=True, color="334155")
    font_grp = Font(name="Calibri", size=11, bold=True, color="0F172A")
    font_hdr = Font(name="Calibri", size=10, bold=True, color="0F172A")
    font_cell = Font(name="Calibri", size=10, bold=False, color="0F172A")
    font_bold = Font(name="Calibri", size=10, bold=True, color="0F172A")
    font_warn = Font(name="Calibri", size=10, bold=True, color="92400E")

    align_center = Alignment(horizontal="center", vertical="center", wrap_text=True)

    n_cols = len(ALL_DISPLAY_COLS)
    last_col_letter = get_column_letter(n_cols)

    summary_line = (
        f"الأدوار: {inputs.n_floors} | الارتفاع الصافي: {inputs.h_clear_m:.2f} م (مقيد Braced, He={inputs.h_effective_cm:.0f} سم) | "
        f"ts={inputs.ts_cm:.0f} سم | WD={inputs.w_dead_ton_m2:.2f} | LL={inputs.live_load_ton_m2:.2f} | Wu={inputs.w_ultimate_ton_m2:.2f} طن/م² | "
        f"fcu={inputs.fcu_kg_cm2:.0f} | fy={inputs.fy_kg_cm2:.0f} | q_all={inputs.q_all_kg_cm2:.2f} كجم/سم² | b={inputs.col_width_cm} سم | Φ{inputs.bar_dia_mm}"
    )

    for loc_key in ("interior", "edge", "corner"):
        spec = LOCATION_SPECS[loc_key]
        df = schedules[loc_key]
        ws = wb.create_sheet(title=str(spec["sheet_name"]))
        ws.views.sheetView[0].rightToLeft = True

        # Row 1: Title Banner
        ws.merge_cells(f"A1:{last_col_letter}1")
        ws["A1"] = f"التصميم المبدئي السريع للأعمدة والقواعد (ECP 203) — {spec['title_ar']}"
        ws["A1"].fill = title_fill
        ws["A1"].font = font_title
        ws["A1"].alignment = align_center
        ws.row_dimensions[1].height = 30

        # Row 2: Design Assumptions Summary
        ws.merge_cells(f"A2:{last_col_letter}2")
        ws["A2"] = f"{summary_line}  |  {spec['desc']}"
        ws["A2"].fill = subtitle_fill
        ws["A2"].font = font_sub
        ws["A2"].alignment = align_center
        ws.row_dimensions[2].height = 24

        # Row 3: Group Super-Headers
        # Cols 1-2: Tributary | Cols 3-8: Column | Cols 9-13: Footing
        ws.merge_cells("A3:B3")
        ws["A3"] = "شريحة التحميل (Tributary)"
        ws["A3"].fill = grp_trib_fill
        ws["A3"].font = font_grp
        ws["A3"].alignment = align_center

        ws.merge_cells("C3:H3")
        ws["C3"] = "تصميم العمود (Column Design — ECP 203)"
        ws["C3"].fill = grp_col_fill
        ws["C3"].font = font_grp
        ws["C3"].alignment = align_center

        ws.merge_cells("I3:M3")
        ws["I3"] = "تصميم القاعدة المنفصلة (Isolated Footing PC & RC)"
        ws["I3"].fill = grp_ftg_fill
        ws["I3"].font = font_grp
        ws["I3"].alignment = align_center

        for c_idx in range(1, n_cols + 1):
            ws.cell(row=3, column=c_idx).border = cell_border
        ws.row_dimensions[3].height = 24

        # Row 4: Column Headers
        for c_idx, col_name in enumerate(ALL_DISPLAY_COLS, start=1):
            cell = ws.cell(row=4, column=c_idx, value=col_name)
            cell.font = font_hdr
            cell.alignment = align_center
            cell.border = cell_border
            if col_name in TRIBUTARY_COLS:
                cell.fill = hdr_trib_fill
            elif col_name in COLUMN_COLS:
                cell.fill = hdr_col_fill
            else:
                cell.fill = hdr_ftg_fill
        ws.row_dimensions[4].height = 28

        # Data Rows (starting row 5)
        bold_cols = {COL_COL_CODE, COL_COL_SEC, COL_MAIN_REBAR, COL_FTG_CODE, COL_RC_DIMS, COL_FTG_REBAR}
        for r_offset, (_, row) in enumerate(df.iterrows(), start=5):
            for c_idx, col_name in enumerate(ALL_DISPLAY_COLS, start=1):
                val = row[col_name]
                cell = ws.cell(row=r_offset, column=c_idx, value=val)
                cell.alignment = align_center
                cell.border = cell_border

                if col_name == COL_TRIB_AREA:
                    cell.number_format = "0.00"
                elif col_name in (COL_PU, COL_PW):
                    cell.number_format = "0.0"

                if col_name == COL_BUCKLING and "معدل" in str(val):
                    cell.fill = row_warn_fill
                    cell.font = font_warn
                elif col_name in TRIBUTARY_COLS:
                    cell.fill = row_trib_fill
                    cell.font = font_bold
                elif col_name in COLUMN_COLS:
                    cell.fill = row_col_fill
                    cell.font = font_bold if col_name in bold_cols else font_cell
                else:
                    cell.fill = row_ftg_fill
                    cell.font = font_bold if col_name in bold_cols else font_cell
            ws.row_dimensions[r_offset].height = 20

        # Auto-fit column widths
        col_widths = [20, 16, 11, 17, 18, 17, 15, 13, 11, 17, 23, 23, 17]
        for c_idx, width in enumerate(col_widths, start=1):
            ws.column_dimensions[get_column_letter(c_idx)].width = width

        ws.freeze_panes = "A5"

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


# ─────────────────────────────────────────────────────────────────────────────
# Streamlit Full-Screen Workspace UI
# ─────────────────────────────────────────────────────────────────────────────
def _inject_quick_rc_css() -> None:
    st.markdown(
        """
        <style>
        .qrc-header-banner {
            direction: rtl;
            text-align: center;
            background: linear-gradient(135deg, #0f172a 0%, #134e4a 52%, #0c4a6e 100%);
            border: 1.5px solid rgba(56, 189, 248, 0.55);
            border-radius: 14px;
            padding: 14px 20px;
            margin: 4px 0 12px 0;
            box-shadow: 0 8px 24px rgba(0, 0, 0, 0.35);
        }
        .qrc-header-title {
            color: #f0fdfa;
            font-size: 22px;
            font-weight: 900;
            margin: 0;
            line-height: 1.35;
        }
        .qrc-header-sub {
            color: #bae6fd;
            font-size: 13.5px;
            font-weight: 600;
            margin-top: 4px;
        }
        .qrc-braced-badge {
            direction: rtl;
            display: flex;
            align-items: center;
            justify-content: center;
            gap: 10px;
            flex-wrap: wrap;
            background: rgba(14, 165, 233, 0.14);
            border: 1.5px solid rgba(56, 189, 248, 0.45);
            border-radius: 10px;
            padding: 8px 16px;
            margin: 0 0 12px 0;
            color: #e0f2fe;
            font-size: 13.5px;
            font-weight: 800;
        }
        .qrc-card-title {
            direction: rtl;
            font-size: 14.5px;
            font-weight: 900;
            color: #7dd3fc;
            border-bottom: 1px solid rgba(148, 163, 184, 0.25);
            padding-bottom: 6px;
            margin-bottom: 10px;
        }
        .qrc-metric-strip {
            direction: rtl;
            display: flex;
            flex-wrap: wrap;
            gap: 10px;
            justify-content: space-between;
            background: rgba(15, 23, 42, 0.72);
            border: 1px solid rgba(148, 163, 184, 0.28);
            border-radius: 10px;
            padding: 10px 14px;
            margin: 8px 0 14px 0;
        }
        .qrc-metric-chip {
            flex: 1 1 140px;
            background: rgba(30, 41, 59, 0.85);
            border: 1px solid rgba(148, 163, 184, 0.22);
            border-radius: 8px;
            padding: 6px 10px;
            text-align: center;
        }
        .qrc-metric-label {
            font-size: 11.5px;
            color: #94a3b8;
            font-weight: 700;
        }
        .qrc-metric-val {
            font-size: 14.5px;
            color: #f8fafc;
            font-weight: 900;
            margin-top: 2px;
        }
        .qrc-legend-bar {
            direction: rtl;
            display: flex;
            flex-wrap: wrap;
            gap: 12px;
            align-items: center;
            justify-content: flex-start;
            margin: 4px 0 10px 0;
            font-size: 12.5px;
            font-weight: 700;
            color: #cbd5e1;
        }
        .qrc-legend-pill {
            display: inline-flex;
            align-items: center;
            gap: 6px;
            padding: 3px 10px;
            border-radius: 6px;
            color: #0f172a;
            font-weight: 800;
            border: 1px solid rgba(15, 23, 42, 0.15);
        }
        </style>
        """,
        unsafe_allow_html=True,
    )


def render_quick_rc_design_ui() -> None:
    """Render the full-screen Quick Preliminary RC Design workspace."""
    _inject_quick_rc_css()

    # ── Top Header Banner ────────────────────────────────────────────────────
    st.markdown(
        """
        <div class="qrc-header-banner">
            <div class="qrc-header-title">⚡ التصميم المبدئي السريع للأعمدة والقواعد (Quick Preliminary RC Design)</div>
            <div class="qrc-header-sub">
                جداول تصميمية بارامترية موحدة للأعمدة الخرسانية والقواعد المنفصلة طبقاً للكود المصري ECP 203
            </div>
        </div>
        <div class="qrc-braced-badge">
            <span>🏛️ النظام الإنشائي: مبنى سكني مقيد أفقياً (Braced Building — ECP 203)</span>
            <span style="color:#7dd3fc;">|</span>
            <span>معامل الطول الفعال للانبعاج k = 0.80 وحد النحافة λ ≤ 15</span>
        </div>
        """,
        unsafe_allow_html=True,
    )

    # ── Global Inputs Panel (3 Compact Cards) ────────────────────────────────
    col_a, col_b, col_c = st.columns([1.35, 1.35, 0.85], gap="small")

    with col_a:
        with st.container(border=True):
            st.markdown(
                '<div class="qrc-card-title">📐 أبعاد المبنى والأحمال الرأسية (Geometry & Gravity Loads)</div>',
                unsafe_allow_html=True,
            )
            a1, a2 = st.columns(2)
            with a1:
                n_floors = st.number_input(
                    "عدد الأدوار (N_floors)",
                    min_value=1,
                    max_value=30,
                    value=5,
                    step=1,
                    key="qrc_n_floors",
                )
                ts_cm = st.number_input(
                    "سمك البلاطة ts (سم)",
                    min_value=10.0,
                    max_value=40.0,
                    value=15.0,
                    step=1.0,
                    format="%.1f",
                    help="كثافة الخرسانة المسلحة γc = 2.5 طن/م³",
                    key="qrc_ts_cm",
                )
                live_load = st.number_input(
                    "الحمل الحي LL (طن/م²)",
                    min_value=0.0,
                    max_value=2.0,
                    value=0.25,
                    step=0.05,
                    format="%.2f",
                    key="qrc_ll",
                )
            with a2:
                h_clear_m = st.number_input(
                    "الارتفاع الصافي للدور H_clear (م)",
                    min_value=2.50,
                    max_value=8.00,
                    value=3.00,
                    step=0.10,
                    format="%.2f",
                    key="qrc_h_clear",
                )
                dead_add = st.number_input(
                    "الأحمال الميتة الإضافية — تشطيب وحوائط (طن/م²)",
                    min_value=0.0,
                    max_value=2.0,
                    value=0.35,
                    step=0.05,
                    format="%.2f",
                    key="qrc_dead_add",
                )
                beams_col_ow = st.number_input(
                    "وزن ذاتي كمرات وأعمدة (طن/م²)",
                    min_value=0.0,
                    max_value=1.0,
                    value=0.15,
                    step=0.05,
                    format="%.2f",
                    key="qrc_beams_ow",
                )

    with col_b:
        with st.container(border=True):
            st.markdown(
                '<div class="qrc-card-title">🧱 المواد والقطاع والتربة (Materials, Section & Soil)</div>',
                unsafe_allow_html=True,
            )
            b1, b2 = st.columns(2)
            with b1:
                fcu_val = st.selectbox(
                    "مقاومة الخرسانة fcu (كجم/سم²)",
                    options=[250, 300, 350, 400],
                    index=0,
                    key="qrc_fcu",
                )
                bar_dia = st.selectbox(
                    "قطر حديد الأعمدة الرئيسي Φ (مم)",
                    options=[12, 16, 18, 20, 22, 25],
                    index=1,
                    key="qrc_bar_dia",
                )
                q_all = st.number_input(
                    "جهد التربة المسموح q_all (كجم/سم²)",
                    min_value=0.50,
                    max_value=5.00,
                    value=1.50,
                    step=0.10,
                    format="%.2f",
                    key="qrc_q_all",
                )
            with b2:
                fy_val = st.selectbox(
                    "إجهاد خضوع الحديد fy (كجم/سم²)",
                    options=[3600, 4000, 4200],
                    index=0,
                    key="qrc_fy",
                )
                col_width = st.selectbox(
                    "عرض العمود الابتدائي b (سم)",
                    options=[25, 30, 35, 40],
                    index=1,
                    key="qrc_col_b",
                )
                st.markdown(
                    "<div style='margin-top:26px; padding:6px 10px; border-radius:8px; "
                    "background:rgba(16,185,129,0.12); border:1px solid rgba(16,185,129,0.35); "
                    "color:#a7f3d0; font-size:12px; font-weight:700; text-align:center;'>"
                    f"جهد التربة = {q_all * 10:.1f} طن/م² | PC = 30 سم"
                    "</div>",
                    unsafe_allow_html=True,
                )

    with col_c:
        with st.container(border=True):
            st.markdown(
                '<div class="qrc-card-title">📏 نطاق البحور (Span Grid)</div>',
                unsafe_allow_html=True,
            )
            l_min_m = st.number_input(
                "أقل بحر L_min (م)",
                min_value=1.5,
                max_value=12.0,
                value=2.5,
                step=0.5,
                format="%.1f",
                key="qrc_l_min",
            )
            l_max_m = st.number_input(
                "أكبر بحر L_max (م)",
                min_value=2.0,
                max_value=15.0,
                value=7.0,
                step=0.5,
                format="%.1f",
                key="qrc_l_max",
            )
            st.markdown(
                "<div style='margin-top:8px; padding:7px 10px; border-radius:8px; "
                "background:rgba(56,189,248,0.12); border:1px solid rgba(56,189,248,0.35); "
                "color:#bae6fd; font-size:12px; font-weight:700; text-align:center;'>"
                "خطوة الزيادة (Step): 0.50 م"
                "</div>",
                unsafe_allow_html=True,
            )

    if l_max_m < l_min_m:
        st.error("⚠️ يجب أن يكون أكبر بحر (L_max) أكبر من أو يساوي أقل بحر (L_min).")
        return

    inputs = QuickRCInputs(
        n_floors=int(n_floors),
        h_clear_m=float(h_clear_m),
        ts_cm=float(ts_cm),
        dead_add_ton_m2=float(dead_add),
        live_load_ton_m2=float(live_load),
        beams_col_ow_ton_m2=float(beams_col_ow),
        fcu_kg_cm2=float(fcu_val),
        fy_kg_cm2=float(fy_val),
        bar_dia_mm=int(bar_dia),
        col_width_cm=int(col_width),
        q_all_kg_cm2=float(q_all),
        l_min_m=float(l_min_m),
        l_max_m=float(l_max_m),
        span_step_m=SPAN_STEP_M,
    )

    # ── Run Calculation Engine ───────────────────────────────────────────────
    schedules = generate_all_schedules(inputs)
    n_combos = len(schedules["interior"])

    # Live Engineering Summary Strip
    lambda_init = inputs.h_effective_cm / float(inputs.col_width_cm)
    if lambda_init <= ECP_BRACED_SLENDERNESS_LIMIT + 1e-9:
        buckling_chip_html = (
            f"<span style='color:#4ade80;'>λ = {lambda_init:.2f} ≤ 15 (آمن - قصير)</span>"
        )
    else:
        b_auto = max(inputs.col_width_cm, _ceil_to_int_step(inputs.h_effective_cm / ECP_BRACED_SLENDERNESS_LIMIT, 5))
        buckling_chip_html = (
            f"<span style='color:#fbbf24;'>λ = {lambda_init:.2f} > 15 → زيادة b إلى {b_auto} سم</span>"
        )

    st.markdown(
        f"""
        <div class="qrc-metric-strip">
            <div class="qrc-metric-chip">
                <div class="qrc-metric-label">الحمل الميت للدور W_D</div>
                <div class="qrc-metric-val">{inputs.w_dead_ton_m2:.3f} طن/م²</div>
            </div>
            <div class="qrc-metric-chip">
                <div class="qrc-metric-label">الحمل التصميمي للدور W_u</div>
                <div class="qrc-metric-val" style="color:#38bdf8;">{inputs.w_ultimate_ton_m2:.3f} طن/م²</div>
            </div>
            <div class="qrc-metric-chip">
                <div class="qrc-metric-label">الحمل التشغيلي للدور W_w</div>
                <div class="qrc-metric-val" style="color:#34d399;">{inputs.w_working_ton_m2:.3f} طن/م²</div>
            </div>
            <div class="qrc-metric-chip">
                <div class="qrc-metric-label">فحص النحافة (He = {inputs.h_effective_cm:.0f} سم)</div>
                <div class="qrc-metric-val" style="font-size:13px;">{buckling_chip_html}</div>
            </div>
            <div class="qrc-metric-chip">
                <div class="qrc-metric-label">عدد التركيبات لكل تبويب</div>
                <div class="qrc-metric-val">{n_combos} نموذج</div>
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    # ── Top Results Toolbar: Quick Lookup Filter Bar + Excel Export Button ───
    all_lx_vals = sorted(
        {float(v) for df in schedules.values() for v in df["_lx_val"].tolist()}
    )
    all_ly_vals = sorted(
        {float(v) for df in schedules.values() for v in df["_ly_val"].tolist()}
    )

    ALL_OPTION = "عرض الكل (Show All)"
    lx_options = [ALL_OPTION] + [f"{v:.2f}" for v in all_lx_vals]
    ly_options = [ALL_OPTION] + [f"{v:.2f}" for v in all_ly_vals]

    f_col1, f_col2, f_col3 = st.columns([1.2, 1.2, 1.3], gap="small")
    with f_col1:
        sel_lx = st.selectbox(
            "🔍 تصفية شريحة التحميل Lx (م) — Filter Lx",
            options=lx_options,
            index=0,
            key="qrc_filter_lx",
        )
    with f_col2:
        sel_ly = st.selectbox(
            "🔍 تصفية شريحة التحميل Ly (م) — Filter Ly",
            options=ly_options,
            index=0,
            key="qrc_filter_ly",
        )
    with f_col3:
        st.markdown("<div style='height:26px;'></div>", unsafe_allow_html=True)
        excel_bytes = build_quick_rc_excel_bytes(inputs, schedules)
        excel_fname = f"Quick_RC_Design_{inputs.n_floors}F_fcu{int(inputs.fcu_kg_cm2)}_q{inputs.q_all_kg_cm2:.1f}.xlsx"
        st.download_button(
            label="📥 Export All Schedules to Excel (.xlsx)",
            data=excel_bytes,
            file_name=excel_fname,
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            use_container_width=True,
            type="primary",
            key="qrc_export_excel_btn",
        )

    # Color-Coding Legend
    st.markdown(
        """
        <div class="qrc-legend-bar">
            <span>دليل ألوان الجدول الموحد:</span>
            <span class="qrc-legend-pill" style="background:#f3f4f6;">⬜ شريحة التحميل (Tributary)</span>
            <span class="qrc-legend-pill" style="background:#eef6ff;">🟦 تصميم العمود (Column Design)</span>
            <span class="qrc-legend-pill" style="background:#eefaf3;">🟩 تصميم القاعدة (Footing PC &amp; RC)</span>
            <span class="qrc-legend-pill" style="background:#fef3c7; color:#92400e;">🟨 معدل للانبعاج (Buckling Adjusted)</span>
        </div>
        """,
        unsafe_allow_html=True,
    )

    # ── 3 Tabs: Interior / Edge / Corner ─────────────────────────────────────
    tab_int, tab_edge, tab_corner = st.tabs(
        [
            str(LOCATION_SPECS["interior"]["tab_label"]),
            str(LOCATION_SPECS["edge"]["tab_label"]),
            str(LOCATION_SPECS["corner"]["tab_label"]),
        ]
    )

    for tab_obj, loc_key in ((tab_int, "interior"), (tab_edge, "edge"), (tab_corner, "corner")):
        with tab_obj:
            spec = LOCATION_SPECS[loc_key]
            df_full = schedules[loc_key]

            df_filtered = df_full
            if sel_lx != ALL_OPTION:
                target_lx = float(sel_lx)
                df_filtered = df_filtered[df_filtered["_lx_val"].sub(target_lx).abs() < 1e-6]
            if sel_ly != ALL_OPTION:
                target_ly = float(sel_ly)
                df_filtered = df_filtered[df_filtered["_ly_val"].sub(target_ly).abs() < 1e-6]

            n_models_c = df_full[COL_COL_CODE].nunique()
            n_models_f = df_full[COL_FTG_CODE].nunique()
            st.caption(
                f"📌 {spec['desc']}  |  عرض {len(df_filtered)} من أصل {len(df_full)} صف  |  "
                f"نماذج الأعمدة: {n_models_c} | نماذج القواعد: {n_models_f}"
            )

            if df_filtered.empty:
                st.info(
                    "ℹ️ لا توجد صفوف مطابقة لقيم التصفية المختارة (Lx / Ly) داخل هذا التبويب. "
                    "اختر «عرض الكل (Show All)» أو جرب تبويباً آخر (داخلي / طرفي / ركني)."
                )
            else:
                styled = style_unified_schedule(df_filtered)
                table_height = min(680, max(220, 42 + len(df_filtered) * 36))
                st.dataframe(
                    styled,
                    use_container_width=True,
                    hide_index=True,
                    height=table_height,
                )
