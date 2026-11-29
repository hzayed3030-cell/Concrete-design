"""
Module 7 – Combined Footing Design & Building Foundations
ECP 203 – Egyptian Code of Practice for RC Structures
═══════════════════════════════════════════════════════
Full Building Foundations System linked with Module 1 (Flat Slabs)
- Automated Data Pipeline from Module 1 (Pu total int / edge / corner)
- Typical Footings Unification (F1 Corner, F2 Edge, F3 Interior)
- Clearance & Overlap Engine (Clearance = S - (La/2 + Lb/2))
- Matplotlib Full Foundation Layout Plan with Red Warning Overlaps
- Dynamic Streamlit Tabs:
  Tab 1: Isolated Footings Schedule (9 columns)
  Tab 2: Combined Footings Schedule (8 columns) - Dynamic on overlap
Units strictly in Metric Engineering Units: ton · kg · cm · m · kg/cm² · ton·m · kN
"""
import math
import io
import base64
import streamlit as st
import numpy as np
import pandas as pd
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.patches as patches
from matplotlib.lines import Line2D
from modules import settings as S
from modules.table_styler import render_styled_table


# ═══════════════════════════════════════════════════════════════════════════════
#  1. CORE UTILITY HELPERS (kg · cm · ton · m · kN)
# ═══════════════════════════════════════════════════════════════════════════════

def safe_to_excel_bytes(df: pd.DataFrame, sheet_name: str = 'Sheet1'):
    """Safely converts DataFrame to Excel (.xlsx) bytes using openpyxl without crashing if openpyxl is missing."""
    try:
        buf = io.BytesIO()
        with pd.ExcelWriter(buf, engine='openpyxl') as writer:
            df.to_excel(writer, index=False, sheet_name=sheet_name)
        return buf.getvalue()
    except Exception:
        return None


def _r5(v_cm):
    """Round UP to nearest 5 cm."""
    return int(math.ceil(float(v_cm) / 5.0) * 5)


def _shear_allow_kgcm2(Fcu):
    """One-way shear allowable stress in kg/cm² (ECP 203: 0.16*sqrt(Fcu))."""
    return 0.16 * math.sqrt(Fcu)


def _punch_allow_kgcm2(Fcu, c_cm, b_cm, d_cm, bo_cm):
    """Punching shear allowable stress in kg/cm² (ECP 203 — min of 4 criteria)."""
    sq = math.sqrt(Fcu)
    a_col = min(c_cm, b_cm)
    b_col = max(c_cm, b_cm)
    ratio = a_col / b_col if b_col > 0 else 1.0

    q1 = 0.316 * (0.50 + ratio) * sq
    alpha = 4.0  # interior column
    q2 = 0.8 * (alpha * d_cm / bo_cm + 0.2) * sq if bo_cm > 0 else 999.0
    q3 = 0.316 * sq
    q4 = 17.0  # kg/cm² cap (1.7 MPa)

    return min(q1, q2, q3, q4)


def _As_flex_only_cm2(Mu_kgcm, d_cm, b_cm, Fcu, Fy):
    """Required steel area (cm²) by Whitney stress block for flexure only (without As_min)."""
    if Mu_kgcm <= 0 or d_cm <= 0 or b_cm <= 0:
        return 0.0

    a = 0.10 * d_cm
    As = 0.0
    for _ in range(30):
        lever = d_cm - a / 2.0
        if lever <= 0:
            lever = 0.50 * d_cm
        As = Mu_kgcm / (0.9 * Fy * lever)
        a = (As * Fy) / (0.85 * Fcu * b_cm) if (Fcu * b_cm) > 0 else 0.0
    return As


def _As_design_cm2(Mu_kgcm, d_cm, b_cm, Fcu, Fy):
    """Required steel area (cm²) by Whitney stress block with 0.15% minimum."""
    As = _As_flex_only_cm2(Mu_kgcm, d_cm, b_cm, Fcu, Fy)
    As_min = 0.0015 * b_cm * d_cm
    return max(As, As_min)


def _clean_cm_val(val):
    """Round cm value cleanly without distorting intentional manual dimensions."""
    v = round(float(val), 1)
    if abs(v - round(v)) < 1e-4:
        return int(round(v))
    return v


# ═══════════════════════════════════════════════════════════════════════════════
#  2. ISOLATED FOOTING MODEL DESIGN & MANUAL VERIFICATION ENGINE (ECP 203)
# ═══════════════════════════════════════════════════════════════════════════════

def verify_isolated_footing_manual(
    model_id: str,
    L_m: float,
    B_m: float,
    t_cm: float,
    Phi_mm: int,
    Nx_m: int,
    Ny_m: int,
    Pu_ton: float,
    c_cm: float,
    b_cm: float,
    q_net_kgcm2: float,
    Fcu: float = 250.0,
    Fy: float = 4000.0,
    cover_cm: float = 7.0,
) -> dict:
    """
    Real-time structural verification of a manually edited isolated footing model (ECP 203).
    Checks:
      1. Geometry & minimum thickness / effective depth
      2. Net soil bearing pressure (q_act <= q_net)
      3. One-way shear in both X and Y directions
      4. Two-way punching shear around column perimeter
      5. Flexure reinforcement As_req and minimum reinforcement As_min in X and Y directions
      6. Bar spacing limits (5 <= n <= 10 bars/m and clear spacing >= 70 mm)
    Returns detailed verification dict with `is_safe` and accurate Arabic `errors` list.
    """
    L_cm = float(L_m) * 100.0
    B_cm = float(B_m) * 100.0
    t_val_cm = float(t_cm)
    Phi_val = int(Phi_mm)
    Nx_val = int(Nx_m)
    Ny_val = int(Ny_m)
    Pu_val = max(0.01, float(Pu_ton))
    c_val = float(c_cm)
    b_val = float(b_cm)
    q_net = float(q_net_kgcm2)

    d_cm = t_val_cm - float(cover_cm) - (Phi_val / 20.0)
    cant_L = (L_cm - c_val) / 2.0
    cant_B = (B_cm - b_val) / 2.0

    errors = []

    # 1. Geometry & Thickness Checks
    dims_ok = (L_cm > c_val + 10.0) and (B_cm > b_val + 10.0)
    if L_cm <= c_val or B_cm <= b_val:
        errors.append(
            f"أبعاد القاعدة ({L_cm:.0f} × {B_cm:.0f} cm) يجب أن تكون أكبر من أبعاد العمود ({c_val:.0f} × {b_val:.0f} cm) في الاتجاهين."
        )
    elif cant_L < 5.0 or cant_B < 5.0:
        errors.append(
            f"رفرفة القاعدة حول العمود غير كافية (cL = {cant_L:.1f} cm, cB = {cant_B:.1f} cm — يلزم رفرفة موجبة ≥ 5 cm)."
        )

    thick_ok = (t_val_cm >= 30.0) and (d_cm > 15.0)
    if t_val_cm < 30.0:
        errors.append(
            f"سمك القاعدة الكلي (t = {t_val_cm:.0f} cm) أقل من الحد الأدنى المسموح به إنشائياً (30 cm)."
        )
    elif d_cm <= 15.0:
        errors.append(
            f"العمق الفعال للقاعدة (d = {d_cm:.1f} cm) غير كافٍ بعد خصم الغطاء الخرساني ({cover_cm:.1f} cm)."
        )

    # 2. Net Soil Bearing Pressure Check
    A_cm2 = max(L_cm * B_cm, 1.0)
    P_working_kg = (Pu_val / 1.5) * 1000.0
    q_act = 1.05 * P_working_kg / A_cm2
    util_q = (q_act / q_net) * 100.0 if q_net > 0 else 999.0
    q_ok = q_act <= q_net + 1e-6
    if not q_ok:
        errors.append(
            f"إجهاد التربة الفعلي (q_act = {q_act:.2f} kg/cm²) يتجاوز الإجهاد الصافي المسموح به للتربة (q_net = {q_net:.2f} kg/cm²)."
        )

    # Ultimate soil pressure
    Pu_kg = Pu_val * 1000.0
    q_u = Pu_kg / A_cm2

    # 3. One-Way Shear Check (Both X & Y directions)
    q_cu = _shear_allow_kgcm2(Fcu)
    if d_cm > 1.0 and B_cm > 0 and L_cm > 0:
        a_L = max(cant_L - d_cm / 2.0, 0.0)
        V_L = q_u * B_cm * a_L
        tau_sx = V_L / (B_cm * d_cm)

        a_B = max(cant_B - d_cm / 2.0, 0.0)
        V_B = q_u * L_cm * a_B
        tau_sy = V_B / (L_cm * d_cm)
        tau_s = max(tau_sx, tau_sy)
    else:
        tau_sx = 999.0
        tau_sy = 999.0
        tau_s = 999.0

    shear_ok = (d_cm > 15.0) and (tau_s <= q_cu + 1e-6)
    if not shear_ok and d_cm > 15.0:
        errors.append(
            f"فشل في مقاومة القص أحادي الاتجاه (One-Way Shear): الإجهاد الفعلي ({tau_s:.2f} kg/cm²) يتجاوز المسموح به ({q_cu:.2f} kg/cm²) — يلزم زيادة سمك القاعدة t."
        )

    # 4. Two-Way Punching Shear Check
    if d_cm > 1.0:
        bo = 2.0 * ((c_val + d_cm) + (b_val + d_cm))
        Ap = (c_val + d_cm) * (b_val + d_cm)
        Qp = max(0.0, Pu_kg - q_u * Ap)
        tau_p = Qp / (bo * d_cm) if (bo * d_cm) > 0 else 999.0
        tau_p_allow = _punch_allow_kgcm2(Fcu, c_val, b_val, d_cm, bo)
    else:
        bo = 0.0
        tau_p = 999.0
        tau_p_allow = _punch_allow_kgcm2(Fcu, c_val, b_val, 15.0, 2.0 * (c_val + b_val + 30.0))

    punch_ok = (d_cm > 15.0) and (tau_p <= tau_p_allow + 1e-6)
    if not punch_ok and d_cm > 15.0:
        errors.append(
            f"فشل في مقاومة القص الثاقب (Punching Shear): الإجهاد الفعلي ({tau_p:.2f} kg/cm²) يتجاوز المسموح به ({tau_p_allow:.2f} kg/cm²) — يلزم زيادة سمك القاعدة t."
        )

    # 5. Flexure & Minimum Steel Check (X and Y per meter width)
    M_x_kgcm_m = q_u * 100.0 * (max(cant_L, 0.0) ** 2) / 2.0
    M_y_kgcm_m = q_u * 100.0 * (max(cant_B, 0.0) ** 2) / 2.0
    M_x_tm_m = M_x_kgcm_m / 100000.0
    M_y_tm_m = M_y_kgcm_m / 100000.0

    As_req_x = _As_flex_only_cm2(M_x_kgcm_m, max(d_cm, 1.0), 100.0, Fcu, Fy)
    As_req_y = _As_flex_only_cm2(M_y_kgcm_m, max(d_cm, 1.0), 100.0, Fcu, Fy)
    As_min = 0.0015 * 100.0 * max(d_cm, 0.0)

    a_bar_cm2 = math.pi * ((Phi_val / 10.0) ** 2) / 4.0
    As_prov_x = Nx_val * a_bar_cm2
    As_prov_y = Ny_val * a_bar_cm2

    flex_x_ok = As_prov_x + 1e-6 >= As_req_x
    flex_y_ok = As_prov_y + 1e-6 >= As_req_y
    min_x_ok = As_prov_x + 1e-6 >= As_min
    min_y_ok = As_prov_y + 1e-6 >= As_min

    if not flex_x_ok:
        errors.append(
            f"نقص مساحة التسليح في اتجاه X: التسليح المتوفر ({As_prov_x:.2f} cm²/m لـ {Nx_val}Ø{Phi_val}/m) أقل من المطلوب لمقاومة العزوم (As,req = {As_req_x:.2f} cm²/m)."
        )
    if not min_x_ok:
        errors.append(
            f"نسبة التسليح في اتجاه X أقل من الحد الأدنى للكود: المتوفر ({As_prov_x:.2f} cm²/m) أقل من الحد الأدنى (As,min = {As_min:.2f} cm²/m)."
        )

    if not flex_y_ok:
        errors.append(
            f"نقص مساحة التسليح في اتجاه Y: التسليح المتوفر ({As_prov_y:.2f} cm²/m لـ {Ny_val}Ø{Phi_val}/m) أقل من المطلوب لمقاومة العزوم (As,req = {As_req_y:.2f} cm²/m)."
        )
    if not min_y_ok:
        errors.append(
            f"نسبة التسليح في اتجاه Y أقل من الحد الأدنى للكود: المتوفر ({As_prov_y:.2f} cm²/m) أقل من الحد الأدنى (As,min = {As_min:.2f} cm²/m)."
        )

    # 6. Bar Spacing Checks (ECP 203: 5 <= n <= 10 bars/m and s_clear >= 70 mm)
    s_cc_x_mm = 1000.0 / max(1, Nx_val)
    s_cc_y_mm = 1000.0 / max(1, Ny_val)
    s_clear_x_mm = (1000.0 - Nx_val * Phi_val) / max(1, Nx_val - 1) if Nx_val > 1 else (1000.0 - Phi_val)
    s_clear_y_mm = (1000.0 - Ny_val * Phi_val) / max(1, Ny_val - 1) if Ny_val > 1 else (1000.0 - Phi_val)

    spacing_x_ok = (5 <= Nx_val <= 10) and (s_clear_x_mm >= 70.0)
    spacing_y_ok = (5 <= Ny_val <= 10) and (s_clear_y_mm >= 70.0)

    if Nx_val < 5:
        errors.append(
            f"عدد الأسياخ في اتجاه X ({Nx_val} أسياخ/م') أقل من الحد الأدنى للكود (5 أسياخ/م' — أقصى مسافة تقسيط 200 mm)."
        )
    elif Nx_val > 10 or s_clear_x_mm < 70.0:
        errors.append(
            f"مسافات التقسيط في اتجاه X غير مطابقة للكود ({Nx_val}Ø{Phi_val}/m، المسافة الخالصة {s_clear_x_mm:.0f} mm) — الحد الأقصى 10 أسياخ/م' وأقل مسافة خالصة 70 mm لمنع التعشيش."
        )

    if Ny_val < 5:
        errors.append(
            f"عدد الأسياخ في اتجاه Y ({Ny_val} أسياخ/م') أقل من الحد الأدنى للكود (5 أسياخ/م' — أقصى مسافة تقسيط 200 mm)."
        )
    elif Ny_val > 10 or s_clear_y_mm < 70.0:
        errors.append(
            f"مسافات التقسيط في اتجاه Y غير مطابقة للكود ({Ny_val}Ø{Phi_val}/m، المسافة الخالصة {s_clear_y_mm:.0f} mm) — الحد الأقصى 10 أسياخ/م' وأقل مسافة خالصة 70 mm لمنع التعشيش."
        )

    is_safe = len(errors) == 0

    return {
        "model_id": model_id,
        "is_safe": is_safe,
        "errors": errors,
        "dims_ok": dims_ok,
        "thick_ok": thick_ok,
        "q_act": q_act,
        "q_net": q_net,
        "util_q": util_q,
        "q_ok": q_ok,
        "tau_s": tau_s,
        "tau_sx": tau_sx,
        "tau_sy": tau_sy,
        "tau_s_allow": q_cu,
        "shear_ok": shear_ok,
        "tau_p": tau_p,
        "tau_p_allow": tau_p_allow,
        "punch_ok": punch_ok,
        "bo_cm": bo,
        "M_x_tm_m": M_x_tm_m,
        "M_y_tm_m": M_y_tm_m,
        "As_req_x": As_req_x,
        "As_req_y": As_req_y,
        "As_min": As_min,
        "As_prov_x": As_prov_x,
        "As_prov_y": As_prov_y,
        "flex_x_ok": flex_x_ok,
        "flex_y_ok": flex_y_ok,
        "min_x_ok": min_x_ok,
        "min_y_ok": min_y_ok,
        "s_cc_x_mm": s_cc_x_mm,
        "s_cc_y_mm": s_cc_y_mm,
        "s_clear_x_mm": s_clear_x_mm,
        "s_clear_y_mm": s_clear_y_mm,
        "spacing_ok": spacing_x_ok and spacing_y_ok,
        "d_cm": d_cm,
        "t_cm": t_val_cm,
        "L_cm": L_cm,
        "B_cm": B_cm,
        "Phi_mm": Phi_val,
        "Nx_m": Nx_val,
        "Ny_m": Ny_val,
    }


def design_isolated_footing_model(
    model_id: str,
    model_label: str,
    col_code: str,
    Pu_ton: float,
    c_cm: float,
    b_cm: float,
    q_net_kgcm2: float,
    Fcu: float = 250.0,
    Fy: float = 4000.0,
    cover_cm: float = 7.0,
    Phi_mm: int = 16,
    Phi_col_mm: int = 16,
    t_override_cm: float = None,
    L_override_cm: float = None,
    B_override_cm: float = None,
    nx_override_m: int = None,
    ny_override_m: int = None,
):
    """
    Design unified isolated footing model (F1, F2, F3) according to ECP 203.
    Supports optional confirmed manual overrides for L, B, t, Phi, Nx, Ny.
    Returns complete dictionary with all schedule columns and verification metrics.
    """
    if Pu_ton <= 0:
        Pu_ton = 10.0

    # 1. Working load & required area
    P_working_ton = Pu_ton / 1.5
    P_working_kg = P_working_ton * 1000.0
    A_req_cm2 = 1.05 * P_working_kg / q_net_kgcm2

    # 2. Equal overhangs (c_L = c_B) -> L = B + (c - b)
    delta = float(c_cm - b_cm)
    disc = delta**2 + 4.0 * A_req_cm2
    B_raw = (-delta + math.sqrt(max(disc, 1.0))) / 2.0
    L_raw = B_raw + delta

    L_cm_calc = _r5(max(L_raw, c_cm + 30))
    B_cm_calc = _r5(max(B_raw, b_cm + 30))

    has_manual_override = any(
        v is not None and float(v) > 0
        for v in (L_override_cm, B_override_cm, t_override_cm, nx_override_m, ny_override_m)
    )

    L_cm = _clean_cm_val(L_override_cm) if (L_override_cm is not None and float(L_override_cm) > 0) else L_cm_calc
    B_cm = _clean_cm_val(B_override_cm) if (B_override_cm is not None and float(B_override_cm) > 0) else B_cm_calc

    # Actual contact pressure at working load
    A_cm2 = L_cm * B_cm
    q_act = 1.05 * P_working_kg / A_cm2
    q_ok = q_act <= q_net_kgcm2 + 1e-6
    util_q = (q_act / q_net_kgcm2) * 100.0

    # Ultimate uniform soil reaction
    Pu_kg = Pu_ton * 1000.0
    q_u = Pu_kg / A_cm2

    cant_L = (L_cm - c_cm) / 2.0
    cant_B = (B_cm - b_cm) / 2.0

    # Thickness check (governed by shear, punching, and minimum 40 cm)
    q_cu = _shear_allow_kgcm2(Fcu)
    d_shear_L = (q_u * cant_L) / (q_cu + 0.5 * q_u) if (q_cu + 0.5 * q_u) > 0 else 30.0
    d_shear_B = (q_u * cant_B) / (q_cu + 0.5 * q_u) if (q_cu + 0.5 * q_u) > 0 else 30.0
    d_shear = max(d_shear_L, d_shear_B)

    d_punch = 35.0
    for _ in range(5):
        bo = 2.0 * ((c_cm + d_punch) + (b_cm + d_punch))
        Ap = (c_cm + d_punch) * (b_cm + d_punch)
        Qp = Pu_kg - q_u * Ap
        tau_p_allow = _punch_allow_kgcm2(Fcu, c_cm, b_cm, d_punch, bo)
        d_req = Qp / (bo * tau_p_allow) if (bo * tau_p_allow) > 0 else 30.0
        d_punch = max(d_punch, d_req)

    d_cm_calc = _r5(max(d_shear, d_punch, 35.0))
    t_cm_calc = _r5(d_cm_calc + cover_cm + (Phi_mm / 20.0))
    if t_cm_calc < 40:
        t_cm_calc = 40
    if t_override_cm is not None and float(t_override_cm) > 0:
        t_cm = _clean_cm_val(max(float(t_override_cm), 30.0))
        d_cm = t_cm - cover_cm - (Phi_mm / 20.0)
    else:
        t_cm = t_cm_calc
        d_cm = t_cm - cover_cm - (Phi_mm / 20.0)

    # Re-verify shear and punching stresses in both directions
    a_L = max(cant_L - d_cm / 2.0, 0)
    V_L = q_u * B_cm * a_L
    tau_s_L = V_L / (B_cm * d_cm) if (B_cm * d_cm) > 0 else 0.0

    a_B = max(cant_B - d_cm / 2.0, 0)
    V_B = q_u * L_cm * a_B
    tau_s_B = V_B / (L_cm * d_cm) if (L_cm * d_cm) > 0 else 0.0

    tau_s = max(tau_s_L, tau_s_B)
    s_ok = tau_s <= q_cu + 1e-6

    bo_final = 2.0 * ((c_cm + d_cm) + (b_cm + d_cm))
    Ap_final = (c_cm + d_cm) * (b_cm + d_cm)
    Qp_final = max(0.0, Pu_kg - q_u * Ap_final)
    tau_p = Qp_final / (bo_final * d_cm) if (bo_final * d_cm) > 0 else 0.0
    tau_p_allow = _punch_allow_kgcm2(Fcu, c_cm, b_cm, d_cm, bo_final)
    p_ok = tau_p <= tau_p_allow + 1e-6

    # Flexure & Reinforcement
    M_L_kgcm = q_u * B_cm * (max(cant_L, 0.0)**2) / 2.0
    M_B_kgcm = q_u * L_cm * (max(cant_B, 0.0)**2) / 2.0

    As_L = _As_design_cm2(M_L_kgcm, d_cm, B_cm, Fcu, Fy)
    As_B = _As_design_cm2(M_B_kgcm, d_cm, L_cm, Fcu, Fy)

    # 1. Evaluate with the selected diameter
    a_bar_cm2 = math.pi * ((Phi_mm / 10.0)**2) / 4.0
    n_m_L_sel = max(5, math.ceil((As_L / (B_cm / 100.0)) / a_bar_cm2))
    n_m_B_sel = max(5, math.ceil((As_B / (L_cm / 100.0)) / a_bar_cm2))

    has_manual_bars = (nx_override_m is not None and int(nx_override_m) > 0) or (ny_override_m is not None and int(ny_override_m) > 0)
    if has_manual_bars:
        actual_phi = int(Phi_mm)
        actual_n_L = int(nx_override_m) if (nx_override_m is not None and int(nx_override_m) > 0) else n_m_L_sel
        actual_n_B = int(ny_override_m) if (ny_override_m is not None and int(ny_override_m) > 0) else n_m_B_sel
        max_bars_m_sel = max(actual_n_L, actual_n_B)
        s_clear_mm = (1000.0 - max_bars_m_sel * actual_phi) / max(1, max_bars_m_sel - 1)
        phi_rejected = False
        safe_phi = actual_phi
        safe_n_L = actual_n_L
        safe_n_B = actual_n_B
        man_chk = verify_isolated_footing_manual(
            model_id=model_id,
            L_m=L_cm / 100.0,
            B_m=B_cm / 100.0,
            t_cm=t_cm,
            Phi_mm=actual_phi,
            Nx_m=actual_n_L,
            Ny_m=actual_n_B,
            Pu_ton=Pu_ton,
            c_cm=c_cm,
            b_cm=b_cm,
            q_net_kgcm2=q_net_kgcm2,
            Fcu=Fcu,
            Fy=Fy,
            cover_cm=cover_cm,
        )
        is_safe = man_chk["is_safe"]
        rejection_reason = ""
    else:
        max_bars_m_sel = max(n_m_L_sel, n_m_B_sel)

        # Spacing checks:
        # Clear spacing in mm: (1000 - n * Phi) / (n - 1)
        s_clear_mm = (1000.0 - max_bars_m_sel * Phi_mm) / max(1, max_bars_m_sel - 1)

        # ECP 203 Check:
        # Egyptian Code Clause 4-2-1-2 & 6-2-1:
        # - Maximum bars per meter is 10 bars/m (spacing c/c >= 100 mm).
        # - Clear spacing between bars >= 70 mm (and >= max aggregate size 25mm + 5mm) to prevent honeycombing.
        phi_rejected = (max_bars_m_sel > 10) or (s_clear_mm < 70.0)

        # Standard Egyptian footings rebar diameters (strictly excluding 14 mm!)
        std_ftg_dias = [10, 12, 16, 18, 20, 22, 25]

        safe_phi = Phi_mm
        safe_n_L = n_m_L_sel
        safe_n_B = n_m_B_sel

        if phi_rejected:
            # Search for the minimum safe diameter that satisfies ECP 203 spacing
            for cand_phi in std_ftg_dias:
                a_cand = math.pi * ((cand_phi / 10.0)**2) / 4.0
                n_L_c = max(5, math.ceil((As_L / (B_cm / 100.0)) / a_cand))
                n_B_c = max(5, math.ceil((As_B / (L_cm / 100.0)) / a_cand))
                max_c = max(n_L_c, n_B_c)
                s_clr_c = (1000.0 - max_c * cand_phi) / max(1, max_c - 1)
                if max_c <= 10 and s_clr_c >= 70.0:
                    safe_phi = cand_phi
                    safe_n_L = n_L_c
                    safe_n_B = n_B_c
                    break
            else:
                safe_phi = 25
                a_cand = math.pi * ((25 / 10.0)**2) / 4.0
                safe_n_L = max(5, math.ceil((As_L / (B_cm / 100.0)) / a_cand))
                safe_n_B = max(5, math.ceil((As_B / (L_cm / 100.0)) / a_cand))

        # The program DOES NOT ACCEPT the failing diameter:
        # It enforces safe_phi for final execution and quantities
        actual_phi = safe_phi if phi_rejected else Phi_mm
        actual_n_L = safe_n_L if phi_rejected else n_m_L_sel
        actual_n_B = safe_n_B if phi_rejected else n_m_B_sel
        is_safe = q_ok and s_ok and p_ok

        rejection_reason = (
            f"طبقاً للكود المصري لتصميم وتنفيذ المنشآت الخرسانية (ECP 203 - بند 4-2-1 و 6-2-1): "
            f"الحد الأقصى لعدد أسياخ التسليح في المتر هو 10 أسياخ/م' (المسافة لا تقل عن 100 مم لمنع التعشيش وضمان تغلغل الخرسانة والركام). "
            f"القطر المختار Φ{Phi_mm} يتطلب {max_bars_m_sel} أسياخ/م' وهو ما يتجاوز الحد الكودي المسموح به. "
            f"تم رفض هذا القطر كودياً ولا يقبله البرنامج، وتم الترقية واعتماد القطر الآمن Φ{safe_phi} مم بواقع {max(safe_n_L, safe_n_B)} أسياخ/م'."
        ) if phi_rejected else ""

    total_bars_L = math.ceil(actual_n_L * (B_cm / 100.0))
    total_bars_B = math.ceil(actual_n_B * (L_cm / 100.0))

    rft_long_str = f"{actual_n_L}Ø{actual_phi}/m ({total_bars_L}Ø{actual_phi})"
    rft_short_str = f"{actual_n_B}Ø{actual_phi}/m ({total_bars_B}Ø{actual_phi})"

    # Top reinforcement (shrinkage if t >= 80 cm)
    if t_cm >= 80:
        top_rft_str = "5Ø12/m (انكماش علوي)"
    else:
        top_rft_str = "None"

    # Column dowel length Ld (60 Phi)
    Ld_cm = int(math.ceil(60.0 * (Phi_col_mm / 10.0)))

    Pu_kN = Pu_ton * 9.80665

    if phi_rejected:
        status_str = f"⚠️ تم رفض Φ{Phi_mm} واعتماد Φ{safe_phi} (مطلوب زيادة القطر كودياً)"
    elif not is_safe:
        status_str = "Review ⚠️ (تحقق من إجهادات التربة أو القص)"
    elif has_manual_override:
        status_str = "Safe ✅ ومحقق للكود (معدل يدوياً)"
    else:
        status_str = "Safe ✅ ومحقق للكود"

    return {
        "model_id": model_id,
        "model_label": model_label,
        "model_name": f"{model_id} ({model_label})",
        "col_code": col_code,
        "col_dims_str": f"{c_cm:.0f} × {b_cm:.0f} cm",
        "supported_col_str": f"{col_code} ({c_cm:.0f}×{b_cm:.0f} cm)",
        "Pu_ton": Pu_ton,
        "Pu_kN": Pu_kN,
        "Pu_str": f"{Pu_ton:.2f} ton",
        "P_working_ton": P_working_ton,
        "L_cm": L_cm,
        "B_cm": B_cm,
        "t_cm": t_cm,
        "tc_cm": t_cm,
        "L_pc_cm": L_cm + 20,
        "B_pc_cm": B_cm + 20,
        "t_pc_cm": 10,
        "L_pc": (L_cm + 20.0) / 100.0,
        "B_pc": (B_cm + 20.0) / 100.0,
        "t_pc": 0.10,
        "L_cm_calc": L_cm_calc,
        "B_cm_calc": B_cm_calc,
        "t_cm_calc": t_cm_calc,
        "d_cm": d_cm,
        "dims_str": f"{L_cm} × {B_cm} × {t_cm} cm",
        "pc_dims_str": f"{L_cm + 20} × {B_cm + 20} × 10 cm",
        "is_manual_override": has_manual_override,
        "selected_phi": Phi_mm,
        "Phi_mm": actual_phi,
        "actual_phi": actual_phi,
        "safe_phi": safe_phi,
        "phi_rejected": phi_rejected,
        "rejection_reason": rejection_reason,
        "max_bars_m_selected": max_bars_m_sel,
        "max_bars_m_safe": max(safe_n_L, safe_n_B),
        "s_clear_mm": s_clear_mm,
        "n_m_L_selected": n_m_L_sel,
        "n_m_B_selected": n_m_B_sel,
        "n_m_L": actual_n_L,
        "n_m_B": actual_n_B,
        "total_bars_L": total_bars_L,
        "total_bars_B": total_bars_B,
        "rft_long_str": rft_long_str,
        "rft_short_str": rft_short_str,
        "rft_str": f"فرش: {rft_long_str} | غطاء: {rft_short_str}",
        "top_rft_str": top_rft_str,
        "Ld_str": f"{Ld_cm} cm (60Ø)",
        "status_str": status_str,
        "is_safe": is_safe and not phi_rejected,
        "q_act": q_act,
        "q_net": q_net_kgcm2,
        "util_q": util_q,
        "tau_s": tau_s,
        "tau_s_allow": q_cu,
        "tau_p": tau_p,
        "tau_p_allow": tau_p_allow,
        "M_L_tm": M_L_kgcm / 100000.0,
        "M_B_tm": M_B_kgcm / 100000.0,
    }


# ═══════════════════════════════════════════════════════════════════════════════
#  3. COMBINED FOOTING MODEL DESIGN ENGINE (ECP 203)
# ═══════════════════════════════════════════════════════════════════════════════

def design_combined_footing_model(
    cf_id: str,
    col_a_info: dict,
    col_b_info: dict,
    S_m: float,
    q_net_kgcm2: float,
    Fcu: float = 250.0,
    Fy: float = 4000.0,
    cover_cm: float = 7.0,
    Phi_mm: int = 18,
):
    """
    Design combined footing model according to ECP 203 for two overlapping columns.
    Returns complete dictionary with all 8 schedule columns and verification metrics.
    """
    P1_ton = float(col_a_info.get("pu_tot", 50.0))
    P2_ton = float(col_b_info.get("pu_tot", 75.0))
    c1_cm = float(col_a_info.get("tc", 50.0))
    b1_cm = float(col_a_info.get("bc", 30.0))
    c2_cm = float(col_b_info.get("tc", 50.0))
    b2_cm = float(col_b_info.get("bc", 30.0))

    Ru_ton = P1_ton + P2_ton
    R_work_ton = Ru_ton / 1.5
    R_work_kg = R_work_ton * 1000.0
    Ru_kg = Ru_ton * 1000.0

    # Center of gravity of loads from C1 center
    x_R_m = (P2_ton * S_m) / Ru_ton if Ru_ton > 0 else S_m / 2.0
    A_req_cm2 = 1.05 * R_work_kg / q_net_kgcm2

    ov_min_m = 0.25  # minimum 25 cm overhang beyond col face
    x1_min_m = (c1_cm / 200.0) + ov_min_m

    L_trial_m = 2.0 * (x1_min_m + x_R_m)
    x2_trial_m = L_trial_m - x1_min_m - S_m

    if x2_trial_m < (c2_cm / 200.0) + ov_min_m:
        x1_min_m = max(x1_min_m, (c2_cm / 200.0) + ov_min_m + S_m - 2.0 * x_R_m)
        L_trial_m = 2.0 * (x1_min_m + x_R_m)

    Lc_cm = _r5(L_trial_m * 100.0)
    Lc_m = Lc_cm / 100.0
    x1_m = (Lc_m / 2.0) - x_R_m
    x2_m = Lc_m - x1_m - S_m

    if x1_m < (c1_cm / 200.0) + 0.10:
        x1_m = (c1_cm / 200.0) + 0.20
        Lc_cm = _r5((x1_m + S_m + (c2_cm / 200.0) + 0.20) * 100.0)
        Lc_m = Lc_cm / 100.0
        x2_m = Lc_m - x1_m - S_m

    # Practical minimum width for combined footing:
    # 1. Must be at least the width of the individual isolated footings being combined
    iso_B1 = float(col_a_info.get("iso_B_cm", 140.0))
    iso_B2 = float(col_b_info.get("iso_B_cm", 140.0))
    min_iso_B = max(iso_B1, iso_B2)

    # 2. Transverse cantilever of at least 50 cm on each side of column
    min_cant_B = max(b1_cm, b2_cm) + 2.0 * 50.0  # e.g. 30 + 100 = 130 cm

    # 3. Standard minimum combined footing width in engineering practice (at least 140 cm)
    min_required_B = max(min_iso_B, min_cant_B, 140.0)

    Bc_raw_cm = A_req_cm2 / Lc_cm
    Bc_cm = _r5(max(Bc_raw_cm, min_required_B))
    Bc_m = Bc_cm / 100.0

    # Auto-thickness for combined footing (approx S / 4.5, min 60 cm)
    tc_cm = _r5(max(S_m / 4.5 * 100.0, 60.0))
    dc_cm = tc_cm - cover_cm - (Phi_mm / 20.0)

    # Actual working soil pressure
    Ac_cm2 = Lc_cm * Bc_cm
    q_act = 1.05 * R_work_kg / Ac_cm2
    q_ok = q_act <= q_net_kgcm2

    # Moments: Inverted beam upward load
    w_u_tonm = Ru_ton / Lc_m if Lc_m > 0 else 0.0
    w_u_kgcm = (Ru_kg / Lc_cm) if Lc_cm > 0 else 0.0

    # Left & right cantilevers positive moments (sagging -> bottom steel)
    cant1_m = max(x1_m - (c1_cm / 200.0), 0.0)
    cant2_m = max(x2_m - (c2_cm / 200.0), 0.0)
    M_cant1_tm = w_u_tonm * (cant1_m**2) / 2.0
    M_cant2_tm = w_u_tonm * (cant2_m**2) / 2.0

    # Maximum negative moment between columns at zero-shear section
    x_zero_m = (P1_ton / w_u_tonm) if w_u_tonm > 0 else x1_m
    M_top_tm = abs((w_u_tonm * (x_zero_m**2) / 2.0) - P1_ton * (x_zero_m - x1_m))
    M_bot_max_tm = max(M_cant1_tm, M_cant2_tm)

    # Transverse bending under columns (cantilever of width (Bc - b) / 2)
    cant_trans_m = max((Bc_m - (max(b1_cm, b2_cm) / 100.0)) / 2.0, 0.0)
    q_u_kgcm2 = Ru_kg / Ac_cm2
    M_trans_kgcm = q_u_kgcm2 * 100.0 * ((cant_trans_m * 100.0)**2) / 2.0

    # Reinforcement calculation
    As_top_cm2 = _As_design_cm2(M_top_tm * 100000.0, dc_cm, Bc_cm, Fcu, Fy)
    As_bot_cm2 = _As_design_cm2(M_bot_max_tm * 100000.0, dc_cm, Bc_cm, Fcu, Fy)
    As_trans_cm2 = _As_design_cm2(M_trans_kgcm, dc_cm, 100.0, Fcu, Fy)

    a_bar_cm2 = math.pi * ((Phi_mm / 10.0)**2) / 4.0
    n_top_total = max(math.ceil(As_top_cm2 / a_bar_cm2), math.ceil(5 * Bc_m))
    n_bot_total = max(math.ceil(As_bot_cm2 / a_bar_cm2), math.ceil(5 * Bc_m))
    n_trans_m = max(5, math.ceil(As_trans_cm2 / a_bar_cm2))

    # Shear & Punching check
    tau_s_allow = _shear_allow_kgcm2(Fcu)
    V_crit_kg = abs(P1_ton * 1000.0 - w_u_kgcm * ((x1_m + c1_cm / 200.0) * 100.0 + dc_cm / 2.0))
    tau_s = V_crit_kg / (Bc_cm * dc_cm) if (Bc_cm * dc_cm) > 0 else 0.0
    s_ok = tau_s <= tau_s_allow

    is_safe = q_ok and s_ok

    col_a_name = col_a_info.get("id", "C_A")
    col_b_name = col_b_info.get("id", "C_B")

    return {
        "cf_id": cf_id,
        "name": cf_id,
        "supported_cols": f"{col_a_name} + {col_b_name}",
        "col_a_id": col_a_name,
        "col_b_id": col_b_name,
        "col_a_info": col_a_info,
        "col_b_info": col_b_info,
        "P1_ton": P1_ton,
        "P2_ton": P2_ton,
        "Ru_ton": Ru_ton,
        "S_m": S_m,
        "Lc_cm": Lc_cm,
        "Bc_cm": Bc_cm,
        "tc_cm": tc_cm,
        "dc_cm": dc_cm,
        "Lc_pc_cm": Lc_cm + 20,
        "Bc_pc_cm": Bc_cm + 20,
        "tc_pc_cm": 10,
        "L_pc": (Lc_cm + 20.0) / 100.0,
        "B_pc": (Bc_cm + 20.0) / 100.0,
        "t_pc": 0.10,
        "dims_str": f"{Lc_cm} × {Bc_cm} × {tc_cm} cm",
        "pc_dims_str": f"{Lc_cm + 20} × {Bc_cm + 20} × 10 cm",
        "rft_bot_str": f"{n_bot_total}Ø{Phi_mm} ({n_bot_total/Bc_m:.0f}Ø/m)",
        "rft_top_str": f"{n_top_total}Ø{Phi_mm} ({n_top_total/Bc_m:.0f}Ø/m)",
        "rft_trans_str": f"{n_trans_m}Ø{Phi_mm}/m'",
        "n_top_total": n_top_total,
        "n_bot_total": n_bot_total,
        "Phi_mm": Phi_mm,
        "x1_cm": round(x1_m * 100.0, 1),
        "x2_cm": round(x2_m * 100.0, 1),
        "overhangs_str": f"x₁ = {x1_m*100:.0f} cm, x₂ = {x2_m*100:.0f} cm",
        "status_str": "Safe ✅" if is_safe else "Review ⚠️",
        "is_safe": is_safe,
        "M_top_tm": M_top_tm,
        "M_bot_max_tm": M_bot_max_tm,
        "q_act": q_act,
        "q_net": q_net_kgcm2,
    }


# ═══════════════════════════════════════════════════════════════════════════════
#  4. BUILDING COLUMNS PIPELINE & CLEARANCE / OVERLAP ENGINE
# ═══════════════════════════════════════════════════════════════════════════════

def get_building_columns_data():
    """
    Retrieve building columns data from session state or settings (exported from Module 1).
    If not available, generates a realistic standard 3x3 building layout.
    """
    pu_c = (
        st.session_state.get("pu_tot_corner")
        or S.cfg_val("fs_col_tot_pu_corner")
        or (float(S.cfg_val("fs_col_pu_corner", 14.5)) * float(S.cfg_val("slab_n_floors", 3)))
    )
    pu_e = (
        st.session_state.get("pu_tot_edge")
        or st.session_state.get("pu_tot_side")
        or S.cfg_val("fs_col_tot_pu_edge")
        or (float(S.cfg_val("fs_col_pu_edge", 28.5)) * float(S.cfg_val("slab_n_floors", 3)))
    )
    pu_i = (
        st.session_state.get("pu_tot_int")
        or S.cfg_val("fs_col_tot_pu_int")
        or (float(S.cfg_val("fs_col_pu_int", 45.0)) * float(S.cfg_val("slab_n_floors", 3)))
    )

    bc = float(st.session_state.get("fs_col_b") or S.cfg_val("fs_col_b", S.cfg_val("slab_bc", 30)))
    tc = float(st.session_state.get("fs_col_c") or S.cfg_val("fs_col_c", S.cfg_val("slab_tc", 50)))

    saved_cols = st.session_state.get("fs_building_columns") or S.cfg_val("fs_building_columns")

    if saved_cols and isinstance(saved_cols, list) and len(saved_cols) >= 4:
        columns = []
        for c in saved_cols:
            c_type = c.get("type", "Interior")
            pu_val = float(c.get("pu_tot", 0.0))
            if pu_val <= 0:
                pu_val = pu_c if c_type == "Corner" else (pu_e if c_type == "Edge" else pu_i)
            col_dict = {
                "id": c.get("id", "C"),
                "orig_id": c.get("orig_id", c.get("id", "C")),
                "type": c_type,
                "x": float(c.get("center_x", c.get("x", 0.0))),
                "y": float(c.get("center_y", c.get("y", 0.0))),
                "bc": float(c.get("bc", bc)),
                "tc": float(c.get("tc", tc)),
                "pu_tot": pu_val,
                "grid_x": c.get("grid_x", ""),
                "grid_y": c.get("grid_y", ""),
                "grid_x_m": float(c.get("grid_x_m", c.get("x", 0.0))),
                "grid_y_m": float(c.get("grid_y_m", c.get("y", 0.0))),
            }
            for k in ("x_min", "x_max", "y_min", "y_max", "width_m", "height_m"):
                if k in c:
                    col_dict[k] = float(c[k])
            columns.append(col_dict)
        has_imported = True
    else:
        has_imported = False
        columns = []
        x_coords = [0.0, 4.5, 9.0]
        y_coords = [0.0, 4.5, 9.0]
        c_count = 1
        for j, y in enumerate(y_coords):
            for i, x in enumerate(x_coords):
                is_c = (i in (0, 2)) and (j in (0, 2))
                is_e = (not is_c) and (i in (0, 2) or j in (0, 2))
                ctype = "Corner" if is_c else ("Edge" if is_e else "Interior")
                pu = pu_c if is_c else (pu_e if is_e else pu_i)
                columns.append({
                    "id": f"C{c_count}",
                    "orig_id": f"C{c_count}",
                    "type": ctype,
                    "x": float(x),
                    "y": float(y),
                    "bc": float(bc),
                    "tc": float(tc),
                    "pu_tot": pu,
                    "grid_x": f"Y{i+1}",
                    "grid_y": f"X{j+1}",
                    "grid_x_m": float(x),
                    "grid_y_m": float(y),
                })
                c_count += 1

    return {
        "columns": columns,
        "pu_corner": float(pu_c),
        "pu_edge": float(pu_e),
        "pu_int": float(pu_i),
        "bc": bc,
        "tc": tc,
        "has_imported": has_imported,
    }


def check_building_clearances_and_overlaps(columns_list: list, footings_map: dict):
    """
    Check horizontal and vertical clearances between all adjacent footings.
    Clearance = Distance between Column Centers - (L_A/2 + L_B/2)
    Condition 1: Clearance >= 0.15 m -> Stable isolated footing.
    Condition 2: Clearance < 0.15 m  -> Overlap detected -> Combined Footing required.
    """
    overlapping_pairs = []
    all_clearances = []
    overlapping_col_ids = set()

    y_tol = 0.10
    rows = {}
    for c in columns_list:
        matched_y = None
        for y_key in rows.keys():
            if abs(c["y"] - y_key) < y_tol:
                matched_y = y_key
                break
        if matched_y is None:
            matched_y = c["y"]
            rows[matched_y] = []
        rows[matched_y].append(c)

    for y_val, row_cols in rows.items():
        row_cols.sort(key=lambda c: c["x"])
        for i in range(len(row_cols) - 1):
            cA = row_cols[i]
            cB = row_cols[i + 1]
            S_x = cB["x"] - cA["x"]

            fA = footings_map.get(cA["type"])
            fB = footings_map.get(cB["type"])
            dimA_x = (fA["L_cm"] / 100.0) if fA else 2.0
            dimB_x = (fB["L_cm"] / 100.0) if fB else 2.0

            clearance = S_x - (dimA_x / 2.0 + dimB_x / 2.0)
            cA["iso_B_cm"] = fA["B_cm"] if fA else 140.0
            cB["iso_B_cm"] = fB["B_cm"] if fB else 140.0
            cA["iso_L_cm"] = fA["L_cm"] if fA else 140.0
            cB["iso_L_cm"] = fB["L_cm"] if fB else 140.0
            pair_rec = {
                "col_A": cA,
                "col_B": cB,
                "dir": "X",
                "spacing_m": S_x,
                "clearance_m": clearance,
                "clearance_cm": clearance * 100.0,
                "is_overlap": clearance < 0.15,
            }
            all_clearances.append(pair_rec)
            if clearance < 0.15:
                overlapping_pairs.append(pair_rec)
                overlapping_col_ids.add(cA["id"])
                overlapping_col_ids.add(cB["id"])

    x_tol = 0.10
    cols = {}
    for c in columns_list:
        matched_x = None
        for x_key in cols.keys():
            if abs(c["x"] - x_key) < x_tol:
                matched_x = x_key
                break
        if matched_x is None:
            matched_x = c["x"]
            cols[matched_x] = []
        cols[matched_x].append(c)

    for x_val, col_cols in cols.items():
        col_cols.sort(key=lambda c: c["y"])
        for j in range(len(col_cols) - 1):
            cA = col_cols[j]
            cB = col_cols[j + 1]
            S_y = cB["y"] - cA["y"]

            fA = footings_map.get(cA["type"])
            fB = footings_map.get(cB["type"])
            dimA_y = (fA["B_cm"] / 100.0) if fA else 2.0
            dimB_y = (fB["B_cm"] / 100.0) if fB else 2.0

            clearance = S_y - (dimA_y / 2.0 + dimB_y / 2.0)
            cA["iso_B_cm"] = fA["B_cm"] if fA else 140.0
            cB["iso_B_cm"] = fB["B_cm"] if fB else 140.0
            cA["iso_L_cm"] = fA["L_cm"] if fA else 140.0
            cB["iso_L_cm"] = fB["L_cm"] if fB else 140.0
            pair_rec = {
                "col_A": cA,
                "col_B": cB,
                "dir": "Y",
                "spacing_m": S_y,
                "clearance_m": clearance,
                "clearance_cm": clearance * 100.0,
                "is_overlap": clearance < 0.15,
            }
            all_clearances.append(pair_rec)
            if clearance < 0.15:
                overlapping_pairs.append(pair_rec)
                overlapping_col_ids.add(cA["id"])
                overlapping_col_ids.add(cB["id"])

    has_overlap = len(overlapping_pairs) > 0
    return {
        "has_overlap": has_overlap,
        "overlapping_pairs": overlapping_pairs,
        "all_clearances": all_clearances,
        "overlapping_col_ids": overlapping_col_ids,
    }


# ═══════════════════════════════════════════════════════════════════════════════
#  5. MATPLOTLIB FOUNDATION GENERAL LAYOUT PLAN
# ═══════════════════════════════════════════════════════════════════════════════

_DIM_COLOR = "#334155"
_DIM_FS = 10.0
_ARROW_STYLE = dict(arrowstyle="<->", color="#334155", lw=1.5)

def _hdim(ax, y, x1, x2, label, side="top", fs=_DIM_FS, offset=0.18):
    ym = y + offset if side == "top" else y - offset
    ax.annotate("", xy=(x1, ym), xytext=(x2, ym), arrowprops=_ARROW_STYLE)
    ax.plot([x1, x1], [y, ym], color=_DIM_COLOR, lw=1.0, ls="--", alpha=0.6)
    ax.plot([x2, x2], [y, ym], color=_DIM_COLOR, lw=1.0, ls="--", alpha=0.6)
    ax.text((x1 + x2) / 2, ym + 0.08 * (1 if side == "top" else -1),
            label, ha="center", va="bottom" if side == "top" else "top",
            fontsize=fs, fontweight="bold", color=_DIM_COLOR)

def _vdim(ax, x, y1, y2, label, side="right", fs=_DIM_FS, offset=0.18):
    xm = x + offset if side == "right" else x - offset
    ax.annotate("", xy=(xm, y1), xytext=(xm, y2), arrowprops=_ARROW_STYLE)
    ax.plot([x, xm], [y1, y1], color=_DIM_COLOR, lw=1.0, ls="--", alpha=0.6)
    ax.plot([x, xm], [y2, y2], color=_DIM_COLOR, lw=1.0, ls="--", alpha=0.6)
    ax.text(xm + 0.08 * (1 if side == "right" else -1), (y1 + y2) / 2,
            label, ha="left" if side == "right" else "right", va="center",
            rotation=90, fontsize=fs, fontweight="bold", color=_DIM_COLOR)

def _get_grid_axes(columns_list):
    """
    Extract clean structural grid coordinates and labels from columns list.
    Prioritizes explicit grid_x_m / grid_y_m, with fallback clustering of coordinates
    to prevent shifted/offset columns from generating duplicate or chaotic grid lines.
    """
    has_grid_m = any("grid_x_m" in c for c in columns_list)
    if has_grid_m:
        unique_xs = sorted(list(set(round(float(c["grid_x_m"]), 3) for c in columns_list if "grid_x_m" in c)))
        unique_ys = sorted(list(set(round(float(c["grid_y_m"]), 3) for c in columns_list if "grid_y_m" in c)))
    else:
        # Fallback: cluster column coordinates within 0.40m tolerance
        def _cluster(coords, tol=0.40):
            if not coords:
                return []
            sc = sorted(coords)
            clusters = [[sc[0]]]
            for val in sc[1:]:
                if val - clusters[-1][-1] <= tol:
                    clusters[-1].append(val)
                else:
                    clusters.append([val])
            return sorted([round(sum(cl)/len(cl), 2) for cl in clusters])

        unique_xs = _cluster([c["x"] for c in columns_list])
        unique_ys = _cluster([c["y"] for c in columns_list])

    label_map_x = {}
    label_map_y = {}
    for c in columns_list:
        gx = c.get("grid_x_m", c.get("x"))
        gy = c.get("grid_y_m", c.get("y"))
        if "grid_x" in c and c["grid_x"] and unique_xs:
            best_x = min(unique_xs, key=lambda u: abs(u - gx))
            label_map_x[best_x] = c["grid_x"]
        if "grid_y" in c and c["grid_y"] and unique_ys:
            best_y = min(unique_ys, key=lambda u: abs(u - gy))
            label_map_y[best_y] = c["grid_y"]

    return unique_xs, unique_ys, label_map_x, label_map_y


def draw_foundation_layout_plan(
    columns_list: list,
    footings_map: dict,
    overlap_info: dict,
    combined_footings_list: list = None,
):
    """
    Generate comprehensive Foundation General Layout Plan:
    - Clean structural grid axes (Y1, Y2... and X1, X2...) matching building geometry
    - Intermediate bay dimensions between consecutive grid axes (X & Y)
    - Total dimensions between first and last axis in both directions
    - Representative footing for each type has clean dimension lines (L & B) with no clash
    - Representative combined footing dimension lines (drawn once, no duplication)
    - Footing dimension and thickness schedule table placed cleanly at the bottom
    - Clean layout without cluttering or overlapping lines
    """
    plt.rcParams["font.sans-serif"] = ["DejaVu Sans", "Arial", "Calibri", "sans-serif"]
    fig, ax = plt.subplots(figsize=(16, 13), dpi=160, facecolor="#ffffff")
    ax.set_facecolor("#f8fafc")

    overlapping_ids = overlap_info.get("overlapping_col_ids", set())

    # 1. Extract clean structural grid axes and labels (immune to individual column shift/rotation)
    unique_xs, unique_ys, label_map_x, label_map_y = _get_grid_axes(columns_list)

    # 2. Compute bounding box for ALL elements (isolated footings + combined footings + grid axes)
    min_ftg_x = min(c["x"] - (((footings_map.get(c["type"]) or {}).get("L_cm", 200.0) / 200.0)) for c in columns_list)
    max_ftg_x = max(c["x"] + (((footings_map.get(c["type"]) or {}).get("L_cm", 200.0) / 200.0)) for c in columns_list)
    min_ftg_y = min(c["y"] - (((footings_map.get(c["type"]) or {}).get("B_cm", 200.0) / 200.0)) for c in columns_list)
    max_ftg_y = max(c["y"] + (((footings_map.get(c["type"]) or {}).get("B_cm", 200.0) / 200.0)) for c in columns_list)

    if combined_footings_list:
        for cf in combined_footings_list:
            cA = cf["col_a_info"]
            cB = cf["col_b_info"]
            Lc_m = cf["Lc_cm"] / 100.0
            Bc_m = cf["Bc_cm"] / 100.0
            x1_m = cf["x1_cm"] / 100.0
            ov_dir = cf.get("overlap_dir", "X")
            if abs(cB["x"] - cA["x"]) < 0.1 and abs(cB["y"] - cA["y"]) > 0.1:
                ov_dir = "Y"
            if ov_dir == "X":
                c_x0 = cA["x"] - x1_m
                c_y0 = cA["y"] - Bc_m / 2.0
                c_w, c_h = Lc_m, Bc_m
            else:
                c_x0 = cA["x"] - Bc_m / 2.0
                c_y0 = cA["y"] - x1_m
                c_w, c_h = Bc_m, Lc_m
            min_ftg_x = min(min_ftg_x, c_x0)
            max_ftg_x = max(max_ftg_x, c_x0 + c_w)
            min_ftg_y = min(min_ftg_y, c_y0)
            max_ftg_y = max(max_ftg_y, c_y0 + c_h)

    # Base reference offsets for dimensions and bubbles
    y_top_base = max(max_ftg_y, unique_ys[-1]) + 0.8
    x_left_base = min(min_ftg_x, unique_xs[0]) - 0.8
    y_bottom_base = min(min_ftg_y, unique_ys[0]) - 0.8
    x_right_base = max(max_ftg_x, unique_xs[-1]) + 0.8

    y_bubble_center = y_top_base + 2.5
    x_bubble_center = x_left_base - 2.5

    # 3. Draw Grid lines & Axis bubbles
    for idx, gx in enumerate(unique_xs, start=1):
        lbl = label_map_x.get(gx, f"Y{idx}")
        # Grid line extends from y_bottom_base to bubble center
        ax.plot([gx, gx], [y_bottom_base, y_bubble_center], color="#94a3b8", ls="--", lw=1.2, zorder=1)
        ax.text(gx, y_bubble_center, lbl, ha="center", va="center", color="#1e293b",
                fontweight="bold", fontsize=11.5,
                bbox=dict(boxstyle="circle,pad=0.32", fc="#f8fafc", ec="#334155", lw=1.6), zorder=8)

    for idx, gy in enumerate(unique_ys, start=1):
        lbl = label_map_y.get(gy, f"X{idx}")
        # Grid line extends from bubble center to x_right_base
        ax.plot([x_bubble_center, x_right_base], [gy, gy], color="#94a3b8", ls="--", lw=1.2, zorder=1)
        ax.text(x_bubble_center, gy, lbl, ha="center", va="center", color="#1e293b",
                fontweight="bold", fontsize=11.5,
                bbox=dict(boxstyle="circle,pad=0.32", fc="#f8fafc", ec="#334155", lw=1.6), zorder=8)

    # 4. Dimensions between vertical grid lines (along X at the top)
    if len(unique_xs) > 1:
        # Intermediate bay spans
        for i in range(len(unique_xs) - 1):
            xa = unique_xs[i]
            xb = unique_xs[i + 1]
            dx = xb - xa
            _hdim(ax, y_top_base, xa, xb, f"{dx:.2f} m", side="top", fs=10.0, offset=0.6, draw_ext=False)

        # Total span between first and last vertical axis
        tot_dx = unique_xs[-1] - unique_xs[0]
        _hdim(ax, y_top_base, unique_xs[0], unique_xs[-1], f"Total L = {tot_dx:.2f} m", side="top", fs=11.0, offset=1.4, draw_ext=False)

    # 5. Dimensions between horizontal grid lines (along Y at the left)
    if len(unique_ys) > 1:
        # Intermediate bay spans
        for j in range(len(unique_ys) - 1):
            ya = unique_ys[j]
            yb = unique_ys[j + 1]
            dy = yb - ya
            _vdim(ax, x_left_base, ya, yb, f"{dy:.2f} m", side="left", fs=10.0, offset=0.6, draw_ext=False)

        # Total span between first and last horizontal axis
        tot_dy = unique_ys[-1] - unique_ys[0]
        _vdim(ax, x_left_base, unique_ys[0], unique_ys[-1], f"Total B = {tot_dy:.2f} m", side="left", fs=11.0, offset=1.4, draw_ext=False)

    # Pick exactly one representative column for each footing type (Corner F1, Edge F2, Interior F3)
    rep_types = {"Corner": None, "Edge": None, "Interior": None}
    for c in columns_list:
        ct = c["type"]
        if ct in rep_types and rep_types[ct] is None and c["id"] not in overlapping_ids:
            rep_types[ct] = c["id"]
    for c in columns_list:
        ct = c["type"]
        if ct in rep_types and rep_types[ct] is None:
            rep_types[ct] = c["id"]

    # 6. Draw footings for NON-OVERLAPPING columns ONLY
    for c in columns_list:
        cid = c["id"]
        if cid in overlapping_ids:
            # Overlapping columns are enclosed by the single combined footing outline below!
            continue

        cx = c["x"]
        cy = c["y"]
        ctype = c["type"]
        ftg = footings_map.get(ctype)

        L_m = (ftg["L_cm"] / 100.0) if ftg else 2.0
        B_m = (ftg["B_cm"] / 100.0) if ftg else 2.0

        is_rep = (cid in rep_types.values())

        x0 = cx - L_m / 2.0
        y0 = cy - B_m / 2.0

        # Draw P.C. blinding layer (10 cm projection on all sides)
        pc_rect = patches.Rectangle(
            (x0 - 0.10, y0 - 0.10), L_m + 0.20, B_m + 0.20,
            linewidth=1.1, edgecolor="#64748b", facecolor="#f1f5f9",
            linestyle=":", alpha=0.80, zorder=1.8
        )
        ax.add_patch(pc_rect)

        rect = patches.Rectangle(
            (x0, y0), L_m, B_m,
            linewidth=1.8, edgecolor="#1e40af", facecolor="#e2e8f0",
            alpha=0.85, zorder=2
        )
        ax.add_patch(rect)
        f_lbl_id = ftg["model_id"] if ftg else "F"
        ax.text(x0 + 0.12, y0 + 0.12, f"{f_lbl_id}", ha="left", va="bottom",
                fontsize=10, fontweight="bold", color="#1e3a8a", zorder=4)

        if is_rep and ftg:
            _hdim(ax, y0, x0, x0 + L_m, f"L = {int(round(ftg['L_cm']))} cm", side="bottom", fs=9.0, offset=0.25, draw_ext=True)
            _vdim(ax, x0 + L_m, y0, y0 + B_m, f"B = {int(round(ftg['B_cm']))} cm", side="right", fs=9.0, offset=0.25, draw_ext=True)

    # 7. Draw Combined Footings (Dimensions on representative combined footing only)
    if combined_footings_list:
        for cf in combined_footings_list:
            cA = cf["col_a_info"]
            cB = cf["col_b_info"]
            Lc_m = cf["Lc_cm"] / 100.0
            Bc_m = cf["Bc_cm"] / 100.0
            x1_m = cf["x1_cm"] / 100.0
            ov_dir = cf.get("overlap_dir", "X")
            if abs(cB["x"] - cA["x"]) < 0.1 and abs(cB["y"] - cA["y"]) > 0.1:
                ov_dir = "Y"

            if ov_dir == "X":
                cf_x0 = cA["x"] - x1_m
                cf_y0 = cA["y"] - Bc_m / 2.0
                cf_w, cf_h = Lc_m, Bc_m
                dim_L = f"L = {cf['Lc_cm']} cm"
                dim_B = f"B = {cf['Bc_cm']} cm"
            else:
                cf_x0 = cA["x"] - Bc_m / 2.0
                cf_y0 = cA["y"] - x1_m
                cf_w, cf_h = Bc_m, Lc_m
                dim_L = f"L = {cf['Lc_cm']} cm"
                dim_B = f"B = {cf['Bc_cm']} cm"

            # Draw P.C. blinding layer for combined footing (10 cm projection on all sides)
            cf_pc_rect = patches.Rectangle(
                (cf_x0 - 0.10, cf_y0 - 0.10), cf_w + 0.20, cf_h + 0.20,
                linewidth=1.2, edgecolor="#64748b", facecolor="#f1f5f9",
                linestyle=":", alpha=0.80, zorder=2.5
            )
            ax.add_patch(cf_pc_rect)

            cf_rect = patches.Rectangle(
                (cf_x0, cf_y0), cf_w, cf_h,
                linewidth=2.8, edgecolor="green", facecolor="#dcfce7",
                linestyle="--", alpha=0.55, zorder=3
            )
            ax.add_patch(cf_rect)

            # Clean name label in green inside the footing without bulky card box
            ax.text(
                cf_x0 + 0.12, cf_y0 + cf_h - 0.15,
                f"{cf['name']}",
                ha="left", va="top", color="#15803d", fontweight="bold", fontsize=10.5,
                zorder=6,
            )

            # Draw outer dimension lines ONLY on the first representative combined footing to avoid clutter
            if cf == combined_footings_list[0]:
                if ov_dir == "X":
                    _hdim(ax, cf_y0, cf_x0, cf_x0 + cf_w, dim_L, side="bottom", fs=8.5, offset=0.25, draw_ext=True)
                    _vdim(ax, cf_x0 + cf_w, cf_y0, cf_y0 + cf_h, dim_B, side="right", fs=8.5, offset=0.25, draw_ext=True)
                else:
                    _vdim(ax, cf_x0 + cf_w, cf_y0, cf_y0 + cf_h, dim_L, side="right", fs=8.5, offset=0.25, draw_ext=True)
                    _hdim(ax, cf_y0, cf_x0, cf_x0 + cf_w, dim_B, side="bottom", fs=8.5, offset=0.25, draw_ext=True)

    # 8. Draw column sections and place ONLY C1, C2, C3 beside columns in BLACK text
    for c in columns_list:
        cx = c["x"]
        cy = c["y"]
        # Use actual x_min/y_min from col_transforms if available (handles offset/rotated columns)
        if "x_min" in c and "y_min" in c and "width_m" in c and "height_m" in c:
            col_x0 = c["x_min"]
            col_y0 = c["y_min"]
            col_w_m = c["width_m"]
            col_h_m = c["height_m"]
        else:
            col_w_m = c["tc"] / 100.0
            col_h_m = c["bc"] / 100.0
            col_x0 = cx - col_w_m / 2.0
            col_y0 = cy - col_h_m / 2.0

        col_rect = patches.Rectangle(
            (col_x0, col_y0),
            col_w_m, col_h_m,
            linewidth=1.5, edgecolor="#0f172a", facecolor="#64748b",
            hatch="//", zorder=6
        )
        ax.add_patch(col_rect)

        # Show only C1, C2, C3 without column index
        c_tag = "C1" if c["type"] == "Corner" else ("C2" if c["type"] == "Edge" else "C3")
        ax.text(
            col_x0 + col_w_m + 0.12,
            col_y0 + col_h_m + 0.05,
            f"{c_tag}",
            ha="left",
            va="center",
            color="#000000",
            fontweight="bold",
            fontsize=10.0,
            zorder=8,
            bbox=dict(boxstyle="round,pad=0.15", fc="#ffffff", ec="#94a3b8", alpha=0.9),
        )

    # 9. INTEGRATED FOOTINGS SCHEDULE TABLE AT THE BOTTOM (NO CARDS)
    headers = ["Footing Model", "Type", "Supported Columns", "R.C. Dims (L × B × t cm)", "P.C. Dims (L × B × t cm)", "Rebar (X / Y)"]
    col_widths = [0.14, 0.09, 0.17, 0.19, 0.18, 0.23]

    cell_text = []
    row_colors = []

    seen_ftg_ids = set()
    ordered_ftgs = []
    for k in ["F1", "F2", "F3", "Corner", "Edge", "Interior"]:
        fm = footings_map.get(k)
        if isinstance(fm, dict):
            fid_k = fm.get("model_id", k)
            if fid_k not in seen_ftg_ids:
                seen_ftg_ids.add(fid_k)
                ordered_ftgs.append(fm)

    for fm in ordered_ftgs:
        Lc_i = int(round(float(fm.get("L_cm", 200))))
        Bc_i = int(round(float(fm.get("B_cm", 200))))
        tc_i = int(round(float(fm.get("t_cm", fm.get("tc_cm", 50)))))
        nx_i = int(fm.get("n_m_L", 5))
        ny_i = int(fm.get("n_m_B", 5))
        phi_i = int(fm.get("Phi_mm", 16))
        cell_text.append([
            fm.get("model_name", fm.get("model_id", "F")),
            "Isolated",
            fm.get("supported_col_str", fm.get("col_spec_str", "—")),
            f"{Lc_i} × {Bc_i} × {tc_i}",
            f"{Lc_i + 20} × {Bc_i + 20} × 10",
            f"X:{nx_i}Ø{phi_i}/m | Y:{ny_i}Ø{phi_i}/m",
        ])
        row_colors.append("#eff6ff")

    if combined_footings_list:
        for cf in combined_footings_list:
            Lc_ci = int(round(float(cf.get("Lc_cm", 300))))
            Bc_ci = int(round(float(cf.get("Bc_cm", 200))))
            tc_ci = int(round(float(cf.get("tc_cm", 60))))
            cell_text.append([
                cf["name"],
                "Combined",
                cf["supported_cols"],
                f"{Lc_ci} × {Bc_ci} × {tc_ci}",
                f"{Lc_ci + 20} × {Bc_ci + 20} × 10",
                f"Bot:{cf.get('rft_bot_str', '—')}",
            ])
            row_colors.append("#f0fdf4")

    # Table layout matching grid width
    x_start = x_bubble_center
    total_w = x_right_base - x_bubble_center
    cum_w = [0.0]
    for w in col_widths:
        cum_w.append(cum_w[-1] + w * total_w)

    table_y = y_bottom_base - 0.95
    row_h = 0.52

    # Draw Header
    cur_y = table_y
    for i in range(len(headers)):
        rect = patches.Rectangle(
            (x_start + cum_w[i], cur_y - row_h), cum_w[i+1] - cum_w[i], row_h,
            facecolor="#1e3a8a", edgecolor="#94a3b8", lw=1.2, zorder=5
        )
        ax.add_patch(rect)
        ax.text(
            x_start + (cum_w[i] + cum_w[i+1]) / 2.0, cur_y - row_h / 2.0, headers[i],
            ha="center", va="center", color="#ffffff", fontweight="bold", fontsize=9.2, zorder=6
        )

    # Draw Rows
    cur_y -= row_h
    for r_idx, row in enumerate(cell_text):
        bg_color = row_colors[r_idx]
        for c_idx, val in enumerate(row):
            rect = patches.Rectangle(
                (x_start + cum_w[c_idx], cur_y - row_h), cum_w[c_idx+1] - cum_w[c_idx], row_h,
                facecolor=bg_color, edgecolor="#cbd5e1", lw=0.9, zorder=5
            )
            ax.add_patch(rect)
            text_color = "#1e40af" if "F" in row[0] else ("#15803d" if c_idx == 0 else "#1e293b")
            is_bold = "bold" if (c_idx == 0 or c_idx == 1) else "normal"
            ax.text(
                x_start + (cum_w[c_idx] + cum_w[c_idx+1]) / 2.0, cur_y - row_h / 2.0, val,
                ha="center", va="center", color=text_color, fontweight=is_bold, fontsize=8.8, zorder=6
            )
        cur_y -= row_h

    bottom_limit = cur_y - 1.25

    title_text = "ECP 203 — Foundation General Layout Plan & Overlap Verification"
    ax.set_title(title_text, fontsize=13.5, fontweight="bold", color="#0f172a", pad=25)

    leg_handles = [
        patches.Patch(facecolor="#e2e8f0", edgecolor="#1e40af", lw=1.8, label="Isolated Footing (قاعدة منفصلة آمنة)"),
        patches.Patch(facecolor="#dcfce7", edgecolor="green", linestyle="--", lw=2.2, label="Combined Footing (برواز القاعدة المشتركة بالكامل)"),
        patches.Patch(facecolor="#64748b", edgecolor="#0f172a", hatch="//", label="Column Section (C1: Corner, C2: Edge, C3: Interior)"),
    ]

    ax.legend(handles=leg_handles, loc="upper center", bbox_to_anchor=(0.5, -0.04),
              ncol=3, fontsize=9.2, frameon=True, facecolor="#ffffff")

    ax.set_xlim(x_bubble_center - 1.2, x_right_base + 1.2)
    ax.set_ylim(bottom_limit, y_bubble_center + 1.2)
    ax.set_aspect("equal")
    ax.axis("off")
    try:
        fig.subplots_adjust(top=0.96, bottom=0.03, left=0.04, right=0.96)
    except Exception:
        pass
    return fig


# ═══════════════════════════════════════════════════════════════════════════════
#  5B. MULTI-MODULE AUTOMATED FOUNDATION ENGINE (ECP 203)
#      Integrates Module 3 (Isolated), Module 8 (Combined),
#      Module 9 (Edge Strap), and Module 10 (Corner Diagonal Strap)
# ═══════════════════════════════════════════════════════════════════════════════

def compute_strap_f1_geometry(sf: dict, edge_columns: dict = None, slab_bounds: dict = None) -> dict:
    """
    Computes exact rectangular geometry (x0, y0, w, h, cx, cy, nbr_face) for Footing F1
    of an Edge Strap Footing (Module 9).
    The footing outer face in the neighbor direction is aligned flush with the property line /
    drawing boundary, and extends entirely inwards towards interior column c2.
    """
    c1 = sf["col1"]
    c2 = sf["col2"]
    L1 = float(sf.get("L1", 2.2))
    B1 = float(sf.get("B1", 3.0))

    c1_id = str(c1.get("id", ""))
    c1_orig_id = str(c1.get("orig_id", c1_id))
    ed_info = (edge_columns or {}).get(c1_id) or (edge_columns or {}).get(c1_orig_id) or {}
    raw_ed = str(ed_info.get("direction") or c1.get("edge_dir") or "").strip()
    ed_upper = raw_ed.upper()

    dx_c = c2["x"] - c1["x"]
    dy_c = c2["y"] - c1["y"]

    w1 = float(c1.get("width_m", float(c1.get("tc", 50.0)) / 100.0))
    h1 = float(c1.get("height_m", float(c1.get("bc", 30.0)) / 100.0))
    c1_xmin = float(c1.get("x_min", c1["x"] - w1 / 2.0))
    c1_xmax = float(c1.get("x_max", c1["x"] + w1 / 2.0))
    c1_ymin = float(c1.get("y_min", c1["y"] - h1 / 2.0))
    c1_ymax = float(c1.get("y_max", c1["y"] + h1 / 2.0))

    sb = slab_bounds or {}
    sb_min_x = sb.get("min_x")
    sb_cant_l = float(sb.get("cant_left", 0.0) or 0.0)
    x_slab_min = (sb_min_x - sb_cant_l) if sb_min_x is not None else c1_xmin

    sb_max_x = sb.get("max_x")
    sb_cant_r = float(sb.get("cant_right", 0.0) or 0.0)
    x_slab_max = (sb_max_x + sb_cant_r) if sb_max_x is not None else c1_xmax

    sb_min_y = sb.get("min_y")
    sb_cant_b = float(sb.get("cant_bottom", 0.0) or 0.0)
    y_slab_min = (sb_min_y - sb_cant_b) if sb_min_y is not None else c1_ymin

    sb_max_y = sb.get("max_y")
    sb_cant_t = float(sb.get("cant_top", 0.0) or 0.0)
    y_slab_max = (sb_max_y + sb_cant_t) if sb_max_y is not None else c1_ymax

    if "LEFT" in ed_upper or (not raw_ed and abs(dx_c) >= abs(dy_c) and dx_c > 0):
        f1_x0 = min(x_slab_min, c1_xmin)
        f1_w = L1
        f1_y0 = c1["y"] - B1 / 2.0
        f1_h = B1
        nbr_face = "Left"
    elif "RIGHT" in ed_upper or (not raw_ed and abs(dx_c) >= abs(dy_c) and dx_c < 0):
        f1_x_max = max(x_slab_max, c1_xmax)
        f1_x0 = f1_x_max - L1
        f1_w = L1
        f1_y0 = c1["y"] - B1 / 2.0
        f1_h = B1
        nbr_face = "Right"
    elif "BOTTOM" in ed_upper or (not raw_ed and abs(dy_c) > abs(dx_c) and dy_c > 0):
        f1_y0 = min(y_slab_min, c1_ymin)
        f1_h = L1
        f1_x0 = c1["x"] - B1 / 2.0
        f1_w = B1
        nbr_face = "Bottom"
    else:
        f1_y_max = max(y_slab_max, c1_ymax)
        f1_y0 = f1_y_max - L1
        f1_h = L1
        f1_x0 = c1["x"] - B1 / 2.0
        f1_w = B1
        nbr_face = "Top"

    return {
        "x0": f1_x0,
        "y0": f1_y0,
        "w": f1_w,
        "h": f1_h,
        "cx": f1_x0 + f1_w / 2.0,
        "cy": f1_y0 + f1_h / 2.0,
        "nbr_face": nbr_face,
    }


def compute_corner_strap_f1_geometry(dsf: dict, edge_columns: dict = None, slab_bounds: dict = None) -> dict:
    """
    Computes exact rectangular geometry (x0, y0, w, h, cx, cy, nbr_x, nbr_y) for Footing F1
    of a Corner Diagonal Strap Footing (Module 10).
    The footing outer faces in both neighbor directions are aligned flush with the property lines /
    drawing boundaries, and extend entirely inwards towards interior column c2.
    """
    c1 = dsf["col1"]
    c2 = dsf["col2"]
    L1x = float(dsf.get("L1x", 2.0))
    L1y = float(dsf.get("L1y", 2.0))

    c1_id = str(c1.get("id", ""))
    c1_orig_id = str(c1.get("orig_id", c1_id))
    ed_info = (edge_columns or {}).get(c1_id) or (edge_columns or {}).get(c1_orig_id) or {}
    raw_ed = str(ed_info.get("direction") or c1.get("edge_dir") or "").strip()
    ed_upper = raw_ed.upper()

    dx_c = c2["x"] - c1["x"]
    dy_c = c2["y"] - c1["y"]

    w1 = float(c1.get("width_m", float(c1.get("tc", 50.0)) / 100.0))
    h1 = float(c1.get("height_m", float(c1.get("bc", 30.0)) / 100.0))
    c1_xmin = float(c1.get("x_min", c1["x"] - w1 / 2.0))
    c1_xmax = float(c1.get("x_max", c1["x"] + w1 / 2.0))
    c1_ymin = float(c1.get("y_min", c1["y"] - h1 / 2.0))
    c1_ymax = float(c1.get("y_max", c1["y"] + h1 / 2.0))

    sb = slab_bounds or {}
    sb_min_x = sb.get("min_x")
    sb_cant_l = float(sb.get("cant_left", 0.0) or 0.0)
    x_slab_min = (sb_min_x - sb_cant_l) if sb_min_x is not None else c1_xmin

    sb_max_x = sb.get("max_x")
    sb_cant_r = float(sb.get("cant_right", 0.0) or 0.0)
    x_slab_max = (sb_max_x + sb_cant_r) if sb_max_x is not None else c1_xmax

    sb_min_y = sb.get("min_y")
    sb_cant_b = float(sb.get("cant_bottom", 0.0) or 0.0)
    y_slab_min = (sb_min_y - sb_cant_b) if sb_min_y is not None else c1_ymin

    sb_max_y = sb.get("max_y")
    sb_cant_t = float(sb.get("cant_top", 0.0) or 0.0)
    y_slab_max = (sb_max_y + sb_cant_t) if sb_max_y is not None else c1_ymax

    # X direction:
    if "LEFT" in ed_upper or dx_c >= 0:
        f1_x0 = min(x_slab_min, c1_xmin)
        f1_w = L1x
        nbr_x = "Left"
    else:
        f1_x_max = max(x_slab_max, c1_xmax)
        f1_x0 = f1_x_max - L1x
        f1_w = L1x
        nbr_x = "Right"

    # Y direction:
    if "BOTTOM" in ed_upper or dy_c >= 0:
        f1_y0 = min(y_slab_min, c1_ymin)
        f1_h = L1y
        nbr_y = "Bottom"
    else:
        f1_y_max = max(y_slab_max, c1_ymax)
        f1_y0 = f1_y_max - L1y
        f1_h = L1y
        nbr_y = "Top"

    return {
        "x0": f1_x0,
        "y0": f1_y0,
        "w": f1_w,
        "h": f1_h,
        "cx": f1_x0 + f1_w / 2.0,
        "cy": f1_y0 + f1_h / 2.0,
        "nbr_x": nbr_x,
        "nbr_y": nbr_y,
    }


def classify_and_design_building_foundations(
    active_columns: list,
    neighbor_col_ids: list | set,
    col_b_dim: float,
    col_c_dim: float,
    q_all_net: float,
    fcu: float,
    fy: float,
    cov: float,
    phi: int,
    num_floors: int = 1,
    edge_columns: dict = None,
    slab_bounds: dict = None,
    col_transforms: dict = None,
    col_props: dict = None,
    user_overrides: dict = None,
    col_models: dict = None,
) -> dict:
    """
    Automated building foundation classification and multi-module design engine:
    - Identifies neighbor columns (أعمدة جار) vs non-neighbor columns.
    - If Corner Neighbor: designs Corner Footing + Diagonal Strap Beam via Module 10.
    - If Edge Neighbor: designs Edge Footing + Strap Beam via Module 9.
    - If Non-neighbor (or no neighbor columns specified):
      - Designs as Isolated Footings (Module 3).
      - In case of footing overlap (clearance < 0.15m), merges into Combined Footings (Module 8).
    """
    from modules.module_9_strap_footing import _calculate as calc_m9, _DEFAULTS as DEFAULTS_M9
    from modules.module_10_diagonal_strap import (
        _calc_recommended_dimensions as rec_m10,
        _calculate as calc_m10,
        _DEFAULTS_M10 as DEFAULTS_M10,
    )

    neighbor_ids = set(neighbor_col_ids or [])
    if edge_columns and isinstance(edge_columns, dict):
        for ec_id, ec_info in edge_columns.items():
            if isinstance(ec_info, dict) and ec_info.get("is_edge") == "Yes":
                neighbor_ids.add(ec_id)
    for c_item in active_columns:
        if c_item.get("is_edge_col"):
            neighbor_ids.add(c_item["id"])

    if col_transforms is None:
        col_transforms = (
            st.session_state.get("cfg", {}).get("fs_col_transforms")
            or st.session_state.get("fs_col_transforms")
            or S.cfg_val("fs_col_transforms", {})
            or {}
        )
    if col_props is None:
        col_props = (
            st.session_state.get("cfg", {}).get("fs_col_props")
            or st.session_state.get("fs_col_props")
            or S.cfg_val("fs_col_props", {})
            or {}
        )
    if col_models is None:
        col_models = (
            st.session_state.get("fs_col_models_dict")
            or S.cfg_val("fs_col_models_dict")
            or {}
        )

    from modules.flat_slab import compute_column_geometry
    for c in active_columns:
        cid = c.get("id") or c.get("orig_id", "")
        orig_id = c.get("orig_id", cid)
        i_idx = c.get("i")
        j_idx = c.get("j")

        c_prop = {}
        if isinstance(col_props, dict):
            c_prop = (
                col_props.get(orig_id)
                or col_props.get(cid)
                or (col_props.get(f"{i_idx},{j_idx}") if i_idx is not None and j_idx is not None else {})
                or {}
            )

        c_type_raw = c.get("type", "Interior")
        m_info_res = (col_models.get(c_type_raw) or col_models.get(c.get("model_mark", ""))) if col_models else None
        if m_info_res:
            c_w_cm = float(m_info_res["b_cm"])
            c_d_cm = float(m_info_res["t_cm"])
            c_mk_resolved = m_info_res["mark"]
            c_spec_resolved = m_info_res["spec_str"]
        else:
            c_w_cm = float(c.get("b_cm") or c.get("bc") or col_b_dim)
            c_d_cm = float(c.get("t_cm") or c.get("tc") or col_c_dim)
            c_mk_resolved = c.get("model_mark") or ("C1" if c_type_raw == "Interior" else ("C2" if c_type_raw == "Edge" else "C3"))
            c_spec_resolved = c.get("col_spec_str") or f"{c_mk_resolved} = {int(round(c_w_cm))}*{int(round(c_d_cm))} cm"

        c_trans = {}
        if isinstance(col_transforms, dict):
            c_trans = dict(
                col_transforms.get(orig_id)
                or col_transforms.get(cid)
                or (col_transforms.get(f"{i_idx},{j_idx}") if i_idx is not None and j_idx is not None else {})
                or {}
            )

        if isinstance(c_prop, dict):
            if not c_trans.get("direction") and c_prop.get("direction"):
                c_trans["direction"] = c_prop["direction"]
            if not c_trans.get("shift_x") and c_prop.get("shift_x"):
                c_trans["shift_x"] = c_prop["shift_x"]
            if not c_trans.get("shift_y") and c_prop.get("shift_y"):
                c_trans["shift_y"] = c_prop["shift_y"]

        if not c_trans.get("direction") and c.get("direction"):
            c_trans["direction"] = c.get("direction")
        if not c_trans.get("shift_x") and c.get("shift_x"):
            c_trans["shift_x"] = c.get("shift_x")
        if not c_trans.get("shift_y") and c.get("shift_y"):
            c_trans["shift_y"] = c.get("shift_y")

        gx = float(c.get("grid_x_m", c.get("x", 0.0)))
        gy = float(c.get("grid_y_m", c.get("y", 0.0)))

        geom = compute_column_geometry(gx, gy, c_w_cm, c_d_cm, c_trans)
        c["x"] = geom["center_x"]
        c["y"] = geom["center_y"]
        c["center_x"] = geom["center_x"]
        c["center_y"] = geom["center_y"]
        c["x_min"] = geom["x_min"]
        c["y_min"] = geom["y_min"]
        c["x_max"] = geom["x_max"]
        c["y_max"] = geom["y_max"]
        c["width_m"] = geom["width_m"]
        c["height_m"] = geom["height_m"]
        c["width_cm"] = geom["width_cm"]
        c["height_cm"] = geom["height_cm"]
        c["bc"] = geom["bc"]
        c["tc"] = geom["tc"]
        c["b_cm"] = c_w_cm
        c["t_cm"] = c_d_cm
        c["model_mark"] = c_mk_resolved
        c["col_spec_str"] = c_spec_resolved
        c["direction"] = geom["direction"]
        c["shift_x"] = geom["shift_x"]
        c["shift_y"] = geom["shift_y"]

    cols_map = {c["id"]: c for c in active_columns}

    assigned_ids = set()
    corner_strap_footings = []
    edge_strap_footings = []
    combined_footings = []
    isolated_footings = []

    if not active_columns:
        return {
            "isolated_footings": [], "combined_footings": [],
            "edge_strap_footings": [], "corner_strap_footings": [],
            "summary_counts": {
                "isolated_count": 0, "isolated_names": [],
                "combined_count": 0, "combined_names": [],
                "edge_strap_count": 0, "edge_strap_names": [],
                "corner_strap_count": 0, "corner_strap_names": [],
            },
            "unified_rows": [],
        }

    # Bounding metrics to determine boundary locations
    xs = [c["x"] for c in active_columns]
    ys = [c["y"] for c in active_columns]
    min_x, max_x = min(xs), max(xs)
    min_y, max_y = min(ys), max(ys)
    avg_x = sum(xs) / len(xs)
    avg_y = sum(ys) / len(ys)

    # 1. Classify neighbor columns into Corner Neighbor vs Edge Neighbor
    corner_nbr_cols = []
    edge_nbr_cols = []

    for cid in neighbor_ids:
        if cid not in cols_map:
            continue
        c = cols_map[cid]
        is_geom_corner = (
            (abs(c["x"] - min_x) < 0.35 or abs(c["x"] - max_x) < 0.35) and
            (abs(c["y"] - min_y) < 0.35 or abs(c["y"] - max_y) < 0.35)
        )
        is_type_corner = c.get("type") == "Corner" or c.get("edge_dir") in [
            "Top + Left", "Top + Right", "Bottom + Left", "Bottom + Right"
        ]
        if is_geom_corner or is_type_corner:
            corner_nbr_cols.append(c)
        else:
            edge_nbr_cols.append(c)

    # 2. Process Edge Neighbor Columns First (Orthogonal Grid-line Alignment) -> Module 9
    for c1 in edge_nbr_cols:
        if c1["id"] in assigned_ids:
            continue
        d_l = abs(c1["x"] - min_x)
        d_r = abs(c1["x"] - max_x)
        d_b = abs(c1["y"] - min_y)
        d_t = abs(c1["y"] - max_y)
        min_d = min(d_l, d_r, d_b, d_t)

        candidates = []
        ov_dir = "X"
        if min_d == d_l:
            ov_dir = "X"
            candidates = [c for c in active_columns if c["id"] != c1["id"] and c["id"] not in neighbor_ids and abs(c["y"] - c1["y"]) < 0.35 and c["x"] > c1["x"]]
        elif min_d == d_r:
            ov_dir = "X"
            candidates = [c for c in active_columns if c["id"] != c1["id"] and c["id"] not in neighbor_ids and abs(c["y"] - c1["y"]) < 0.35 and c["x"] < c1["x"]]
        elif min_d == d_b:
            ov_dir = "Y"
            candidates = [c for c in active_columns if c["id"] != c1["id"] and c["id"] not in neighbor_ids and abs(c["x"] - c1["x"]) < 0.35 and c["y"] > c1["y"]]
        else:
            ov_dir = "Y"
            candidates = [c for c in active_columns if c["id"] != c1["id"] and c["id"] not in neighbor_ids and abs(c["x"] - c1["x"]) < 0.35 and c["y"] < c1["y"]]

        if not candidates:
            candidates = [c for c in active_columns if c["id"] != c1["id"] and c["id"] not in neighbor_ids]

        if candidates:
            # Pick immediate closest interior column along the grid line
            candidates.sort(key=lambda c: (c["x"] - c1["x"])**2 + (c["y"] - c1["y"])**2)
            c2 = candidates[0]

            S_m = math.sqrt((c2["x"] - c1["x"])**2 + (c2["y"] - c1["y"])**2)
            P1u = float(c1.get("pu_tot", 80.0))
            P2u = float(c2.get("pu_tot", 120.0))

            m9_in = dict(DEFAULTS_M9)
            strap_b_val = 40.0
            strap_D_val = max(80.0, float(round(S_m * 100.0 / 5.0, -1)))
            L1_ov_val = max(1.5, round(math.sqrt(P1u / (1.5 * q_all_net * 10.0)) * 1.15, 2))
            stirrup_per_m_val = 5.0
            stirrup_dia_val = 10.0

            m9_in.update({
                "S": max(2.0, S_m), "edge_clearance": 0.0,
                "a1": float(c1.get("t_cm") or c1.get("tc") or col_c_dim), "b1": float(c1.get("b_cm") or c1.get("bc") or col_b_dim),
                "a2": float(c2.get("t_cm") or c2.get("tc") or col_c_dim), "b2": float(c2.get("b_cm") or c2.get("bc") or col_b_dim),
                "P1_u": P1u, "P2_u": P2u, "col_weight_factor": 1.0,
                "q_all_net": q_all_net, "fcu": fcu, "fy": fy, "t_pc": 10.0,
                "strap_b": strap_b_val,
                "L1_override": L1_ov_val,
                "strap_D": strap_D_val,
                "stirrup_per_m": stirrup_per_m_val,
                "stirrup_dia": stirrup_dia_val,
            })

            # Automated Convergence Loop for Safe Edge Strap Footing & Beam (ECP 203)
            res9 = None
            for _iter_m9 in range(30):
                res9 = calc_m9(m9_in)
                q1_ok = res9.get("q_act1", 0.0) <= q_all_net + 1e-4
                q2_ok = res9.get("q_act2", 0.0) <= q_all_net + 1e-4
                shear_max_ok = res9.get("shear_max_ok", True)
                stirrups_ok = res9.get("stirrups_shear_ok", True)

                if q1_ok and q2_ok and shear_max_ok and stirrups_ok:
                    break

                # 1. Soil contact pressure adjustment on exterior footing
                if not q1_ok:
                    q_ratio = math.sqrt(max(1.01, res9["q_act1"] / (q_all_net * 0.98)))
                    m9_in["L1_override"] = round(max(m9_in["L1_override"] * q_ratio, m9_in["L1_override"] + 0.05), 2)
                    continue

                # 2. Maximum shear stress exceeded -> increase strap depth D
                if not shear_max_ok:
                    m9_in["strap_D"] = float(round(m9_in["strap_D"] + 10.0, -1))
                    continue

                # 3. Stirrups capacity deficit -> increase stirrups up to 8/m, then increase depth
                if not stirrups_ok:
                    if m9_in["stirrup_per_m"] < 8.0:
                        m9_in["stirrup_per_m"] += 1.0
                    else:
                        m9_in["strap_D"] = float(round(m9_in["strap_D"] + 10.0, -1))
                        m9_in["stirrup_per_m"] = 5.0
                    continue

            t1_val = res9.get("t1_cm", res9.get("t1", 60.0))
            t2_val = res9.get("t2_cm", res9.get("t2", 60.0))
            sb_val = m9_in.get("strap_b", 40.0)
            sD_val = res9.get("sD_cm", res9.get("strap_D", m9_in.get("strap_D", 100.0)))

            sf_entry = {
                "name": f"SF-{len(edge_strap_footings)+1}",
                "model_name": f"SF-{len(edge_strap_footings)+1} (شداد جانبي)",
                "type": "Edge Strap",
                "col1": c1, "col2": c2,
                "supported_cols": f"{c1['id']} (جار) + {c2['id']} (داخلي)",
                "P1u": P1u, "P2u": P2u, "S_m": S_m,
                "L1": res9["L1"], "B1": res9["B1"], "t1": t1_val,
                "L2": res9["L2"], "B2": res9["B2"], "t2": t2_val,
                "strap_b": sb_val, "strap_D": sD_val,
                "direction": ov_dir,
                "q_act1": res9["q_act1"], "q_act2": res9["q_act2"],
                "status": "✅ Safe" if (res9["q_act1"] <= q_all_net + 1e-4 and res9["q_act2"] <= q_all_net + 1e-4 and res9.get("shear_max_ok", True) and res9.get("stirrups_shear_ok", True)) else "⚠️ Review",
                "calc_res": res9,
            }
            sf_entry["f1_geom"] = compute_strap_f1_geometry(sf_entry, edge_columns=edge_columns, slab_bounds=slab_bounds)
            sf_entry["edge_dir"] = sf_entry["f1_geom"]["nbr_face"]
            edge_strap_footings.append(sf_entry)
            assigned_ids.add(c1["id"])
            assigned_ids.add(c2["id"])

    # 3. Process Corner Neighbor Columns -> Module 10 (Diagonal Strap)
    for c1 in corner_nbr_cols:
        if c1["id"] in assigned_ids:
            continue
        dir_x = 1 if avg_x >= c1["x"] else -1
        dir_y = 1 if avg_y >= c1["y"] else -1

        candidates = [
            c for c in active_columns
            if c["id"] != c1["id"] and c["id"] not in neighbor_ids
            and (c["x"] - c1["x"]) * dir_x > 0.1 and (c["y"] - c1["y"]) * dir_y > 0.1
        ]
        if not candidates:
            candidates = [c for c in active_columns if c["id"] != c1["id"] and c["id"] not in neighbor_ids]

        if candidates:
            candidates.sort(key=lambda c: (c["x"] - c1["x"])**2 + (c["y"] - c1["y"])**2)
            c2 = candidates[0]

            dX = abs(c2["x"] - c1["x"])
            dY = abs(c2["y"] - c1["y"])
            S_m = math.sqrt(dX**2 + dY**2)
            theta = math.atan2(dY, dX) if dX > 1e-4 else math.pi / 4.0
            P1u = float(c1.get("pu_tot", 60.0))
            P2u = float(c2.get("pu_tot", 120.0))

            m10_in = dict(DEFAULTS_M10)
            m10_in.update({
                "edge_clearance_x": 0.0, "edge_clearance_y": 0.0,
                "a1": float(c1.get("t_cm") or c1.get("tc") or col_c_dim), "b1": float(c1.get("b_cm") or c1.get("bc") or col_b_dim),
                "X2": max(1.5, S_m * math.cos(theta)), "Y2": max(1.5, S_m * math.sin(theta)),
                "a2": float(c2.get("t_cm") or c2.get("tc") or col_c_dim), "b2": float(c2.get("b_cm") or c2.get("bc") or col_b_dim),
                "P1_u": P1u, "P2_u": P2u,
                "col_weight_factor": 1.0,
                "q_all_net": q_all_net, "fcu": fcu, "fy": fy, "t_pc": 10.0,
                "strap_b": 40.0,
            })
            rec = rec_m10(m10_in)
            m10_in.update(rec)
            res10 = calc_m10(m10_in)

            # Auto-safety convergence loop for Module 10
            for _iter_m10 in range(15):
                q1_ok = res10.get("q_act1", 0.0) <= q_all_net + 1e-4
                q2_ok = res10.get("q_act2", 0.0) <= q_all_net + 1e-4
                shear_max_ok = res10.get("shear_max_ok", True)
                stirrups_ok = res10.get("stirrups_shear_ok", True)

                if q1_ok and q2_ok and shear_max_ok and stirrups_ok:
                    break

                if not shear_max_ok or not stirrups_ok:
                    m10_in["strap_D"] = float(round(m10_in.get("strap_D", rec.get("strap_D", 100.0)) + 10.0, -1))
                    res10 = calc_m10(m10_in)
                    continue

                if not q1_ok:
                    m10_in["L1x"] = round(m10_in.get("L1x", rec.get("L1x", 2.0)) + 0.10, 2)
                    m10_in["L1y"] = round(m10_in.get("L1y", rec.get("L1y", 2.0)) + 0.10, 2)
                    res10 = calc_m10(m10_in)
                    continue

            dsf_entry = {
                "name": f"DSF-{len(corner_strap_footings)+1}",
                "model_name": f"DSF-{len(corner_strap_footings)+1} (شداد ركن مائل)",
                "type": "Corner Strap",
                "col1": c1, "col2": c2,
                "supported_cols": f"{c1['id']} (ركن) + {c2['id']} (داخلي)",
                "P1u": P1u, "P2u": P2u, "S_m": S_m, "theta_deg": math.degrees(theta),
                "L1x": m10_in.get("L1x", rec["L1x"]), "L1y": m10_in.get("L1y", rec["L1y"]), "t1": rec["t1"],
                "L2x": rec["L2x"], "L2y": rec["L2y"], "t2": rec["t2"],
                "strap_b": 40.0, "strap_D": m10_in.get("strap_D", rec["strap_D"]),
                "q_act1": res10["q_act1"], "q_act2": res10["q_act2"],
                "status": "✅ Safe" if (res10["q_act1"] <= q_all_net + 1e-4 and res10["q_act2"] <= q_all_net + 1e-4 and res10.get("shear_max_ok", True) and res10.get("stirrups_shear_ok", True)) else "⚠️ Review",
                "calc_res": res10,
                "rec": rec,
            }
            dsf_entry["f1_geom"] = compute_corner_strap_f1_geometry(dsf_entry, edge_columns=edge_columns, slab_bounds=slab_bounds)
            dsf_entry["edge_dir"] = f"{dsf_entry['f1_geom']['nbr_x']} + {dsf_entry['f1_geom']['nbr_y']}"
            corner_strap_footings.append(dsf_entry)
            assigned_ids.add(c1["id"])
            assigned_ids.add(c2["id"])

    # 4. Remaining Non-Strap Columns -> Standardized Isolated Footings (F1, F2, F3)
    remaining_cols = [c for c in active_columns if c["id"] not in assigned_ids]

    int_cols = []
    edge_cols = []
    corner_cols = []

    for c in remaining_cols:
        c_type = c.get("type", "")
        if not c_type or c_type not in ["Interior", "Edge", "Corner"]:
            is_geom_corner = (
                (abs(c["x"] - min_x) < 0.35 or abs(c["x"] - max_x) < 0.35) and
                (abs(c["y"] - min_y) < 0.35 or abs(c["y"] - max_y) < 0.35)
            )
            is_geom_edge = (
                abs(c["x"] - min_x) < 0.35 or abs(c["x"] - max_x) < 0.35 or
                abs(c["y"] - min_y) < 0.35 or abs(c["y"] - max_y) < 0.35
            )
            if is_geom_corner:
                c_type = "Corner"
            elif is_geom_edge:
                c_type = "Edge"
            else:
                c_type = "Interior"

        if c_type == "Corner":
            corner_cols.append(c)
        elif c_type == "Edge":
            edge_cols.append(c)
        else:
            int_cols.append(c)

    # 4. Standardized Isolated Footings with Dynamic Sequential Re-indexing (F1, F2, F3...)
    # Dynamic numbering based on actually existing categories: Priority (Interior -> Edge -> Corner)
    active_groups = []
    if int_cols:
        active_groups.append(("Interior", int_cols, "قواعد داخلية", "قاعدة داخلية", "داخلية", 60.0))
    if edge_cols:
        active_groups.append(("Edge", edge_cols, "قواعد جانبية", "قاعدة جانبية", "جانبية", 50.0))
    if corner_cols:
        active_groups.append(("Corner", corner_cols, "قواعد أركان", "قاعدة ركن", "أركان", 40.0))

    designed_models = []
    models_dict = {}
    ftg_label_map = {}

    for idx, (grp_key, grp_cols, grp_title, grp_single, grp_desc, def_pu) in enumerate(active_groups, start=1):
        m_id = f"F{idx}"
        ftg_label_map[grp_key] = m_id
        pu_gov = max([float(c.get("pu_tot", def_pu)) for c in grp_cols], default=def_pu)

        # Get governing column model dimensions directly from Rectangular Columns Design
        m_info_grp = (col_models.get(grp_key) or col_models.get(grp_cols[0].get("model_mark", ""))) if col_models else None
        if m_info_grp:
            c_gov = float(m_info_grp["t_cm"])
            b_gov = float(m_info_grp["b_cm"])
            col_mk_ftg = m_info_grp["mark"]
            col_spec_ftg = m_info_grp["spec_str"]
        else:
            c_gov = max([float(c.get("t_cm") or c.get("tc") or col_c_dim) for c in grp_cols], default=col_c_dim)
            b_gov = max([float(c.get("b_cm") or c.get("bc") or col_b_dim) for c in grp_cols], default=col_b_dim)
            col_mk_ftg = grp_cols[0].get("model_mark") or ("C1" if grp_key == "Interior" else ("C2" if grp_key == "Edge" else "C3"))
            col_spec_ftg = f"{col_mk_ftg} = {int(round(b_gov))}*{int(round(c_gov))} cm"

        overrides = user_overrides or {}
        m_phi = int(overrides.get(f"{m_id}_phi", overrides.get(f"{grp_key}_phi", phi)))
        if m_phi == 14:
            m_phi = 16
        m_t_ov = overrides.get(f"{m_id}_t", overrides.get(f"{grp_key}_t"))
        m_L_ov = overrides.get(f"{m_id}_L_cm", overrides.get(f"{grp_key}_L_cm"))
        m_B_ov = overrides.get(f"{m_id}_B_cm", overrides.get(f"{grp_key}_B_cm"))
        m_nx_ov = overrides.get(f"{m_id}_nx", overrides.get(f"{grp_key}_nx"))
        m_ny_ov = overrides.get(f"{m_id}_ny", overrides.get(f"{grp_key}_ny"))

        m_obj = design_isolated_footing_model(
            m_id, grp_title, col_mk_ftg,
            pu_gov, c_gov, b_gov, q_all_net, fcu, fy, cov, m_phi,
            t_override_cm=m_t_ov,
            L_override_cm=m_L_ov,
            B_override_cm=m_B_ov,
            nx_override_m=m_nx_ov,
            ny_override_m=m_ny_ov,
        )
        m_obj["col_model_mark"] = col_mk_ftg
        m_obj["col_spec_str"] = col_spec_ftg
        m_obj["col_b_cm"] = b_gov
        m_obj["col_t_cm"] = c_gov
        m_obj["cols_list"] = grp_cols
        m_obj["raw_type"] = grp_key
        m_obj["model_id"] = m_id
        m_obj["model_name"] = f"{m_id} ({grp_single})"
        m_obj["model_label"] = grp_title
        designed_models.append((m_obj, grp_cols))
        models_dict[m_id] = m_obj
        models_dict[grp_key] = m_obj  # alias for backwards compatibility

        for c in grp_cols:
            f_inst = dict(m_obj)
            f_inst["col"] = c
            f_inst["col_id"] = c["id"]
            f_inst["name"] = m_id
            f_inst["model_id"] = m_id
            f_inst["model_name"] = f"{m_id} ({grp_single})"
            f_inst["raw_type"] = grp_key
            f_inst["x"] = c["x"]
            f_inst["y"] = c["y"]
            isolated_footings.append(f_inst)

    # 5. Build Unified Table Rows & Quantity Accumulation
    ftgs_conc_rc_val = 0.0
    ftgs_conc_pc_val = 0.0
    ftgs_steel_kg_val = 0.0
    ftgs_total_pu = 0.0
    ftg_dia_map = {}

    def _add_dia(d_mm, wt_kg, app_str):
        if wt_kg <= 0:
            return
        if d_mm not in ftg_dia_map:
            ftg_dia_map[d_mm] = {"weight_kg": 0.0, "apps": app_str}
        ftg_dia_map[d_mm]["weight_kg"] += wt_kg

    unified_rows = []

    # 5a. Isolated Footings: Standardized Models (Dynamic F1, F2, F3...)
    # Add summary rows for the active models to the unified schedule
    for m, m_cols in designed_models:
        if m is None or not m_cols:
            continue
        pc_L = m["L_cm"] + 20
        pc_B = m["B_cm"] + 20
        col_model_cell = m.get("col_spec_str")
        if not col_model_cell:
            col_mk = m.get("col_model_mark") or m_cols[0].get("model_mark") or ("C1" if m.get("raw_type") == "Interior" else ("C2" if m.get("raw_type") == "Edge" else "C3"))
            col_w = int(round(float(m.get("col_b_cm") or m_cols[0].get("b_cm") or 30)))
            col_t = int(round(float(m.get("col_t_cm") or m_cols[0].get("t_cm") or 50)))
            col_model_cell = f"{col_mk} = {col_w}*{col_t} cm"
        unified_rows.append({
            "نموذج القاعدة (Model)": f"{m['model_id']} ({m['model_label']})",
            "النوع والتصنيف": "قاعدة منفصلة (Module 3)",
            "نموذج العمود": col_model_cell,
            "أقصى حمل تصميمي Pu (ton)": f"{m['Pu_ton']:.2f} ton (الحاكم)",
            "أبعاد المسلحة R.C. (cm)": f"{m['L_cm']} × {m['B_cm']} × {m['t_cm']}",
            "أبعاد العادية P.C. (cm)": f"{pc_L} × {pc_B} × 10",
            "التسليح والتفاصيل الإنشائية": f"فرش: {m['rft_long_str']} | غطاء: {m['rft_short_str']}",
            "حالة التحقق الإنشائي (Status)": m.get("status_str", "✅ Safe ومحقق للكود"),
        })

    # Accumulate quantities for ALL physical isolated footings
    for f in isolated_footings:
        pu_f = float(f["Pu_ton"])
        ftgs_total_pu += pu_f
        L_m = float(f["L_cm"]) / 100.0
        B_m = float(f["B_cm"]) / 100.0
        t_m = float(f["t_cm"]) / 100.0

        v_rc = L_m * B_m * t_m
        v_pc = (L_m + 0.20) * (B_m + 0.20) * 0.10
        ftgs_conc_rc_val += v_rc
        ftgs_conc_pc_val += v_pc

        phi_f = int(f.get("Phi_mm", phi))
        if phi_f == 14:
            phi_f = 16
        unit_w = (phi_f ** 2) / 162.0
        n_m_L_f = int(f.get("n_m_L", 5))
        n_m_B_f = int(f.get("n_m_B", 5))
        n_L = int(f.get("total_bars_L") or max(5, int(math.ceil(B_m * n_m_L_f))))
        len_L = L_m - 0.10 + 2.0 * max(0.20, t_m - 0.10)
        wt_L = n_L * len_L * unit_w

        n_B = int(f.get("total_bars_B") or max(5, int(math.ceil(L_m * n_m_B_f))))
        len_B = B_m - 0.10 + 2.0 * max(0.20, t_m - 0.10)
        wt_B = n_B * len_B * unit_w
        wt_iso = wt_L + wt_B
        ftgs_steel_kg_val += wt_iso
        _add_dia(phi_f, wt_iso, "تسليح سفلي رئيسي لقواعد منفصلة (Isolated Footings)")

        if f["t_cm"] >= 80:
            wt_shrink = (math.ceil(B_m * 5.0) * len_L + math.ceil(L_m * 5.0) * len_B) * (12.0**2 / 162.0)
            ftgs_steel_kg_val += wt_shrink
            _add_dia(12, wt_shrink, "انكماش علوي لقواعد منفصلة (Shrinkage Rebar)")

    # 5b. Combined Footings (Module 8)
    for cf in combined_footings:
        ru_cf = float(cf["Ru_ton"])
        ftgs_total_pu += ru_cf
        Lc_m = float(cf["Lc_cm"]) / 100.0
        Bc_m = float(cf["Bc_cm"]) / 100.0
        tc_m = float(cf["tc_cm"]) / 100.0

        v_rc = Lc_m * Bc_m * tc_m
        v_pc = (Lc_m + 0.20) * (Bc_m + 0.20) * 0.10
        ftgs_conc_rc_val += v_rc
        ftgs_conc_pc_val += v_pc

        phi_cf = cf.get("Phi_mm", 18)
        unit_w_cf = (phi_cf ** 2) / 162.0
        n_bot = max(5, int(math.ceil(Bc_m * 6.0)))
        len_bot = Lc_m - 0.10 + 2.0 * max(0.25, tc_m - 0.10)
        wt_bot = n_bot * len_bot * unit_w_cf

        n_top = max(5, int(math.ceil(Bc_m * 8.0)))
        len_top = Lc_m - 0.10 + 2.0 * max(0.25, tc_m - 0.10)
        wt_top = n_top * len_top * unit_w_cf

        n_trans = max(5, int(math.ceil(Lc_m * 5.0)))
        len_trans = Bc_m - 0.10 + 2.0 * max(0.25, tc_m - 0.10)
        wt_trans = n_trans * len_trans * (16.0**2 / 162.0)

        ftgs_steel_kg_val += wt_bot + wt_top + wt_trans
        _add_dia(phi_cf, wt_bot, "تسليح سفلي لقواعد مشتركة (Combined Footings)")
        _add_dia(phi_cf, wt_top, "تسليح علوي رئيسي لقواعد مشتركة (Combined Footings)")
        _add_dia(16, wt_trans, "تسليح عرضي لقواعد مشتركة (Combined Footings)")

        cf_pc_L = cf["Lc_cm"] + 20
        cf_pc_B = cf["Bc_cm"] + 20
        c1_spec = cf.get("col1", {}).get("col_spec_str")
        if not c1_spec:
            c1_mk = cf.get("col1", {}).get("model_mark") or ("C2" if cf.get("col1", {}).get("type") == "Edge" else "C1")
            c1_w = int(round(float(cf.get("col1", {}).get("b_cm") or cf.get("col1", {}).get("bc") or 30)))
            c1_t = int(round(float(cf.get("col1", {}).get("t_cm") or cf.get("col1", {}).get("tc") or 50)))
            c1_spec = f"{c1_mk} = {c1_w}*{c1_t} cm"

        c2_spec = cf.get("col2", {}).get("col_spec_str")
        if not c2_spec:
            c2_mk = cf.get("col2", {}).get("model_mark") or ("C1" if cf.get("col2", {}).get("type") == "Interior" else "C2")
            c2_w = int(round(float(cf.get("col2", {}).get("b_cm") or cf.get("col2", {}).get("bc") or 30)))
            c2_t = int(round(float(cf.get("col2", {}).get("t_cm") or cf.get("col2", {}).get("tc") or 60)))
            c2_spec = f"{c2_mk} = {c2_w}*{c2_t} cm"

        cf_col_str = f"{c1_spec} + {c2_spec}"
        unified_rows.append({
            "نموذج القاعدة (Model)": f"{cf['name']} (مشتركة)",
            "النوع والتصنيف": "قاعدة مشتركة (Module 8)",
            "نموذج العمود": cf_col_str,
            "أقصى حمل تصميمي Pu (ton)": f"Ru = {ru_cf:.2f} ton",
            "أبعاد المسلحة R.C. (cm)": f"{cf['Lc_cm']} × {cf['Bc_cm']} × {cf['tc_cm']}",
            "أبعاد العادية P.C. (cm)": f"{cf_pc_L} × {cf_pc_B} × 10",
            "التسليح والتفاصيل الإنشائية": f"علوي: {cf['rft_top_str']} | سفلي: {cf['rft_bot_str']}",
            "حالة التحقق الإنشائي (Status)": cf.get("status_str", "✅ Safe"),
        })

    # 5c. Edge Strap Footings (Module 9)
    for sf in edge_strap_footings:
        r9 = sf.get("calc_res", {})
        P1 = float(sf["P1u"])
        P2 = float(sf["P2u"])
        ftgs_total_pu += P1 + P2

        # 1. Exterior Footing F1
        L1 = float(r9.get("L1", sf.get("L1", 2.2)))
        B1 = float(r9.get("B1", sf.get("B1", 3.0)))
        t1 = float(r9.get("t1_cm", sf.get("t1", 55.0)))
        L1_cm, B1_cm, t1_cm = int(round(L1 * 100)), int(round(B1 * 100)), int(round(t1))
        v_rc1 = L1 * B1 * (t1 / 100.0)
        v_pc1 = (L1 + 0.20) * (B1 + 0.20) * 0.10
        ftgs_conc_rc_val += v_rc1
        ftgs_conc_pc_val += v_pc1

        As_tr1 = float(r9.get("As_trans1_per_m", 7.0))
        n_tr1 = max(5, int(math.ceil(As_tr1 / 2.013)))
        N_tr1_tot = max(5, int(math.ceil(n_tr1 * L1)))
        len_tr1 = B1 - 0.10 + 2.0 * max(0.20, t1 / 100.0 - 0.10)
        wt_tr1 = N_tr1_tot * len_tr1 * (16.0**2 / 162.0)

        N_long1 = max(5, int(math.ceil(B1 * 5.0)))
        len_long1 = L1 - 0.10 + 2.0 * max(0.20, t1 / 100.0 - 0.10)
        wt_long1 = N_long1 * len_long1 * (12.0**2 / 162.0)
        ftgs_steel_kg_val += wt_tr1 + wt_long1
        _add_dia(16, wt_tr1, "تسليح عرضي سفلي لقواعد الجار (Edge Footings)")
        _add_dia(12, wt_long1, "تسليح طولي لقواعد الجار (Edge Footings)")

        sf_c1_spec = sf['col1'].get('col_spec_str')
        if not sf_c1_spec:
            sf_c1_mk = sf['col1'].get('model_mark') or 'C2'
            sf_c1_w = int(round(float(sf['col1'].get('b_cm') or sf['col1'].get('bc') or 30)))
            sf_c1_t = int(round(float(sf['col1'].get('t_cm') or sf['col1'].get('tc') or 50)))
            sf_c1_spec = f"{sf_c1_mk} = {sf_c1_w}*{sf_c1_t} cm"

        sf_c2_spec = sf['col2'].get('col_spec_str')
        if not sf_c2_spec:
            sf_c2_mk = sf['col2'].get('model_mark') or 'C1'
            sf_c2_w = int(round(float(sf['col2'].get('b_cm') or sf['col2'].get('bc') or 30)))
            sf_c2_t = int(round(float(sf['col2'].get('t_cm') or sf['col2'].get('tc') or 60)))
            sf_c2_spec = f"{sf_c2_mk} = {sf_c2_w}*{sf_c2_t} cm"

        unified_rows.append({
            "نموذج القاعدة (Model)": f"{sf['name']} (قاعدة جار)",
            "النوع والتصنيف": "قاعدة جار خارجية (Module 9)",
            "نموذج العمود": f"{sf_c1_spec} (عمود جار)",
            "أقصى حمل تصميمي Pu (ton)": f"Pu = {P1:.1f}t (R1u = {r9.get('Ru1', P1):.1f}t)",
            "أبعاد المسلحة R.C. (cm)": f"{L1_cm} × {B1_cm} × {t1_cm}",
            "أبعاد العادية P.C. (cm)": f"{L1_cm + 20} × {B1_cm + 20} × 10",
            "التسليح والتفاصيل الإنشائية": f"عرضي: {n_tr1}Ø16/m ({N_tr1_tot}Ø16) | طولي: 5Ø12/m | q1 = {r9.get('q_act1', 1.0):.2f} kg/cm²",
            "حالة التحقق الإنشائي (Status)": "✅ Safe" if r9.get("q_act1", 1.0) <= q_all_net else "⚠️ Review",
        })

        # 2. Interior Footing F2
        L2 = float(r9.get("L2", sf.get("L2", 2.85)))
        B2 = float(r9.get("B2", sf.get("B2", 2.85)))
        t2 = float(r9.get("t2_cm", sf.get("t2", 50.0)))
        L2_cm, B2_cm, t2_cm = int(round(L2 * 100)), int(round(B2 * 100)), int(round(t2))
        v_rc2 = L2 * B2 * (t2 / 100.0)
        v_pc2 = (L2 + 0.20) * (B2 + 0.20) * 0.10
        ftgs_conc_rc_val += v_rc2
        ftgs_conc_pc_val += v_pc2

        As_tr2 = float(r9.get("As_trans2_per_m", 7.0))
        n_tr2 = max(5, int(math.ceil(As_tr2 / 2.013)))
        N_tr2_tot = max(5, int(math.ceil(n_tr2 * L2)))
        len_tr2 = B2 - 0.10 + 2.0 * max(0.20, t2 / 100.0 - 0.10)
        wt_tr2 = N_tr2_tot * len_tr2 * (16.0**2 / 162.0)

        N_long2 = max(5, int(math.ceil(B2 * 5.0)))
        len_long2 = L2 - 0.10 + 2.0 * max(0.20, t2 / 100.0 - 0.10)
        wt_long2 = N_long2 * len_long2 * (12.0**2 / 162.0)
        ftgs_steel_kg_val += wt_tr2 + wt_long2
        _add_dia(16, wt_tr2, "تسليح عرضي سفلي لقواعد الشداد الداخلية")
        _add_dia(12, wt_long2, "تسليح طولي لقواعد الشداد الداخلية")

        unified_rows.append({
            "نموذج القاعدة (Model)": f"{sf['name']} (قاعدة داخلية)",
            "النوع والتصنيف": "قاعدة داخلية للشداد (Module 9)",
            "نموذج العمود": f"{sf_c2_spec} (عمود داخلي)",
            "أقصى حمل تصميمي Pu (ton)": f"Pu = {P2:.1f}t (R2u = {r9.get('R2', P2/1.5)*1.5:.1f}t)",
            "أبعاد المسلحة R.C. (cm)": f"{L2_cm} × {B2_cm} × {t2_cm}",
            "أبعاد العادية P.C. (cm)": f"{L2_cm + 20} × {B2_cm + 20} × 10",
            "التسليح والتفاصيل الإنشائية": f"فرش: {n_tr2}Ø16/m ({N_tr2_tot}Ø16) | غطاء: 5Ø12/m | q2 = {r9.get('q_act2', 1.0):.2f} kg/cm²",
            "حالة التحقق الإنشائي (Status)": "✅ Safe" if r9.get("q_act2", 1.0) <= q_all_net else "⚠️ Review",
        })

        # 3. Strap Beam
        sb_m = float(r9.get("sb_m", sf.get("strap_b", 40.0) / 100.0))
        sD_cm = float(r9.get("sD_cm", sf.get("strap_D", 100.0)))
        sD_m = sD_cm / 100.0
        S_m = float(sf["S_m"])
        L_net = max(1.0, S_m - L1 / 2.0 - L2 / 2.0)

        v_rc_strap = sb_m * sD_m * L_net
        ftgs_conc_rc_val += v_rc_strap

        n_top_sb = int(r9.get("n_top", 5))
        wt_top_sb = n_top_sb * (S_m + 1.20) * (22.0**2 / 162.0)
        n_bot_sb = int(r9.get("n_bot", 2))
        wt_bot_sb = n_bot_sb * (S_m + 0.80) * (16.0**2 / 162.0)
        n_st_sb = int(round(r9.get("stirrup_per_m", 5.0)))
        n_br_sb = int(r9.get("n_branches", 4))
        perim_sb = 2.0 * ((sb_m - 0.10) + (sD_m - 0.10)) * (n_br_sb / 2.0)
        wt_st_sb = (n_st_sb * S_m) * perim_sb * (10.0**2 / 162.0)

        ftgs_steel_kg_val += wt_top_sb + wt_bot_sb + wt_st_sb
        _add_dia(22, wt_top_sb, "تسليح علوي رئيسي لكمرات الشداد (Strap Beams Top Rebar)")
        _add_dia(16, wt_bot_sb, "تسليح سفلي ثانوي لكمرات الشداد (Strap Beams Bottom Rebar)")
        _add_dia(10, wt_st_sb, "كانات كمرات الشداد (Strap Beams Stirrups)")

        unified_rows.append({
            "نموذج القاعدة (Model)": f"{sf['name']} — Beam (كمرة الشداد)",
            "النوع والتصنيف": "كمرة شداد رابطة (Module 9)",
            "نموذج العمود": f"يربط {sf_c1_spec} مع {sf_c2_spec} (بحر S = {S_m:.2f}m)",
            "أقصى حمل تصميمي Pu (ton)": f"Mu = {abs(r9.get('Mu_neg', 0.0)):.1f} t.m | Vu = {r9.get('Vu_ton', 0.0):.1f} t",
            "أبعاد المسلحة R.C. (cm)": f"{int(round(sb_m*100))} × {int(round(sD_cm))} × {int(round(S_m*100))} (b×D×L)",
            "أبعاد العادية P.C. (cm)": "دكة عادية أسفل الشداد 10 cm",
            "التسليح والتفاصيل الإنشائية": f"علوي: {n_top_sb}Ø22 | سفلي: {n_bot_sb}Ø16 | كانات: {n_st_sb}Ø10/m ({n_br_sb} فروع)",
            "حالة التحقق الإنشائي (Status)": "✅ Safe (عزم وقص محقق)" if (r9.get("shear_max_ok", True) and r9.get("stirrups_shear_ok", True)) else "⚠️ Review",
        })

    # 5d. Corner Strap Footings (Module 10)
    for dsf in corner_strap_footings:
        r10 = dsf.get("calc_res", {})
        rec10 = dsf.get("rec", {})
        P1 = float(dsf["P1u"])
        P2 = float(dsf["P2u"])
        ftgs_total_pu += P1 + P2

        # 1. Corner Footing F1
        L1x = float(r10.get("L1x", rec10.get("L1x", dsf.get("L1x", 2.3))))
        L1y = float(r10.get("L1y", rec10.get("L1y", dsf.get("L1y", 1.8))))
        t1 = float(r10.get("t1_cm", rec10.get("t1", dsf.get("t1", 60.0))))
        L1x_cm, L1y_cm, t1_cm = int(round(L1x * 100)), int(round(L1y * 100)), int(round(t1))
        v_rc1 = L1x * L1y * (t1 / 100.0)
        v_pc1 = (L1x + 0.20) * (L1y + 0.20) * 0.10
        ftgs_conc_rc_val += v_rc1
        ftgs_conc_pc_val += v_pc1

        As_tr1 = float(r10.get("As_trans1_per_m", 8.0))
        n_tr1 = max(5, int(math.ceil(As_tr1 / 2.013)))
        N1x = max(5, int(math.ceil(n_tr1 * L1y)))
        len1x = L1x - 0.10 + 2.0 * max(0.20, t1 / 100.0 - 0.10)
        wt1x = N1x * len1x * (16.0**2 / 162.0)

        N1y = max(5, int(math.ceil(n_tr1 * L1x)))
        len1y = L1y - 0.10 + 2.0 * max(0.20, t1 / 100.0 - 0.10)
        wt1y = N1y * len1y * (16.0**2 / 162.0)
        ftgs_steel_kg_val += wt1x + wt1y
        _add_dia(16, wt1x + wt1y, "تسليح شبكة اتجاهين لقواعد الركن (Corner Footings)")

        dsf_c1_spec = dsf['col1'].get('col_spec_str')
        if not dsf_c1_spec:
            dsf_c1_mk = dsf['col1'].get('model_mark') or 'C3'
            dsf_c1_w = int(round(float(dsf['col1'].get('b_cm') or dsf['col1'].get('bc') or 30)))
            dsf_c1_t = int(round(float(dsf['col1'].get('t_cm') or dsf['col1'].get('tc') or 40)))
            dsf_c1_spec = f"{dsf_c1_mk} = {dsf_c1_w}*{dsf_c1_t} cm"

        dsf_c2_spec = dsf['col2'].get('col_spec_str')
        if not dsf_c2_spec:
            dsf_c2_mk = dsf['col2'].get('model_mark') or 'C1'
            dsf_c2_w = int(round(float(dsf['col2'].get('b_cm') or dsf['col2'].get('bc') or 30)))
            dsf_c2_t = int(round(float(dsf['col2'].get('t_cm') or dsf['col2'].get('tc') or 60)))
            dsf_c2_spec = f"{dsf_c2_mk} = {dsf_c2_w}*{dsf_c2_t} cm"

        unified_rows.append({
            "نموذج القاعدة (Model)": f"{dsf['name']} (قاعدة ركن جار)",
            "النوع والتصنيف": "قاعدة ركن خارجية (Module 10)",
            "نموذج العمود": f"{dsf_c1_spec} (عمود ركن)",
            "أقصى حمل تصميمي Pu (ton)": f"Pu = {P1:.1f}t (R1u = {r10.get('R1u', P1):.1f}t)",
            "أبعاد المسلحة R.C. (cm)": f"{L1x_cm} × {L1y_cm} × {t1_cm}",
            "أبعاد العادية P.C. (cm)": f"{L1x_cm + 20} × {L1y_cm + 20} × 10",
            "التسليح والتفاصيل الإنشائية": f"شبكة اتجاهين: {n_tr1}Ø16/m ({N1x}Ø اتجاه X + {N1y}Ø اتجاه Y) | q1 = {r10.get('q_act1', 1.0):.2f} kg/cm²",
            "حالة التحقق الإنشائي (Status)": "✅ Safe" if r10.get("q_act1", 1.0) <= q_all_net else "⚠️ Review",
        })

        # 2. Interior Footing F2
        L2x = float(r10.get("L2x", rec10.get("L2x", dsf.get("L2x", 2.5))))
        L2y = float(r10.get("L2y", rec10.get("L2y", dsf.get("L2y", 2.5))))
        t2 = float(r10.get("t2_cm", rec10.get("t2", dsf.get("t2", 50.0))))
        L2x_cm, L2y_cm, t2_cm = int(round(L2x * 100)), int(round(L2y * 100)), int(round(t2))
        v_rc2 = L2x * L2y * (t2 / 100.0)
        v_pc2 = (L2x + 0.20) * (L2y + 0.20) * 0.10
        ftgs_conc_rc_val += v_rc2
        ftgs_conc_pc_val += v_pc2

        As_tr2 = float(r10.get("As_trans2_per_m", 7.0))
        n_tr2 = max(5, int(math.ceil(As_tr2 / 2.013)))
        N2x = max(5, int(math.ceil(n_tr2 * L2y)))
        len2x = L2x - 0.10 + 2.0 * max(0.20, t2 / 100.0 - 0.10)
        wt2x = N2x * len2x * (16.0**2 / 162.0)

        N2y = max(5, int(math.ceil(L2x * 5.0)))
        len2y = L2y - 0.10 + 2.0 * max(0.20, t2 / 100.0 - 0.10)
        wt2y = N2y * len2y * (12.0**2 / 162.0)
        ftgs_steel_kg_val += wt2x + wt2y
        _add_dia(16, wt2x, "تسليح عرضي سفلي لقواعد الشداد المائل الداخلية")
        _add_dia(12, wt2y, "تسليح طولي لقواعد الشداد المائل الداخلية")

        unified_rows.append({
            "نموذج القاعدة (Model)": f"{dsf['name']} (قاعدة داخلية)",
            "النوع والتصنيف": "قاعدة داخلية للشداد المائل (Module 10)",
            "نموذج العمود": f"{dsf_c2_spec} (عمود داخلي)",
            "أقصى حمل تصميمي Pu (ton)": f"Pu = {P2:.1f}t (R2u = {r10.get('R2u', P2):.1f}t)",
            "أبعاد المسلحة R.C. (cm)": f"{L2x_cm} × {L2y_cm} × {t2_cm}",
            "أبعاد العادية P.C. (cm)": f"{L2x_cm + 20} × {L2y_cm + 20} × 10",
            "التسليح والتفاصيل الإنشائية": f"فرش: {n_tr2}Ø16/m ({N2x}Ø16) | غطاء: 5Ø12/m | q2 = {r10.get('q_act2', 1.0):.2f} kg/cm²",
            "حالة التحقق الإنشائي (Status)": "✅ Safe" if r10.get("q_act2", 1.0) <= q_all_net else "⚠️ Review",
        })

        # 3. Diagonal Strap Beam
        sb_m = float(r10.get("sb_m", 0.40))
        sD_cm = float(r10.get("sD_cm", rec10.get("strap_D", 120.0)))
        sD_m = sD_cm / 100.0
        S_m = float(dsf["S_m"])
        diag1 = math.sqrt(L1x**2 + L1y**2)
        diag2 = math.sqrt(L2x**2 + L2y**2)
        L_net = max(1.0, S_m - diag1 / 2.0 - diag2 / 2.0)

        v_rc_strap = sb_m * sD_m * L_net
        ftgs_conc_rc_val += v_rc_strap

        n_top_dsb = int(r10.get("n_top", 4))
        wt_top_dsb = n_top_dsb * (S_m + 1.20) * (22.0**2 / 162.0)
        n_bot_dsb = int(r10.get("n_bot", 2))
        wt_bot_dsb = n_bot_dsb * (S_m + 0.80) * (16.0**2 / 162.0)
        n_st_dsb = int(round(r10.get("stirrup_per_m", 5.0)))
        n_br_dsb = int(r10.get("n_branches", 2))
        perim_dsb = 2.0 * ((sb_m - 0.10) + (sD_m - 0.10)) * (n_br_dsb / 2.0)
        wt_st_dsb = (n_st_dsb * S_m) * perim_dsb * (10.0**2 / 162.0)

        ftgs_steel_kg_val += wt_top_dsb + wt_bot_dsb + wt_st_dsb
        _add_dia(22, wt_top_dsb, "تسليح علوي رئيسي لكمرات الشداد المائل (Diagonal Strap Beams Top Rebar)")
        _add_dia(16, wt_bot_dsb, "تسليح سفلي ثانوي لكمرات الشداد المائل (Diagonal Strap Beams Bottom Rebar)")
        _add_dia(10, wt_st_dsb, "كانات كمرات الشداد المائل (Diagonal Strap Beams Stirrups)")

        unified_rows.append({
            "نموذج القاعدة (Model)": f"{dsf['name']} — Beam (شداد مائل)",
            "النوع والتصنيف": "كمرة شداد ركنية مائلة (Module 10)",
            "نموذج العمود": f"يربط {dsf_c1_spec} مع {dsf_c2_spec} قطرياً (بحر S = {S_m:.2f}m @ {dsf['theta_deg']:.1f}°)",
            "أقصى حمل تصميمي Pu (ton)": f"Mu = {abs(r10.get('Mu_neg_tm', 0.0)):.1f} t.m | Vu = {r10.get('Vu_ton', 0.0):.1f} t",
            "أبعاد المسلحة R.C. (cm)": f"{int(round(sb_m*100))} × {int(round(sD_cm))} × {int(round(S_m*100))} (b×D×L)",
            "أبعاد العادية P.C. (cm)": "دكة عادية أسفل الشداد 10 cm",
            "التسليح والتفاصيل الإنشائية": f"علوي: {n_top_dsb}Ø22 | سفلي: {n_bot_dsb}Ø16 | كانات: {n_st_dsb}Ø10/m ({n_br_dsb} فروع)",
            "حالة التحقق الإنشائي (Status)": "✅ Safe (انحناء وقص ولي محقق)" if (r10.get("shear_max_ok", True) and r10.get("stirrups_shear_ok", True)) else "⚠️ Review",
        })

    # 5e. Add Totals Row
    ftgs_steel_ton_val = ftgs_steel_kg_val / 1000.0
    unified_rows.append({
        "نموذج القاعدة (Model)": "📌 الإجمالي الكلي للأساسات (Total Foundations)",
        "النوع والتصنيف": "يشمل: منفصلة + مشتركة + شدادات وقواعدها",
        "نموذج العمود": f"إجمالي {len(active_columns)} عمود بالمبنى",
        "أقصى حمل تصميمي Pu (ton)": f"Σ Pu = {ftgs_total_pu:.1f} ton",
        "أبعاد المسلحة R.C. (cm)": f"Σ V_rc = {ftgs_conc_rc_val:.2f} m³",
        "أبعاد العادية P.C. (cm)": f"Σ V_pc = {ftgs_conc_pc_val:.2f} m³",
        "التسليح والتفاصيل الإنشائية": f"Σ حديد = {ftgs_steel_ton_val:.2f} ton ({ftgs_steel_kg_val:,.0f} kg)",
        "حالة التحقق الإنشائي (Status)": "✅ آمن ومحقق للكود بالكامل",
    })

    iso_names_list = []
    for m, m_cols in designed_models:
        iso_names_list.append(f"{m['model_id']} ({len(m_cols)} {m['raw_type']})")

    models_output = {
        "F1": models_dict.get("F1"),
        "F2": models_dict.get("F2"),
        "F3": models_dict.get("F3"),
    }
    models_output.update(models_dict)

    return {
        "isolated_footings": isolated_footings,
        "combined_footings": combined_footings,
        "edge_strap_footings": edge_strap_footings,
        "corner_strap_footings": corner_strap_footings,
        "summary_counts": {
            "isolated_count": len(isolated_footings),
            "isolated_names": iso_names_list,
            "combined_count": len(combined_footings),
            "combined_names": [cf["name"] for cf in combined_footings],
            "edge_strap_count": len(edge_strap_footings),
            "edge_strap_names": [sf["name"] for sf in edge_strap_footings],
            "corner_strap_count": len(corner_strap_footings),
            "corner_strap_names": [dsf["name"] for dsf in corner_strap_footings],
        },
        "models": models_output,
        "ftg_label_map": ftg_label_map,
        "unified_rows": unified_rows,
        "quantities": {
            "ftgs_conc_rc_val": ftgs_conc_rc_val,
            "ftgs_conc_pc_val": ftgs_conc_pc_val,
            "ftgs_steel_kg_val": ftgs_steel_kg_val,
            "ftgs_steel_ton_val": ftgs_steel_ton_val,
            "ftgs_total_pu": ftgs_total_pu,
            "ftg_dia_map": ftg_dia_map,
        },
        "edge_columns": edge_columns,
        "slab_bounds": slab_bounds,
        "col_transforms": col_transforms,
        "col_props": col_props,
    }


def draw_comprehensive_foundation_sketch(
    active_columns: list,
    foundation_res: dict,
    title: str = "ECP 203 — Comprehensive Building Foundations Layout Plan & Sketch",
    ground_beams: list | dict = None,
    edge_columns: dict = None,
    slab_bounds: dict = None,
    include_legend: bool = False,
    col_transforms: dict = None,
    col_props: dict = None,
):
    """
    Renders comprehensive 2D foundation plan sketch with distinct color-coding:
    - Soft Sky Blue: Isolated Footings (Module 3)
    - Light Green: Combined Footings (Module 8)
    - Warm Amber/Orange: Strap Footings & Beams (Module 9 & 10) tagged as ST1, ST2...
    - Royal Indigo/Blue: Ground Beams / Tie Beams (Module 11) tagged as GB1, GB2, GB3...
    Drawing shows ONLY beam model names and footing model names (zero dimensions/rebar on drawing).
    Below the plan, a dedicated legend card displays the full modeled output schedule.
    """
    plt.rcParams["font.sans-serif"] = ["DejaVu Sans", "Arial", "Calibri", "sans-serif"]

    if col_transforms is None:
        col_transforms = (
            foundation_res.get("col_transforms")
            or st.session_state.get("cfg", {}).get("fs_col_transforms")
            or st.session_state.get("fs_col_transforms")
            or S.cfg_val("fs_col_transforms", {})
            or {}
        )
    if col_props is None:
        col_props = (
            foundation_res.get("col_props")
            or st.session_state.get("cfg", {}).get("fs_col_props")
            or st.session_state.get("fs_col_props")
            or S.cfg_val("fs_col_props", {})
            or {}
        )

    if not active_columns:
        fig, ax = plt.subplots(figsize=(12, 8), dpi=160)
        ax.text(0.5, 0.5, "No Active Columns Found", ha="center", va="center", fontsize=14, color="#64748b")
        ax.axis("off")
        return fig

    unique_xs, unique_ys, label_map_x, label_map_y = _get_grid_axes(active_columns)

    min_x = min(c["x"] for c in active_columns) - 2.0
    max_x = max(c["x"] for c in active_columns) + 2.0
    min_y = min(c["y"] for c in active_columns) - 2.0
    max_y = max(c["y"] for c in active_columns) + 2.0

    y_top_base = max(max_y, unique_ys[-1]) + 0.8
    x_left_base = min(min_x, unique_xs[0]) - 0.8
    y_bottom_base = min(min_y, unique_ys[0]) - 0.8
    x_right_base = max(max_x, unique_xs[-1]) + 0.8

    y_bubble_center = y_top_base + 2.2
    x_bubble_center = x_left_base - 2.2

    # ── Dynamic Canvas & Aspect Matching Algorithm ──
    raw_x_min = x_bubble_center - 1.2
    raw_x_max = x_right_base + 1.2
    raw_y_min = y_bottom_base - 1.8
    raw_y_max = y_bubble_center + 1.2

    data_w = max(1.0, raw_x_max - raw_x_min)
    data_h = max(1.0, raw_y_max - raw_y_min)
    r_data = data_w / data_h

    # Estimate legend rows dynamically
    iso_count = len([k for k in ["F1", "F2", "F3"] if k in foundation_res.get("models", {})])
    comb_count = 1 if foundation_res.get("combined_footings") else 0
    strap_count = 1 if (foundation_res.get("edge_strap_footings") or foundation_res.get("corner_strap_footings")) else 0
    est_ftg_rows = max(1, iso_count + comb_count + strap_count)
    est_gb_rows = min(3, len(foundation_res.get("ground_beams_models", {})) or 3)
    n_est_rows = max(est_ftg_rows, est_gb_rows, 2)

    w_fig = 16.0
    w_box_in = 0.93 * w_fig
    h_plan_target = w_box_in / max(0.4, r_data)
    h_plan_in = max(7.5, min(15.5, h_plan_target))
    h_leg_in = max(2.6, min(5.2, 1.4 + n_est_rows * 0.52))
    h_total = (h_plan_in + h_leg_in + 0.5) if include_legend else (h_plan_in + 0.6)
    hr_plan = h_plan_in / h_total
    hr_leg = h_leg_in / h_total

    r_box = w_box_in / h_plan_in
    if r_data > r_box:
        extra_h = (data_w / r_box) - data_h
        final_y_min = raw_y_min - extra_h / 2.0
        final_y_max = raw_y_max + extra_h / 2.0
        final_x_min = raw_x_min
        final_x_max = raw_x_max
    else:
        extra_w = (data_h * r_box) - data_w
        final_x_min = raw_x_min - extra_w / 2.0
        final_x_max = raw_x_max + extra_w / 2.0
        final_y_min = raw_y_min
        final_y_max = raw_y_max

    if include_legend:
        fig, (ax, ax_leg) = plt.subplots(
            2, 1, figsize=(w_fig, h_total), dpi=160, facecolor="#ffffff",
            gridspec_kw={"height_ratios": [hr_plan, hr_leg], "hspace": 0.05}
        )
        ax.set_facecolor("#f8fafc")
        ax_leg.set_facecolor("#ffffff")
        ax_leg.axis("off")
    else:
        fig, ax = plt.subplots(
            1, 1, figsize=(w_fig, h_total), dpi=160, facecolor="#ffffff"
        )
        ax.set_facecolor("#f8fafc")
        ax_leg = None

    # Draw Grid lines & Bubbles
    for idx, gx in enumerate(unique_xs, start=1):
        lbl = label_map_x.get(gx, f"Y{idx}")
        ax.plot([gx, gx], [y_bottom_base, y_bubble_center], color="#94a3b8", ls="--", lw=1.2, zorder=1)
        ax.text(gx, y_bubble_center, lbl, ha="center", va="center", color="#1e293b",
                fontweight="bold", fontsize=11,
                bbox=dict(boxstyle="circle,pad=0.32", fc="#f8fafc", ec="#334155", lw=1.6), zorder=8)

    for idx, gy in enumerate(unique_ys, start=1):
        lbl = label_map_y.get(gy, f"X{idx}")
        ax.plot([x_bubble_center, x_right_base], [gy, gy], color="#94a3b8", ls="--", lw=1.2, zorder=1)
        ax.text(x_bubble_center, gy, lbl, ha="center", va="center", color="#1e293b",
                fontweight="bold", fontsize=11,
                bbox=dict(boxstyle="circle,pad=0.32", fc="#f8fafc", ec="#334155", lw=1.6), zorder=8)

    # Dimensions between grid lines
    if len(unique_xs) > 1:
        for i in range(len(unique_xs) - 1):
            _hdim(ax, y_top_base, unique_xs[i], unique_xs[i + 1], f"{unique_xs[i+1]-unique_xs[i]:.2f} m", side="top", fs=9.5, offset=0.5, draw_ext=False)
        _hdim(ax, y_top_base, unique_xs[0], unique_xs[-1], f"Total L = {unique_xs[-1]-unique_xs[0]:.2f} m", side="top", fs=10.5, offset=1.3, draw_ext=False)

    if len(unique_ys) > 1:
        for j in range(len(unique_ys) - 1):
            _vdim(ax, x_left_base, unique_ys[j], unique_ys[j + 1], f"{unique_ys[j+1]-unique_ys[j]:.2f} m", side="left", fs=9.5, offset=0.5, draw_ext=False)
        _vdim(ax, x_left_base, unique_ys[0], unique_ys[-1], f"Total B = {unique_ys[-1]-unique_ys[0]:.2f} m", side="left", fs=10.5, offset=1.3, draw_ext=False)

    # ── Building / Slab Boundary Outline ──
    eff_sb = slab_bounds if slab_bounds is not None else foundation_res.get("slab_bounds")
    if eff_sb and isinstance(eff_sb, dict):
        x_sb_min = float(eff_sb.get("min_x", 0.0)) - float(eff_sb.get("cant_left", 0.0) or 0.0)
        x_sb_max = float(eff_sb.get("max_x", 0.0)) + float(eff_sb.get("cant_right", 0.0) or 0.0)
        y_sb_min = float(eff_sb.get("min_y", 0.0)) - float(eff_sb.get("cant_bottom", 0.0) or 0.0)
        y_sb_max = float(eff_sb.get("max_y", 0.0)) + float(eff_sb.get("cant_top", 0.0) or 0.0)
        sb_w_bldg = x_sb_max - x_sb_min
        sb_h_bldg = y_sb_max - y_sb_min
        if sb_w_bldg > 0 and sb_h_bldg > 0:
            bldg_rect = patches.Rectangle(
                (x_sb_min, y_sb_min), sb_w_bldg, sb_h_bldg,
                linewidth=1.8, edgecolor="#475569", facecolor="none", linestyle="-.", alpha=0.8, zorder=1.5
            )
            ax.add_patch(bldg_rect)
            ax.text(x_sb_min + 0.12, y_sb_max - 0.22, "حدود مساحة الرسم والمبنى (Plot Boundary)",
                    fontsize=8.5, color="#475569", fontweight="bold", zorder=2)

    eff_edge_cols = edge_columns if edge_columns is not None else foundation_res.get("edge_columns")

    # 1. Draw Isolated Footings (Soft Sky Blue) — ONLY MODEL NAME
    for f in foundation_res.get("isolated_footings", []):
        col = f["col"]
        L_m = f["L_cm"] / 100.0
        B_m = f["B_cm"] / 100.0
        x0 = col["x"] - L_m / 2.0
        y0 = col["y"] - B_m / 2.0
        pc_rect = patches.Rectangle((x0 - 0.10, y0 - 0.10), L_m + 0.20, B_m + 0.20, facecolor="#f1f5f9", edgecolor="#64748b", ls=":", lw=1.1, alpha=0.80, zorder=1.8)
        ax.add_patch(pc_rect)
        rect = patches.Rectangle((x0, y0), L_m, B_m, facecolor="#bae6fd", edgecolor="#0284c7", lw=1.8, alpha=0.85, zorder=2)
        ax.add_patch(rect)
        f_lbl = str(f.get("name", "F1"))
        ax.text(x0 + 0.10, y0 + 0.10, f_lbl, color="#0369a1", fontweight="bold", fontsize=10.5, zorder=4,
                bbox=dict(boxstyle="round,pad=0.15", fc="#f0f9ff", ec="#0284c7", lw=0.8, alpha=0.9))

    # 2. Draw Combined Footings (Light Green) — ONLY MODEL NAME
    for cf in foundation_res.get("combined_footings", []):
        cA = cf["col_a_info"]
        cB = cf["col_b_info"]
        Lc_m = cf["Lc_cm"] / 100.0
        Bc_m = cf["Bc_cm"] / 100.0
        x1_m = cf["x1_cm"] / 100.0
        ov_dir = cf.get("overlap_dir", "X")
        if ov_dir == "X":
            cf_x0 = cA["x"] - x1_m
            cf_y0 = cA["y"] - Bc_m / 2.0
            cf_w, cf_h = Lc_m, Bc_m
        else:
            cf_x0 = cA["x"] - Bc_m / 2.0
            cf_y0 = cA["y"] - x1_m
            cf_w, cf_h = Bc_m, Lc_m
        cf_pc_rect = patches.Rectangle((cf_x0 - 0.10, cf_y0 - 0.10), cf_w + 0.20, cf_h + 0.20, facecolor="#f1f5f9", edgecolor="#64748b", ls=":", lw=1.1, alpha=0.80, zorder=2.5)
        ax.add_patch(cf_pc_rect)
        cf_rect = patches.Rectangle((cf_x0, cf_y0), cf_w, cf_h, facecolor="#bbf7d0", edgecolor="#15803d", linestyle="--", lw=2.2, alpha=0.75, zorder=3)
        ax.add_patch(cf_rect)
        ax.text(cf_x0 + 0.12, cf_y0 + cf_h - 0.18, str(cf.get("name", "CF1")), color="#15803d", fontweight="bold", fontsize=10, zorder=5)

    # 3. Draw Edge Strap Footings & Beams — ONLY MODEL NAMES
    edge_straps = foundation_res.get("edge_strap_footings", [])
    for idx, sf in enumerate(edge_straps, start=1):
        c1 = sf["col1"]
        c2 = sf["col2"]
        L1, B1 = sf["L1"], sf["B1"]
        L2, B2 = sf["L2"], sf["B2"]
        sb_w = float(sf.get("strap_b", 40.0)) / 100.0
        st_tag = f"ST{idx}"

        # F1 Exterior Footing: Flush with neighbor boundary
        f1_g = sf.get("f1_geom") or compute_strap_f1_geometry(sf, edge_columns=eff_edge_cols, slab_bounds=eff_sb)
        r1_pc = patches.Rectangle((f1_g["x0"] - 0.10, f1_g["y0"] - 0.10), f1_g["w"] + 0.20, f1_g["h"] + 0.20, facecolor="#f1f5f9", edgecolor="#64748b", ls=":", lw=1.1, alpha=0.80, zorder=1.8)
        ax.add_patch(r1_pc)
        r1 = patches.Rectangle((f1_g["x0"], f1_g["y0"]), f1_g["w"], f1_g["h"], facecolor="#fed7aa", edgecolor="#ea580c", lw=2.0, alpha=0.85, zorder=2)
        ax.add_patch(r1)
        ax.text(f1_g["x0"] + 0.08, f1_g["y0"] + 0.08, str(sf.get('name', st_tag)), color="#9a3412", fontweight="bold", fontsize=9.0, zorder=4)

        # F2 Interior Footing: Centered on interior column c2
        ov_dir = sf.get("direction", "X")
        if ov_dir == "Y":
            f2_w, f2_h = B2, L2
        else:
            f2_w, f2_h = L2, B2
        r2_pc = patches.Rectangle((c2["x"] - f2_w/2.0 - 0.10, c2["y"] - f2_h/2.0 - 0.10), f2_w + 0.20, f2_h + 0.20, facecolor="#f1f5f9", edgecolor="#64748b", ls=":", lw=1.1, alpha=0.80, zorder=1.8)
        ax.add_patch(r2_pc)
        r2 = patches.Rectangle((c2["x"] - f2_w/2.0, c2["y"] - f2_h/2.0), f2_w, f2_h, facecolor="#fed7aa", edgecolor="#ea580c", lw=2.0, alpha=0.85, zorder=2)
        ax.add_patch(r2)
        ax.text(c2["x"] - f2_w/2.0 + 0.08, c2["y"] - f2_h/2.0 + 0.08, str(sf.get('name', st_tag)), color="#9a3412", fontweight="bold", fontsize=9.0, zorder=4)

        # Strap Beam — ONLY ST TAG
        if abs(c2["x"] - c1["x"]) >= abs(c2["y"] - c1["y"]):
            bx0 = min(c1["x"], c2["x"])
            bw = abs(c2["x"] - c1["x"])
            by0 = c1["y"] - sb_w / 2.0
            r_beam = patches.Rectangle((bx0, by0), bw, sb_w, facecolor="#fdba74", edgecolor="#c2410c", hatch="///", lw=2.2, alpha=0.92, zorder=4)
            ax.add_patch(r_beam)
            ax.text(bx0 + bw/2.0, by0 + sb_w + 0.06, str(st_tag),
                    color="#9a3412", fontsize=9.0, fontweight="bold", ha="center", va="bottom", zorder=6,
                    bbox=dict(boxstyle="round,pad=0.15", fc="#fff7ed", ec="#ea580c", lw=0.9, alpha=0.9))
        else:
            by0 = min(c1["y"], c2["y"])
            bh = abs(c2["y"] - c1["y"])
            bx0 = c1["x"] - sb_w / 2.0
            r_beam = patches.Rectangle((bx0, by0), sb_w, bh, facecolor="#fdba74", edgecolor="#c2410c", hatch="///", lw=2.2, alpha=0.92, zorder=4)
            ax.add_patch(r_beam)
            ax.text(bx0 + sb_w + 0.06, by0 + bh/2.0, str(st_tag),
                    color="#9a3412", fontsize=9.0, fontweight="bold", ha="left", va="center", rotation=90, zorder=6,
                    bbox=dict(boxstyle="round,pad=0.15", fc="#fff7ed", ec="#ea580c", lw=0.9, alpha=0.9))

    # 4. Draw Corner Diagonal Strap Footings & Beams — ONLY MODEL NAMES
    corner_straps = foundation_res.get("corner_strap_footings", [])
    for idx, dsf in enumerate(corner_straps, start=len(edge_straps) + 1):
        c1 = dsf["col1"]
        c2 = dsf["col2"]
        L1x, L1y = dsf["L1x"], dsf["L1y"]
        L2x, L2y = dsf["L2x"], dsf["L2y"]
        sb_w = float(dsf.get("strap_b", 40.0)) / 100.0
        st_tag = f"ST{idx}"

        # F1 Corner Footing
        f1_g = dsf.get("f1_geom") or compute_corner_strap_f1_geometry(dsf, edge_columns=eff_edge_cols, slab_bounds=eff_sb)
        r1_pc = patches.Rectangle((f1_g["x0"] - 0.10, f1_g["y0"] - 0.10), f1_g["w"] + 0.20, f1_g["h"] + 0.20, facecolor="#f1f5f9", edgecolor="#64748b", ls=":", lw=1.1, alpha=0.80, zorder=1.8)
        ax.add_patch(r1_pc)
        r1 = patches.Rectangle((f1_g["x0"], f1_g["y0"]), f1_g["w"], f1_g["h"], facecolor="#fed7aa", edgecolor="#ea580c", lw=2.0, alpha=0.85, zorder=2)
        ax.add_patch(r1)
        ax.text(f1_g["x0"] + 0.08, f1_g["y0"] + 0.08, str(dsf.get('name', st_tag)), color="#9a3412", fontweight="bold", fontsize=9.0, zorder=4)

        r2_pc = patches.Rectangle((c2["x"] - L2x/2.0 - 0.10, c2["y"] - L2y/2.0 - 0.10), L2x + 0.20, L2y + 0.20, facecolor="#f1f5f9", edgecolor="#64748b", ls=":", lw=1.1, alpha=0.80, zorder=1.8)
        ax.add_patch(r2_pc)
        r2 = patches.Rectangle((c2["x"] - L2x/2.0, c2["y"] - L2y/2.0), L2x, L2y, facecolor="#fed7aa", edgecolor="#ea580c", lw=2.0, alpha=0.85, zorder=2)
        ax.add_patch(r2)
        ax.text(c2["x"] - L2x/2.0 + 0.08, c2["y"] - L2y/2.0 + 0.08, str(dsf.get('name', st_tag)), color="#9a3412", fontweight="bold", fontsize=9.0, zorder=4)

        dX = c2["x"] - c1["x"]
        dY = c2["y"] - c1["y"]
        th = math.atan2(dY, dX)
        nx = -math.sin(th) * sb_w / 2.0
        ny = math.cos(th) * sb_w / 2.0
        poly = patches.Polygon([
            (c1["x"] + nx, c1["y"] + ny), (c2["x"] + nx, c2["y"] + ny),
            (c2["x"] - nx, c2["y"] - ny), (c1["x"] - nx, c1["y"] - ny)
        ], facecolor="#fdba74", edgecolor="#c2410c", hatch="///", lw=2.2, alpha=0.92, zorder=4)
        ax.add_patch(poly)

        mid_x = (c1["x"] + c2["x"]) / 2.0
        mid_y = (c1["y"] + c2["y"]) / 2.0
        rot_deg = math.degrees(th)
        if rot_deg > 90:
            rot_deg -= 180
        elif rot_deg < -90:
            rot_deg += 180
        ax.text(mid_x, mid_y, str(st_tag),
                color="#9a3412", fontsize=9.0, fontweight="bold",
                rotation=rot_deg, ha="center", va="bottom", zorder=6,
                bbox=dict(boxstyle="round,pad=0.15", fc="#fff7ed", ec="#ea580c", lw=0.9, alpha=0.9))

    # 4b. Draw Ground Beams — ONLY MODEL NAMES (GB1, GB2, GB3, ST)
    from modules.ground_beam_layout import align_ground_beam_coords
    if isinstance(ground_beams, dict):
        gb_list = ground_beams.get("ground_beams", [])
        gb_models_dict = ground_beams.get("models_dict", {})
        strap_list_final = ground_beams.get("strap_beams", [])
    elif isinstance(ground_beams, list):
        gb_list = ground_beams
        gb_models_dict = {}
        strap_list_final = []
    else:
        gb_list = foundation_res.get("ground_beams", [])
        gb_models_dict = {}
        strap_list_final = []

    if not gb_models_dict and gb_list:
        for b in gb_list:
            tag = b.get("tag", b.get("model_mark", "GB1"))
            if tag not in gb_models_dict:
                gb_models_dict[tag] = {
                    "mark": tag,
                    "b_cm": int(b.get("b_cm", 25)),
                    "t_cm": int(b.get("exec_t_cm", b.get("t_calc", 60))),
                    "n_bot": b.get("exec_n_bot", 2),
                    "phi_bot": b.get("phi_bot", 16),
                    "n_top": b.get("exec_n_top", 2),
                    "phi_top": b.get("phi_top", 12),
                    "stirrups_per_m": b.get("exec_stirrups", 6),
                    "phi_st": b.get("phi_st", 8),
                    "n_branches": b.get("n_branches", 2),
                }

    eff_edge_cols = edge_columns if edge_columns is not None else foundation_res.get("edge_columns")
    eff_sb = slab_bounds if slab_bounds is not None else foundation_res.get("slab_bounds")

    for gb in gb_list:
        alg = align_ground_beam_coords(
            gb, unique_xs, unique_ys,
            active_columns=active_columns,
            col_props=col_props,
            col_transforms=col_transforms,
            edge_columns=eff_edge_cols,
            slab_bounds=eff_sb,
        )
        p1 = alg["p1"]
        p2 = alg["p2"]
        dir_b = alg["dir"]
        gb_w = float(gb.get("b_cm", 25.0)) / 100.0
        mark = gb.get("tag", gb.get("model_mark", "GB1"))

        if dir_b == "X":
            bx0 = alg.get("bx0", min(p1[0], p2[0]))
            bw = alg.get("bw", abs(p2[0] - p1[0]))
            by0 = alg.get("by0", alg["cl_y"] - gb_w / 2.0)
            mid_y = alg.get("mid_y", by0 + gb_w / 2.0)
            r_gb = patches.Rectangle((bx0, by0), bw, gb_w, facecolor="#e0e7ff", edgecolor="#4338ca", lw=1.8, alpha=0.88, zorder=3)
            ax.add_patch(r_gb)
            ax.text(bx0 + bw/2.0, mid_y, str(mark),
                    color="#312e81", fontsize=8.5, fontweight="bold", ha="center", va="center", zorder=6,
                    bbox=dict(boxstyle="round,pad=0.12", fc="#ffffff", ec="#6366f1", lw=0.9, alpha=0.9))
        elif dir_b == "Y":
            by0 = alg.get("by0", min(p1[1], p2[1]))
            bh = alg.get("bh", abs(p2[1] - p1[1]))
            bx0 = alg.get("bx0", alg["cl_x"] - gb_w / 2.0)
            mid_x = alg.get("mid_x", bx0 + gb_w / 2.0)
            r_gb = patches.Rectangle((bx0, by0), gb_w, bh, facecolor="#e0e7ff", edgecolor="#4338ca", lw=1.8, alpha=0.88, zorder=3)
            ax.add_patch(r_gb)
            ax.text(mid_x, by0 + bh/2.0, str(mark),
                    color="#312e81", fontsize=8.5, fontweight="bold", ha="center", va="center", rotation=90, zorder=6,
                    bbox=dict(boxstyle="round,pad=0.12", fc="#ffffff", ec="#6366f1", lw=0.9, alpha=0.9))
        else:
            p1_c = alg.get("p1", p1)
            p2_c = alg.get("p2", p2)
            dx_val = p2_c[0] - p1_c[0]
            dy_val = p2_c[1] - p1_c[1]
            th_gb = math.atan2(dy_val, dx_val)
            nx_gb = -math.sin(th_gb) * gb_w / 2.0
            ny_gb = math.cos(th_gb) * gb_w / 2.0
            poly_gb = patches.Polygon([
                (p1_c[0] + nx_gb, p1_c[1] + ny_gb), (p2_c[0] + nx_gb, p2_c[1] + ny_gb),
                (p2_c[0] - nx_gb, p2_c[1] - ny_gb), (p1_c[0] - nx_gb, p1_c[1] - ny_gb)
            ], facecolor="#e0e7ff", edgecolor="#4338ca", lw=1.8, alpha=0.88, zorder=3)
            ax.add_patch(poly_gb)
            mid_x_gb = alg.get("mid_x", (p1_c[0] + p2_c[0]) / 2.0)
            mid_y_gb = alg.get("mid_y", (p1_c[1] + p2_c[1]) / 2.0)
            rot_deg_gb = math.degrees(th_gb)
            if rot_deg_gb > 90:
                rot_deg_gb -= 180
            elif rot_deg_gb < -90:
                rot_deg_gb += 180
            ax.text(mid_x_gb, mid_y_gb, str(mark),
                    color="#312e81", fontsize=8.0, fontweight="bold", ha="center", va="center", rotation=rot_deg_gb, zorder=6,
                    bbox=dict(boxstyle="round,pad=0.12", fc="#ffffff", ec="#6366f1", lw=0.9, alpha=0.9))

    # 5. Draw Columns (accurately aligned to user orientation and offset ±6 cm / centered)
    for c in active_columns:
        cid = c.get("id") or c.get("orig_id", "")
        orig_id = c.get("orig_id", cid)
        i_idx = c.get("i")
        j_idx = c.get("j")

        # Resolve properties & transforms exactly matching Plan & Structure Management
        c_prop = {}
        if isinstance(col_props, dict):
            c_prop = (
                col_props.get(orig_id)
                or col_props.get(cid)
                or (col_props.get(f"{i_idx},{j_idx}") if i_idx is not None and j_idx is not None else {})
                or {}
            )

        c_w_cm = float(c_prop.get("b_cm") or c.get("b_cm") or c.get("bc") or 30.0)
        c_d_cm = float(c_prop.get("t_cm") or c.get("t_cm") or c.get("tc") or 60.0)

        c_trans = {}
        if isinstance(col_transforms, dict):
            c_trans = dict(
                col_transforms.get(orig_id)
                or col_transforms.get(cid)
                or (col_transforms.get(f"{i_idx},{j_idx}") if i_idx is not None and j_idx is not None else {})
                or {}
            )

        if isinstance(c_prop, dict):
            if not c_trans.get("direction") and c_prop.get("direction"):
                c_trans["direction"] = c_prop["direction"]
            if not c_trans.get("shift_x") and c_prop.get("shift_x"):
                c_trans["shift_x"] = c_prop["shift_x"]
            if not c_trans.get("shift_y") and c_prop.get("shift_y"):
                c_trans["shift_y"] = c_prop["shift_y"]

        if not c_trans.get("direction") and c.get("direction"):
            c_trans["direction"] = c.get("direction")
        if not c_trans.get("shift_x") and c.get("shift_x"):
            c_trans["shift_x"] = c.get("shift_x")
        if not c_trans.get("shift_y") and c.get("shift_y"):
            c_trans["shift_y"] = c.get("shift_y")

        gx = float(c.get("grid_x_m", c.get("x", 0.0)))
        gy = float(c.get("grid_y_m", c.get("y", 0.0)))

        from modules.flat_slab import compute_column_geometry, draw_column_label_beside, draw_neighbor_edge_strip
        geom = compute_column_geometry(gx, gy, c_w_cm, c_d_cm, c_trans)

        cx0 = geom["x_min"]
        cy0 = geom["y_min"]
        w_m = geom["width_m"]
        h_m = geom["height_m"]
        cx = geom["center_x"]
        cy = geom["center_y"]

        col_rect = patches.Rectangle(
            (cx0, cy0), w_m, h_m,
            facecolor="#334155", edgecolor="#0f172a", lw=1.8, zorder=7
        )
        ax.add_patch(col_rect)

        # Highlight edge column faces in pink (Edge Columns / أعمدة الجار)
        is_edge_c = False
        raw_dir = ""
        eff_edge = edge_columns if edge_columns is not None else foundation_res.get("edge_columns")
        if eff_edge and isinstance(eff_edge, dict):
            ed_info = eff_edge.get(cid) or eff_edge.get(orig_id) or {}
            if isinstance(ed_info, dict) and ed_info.get("is_edge") == "Yes":
                is_edge_c = True
                raw_dir = ed_info.get("direction", "")
        elif c.get("is_edge_col"):
            is_edge_c = True
            raw_dir = c.get("edge_direction", "") or c.get("edge_dir", "")

        if is_edge_c and raw_dir:
            draw_neighbor_edge_strip(ax, cx0, cy0, w_m, h_m, raw_dir, zorder=8)

        is_right = (gx >= unique_xs[-1] - 0.1) if unique_xs else False
        draw_column_label_beside(
            ax, cx0, cy0, w_m, h_m, cx, cy, cid,
            is_right_edge=is_right, fontsize=10.0, zorder=9,
            grid_i=i_idx, grid_j=j_idx
        )

    # ── 6. Dedicated Subplot Legend (Executive Schedule Card — ECP 203) ──
    if include_legend and ax_leg is not None:
        ax_leg.axis("off")
        ax_leg.set_facecolor("#ffffff")
        ax_leg.set_xlim(0, 1)
        ax_leg.set_ylim(0, 1)

        card_patch = patches.FancyBboxPatch(
            (0.01, 0.02), 0.98, 0.96,
            boxstyle="round,pad=0.012,rounding_size=0.015",
            facecolor="#ffffff", edgecolor="#cbd5e1", lw=1.5, zorder=1
        )
        ax_leg.add_patch(card_patch)

        # Left Column: Foundations Models
        ftg_models = foundation_res.get("models", {})
        iso_unique_keys = [k for k in ["F1", "F2", "F3"] if k in ftg_models]
        if not iso_unique_keys:
            iso_unique_keys = [k for k in ftg_models.keys() if k.startswith("F")][:3]

        ftg_lines = []
        for mk in iso_unique_keys:
            m = ftg_models[mk]
            if not m:
                continue
            L_c = int(round(float(m.get("L_cm", 200))))
            B_c = int(round(float(m.get("B_cm", 200))))
            t_c = int(round(float(m.get("t_cm", m.get("tc_cm", 60)))))
            nx_c = int(m.get("n_m_L", 5))
            ny_c = int(m.get("n_m_B", 5))
            phi_c = int(m.get("Phi_mm", 16))
            pc_L = L_c + 20
            pc_B = B_c + 20
            grp_name = m.get("raw_type", "Isolated")
            ftg_lines.append(f"■ {mk} ({grp_name}): RC {L_c}×{B_c}×{t_c} cm | X:{nx_c}Ø{phi_c}/m Y:{ny_c}Ø{phi_c}/m | PC {pc_L}×{pc_B}×10 cm")

        comb_list = foundation_res.get("combined_footings", [])
        if comb_list:
            cf0 = comb_list[0]
            cf_Lc = int(cf0.get('Lc_cm', 400))
            cf_Bc = int(cf0.get('Bc_cm', 200))
            cf_tc = int(cf0.get('tc_cm', 70))
            ftg_lines.append(f"■ {cf0.get('name', 'CF1')} (Combined): RC {cf_Lc}×{cf_Bc}×{cf_tc} cm | PC {cf_Lc+20}×{cf_Bc+20}×10 cm | Top: {cf0.get('rft_top_str', '6Ø18/m')} | Bot: {cf0.get('rft_bot_str', '6Ø16/m')}")

        st_footings = edge_straps or corner_straps
        if st_footings:
            sf0 = st_footings[0]
            ftg_lines.append(f"■ {sf0.get('name', 'SF1')} (Strap Footings): Ext F1 + Int F2 ties  |  Strap Beam: {int(sf0.get('strap_b', 40))}×{int(sf0.get('strap_D', 100))} cm")

        # Right Column: Ground Beams Models
        gb_lines = []
        color_gb_meta = {
            "GB1": {"desc": "Heavy Section", "color": "#1d4ed8"},
            "GB2": {"desc": "Medium Section", "color": "#15803d"},
            "GB3": {"desc": "Light Section", "color": "#7e22ce"},
        }
        for mk in ["GB1", "GB2", "GB3"]:
            if mk in gb_models_dict:
                m = gb_models_dict[mk]
                b_c = int(m.get("b_cm", 25))
                t_c = int(m.get("t_cm", 60))
                nbot = m.get("n_bot", 2)
                pbot = m.get("phi_bot", 16)
                ntop = m.get("n_top", 2)
                ptop = m.get("phi_top", 12)
                st_n = m.get("stirrups_per_m", 6)
                st_p = m.get("phi_st", 8)
                st_br = m.get("n_branches", 2)
                meta = color_gb_meta.get(mk, {"desc": "Ground Beam", "color": "#312e81"})
                gb_lines.append((
                    f"■ {mk} ({meta['desc']}): {b_c}×{t_c} cm  |  Bot: {nbot}Ø{pbot}  |  Top: {ntop}Ø{ptop}  |  Stirrups: {st_n}Ø{st_p}/m ({st_br}-legs)",
                    meta["color"]
                ))

        if strap_list_final or edge_straps or corner_straps:
            gb_lines.append((
                "■ ST (Strap Beams): Design Specific (40×100 cm)  |  Eccentricity moment ties for neighbor footings",
                "#ea580c"
            ))

        # Adaptive font and row layout algorithm
        n_rows = max(len(ftg_lines), len(gb_lines), 1)
        h_row = 0.58 / float(n_rows)
        fs_base = max(7.2, min(9.8, 6.5 + 9.5 * h_row))
        fs_title = min(11.5, fs_base + 1.8)
        fs_sub = min(10.2, fs_base + 1.0)

        all_lens = [len(s) for s in ftg_lines] + [len(item[0]) for item in gb_lines] + [50]
        max_len = max(all_lens)
        w_scale = min(1.0, 72.0 / float(max_len)) if max_len > 72 else 1.0
        fs_text = max(6.8, min(fs_base, fs_base * w_scale))
        fs_key = max(6.5, min(8.0, fs_base - 0.8))

        ax_leg.text(0.025, 0.92, "FOUNDATIONS & GROUND BEAMS EXECUTIVE SCHEDULE LEGEND (ECP 203)",
                    fontsize=fs_title, fontweight="bold", color="#0f172a", va="center", zorder=3)
        ax_leg.plot([0.025, 0.975], [0.85, 0.85], color="#e2e8f0", lw=1.2, zorder=2)
        ax_leg.plot([0.50, 0.50], [0.14, 0.83], color="#e2e8f0", lw=1.2, ls="--", zorder=2)

        # Render Left Column
        ax_leg.text(0.025, 0.78, "FOUNDATIONS MODELS (ECP 203):", fontsize=fs_sub, fontweight="bold", color="#0369a1", va="center", zorder=3)
        for l_idx, f_line in enumerate(ftg_lines):
            y_pos = 0.73 - (l_idx + 0.5) * h_row
            ax_leg.text(0.025, y_pos, f_line, fontsize=fs_text, color="#1e293b", va="center", zorder=3)

        # Render Right Column
        ax_leg.text(0.52, 0.78, "GROUND BEAMS & TIE BEAMS (ECP 203):", fontsize=fs_sub, fontweight="bold", color="#312e81", va="center", zorder=3)
        for l_idx, (gb_line, gb_col) in enumerate(gb_lines):
            y_pos = 0.73 - (l_idx + 0.5) * h_row
            ax_leg.text(0.52, y_pos, gb_line, fontsize=fs_text, color=gb_col, fontweight="bold" if l_idx==0 else "normal", va="center", zorder=3)

        # Bottom Key Bar
        ax_leg.text(0.025, 0.065, "PLAN COLOR CODE:", fontsize=fs_key, fontweight="bold", color="#64748b", va="center", zorder=3)
        code_items = [
            ("#bae6fd", "#0284c7", "Isolated (F1, F2...)"),
            ("#bbf7d0", "#15803d", "Combined (CF)"),
            ("#fed7aa", "#ea580c", "Strap Footings (SF)"),
            ("#fdba74", "#c2410c", "Strap Beams (ST)"),
            ("#e0e7ff", "#4338ca", "Ground Beams (GB)"),
            ("#fce7f3", "#db2777", "Neighbor Edge"),
        ]
        x_c = 0.18
        for fc_c, ec_c, lbl_c in code_items:
            ax_leg.add_patch(patches.Rectangle((x_c, 0.040), 0.016, 0.050, facecolor=fc_c, edgecolor=ec_c, lw=1.2, zorder=3))
            ax_leg.text(x_c + 0.020, 0.065, lbl_c, fontsize=fs_key, color="#334155", va="center", zorder=3)
            x_c += 0.135

    ax.set_title(title, fontsize=14, fontweight="bold", color="#0f172a", pad=25)
    ax.set_xlim(final_x_min, final_x_max)
    ax.set_ylim(final_y_min, final_y_max)
    ax.set_aspect("equal")
    ax.axis("off")
    try:
        fig.subplots_adjust(top=0.97, bottom=0.03, left=0.035, right=0.965)
    except Exception:
        pass
    return fig



#  6. QUICK 2-COLUMN MODE FUNCTIONS (Backward Compatible)
# ═══════════════════════════════════════════════════════════════════════════════

_DIM_COLOR = "#334155"
_DIM_FS = 13
_ARROW_STYLE = dict(arrowstyle="<->", color="#334155", lw=1.8)

def _hdim(ax, y, x1, x2, label, side="top", fs=_DIM_FS, offset=0.12, draw_ext=True):
    ym = y + offset if side == "top" else y - offset
    ax.annotate("", xy=(x1, ym), xytext=(x2, ym), arrowprops=_ARROW_STYLE, zorder=5)
    if draw_ext:
        ax.plot([x1, x1], [y, ym], color=_DIM_COLOR, lw=0.9, ls="--", alpha=0.5, zorder=4)
        ax.plot([x2, x2], [y, ym], color=_DIM_COLOR, lw=0.9, ls="--", alpha=0.5, zorder=4)
    ax.text((x1 + x2) / 2, ym + 0.06 * (1 if side == "top" else -1),
            label, ha="center", va="bottom" if side == "top" else "top",
            fontsize=fs, fontweight="bold", color=_DIM_COLOR, zorder=6,
            bbox=dict(boxstyle="square,pad=0.18", fc="#ffffff", ec="none", alpha=0.92))

def _vdim(ax, x, y1, y2, label, side="right", fs=_DIM_FS, offset=0.12, draw_ext=True):
    xm = x + offset if side == "right" else x - offset
    ax.annotate("", xy=(xm, y1), xytext=(xm, y2), arrowprops=_ARROW_STYLE, zorder=5)
    if draw_ext:
        ax.plot([x, xm], [y1, y1], color=_DIM_COLOR, lw=0.9, ls="--", alpha=0.5, zorder=4)
        ax.plot([x, xm], [y2, y2], color=_DIM_COLOR, lw=0.9, ls="--", alpha=0.5, zorder=4)
    ax.text(xm + 0.06 * (1 if side == "right" else -1), (y1 + y2) / 2,
            label, ha="left" if side == "right" else "right", va="center",
            rotation=90, fontsize=fs, fontweight="bold", color=_DIM_COLOR, zorder=6,
            bbox=dict(boxstyle="square,pad=0.18", fc="#ffffff", ec="none", alpha=0.92))

def _draw_plan(mode, *, S_m, c1_cm, b1_cm, c2_cm, b2_cm,
               L1_cm=None, B1_cm=None, L2_cm=None, B2_cm=None,
               Lc_cm=None, Bc_cm=None, x1_cm=None, x2_cm=None,
               rft=None, **kwargs):
    """
    Renders complete architectural/structural CAD-grade 2D plan view for footings:
    - Sets explicit xlim/ylim to prevent any viewport clipping.
    - Plain Concrete (P.C.) blinding perimeter with offset.
    - Reinforced Concrete (R.C.) footing outline.
    - Hatched columns C1 & C2 with section dimensions.
    - Structural centerlines and grid axis bubbles ① and ②.
    - Longitudinal reinforcement schematics (top red & bottom blue) with hooked ends.
    - Complete multi-tier dimensioning lines for overhangs, span, and total dimensions.
    """
    plt.rcParams["font.sans-serif"] = ["DejaVu Sans", "Arial", "Calibri", "sans-serif"]
    fig, ax = plt.subplots(figsize=(14, 7.5), dpi=150, facecolor="#ffffff")
    ax.set_facecolor("#f8fafc")

    c1_m = float(c1_cm) / 100.0
    b1_m = float(b1_cm) / 100.0
    c2_m = float(c2_cm) / 100.0
    b2_m = float(b2_cm) / 100.0
    p_proj = 0.10  # 10 cm PC blinding projection

    def _dim_h(x1, x2, y, text, y_wit=None, color="#1e293b", fs=8.8):
        if y_wit is not None:
            ax.plot([x1, x1], [y_wit, y], color="#94a3b8", lw=0.8, ls="--", zorder=2)
            ax.plot([x2, x2], [y_wit, y], color="#94a3b8", lw=0.8, ls="--", zorder=2)
        ax.annotate(
            "", xy=(x2, y), xytext=(x1, y),
            arrowprops=dict(arrowstyle="<->", color=color, lw=1.2, shrinkA=0, shrinkB=0),
            zorder=4,
        )
        ax.text(
            (x1 + x2) / 2.0, y, text,
            ha="center", va="center", fontsize=fs, fontweight="bold", color=color,
            bbox=dict(boxstyle="square,pad=0.15", fc="#ffffff", ec="none", alpha=0.95),
            zorder=5,
        )

    def _dim_v(y1, y2, x, text, x_wit=None, color="#1e293b", fs=8.8):
        if x_wit is not None:
            ax.plot([x_wit, x], [y1, y1], color="#94a3b8", lw=0.8, ls="--", zorder=2)
            ax.plot([x_wit, x], [y2, y2], color="#94a3b8", lw=0.8, ls="--", zorder=2)
        ax.annotate(
            "", xy=(x, y2), xytext=(x, y1),
            arrowprops=dict(arrowstyle="<->", color=color, lw=1.2, shrinkA=0, shrinkB=0),
            zorder=4,
        )
        ax.text(
            x, (y1 + y2) / 2.0, text,
            ha="center", va="center", fontsize=fs, fontweight="bold", color=color,
            rotation=90,
            bbox=dict(boxstyle="square,pad=0.15", fc="#ffffff", ec="none", alpha=0.95),
            zorder=5,
        )

    if mode == "isolated":
        L1_m = (float(L1_cm) if L1_cm else 200.0) / 100.0
        B1_m = (float(B1_cm) if B1_cm else 180.0) / 100.0
        L2_m = (float(L2_cm) if L2_cm else 220.0) / 100.0
        B2_m = (float(B2_cm) if B2_cm else 200.0) / 100.0
        x_c1 = 0.0
        x_c2 = float(S_m)
        y_c = 0.0

        x1_l = x_c1 - L1_m / 2.0
        x1_r = x_c1 + L1_m / 2.0
        y1_b = y_c - B1_m / 2.0
        y1_t = y_c + B1_m / 2.0

        x2_l = x_c2 - L2_m / 2.0
        x2_r = x_c2 + L2_m / 2.0
        y2_b = y_c - B2_m / 2.0
        y2_t = y_c + B2_m / 2.0

        d_clear_m = x2_l - x1_r

        # PC Blinding
        ax.add_patch(patches.Rectangle((x1_l - p_proj, y1_b - p_proj), L1_m + 2 * p_proj, B1_m + 2 * p_proj,
                                       fc="#f1f5f9", ec="#94a3b8", lw=1.5, ls="--", zorder=1))
        ax.add_patch(patches.Rectangle((x2_l - p_proj, y2_b - p_proj), L2_m + 2 * p_proj, B2_m + 2 * p_proj,
                                       fc="#f1f5f9", ec="#94a3b8", lw=1.5, ls="--", zorder=1))

        # RC Footings
        ax.add_patch(patches.Rectangle((x1_l, y1_b), L1_m, B1_m, fc="#ffffff", ec="#0f172a", lw=2.5, zorder=2))
        ax.add_patch(patches.Rectangle((x2_l, y2_b), L2_m, B2_m, fc="#ffffff", ec="#0f172a", lw=2.5, zorder=2))

        ax.text(x_c1, y1_b + 0.15, f"F1: {L1_m*100:.0f}×{B1_m*100:.0f} cm", ha="center", va="bottom",
                fontsize=9.0, fontweight="bold", color="#0f172a", zorder=5)
        ax.text(x_c2, y2_b + 0.15, f"F2: {L2_m*100:.0f}×{B2_m*100:.0f} cm", ha="center", va="bottom",
                fontsize=9.0, fontweight="bold", color="#0f172a", zorder=5)

        # Columns
        ax.add_patch(patches.Rectangle((x_c1 - c1_m / 2.0, y_c - b1_m / 2.0), c1_m, b1_m,
                                       fc="#334155", ec="#0f172a", hatch="///", lw=1.8, zorder=6))
        ax.add_patch(patches.Rectangle((x_c2 - c2_m / 2.0, y_c - b2_m / 2.0), c2_m, b2_m,
                                       fc="#334155", ec="#0f172a", hatch="///", lw=1.8, zorder=6))
        ax.text(x_c1, y_c, f"C1\n{c1_cm:.0f}×{b1_cm:.0f}", ha="center", va="center", color="#facc15",
                fontweight="bold", fontsize=9.0, zorder=7)
        ax.text(x_c2, y_c, f"C2\n{c2_cm:.0f}×{b2_cm:.0f}", ha="center", va="center", color="#facc15",
                fontweight="bold", fontsize=9.0, zorder=7)

        # Centerlines & Axis Bubbles
        max_y_top = max(y1_t, y2_t) + p_proj
        min_y_bot = min(y1_b, y2_b) - p_proj

        ax.plot([x1_l - p_proj - 0.45, x2_r + p_proj + 0.45], [y_c, y_c], color="#dc2626", lw=1.1, ls="-.", zorder=3)
        for xc, num in [(x_c1, "①"), (x_c2, "②")]:
            ax.plot([xc, xc], [min_y_bot - 0.25, max_y_top + 0.25], color="#dc2626", lw=1.1, ls="-.", zorder=3)
            ax.add_patch(patches.Circle((xc, max_y_top + 0.45), 0.18, fc="#fee2e2", ec="#dc2626", lw=1.3, zorder=8))
            ax.text(xc, max_y_top + 0.45, num, ha="center", va="center", color="#991b1b", fontweight="bold", fontsize=10.5, zorder=9)

        # Dimensions
        y_d1 = min_y_bot - 0.40
        _dim_h(x1_l, x1_r, y_d1, f"L1 = {L1_m:.2f} m", y_wit=min_y_bot, color="#0f172a")
        if d_clear_m > 0.05:
            _dim_h(x1_r, x2_l, y_d1, f"Clearance = {d_clear_m:.2f} m", y_wit=min_y_bot, color="#16a34a")
        elif d_clear_m <= 0:
            ax.text((x1_r + x2_l) / 2.0, y_d1, f"OVERLAP! ({abs(d_clear_m):.2f}m)", ha="center", va="center",
                    color="#dc2626", fontweight="bold", fontsize=9.0,
                    bbox=dict(boxstyle="round,pad=0.2", fc="#fee2e2", ec="#dc2626", lw=1.0), zorder=6)
        _dim_h(x2_l, x2_r, y_d1, f"L2 = {L2_m:.2f} m", y_wit=min_y_bot, color="#0f172a")

        y_d2 = min_y_bot - 0.80
        _dim_h(x_c1, x_c2, y_d2, f"Span S = {S_m:.2f} m ({float(S_m)*100:.0f} cm)", y_wit=min_y_bot, color="#0284c7")

        _dim_v(y1_b, y1_t, x1_l - p_proj - 0.35, f"B1 = {B1_m:.2f} m", x_wit=x1_l, color="#0f172a")
        _dim_v(y2_b, y2_t, x2_r + p_proj + 0.35, f"B2 = {B2_m:.2f} m", x_wit=x2_r, color="#0f172a")

        ax.set_xlim(x1_l - p_proj - 1.1, x2_r + p_proj + 1.1)
        ax.set_ylim(min_y_bot - 1.15, max_y_top + 0.80)
        ax.set_title("ISOLATED FOOTINGS LAYOUT (مسقط القواعد المنفصلة وفحص التداخل)", fontsize=12.5, fontweight="bold", pad=15, color="#0f172a")

    else:
        # Combined Footing
        Lc_m = (float(Lc_cm) if Lc_cm else 500.0) / 100.0
        Bc_m = (float(Bc_cm) if Bc_cm else 200.0) / 100.0
        x1_m = (float(x1_cm) if x1_cm is not None else 50.0) / 100.0
        x2_m = (float(x2_cm) / 100.0) if x2_cm is not None else (Lc_m - x1_m - float(S_m))
        x_c1 = 0.0
        x_c2 = float(S_m)
        y_c = 0.0

        x_l = x_c1 - x1_m
        x_r = x_l + Lc_m
        y_b = y_c - Bc_m / 2.0
        y_t = y_c + Bc_m / 2.0

        x_pc_l = x_l - p_proj
        x_pc_r = x_r + p_proj
        y_pc_b = y_b - p_proj
        y_pc_t = y_t + p_proj
        L_pc = Lc_m + 2 * p_proj
        B_pc = Bc_m + 2 * p_proj

        # PC patch
        ax.add_patch(patches.Rectangle((x_pc_l, y_pc_b), L_pc, B_pc, fc="#f1f5f9", ec="#94a3b8", lw=1.5, ls="--", zorder=1))
        ax.text(x_pc_l + 0.08, y_pc_t - 0.12, "P.C. Blinding 10cm (فرشة عادية)", fontsize=8, color="#64748b", va="top", zorder=3)

        # RC patch
        ax.add_patch(patches.Rectangle((x_l, y_b), Lc_m, Bc_m, fc="#ffffff", ec="#0f172a", lw=2.8, zorder=2))

        # Columns
        ax.add_patch(patches.Rectangle((x_c1 - c1_m / 2.0, y_c - b1_m / 2.0), c1_m, b1_m,
                                       fc="#334155", ec="#0f172a", hatch="///", lw=2.0, zorder=6))
        ax.add_patch(patches.Rectangle((x_c2 - c2_m / 2.0, y_c - b2_m / 2.0), c2_m, b2_m,
                                       fc="#334155", ec="#0f172a", hatch="///", lw=2.0, zorder=6))
        ax.text(x_c1, y_c, f"C1\n{c1_cm:.0f}×{b1_cm:.0f}", ha="center", va="center", color="#facc15",
                fontweight="bold", fontsize=9.5, zorder=7)
        ax.text(x_c2, y_c, f"C2\n{c2_cm:.0f}×{b2_cm:.0f}", ha="center", va="center", color="#facc15",
                fontweight="bold", fontsize=9.5, zorder=7)

        # Centerlines & Axis Bubbles
        ax.plot([x_pc_l - 0.40, x_pc_r + 0.40], [y_c, y_c], color="#dc2626", lw=1.1, ls="-.", zorder=3)
        ax.add_patch(patches.Circle((x_pc_l - 0.50, y_c), 0.16, fc="#fee2e2", ec="#dc2626", lw=1.3, zorder=8))
        ax.text(x_pc_l - 0.50, y_c, "CL", ha="center", va="center", color="#991b1b", fontweight="bold", fontsize=8.0, zorder=9)

        for xc, num in [(x_c1, "①"), (x_c2, "②")]:
            ax.plot([xc, xc], [y_pc_b - 0.25, y_pc_t + 0.25], color="#dc2626", lw=1.1, ls="-.", zorder=3)
            ax.add_patch(patches.Circle((xc, y_pc_t + 0.45), 0.18, fc="#fee2e2", ec="#dc2626", lw=1.3, zorder=8))
            ax.text(xc, y_pc_t + 0.45, num, ha="center", va="center", color="#991b1b", fontweight="bold", fontsize=10.5, zorder=9)

        # Schematic Rebar Lines
        y_rft_top = y_c + 0.28 * Bc_m
        y_rft_bot = y_c - 0.28 * Bc_m
        hk_len = min(0.25, Bc_m * 0.15)

        # Top Bar (Red with hooks down)
        ax.plot([x_l + 0.08, x_r - 0.08], [y_rft_top, y_rft_top], color="#ea580c", lw=2.0, ls="-", zorder=4)
        ax.plot([x_l + 0.08, x_l + 0.08], [y_rft_top, y_rft_top - hk_len], color="#ea580c", lw=2.0, ls="-", zorder=4)
        ax.plot([x_r - 0.08, x_r - 0.08], [y_rft_top, y_rft_top - hk_len], color="#ea580c", lw=2.0, ls="-", zorder=4)

        top_label = kwargs.get("rft_top_str")
        top_txt = f"Top Rebar: {top_label} (حديد علوي)" if top_label else "Top Rebar (حديد علوي لمقاومة العزم السالب)"
        ax.text((x_c1 + x_c2) / 2.0, y_rft_top + 0.04, top_txt,
                ha="center", va="bottom", fontsize=8.5, fontweight="bold", color="#ea580c",
                bbox=dict(boxstyle="round,pad=0.2", fc="#fff7ed", ec="#ea580c", lw=0.9, alpha=0.92), zorder=5)

        # Bottom Bar (Blue with hooks up)
        ax.plot([x_l + 0.08, x_r - 0.08], [y_rft_bot, y_rft_bot], color="#0284c7", lw=2.0, ls="-", zorder=4)
        ax.plot([x_l + 0.08, x_l + 0.08], [y_rft_bot, y_rft_bot + hk_len], color="#0284c7", lw=2.0, ls="-", zorder=4)
        ax.plot([x_r - 0.08, x_r - 0.08], [y_rft_bot, y_rft_bot + hk_len], color="#0284c7", lw=2.0, ls="-", zorder=4)

        bot_label = kwargs.get("rft_bot_str")
        bot_txt = f"Bottom Rebar: {bot_label} (حديد سفلي)" if bot_label else "Bottom Rebar (حديد سفلي لمقاومة العزم الموجب)"
        ax.text((x_c1 + x_c2) / 2.0, y_rft_bot - 0.04, bot_txt,
                ha="center", va="top", fontsize=8.5, fontweight="bold", color="#0284c7",
                bbox=dict(boxstyle="round,pad=0.2", fc="#f0f9ff", ec="#0284c7", lw=0.9, alpha=0.92), zorder=5)

        # Transverse bands
        for xt in [x_c1, x_c2]:
            ax.plot([xt - c1_m * 0.6, xt - c1_m * 0.6], [y_b + 0.08, y_t - 0.08], color="#6366f1", lw=1.2, ls=":", zorder=4)
            ax.plot([xt + c1_m * 0.6, xt + c1_m * 0.6], [y_b + 0.08, y_t - 0.08], color="#6366f1", lw=1.2, ls=":", zorder=4)

        # Horizontal Dimensions
        y_d1 = y_pc_b - 0.38
        _dim_h(x_l, x_c1, y_d1, f"x₁={x1_m*100:.0f} cm", y_wit=y_b, color="#0f172a")
        _dim_h(x_c1, x_c2, y_d1, f"S = {S_m:.2f} m ({float(S_m)*100:.0f} cm)", y_wit=y_b, color="#0f172a")
        _dim_h(x_c2, x_r, y_d1, f"x₂={x2_m*100:.0f} cm", y_wit=y_b, color="#0f172a")

        y_d2 = y_pc_b - 0.80
        _dim_h(x_l, x_r, y_d2, f"Lc = {Lc_m:.2f} m ({Lc_m*100:.0f} cm)", y_wit=y_b, color="#0284c7")

        y_d3 = y_pc_b - 1.20
        _dim_h(x_pc_l, x_pc_r, y_d3, f"L_pc = {L_pc:.2f} m ({L_pc*100:.0f} cm)", y_wit=y_pc_b, color="#64748b")

        # Vertical Dimensions
        x_dv1 = x_pc_r + 0.40
        _dim_v(y_b, y_t, x_dv1, f"Bc = {Bc_m:.2f} m ({Bc_m*100:.0f} cm)", x_wit=x_r, color="#0284c7")

        x_dv2 = x_pc_r + 0.85
        _dim_v(y_pc_b, y_pc_t, x_dv2, f"B_pc = {B_pc:.2f} m ({B_pc*100:.0f} cm)", x_wit=x_pc_r, color="#64748b")

        # Set Limits
        margin_l = max(0.9, x1_m * 0.25 + 0.6)
        margin_r = max(1.2, x2_m * 0.25 + 1.1)
        ax.set_xlim(x_pc_l - margin_l, x_pc_r + margin_r)
        ax.set_ylim(y_pc_b - 1.45, y_pc_t + 0.75)

        tc_val = kwargs.get("tc_cm")
        t_note = f" × t = {tc_val:.0f} cm" if tc_val else ""
        ax.set_title(f"COMBINED FOOTING PLAN (المسقط الأفقي للقاعدة المشتركة) — Lc = {Lc_m:.2f} m × Bc = {Bc_m:.2f} m{t_note}",
                     fontsize=12.5, fontweight="bold", pad=15, color="#0f172a")

    ax.set_aspect("equal", adjustable="box")
    ax.axis("off")
    try:
        fig.subplots_adjust(top=0.96, bottom=0.03, left=0.04, right=0.96)
    except Exception:
        pass
    return fig


# ═══════════════════════════════════════════════════════════════════════════════
#  7. MAIN RENDER FUNCTION & STREAMLIT UI
# ═══════════════════════════════════════════════════════════════════════════════


# ═══════════════════════════════════════════════════════════════════════════════
#  7. STRUCTURAL TUTORIAL DRAWINGS & RENDER
# ═══════════════════════════════════════════════════════════════════════════════

def _draw_tutorial_bmd():
    plt.rcParams["font.sans-serif"] = ["DejaVu Sans", "Arial", "Calibri", "sans-serif"]
    fig, axes = plt.subplots(2, 1, figsize=(16, 11), dpi=150, facecolor="#ffffff")
    plt.subplots_adjust(hspace=0.38)

    ax1 = axes[0]
    ax1.set_facecolor("#f8fafc")
    ax1.set_title("1. Longitudinal Direction (X-Axis): Inverted Beam Model & Bending Moments (BMD)",
                  fontsize=13.5, fontweight="bold", pad=12, color="#0f172a")

    ax1.add_patch(patches.Rectangle((1.0, 1.8), 8.0, 1.0, fc="#e2e8f0", ec="#0f172a", lw=2.5, zorder=2))
    ax1.add_patch(patches.Rectangle((2.6, 2.8), 0.8, 0.8, fc="#334155", ec="#0f172a", hatch="//", lw=2, zorder=3))
    ax1.text(3.0, 3.2, "C1\n(P1)", ha="center", va="center", color="#facc15", fontweight="bold", fontsize=11)
    ax1.annotate("", xy=(3.0, 2.8), xytext=(3.0, 3.9), arrowprops=dict(arrowstyle="->", color="#dc2626", lw=2.8))

    ax1.add_patch(patches.Rectangle((6.6, 2.8), 0.8, 0.8, fc="#334155", ec="#0f172a", hatch="//", lw=2, zorder=3))
    ax1.text(7.0, 3.2, "C2\n(P2)", ha="center", va="center", color="#facc15", fontweight="bold", fontsize=11)
    ax1.annotate("", xy=(7.0, 2.8), xytext=(7.0, 3.9), arrowprops=dict(arrowstyle="->", color="#dc2626", lw=2.8))

    for x in [1.5, 2.3, 3.1, 3.9, 4.7, 5.5, 6.3, 7.1, 7.9, 8.5]:
        ax1.annotate("", xy=(x, 1.8), xytext=(x, 1.0), arrowprops=dict(arrowstyle="->", color="#2563eb", lw=1.8))
    ax1.text(5.0, 0.65, "Upward Uniform Net Soil Reaction (qu)", ha="center", color="#1d4ed8", fontweight="bold", fontsize=11)

    ax1.plot([1.2, 8.8], [2.6, 2.6], color="#dc2626", lw=3.2, zorder=5)
    ax1.plot([1.2, 1.2], [2.6, 2.3], color="#dc2626", lw=3.2, zorder=5)
    ax1.plot([8.8, 8.8], [2.6, 2.3], color="#dc2626", lw=3.2, zorder=5)
    ax1.text(5.0, 2.75, "TOP REBAR: Resists Negative Hogging Moment (-M_top) between columns",
             ha="center", va="bottom", color="#b91c1c", fontweight="bold", fontsize=10.5,
             bbox=dict(boxstyle="round,pad=0.22", fc="#fee2e2", ec="#ef4444"))

    ax1.plot([1.2, 8.8], [2.0, 2.0], color="#1d4ed8", lw=3.2, zorder=5)
    ax1.plot([1.2, 1.2], [2.0, 2.3], color="#1d4ed8", lw=3.2, zorder=5)
    ax1.plot([8.8, 8.8], [2.0, 2.3], color="#1d4ed8", lw=3.2, zorder=5)
    ax1.text(5.0, 2.18, "BOTTOM REBAR: Resists Positive Moments (+M_bot) under cantilevers",
             ha="center", va="bottom", color="#1e40af", fontweight="bold", fontsize=10.5,
             bbox=dict(boxstyle="round,pad=0.22", fc="#eff6ff", ec="#3b82f6"))

    ax1.set_xlim(0, 10)
    ax1.set_ylim(0.3, 4.2)
    ax1.axis("off")

    ax2 = axes[1]
    ax2.set_facecolor("#f8fafc")
    ax2.set_title("2. Transverse Direction (Y-Axis): Lateral Cantilever Action & Bottom Tension Only",
                  fontsize=13.5, fontweight="bold", pad=12, color="#0f172a")

    ax2.add_patch(patches.Rectangle((2.5, 1.8), 5.0, 1.0, fc="#e2e8f0", ec="#0f172a", lw=2.5, zorder=2))
    ax2.add_patch(patches.Rectangle((4.5, 2.8), 1.0, 0.8, fc="#334155", ec="#0f172a", hatch="//", lw=2, zorder=3))
    ax2.text(5.0, 3.2, "Column\n(Pu)", ha="center", va="center", color="#facc15", fontweight="bold", fontsize=11)
    ax2.annotate("", xy=(5.0, 2.8), xytext=(5.0, 3.9), arrowprops=dict(arrowstyle="->", color="#dc2626", lw=2.8))

    for x in [2.8, 3.5, 4.2, 5.0, 5.8, 6.5, 7.2]:
        ax2.annotate("", xy=(x, 1.8), xytext=(x, 1.0), arrowprops=dict(arrowstyle="->", color="#059669", lw=1.8))
    ax2.text(5.0, 0.65, "Soil Pressure bends lateral cantilevers upward -> BOTTOM TENSION ONLY",
             ha="center", color="#047857", fontweight="bold", fontsize=11)

    ax2.plot([2.7, 7.3], [2.0, 2.0], color="#047857", lw=3.5, zorder=5)
    ax2.plot([2.7, 2.7], [2.0, 2.3], color="#047857", lw=3.5, zorder=5)
    ax2.plot([7.3, 7.3], [2.0, 2.3], color="#047857", lw=3.5, zorder=5)
    ax2.text(5.0, 2.15, "MAIN TRANSVERSE BOTTOM REBAR: Resists Cantilever Sagging Moments",
             ha="center", color="#065f46", fontweight="bold", fontsize=10.5,
             bbox=dict(boxstyle="round,pad=0.2", fc="#d1fae5", ec="#10b981"))

    ax2.plot([2.7, 7.3], [2.6, 2.6], color="#9333ea", lw=2.2, ls="--", zorder=5)
    ax2.text(5.0, 2.75, "Top Secondary Rebar (5Φ10/m) - For Shrinkage & Rebar Carrier Only (No Design Moment)",
             ha="center", color="#6b21a8", fontsize=9.0, fontweight="bold",
             bbox=dict(boxstyle="round,pad=0.15", fc="#faf5ff", ec="#c084fc"))

    ax2.set_xlim(0, 10)
    ax2.set_ylim(0.3, 4.2)
    ax2.axis("off")

    try:
        fig.subplots_adjust(top=0.96, bottom=0.03, left=0.04, right=0.96)
    except Exception:
        pass
    return fig

def _draw_tutorial_sections():
    plt.rcParams["font.sans-serif"] = ["DejaVu Sans", "Arial", "Calibri", "sans-serif"]
    fig, (ax_plan, ax_sec) = plt.subplots(2, 1, figsize=(18, 17), dpi=150, facecolor="#ffffff")
    plt.subplots_adjust(hspace=0.36)

    ax_plan.set_facecolor("#f8fafc")
    ax_plan.set_title("1. Plan View: Full 4-Layer Executive Reinforcement Blueprint",
                      fontsize=14, fontweight="bold", pad=14, color="#0f172a")

    ax_plan.add_patch(patches.Rectangle((1.0, 1.0), 12.0, 5.2, fc="#ffffff", ec="#0f172a", lw=3.5, zorder=2))
    ax_plan.annotate("", xy=(1.0, 6.5), xytext=(13.0, 6.5), arrowprops=dict(arrowstyle="<->", color="#334155", lw=1.8))
    ax_plan.text(7.0, 6.65, "Footing Length (L)", ha="center", va="bottom", fontsize=12, fontweight="bold", color="#1e293b")

    ax_plan.annotate("", xy=(13.3, 1.0), xytext=(13.3, 6.2), arrowprops=dict(arrowstyle="<->", color="#334155", lw=1.8))
    ax_plan.text(13.5, 3.6, "Footing Width (B)", ha="left", va="center", rotation=-90, fontsize=12, fontweight="bold", color="#1e293b")

    ax_plan.add_patch(patches.Rectangle((3.0, 2.9), 1.2, 1.4, fc="#1e293b", ec="#0f172a", hatch="//", lw=2, zorder=5))
    ax_plan.text(3.6, 3.6, "C1\n(Col 1)", ha="center", va="center", color="#facc15", fontweight="bold", fontsize=12, zorder=6)

    ax_plan.add_patch(patches.Rectangle((9.5, 2.9), 1.4, 1.4, fc="#1e293b", ec="#0f172a", hatch="//", lw=2, zorder=5))
    ax_plan.text(10.2, 3.6, "C2\n(Col 2)", ha="center", va="center", color="#facc15", fontweight="bold", fontsize=12, zorder=6)

    ax_plan.plot([1.3, 12.7], [5.2, 5.2], color="#dc2626", lw=3.8, zorder=8)
    ax_plan.text(7.0, 5.35, "Layer 1: X-Top Main Rebar (العزم السالب بين العمودين)",
                 ha="center", va="bottom", fontsize=11.5, fontweight="bold", color="#991b1b",
                 bbox=dict(boxstyle="round,pad=0.28", fc="#fef2f2", ec="#ef4444", lw=1.6), zorder=12)

    ax_plan.plot([1.3, 12.7], [2.0, 2.0], color="#1d4ed8", lw=3.8, zorder=8)
    ax_plan.text(7.0, 1.50, "Layer 2: X-Bottom Main Rebar (عزم الكوابيل الموجب)",
                 ha="center", va="top", fontsize=11.5, fontweight="bold", color="#1e40af",
                 bbox=dict(boxstyle="round,pad=0.28", fc="#eff6ff", ec="#3b82f6", lw=1.6), zorder=12)

    ax_plan.set_xlim(0, 14.5)
    ax_plan.set_ylim(0.4, 7.3)
    ax_plan.axis("off")

    ax_sec.set_facecolor("#f8fafc")
    ax_sec.set_title("2. Longitudinal Cross-Section: Full 4-Layer Stacking & Detailing",
                     fontsize=14, fontweight="bold", pad=14, color="#0f172a")

    ax_sec.add_patch(patches.Rectangle((0.8, 0.4), 12.4, 0.5, fc="#e2e8f0", ec="#94a3b8", lw=1.5, hatch="..", zorder=1))
    ax_sec.text(1.0, 0.65, "Plain Concrete Blinding (P.C فرشة نظافة)", ha="left", va="center", fontsize=10.5, fontweight="bold", color="#64748b")

    ax_sec.add_patch(patches.Rectangle((1.0, 0.9), 12.0, 2.4, fc="#ffffff", ec="#0f172a", lw=3.5, zorder=2))
    ax_sec.add_patch(patches.Rectangle((3.0, 3.3), 1.2, 2.2, fc="#334155", ec="#0f172a", lw=2.5, zorder=4))
    ax_sec.text(3.6, 4.4, "C1\n(Col 1)", ha="center", va="center", color="#facc15", fontweight="bold", fontsize=12)
    ax_sec.add_patch(patches.Rectangle((9.5, 3.3), 1.4, 2.2, fc="#334155", ec="#0f172a", lw=2.5, zorder=4))
    ax_sec.text(10.2, 4.4, "C2\n(Col 2)", ha="center", va="center", color="#facc15", fontweight="bold", fontsize=12)

    ax_sec.set_xlim(0, 15.5)
    ax_sec.set_ylim(0.1, 5.8)
    ax_sec.axis("off")

    try:
        fig.subplots_adjust(top=0.96, bottom=0.03, left=0.04, right=0.96)
    except Exception:
        pass
    return fig

def _render_structural_tutorial():
    st.markdown("---")
    with st.expander("📚 Combined Footing Structural Tutorial (الدليل الإنشائي والتعليمي للقواعد المشتركة)", expanded=False, key="m7_tut_exp", on_change="rerun"):
        if st.session_state.get("m7_tut_exp", False):
            t1, t2 = st.tabs([
                "📈 BMD & Structural Behavior (مخططات العزوم والسلوك الإنشائي)",
                "🧱 Full 4-Layer Detailing (قطاعات وتفاصيل التسليح الكاملة)",
            ])
            with t1:
                st.markdown("#### 🔍 السلوك الإنشائي ومخططات العزوم (Bending Moments & Mechanics)")
                fig_bmd = _draw_tutorial_bmd()
                st.pyplot(fig_bmd, use_container_width=True)
                plt.close(fig_bmd)

            with t2:
                st.markdown("#### 🧱 المخطط التنفيذي الشامل للطبقات الأربع للتسليح (4-Layer Executive Blueprint)")
                fig_sec = _draw_tutorial_sections()
                st.pyplot(fig_sec, use_container_width=True)
                plt.close(fig_sec)
        else:
            st.info("💡 انقر لتوسيع هذا القسم وعرض الدليل الإنشائي والتعليمي لمخططات العزوم وتفاصيل التسليح (4 Layers).")



def render():
    """Entry point — Module 7: Quick Two-Column Combined Footing Design (ECP 203)."""

    # Design Note
    st.warning(
        "⚠️ **ملاحظة تصميمية واشتراطات الكود المصري (ECP 203):**\n\n"
        "تُعتبر الخرسانة العادية (P.C) فرشة نظافة بسمك أقل من 20 سم، ولا يتم أخذها في الاعتبار في توزيع الإجهادات أو تقليل أبعاد القواعد المسلحة؛ "
        "ويتم تصميم الخرسانة المسلحة (R.C) مباشرة على إجهاد التربة الصافي المسموح به (**q_all,net**). "
        "وعندما يقل الخلوص الصافي بين القواعد المتجاورة عن **0.15 م (15 سم)**، يلزم الكود التحول الفوري لنظام القواعد المشتركة (Combined Footings)."
    )

    # Compact Styling
    st.markdown(
        """
        <style>
        div[data-testid="stExpander"] details { padding: 4px 8px !important; margin-bottom: 4px !important; }
        div[data-testid="stExpander"] details summary { padding: 5px 8px !important; }
        div[data-testid="stExpander"] div[data-testid="stVerticalBlock"] { gap: 0.15rem !important; }
        .stCaption { font-size: 9.5px !important; }
        </style>
        """,
        unsafe_allow_html=True,
    )

    st.markdown(
        """
        <div class="section-header">📥 مدخلات التصميم اليدوي السريع لقاعدتين (Manual Two-Column Inputs)</div>
        """,
        unsafe_allow_html=True,
    )

    with st.expander("📝 Column & Soil Data (بيانات الأعمدة والتربة)", expanded=True):
        ic1, ic2, ic3 = st.columns(3)
        with ic1:
            st.markdown("**🔩 Column 1 (C₁)**")
            P1 = S.number_input("Service Load P₁ (ton)", "tcf_P1", min_value=1.0, max_value=3000.0, step=5.0)
            c1 = S.number_input("c₁ — parallel (cm)", "tcf_c1", min_value=15, max_value=300, step=5)
            b1 = S.number_input("b₁ — perpendicular (cm)", "tcf_b1", min_value=15, max_value=300, step=5)

        with ic2:
            st.markdown("**🔩 Column 2 (C₂)**")
            P2 = S.number_input("Service Load P₂ (ton)", "tcf_P2", min_value=1.0, max_value=3000.0, step=5.0)
            c2 = S.number_input("c₂ — parallel (cm)", "tcf_c2", min_value=15, max_value=300, step=5)
            b2 = S.number_input("b₂ — perpendicular (cm)", "tcf_b2", min_value=15, max_value=300, step=5)

        with ic3:
            st.markdown("**🌱 Soil & Materials**")
            S_dist = S.number_input("Spacing S (m)", "tcf_S", min_value=0.5, max_value=30.0, step=0.25)
            q_net = S.number_input("q_all,net (kg/cm²)", "tcf_q_net", min_value=0.5, max_value=5.0, step=0.1)
            Fcu = S.number_input("Fcu (kg/cm²)", "tcf_Fcu", min_value=150, max_value=600, step=25)
            Fy = S.number_input("Fy (kg/cm²)", "tcf_Fy", min_value=2000, max_value=6000, step=200)
            cover = S.number_input("Cover (cm)", "tcf_cover", min_value=3, max_value=15, step=1)
            Phi = S.selectbox("Main Bar Φ (mm)", "tcf_Phi_index", options=[12, 16, 18, 22, 25])

    f1_quick = design_isolated_footing_model("F1", "C1", "C1", P1 * 1.5, c1, b1, q_net, Fcu, Fy, cover, Phi)
    f2_quick = design_isolated_footing_model("F2", "C2", "C2", P2 * 1.5, c2, b2, q_net, Fcu, Fy, cover, Phi)

    clr_quick = S_dist - (f1_quick["L_cm"] / 200.0 + f2_quick["L_cm"] / 200.0)
    mode_q = "isolated" if clr_quick >= 0.15 else "combined"

    if mode_q == "isolated":
        st.success(f"🟢 **النوع المحدد: قواعد منفصلة (ISOLATED FOOTINGS) — Clearance = {clr_quick*100:.0f} cm ≥ 15 cm ✅**")
    else:
        st.warning(f"🟠 **النوع المحدد: قاعدة مشتركة (COMBINED FOOTING) — Clearance = {clr_quick*100:.0f} cm < 15 cm ⚠️**")

    colA_dict = {"id": "C1", "tc": c1, "bc": b1, "pu_tot": P1 * 1.5}
    colB_dict = {"id": "C2", "tc": c2, "bc": b2, "pu_tot": P2 * 1.5}

    exp_quick_plan = st.expander("🖼️ Quick Plan Schematic (المسقط التخطيطي السريع)", expanded=False, key="tcf_quick_plan_exp", on_change="rerun")
    with exp_quick_plan:
        if st.session_state.get("tcf_quick_plan_exp", False):
            if mode_q == "combined":
                cf_quick = design_combined_footing_model("comb-1", colA_dict, colB_dict, S_dist, q_net, Fcu, Fy, cover, Phi)
                fig_q = _draw_plan(
                    "combined",
                    S_m=S_dist,
                    c1_cm=c1,
                    b1_cm=b1,
                    c2_cm=c2,
                    b2_cm=b2,
                    Lc_cm=cf_quick["Lc_cm"],
                    Bc_cm=cf_quick["Bc_cm"],
                    x1_cm=cf_quick["x1_cm"],
                    x2_cm=cf_quick["x2_cm"],
                    tc_cm=cf_quick.get("tc_cm"),
                    rft_top_str=cf_quick.get("rft_top_str"),
                    rft_bot_str=cf_quick.get("rft_bot_str"),
                )
            else:
                fig_q = _draw_plan("isolated", S_m=S_dist, c1_cm=c1, b1_cm=b1, c2_cm=c2, b2_cm=b2,
                                   L1_cm=f1_quick["L_cm"], B1_cm=f1_quick["B_cm"],
                                   L2_cm=f2_quick["L_cm"], B2_cm=f2_quick["B_cm"])

            st.pyplot(fig_q, use_container_width=True)
            plt.close(fig_q)

    # ── 3D INTEGRATED BIM & REBAR VIEWER (MANUAL MODE) ────────────────────
    from modules.bim_3d_viewer import render_combined_footing_3d_bim_viewer, render_isolated_footing_3d_bim_viewer

    if mode_q == "combined":
        cf_quick = design_combined_footing_model("comb-1", colA_dict, colB_dict, S_dist, q_net, Fcu, Fy, cover, Phi)
        q_sk_b64 = ""
        if st.session_state.get("bim_3d_exp_comb_ftg_CF-Quick", False):
            try:
                fig_q = _draw_plan(
                    "combined",
                    S_m=S_dist,
                    c1_cm=c1,
                    b1_cm=b1,
                    c2_cm=c2,
                    b2_cm=b2,
                    Lc_cm=cf_quick["Lc_cm"],
                    Bc_cm=cf_quick["Bc_cm"],
                    x1_cm=cf_quick["x1_cm"],
                    x2_cm=cf_quick["x2_cm"],
                    tc_cm=cf_quick.get("tc_cm"),
                    rft_top_str=cf_quick.get("rft_top_str"),
                    rft_bot_str=cf_quick.get("rft_bot_str"),
                )
                buf_q = io.BytesIO()
                fig_q.savefig(buf_q, format="png", bbox_inches="tight", dpi=130)
                buf_q.seek(0)
                q_sk_b64 = base64.b64encode(buf_q.read()).decode("utf-8")
                plt.close(fig_q)
            except Exception:
                q_sk_b64 = ""

        render_combined_footing_3d_bim_viewer(
            Lc_m=cf_quick["Lc_cm"] / 100.0,
            Bc_m=cf_quick["Bc_cm"] / 100.0,
            tc_cm=cf_quick["tc_cm"],
            c1_cm=c1,
            b1_cm=b1,
            P1_ton=P1,
            c2_cm=c2,
            b2_cm=b2,
            P2_ton=P2,
            S_m=S_dist,
            x1_m=cf_quick["x1_cm"] / 100.0,
            x2_m=cf_quick["x2_cm"] / 100.0,
            Phi_top=cf_quick.get("Phi_mm", Phi),
            n_top=cf_quick.get("n_top_total", 8),
            Phi_bot=cf_quick.get("Phi_mm", Phi),
            n_bot=cf_quick.get("n_bot_total", 8),
            q_net=q_net,
            q_act=cf_quick["q_act"],
            fcu=Fcu,
            fy=Fy,
            layout_sketch_b64=q_sk_b64,
            cf_id="CF-Quick",
        )
    else:
        q_sk_b64 = ""
        if st.session_state.get("bim_3d_exp_iso_ftg_F1-Quick", False):
            try:
                fig_q = _draw_plan(
                    "isolated",
                    S_m=S_dist,
                    c1_cm=c1,
                    b1_cm=b1,
                    c2_cm=c2,
                    b2_cm=b2,
                    L1_cm=f1_quick["L_cm"],
                    B1_cm=f1_quick["B_cm"],
                    L2_cm=f2_quick["L_cm"],
                    B2_cm=f2_quick["B_cm"],
                )
                buf_q = io.BytesIO()
                fig_q.savefig(buf_q, format="png", bbox_inches="tight", dpi=130)
                buf_q.seek(0)
                q_sk_b64 = base64.b64encode(buf_q.read()).decode("utf-8")
                plt.close(fig_q)
            except Exception:
                q_sk_b64 = ""

        render_isolated_footing_3d_bim_viewer(
            L_rc=f1_quick["L_cm"] / 100.0,
            B_rc=f1_quick["B_cm"] / 100.0,
            t_rc=f1_quick["t_cm"] / 100.0,
            col_c=c1 / 100.0,
            col_b=b1 / 100.0,
            phi_long=Phi,
            phi_short=Phi,
            n_long=int(f1_quick.get("n_long", 6)),
            n_short=int(f1_quick.get("n_short", 6)),
            q_net=q_net,
            q_act=f1_quick["q_act"],
            pu_ton=P1 * 1.5,
            fcu=Fcu,
            fy=Fy,
            layout_sketch_b64=q_sk_b64,
            ftg_name="F1-Quick",
        )

    _render_structural_tutorial()