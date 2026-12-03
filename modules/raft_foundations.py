"""
Module 8 — Raft Foundations Design & Detailing (تصميم اللبشة المسلحة)
=====================================================================
ECP 203 (Egyptian Code of Practice for Concrete Structures) & ECP 201 (Loads)
Unified Engineering Units: Ton (ton) & Meter (m)
Integrated Data Pipeline from Module 1 (Integrated Structural Design)
and Module 11 (Standalone - Flat Slabs).
"""

from __future__ import annotations

import copy
from typing import Any, Dict, List, Optional

import matplotlib.pyplot as plt
import pandas as pd
import streamlit as st

from modules import settings as S
from modules.table_styler import render_styled_table
from modules.raft_engine import (
    ALLOWED_REBAR_DIAS,
    DEFAULT_PLINTH_LOAD_TM2,
    auto_balance_raft_offsets,
    compute_column_bounding_polygon,
    design_raft_full,
    estimate_safe_raft_thickness,
    fcu_to_mpa,
    offset_polygon_per_edge,
    polygon_properties,
    reconstruct_payload_from_project_data,
)
from modules.raft_drawings import (
    export_raft_dxf,
    export_raft_excel,
    plot_raft_concrete_plan,
    plot_raft_input_preview,
    plot_raft_moment_contours,
    plot_raft_moment_section,
    plot_raft_rebar_and_section,
    plot_raft_soil_settlement_contours,
)


# ═══════════════════════════════════════════════════════════════════════════════
# HELPER: ZOOMABLE FIGURE RENDERER & STATE PERSISTENCE
# ═══════════════════════════════════════════════════════════════════════════════

def _render_fig(fig: plt.Figure, viewer_h: int = 720, dpi: int = 175) -> None:
    """Render Matplotlib figure with interactive mouse-wheel zoom & pan (matches Module 1/11)."""
    try:
        from modules.flat_slab import _render_fs_zoomable_figure
        _render_fs_zoomable_figure(fig, viewer_h=viewer_h, dpi=dpi, close_fig=True)
    except Exception:
        st.pyplot(fig, use_container_width=True)
        plt.close(fig)


def _get_default_m8_state() -> Dict[str, Any]:
    return {
        "imported_project": "",
        "imported_source": "موديول 1",
        "payload": None,
        # Part 1 overrides (editable imported slab parameters)
        "slab_ts_m": 0.20,
        "n_floors": 5,
        "slab_sdl": 0.15,
        "slab_ll": 0.25,
        "slab_wall": 0.50,
        "slab_fcu": 250.0,
        "slab_fy": 4000.0,
        "prev_safety_factor": 1.0,
        "load_amp_factor": 1.00,
        # Part 2 Raft & Soil inputs
        "q_all_tm2": 15.0,
        "q_all_is_net": True,
        "Ks_tm3": 1500.0,
        "Df_m": 2.00,
        "has_gwt": False,
        "gwt_m": 3.00,
        "gamma_soil_tm3": 1.80,
        "q_plinth_tm2": DEFAULT_PLINTH_LOAD_TM2,
        "t_raft_m": 0.80,
        "t_pc_m": 0.10,
        "strength_unit": "kg/cm²",
        "fcu_val": 300.0,
        "fy_val": 4000.0,
        "cover_cm": 7.0,
        "bot_mesh_dia": 16,
        "bot_mesh_n": 6,
        "top_mesh_dia": 16,
        "top_mesh_n": 6,
        "extra_bot_dia": 16,
        "extra_top_dia": 16,
        "uniform_offset_m": 0.60,
        "edge_offsets": [],
    }


def _load_m8_state() -> Dict[str, Any]:
    """Load Module 8 state isolated per active project."""
    active_proj = S.get_active_project_name() or ""
    last_proj = st.session_state.get("_m8_bound_project")

    if "module_8_raft" not in st.session_state or last_proj != active_proj:
        saved = S.cfg_val("module_8_raft", None)
        base = _get_default_m8_state()
        if isinstance(saved, dict):
            base.update(saved)
        st.session_state["module_8_raft"] = base
        st.session_state["_m8_bound_project"] = active_proj
        # Clear cached heavy FEM result when switching projects
        st.session_state.pop("_m8_design_result", None)

    return st.session_state["module_8_raft"]


def _persist_m8_state(state: Dict[str, Any]) -> None:
    """Persist lightweight Module 8 state into cfg & profiles.json."""
    st.session_state["module_8_raft"] = state
    S.cfg_set("module_8_raft", state)


def _apply_payload_to_state(state: Dict[str, Any], payload: Dict[str, Any], project_name: str, source_module: str) -> None:
    """Populate Part 1 editable boxes & initialize edge offsets from imported Structural_Payload."""
    sp = payload.get("slab_params", {})
    state["imported_project"] = project_name
    state["imported_source"] = source_module
    state["payload"] = copy.deepcopy(payload)

    state["slab_ts_m"] = float(sp.get("ts_m", 0.20) or 0.20)
    state["n_floors"] = int(max(1, int(sp.get("n_floors", 1) or 1)))
    state["slab_sdl"] = float(sp.get("sdl_tm2", 0.15) or 0.15)
    state["slab_ll"] = float(sp.get("ll_tm2", 0.25) or 0.25)
    state["slab_wall"] = float(sp.get("wall_load_tm2", 0.50) or 0.50)
    state["slab_fcu"] = float(sp.get("fcu_kgcm2", 250.0) or 250.0)
    state["slab_fy"] = float(sp.get("fy_kgcm2", 4000.0) or 4000.0)

    # Rule: if no safety factor recorded in source module -> automatically 1.0
    raw_psf = sp.get("previous_safety_factor")
    state["prev_safety_factor"] = float(raw_psf) if (raw_psf is not None and float(raw_psf) > 0) else 1.0
    state["load_amp_factor"] = 1.00

    # Initialize numbered exterior edge offsets
    base_geom = compute_column_bounding_polygon(payload.get("columns", []), payload.get("grid_lines", {}))
    n_edges = len(base_geom["edges"])
    state["edge_offsets"] = [float(state.get("uniform_offset_m", 0.60))] * n_edges

    # Clear old analysis result until user explicitly clicks Calculate
    st.session_state.pop("_m8_design_result", None)
    _persist_m8_state(state)


def _resolve_payload_for_import(project_name: str, source_module: str) -> Optional[Dict[str, Any]]:
    """
    Fetch Structural_Payload from st.session_state (if matching active project)
    or from profiles.json (with clean backward-compatible reconstruction).
    """
    active_proj = S.get_active_project_name()
    src_key = "Structural_Payload_mod11" if "11" in source_module else "Structural_Payload_mod1"

    # 1. If importing from current active project, check live session_state first
    if project_name == active_proj:
        live = st.session_state.get(src_key)
        if isinstance(live, dict) and live.get("columns") and live.get("project_name") in (project_name, "", None):
            return copy.deepcopy(live)
        live_gen = st.session_state.get("Structural_Payload")
        if isinstance(live_gen, dict) and live_gen.get("columns") and live_gen.get("source_module") == source_module:
            if live_gen.get("project_name") in (project_name, "", None):
                return copy.deepcopy(live_gen)

    # 2. Load directly from profiles.json for selected project
    all_profs = S.get_all_profiles() or {}
    pinfo = all_profs.get(project_name, {})
    pdata = pinfo.get("data", {}) if isinstance(pinfo, dict) else {}
    return reconstruct_payload_from_project_data(project_name, pdata, source_module=source_module)


# ═══════════════════════════════════════════════════════════════════════════════
# KPI CARD HELPER
# ═══════════════════════════════════════════════════════════════════════════════

def _kpi_card_html(title: str, value: str, sub: str, accent: str = "#38bdf8", status_bg: str = "#0f172a") -> str:
    return f"""
    <div dir="rtl" style="background: linear-gradient(145deg, {status_bg} 0%, #1e293b 100%);
                border: 1.5px solid {accent}; border-top: 4px solid {accent};
                border-radius: 12px; padding: 12px 14px; text-align: center;
                box-shadow: 0 4px 16px rgba(0,0,0,0.28); height: 100%;">
        <div style="color: #94a3b8; font-size: 12px; font-weight: 700; margin-bottom: 4px;">{title}</div>
        <div dir="ltr" style="color: #f8fafc; font-size: 19px; font-weight: 900; letter-spacing: 0.3px;">{value}</div>
        <div style="color: {accent}; font-size: 11.5px; font-weight: 700; margin-top: 4px;">{sub}</div>
    </div>
    """


# ═══════════════════════════════════════════════════════════════════════════════
# MAIN MODULE 8 STREAMLIT RENDERER
# ═══════════════════════════════════════════════════════════════════════════════

def render_raft_foundations_module():
    """
    Main Streamlit UI renderer for Module 8: Raft Foundation Design (ECP 203 & ECP 201).
    """
    state = _load_m8_state()

    # ── MODULE HERO BANNER ────────────────────────────────────────────────────
    st.markdown(
        """
        <div dir="rtl" style="direction: rtl; text-align: right;
                    background: linear-gradient(135deg, #0b1120 0%, #0c4a6e 55%, #0f172a 100%);
                    border: 2px solid #38bdf8; border-radius: 14px; padding: 18px 24px;
                    margin-bottom: 18px; box-shadow: 0 8px 28px rgba(56, 189, 248, 0.22);">
            <div style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:10px;">
                <div>
                    <div style="font-size: 22px; font-weight: 900; color: #f0f9ff;">
                        🏗️ موديول 8: تصميم اللبشة المسلحة (Raft Foundation Design — FEM Winkler)
                    </div>
                    <div style="font-size: 13.5px; color: #bae6fd; margin-top: 4px; font-weight: 600;">
                        مطابق تماماً للكود المصري <bdi dir="ltr">ECP 203</bdi> وكود الأحمال <bdi dir="ltr">ECP 201</bdi>
                        &nbsp;|&nbsp; الوحدات الموحدة: <b>الطن (<bdi dir="ltr">ton</bdi>) والمتر (<bdi dir="ltr">m</bdi>)</b>
                        &nbsp;|&nbsp; تكامل مباشر مع <b>موديول 1</b> و <b>موديول 11</b>
                    </div>
                </div>
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    # ═════════════════════════════════════════════════════════════════════════
    # أولاً: شريط الربط واستيراد البيانات (Data Pipeline Integration Bar)
    # ═════════════════════════════════════════════════════════════════════════
    all_profs = S.get_all_profiles() or {}
    project_names = list(all_profs.keys())
    active_proj = S.get_active_project_name() or (project_names[0] if project_names else "")

    default_proj = state.get("imported_project") if state.get("imported_project") in project_names else active_proj
    proj_idx = project_names.index(default_proj) if default_proj in project_names else 0
    src_options = ["موديول 1", "موديول 11"]
    src_idx = src_options.index(state.get("imported_source", "موديول 1")) if state.get("imported_source") in src_options else 0

    st.markdown(
        """
        <div dir="rtl" style="background: rgba(15, 23, 42, 0.85); border: 1.5px solid #334155;
                    border-right: 5px solid #38bdf8; border-radius: 10px; padding: 10px 16px; margin-bottom: 10px;">
            <span style="color: #38bdf8; font-weight: 800; font-size: 15px;">
                🔗 أولاً: ربط واستيراد حزمة البيانات الإنشائية الموحدة (<bdi dir="ltr">Structural_Payload</bdi>)
            </span>
        </div>
        """,
        unsafe_allow_html=True,
    )

    imp_c1, imp_c2, imp_c3 = st.columns([2.2, 1.4, 1.4])
    with imp_c1:
        sel_project = st.selectbox(
            "📁 المشروع النشط / المصدر (Active Project)",
            options=project_names if project_names else [active_proj or "Default Project"],
            index=proj_idx,
            key="m8_sel_project",
        )
    with imp_c2:
        sel_source = st.selectbox(
            "📦 مصدر بيانات التصميم (Source Module)",
            options=src_options,
            index=src_idx,
            key="m8_sel_source",
            help="اختر موديول 1 (التصميم الإنشائي المتكامل) أو موديول 11 (البلاطة اللاكمرية المستقلة).",
        )
    with imp_c3:
        st.markdown("<div style='height: 26px;'></div>", unsafe_allow_html=True)
        btn_import = st.button(
            "📥 استيراد بيانات التصميم",
            type="primary",
            use_container_width=True,
            key="m8_btn_import_payload",
        )

    if btn_import:
        imported_pl = _resolve_payload_for_import(sel_project, sel_source)
        if imported_pl and imported_pl.get("columns"):
            _apply_payload_to_state(state, imported_pl, sel_project, sel_source)
            st.success(
                f"✅ تم استيراد بيانات التصميم بنجاح من **{sel_source}** لمشروع **{sel_project}** "
                f"({len(imported_pl['columns'])} عمود بقطاعاتها المعممة وردود أفعالها الفعلية قبل التعميم)."
            )
        else:
            st.error(
                f"⚠️ لم يتم العثور على بيانات تصميم محفوظة في **{sel_source}** لمشروع **{sel_project}**. "
                "يرجى فتح موديول 1 أو موديول 11 وتشغيل التصميم أولاً ليتم تصدير حزمة `Structural_Payload`."
            )

    payload = state.get("payload")
    if not isinstance(payload, dict) or not payload.get("columns"):
        st.info(
            "ℹ️ اختر المشروع ومصدر البيانات (**موديول 1** أو **موديول 11**) أعلاه ثم اضغط على زر "
            "**«📥 استيراد بيانات التصميم»** لبدء تصميم اللبشة المسلحة."
        )
        return

    # ═════════════════════════════════════════════════════════════════════════
    # ثانياً — الجزء الأول: بانيل "مدخلات من ناتج تصميم موديولات 1, موديول 11"
    # ═════════════════════════════════════════════════════════════════════════
    with st.container(border=True):
        st.markdown(
            f"""
            <div dir="rtl" style="direction: rtl; text-align: right;
                        background: linear-gradient(90deg, #1e3a8a 0%, #0f172a 100%);
                        border: 1.5px solid #60a5fa; border-right: 6px solid #60a5fa;
                        border-radius: 10px; padding: 12px 18px; margin-bottom: 14px;">
                <div style="font-size: 16.5px; font-weight: 900; color: #f0f9ff;">
                    📋 مدخلات من ناتج تصميم موديولات 1, موديول 11
                </div>
                <div style="font-size: 12.5px; color: #bfdbfe; margin-top: 3px;">
                    المصدر المستورد: <b>{state.get('imported_source', 'موديول 1')}</b> &nbsp;|&nbsp;
                    المشروع: <b>{state.get('imported_project', active_proj)}</b> &nbsp;|&nbsp;
                    عدد الأعمدة: <b>{len(payload['columns'])} عمود</b>
                    (معبأة تلقائياً وقابلة للتعديل)
                </div>
            </div>
            """,
            unsafe_allow_html=True,
        )

        # Editable Imported Slab Parameters
        p1_r1 = st.columns(4)
        with p1_r1[0]:
            slab_ts_m = st.number_input(
                "تخانة البلاطة ts (متر)",
                min_value=0.10, max_value=0.60, step=0.01, format="%.2f",
                value=float(state.get("slab_ts_m", 0.20)),
                key="m8_in_slab_ts_m",
                help=f"تكافئ {float(state.get('slab_ts_m', 0.20))*100:.0f} سم",
            )
        with p1_r1[1]:
            n_floors = st.number_input(
                "عدد الأدوار (Number of Floors)",
                min_value=1, max_value=60, step=1,
                value=int(state.get("n_floors", 1)),
                key="m8_in_n_floors",
            )
        with p1_r1[2]:
            slab_fcu = st.number_input(
                "إجهاد الخرسانة للبلاطة fcu (kg/cm²)",
                min_value=150.0, max_value=600.0, step=25.0, format="%.0f",
                value=float(state.get("slab_fcu", 250.0)),
                key="m8_in_slab_fcu",
                help=f"يكافئ {float(state.get('slab_fcu', 250.0))/10.0:.1f} MPa",
            )
        with p1_r1[3]:
            slab_fy = st.number_input(
                "إجهاد الحديد للبلاطة fy (kg/cm²)",
                min_value=2400.0, max_value=5500.0, step=100.0, format="%.0f",
                value=float(state.get("slab_fy", 4000.0)),
                key="m8_in_slab_fy",
                help=f"يكافئ {float(state.get('slab_fy', 4000.0))/10.0:.0f} MPa",
            )

        p1_r2 = st.columns(3)
        with p1_r2[0]:
            slab_sdl = st.number_input(
                "الحمل الميت الإضافي / التشطيبات SDL (t/m²)",
                min_value=0.0, max_value=2.0, step=0.05, format="%.2f",
                value=float(state.get("slab_sdl", 0.15)),
                key="m8_in_slab_sdl",
            )
        with p1_r2[1]:
            slab_ll = st.number_input(
                "الحمل الحي Live Load (t/m²)",
                min_value=0.0, max_value=3.0, step=0.05, format="%.2f",
                value=float(state.get("slab_ll", 0.25)),
                key="m8_in_slab_ll",
            )
        with p1_r2[2]:
            slab_wall = st.number_input(
                "حمل الحوائط Wall Load (t/m²)",
                min_value=0.0, max_value=2.0, step=0.05, format="%.2f",
                value=float(state.get("slab_wall", 0.50)),
                key="m8_in_slab_wall",
            )

        # Safety Factor Display & Additional Load Amplification Factor
        prev_sf = float(state.get("prev_safety_factor", 1.0) or 1.0)
        sf_c1, sf_c2 = st.columns(2)
        with sf_c1:
            st.text_input(
                "معامل الأمان المستخدم سابقاً في التصميم",
                value=f"{prev_sf:.2f}",
                disabled=True,
                key="m8_disp_prev_sf",
                help="قيمة معامل الأمان المسجلة في الموديول المصدر (تُكتب تلقائياً 1.0 في حال عدم وجود معامل مسجل).",
            )
        with sf_c2:
            load_amp_factor = st.number_input(
                "معامل أمان إضافي للأحمال (Load Amplification Factor)",
                min_value=0.50, max_value=2.00, step=0.05, format="%.2f",
                value=float(state.get("load_amp_factor", 1.00)),
                key="m8_in_load_amp",
                help="يُضرب في ردود أفعال كافة الأعمدة بشكل موحد دون الإخلال باتزان المبنى أو مركز ثقله C.G (الافتراضي 1.00).",
            )

        if prev_sf > 1.001:
            if load_amp_factor > 1.001:
                eff_tot_sf = prev_sf * load_amp_factor
                st.warning(
                    f"⚠️ **تنبيه مضاعفة التضخيم:** ردود الأفعال المستوردة من {state.get('imported_source')} "
                    f"مضروبة بالفعل في معامل أمان سابق = **{prev_sf:.2f}**، وبإضافة معامل تضخيم إضافي = **{load_amp_factor:.2f}** "
                    f"يصبح إجمالي التضخيم الكلي على الأحمال = **{eff_tot_sf:.2f}**! تأكد من عدم تضخيم الأحمال مرتين دون قصد."
                )
            else:
                st.info(
                    f"ℹ️ **ملاحظة هندسية:** معامل الأمان المستخدم سابقاً في التصميم هو **{prev_sf:.2f}** "
                    f"(مُضمَّن بالفعل في ردود أفعال الأعمدة المستوردة). يُنصح بترك معامل الأمان الإضافي عند **1.00** لتجنب مضاعفة التضخيم."
                )

        # Save live Part 1 overrides
        state["slab_ts_m"] = slab_ts_m
        state["n_floors"] = int(n_floors)
        state["slab_sdl"] = slab_sdl
        state["slab_ll"] = slab_ll
        state["slab_wall"] = slab_wall
        state["slab_fcu"] = slab_fcu
        state["slab_fy"] = slab_fy
        state["load_amp_factor"] = load_amp_factor

        # Strict Engineering Rule: Actual 1-Floor Reactions BEFORE Generalization × n_floors × Load Amp
        columns = payload["columns"]
        col_pw_tot = [float(c["reaction_working_1f"]) * int(n_floors) * float(load_amp_factor) for c in columns]
        col_pu_tot = [float(c["reaction_ultimate_1f"]) * int(n_floors) * float(load_amp_factor) for c in columns]

        st.markdown(
            """
            <div dir="rtl" style="margin-top: 10px; margin-bottom: 6px; font-weight: 800; color: #e0f2fe; font-size: 14px;">
                🏛️ جدول ردود الأفعال الفعلية (قبل التعميم) وقطاعات الأعمدة المعممة (بعد النمذجة):
            </div>
            """,
            unsafe_allow_html=True,
        )
        col_tbl_rows = []
        for c, pw_t, pu_t in zip(columns, col_pw_tot, col_pu_tot):
            col_tbl_rows.append({
                "العمود (Col)": f"{c['id']} ({c.get('model_mark', 'C1')})",
                "الإحداثيات (X, Y) [m]": f"({c['center_x']:.2f}, {c['center_y']:.2f})",
                "القطاع المعمم b×t [m]": f"{c['b_m']:.2f} × {c['t_m']:.2f} ({int(round(c['b_cm']))}×{int(round(c['t_cm']))} cm)",
                "رد الفعل التشغيلي للدور Pw (1F) [ton]": f"{c['reaction_working_1f']:.2f}",
                "رد الفعل الأقصى للدور Pu (1F) [ton]": f"{c['reaction_ultimate_1f']:.2f}",
                f"إجمالي التشغيلي Total Pw ({n_floors}F) [ton]": f"{pw_t:.2f}",
                f"إجمالي الأقصى Total Pu ({n_floors}F) [ton]": f"{pu_t:.2f}",
            })
        col_tbl_rows.append({
            "العمود (Col)": f"الإجمالي ({len(columns)} عمود)",
            "الإحداثيات (X, Y) [m]": "—",
            "القطاع المعمم b×t [m]": "—",
            "رد الفعل التشغيلي للدور Pw (1F) [ton]": f"{sum(c['reaction_working_1f'] for c in columns):.2f}",
            "رد الفعل الأقصى للدور Pu (1F) [ton]": f"{sum(c['reaction_ultimate_1f'] for c in columns):.2f}",
            f"إجمالي التشغيلي Total Pw ({n_floors}F) [ton]": f"{sum(col_pw_tot):.2f}",
            f"إجمالي الأقصى Total Pu ({n_floors}F) [ton]": f"{sum(col_pu_tot):.2f}",
        })
        render_styled_table(pd.DataFrame(col_tbl_rows))
        st.caption(
            "⚖️ قاعدة هندسية: تُستخدم **ردود الأفعال الفعلية لكل عمود قبل التعميم** في حسابات الاتزان واللامركزية والعناصر المحددة (FEM) "
            "للحفاظ التام على مركز ثقل المبنى (C.G)، بينما تُستخدم **قطاعات الأعمدة المعممة بعد النمذجة (b × t)** في الرسم ومحيط الاختراق."
        )

    # ═════════════════════════════════════════════════════════════════════════
    # الفاصل البصري العريض بلون زاهٍ فاتح (#38BDF8 بسمك 5px)
    # ═════════════════════════════════════════════════════════════════════════
    st.markdown(
        """
        <div style="width: 100%; height: 5px; background: linear-gradient(90deg, #0284c7 0%, #38BDF8 50%, #0284c7 100%);
                    border-radius: 4px; margin: 22px 0 22px 0; box-shadow: 0 0 14px rgba(56, 189, 248, 0.70);"></div>
        """,
        unsafe_allow_html=True,
    )

    # ═════════════════════════════════════════════════════════════════════════
    # ثانياً — الجزء الثاني: مدخلات تصميم اللبشة المسلحة والتربة (داخل st.form)
    # ═════════════════════════════════════════════════════════════════════════
    base_geom = compute_column_bounding_polygon(columns, payload.get("grid_lines", {}))
    base_edges = base_geom["edges"]
    n_edges = len(base_edges)

    cur_offsets = list(state.get("edge_offsets") or [])
    if len(cur_offsets) != n_edges:
        cur_offsets = [float(state.get("uniform_offset_m", 0.60))] * n_edges
        state["edge_offsets"] = cur_offsets

    st.markdown(
        """
        <div dir="rtl" style="direction: rtl; text-align: right;
                    background: linear-gradient(90deg, #0c4a6e 0%, #0f172a 100%);
                    border: 1.5px solid #38bdf8; border-right: 6px solid #38bdf8;
                    border-radius: 10px; padding: 12px 18px; margin-bottom: 12px;">
            <div style="font-size: 16.5px; font-weight: 900; color: #f0f9ff;">
                ⚙️ ثانياً: مدخلات تصميم اللبشة المسلحة وخصائص التربة والرفرفة (Raft & Soil Inputs)
            </div>
            <div style="font-size: 12.5px; color: #bae6fd; margin-top: 2px;">
                جميع المدخلات داخل <bdi dir="ltr">st.form</bdi> لمنع إعادة التشغيل التلقائي مع كل تعديل — اضغط على الزر في النهاية لتشغيل التصميم.
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    # Live Preliminary Plan Preview above/paired with the form showing numbered Edge 1..N
    live_rc_poly = offset_polygon_per_edge(base_geom["vertices"], cur_offsets)
    with st.expander("🗺️ المسقط الأفقي المبدئي لترقيم أضلاع اللبشة الخارجية (Edge 1, Edge 2...) وردود الأفعال", expanded=True):
        fig_prev = plot_raft_input_preview(payload, base_geom, cur_offsets, col_pw_tot, live_rc_poly)
        _render_fig(fig_prev, viewer_h=600, dpi=165)

    with st.form("m8_raft_design_form", clear_on_submit=False):
        # ── 1) Soil & Geotechnical Data (ton & m) ────────────────────────────
        st.markdown("##### 🌍 1. بيانات التربة والأساسات (بوحدات الطن والمتر — ECP 201 / ECP 203)")
        s_r1 = st.columns(4)
        with s_r1[0]:
            q_all_tm2 = st.number_input(
                "قدرة تحمل التربة المسموح بها q_all (t/m²)",
                min_value=3.0, max_value=120.0, step=0.5, format="%.2f",
                value=float(state.get("q_all_tm2", 15.0)),
            )
        with s_r1[1]:
            q_all_type = st.selectbox(
                "نوع قدرة التحمل (q_all Type)",
                options=["صافية (Net Allowable)", "كلية (Gross Allowable)"],
                index=0 if state.get("q_all_is_net", True) else 1,
            )
        with s_r1[2]:
            Ks_tm3 = st.number_input(
                "معامل رد فعل التربة Ks (t/m³)",
                min_value=200.0, max_value=25000.0, step=100.0, format="%.0f",
                value=float(state.get("Ks_tm3", 1500.0)),
                help="طبقاً للمعادلة التقريبية (Bowles): Ks ≈ 100 × q_all (t/m²) بوحدة t/m³.",
            )
        with s_r1[3]:
            gamma_soil = st.number_input(
                "كثافة التربة γ_soil (t/m³)",
                min_value=1.20, max_value=2.40, step=0.05, format="%.2f",
                value=float(state.get("gamma_soil_tm3", 1.80)),
            )

        s_r2 = st.columns(4)
        with s_r2[0]:
            Df_m = st.number_input(
                "عمق التأسيس / الحفر من الأرض الطبيعية Df (متر)",
                min_value=0.50, max_value=15.00, step=0.10, format="%.2f",
                value=float(state.get("Df_m", 2.00)),
                help="يُستخدم تلقائياً لحساب وزن الردم الترابي (Df - t_raft) × γ_soil وضغط المياه الجوفية ومكعبات الحفر.",
            )
        with s_r2[1]:
            gwt_mode = st.selectbox(
                "حالة المياه الجوفية (G.W.T)",
                options=["لا يوجد (No G.W.T)", "يوجد منسوب مياه جوفية (Specify Depth)"],
                index=1 if state.get("has_gwt", False) else 0,
            )
        with s_r2[2]:
            gwt_m = st.number_input(
                "عمق منسوب المياه الجوفية G.W.T (متر)",
                min_value=0.0, max_value=20.0, step=0.25, format="%.2f",
                value=float(state.get("gwt_m", 3.00)),
                help="يُقاس من منسوب الأرض الطبيعية لأسفل (يُفعَّل فقط عند اختيار وجود مياه جوفية).",
            )
        with s_r2[3]:
            q_plinth_tm2 = st.number_input(
                "أحمال قصة الردم (حوائط طوب أسمنتي + دكة خرسانة مسلحة 15 سم + تشطيبات) [t/m²]",
                min_value=0.00, max_value=3.00, step=0.05, format="%.2f",
                value=float(state.get("q_plinth_tm2", DEFAULT_PLINTH_LOAD_TM2)),
                help=(
                    "القيمة الافتراضية التقديرية طبقاً للكود المصري = 0.85 t/m² "
                    "(تشمل: 0.375 t/m² دكة خرسانة مسلحة سمك 15 سم + 0.15 t/m² تشطيبات + ~0.325 t/m² حوائط طوب أسمنتي مكافئة). "
                    "ويقوم البرنامج تلقائياً بإضافة وزن الردم الترابي من المعادلة: (Df - t_raft) × γ_soil."
                ),
            )

        st.markdown("<hr style='border-color:#1e293b; margin: 12px 0;'/>", unsafe_allow_html=True)

        # ── 2) Raft Properties & Rebar (ECP 203 — Strictly NO Ø14!) ─────────
        st.markdown("##### 🧱 2. خصائص اللبشة المسلحة والتسليح (طبقاً للكود المصري ECP 203 والسوق المصري — بدون Ø14)")
        r_r1 = st.columns([1.2, 1.3, 1.0, 1.0, 1.0])
        with r_r1[0]:
            t_raft_m = st.number_input(
                "تخانة اللبشة المبدئية t_raft (متر)",
                min_value=0.35, max_value=3.00, step=0.05, format="%.2f",
                value=float(state.get("t_raft_m", 0.80)),
            )
        with r_r1[1]:
            st.markdown("<div style='height: 26px;'></div>", unsafe_allow_html=True)
            btn_est_t = st.form_submit_button(
                "🛡️ تقدير مبدئي للتخانة الآمنة للاختراق",
                use_container_width=True,
            )
        with r_r1[2]:
            t_pc_m = st.number_input(
                "سمك الخرسانة العادية t_pc (متر)",
                min_value=0.05, max_value=0.40, step=0.05, format="%.2f",
                value=float(state.get("t_pc_m", 0.10)),
            )
        with r_r1[3]:
            cover_cm = st.number_input(
                "الغطاء الخرساني الصافي (cm)",
                min_value=5.0, max_value=10.0, step=0.5, format="%.1f",
                value=float(state.get("cover_cm", 7.0)),
                help="طبقاً للكود المصري ECP 203 للأساسات الملامسة للتربة: 5.0 إلى 7.5 cm.",
            )
        with r_r1[4]:
            strength_unit = st.selectbox(
                "وحدة إجهاد الخرسانة والحديد",
                options=["kg/cm²", "MPa"],
                index=0 if state.get("strength_unit", "kg/cm²") == "kg/cm²" else 1,
            )

        r_r2 = st.columns(4)
        cur_fcu = float(state.get("fcu_val", 300.0))
        cur_fy = float(state.get("fy_val", 4000.0))
        if strength_unit == "MPa" and cur_fcu > 100.0:
            cur_fcu = cur_fcu / 10.0
            cur_fy = cur_fy / 10.0
        elif strength_unit == "kg/cm²" and cur_fcu <= 100.0:
            cur_fcu = cur_fcu * 10.0
            cur_fy = cur_fy * 10.0

        with r_r2[0]:
            fcu_val = st.number_input(
                f"مقاومة الخرسانة للبشة fcu ({strength_unit})",
                min_value=15.0 if strength_unit == "MPa" else 150.0,
                max_value=60.0 if strength_unit == "MPa" else 600.0,
                step=5.0 if strength_unit == "MPa" else 25.0,
                value=cur_fcu,
            )
        with r_r2[1]:
            fy_val = st.number_input(
                f"إجهاد الخضوع للحديد fy ({strength_unit})",
                min_value=240.0 if strength_unit == "MPa" else 2400.0,
                max_value=550.0 if strength_unit == "MPa" else 5500.0,
                step=20.0 if strength_unit == "MPa" else 100.0,
                value=cur_fy,
            )
        with r_r2[2]:
            bot_mesh_dia = st.selectbox(
                "قطر الشبكة السفلية (mm) — بدون Ø14",
                options=ALLOWED_REBAR_DIAS,
                index=ALLOWED_REBAR_DIAS.index(int(state.get("bot_mesh_dia", 16))) if int(state.get("bot_mesh_dia", 16)) in ALLOWED_REBAR_DIAS else 1,
            )
        with r_r2[3]:
            bot_mesh_n = st.number_input(
                "عدد أسياخ الشبكة السفلية (/م')",
                min_value=5, max_value=12, step=1,
                value=int(state.get("bot_mesh_n", 6)),
            )

        r_r3 = st.columns(4)
        with r_r3[0]:
            top_mesh_dia = st.selectbox(
                "قطر الشبكة العلوية (mm) — بدون Ø14",
                options=ALLOWED_REBAR_DIAS,
                index=ALLOWED_REBAR_DIAS.index(int(state.get("top_mesh_dia", 16))) if int(state.get("top_mesh_dia", 16)) in ALLOWED_REBAR_DIAS else 1,
            )
        with r_r3[1]:
            top_mesh_n = st.number_input(
                "عدد أسياخ الشبكة العلوية (/م')",
                min_value=5, max_value=12, step=1,
                value=int(state.get("top_mesh_n", 6)),
            )
        with r_r3[2]:
            extra_bot_dia = st.selectbox(
                "قطر الإضافي السفلي (mm) — تحت الأعمدة",
                options=ALLOWED_REBAR_DIAS,
                index=ALLOWED_REBAR_DIAS.index(int(state.get("extra_bot_dia", 16))) if int(state.get("extra_bot_dia", 16)) in ALLOWED_REBAR_DIAS else 1,
            )
        with r_r3[3]:
            extra_top_dia = st.selectbox(
                "قطر الإضافي العلوي (mm) — منتصف البحور",
                options=ALLOWED_REBAR_DIAS,
                index=ALLOWED_REBAR_DIAS.index(int(state.get("extra_top_dia", 16))) if int(state.get("extra_top_dia", 16)) in ALLOWED_REBAR_DIAS else 1,
            )

        st.markdown("<hr style='border-color:#1e293b; margin: 12px 0;'/>", unsafe_allow_html=True)

        # ── 3) Per-Edge Offset Table (نظام الأضلاع المرقمة + حد الجار 0.00) ──
        st.markdown(
            f"##### 📐 3. تحديد الرفرفة بنظام الأضلاع المرقمة (Per-Edge Offset — {n_edges} أضلاع خارجية) | أدخل `0.00` في حالة وجود جار"
        )
        edge_df_in = pd.DataFrame([
            {
                "رقم الضلع (Edge)": e["edge_name"],
                "الاتجاه (Orientation)": e["orientation"],
                "طول الضلع بين أوجه الأعمدة (م)": e["length_m"],
                "الرفرفة الصافية (م)": float(cur_offsets[i]),
                "الحالة": "حد جار (Property Line)" if float(cur_offsets[i]) <= 1e-4 else "رفرفة حرة (Cantilever)",
            }
            for i, e in enumerate(base_edges)
        ])

        edited_edges_df = st.data_editor(
            edge_df_in,
            use_container_width=True,
            hide_index=True,
            disabled=["رقم الضلع (Edge)", "الاتجاه (Orientation)", "طول الضلع بين أوجه الأعمدة (م)", "الحالة"],
            column_config={
                "الرفرفة الصافية (م)": st.column_config.NumberColumn(
                    "الرفرفة الصافية (م)",
                    min_value=0.0,
                    max_value=4.0,
                    step=0.05,
                    format="%.2f",
                    help="أدخل 0.00 متر عند وجود جار (سيتم تمثيله تلقائياً بتهشير 45° وحد جار).",
                ),
            },
            key="m8_edge_offsets_editor",
        )

        # Quick helper buttons row for Per-Edge Offsets
        off_c1, off_c2, off_c3 = st.columns([1.1, 1.4, 1.7])
        with off_c1:
            uni_val = st.number_input(
                "قيمة الرفرفة الموحدة (م)",
                min_value=0.0, max_value=3.0, step=0.05, format="%.2f",
                value=float(state.get("uniform_offset_m", 0.60)),
            )
        with off_c2:
            st.markdown("<div style='height: 26px;'></div>", unsafe_allow_html=True)
            btn_apply_uni = st.form_submit_button("📐 تطبيق قيمة موحدة على الكل", use_container_width=True)
        with off_c3:
            st.markdown("<div style='height: 26px;'></div>", unsafe_allow_html=True)
            btn_auto_bal = st.form_submit_button("⚖️ موازنة اللامركزية تلقائياً (Auto-Balance)", use_container_width=True)

        st.markdown("<div style='height: 10px;'></div>", unsafe_allow_html=True)
        # Explicit Primary Submit Button at end of form
        btn_run_design = st.form_submit_button(
            "🚀 حساب وتصميم اللبشة المسلحة",
            type="primary",
            use_container_width=True,
        )

    # ── HANDLE FORM SUBMIT ACTIONS ────────────────────────────────────────────
    if btn_est_t or btn_apply_uni or btn_auto_bal or btn_run_design:
        # Read edited edge offsets from data_editor
        new_offsets = [max(0.0, float(v)) for v in edited_edges_df["الرفرفة الصافية (م)"].tolist()]

        # Persist all captured form inputs into state
        state["q_all_tm2"] = float(q_all_tm2)
        state["q_all_is_net"] = (q_all_type == "صافية (Net Allowable)")
        state["Ks_tm3"] = float(Ks_tm3)
        state["Df_m"] = float(Df_m)
        state["has_gwt"] = (gwt_mode != "لا يوجد (No G.W.T)")
        state["gwt_m"] = float(gwt_m)
        state["gamma_soil_tm3"] = float(gamma_soil)
        state["q_plinth_tm2"] = float(q_plinth_tm2)
        state["t_raft_m"] = float(t_raft_m)
        state["t_pc_m"] = float(t_pc_m)
        state["strength_unit"] = strength_unit
        state["fcu_val"] = float(fcu_val)
        state["fy_val"] = float(fy_val)
        state["cover_cm"] = float(cover_cm)
        state["bot_mesh_dia"] = int(bot_mesh_dia)
        state["bot_mesh_n"] = int(bot_mesh_n)
        state["top_mesh_dia"] = int(top_mesh_dia)
        state["top_mesh_n"] = int(top_mesh_n)
        state["extra_bot_dia"] = int(extra_bot_dia)
        state["extra_top_dia"] = int(extra_top_dia)
        state["uniform_offset_m"] = float(uni_val)
        state["edge_offsets"] = new_offsets

        if btn_apply_uni:
            state["edge_offsets"] = [round(float(uni_val), 2)] * n_edges
            _persist_m8_state(state)
            st.toast(f"✅ تم تطبيق رفرفة موحدة = {uni_val:.2f} م على جميع الأضلاع ({n_edges} أضلاع).")
            st.rerun()

        elif btn_auto_bal:
            bal_offs, bal_info = auto_balance_raft_offsets(
                base_geom["vertices"], new_offsets, columns, col_pw_tot
            )
            state["edge_offsets"] = bal_offs
            _persist_m8_state(state)
            st.toast(
                f"⚖️ تمت موازنة اللامركزية تلقائياً! (ex = {bal_info['ex']:+.3f} م، ey = {bal_info['ey']:+.3f} م) "
                "مع الحفاظ التام على حدود الجار (0.00 م)."
            )
            st.rerun()

        elif btn_est_t:
            trial_poly = offset_polygon_per_edge(base_geom["vertices"], new_offsets)
            fcu_m = fcu_to_mpa(fcu_val, strength_unit)
            avg_d = 0.5 * (int(bot_mesh_dia) + int(top_mesh_dia))
            est_t = estimate_safe_raft_thickness(columns, col_pu_tot, trial_poly, float(cover_cm), avg_d, fcu_m)
            state["t_raft_m"] = est_t
            _persist_m8_state(state)
            st.toast(f"🛡️ التخانة المبدئية الآمنة للاختراق طبقاً للكود المصري ECP 203 هي: {est_t:.2f} م ({est_t*100:.0f} سم).")
            st.rerun()

        elif btn_run_design:
            _persist_m8_state(state)
            with st.spinner("⏳ جاري تشغيل تحليل العناصر المحددة (FEM - Winkler Springs) وتصميم اللبشة المسلحة طبقاً للكود المصري ECP 203..."):
                slab_ov = {
                    "ts_m": slab_ts_m,
                    "n_floors": int(n_floors),
                    "sdl_tm2": slab_sdl,
                    "ll_tm2": slab_ll,
                    "wall_load_tm2": slab_wall,
                    "fcu_kgcm2": slab_fcu,
                    "fy_kgcm2": slab_fy,
                    "prev_safety_factor": prev_sf,
                    "load_amp_factor": load_amp_factor,
                }
                raft_in = {
                    "t_raft_m": state["t_raft_m"],
                    "t_pc_m": state["t_pc_m"],
                    "q_all_tm2": state["q_all_tm2"],
                    "q_all_is_net": state["q_all_is_net"],
                    "Ks_tm3": state["Ks_tm3"],
                    "Df_m": state["Df_m"],
                    "has_gwt": state["has_gwt"],
                    "gwt_m": state["gwt_m"],
                    "gamma_soil_tm3": state["gamma_soil_tm3"],
                    "q_plinth_tm2": state["q_plinth_tm2"],
                    "strength_unit": state["strength_unit"],
                    "fcu_val": state["fcu_val"],
                    "fy_val": state["fy_val"],
                    "cover_cm": state["cover_cm"],
                    "bot_mesh_dia": state["bot_mesh_dia"],
                    "bot_mesh_n": state["bot_mesh_n"],
                    "top_mesh_dia": state["top_mesh_dia"],
                    "top_mesh_n": state["top_mesh_n"],
                    "extra_bot_dia": state["extra_bot_dia"],
                    "extra_top_dia": state["extra_top_dia"],
                }
                design_res = design_raft_full(payload, slab_ov, raft_in, state["edge_offsets"])
                st.session_state["_m8_design_result"] = design_res

    # ═════════════════════════════════════════════════════════════════════════
    # ثالثاً: التحليل الإنشائي والمخرجات (KPIs + 5 Collapsible st.expanders)
    # ═════════════════════════════════════════════════════════════════════════
    design_res = st.session_state.get("_m8_design_result")
    if not design_res:
        st.info("👆 اضغط على زر **«🚀 حساب وتصميم اللبشة المسلحة»** لتشغيل التحليل بالـ FEM وتوليد اللوحات التنفيذية وجداول الحصر.")
        return

    rigid = design_res["rigid"]
    fem = design_res["fem"]
    fem_s = fem["summary"]
    rebar = design_res["rebar"]
    boq = design_res["boq"]
    ow = design_res["one_way_shear"]
    punch_list = design_res["punching"]
    n_unsafe_p = sum(1 for p in punch_list if not p["is_safe"])
    max_p_ratio = max((p["ratio"] for p in punch_list), default=0.0)

    st.markdown(
        """
        <div dir="rtl" style="direction: rtl; text-align: right; margin-top: 16px; margin-bottom: 12px;
                    font-size: 18px; font-weight: 900; color: #38bdf8;">
            📊 ملخص نتائج التحليل والتصميم الإنشائي للبشة المسلحة (KPIs — FEM Winkler & ECP 203)
        </div>
        """,
        unsafe_allow_html=True,
    )

    k1, k2, k3, k4, k5 = st.columns(5)
    q_ok = design_res["fem_bearing_safe"]
    q_lbl_ar = "صافي" if design_res["raft_inputs"]["q_all_is_net"] else "كلي"
    with k1:
        st.markdown(_kpi_card_html(
            f"أقصى إجهاد تربة FEM ({q_lbl_ar})",
            f"{design_res['fem_q_check_tm2']:.2f} t/m²",
            f"{'آمن ✅' if q_ok else 'غير آمن ❌'} (المسموح {design_res['raft_inputs']['q_all_tm2']:.1f})",
            accent="#22c55e" if q_ok else "#ef4444",
        ), unsafe_allow_html=True)
    with k2:
        st.markdown(_kpi_card_html(
            "أقصى هبوط وتفاضلي (Settlement)",
            f"{fem_s['w_max_mm']:.1f} mm",
            f"هبوط تفاضلي ΔS = {fem_s['diff_settlement_mm']:.1f} mm",
            accent="#38bdf8" if fem_s["w_max_mm"] <= 50.0 else "#f59e0b",
        ), unsafe_allow_html=True)
    with k3:
        p_ok = design_res["all_punching_safe"]
        st.markdown(_kpi_card_html(
            "تحقيق الاختراق (Punching Shear)",
            f"{'آمن ✅' if p_ok else f'{n_unsafe_p} غير آمن ❌'}",
            f"أقصى نسبة استغلال = {max_p_ratio*100:.1f}%",
            accent="#22c55e" if p_ok else "#ef4444",
        ), unsafe_allow_html=True)
    with k4:
        st.markdown(_kpi_card_html(
            "اللامركزية (Eccentricity)",
            f"ex={rigid['ex_m']:+.2f}m",
            f"ey={rigid['ey_m']:+.2f}m | مساحة {boq['area_rc_m2']:.1f} m²",
            accent="#a78bfa",
        ), unsafe_allow_html=True)
    with k5:
        st.markdown(_kpi_card_html(
            "كميات الخرسانة المسلحة والحديد",
            f"{boq['vol_rc_m3']:.1f} m³",
            f"حديد {boq['total_steel_ton']:.2f} ton ({boq['steel_ratio_kg_m3']:.0f} kg/m³)",
            accent="#f59e0b",
        ), unsafe_allow_html=True)

    st.markdown("<div style='height: 14px;'></div>", unsafe_allow_html=True)

    # ── EXPANDER 1: لوحة المسقط الأفقي للأبعاد الخرسانية والجار وردود الأفعال ──
    with st.expander(
        "📐 1. لوحة المسقط الأفقي للأبعاد الخرسانية والجار وردود الأفعال (Raft Foundation Concrete & Reactions Plan)",
        expanded=False,
    ):
        fig_conc = plot_raft_concrete_plan(design_res)
        _render_fig(fig_conc, viewer_h=740, dpi=180)
        n_neigh = sum(1 for e in design_res["edges"] if e["is_neighbor"])
        if n_neigh > 0:
            st.info(
                f"🧱 تم تمثيل **{n_neigh}** ضلع كحد جار (`الرفرفة = 0.00 م`) بتهشير مائل بزاوية 45° (`ANSI31`) بعرض `0.35 م` "
                "خارج حد اللبشة المسلحة مع ضبط الخرسانة العادية بمحاذاة حد الجار، وتصديره في ملف DXF على طبقة `NEIGHBOR_HATCH`."
            )

    # ── EXPANDER 2: اللوحة التنفيذية للتسليح والقطاع النموذجي + تصدير DXF ─────
    with st.expander(
        "🔩 2. اللوحة التنفيذية للتسليح والقطاع النموذجي + تصدير AutoCAD DXF (Reinforcement Plan & Typical Cross-Section)",
        expanded=False,
    ):
        # Alert if base mesh is below ECP 203 minimum
        if not rebar["bot_min_ok"] or not rebar["top_min_ok"]:
            st.warning(
                f"⚠️ تنبيه الكود المصري (ECP 203): الحد الأدنى للتسليح في كل وجه = **{rebar['as_min_cm2']:.2f} cm²/m'** "
                f"(ρ_min = {rebar['rho_min']:.3f}%). الشبكة السفلية الحالية = **{rebar['as_bot_prov_cm2']:.2f} cm²/m'** "
                f"والعلوية = **{rebar['as_top_prov_cm2']:.2f} cm²/m'**."
            )

        fig_rebar = plot_raft_rebar_and_section(design_res)
        _render_fig(fig_rebar, viewer_h=820, dpi=180)

        # Summary table of Extra Steel Zones
        all_extra = rebar["extra_bot_x"] + rebar["extra_bot_y"] + rebar["extra_top_x"] + rebar["extra_top_y"]
        if all_extra:
            st.markdown("##### 📋 جدول مناطق الحديد الإضافي السفلي (تحت الأعمدة) والعلوي (منتصف البحور):")
            ex_df = pd.DataFrame([
                {
                    "الكود": z["zone_id"],
                    "الموضع": "إضافي سفلي (تحت الأعمدة)" if z["face"] == "Bottom" else "إضافي علوي (منتصف البحر)",
                    "الاتجاه": z["direction"],
                    "المنطقة / العمود": z["near_col"],
                    "أقصى عزم M (t.m/m')": z["peak_M_tm"],
                    "عزم الشبكة MR (t.m/m')": z["MR_base_tm"],
                    "التسليح الإضافي": z["label"],
                    "إجمالي الأسياخ": z["n_bars_total"],
                }
                for z in all_extra
            ])
            render_styled_table(ex_df)
        else:
            st.success(
                f"✅ الشبكة الأساسية المختارة (**سفلي {rebar['bot_mesh_str']}** بقدرة {rebar['MR_bot_tm']:.1f} t.m/m' "
                f"— **علوي {rebar['top_mesh_str']}** بقدرة {rebar['MR_top_tm']:.1f} t.m/m') تغطي كامل العزوم التصميمية دون الحاجة لحديد إضافي!"
            )

        # Direct AutoCAD DXF Export Button (includes BOTH sheets + NEIGHBOR_HATCH layer!)
        dxf_str = export_raft_dxf(design_res)
        safe_fn = S.get_safe_project_filename_prefix(state.get("imported_project") or "Raft")
        st.download_button(
            label="📐 تصدير اللوحتين بصيغة AutoCAD DXF (الأبعاد الخرسانية والجار NEIGHBOR_HATCH + التسليح والقطاع النموذجي)",
            data=dxf_str.encode("utf-8"),
            file_name=f"{safe_fn}_Module8_Raft_Foundation_ECP203.dxf",
            mime="application/dxf",
            use_container_width=True,
            key="m8_btn_download_dxf",
        )

    # ── EXPANDER 3: خرائط التحليل الإنشائي FEM ───────────────────────────────
    with st.expander(
        "🌡️ 3. خرائط التحليل الإنشائي FEM (العزوم M11 / M22، قطاعات العزوم، إجهادات التربة، والهبوط)",
        expanded=False,
    ):
        st.markdown(
            f"**تفاصيل شبكة العناصر المحددة (Mindlin-Reissner Q4-SRI on Winkler Springs):** "
            f"`{fem['n_active_elements']}` عنصر فعال (`{fem['n_active_nodes']}` عقدة) | "
            f"أقصى عزم سفلي: `M11={fem_s['M11_bot_max']:.2f}`, `M22={fem_s['M22_bot_max']:.2f}` t.m/m' | "
            f"أقصى عزم علوي: `M11={fem_s['M11_top_max']:.2f}`, `M22={fem_s['M22_top_max']:.2f}` t.m/m'"
        )
        fig_mom = plot_raft_moment_contours(design_res)
        _render_fig(fig_mom, viewer_h=540, dpi=170)

        st.markdown("##### ✂️ قطاعات العزوم التفصيلية (Moment Sections):")
        ms_c1, ms_c2 = st.columns([1.2, 2.5])
        with ms_c1:
            sec_dir = st.radio("اتجاه قطاع العزم", ["اتجاه X (M11 عند Y ثابت)", "اتجاه Y (M22 عند X ثابت)"], horizontal=True, key="m8_sec_dir")
        with ms_c2:
            if "X (M11" in sec_dir:
                y_min_n, y_max_n = float(fem["y_nodes"][0]), float(fem["y_nodes"][-1])
                cut_val = st.slider("إحداثي Y لقطاع M11 (متر)", y_min_n, y_max_n, 0.5 * (y_min_n + y_max_n), step=0.25, key="m8_sec_y")
                fig_sec = plot_raft_moment_section(design_res, axis_cut="X", coord_val=cut_val)
            else:
                x_min_n, x_max_n = float(fem["x_nodes"][0]), float(fem["x_nodes"][-1])
                cut_val = st.slider("إحداثي X لقطاع M22 (متر)", x_min_n, x_max_n, 0.5 * (x_min_n + x_max_n), step=0.25, key="m8_sec_x")
                fig_sec = plot_raft_moment_section(design_res, axis_cut="Y", coord_val=cut_val)
        _render_fig(fig_sec, viewer_h=380, dpi=165)

        st.markdown("##### 🌍 خرائط إجهادات التربة (t/m²) والهبوط الكلي والتفاضلي (mm):")
        fig_soil = plot_raft_soil_settlement_contours(design_res)
        _render_fig(fig_soil, viewer_h=540, dpi=170)

    # ── EXPANDER 4: جداول التحقق الإنشائي طبقاً للكود المصري ECP 203 ─────────
    with st.expander(
        "🛡️ 4. جداول التحقق الإنشائي طبقاً للكود المصري ECP 203 (الاختراق، القص أحادي الاتجاه، إجهادات التربة والطريقة التقليدية Rigid Check)",
        expanded=False,
    ):
        st.markdown("##### 1) جدول تحقيق القص الثاقب / الاختراق لجميع الأعمدة (Punching Shear Check — ECP 203):")
        punch_df = pd.DataFrame([
            {
                "العمود": f"{p['id']} ({p['model_mark']})",
                "القطاع المعمم (cm)": p["section_cm"],
                "الموقع": p["location"],
                "Pu الفعلي (ton)": f"{p['Pu_ton']:.2f}",
                "b0 (m)": f"{p['b0_m']:.2f}",
                "d (m)": f"{p['d_m']:.2f}",
                "β": f"{p['beta']:.2f}",
                "Qup الصافي (ton)": f"{p['Qup_ton']:.2f}",
                "qup (MPa)": f"{p['qup_mpa']:.3f}",
                "qcup المسموح (MPa)": f"{p['qcup_mpa']:.3f}",
                "نسبة الاستغلال": f"{p['ratio']*100:.1f}%",
                "الحالة": p["status"],
            }
            for p in punch_list
        ])
        render_styled_table(punch_df)

        st.markdown("##### 2) جدول تحقيق القص أحادي الاتجاه (One-Way Shear Check — ECP 203):")
        ow_df = pd.DataFrame([
            {
                "الاتجاه": "اتجاه X (Qx)",
                "أقصى قوة قص (t/m')": f"{ow['Qx_max_tm']:.2f}",
                "العمق الفعال d (m)": f"{ow['d_m']:.3f}",
                "إجهاد القص الفعلي qu (t/m²)": f"{ow['qu_x_tm2']:.2f}",
                "إجهاد القص الفعلي qu (MPa)": f"{ow['qu_x_mpa']:.3f}",
                "المقاومة المسموحة qcu (MPa)": f"{ow['qcu_mpa']:.3f}",
                "الحالة": "Safe ✅" if ow["safe_x"] else "Unsafe ❌",
            },
            {
                "الاتجاه": "اتجاه Y (Qy)",
                "أقصى قوة قص (t/m')": f"{ow['Qy_max_tm']:.2f}",
                "العمق الفعال d (m)": f"{ow['d_m']:.3f}",
                "إجهاد القص الفعلي qu (t/m²)": f"{ow['qu_y_tm2']:.2f}",
                "إجهاد القص الفعلي qu (MPa)": f"{ow['qu_y_mpa']:.3f}",
                "المقاومة المسموحة qcu (MPa)": f"{ow['qcu_mpa']:.3f}",
                "الحالة": "Safe ✅" if ow["safe_y"] else "Unsafe ❌",
            },
        ])
        render_styled_table(ow_df)

        st.markdown("##### 3) مقارنة إجهادات التربة الكلية والصافية واللامركزية (FEM Winkler vs Rigid Method Check):")
        ob = design_res["overburden"]
        soil_cmp_df = pd.DataFrame([
            {
                "المعامل / التحقق": "الإجهاد الصافي على التربة q_net (t/m²)",
                "الطريقة التقليدية (Rigid Check)": f"Min = {rigid['q_net_min']:.2f} | Max = {rigid['q_net_max']:.2f}",
                "العناصر المحددة (FEM Winkler)": f"Min = {fem_s['q_net_min_tm2']:.2f} | Max = {fem_s['q_net_max_tm2']:.2f}",
                "الحد المسموح / المرجع": f"q_all = {rigid['q_all_tm2']:.2f} t/m² ({q_lbl_ar})",
                "الحالة": "Safe ✅" if (fem_s['q_net_max_tm2'] <= rigid['q_all_tm2'] if design_res['raft_inputs']['q_all_is_net'] else True) else "Unsafe ❌",
            },
            {
                "المعامل / التحقق": "الإجهاد الكلي على التربة q_gross (t/m²)",
                "الطريقة التقليدية (Rigid Check)": f"Min = {rigid['q_gross_min']:.2f} | Max = {rigid['q_gross_max']:.2f}",
                "العناصر المحددة (FEM Winkler)": f"Min = {fem_s['q_gross_min_tm2']:.2f} | Max = {fem_s['q_gross_max_tm2']:.2f}",
                "أحمال اللبشة والردم وقصة الردم": f"+{ob['q_uniform_gross_tm2']:.2f} t/m² (SW={ob['q_raft_sw_tm2']:.2f}, Soil={ob['q_backfill_soil_tm2']:.2f}, Plinth={ob['q_plinth_tm2']:.2f}, GWT=-{ob['u_water_tm2']:.2f})",
                "الحالة": "Safe ✅" if (design_res["fem_bearing_safe"] and not fem_s["has_uplift"]) else "Review ⚠️",
            },
            {
                "المعامل / التحقق": "اللامركزية (ex, ey) ومركز الثقل",
                "الطريقة التقليدية (Rigid Check)": f"ex = {rigid['ex_m']:+.3f} m | ey = {rigid['ey_m']:+.3f} m",
                "العناصر المحددة (FEM Winkler)": f"CG_Area=({rigid['xc_area']:.2f},{rigid['yc_area']:.2f}) vs CG_Loads=({rigid['xc_load']:.2f},{rigid['yc_load']:.2f})",
                "تحقق عدم حدوث شد أسفل اللبشة": "q_min ≥ 0.00 t/m²",
                "الحالة": "Safe ✅" if (rigid["no_tension"] and not fem_s["has_uplift"]) else "Unsafe ❌ (Uplift)",
            },
        ])
        render_styled_table(soil_cmp_df)

    # ── EXPANDER 5: جداول حصر الكميات والخامات وتفريد الحديد + تصدير Excel ────
    with st.expander(
        "📊 5. جداول حصر الكميات والخامات وتفريد الحديد المستقلة + تصدير Excel (BOQ, Mix Materials & BBS)",
        expanded=False,
    ):
        st.markdown("##### 1) جدول حصر كميات الخرسانة والحفر والردم والعزل:")
        boq_df = pd.DataFrame([
            {"البند": "أعمال الحفر حتى منسوب التأسيس (Excavation)", "الوحدة": "m³", "الكمية": f"{boq['vol_exc_m3']:.2f}", "تفاصيل الحساب": f"عمق الحفر الكلي Df + t_pc = {design_res['raft_inputs']['Df_m'] + design_res['raft_inputs'].get('t_pc_m', 0.10):.2f} م"},
            {"البند": "الخرسانة العادية للفرشة (P.C. Blinding)", "الوحدة": "m³", "الكمية": f"{boq['vol_pc_m3']:.2f}", "تفاصيل الحساب": f"مساحة {boq['area_pc_m2']:.2f} m² × سمك {design_res['raft_inputs'].get('t_pc_m', 0.10):.2f} م"},
            {"البند": "الخرسانة المسلحة للبشة (R.C. Raft)", "الوحدة": "m³", "الكمية": f"{boq['vol_rc_m3']:.2f}", "تفاصيل الحساب": f"مساحة {boq['area_rc_m2']:.2f} m² × سمك {design_res['raft_inputs']['t_raft_m']:.2f} م"},
            {"البند": "أعمال العزل المائي لللبشة (Waterproofing)", "الوحدة": "m²", "الكمية": f"{boq['area_waterproof_m2']:.2f}", "تفاصيل الحساب": f"المسطح السفلي + محيط الجوانب ({boq['perim_rc_m']:.1f} م × {design_res['raft_inputs']['t_raft_m']:.2f} م)"},
            {"البند": "أعمال الردم فوق اللبشة وحولها (Backfill)", "الوحدة": "m³", "الكمية": f"{boq['vol_backfill_m3']:.2f}", "تفاصيل الحساب": f"ارتفاع الردم الصافي فوق اللبشة = {design_res['overburden']['h_backfill_m']:.2f} م"},
        ])
        render_styled_table(boq_df)

        st.markdown("##### 2) جدول حساب كميات الخامات اللازمة للصب (طبقاً لنسب الخلط القياسية في الكود المصري ECP 203):")
        mats = boq["materials"]
        mats_df = pd.DataFrame([
            {
                "نوع الخرسانة": "خرسانة عادية (P.C. Blinding)",
                "التكعيب (m³)": f"{mats['pc']['vol_m3']:.2f}",
                "محتوى الأسمنت (kg/m³)": f"{mats['pc']['cement_kg_m3']:.0f}",
                "كمية الأسمنت (ton)": f"{mats['pc']['cement_ton']:.2f}",
                "عدد الشكاير (50 كجم)": f"{mats['pc']['cement_bags']} شكارة",
                "الرمل (m³)": f"{mats['pc']['sand_m3']:.2f}",
                "الزلط / السن (m³)": f"{mats['pc']['gravel_m3']:.2f}",
            },
            {
                "نوع الخرسانة": "خرسانة مسلحة (R.C. Raft)",
                "التكعيب (m³)": f"{mats['rc']['vol_m3']:.2f}",
                "محتوى الأسمنت (kg/m³)": f"{mats['rc']['cement_kg_m3']:.0f}",
                "كمية الأسمنت (ton)": f"{mats['rc']['cement_ton']:.2f}",
                "عدد الشكاير (50 كجم)": f"{mats['rc']['cement_bags']} شكارة",
                "الرمل (m³)": f"{mats['rc']['sand_m3']:.2f}",
                "الزلط / السن (m³)": f"{mats['rc']['gravel_m3']:.2f}",
            },
            {
                "نوع الخرسانة": "الإجمالي الكلي للخامات (TOTAL)",
                "التكعيب (m³)": f"{mats['pc']['vol_m3'] + mats['rc']['vol_m3']:.2f}",
                "محتوى الأسمنت (kg/m³)": "—",
                "كمية الأسمنت (ton)": f"{mats['total']['cement_ton']:.2f}",
                "عدد الشكاير (50 كجم)": f"{mats['total']['cement_bags']} شكارة",
                "الرمل (m³)": f"{mats['total']['sand_m3']:.2f}",
                "الزلط / السن (m³)": f"{mats['total']['gravel_m3']:.2f}",
            },
        ])
        render_styled_table(mats_df)

        st.markdown("##### 3) جدول تفريد وأوزان حديد التسليح حسب الوظيفة (Bar Bending Schedule — بدون Ø14):")
        bbs_disp = list(boq["bbs_rows"]) + [{
            "البند / الوظيفة": "الإجمالي الكلي لحديد التسليح (TOTAL STEEL)",
            "الوظيفة": f"معدل التسليح ≈ {boq['steel_ratio_kg_m3']:.1f} kg/m³",
            "القطر (mm)": "—",
            "العدد (سيخ)": sum(r["العدد (سيخ)"] for r in boq["bbs_rows"]),
            "طول السيخ (م)": "—",
            "إجمالي الطول (م.ط)": round(sum(r["إجمالي الطول (م.ط)"] for r in boq["bbs_rows"]), 1),
            "الوزن (kg)": boq["total_steel_kg"],
            "الوزن (ton)": boq["total_steel_ton"],
        }]
        render_styled_table(pd.DataFrame(bbs_disp))

        st.markdown("##### 4) ملخص أوزان حديد التسليح مجمعة حسب القطر (Ø12, Ø16, Ø18, Ø20, Ø22, Ø25):")
        render_styled_table(pd.DataFrame(boq["dia_summary"]))

        # Excel Export Button
        xlsx_bytes = export_raft_excel(design_res)
        safe_fn = S.get_safe_project_filename_prefix(state.get("imported_project") or "Raft")
        st.download_button(
            label="📥 تصدير جداول حصر الكميات والخامات وتفريد الحديد إلى Excel (.xlsx)",
            data=xlsx_bytes,
            file_name=f"{safe_fn}_Module8_Raft_BOQ_BBS_ECP203.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            use_container_width=True,
            key="m8_btn_download_excel",
        )
