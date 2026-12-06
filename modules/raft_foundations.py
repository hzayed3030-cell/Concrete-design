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
import datetime
import json
import os
from typing import Any, Dict, List, Optional, Tuple

import matplotlib.pyplot as plt
import pandas as pd
import streamlit as st

from modules import settings as S
from modules.table_styler import get_styled_table_html, render_styled_table
from modules.raft_engine import (
    ALLOWED_REBAR_DIAS,
    DEFAULT_PLINTH_LOAD_TM2,
    GAMMA_RC,
    auto_balance_raft_offsets,
    compute_column_bounding_polygon,
    compute_payload_fingerprint,
    compute_total_column_reactions,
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
# HELPER: ZOOMABLE FIGURE RENDERER & INDEPENDENT MODULE 8 PROJECTS DB
# ═══════════════════════════════════════════════════════════════════════════════

_RAFT_PROJECTS_DB_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "data",
    "raft_projects.json",
)


def _now_ts() -> str:
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _render_fig(fig: plt.Figure, viewer_h: int = 720, dpi: int = 175) -> None:
    """Render Matplotlib figure with interactive mouse-wheel zoom & pan (matches Module 1/11)."""
    try:
        from modules.flat_slab import _render_fs_zoomable_figure
        _render_fs_zoomable_figure(fig, viewer_h=viewer_h, dpi=dpi, close_fig=True)
    except Exception:
        st.pyplot(fig, use_container_width=True)
        plt.close(fig)


def _get_default_m8_state(raft_name: str = "Raft_1") -> Dict[str, Any]:
    return {
        "raft_project_name": raft_name,
        "created_at": _now_ts(),
        "updated_at": _now_ts(),
        # Source Single-Floor Roof Project metadata & Digital Fingerprint
        "imported_project": "",
        "imported_source": "",
        "source_fingerprint": "",
        "source_updated_at": "",
        "payload": None,
        # Interactive Building Inputs (User-Defined for Raft)
        "n_floors": 5,
        "floor_height_m": 3.00,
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


def _load_raft_projects_db() -> Dict[str, Any]:
    """Load standalone Module 8 Raft projects database (completely independent of profiles.json)."""
    if os.path.exists(_RAFT_PROJECTS_DB_PATH):
        try:
            with open(_RAFT_PROJECTS_DB_PATH, "r", encoding="utf-8") as f:
                db = json.load(f)
            if isinstance(db, dict) and isinstance(db.get("projects"), dict) and db["projects"]:
                return db
        except Exception:
            pass
    default_proj = _get_default_m8_state("Raft_1")
    db = {"active_raft_project": "Raft_1", "projects": {"Raft_1": default_proj}}
    _save_raft_projects_db(db)
    return db


def _save_raft_projects_db(db: Dict[str, Any]) -> None:
    """Persist standalone Module 8 Raft projects database atomically to data/raft_projects.json."""
    os.makedirs(os.path.dirname(_RAFT_PROJECTS_DB_PATH), exist_ok=True)
    tmp_path = _RAFT_PROJECTS_DB_PATH + ".tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(db, f, ensure_ascii=False, indent=2)
    os.replace(tmp_path, _RAFT_PROJECTS_DB_PATH)


def _next_default_raft_name(existing_names: List[str]) -> str:
    idx = 1
    while f"Raft_{idx}" in existing_names:
        idx += 1
    return f"Raft_{idx}"


def _load_m8_state() -> Tuple[Dict[str, Any], Dict[str, Any], str]:
    """Load standalone Module 8 DB bound cleanly to the current active project."""
    db = _load_raft_projects_db()
    projects = db["projects"]
    active_name = S.get_active_project_name() or db.get("active_raft_project") or "Raft_1"
    if active_name not in projects:
        projects[active_name] = _get_default_m8_state(active_name)
        db["active_raft_project"] = active_name
        _save_raft_projects_db(db)
    else:
        db["active_raft_project"] = active_name

    if (
        "module_8_raft" not in st.session_state
        or st.session_state.get("_m8_active_raft_project") != active_name
    ):
        base = _get_default_m8_state(active_name)
        saved = projects.get(active_name, {})
        if isinstance(saved, dict):
            base.update(copy.deepcopy(saved))
        base["raft_project_name"] = active_name
        st.session_state["module_8_raft"] = base
        st.session_state["_m8_active_raft_project"] = active_name
        st.session_state.pop("_m8_design_result", None)

    return db, st.session_state["module_8_raft"], active_name


def _persist_m8_state(state: Dict[str, Any], db: Optional[Dict[str, Any]] = None) -> None:
    """Save active Module 8 Raft project into standalone data/raft_projects.json."""
    if db is None:
        db = _load_raft_projects_db()
    rname = state.get("raft_project_name") or st.session_state.get("_m8_active_raft_project") or "Raft_1"
    state["raft_project_name"] = rname
    state["updated_at"] = _now_ts()
    db.setdefault("projects", {})[rname] = copy.deepcopy(state)
    db["active_raft_project"] = rname
    _save_raft_projects_db(db)
    st.session_state["module_8_raft"] = state
    st.session_state["_m8_active_raft_project"] = rname


def _list_m1_m11_roof_sources() -> List[Dict[str, str]]:
    """
    Build clean dropdown entries ONLY for Module 1 (idx=0) and Module 11 (idx=10)
    roof slab projects stored in profiles.json (no link with Module 16).
    """
    all_profs = S.get_all_profiles() or {}
    sources: List[Dict[str, str]] = []
    for pname, pinfo in all_profs.items():
        if not isinstance(pinfo, dict):
            continue
        pdata = pinfo.get("data", {})
        if not isinstance(pdata, dict):
            continue
        enabled = pdata.get("enabled_modules") or []
        has_m1 = (0 in enabled) or isinstance(pdata.get("Structural_Payload_mod1"), dict)
        has_m11 = (10 in enabled) or isinstance(pdata.get("Structural_Payload_mod11"), dict)
        has_fs_data = bool(pdata.get("fs_building_columns") or pdata.get("fs_Lx_spans") or pdata.get("fs_n_lx"))
        if not has_fs_data and not has_m1 and not has_m11:
            continue
        upd = str(pinfo.get("updated_at") or "")
        if has_m1:
            sources.append({
                "label": f"{pname}  —  [موديول 1: التصميم الإنشائي المتكامل]",
                "project_name": pname,
                "source_module": "موديول 1",
                "updated_at": upd,
            })
        if has_m11:
            sources.append({
                "label": f"{pname}  —  [موديول 11: البلاطة اللاكمرية المستقلة]",
                "project_name": pname,
                "source_module": "موديول 11",
                "updated_at": upd,
            })
        # Fallback: if legacy project has flat slab data without enabled_modules list
        if not has_m1 and not has_m11 and has_fs_data:
            sources.append({
                "label": f"{pname}  —  [موديول 1]",
                "project_name": pname,
                "source_module": "موديول 1",
                "updated_at": upd,
            })
    return sources


def _resolve_live_source_payload(project_name: str, source_module: str) -> Tuple[Optional[Dict[str, Any]], str]:
    """
    Fetch the CURRENT live Single-Floor Structural_Payload directly from profiles.json
    (and live session_state if active project matches) along with its updated_at timestamp.
    """
    all_profs = S.get_all_profiles() or {}
    pinfo = all_profs.get(project_name)
    if not isinstance(pinfo, dict):
        return None, ""
    pdata = pinfo.get("data", {}) if isinstance(pinfo.get("data"), dict) else {}
    upd_ts = str(pinfo.get("updated_at") or "")

    active_proj = S.get_active_project_name()
    src_key = "Structural_Payload_mod11" if "11" in source_module else "Structural_Payload_mod1"

    # Prefer live session_state only if currently editing that exact project
    if project_name == active_proj:
        live = st.session_state.get(src_key)
        if isinstance(live, dict) and live.get("columns") and live.get("project_name") in (project_name, "", None):
            enriched = reconstruct_payload_from_project_data(project_name, {**pdata, src_key: live}, source_module=source_module)
            return enriched, upd_ts

    pl = reconstruct_payload_from_project_data(project_name, pdata, source_module=source_module)
    return pl, upd_ts


def _apply_payload_to_state(
    state: Dict[str, Any],
    payload: Dict[str, Any],
    project_name: str,
    source_module: str,
    source_updated_at: str = "",
    db: Optional[Dict[str, Any]] = None,
) -> None:
    """Store Single-Floor roof payload & digital fingerprint inside the standalone Raft project."""
    prev_edge_count = len(state.get("edge_offsets") or [])
    state["imported_project"] = project_name
    state["imported_source"] = source_module
    state["source_fingerprint"] = compute_payload_fingerprint(payload)
    state["source_updated_at"] = source_updated_at
    state["payload"] = copy.deepcopy(payload)

    # Initialize numbered exterior edge offsets if geometry edge count changed
    base_geom = compute_column_bounding_polygon(payload.get("columns", []), payload.get("grid_lines", {}))
    n_edges = len(base_geom["edges"])
    if prev_edge_count != n_edges:
        state["edge_offsets"] = [float(state.get("uniform_offset_m", 0.60))] * n_edges

    # Clear previous FEM result until user runs calculation on refreshed data
    st.session_state.pop("_m8_design_result", None)
    _persist_m8_state(state, db=db)


# ═══════════════════════════════════════════════════════════════════════════════
# KPI CARD HELPER
# ═══════════════════════════════════════════════════════════════════════════════

def _kpi_card_html(title: str, value: str, sub: str, accent: str = "#38bdf8", status_bg: str = "#0f172a") -> str:
    return (
        f'<div dir="rtl" style="box-sizing:border-box;background:linear-gradient(145deg,{status_bg} 0%,#1e293b 100%);'
        f'border:1.5px solid {accent};border-top:4px solid {accent};border-radius:12px;padding:11px 12px;'
        f'text-align:center;box-shadow:0 4px 14px rgba(0,0,0,0.28);display:flex;flex-direction:column;'
        f'justify-content:center;min-height:96px;">'
        f'<div style="color:#94a3b8;font-size:12px;font-weight:700;margin-bottom:4px;line-height:1.35;">{title}</div>'
        f'<div dir="ltr" style="color:#f8fafc;font-size:19px;font-weight:900;letter-spacing:0.3px;line-height:1.3;">{value}</div>'
        f'<div style="color:{accent};font-size:11.5px;font-weight:700;margin-top:4px;line-height:1.35;">{sub}</div>'
        f'</div>'
    )


# ═══════════════════════════════════════════════════════════════════════════════
# MAIN MODULE 8 STREAMLIT RENDERER
# ═══════════════════════════════════════════════════════════════════════════════

def render_raft_foundations_module():
    """
    Main Streamlit UI renderer for Module 8: Raft Foundation Design (ECP 203 & ECP 201).
    Single-Floor Roof Source import from Module 1 / Module 11 with automatic SHA-256
    fingerprint change detection & strict output gating.
    """
    db, state, active_raft_name = _load_m8_state()

    # ═════════════════════════════════════════════════════════════════════════
    # 1. استيراد بيانات السقف لدور واحد فقط (Single-Floor Source: Module 1 & 11)
    # ═════════════════════════════════════════════════════════════════════════
    roof_sources = _list_m1_m11_roof_sources()
    src_labels = [s["label"] for s in roof_sources]

    # Match currently linked source in dropdown if present
    cur_src_idx = 0
    for idx_s, s_item in enumerate(roof_sources):
        if (
            s_item["project_name"] == state.get("imported_project")
            and s_item["source_module"] == state.get("imported_source")
        ):
            cur_src_idx = idx_s
            break

    # Check loaded payload status & fingerprint upfront so the Pull button state/color is 100% live
    payload = state.get("payload")
    has_loaded_payload = isinstance(payload, dict) and bool(payload.get("columns"))
    linked_proj = state.get("imported_project", "") if has_loaded_payload else ""
    linked_mod = state.get("imported_source", "موديول 1") if has_loaded_payload else ""
    saved_fp = str(state.get("source_fingerprint") or "") if has_loaded_payload else ""
    source_is_modified = False

    if has_loaded_payload:
        if not saved_fp:
            saved_fp = compute_payload_fingerprint(payload)
            state["source_fingerprint"] = saved_fp
            _persist_m8_state(state, db=db)
        live_check_pl, _live_check_upd = _resolve_live_source_payload(linked_proj, linked_mod)
        live_fp = compute_payload_fingerprint(live_check_pl) if live_check_pl else ""
        source_is_modified = (not live_fp) or (live_fp != saved_fp)

    dd_key = f"m8_roof_source_dd_{active_raft_name}"
    # Peek currently selected dropdown value BEFORE rendering inline header so status is zero-lag
    if src_labels:
        _pre_lbl = st.session_state.get(dd_key)
        if _pre_lbl not in src_labels:
            _pre_lbl = src_labels[cur_src_idx]
        _pre_obj = next((s for s in roof_sources if s["label"] == _pre_lbl), None)
    else:
        _pre_obj = None

    _is_same_pre = (
        has_loaded_payload
        and _pre_obj is not None
        and _pre_obj["project_name"] == linked_proj
        and _pre_obj["source_module"] == linked_mod
    )
    # Show inline status text ONLY when the selected project IS already pulled & up-to-date (no panel/box!)
    show_loaded_inline = _is_same_pre and not source_is_modified

    # Hide native empty label of the roof dropdown & match selectbox/button heights cleanly (zero overlap)
    st.markdown(
        """
        <style>
        [data-testid="stMainBlockContainer"] div[class*="st-key-m8_roof_source_dd_"] label,
        [data-testid="stMainBlockContainer"] div[class*="st-key-m8_roof_source_dd_"] label *,
        [data-testid="stMainBlockContainer"] div[class*="st-key-m8_roof_source_dd_"] [data-testid="stWidgetLabel"],
        [data-testid="stMainBlockContainer"] div[class*="st-key-m8_roof_source_dd_"] [data-testid="stWidgetLabel"] * {
            display: none !important;
            height: 0px !important;
            min-height: 0px !important;
            margin: 0px !important;
            padding: 0px !important;
            overflow: hidden !important;
        }
        div[class*="st-key-m8_roof_source_dd_"] div[data-baseweb="select"] > div {
            min-height: 38px !important;
            height: 38px !important;
            align-items: center !important;
        }
        div[class*="st-key-m8_btn_pull_roof_data"] button {
            min-height: 38px !important;
            height: 38px !important;
            padding-top: 0px !important;
            padding-bottom: 0px !important;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )

    # Row 1: Full-width clean title line + inline loaded project name (NO panel, separate row above controls -> zero overlap)
    if src_labels:
        inline_loaded_html = (
            f'&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;'
            f'<bdi dir="rtl" style="color: #4ade80; font-weight: 900;">✅ تم تحميل المشروع: {linked_proj}</bdi>'
            if show_loaded_inline
            else ""
        )
        st.markdown(
            f"""
            <div dir="ltr" style="direction: ltr; text-align: left; margin: 6px 0 8px 0; padding: 2px 2px;
                        font-size: 14px; font-weight: 800; line-height: 1.65; clear: both;">
                <bdi dir="rtl" style="color: #fde047;">📁 اختر مشروع السقف المصدر (موديول 1 / موديول 11)</bdi>
                {inline_loaded_html}
            </div>
            """,
            unsafe_allow_html=True,
        )

    # Row 2: Dropdown + Pull button aligned cleanly on their own dedicated row
    imp_c1, imp_c2 = st.columns([3.3, 1.3], vertical_alignment="center", gap="medium")
    with imp_c1:
        if src_labels:
            sel_src_label = st.selectbox(
                " ",
                options=src_labels,
                index=cur_src_idx,
                key=dd_key,
                label_visibility="collapsed",
                help="تُعرض فقط مشاريع البلاطات اللاكمرية من موديول 1 وموديول 11 لسحب بيانات دور واحد فقط.",
            )
            sel_src_obj = next(s for s in roof_sources if s["label"] == sel_src_label)
        else:
            sel_src_obj = None
            st.warning("⚠️ لا توجد مشاريع مصممة في موديول 1 أو موديول 11 حالياً.")

    # Determine whether the selected project is already loaded & identical to original source
    is_same_as_loaded = (
        has_loaded_payload
        and sel_src_obj is not None
        and sel_src_obj["project_name"] == linked_proj
        and sel_src_obj["source_module"] == linked_mod
    )
    pull_btn_disabled = (sel_src_obj is None) or (is_same_as_loaded and not source_is_modified)

    # Dynamic scoped CSS for "📥 سحب بيانات السقف":
    # - Disabled (loaded & unchanged): Gray background, NO pointer hand cursor (cursor: default)
    # - Enabled (new/other file selected or source modified): Vivid Red background, pointer hand cursor
    if pull_btn_disabled:
        st.markdown(
            """
            <style>
            div[class*="st-key-m8_btn_pull_roof_data"] button,
            div[class*="st-key-m8_btn_pull_roof_data"] button:disabled,
            div[class*="st-key-m8_btn_pull_roof_data"] button:hover {
                background: #475569 !important;
                background-image: none !important;
                color: #cbd5e1 !important;
                border: 1.5px solid #64748b !important;
                box-shadow: none !important;
                cursor: default !important;
                pointer-events: none !important;
                opacity: 0.88 !important;
                font-weight: 800 !important;
            }
            div[class*="st-key-m8_btn_pull_roof_data"],
            div[class*="st-key-m8_btn_pull_roof_data"] * {
                cursor: default !important;
            }
            </style>
            """,
            unsafe_allow_html=True,
        )
    else:
        st.markdown(
            """
            <style>
            div[class*="st-key-m8_btn_pull_roof_data"] button {
                background: linear-gradient(135deg, #ef4444 0%, #dc2626 55%, #b91c1c 100%) !important;
                color: #ffffff !important;
                border: 2px solid #fca5a5 !important;
                box-shadow: 0 0 14px rgba(239, 68, 68, 0.55) !important;
                cursor: pointer !important;
                font-weight: 900 !important;
            }
            div[class*="st-key-m8_btn_pull_roof_data"] button:hover {
                background: linear-gradient(135deg, #f87171 0%, #ef4444 55%, #dc2626 100%) !important;
                border-color: #ffffff !important;
                box-shadow: 0 0 18px rgba(239, 68, 68, 0.75) !important;
                cursor: pointer !important;
            }
            div[class*="st-key-m8_btn_pull_roof_data"] button * {
                cursor: pointer !important;
            }
            </style>
            """,
            unsafe_allow_html=True,
        )

    with imp_c2:
        btn_pull_roof = st.button(
            "📥 سحب بيانات السقف",
            type="primary",
            use_container_width=True,
            key="m8_btn_pull_roof_data",
            disabled=pull_btn_disabled,
        )

    if btn_pull_roof and sel_src_obj is not None:
        live_pl, live_upd = _resolve_live_source_payload(sel_src_obj["project_name"], sel_src_obj["source_module"])
        if live_pl and live_pl.get("columns"):
            _apply_payload_to_state(
                state,
                live_pl,
                sel_src_obj["project_name"],
                sel_src_obj["source_module"],
                source_updated_at=live_upd,
                db=db,
            )
            st.toast(
                f"✅ تم تحميل المشروع: {sel_src_obj['project_name']} ({sel_src_obj['source_module']} — {len(live_pl['columns'])} عمود)."
            )
            st.rerun()
        else:
            st.error(
                f"⚠️ لم يتم العثور على بيانات أعمدة وردود أفعال صالحة في **{sel_src_obj['source_module']} — {sel_src_obj['project_name']}**. "
                "يرجى فتح ملف السقف وتشغيل التصميم أولاً."
            )

    if not has_loaded_payload:
        st.info(
            f"ℹ️ مشروع اللبشة **{active_raft_name}** فارغ حالياً. اختر مشروع السقف المصدر من القائمة المنسدلة أعلاه "
            "ثم اضغط على زر **«📥 سحب بيانات السقف»** للبدء."
        )
        return

    # Hide ALL sections immediately whenever the user changes selection in the dropdown
    # until they explicitly click "📥 سحب بيانات السقف"
    if not is_same_as_loaded:
        st.session_state.pop("_m8_design_result", None)
        sel_nm = sel_src_obj["project_name"] if sel_src_obj else ""
        sel_md = sel_src_obj["source_module"] if sel_src_obj else ""
        st.markdown(
            f"""
            <div dir="rtl" style="direction: rtl; text-align: center;
                        background: linear-gradient(135deg, rgba(127, 29, 29, 0.38) 0%, rgba(15, 23, 42, 0.92) 100%);
                        border: 2px dashed #f87171; border-radius: 12px;
                        padding: 18px 24px; margin: 14px auto; max-width: 860px;">
                <div style="color: #fecaca; font-size: 16px; font-weight: 900; line-height: 1.8;">
                    🔒 تم تغيير اختيار مشروع السقف المصدر إلى: <span style="color:#fef08a;">{sel_nm} ({sel_md})</span>
                </div>
                <div style="color: #e2e8f0; font-size: 13.5px; font-weight: 700; margin-top: 4px;">
                    تم حجب جميع الأقسام مؤقتاً — اضغط على الزر الأحمر <b>«📥 سحب بيانات السقف»</b> بالأعلى لتحميل المشروع الجديد وإظهار كافة أقسام التصميم.
                </div>
            </div>
            """,
            unsafe_allow_html=True,
        )
        return

    # Mandatory Prominent Single-Floor Clarification Banner (shown once project is pulled)
    st.markdown(
        """
        <div dir="rtl" style="direction: rtl; text-align: right;
                    background: linear-gradient(135deg, rgba(14, 116, 144, 0.25) 0%, rgba(15, 23, 42, 0.90) 100%);
                    border: 1.5px solid #38bdf8; border-right: 5px solid #38bdf8;
                    border-radius: 10px; padding: 11px 16px; margin: 6px 0 12px 0;
                    color: #e0f2fe; font-size: 13.5px; font-weight: 700; line-height: 1.7;">
            ℹ️ ملاحظة: ردود الأفعال المستوردة من الملف الأصلي تمثل أحمال دور واحد فقط (<bdi dir="ltr">Single Floor</bdi>)، وسيتم ضربها في عدد الأدوار المُدخل أدناه مضافاً إليها الوزن الذاتي للأعمدة.
        </div>
        """,
        unsafe_allow_html=True,
    )

    # ═════════════════════════════════════════════════════════════════════════
    # 3. الفحص التلقائي للتحديثات وحجب المخرجات (Auto-Check & Strict Output Gating)
    # ═════════════════════════════════════════════════════════════════════════

    if source_is_modified:
        # STRICT OUTPUT GATING: immediately clear any cached design outputs and block display
        st.session_state.pop("_m8_design_result", None)
        st.session_state.pop("_m8_sync_toast_shown", None)
        st.markdown(
            """
            <div dir="rtl" style="direction: rtl; text-align: center;
                        background: linear-gradient(135deg, #7f1d1d 0%, #991b1b 100%);
                        border: 2.5px solid #f87171; border-radius: 12px;
                        padding: 18px 24px; margin: 12px auto 18px auto; max-width: 920px;
                        box-shadow: 0 8px 24px rgba(239, 68, 68, 0.35);">
                <div style="font-size: 17.5px; font-weight: 900; color: #fef2f2; line-height: 1.8;">
                    ⚠️ برجاء إعادة تحميل أو اختيار الملف من القائمة المنسدلة لأن الملف الحالي به تعديلات.
                </div>
                <div style="font-size: 13px; font-weight: 700; color: #fecaca; margin-top: 6px;">
                    🔒 تم حجب جميع نتائج التصميم واللوحات والجداول تلقائياً لحين الضغط على زر <b>«📥 سحب بيانات السقف»</b> بالأعلى لتحديث البيانات والبصمة الرقمية.
                </div>
            </div>
            """,
            unsafe_allow_html=True,
        )
        return
    else:
        # Show centered 4-second floating toast ONCE on project open/re-entry (zero page height used)
        _toast_sig = f"{active_raft_name}|{linked_proj}|{linked_mod}|{saved_fp}"
        if st.session_state.get("_m8_sync_toast_shown") != _toast_sig:
            st.session_state["_m8_sync_toast_shown"] = _toast_sig
            _t_nonce = int(datetime.datetime.now().timestamp() * 1000)
            st.markdown(
                f"""
                <style>
                @keyframes m8SyncToast_{_t_nonce} {{
                    0%   {{ opacity: 0; transform: translate(-50%, -50%) scale(0.92); visibility: visible; }}
                    8%   {{ opacity: 1; transform: translate(-50%, -50%) scale(1.0);  visibility: visible; }}
                    88%  {{ opacity: 1; transform: translate(-50%, -50%) scale(1.0);  visibility: visible; }}
                    100% {{ opacity: 0; transform: translate(-50%, -50%) scale(0.96); visibility: hidden; }}
                }}
                .m8-sync-floating-toast-{_t_nonce} {{
                    position: fixed;
                    top: 50%;
                    left: 50%;
                    transform: translate(-50%, -50%);
                    z-index: 999999;
                    pointer-events: none;
                    max-width: 76vw;
                    background-color: #DCFCE7;
                    border: 2.5px solid #22C55E;
                    border-radius: 14px;
                    padding: 16px 32px;
                    text-align: center;
                    color: #14532D;
                    font-size: 1.15rem;
                    font-weight: 900;
                    line-height: 1.6;
                    box-shadow: 0 16px 42px rgba(0, 0, 0, 0.55), 0 0 24px rgba(34, 197, 94, 0.45);
                    animation: m8SyncToast_{_t_nonce} 4.0s ease-in-out forwards;
                }}
                </style>
                <div dir="rtl" class="m8-sync-floating-toast-{_t_nonce}">
                    ✅ لا توجد تحديثات جديدة في مشروع ردود أفعال الأعمدة.
                </div>
                """,
                unsafe_allow_html=True,
            )

    # ── Zero-lag sync of Building Inputs & Edge Offsets before rendering Section 1 & Section 2 ──
    columns = payload["columns"]
    base_geom = compute_column_bounding_polygon(columns, payload.get("grid_lines", {}))
    base_edges = base_geom["edges"]
    n_edges = len(base_edges)

    cur_offsets = list(state.get("edge_offsets") or [])
    if len(cur_offsets) != n_edges:
        cur_offsets = [float(state.get("uniform_offset_m", 0.60))] * n_edges
        state["edge_offsets"] = cur_offsets

    _nf_key = f"m8_in_n_floors_{active_raft_name}"
    _fh_key = f"m8_in_floor_h_{active_raft_name}"
    _la_key = f"m8_in_load_amp_{active_raft_name}"
    live_n_floors = int(st.session_state.get(_nf_key, state.get("n_floors", 5)))
    live_floor_h = float(st.session_state.get(_fh_key, state.get("floor_height_m", 3.00)))
    live_load_amp = float(st.session_state.get(_la_key, state.get("load_amp_factor", 1.00)))

    # Compute FINAL Total Column Reactions (Single-Floor × N_floors + W_col) × Load Amp Factor
    col_pw_tot, col_pu_tot, col_sw_w, col_sw_u = compute_total_column_reactions(
        columns=columns,
        n_floors=live_n_floors,
        floor_height_m=live_floor_h,
        load_amp_factor=live_load_amp,
        gamma_c=GAMMA_RC,
    )

    # Sync interactive edge stepper widgets BEFORE preview drawing (zero-lag update!)
    edge_ver = int(st.session_state.get("_m8_edge_ver", 0))
    edge_wkeys = [f"m8_edge_off_{active_raft_name}_{n_edges}_v{edge_ver}_{i}" for i in range(n_edges)]
    synced_changed = False
    for i, wk in enumerate(edge_wkeys):
        if wk in st.session_state:
            live_v = round(max(0.0, float(st.session_state[wk])), 2)
            if abs(live_v - float(cur_offsets[i])) > 1e-6:
                cur_offsets[i] = live_v
                synced_changed = True
    if synced_changed:
        state["edge_offsets"] = list(cur_offsets)
        _persist_m8_state(state, db=db)

    # ═════════════════════════════════════════════════════════════════════════
    # القسم الأول: المدخلات الناتجة من تصميم البلاطات والاعمدة
    # ═════════════════════════════════════════════════════════════════════════
    sp = payload.get("slab_params", {})
    ts_cm_ro = float(sp.get("ts_cm", float(sp.get("ts_m", 0.20)) * 100.0) or 20.0)
    ts_m_ro = ts_cm_ro / 100.0
    gamma_c_ro = float(sp.get("gamma_c_tm3", GAMMA_RC) or GAMMA_RC)
    sw_ro = float(sp.get("sw_tm2", gamma_c_ro * ts_m_ro))
    sdl_ro = float(sp.get("sdl_tm2", 0.15) or 0.0)
    wall_ro = float(sp.get("wall_load_tm2", 0.0) or 0.0)
    ll_ro = float(sp.get("ll_tm2", 0.25) or 0.0)
    dl_tot_ro = float(sp.get("dl_tot_tm2", sw_ro + sdl_ro + wall_ro))
    w_work_ro = float(sp.get("w_working_tm2", dl_tot_ro + ll_ro))
    w_ult_ro = float(sp.get("w_ultimate_tm2", 1.4 * dl_tot_ro + 1.6 * ll_ro))
    fcu_ro = float(sp.get("fcu_kgcm2", 250.0) or 250.0)
    fy_ro = float(sp.get("fy_kgcm2", 4000.0) or 4000.0)
    ult_eq_ro = str(sp.get("ultimate_eq_str") or "Wu = 1.4 × DL + 1.6 × LL  (ECP 203)")
    load_method_ro = str(
        sp.get("load_method_desc")
        or "طريقة الأحمال القصوى طبقاً للكود المصري (ECP 203 Ultimate Limit State) بمساحات التأثير لدور واحد."
    )
    raw_prev_sf = sp.get("previous_safety_factor")
    prev_sf = float(raw_prev_sf) if (raw_prev_sf is not None and float(raw_prev_sf) > 0) else 1.0

    beams_summary = payload.get("roof_beams_summary") or {}
    beams_count = int(beams_summary.get("count", len(payload.get("roof_beams") or [])))
    sec_map = beams_summary.get("sections_map") or {}
    if beams_count > 0:
        sec_str = " ، ".join(f"{sec} (عدد {cnt})" for sec, cnt in sec_map.items())
        beams_disp_txt = f"{beams_count} كمرة — القطاعات: {sec_str}"
    else:
        beams_disp_txt = "0 كمرة (بلاطة لاكمرية بدون كمرات ساقطة)"

    with st.expander("📋 المدخلات الناتجة من تصميم البلاطات والاعمدة", expanded=False):
        # 1- Read-Only Panel (نفس التنسيق والفلسفة الحالية)
        st.markdown(
            f"""
            <div dir="rtl" style="direction: rtl; text-align: right;
                        background: linear-gradient(90deg, #1e3a8a 0%, #0f172a 100%);
                        border: 1.5px solid #60a5fa; border-right: 5px solid #60a5fa;
                        border-radius: 8px; padding: 10px 16px; margin-bottom: 12px;">
                <div style="font-size: 15.5px; font-weight: 900; color: #f0f9ff;">
                    🔒 1. مدخلات من ناتج تصميم موديولات 1, موديول 11 (للعرض فقط)
                </div>
                <div style="font-size: 12px; color: #bfdbfe; margin-top: 3px;">
                    المصدر: <b>{linked_mod}</b> &nbsp;|&nbsp;
                    ملف السقف الأصلي: <b>{linked_proj}</b> &nbsp;|&nbsp;
                    عدد الأعمدة: <b>{len(columns)} عمود</b> &nbsp;|&nbsp;
                    البصمة الرقمية: <code dir="ltr">{saved_fp[:12]}</code>
                </div>
            </div>
            """,
            unsafe_allow_html=True,
        )

        # Row 1: Slab thickness, Roof beams & sections, Concrete & Steel grades
        ro_r1 = st.columns([1.0, 2.0, 1.0, 1.0])
        with ro_r1[0]:
            st.text_input(
                "سمك البلاطة ts",
                value=f"{ts_m_ro:.2f} m  ({ts_cm_ro:.0f} cm)",
                disabled=True,
                key=f"m8_ro_ts_{active_raft_name}",
            )
        with ro_r1[1]:
            st.text_input(
                "كمرات السقف وقطاعاتها الخرسانية (b × t)",
                value=beams_disp_txt,
                disabled=True,
                key=f"m8_ro_beams_{active_raft_name}",
            )
        with ro_r1[2]:
            st.text_input(
                "إجهاد الخرسانة للسقف fcu",
                value=f"{fcu_ro:.0f} kg/cm² ({fcu_ro/10.0:.1f} MPa)",
                disabled=True,
                key=f"m8_ro_fcu_{active_raft_name}",
            )
        with ro_r1[3]:
            st.text_input(
                "إجهاد الحديد للسقف fy",
                value=f"{fy_ro:.0f} kg/cm² ({fy_ro/10.0:.0f} MPa)",
                disabled=True,
                key=f"m8_ro_fy_{active_raft_name}",
            )

        # Row 2: All Slab Load Components (t/m²)
        ro_r2 = st.columns(5)
        with ro_r2[0]:
            st.text_input("الوزن الذاتي OW (t/m²)", value=f"{sw_ro:.3f}", disabled=True, key=f"m8_ro_sw_{active_raft_name}")
        with ro_r2[1]:
            st.text_input("التشطيبات SDL (t/m²)", value=f"{sdl_ro:.3f}", disabled=True, key=f"m8_ro_sdl_{active_raft_name}")
        with ro_r2[2]:
            st.text_input("حمل الحوائط WL (t/m²)", value=f"{wall_ro:.3f}", disabled=True, key=f"m8_ro_wl_{active_raft_name}")
        with ro_r2[3]:
            st.text_input("إجمالي الميت Total DL (t/m²)", value=f"{dl_tot_ro:.3f}", disabled=True, key=f"m8_ro_dl_{active_raft_name}")
        with ro_r2[4]:
            st.text_input("الحمل الحي LL (t/m²)", value=f"{ll_ro:.3f}", disabled=True, key=f"m8_ro_ll_{active_raft_name}")

        # Row 3: Ultimate Load Equation, Final Values & Previous Safety Factor
        ro_r3 = st.columns([2.0, 1.0, 1.0, 1.0])
        with ro_r3[0]:
            st.text_input(
                "معادلة الحمل التصميمي الأقصى المستخدمة (Ultimate Load Equation)",
                value=ult_eq_ro,
                disabled=True,
                key=f"m8_ro_ult_eq_{active_raft_name}",
            )
        with ro_r3[1]:
            st.text_input(
                "الحمل التشغيلي W_working (t/m²)",
                value=f"{w_work_ro:.3f}",
                disabled=True,
                key=f"m8_ro_ww_{active_raft_name}",
            )
        with ro_r3[2]:
            st.text_input(
                "الحمل الأقصى النهائي Wu (t/m²)",
                value=f"{w_ult_ro:.3f}",
                disabled=True,
                key=f"m8_ro_wu_{active_raft_name}",
            )
        with ro_r3[3]:
            st.text_input(
                "معامل الأمان المستخدم سابقاً",
                value=f"{prev_sf:.2f}",
                disabled=True,
                key=f"m8_ro_prev_sf_{active_raft_name}",
                help="يُكتب تلقائياً 1.0 إذا لم يكن هناك معامل أمان مسجل في الموديول المصدر.",
            )

        st.caption(f"📐 **طريقة حساب الأحمال الإجمالية في الملف المصدر:** {load_method_ro}")

        # 2- Column Reactions Table as a nested collapsible accordion (يبدأ مطوياً داخل القسم الأول بدون تداخل expanders)
        col_tbl_rows = []
        for c, sw_w_i, pw_t, pu_t in zip(columns, col_sw_w, col_pw_tot, col_pu_tot):
            col_tbl_rows.append({
                "العمود (Col)": f"{c['id']} ({c.get('model_mark', 'C1')})",
                "الإحداثيات (X, Y) [m]": f"({c['center_x']:.2f}, {c['center_y']:.2f})",
                "القطاع المعمم b×t [m]": f"{c['b_m']:.2f} × {c['t_m']:.2f} ({int(round(c['b_cm']))}×{int(round(c['t_cm']))} cm)",
                "رد فعل الدور Pw (1F) [ton]": f"{c['reaction_working_1f']:.2f}",
                "رد فعل الدور Pu (1F) [ton]": f"{c['reaction_ultimate_1f']:.2f}",
                "الوزن الذاتي للعمود W_col [ton]": f"{sw_w_i:.2f}",
                f"الإجمالي التشغيلي Total Pw ({live_n_floors}F) [ton]": f"{pw_t:.2f}",
                f"الإجمالي الأقصى Total Pu ({live_n_floors}F) [ton]": f"{pu_t:.2f}",
            })
        col_tbl_rows.append({
            "العمود (Col)": f"الإجمالي ({len(columns)} عمود)",
            "الإحداثيات (X, Y) [m]": "—",
            "القطاع المعمم b×t [m]": "—",
            "رد فعل الدور Pw (1F) [ton]": f"{sum(c['reaction_working_1f'] for c in columns):.2f}",
            "رد فعل الدور Pu (1F) [ton]": f"{sum(c['reaction_ultimate_1f'] for c in columns):.2f}",
            "الوزن الذاتي للعمود W_col [ton]": f"{sum(col_sw_w):.2f}",
            f"الإجمالي التشغيلي Total Pw ({live_n_floors}F) [ton]": f"{sum(col_pw_tot):.2f}",
            f"الإجمالي الأقصى Total Pu ({live_n_floors}F) [ton]": f"{sum(col_pu_tot):.2f}",
        })
        _reac_tbl_html = get_styled_table_html(pd.DataFrame(col_tbl_rows))
        _reac_summary_lbl = f"🏛️ جدول ردود الأفعال النهائية للأعمدة ({len(columns)} عمود — {live_n_floors} أدوار + الوزن الذاتي للأعمدة)"
        _reac_accordion_html = f"""
        <details dir="ltr" style="direction: ltr; text-align: left; margin-top: 10px;
                    background: rgba(15, 23, 42, 0.35); border: 1px solid #cbd5e1;
                    border-radius: 8px; padding: 0;">
            <summary style="cursor: pointer; direction: ltr; text-align: left;
                            background: #ffffff; color: #000000; -webkit-text-fill-color: #000000;
                            font-size: 15.75px; font-weight: 800; line-height: 1.35;
                            padding: 8px 14px; border-radius: 8px; outline: none;">
                <span style="color: #000000 !important; -webkit-text-fill-color: #000000 !important; font-weight: 800;">
                    {_reac_summary_lbl}
                </span>
            </summary>
            <div dir="rtl" style="direction: rtl; text-align: right; padding: 10px 14px 12px 14px;">
                {_reac_tbl_html}
                <div style="color: #94a3b8; font-size: 12px; font-weight: 600; margin-top: 6px; line-height: 1.6;">
                    ⚖️ قاعدة هندسية: تُستخدم <b>ردود الأفعال الفعلية لكل عمود قبل التعميم</b> مضافاً إليها <b>الوزن الذاتي لكل عمود</b>
                    (W_col = b × t × N × H × 2.50، وبعامل أحمال ميتة 1.4 في الحالة القصوى) للحفاظ التام على اتزان المبنى ومركز ثقله (C.G)،
                    بينما تُستخدم <b>قطاعات الأعمدة المعممة بعد النمذجة (b × t)</b> في الرسم ومحيط الاختراق.
                </div>
            </div>
        </details>
        """
        if hasattr(st, "html"):
            st.html(_reac_accordion_html)
        else:
            st.markdown(_reac_accordion_html, unsafe_allow_html=True)

    # ═════════════════════════════════════════════════════════════════════════
    # الفاصل البصري العريض بلون زاهٍ فاتح (#38BDF8 بسمك 5px)
    # ═════════════════════════════════════════════════════════════════════════
    st.markdown(
        """
        <div style="width: 100%; height: 5px; background: linear-gradient(90deg, #0284c7 0%, #38BDF8 50%, #0284c7 100%);
                    border-radius: 4px; margin: 20px 0 20px 0; box-shadow: 0 0 14px rgba(56, 189, 248, 0.70);"></div>
        """,
        unsafe_allow_html=True,
    )

    # Scoped styling: guaranteed single-line alignment per Edge row + highlighted Cantilever column (+ / - steppers)
    st.markdown(
        """
        <style>
        div[class*="st-key-m8_edges_table_wrap"] [data-testid="stHorizontalBlock"] {
            flex-wrap: nowrap !important;
            align-items: center !important;
            gap: 0.35rem !important;
            margin-bottom: 3px !important;
        }
        div[class*="st-key-m8_edges_table_wrap"] [data-testid="stColumn"] {
            min-width: 0 !important;
            display: flex !important;
            align-items: center !important;
        }
        div[class*="st-key-m8_edges_table_wrap"] [data-testid="stColumn"] > div,
        div[class*="st-key-m8_edges_table_wrap"] [data-testid="stMarkdownContainer"],
        div[class*="st-key-m8_edges_table_wrap"] [data-testid="stMarkdownContainer"] p {
            width: 100% !important;
            margin: 0 !important;
            padding: 0 !important;
        }
        div[class*="st-key-m8_edge_off_"] {
            width: 100% !important;
            margin: 0 !important;
            padding: 0 !important;
        }
        [data-testid="stMainBlockContainer"] div[class*="st-key-m8_edge_off_"] label,
        [data-testid="stMainBlockContainer"] div[class*="st-key-m8_edge_off_"] label *,
        [data-testid="stMainBlockContainer"] div[class*="st-key-m8_edge_off_"] [data-testid="stWidgetLabel"],
        [data-testid="stMainBlockContainer"] div[class*="st-key-m8_edge_off_"] [data-testid="stWidgetLabel"] * {
            display: none !important;
            height: 0px !important;
            min-height: 0px !important;
            margin: 0px !important;
            padding: 0px !important;
            overflow: hidden !important;
        }
        div[class*="st-key-m8_edge_off_"] [data-testid="stNumberInputContainer"],
        div[class*="st-key-m8_edge_off_"] div[data-baseweb="input"] {
            background: linear-gradient(135deg, #064e3b 0%, #065f46 100%) !important;
            border: 2px solid #34d399 !important;
            border-radius: 7px !important;
            height: 36px !important;
            min-height: 36px !important;
            box-shadow: 0 0 8px rgba(52, 211, 153, 0.25) !important;
        }
        div[class*="st-key-m8_edge_off_"] input {
            color: #fef08a !important;
            font-weight: 900 !important;
            font-size: 14px !important;
            height: 32px !important;
            min-height: 32px !important;
            line-height: 32px !important;
            text-align: center !important;
            background: transparent !important;
            padding: 0 4px !important;
        }
        div[class*="st-key-m8_edge_off_"] button[data-testid="stNumberInputStepUp"],
        div[class*="st-key-m8_edge_off_"] button[data-testid="stNumberInputStepDown"] {
            background-color: #047857 !important;
            color: #ffffff !important;
            border-color: #34d399 !important;
            height: 32px !important;
            min-height: 32px !important;
            width: 28px !important;
            font-weight: 900 !important;
        }
        div[class*="st-key-m8_edge_off_"] button[data-testid="stNumberInputStepUp"]:hover,
        div[class*="st-key-m8_edge_off_"] button[data-testid="stNumberInputStepDown"]:hover {
            background-color: #10b981 !important;
            color: #052e16 !important;
        }
        .m8-edge-hdr {
            background: linear-gradient(135deg, #0f172a 0%, #1e293b 100%);
            border: 1px solid #334155;
            border-radius: 7px;
            height: 36px;
            line-height: 34px;
            padding: 0 8px;
            text-align: center;
            color: #e2e8f0;
            font-weight: 800;
            font-size: 12.5px;
            white-space: nowrap;
            overflow: hidden;
            text-overflow: ellipsis;
            width: 100%;
            box-sizing: border-box;
        }
        .m8-edge-hdr-cant {
            background: linear-gradient(135deg, #065f46 0%, #047857 100%);
            border: 2px solid #34d399;
            border-radius: 7px;
            height: 36px;
            line-height: 32px;
            padding: 0 8px;
            text-align: center;
            color: #fef08a;
            font-weight: 900;
            font-size: 12.5px;
            white-space: nowrap;
            overflow: hidden;
            text-overflow: ellipsis;
            width: 100%;
            box-sizing: border-box;
            box-shadow: 0 0 8px rgba(52, 211, 153, 0.28);
        }
        .m8-edge-cell {
            background: rgba(15, 23, 42, 0.82);
            border: 1px solid #1e293b;
            border-radius: 7px;
            height: 36px;
            line-height: 34px;
            padding: 0 8px;
            text-align: center;
            color: #f1f5f9;
            font-weight: 700;
            font-size: 12.5px;
            white-space: nowrap;
            overflow: hidden;
            text-overflow: ellipsis;
            width: 100%;
            box-sizing: border-box;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )

    # ═════════════════════════════════════════════════════════════════════════
    # القسم الثاني: مدخلات خاصة بالاساسات و الادوار ومعاملات التصميم
    # ═════════════════════════════════════════════════════════════════════════
    btn_est_t = False
    btn_save_soil_raft = False
    btn_run_design_form = False
    btn_run_design_bottom = False

    with st.expander("🏗️ مدخلات خاصة بالاساسات و الادوار ومعاملات التصميم", expanded=False):
        # ── مدخلات الأدوار ومعاملات التصميم ──────────────────────────────────
        st.markdown("##### 🏢 الأدوار ومعاملات التصميم (عدد الأدوار + ارتفاع الدور لحساب الوزن الذاتي للأعمدة + معامل التضخيم)")
        bi_c1, bi_c2, bi_c3 = st.columns(3)
        with bi_c1:
            n_floors = st.number_input(
                "عدد الأدوار (Number of Floors)",
                min_value=1, max_value=60, step=1,
                value=int(state.get("n_floors", 5)),
                key=_nf_key,
                help="يُضرب في ردود الأفعال الفعلية للدور الواحد المستوردة من ملف السقف المصدر.",
            )
        with bi_c2:
            floor_height_m = st.number_input(
                "ارتفاع الدور (Floor Height) [متر]",
                min_value=2.00, max_value=8.00, step=0.10, format="%.2f",
                value=float(state.get("floor_height_m", 3.00)),
                key=_fh_key,
                help="يُستخدم لحساب الوزن الذاتي لكل عمود: W_col = b × t × N_floors × H_floor × γc (حيث γc = 2.50 t/m³) وإضافته لردود الأفعال.",
            )
        with bi_c3:
            load_amp_factor = st.number_input(
                "معامل أمان إضافي للأحمال (Load Amplification Factor)",
                min_value=0.50, max_value=2.00, step=0.05, format="%.2f",
                value=float(state.get("load_amp_factor", 1.00)),
                key=_la_key,
                help="معامل تضخيم موحد يُضرب في ردود أفعال كافة الأعمدة دون الإخلال باتزان المبنى أو مركز ثقله C.G (الافتراضي 1.00).",
            )

        if prev_sf > 1.001:
            if load_amp_factor > 1.001:
                eff_tot_sf = prev_sf * load_amp_factor
                st.warning(
                    f"⚠️ **تنبيه مضاعفة التضخيم:** ردود الأفعال المستوردة من **{linked_mod}** "
                    f"مضروبة بالفعل في معامل أمان سابق = **{prev_sf:.2f}**، وبإضافة معامل تضخيم إضافي = **{load_amp_factor:.2f}** "
                    f"يصبح إجمالي التضخيم الكلي على أحمال البلاطة = **{eff_tot_sf:.2f}**! تأكد من عدم مضاعفة التضخيم دون قصد."
                )
            else:
                st.info(
                    f"ℹ️ **ملاحظة هندسية:** معامل الأمان المستخدم سابقاً في التصميم هو **{prev_sf:.2f}** "
                    f"(مُضمَّن بالفعل في ردود أفعال الدور الواحد). يُنصح بترك معامل الأمان الإضافي عند **1.00** لتجنب مضاعفة التضخيم."
                )

        if (
            int(n_floors) != int(state.get("n_floors", 5))
            or abs(float(floor_height_m) - float(state.get("floor_height_m", 3.0))) > 1e-6
            or abs(float(load_amp_factor) - float(state.get("load_amp_factor", 1.0))) > 1e-6
        ):
            state["n_floors"] = int(n_floors)
            state["floor_height_m"] = float(floor_height_m)
            state["load_amp_factor"] = float(load_amp_factor)
            _persist_m8_state(state, db=db)

        st.markdown("<hr style='border-color:#1e293b; margin: 12px 0;'/>", unsafe_allow_html=True)

        # ── 1) Soil & Geotechnical Data + 2) Raft Properties & Rebar (inside st.form) ──
        with st.form(f"m8_raft_design_form_{active_raft_name}", clear_on_submit=False):
            # 🌍 1. بيانات التربة والأساسات
            st.markdown("##### 🌍 1. بيانات التربة والأساسات (إجهاد التربة بـ kg/cm² — ECP 201 / ECP 203)")
            s_r1 = st.columns(4)
            with s_r1[0]:
                _q_all_kgcm2_default = round(float(state.get("q_all_tm2", 15.0)) / 10.0, 2)
                q_all_kgcm2 = st.number_input(
                    "قدرة تحمل التربة المسموح بها q_all (kg/cm²)",
                    min_value=0.30, max_value=12.00, step=0.05, format="%.2f",
                    value=float(min(max(_q_all_kgcm2_default, 0.30), 12.00)),
                    help="تُدخل بوحدة kg/cm² ويتم التحويل الداخلي الدقيق إلى t/m² (1 kg/cm² = 10 t/m²).",
                )
                q_all_tm2 = float(q_all_kgcm2) * 10.0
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
                    help="طبقاً للمعادلة التقريبية (Bowles): Ks ≈ 1000 × q_all (kg/cm²) بوحدة t/m³.",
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
                    "أحمال قصة الردم (حوائط طوب أسمنتي + دكة عادية 10 سم + دكة مسلحة 15 سم + تشطيبات) [t/m²]",
                    min_value=0.00, max_value=4.00, step=0.05, format="%.2f",
                    value=float(state.get("q_plinth_tm2", DEFAULT_PLINTH_LOAD_TM2)),
                    help=(
                        "القيمة الافتراضية التقديرية طبقاً للكود المصري = 1.05 t/m² "
                        "(تشمل: 0.22 t/m² دكة خرسانة عادية سمك 10 سم + 0.375 t/m² دكة خرسانة مسلحة سمك 15 سم "
                        "+ 0.30 t/m² حوائط طوب أسمنتي مكافئة + 0.15 t/m² تشطيبات). "
                        "ويقوم البرنامج تلقائياً بإضافة وزن الردم الترابي من المعادلة: (Df - t_raft) × γ_soil."
                    ),
                )

            st.markdown("<hr style='border-color:#1e293b; margin: 12px 0;'/>", unsafe_allow_html=True)

            # 🧱 2. خصائص اللبشة المسلحة والتسليح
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

            st.markdown("<div style='height: 8px;'></div>", unsafe_allow_html=True)
            f_act1, f_act2 = st.columns([1.2, 2.0])
            with f_act1:
                btn_save_soil_raft = st.form_submit_button(
                    "💾 اعتماد مدخلات التربة واللبشة",
                    use_container_width=True,
                )
            with f_act2:
                btn_run_design_form = st.form_submit_button(
                    "🚀 حساب وتصميم اللبشة المسلحة",
                    type="primary",
                    use_container_width=True,
                )

    # ═════════════════════════════════════════════════════════════════════════
    # القسم الثالث المستقل: 🗺️ المسقط الأفقي المبدئي لللبشة وردود الأفعال
    # ═════════════════════════════════════════════════════════════════════════
    live_rc_poly = offset_polygon_per_edge(base_geom["vertices"], cur_offsets)
    with st.expander("🗺️ المسقط الأفقي المبدئي لللبشة وردود الأفعال", expanded=False):
        fig_prev = plot_raft_input_preview(payload, base_geom, cur_offsets, col_pw_tot, live_rc_poly)
        _render_fig(fig_prev, viewer_h=680, dpi=190)

        st.markdown("<div style='height: 8px;'></div>", unsafe_allow_html=True)
        st.markdown(
            f"##### 📐 تحديد الرفرفة بنظام الأضلاع المرقمة (Per-Edge Offset — {n_edges} أضلاع خارجية) | أدخل `0.00` في حالة وجود جار"
        )
        st.caption("⚡ أي تعديل في عمود **الرفرفة الصافية (م)** باستخدام أزرار **+ / -** أو الكتابة ينعكس فوراً على المسقط الأفقي أعلاه.")

        _edge_col_spec = [0.85, 1.20, 1.05, 1.55, 1.35]
        with st.container(key="m8_edges_table_wrap"):
            # Single-Line Header Row (Zero 3-dot menus — highlighted Cantilever column!)
            h_cols = st.columns(_edge_col_spec, vertical_alignment="center", gap="small")
            with h_cols[0]:
                st.markdown('<div class="m8-edge-hdr">رقم الضلع</div>', unsafe_allow_html=True)
            with h_cols[1]:
                st.markdown('<div class="m8-edge-hdr">الاتجاه</div>', unsafe_allow_html=True)
            with h_cols[2]:
                st.markdown('<div class="m8-edge-hdr">طول الضلع (م)</div>', unsafe_allow_html=True)
            with h_cols[3]:
                st.markdown('<div class="m8-edge-hdr-cant">✏️ الرفرفة الصافية (م) [ - / + ]</div>', unsafe_allow_html=True)
            with h_cols[4]:
                st.markdown('<div class="m8-edge-hdr">الحالة</div>', unsafe_allow_html=True)

            # Single-Line Interactive Rows (one strict horizontal line per Edge)
            for i, e in enumerate(base_edges):
                wk = edge_wkeys[i]
                val_i = float(cur_offsets[i])
                is_neigh = val_i <= 1e-4
                r_cols = st.columns(_edge_col_spec, vertical_alignment="center", gap="small")
                with r_cols[0]:
                    st.markdown(
                        f'<div class="m8-edge-cell" style="color:#38bdf8; font-weight:900;">{e["edge_name"]}</div>',
                        unsafe_allow_html=True,
                    )
                with r_cols[1]:
                    st.markdown(f'<div class="m8-edge-cell">{e["orientation"]}</div>', unsafe_allow_html=True)
                with r_cols[2]:
                    st.markdown(
                        f'<div class="m8-edge-cell" dir="ltr">{e["length_m"]:.2f} m</div>',
                        unsafe_allow_html=True,
                    )
                with r_cols[3]:
                    st.number_input(
                        " ",
                        min_value=0.00,
                        max_value=4.00,
                        step=0.05,
                        format="%.2f",
                        value=val_i,
                        key=wk,
                        label_visibility="collapsed",
                    )
                with r_cols[4]:
                    if is_neigh:
                        st.markdown(
                            '<div class="m8-edge-cell" style="background:rgba(127,29,29,0.55); border-color:#ef4444; color:#fca5a5; font-weight:900;">'
                            '🧱 حد جار (0.00)</div>',
                            unsafe_allow_html=True,
                        )
                    else:
                        st.markdown(
                            '<div class="m8-edge-cell" style="background:rgba(6,78,59,0.50); border-color:#22c55e; color:#86efac; font-weight:900;">'
                            '✅ رفرفة حرة</div>',
                            unsafe_allow_html=True,
                        )

        # Quick helper controls directly under the Per-Edge table (instant update!)
        st.markdown("<div style='height: 6px;'></div>", unsafe_allow_html=True)
        off_c1, off_c2, off_c3 = st.columns([1.1, 1.4, 1.7])
        with off_c1:
            uni_val = st.number_input(
                "قيمة الرفرفة الموحدة (م)",
                min_value=0.0, max_value=3.0, step=0.05, format="%.2f",
                value=float(state.get("uniform_offset_m", 0.60)),
                key=f"m8_uni_off_{active_raft_name}",
            )
        with off_c2:
            st.markdown("<div style='height: 26px;'></div>", unsafe_allow_html=True)
            if st.button("📐 تطبيق قيمة موحدة على الكل", use_container_width=True, key="m8_btn_apply_uni_live"):
                state["uniform_offset_m"] = float(uni_val)
                state["edge_offsets"] = [round(float(uni_val), 2)] * n_edges
                _persist_m8_state(state, db=db)
                st.session_state["_m8_edge_ver"] = edge_ver + 1
                st.toast(f"✅ تم تطبيق رفرفة موحدة = {uni_val:.2f} م على جميع الأضلاع ({n_edges} أضلاع).")
                st.rerun()
        with off_c3:
            st.markdown("<div style='height: 26px;'></div>", unsafe_allow_html=True)
            if st.button("⚖️ موازنة اللامركزية تلقائياً (Auto-Balance)", use_container_width=True, key="m8_btn_auto_bal_live"):
                bal_offs, bal_info = auto_balance_raft_offsets(
                    base_geom["vertices"], cur_offsets, columns, col_pw_tot
                )
                state["edge_offsets"] = bal_offs
                _persist_m8_state(state, db=db)
                st.session_state["_m8_edge_ver"] = edge_ver + 1
                st.toast(
                    f"⚖️ تمت موازنة اللامركزية تلقائياً! (ex = {bal_info['ex']:+.3f} م، ey = {bal_info['ey']:+.3f} م) "
                    "مع الحفاظ التام على حدود الجار (0.00 م)."
                )
                st.rerun()

    st.markdown("<div style='height: 10px;'></div>", unsafe_allow_html=True)
    btn_run_design_bottom = st.button(
        "🚀 حساب وتصميم اللبشة المسلحة",
        type="primary",
        use_container_width=True,
        key="m8_btn_run_design_bottom",
    )

    # ── HANDLE FORM & DESIGN SUBMIT ACTIONS ──────────────────────────────────
    if btn_est_t or btn_save_soil_raft or btn_run_design_form or btn_run_design_bottom:
        new_offsets = list(cur_offsets)

        if btn_est_t or btn_save_soil_raft or btn_run_design_form:
            # Capture submitted form values into state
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

        if btn_save_soil_raft:
            _persist_m8_state(state, db=db)
            st.toast("✅ تم اعتماد وحفظ مدخلات التربة واللبشة المسلحة بنجاح.")

        elif btn_est_t:
            trial_poly = offset_polygon_per_edge(base_geom["vertices"], new_offsets)
            fcu_m = fcu_to_mpa(state["fcu_val"], state["strength_unit"])
            avg_d = 0.5 * (int(state["bot_mesh_dia"]) + int(state["top_mesh_dia"]))
            est_t = estimate_safe_raft_thickness(columns, col_pu_tot, trial_poly, float(state["cover_cm"]), avg_d, fcu_m)
            state["t_raft_m"] = est_t
            _persist_m8_state(state, db=db)
            st.toast(f"🛡️ التخانة المبدئية الآمنة للاختراق طبقاً للكود المصري ECP 203 هي: {est_t:.2f} م ({est_t*100:.0f} سم).")
            st.rerun()

        elif btn_run_design_form or btn_run_design_bottom:
            _persist_m8_state(state, db=db)
            with st.spinner("⏳ جاري تشغيل تحليل العناصر المحددة (FEM - Winkler Springs) وتصميم اللبشة المسلحة طبقاً للكود المصري ECP 203..."):
                slab_ov = {
                    "ts_m": ts_m_ro,
                    "n_floors": int(n_floors),
                    "floor_height_m": float(floor_height_m),
                    "sdl_tm2": sdl_ro,
                    "ll_tm2": ll_ro,
                    "wall_load_tm2": wall_ro,
                    "fcu_kgcm2": fcu_ro,
                    "fy_kgcm2": fy_ro,
                    "prev_safety_factor": prev_sf,
                    "load_amp_factor": float(load_amp_factor),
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

    q_ok = design_res["fem_bearing_safe"]
    q_lbl_ar = "صافي" if design_res["raft_inputs"]["q_all_is_net"] else "كلي"
    p_ok = design_res["all_punching_safe"]

    kpi_cards_html = "".join([
        _kpi_card_html(
            f"أقصى إجهاد تربة FEM ({q_lbl_ar})",
            f"{design_res['fem_q_check_tm2']/10.0:.2f} kg/cm²",
            f"{'آمن ✅' if q_ok else 'غير آمن ❌'} (المسموح {design_res['raft_inputs']['q_all_tm2']/10.0:.2f} kg/cm²)",
            accent="#22c55e" if q_ok else "#ef4444",
        ),
        _kpi_card_html(
            "أقصى هبوط وتفاضلي (Settlement)",
            f"{fem_s['w_max_mm']:.1f} mm",
            f"هبوط تفاضلي ΔS = {fem_s['diff_settlement_mm']:.1f} mm",
            accent="#38bdf8" if fem_s["w_max_mm"] <= 50.0 else "#f59e0b",
        ),
        _kpi_card_html(
            "تحقيق الاختراق (Punching Shear)",
            f"{'آمن ✅' if p_ok else f'{n_unsafe_p} غير آمن ❌'}",
            f"أقصى نسبة استغلال = {max_p_ratio*100:.1f}%",
            accent="#22c55e" if p_ok else "#ef4444",
        ),
        _kpi_card_html(
            "اللامركزية (Eccentricity)",
            f"ex={rigid['ex_m']:+.2f}m",
            f"ey={rigid['ey_m']:+.2f}m | مساحة {boq['area_rc_m2']:.1f} m²",
            accent="#a78bfa",
        ),
        _kpi_card_html(
            "كميات الخرسانة المسلحة والحديد",
            f"{boq['vol_rc_m3']:.1f} m³",
            f"حديد {boq['total_steel_ton']:.2f} ton ({boq['steel_ratio_kg_m3']:.0f} kg/m³)",
            accent="#f59e0b",
        ),
    ])

    st.markdown(
        f'<div dir="rtl" style="display:grid;grid-template-columns:repeat(5,minmax(0,1fr));'
        f'gap:10px;align-items:stretch;width:100%;margin-top:4px;margin-bottom:10px;">'
        f'{kpi_cards_html}</div>',
        unsafe_allow_html=True,
    )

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
            f"**تفاصيل شبكة العناصر المحددة (Mindlin-Reissner MITC4 on Winkler Springs):** "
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

        st.markdown("##### 🌍 خرائط إجهادات التربة (kg/cm²) والهبوط الكلي والتفاضلي (mm):")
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
                "إجهاد القص الفعلي qu (kg/cm²)": f"{ow['qu_x_tm2']/10.0:.2f}",
                "إجهاد القص الفعلي qu (MPa)": f"{ow['qu_x_mpa']:.3f}",
                "المقاومة المسموحة qcu (kg/cm²)": f"{ow['qcu_tm2']/10.0:.2f}",
                "المقاومة المسموحة qcu (MPa)": f"{ow['qcu_mpa']:.3f}",
                "الحالة": "Safe ✅" if ow["safe_x"] else "Unsafe ❌",
            },
            {
                "الاتجاه": "اتجاه Y (Qy)",
                "أقصى قوة قص (t/m')": f"{ow['Qy_max_tm']:.2f}",
                "العمق الفعال d (m)": f"{ow['d_m']:.3f}",
                "إجهاد القص الفعلي qu (kg/cm²)": f"{ow['qu_y_tm2']/10.0:.2f}",
                "إجهاد القص الفعلي qu (MPa)": f"{ow['qu_y_mpa']:.3f}",
                "المقاومة المسموحة qcu (kg/cm²)": f"{ow['qcu_tm2']/10.0:.2f}",
                "المقاومة المسموحة qcu (MPa)": f"{ow['qcu_mpa']:.3f}",
                "الحالة": "Safe ✅" if ow["safe_y"] else "Unsafe ❌",
            },
        ])
        render_styled_table(ow_df)

        st.markdown("##### 3) مقارنة إجهادات التربة الكلية والصافية واللامركزية (FEM Winkler vs Rigid Method Check):")
        ob = design_res["overburden"]
        soil_cmp_df = pd.DataFrame([
            {
                "المعامل / التحقق": "الإجهاد الصافي على التربة q_net (kg/cm²)",
                "الطريقة التقليدية (Rigid Check)": f"Min = {rigid['q_net_min']/10.0:.2f} | Max = {rigid['q_net_max']/10.0:.2f}",
                "العناصر المحددة (FEM Winkler)": f"Min = {fem_s['q_net_min_tm2']/10.0:.2f} | Max = {fem_s['q_net_max_tm2']/10.0:.2f}",
                "الحد المسموح / المرجع": f"q_all = {rigid['q_all_tm2']/10.0:.2f} kg/cm² ({q_lbl_ar})",
                "الحالة": "Safe ✅" if (fem_s['q_net_max_tm2'] <= rigid['q_all_tm2'] if design_res['raft_inputs']['q_all_is_net'] else True) else "Unsafe ❌",
            },
            {
                "المعامل / التحقق": "الإجهاد الكلي على التربة q_gross (kg/cm²)",
                "الطريقة التقليدية (Rigid Check)": f"Min = {rigid['q_gross_min']/10.0:.2f} | Max = {rigid['q_gross_max']/10.0:.2f}",
                "العناصر المحددة (FEM Winkler)": f"Min = {fem_s['q_gross_min_tm2']/10.0:.2f} | Max = {fem_s['q_gross_max_tm2']/10.0:.2f}",
                "أحمال اللبشة والردم وقصة الردم": f"+{ob['q_uniform_gross_tm2']/10.0:.2f} kg/cm² (SW={ob['q_raft_sw_tm2']/10.0:.2f}, Soil={ob['q_backfill_soil_tm2']/10.0:.2f}, Plinth={ob['q_plinth_tm2']/10.0:.2f}, GWT=-{ob['u_water_tm2']/10.0:.2f})",
                "الحالة": "Safe ✅" if (design_res["fem_bearing_safe"] and not fem_s["has_uplift"]) else "Review ⚠️",
            },
            {
                "المعامل / التحقق": "اللامركزية (ex, ey) ومركز الثقل",
                "الطريقة التقليدية (Rigid Check)": f"ex = {rigid['ex_m']:+.3f} m | ey = {rigid['ey_m']:+.3f} m",
                "العناصر المحددة (FEM Winkler)": f"CG_Area=({rigid['xc_area']:.2f},{rigid['yc_area']:.2f}) vs CG_Loads=({rigid['xc_load']:.2f},{rigid['yc_load']:.2f})",
                "تحقق عدم حدوث شد أسفل اللبشة": "q_min ≥ 0.00 kg/cm²",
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
