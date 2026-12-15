"""
ECP 203 - Egyptian Code of Practice
Reinforced Concrete Engineering Dashboard
==========================================
Run with:  streamlit run app.py
Last Updated: 2026-09-06 (Module 9 Table Styling Refresh)
"""

import os
import sys
import subprocess
import shutil
import datetime
import re
import json

# Ensure root directory is always first in sys.path regardless of CMD working directory
app_dir = os.path.dirname(os.path.abspath(__file__))
if app_dir not in sys.path:
    sys.path.insert(0, app_dir)

import streamlit as st

st.set_page_config(
    page_title="ECP 203 - RC Engineering Dashboard",
    page_icon="🏗️",
    layout="wide",
    initial_sidebar_state="collapsed",
)

# ── Load / initialise persistent settings BEFORE any styling or module renders (Single Whistle Alert Active) ─
from modules.settings import (
    load_settings,
    reset_settings,
    save_settings,
    cfg_val,
    cfg_set,
    radio as S_radio,
    get_all_projects,
    get_active_project_name,
    get_active_project,
    set_active_project,
    create_project,
    rename_project,
    delete_project,
    duplicate_project,
    get_project_summary,
    get_safe_project_filename_prefix,
    export_project_json,
    export_all_projects_json,
    import_project_json,
    ALL_MODULES,
    get_project_enabled_modules,
    set_project_enabled_modules,
    # Module soft-delete / restore / creation validation
    check_module_dependencies,
    validate_new_project_module_selection,
    validate_batch_module_deletion,
    play_warning_sound,
    play_strong_whistle_siren,
    play_delete_confirmation_whistle,
    play_system_delete_blocked_sound,
    get_deleted_modules_trash,
    soft_delete_module,
    soft_delete_modules_batch,
    restore_module,
    # Aliases for backward compatibility
    get_all_profiles,
    get_active_profile_name,
    get_active_profile,
    set_active_profile,
    create_profile,
    rename_profile,
    delete_profile,
    duplicate_profile,
    get_profile_summary,
    get_safe_profile_filename_prefix,
    export_profile_json,
    export_all_profiles_json,
    import_profile_json,
)
load_settings()


# Module renderers are lazily imported at dispatch time to accelerate startup & Projects Manager.
from modules.floating_calculator import inject_floating_calculator
from modules.iframe_helper import render_html_iframe


# ── CSS Injection: Fixed Unified Typography (75% Compact Scale) ─────────────
st.markdown(
    """
    <style>
    @import url('https://fonts.googleapis.com/css2?family=Noto+Kufi+Arabic:wght@400;600;700;800;900&family=Reem+Kufi:wght@500;600;700;800&display=swap');

    :root {
        /* ═══════════════════════════════════════════════════════════════════════
           BALANCED COMFORTABLE TYPOGRAPHY (75% Compact Scale for Inputs & Outputs)
           ═══════════════════════════════════════════════════════════════════════ */
        --ecp-modules-base-font-size: 12px;
        --ecp-input-font-size: 14.25px;
        --ecp-output-font-size: 14.25px;

        /* Proportional Scales for Module Output Elements (75% Baseline) */
        --ecp-font-size-title: 18.75px;
        --ecp-font-size-h1: 18.75px;
        --ecp-font-size-h2: 16.5px;
        --ecp-font-size-h3: 15px;
        --ecp-font-size-body: 13.5px;
        --ecp-font-size-table-hdr: 13.5px;
        --ecp-font-size-table-cell: 12.75px;
        --ecp-font-size-small: 12px;
        --ecp-font-size-metric-val: 13.5px;
        --ecp-font-size-metric-lbl: 9.75px;
    }

    /* Global Base */
    html, body, [class*="css"] {
        font-family: "Segoe UI", Tahoma, Geneva, Verdana, sans-serif;
    }

    /* Zero-JS Instant Pure-CSS Green Loading Banner (O(1) attribute selector — zero :has() DOM scans) */
    body:not(.ecp-js-guard-v6) [data-testid="stApp"][data-test-script-state="running"]::after,
    body:not(.ecp-js-guard-v6) [data-testid="stApp"][data-test-script-state="initial"]::after {
        content: "🏃 جاري التحميل...";
        position: fixed;
        top: 48%;
        left: 50%;
        transform: translate(-50%, -50%);
        z-index: 9999998;
        background: linear-gradient(135deg, #064e3b 0%, #14532d 50%, #064e3b 100%);
        border: 2.5px solid #22c55e;
        border-radius: 20px;
        padding: 18px 36px;
        box-shadow: 0 0 50px rgba(34, 197, 94, 0.65), 0 20px 70px rgba(0, 0, 0, 0.95);
        font-family: 'Cairo', 'Tajawal', 'Segoe UI', Tahoma, sans-serif;
        font-size: 22px;
        font-weight: 900;
        color: #ffffff;
        text-shadow: 0 0 12px rgba(74, 222, 128, 0.75);
        direction: rtl;
        white-space: nowrap;
        pointer-events: none;
    }

    /* ═══════════════════════════════════════════════════════════════════════════
       DASHBOARD SHELL TYPOGRAPHY ISOLATION
       ═══════════════════════════════════════════════════════════════════════════ */
    
    [data-testid="stSidebar"] {
        background: linear-gradient(180deg, #1a2340 0%, #0d1726 100%);
    }
    
    /* Sidebar typography */
    [data-testid="stSidebar"],
    [data-testid="stSidebar"] *,
    [data-testid="stSidebar"] p,
    [data-testid="stSidebar"] span,
    [data-testid="stSidebar"] div,
    [data-testid="stSidebar"] label,
    [data-testid="stSidebar"] small {
        font-size: var(--ecp-modules-base-font-size) !important;
        color: #e0e6f0 !important;
        line-height: 1.35 !important;
    }

    /* Sidebar Headings */
    [data-testid="stSidebar"] h1,
    [data-testid="stSidebar"] h2,
    [data-testid="stSidebar"] h3,
    [data-testid="stSidebar"] h4 {
        font-size: calc(var(--ecp-modules-base-font-size) * 1.15) !important;
        font-weight: 700 !important;
        color: #ffffff !important;
    }

    /* ═══════════════════════════════════════════════════════════════════════════
       SIDEBAR DASHBOARD MODULE PANELS & GAPS
       ═══════════════════════════════════════════════════════════════════════════ */
    /* ═══════════════════════════════════════════════════════════════════════════
       MAXIMUM VERTICAL ELEVATION: LIFT SIDEBAR CONTENT TO THE VERY TOP
       ═══════════════════════════════════════════════════════════════════════════ */
    /* Lift sidebar content completely to the top */
    [data-testid="stSidebar"] section > div,
    [data-testid="stSidebar"] [data-testid="stSidebarContent"] {
        padding-top: 0.25rem !important;
        padding-left: 0.6rem !important;
        padding-right: 0.6rem !important;
    }

    [data-testid="stSidebar"] [data-testid="stSidebarHeader"] {
        padding-top: 0.2rem !important;
        padding-bottom: 0.2rem !important;
        min-height: 1.8rem !important;
        height: auto !important;
    }

    [data-testid="stSidebar"] [data-testid="stSidebarUserContent"] {
        padding-top: 0 !important;
        margin-top: 0 !important;
    }

    /* Remove any top margin on the first child element of user content */
    [data-testid="stSidebar"] [data-testid="stSidebarUserContent"] > div:first-child,
    [data-testid="stSidebar"] [data-testid="stSidebarContent"] > div:first-child {
        margin-top: 0 !important;
        padding-top: 0 !important;
    }

    /* Projects Button (بانيل العودة إلى قائمة المشاريع) */
    [data-testid="stSidebar"] div[class*="st-key-sb_btn_projects_mgr"],
    div[class*="st-key-sb_btn_projects_mgr"],
    .st-key-sb_btn_projects_mgr {
        margin-top: 0 !important;
        margin-bottom: 8px !important;
        width: 100% !important;
    }
    [data-testid="stSidebar"] div[class*="st-key-sb_btn_projects_mgr"] button,
    div[class*="st-key-sb_btn_projects_mgr"] button,
    .st-key-sb_btn_projects_mgr button,
    [data-testid="stSidebar"] .stButton > button[key="sb_btn_projects_mgr"],
    [data-testid="stSidebar"] button[data-testid="baseButton-secondary"],
    [data-testid="stSidebar"] button[data-testid="stBaseButton-secondary"] {
        min-height: 42px !important;
        padding: 6px 14px !important;
        font-size: 14.5px !important;
        font-weight: 900 !important;
        background: linear-gradient(135deg, #18181b 0%, #09090b 100%) !important;
        background-color: #18181b !important;
        border: 2px solid #ef4444 !important;
        border-radius: 10px !important;
        box-shadow: 0 4px 14px rgba(0, 0, 0, 0.65), 0 0 12px rgba(239, 68, 68, 0.25) !important;
        transition: all 0.20s ease-in-out !important;
        width: 100% !important;
        display: flex !important;
        justify-content: center !important;
        align-items: center !important;
        cursor: pointer !important;
    }
    [data-testid="stSidebar"] div[class*="st-key-sb_btn_projects_mgr"] button *,
    [data-testid="stSidebar"] div[class*="st-key-sb_btn_projects_mgr"] button p,
    [data-testid="stSidebar"] div[class*="st-key-sb_btn_projects_mgr"] button span,
    [data-testid="stSidebar"] div[class*="st-key-sb_btn_projects_mgr"] button div,
    div[class*="st-key-sb_btn_projects_mgr"] button *,
    div[class*="st-key-sb_btn_projects_mgr"] button p,
    div[class*="st-key-sb_btn_projects_mgr"] button span,
    .st-key-sb_btn_projects_mgr button *,
    .st-key-sb_btn_projects_mgr button p,
    .st-key-sb_btn_projects_mgr button span {
        color: #ff3344 !important;
        font-size: 14.5px !important;
        font-weight: 900 !important;
        text-shadow: 0 0 10px rgba(255, 51, 68, 0.50) !important;
        line-height: 1.4 !important;
    }
    [data-testid="stSidebar"] div[class*="st-key-sb_btn_projects_mgr"] button:hover,
    div[class*="st-key-sb_btn_projects_mgr"] button:hover,
    .st-key-sb_btn_projects_mgr button:hover {
        background: linear-gradient(135deg, #7f1d1d 0%, #991b1b 100%) !important;
        background-color: #991b1b !important;
        border-color: #ff4d5a !important;
        box-shadow: 0 0 20px rgba(239, 68, 68, 0.70) !important;
        transform: translateY(-1px) !important;
    }
    [data-testid="stSidebar"] div[class*="st-key-sb_btn_projects_mgr"] button:hover *,
    [data-testid="stSidebar"] div[class*="st-key-sb_btn_projects_mgr"] button:hover p,
    [data-testid="stSidebar"] div[class*="st-key-sb_btn_projects_mgr"] button:hover span,
    div[class*="st-key-sb_btn_projects_mgr"] button:hover *,
    div[class*="st-key-sb_btn_projects_mgr"] button:hover p,
    div[class*="st-key-sb_btn_projects_mgr"] button:hover span,
    .st-key-sb_btn_projects_mgr button:hover *,
    .st-key-sb_btn_projects_mgr button:hover p,
    .st-key-sb_btn_projects_mgr button:hover span {
        color: #ffffff !important;
        text-shadow: 0 0 12px rgba(255, 255, 255, 0.75) !important;
    }

    /* Radio Container (بانيل الموديولات) */
    [data-testid="stSidebar"] div[data-testid="stRadio"] {
        margin-top: 0 !important;
        padding-top: 0 !important;
    }

    /* Hide default radio widget label */
    [data-testid="stSidebar"] div[data-testid="stRadio"] > label[data-testid="stWidgetLabel"] {
        display: none !important;
    }

    /* Container Box for all module panels: Distinct enclosing box with contrasting background */
    [data-testid="stSidebar"] [data-testid="stRadioGroup"],
    [data-testid="stSidebar"] div[data-testid="stRadio"] div[role="radiogroup"],
    [data-testid="stSidebar"] div[role="radiogroup"] {
        display: flex !important;
        flex-direction: column !important;
        gap: 7px !important; /* فراغ Gap واضح ومنسق لفصل الموديولات عن بعض */
        width: 100% !important;
        padding: 8px !important;
        background: #0f172a !important; /* بوكس حاضن بخلفية مختلفة ومتباينة عن شاشة الداشبورد */
        border: 1.5px solid rgba(56, 189, 248, 0.30) !important;
        border-radius: 12px !important;
        box-shadow: inset 0 2px 6px rgba(0, 0, 0, 0.6), 0 4px 14px rgba(0, 0, 0, 0.3) !important;
    }

    /* Base Module Item Panel / Box: General layout */
    [data-testid="stSidebar"] [data-testid="stRadioGroup"] > div,
    [data-testid="stSidebar"] [data-testid="stRadioGroup"] > label,
    [data-testid="stSidebar"] div[data-testid="stRadio"] div[role="radiogroup"] > div,
    [data-testid="stSidebar"] div[data-testid="stRadio"] div[role="radiogroup"] > label,
    [data-testid="stSidebar"] div[role="radiogroup"] > div,
    [data-testid="stSidebar"] div[role="radiogroup"] > label {
        border-radius: 9px !important;
        padding: 9px 12px !important;
        margin: 0 !important;
        width: 100% !important;
        box-sizing: border-box !important;
        box-shadow: 0 2px 6px rgba(0, 0, 0, 0.45), inset 0 1px 0 rgba(255, 255, 255, 0.08) !important;
        transition: all 0.20s cubic-bezier(0.4, 0, 0.2, 1) !important;
        cursor: pointer !important;
        display: flex !important;
        align-items: center !important;
        position: relative !important;
        overflow: hidden !important;
    }

    /* Inner label inside direct div: ensure it fills the container cleanly */
    [data-testid="stSidebar"] [data-testid="stRadioGroup"] > div > label,
    [data-testid="stSidebar"] [data-testid="stRadioGroup"] label[data-testid="stRadioOption"],
    [data-testid="stSidebar"] div[role="radiogroup"] > div > label {
        width: 100% !important;
        background: transparent !important;
        border: none !important;
        box-shadow: none !important;
        padding: 0 !important;
        margin: 0 !important;
        cursor: pointer !important;
    }

    /* ── Odd Modules (1, 3, 5, 7, 9, 11, 13) — Deep Slate-Cyan Theme ── */
    [data-testid="stSidebar"] [data-testid="stRadioGroup"] > div:nth-child(odd),
    [data-testid="stSidebar"] [data-testid="stRadioGroup"] > label:nth-child(odd),
    [data-testid="stSidebar"] div[data-testid="stRadio"] div[role="radiogroup"] > div:nth-child(odd),
    [data-testid="stSidebar"] div[role="radiogroup"] > div:nth-child(odd),
    [data-testid="stSidebar"] div[role="radiogroup"] > label:nth-child(odd) {
        background: linear-gradient(135deg, #101c33 0%, #1a2a47 100%) !important;
        border: 1.5px solid rgba(56, 189, 248, 0.40) !important;
        border-right: 6px solid #38bdf8 !important;
    }
    [data-testid="stSidebar"] [data-testid="stRadioGroup"] > div:nth-child(odd) div[data-testid="stMarkdownContainer"] p,
    [data-testid="stSidebar"] [data-testid="stRadioGroup"] > div:nth-child(odd) label span,
    [data-testid="stSidebar"] [data-testid="stRadioGroup"] > div:nth-child(odd) span,
    [data-testid="stSidebar"] [data-testid="stRadioGroup"] > label:nth-child(odd) div[data-testid="stMarkdownContainer"] p,
    [data-testid="stSidebar"] [data-testid="stRadioGroup"] > label:nth-child(odd) label span {
        color: #bae6fd !important; /* Soft sky cyan */
    }
    [data-testid="stSidebar"] [data-testid="stRadioGroup"] > div:nth-child(odd):hover,
    [data-testid="stSidebar"] [data-testid="stRadioGroup"] > label:nth-child(odd):hover {
        background: linear-gradient(135deg, #172a4d 0%, #223a63 100%) !important;
        border-color: #38bdf8 !important;
        border-right-color: #7dd3fc !important;
        transform: translateY(-1.2px) !important;
    }

    /* ── Even Modules (2, 4, 6, 8, 10, 12, 14) — Deep Indigo-Purple Theme ── */
    [data-testid="stSidebar"] [data-testid="stRadioGroup"] > div:nth-child(even),
    [data-testid="stSidebar"] [data-testid="stRadioGroup"] > label:nth-child(even),
    [data-testid="stSidebar"] div[data-testid="stRadio"] div[role="radiogroup"] > div:nth-child(even),
    [data-testid="stSidebar"] div[role="radiogroup"] > div:nth-child(even),
    [data-testid="stSidebar"] div[role="radiogroup"] > label:nth-child(even) {
        background: linear-gradient(135deg, #1d182e 0%, #29223f 100%) !important;
        border: 1.5px solid rgba(168, 85, 247, 0.40) !important;
        border-right: 6px solid #c084fc !important;
    }
    [data-testid="stSidebar"] [data-testid="stRadioGroup"] > div:nth-child(even) div[data-testid="stMarkdownContainer"] p,
    [data-testid="stSidebar"] [data-testid="stRadioGroup"] > div:nth-child(even) label span,
    [data-testid="stSidebar"] [data-testid="stRadioGroup"] > div:nth-child(even) span,
    [data-testid="stSidebar"] [data-testid="stRadioGroup"] > label:nth-child(even) div[data-testid="stMarkdownContainer"] p,
    [data-testid="stSidebar"] [data-testid="stRadioGroup"] > label:nth-child(even) label span {
        color: #f3e8ff !important; /* Soft violet white */
    }
    [data-testid="stSidebar"] [data-testid="stRadioGroup"] > div:nth-child(even):hover,
    [data-testid="stSidebar"] [data-testid="stRadioGroup"] > label:nth-child(even):hover {
        background: linear-gradient(135deg, #2a2243 0%, #392f5b 100%) !important;
        border-color: #c084fc !important;
        border-right-color: #d8b4fe !important;
        transform: translateY(-1.2px) !important;
    }

    /* Active / Selected Module Panel Box (Overrides odd/even styles when selected) */
    [data-testid="stSidebar"] [data-testid="stRadioGroup"] > div[data-selected="true"],
    [data-testid="stSidebar"] [data-testid="stRadioGroup"] > div:has([data-selected="true"]),
    [data-testid="stSidebar"] [data-testid="stRadioGroup"] > div:has(input:checked),
    [data-testid="stSidebar"] [data-testid="stRadioGroup"] > label:has(input:checked),
    [data-testid="stSidebar"] div[data-testid="stRadio"] div[role="radiogroup"] > div[data-selected="true"],
    [data-testid="stSidebar"] div[data-testid="stRadio"] div[role="radiogroup"] > div:has(input:checked),
    [data-testid="stSidebar"] div[role="radiogroup"] > div[data-selected="true"],
    [data-testid="stSidebar"] div[role="radiogroup"] > div:has(input:checked),
    [data-testid="stSidebar"] div[role="radiogroup"] > label:has(input:checked) {
        background: linear-gradient(135deg, #0284c7 0%, #0369a1 100%) !important;
        border: 2px solid #38bdf8 !important;
        border-right: 7px solid #ffffff !important;
        box-shadow: 0 0 18px rgba(56, 189, 248, 0.60), 0 3px 10px rgba(0, 0, 0, 0.5) !important;
    }
    [data-testid="stSidebar"] [data-testid="stRadioGroup"] > div[data-selected="true"] div[data-testid="stMarkdownContainer"] p,
    [data-testid="stSidebar"] [data-testid="stRadioGroup"] > div:has([data-selected="true"]) div[data-testid="stMarkdownContainer"] p,
    [data-testid="stSidebar"] [data-testid="stRadioGroup"] > div:has(input:checked) div[data-testid="stMarkdownContainer"] p,
    [data-testid="stSidebar"] [data-testid="stRadioGroup"] > label:has(input:checked) div[data-testid="stMarkdownContainer"] p,
    [data-testid="stSidebar"] [data-testid="stRadioGroup"] > div[data-selected="true"] span,
    [data-testid="stSidebar"] [data-testid="stRadioGroup"] > div:has(input:checked) span {
        color: #ffffff !important;
        font-weight: 800 !important;
        text-shadow: 0 1px 3px rgba(0, 0, 0, 0.8) !important;
    }

    /* Typography inside Panel */
    [data-testid="stSidebar"] [data-testid="stRadioGroup"] [data-testid="stRadioOption"],
    [data-testid="stSidebar"] [data-testid="stRadioGroup"] div[data-testid="stMarkdownContainer"] {
        width: 100% !important;
        flex: 1 1 auto !important;
    }

    [data-testid="stSidebar"] [data-testid="stRadioGroup"] div[data-testid="stMarkdownContainer"] p,
    [data-testid="stSidebar"] [data-testid="stRadioGroup"] [data-testid="stRadioOption"] span {
        font-size: 13.5px !important;
        font-weight: 700 !important;
        line-height: 1.4 !important;
        margin: 0 !important;
        word-break: break-word !important;
        overflow-wrap: break-word !important;
        unicode-bidi: plaintext !important;
    }

    /* Sidebar Buttons (Reset buttons) */
    [data-testid="stSidebar"] button,
    [data-testid="stSidebar"] button * {
        font-size: var(--ecp-modules-base-font-size) !important;
        font-weight: 600 !important;
    }

    /* Topbar / Header Chrome */
    [data-testid="stHeader"],
    [data-testid="stHeader"] * {
        font-size: var(--ecp-modules-base-font-size) !important;
    }

    /* ── Enlarged Dashboard Sidebar Toggle Arrows (>> Expand & << Collapse) ── */
    [data-testid="stHeader"] button[data-testid="stExpandSidebarButton"],
    button[data-testid="stExpandSidebarButton"],
    [data-testid="stSidebarCollapsedControl"] button,
    [data-testid="stSidebar"] [data-testid="stSidebarCollapseButton"] button {
        width: 26px !important;
        height: 26px !important;
        min-width: 26px !important;
        min-height: 26px !important;
        padding: 0 !important;
        border-radius: 7px !important;
        background: rgba(30, 58, 138, 0.35) !important;
        border: 1.5px solid rgba(96, 165, 250, 0.55) !important;
        box-shadow: 0 2px 8px rgba(0, 0, 0, 0.35) !important;
        display: inline-flex !important;
        align-items: center !important;
        justify-content: center !important;
        transition: transform 0.18s ease, background 0.18s ease, border-color 0.18s ease, box-shadow 0.18s ease !important;
        cursor: pointer !important;
    }
    [data-testid="stHeader"] button[data-testid="stExpandSidebarButton"]:hover,
    button[data-testid="stExpandSidebarButton"]:hover,
    [data-testid="stSidebarCollapsedControl"] button:hover,
    [data-testid="stSidebar"] [data-testid="stSidebarCollapseButton"] button:hover {
        background: rgba(37, 99, 235, 0.65) !important;
        border-color: #93c5fd !important;
        box-shadow: 0 4px 12px rgba(59, 130, 246, 0.5) !important;
        transform: scale(1.08) !important;
    }
    [data-testid="stHeader"] button[data-testid="stExpandSidebarButton"] span,
    [data-testid="stHeader"] button[data-testid="stExpandSidebarButton"] [data-testid="stIconMaterial"],
    button[data-testid="stExpandSidebarButton"] span,
    button[data-testid="stExpandSidebarButton"] [data-testid="stIconMaterial"],
    [data-testid="stSidebarCollapsedControl"] button span,
    [data-testid="stSidebarCollapsedControl"] [data-testid="stIconMaterial"],
    [data-testid="stSidebar"] [data-testid="stSidebarCollapseButton"] button span,
    [data-testid="stSidebar"] [data-testid="stSidebarCollapseButton"] [data-testid="stIconMaterial"] {
        font-size: 20px !important;
        line-height: 1 !important;
        width: 20px !important;
        height: 20px !important;
        display: inline-flex !important;
        align-items: center !important;
        justify-content: center !important;
        color: #93c5fd !important;
        font-weight: 700 !important;
    }
    [data-testid="stHeader"] button[data-testid="stExpandSidebarButton"] svg,
    button[data-testid="stExpandSidebarButton"] svg,
    [data-testid="stSidebarCollapsedControl"] button svg,
    [data-testid="stSidebar"] [data-testid="stSidebarCollapseButton"] button svg {
        width: 19px !important;
        height: 19px !important;
        color: #93c5fd !important;
        fill: currentColor !important;
    }
    [data-testid="stHeader"] button[data-testid="stExpandSidebarButton"]:hover span,
    [data-testid="stHeader"] button[data-testid="stExpandSidebarButton"]:hover [data-testid="stIconMaterial"],
    button[data-testid="stExpandSidebarButton"]:hover span,
    button[data-testid="stExpandSidebarButton"]:hover [data-testid="stIconMaterial"],
    [data-testid="stSidebarCollapsedControl"] button:hover span,
    [data-testid="stSidebar"] [data-testid="stSidebarCollapseButton"] button:hover span,
    [data-testid="stSidebar"] [data-testid="stSidebarCollapseButton"] button:hover [data-testid="stIconMaterial"],
    [data-testid="stHeader"] button[data-testid="stExpandSidebarButton"]:hover svg,
    button[data-testid="stExpandSidebarButton"]:hover svg,
    [data-testid="stSidebar"] [data-testid="stSidebarCollapseButton"] button:hover svg {
        color: #ffffff !important;
    }

    /* ═══════════════════════════════════════════════════════════════════════════
       1. FORM INPUT CONTROLS: LABELS, TITLES, & ENTERED NUMBERS
       ═══════════════════════════════════════════════════════════════════════════ */
    
    /* ═══════════════════════════════════════════════════════════════════════════
       INPUT GROUP SUB-HEADERS & FIELDSET TITLES (Standalone White Text Only)
       ═══════════════════════════════════════════════════════════════════════════ */
    [data-testid="stMainBlockContainer"] div[data-testid="element-container"]:not(:has([data-testid="stWidgetLabel"])) [data-testid="stMarkdownContainer"] p,
    [data-testid="stMainBlockContainer"] div[data-testid="element-container"]:not(:has([data-testid="stWidgetLabel"])) [data-testid="stMarkdownContainer"] strong,
    [data-testid="stMainBlockContainer"] div[data-testid="stExpander"] details > div > div:not(:has([data-testid="stWidgetLabel"])) [data-testid="stMarkdownContainer"] p,
    [data-testid="stMainBlockContainer"] div[data-testid="stExpander"] details > div > div:not(:has([data-testid="stWidgetLabel"])) [data-testid="stMarkdownContainer"] strong {
        font-size: calc(var(--ecp-input-font-size) * 1.08) !important;
        font-weight: 700 !important;
        line-height: 1.4 !important;
        color: #ffffff !important;
        display: block !important;
        margin-top: 14px !important;
        margin-bottom: 10px !important;
        padding-bottom: 2px !important;
    }

    [data-testid="stMainBlockContainer"] div[data-testid="element-container"]:not(:has([data-testid="stWidgetLabel"])):has([data-testid="stMarkdownContainer"] strong) {
        margin-top: 10px !important;
        margin-bottom: 8px !important;
    }

    /* First element inside an expander doesn't need excessive top margin */
    [data-testid="stMainBlockContainer"] div[data-testid="stExpander"] details > div > div:first-child:not(:has([data-testid="stWidgetLabel"])) [data-testid="stMarkdownContainer"] p,
    [data-testid="stMainBlockContainer"] div[data-testid="stExpander"] details > div > div:first-child:not(:has([data-testid="stWidgetLabel"])) [data-testid="stMarkdownContainer"] strong {
        margin-top: 4px !important;
    }

    /* ═══════════════════════════════════════════════════════════════════════════
       1. FORM INPUT LABELS (GUARANTEED VIBRANT YELLOW: #fde047 / #facc15)
       ═══════════════════════════════════════════════════════════════════════════ */
    [data-testid="stMainBlockContainer"] [data-testid="stWidgetLabel"],
    [data-testid="stMainBlockContainer"] [data-testid="stWidgetLabel"] *,
    [data-testid="stMainBlockContainer"] [data-testid="stWidgetLabel"] label,
    [data-testid="stMainBlockContainer"] [data-testid="stWidgetLabel"] p,
    [data-testid="stMainBlockContainer"] [data-testid="stWidgetLabel"] span,
    [data-testid="stMainBlockContainer"] [data-testid="stWidgetLabel"] div,
    [data-testid="stMainBlockContainer"] [data-testid="stWidgetLabel"] [data-testid="stMarkdownContainer"],
    [data-testid="stMainBlockContainer"] [data-testid="stWidgetLabel"] [data-testid="stMarkdownContainer"] *,
    [data-testid="stMainBlockContainer"] [data-testid="stWidgetLabel"] [data-testid="stMarkdownContainer"] p,
    [data-testid="stMainBlockContainer"] [data-testid="stWidgetLabel"] [data-testid="stMarkdownContainer"] span,
    [data-testid="stMainBlockContainer"] [data-testid="stWidgetLabel"] [data-testid="stMarkdownContainer"] strong,
    [data-testid="stMainBlockContainer"] label[data-testid="stWidgetLabel"] p,
    [data-testid="stMainBlockContainer"] label[data-testid="stWidgetLabel"] span,
    [data-testid="stMainBlockContainer"] .stNumberInput label,
    [data-testid="stMainBlockContainer"] .stNumberInput label *,
    [data-testid="stMainBlockContainer"] .stNumberInput [data-testid="stWidgetLabel"] *,
    [data-testid="stMainBlockContainer"] .stSelectbox label,
    [data-testid="stMainBlockContainer"] .stSelectbox label *,
    [data-testid="stMainBlockContainer"] .stSelectbox [data-testid="stWidgetLabel"] *,
    [data-testid="stMainBlockContainer"] .stTextInput label,
    [data-testid="stMainBlockContainer"] .stTextInput label *,
    [data-testid="stMainBlockContainer"] .stTextInput [data-testid="stWidgetLabel"] *,
    [data-testid="stMainBlockContainer"] .stTextArea label,
    [data-testid="stMainBlockContainer"] .stTextArea label *,
    [data-testid="stMainBlockContainer"] .stTextArea [data-testid="stWidgetLabel"] *,
    [data-testid="stMainBlockContainer"] .stRadio > label,
    [data-testid="stMainBlockContainer"] .stRadio > label *,
    [data-testid="stMainBlockContainer"] .stRadio [data-testid="stWidgetLabel"] *,
    [data-testid="stMainBlockContainer"] .stCheckbox > label,
    [data-testid="stMainBlockContainer"] .stCheckbox > label *,
    [data-testid="stMainBlockContainer"] .stCheckbox [data-testid="stWidgetLabel"] *,
    [data-testid="stMainBlockContainer"] .stSlider label,
    [data-testid="stMainBlockContainer"] .stSlider label *,
    [data-testid="stMainBlockContainer"] .stSlider [data-testid="stWidgetLabel"] *,
    [data-testid="stMainBlockContainer"] .stFileUploader label,
    [data-testid="stMainBlockContainer"] .stFileUploader label *,
    [data-testid="stMainBlockContainer"] .stMultiSelect label,
    [data-testid="stMainBlockContainer"] .stMultiSelect label * {
        font-size: var(--ecp-input-font-size) !important;
        font-weight: 700 !important;
        line-height: 1.25 !important;
        color: #fde047 !important; /* Elegant light yellow */
        margin-top: 0px !important;
        margin-bottom: 0px !important;
        display: inline-block !important;
    }

    /* Checkbox Label Flex Container (Preserve flex and prevent box/text overlap) */
    [data-testid="stMainBlockContainer"] .stCheckbox > label {
        display: inline-flex !important;
        align-items: center !important;
        gap: 8px !important;
    }

    [data-testid="stMainBlockContainer"] [data-testid="stWidgetLabel"] {
        margin-bottom: 1px !important;
        margin-top: 0px !important;
        min-height: 0px !important;
    }

    /* Widget Containers Compact Vertical Spacing (Universal Across Modules) */
    [data-testid="stMainBlockContainer"] .stNumberInput,
    [data-testid="stMainBlockContainer"] .stSelectbox,
    [data-testid="stMainBlockContainer"] .stTextInput,
    [data-testid="stMainBlockContainer"] .stTextArea,
    [data-testid="stMainBlockContainer"] .stRadio,
    [data-testid="stMainBlockContainer"] .stCheckbox,
    [data-testid="stMainBlockContainer"] .stSlider,
    [data-testid="stMainBlockContainer"] .stMultiSelect {
        margin-bottom: 2px !important;
        margin-top: 0px !important;
        padding-top: 0px !important;
        padding-bottom: 0px !important;
    }
    [data-testid="stMainBlockContainer"] div[data-testid="stExpander"] .stNumberInput,
    [data-testid="stMainBlockContainer"] div[data-testid="stExpander"] .stSelectbox,
    [data-testid="stMainBlockContainer"] div[data-testid="stExpander"] .stTextInput,
    [data-testid="stMainBlockContainer"] div[data-testid="stExpander"] .stTextArea {
        margin-bottom: 2px !important;
        margin-top: 0px !important;
    }
    [data-testid="stMainBlockContainer"] [data-testid="stVerticalBlock"] {
        gap: 0.2rem !important;
    }
    [data-testid="stMainBlockContainer"] [data-testid="stHorizontalBlock"] {
        gap: 0.4rem !important;
    }
    [data-testid="stMainBlockContainer"] div[data-testid="stExpander"] [data-testid="stVerticalBlock"] {
        gap: 0.15rem !important;
    }
    [data-testid="stMainBlockContainer"] div[data-testid="stExpander"] details {
        padding: 4px 8px !important;
        margin-bottom: 4px !important;
    }

    /* Entered Numbers & Values inside Input Fields */
    [data-testid="stMainBlockContainer"] input,
    [data-testid="stMainBlockContainer"] input[type="number"],
    [data-testid="stMainBlockContainer"] input[type="text"],
    [data-testid="stMainBlockContainer"] div[data-baseweb="input"] input,
    [data-testid="stMainBlockContainer"] .stNumberInput input,
    [data-testid="stMainBlockContainer"] .stTextInput input {
        font-size: var(--ecp-input-font-size) !important;
        min-height: 28px !important;
        height: 28px !important;
        line-height: 28px !important;
        padding-top: 1px !important;
        padding-bottom: 1px !important;
        padding-left: 6px !important;
        padding-right: 6px !important;
    }
    [data-testid="stMainBlockContainer"] div[data-baseweb="input"] {
        min-height: 28px !important;
        height: 28px !important;
    }
    [data-testid="stMainBlockContainer"] textarea,
    [data-testid="stMainBlockContainer"] div[data-baseweb="textarea"] textarea,
    [data-testid="stMainBlockContainer"] .stTextArea textarea {
        font-size: var(--ecp-input-font-size) !important;
        min-height: 44px !important;
        line-height: 1.25 !important;
        padding-top: 3px !important;
        padding-bottom: 3px !important;
    }

    /* Stepper Buttons (+ / -) */
    [data-testid="stMainBlockContainer"] button[data-testid="stNumberInputStepUp"],
    [data-testid="stMainBlockContainer"] button[data-testid="stNumberInputStepDown"] {
        min-height: 14px !important;
        height: 14px !important;
        width: calc(var(--ecp-input-font-size) * 1.5) !important;
        padding: 0px !important;
    }
    [data-testid="stMainBlockContainer"] button[data-testid="stNumberInputStepUp"] svg,
    [data-testid="stMainBlockContainer"] button[data-testid="stNumberInputStepDown"] svg {
        width: calc(var(--ecp-input-font-size) * 0.65) !important;
        height: calc(var(--ecp-input-font-size) * 0.65) !important;
    }

    /* Dropdown Menus & Select Option Values */
    [data-testid="stMainBlockContainer"] div[data-baseweb="select"],
    [data-testid="stMainBlockContainer"] div[data-baseweb="select"] *,
    [data-testid="stMainBlockContainer"] div[data-baseweb="select"] div,
    [data-testid="stMainBlockContainer"] div[data-baseweb="select"] span,
    [data-testid="stMainBlockContainer"] div[data-baseweb="select"] [aria-selected="true"],
    [data-testid="stMainBlockContainer"] div[data-baseweb="popover"] *,
    li[role="option"],
    li[role="option"] * {
        font-size: var(--ecp-input-font-size) !important;
    }
    [data-testid="stMainBlockContainer"] div[data-baseweb="select"] {
        min-height: 28px !important;
    }
    [data-testid="stMainBlockContainer"] div[data-baseweb="select"] > div {
        min-height: 28px !important;
        padding-top: 0px !important;
        padding-bottom: 0px !important;
    }

    /* Radios & Checkboxes */
    [data-testid="stMainBlockContainer"] div[data-testid="stRadio"] div[role="radiogroup"] label *,
    [data-testid="stMainBlockContainer"] div[data-testid="stRadio"] span,
    [data-testid="stMainBlockContainer"] div[data-testid="stRadio"] p,
    [data-testid="stMainBlockContainer"] div[data-testid="stCheckbox"] label *,
    [data-testid="stMainBlockContainer"] div[data-testid="stCheckbox"] span,
    [data-testid="stMainBlockContainer"] div[data-testid="stCheckbox"] p {
        font-size: var(--ecp-input-font-size) !important;
        line-height: 1.2 !important;
    }
    [data-testid="stMainBlockContainer"] div[data-testid="stRadio"] div[role="radiogroup"] {
        gap: 0.35rem !important;
    }

    /* Tabs Styling */
    div[data-baseweb="tab-list"] {
        gap: 4px !important;
    }
    button[data-baseweb="tab"] {
        padding: 5px 12px !important;
    }
    button[data-baseweb="tab"] p,
    button[data-baseweb="tab"] div,
    button[data-baseweb="tab"] span {
        font-size: 13.5px !important;
        font-weight: 700 !important;
    }

    /* ═══════════════════════════════════════════════════════════════════════════
       2. GENERAL UI, RESULTS, TITLES & TABLES
       ═══════════════════════════════════════════════════════════════════════════ */
    
    /* Main Content Top Margin - تقليل الهامش العلوي لأقصى حد ممكن ليظهر بانيل اسم المشروع في أعلى الشاشة */
    [data-testid="stHeader"] {
        background: transparent !important;
        height: 2.2rem !important;
        pointer-events: none !important;
    }
    [data-testid="stHeader"] button,
    [data-testid="stHeader"] button *,
    [data-testid="stHeader"] a,
    [data-testid="stSidebarCollapsedControl"],
    [data-testid="stSidebarCollapsedControl"] *,
    div[data-testid="stStatusWidget"],
    div[data-testid="stStatusWidget"] * {
        pointer-events: auto !important;
    }
    [data-testid="stMainBlockContainer"],
    section.main > div.block-container {
        padding-top: 0.35rem !important;
    }
    
    /* Distinctive Centered Input Section Header (White Background & Black Text) */
    [data-testid="stMainBlockContainer"] .input-section-header,
    [data-testid="stMainBlockContainer"] .input-section-header * {
        font-size: var(--ecp-font-size-h2) !important;
        font-weight: 900 !important;
        line-height: 1.3 !important;
        color: #000000 !important;
        -webkit-text-fill-color: #000000 !important;
        text-shadow: none !important;
    }
    [data-testid="stMainBlockContainer"] .input-section-header {
        background: #ffffff !important;
        color: #000000 !important;
        -webkit-text-fill-color: #000000 !important;
        border: 2px solid #cbd5e1 !important;
        border-radius: 10px !important;
        padding: 8px 16px !important;
        margin: 8px 0 6px 0 !important;
        text-align: center !important;
        display: flex !important;
        justify-content: center !important;
        align-items: center !important;
        gap: 8px !important;
        box-shadow: 0 2px 8px rgba(0, 0, 0, 0.06) !important;
        text-shadow: none !important;
    }

    /* Section & Output Headers (White Background & Black Text) */
    [data-testid="stMainBlockContainer"] .section-header,
    [data-testid="stMainBlockContainer"] .section-header * {
        font-size: var(--ecp-font-size-h3) !important;
        font-weight: 800 !important;
        line-height: 1.3 !important;
        color: #000000 !important;
        -webkit-text-fill-color: #000000 !important;
        text-shadow: none !important;
    }
    [data-testid="stMainBlockContainer"] .section-header {
        background: #ffffff !important;
        color: #000000 !important;
        -webkit-text-fill-color: #000000 !important;
        border: 1.5px solid #cbd5e1 !important;
        box-shadow: 0 2px 8px rgba(0, 0, 0, 0.06) !important;
        padding: calc(var(--ecp-output-font-size) * 0.35) calc(var(--ecp-output-font-size) * 0.7) !important;
        border-radius: 8px !important;
        margin: 12px 0 10px 0 !important;
        text-shadow: none !important;
    }

    /* Module Specific Headings (White Text) */
    .m9-hdr, .m9-subhdr, .m10-hdr, .m10-subhdr, .m11-hdr,
    .m9-hdr *, .m9-subhdr *, .m10-hdr *, .m10-subhdr *, .m11-hdr * {
        color: #ffffff !important;
        -webkit-text-fill-color: #ffffff !important;
    }

    /* Concrete survey inputs header badge */
    .cs-inputs-header-badge,
    .cs-inputs-header-badge * {
        color: #000000 !important;
        -webkit-text-fill-color: #000000 !important;
    }
    .cs-inputs-header-badge {
        background: #ffffff !important;
        border: 1.5px solid #cbd5e1 !important;
        border-radius: 6px !important;
        padding: 6px 12px !important;
        text-shadow: none !important;
        box-shadow: 0 1px 4px rgba(0, 0, 0, 0.04) !important;
    }
    [data-testid="stMainBlockContainer"] h1, [data-testid="stMainBlockContainer"] h1 * { font-size: var(--ecp-font-size-h1) !important; font-weight: 700 !important; margin-top: 14px !important; margin-bottom: 10px !important; }
    [data-testid="stMainBlockContainer"] h2, [data-testid="stMainBlockContainer"] h2 * { font-size: var(--ecp-font-size-h2) !important; font-weight: 700 !important; margin-top: 14px !important; margin-bottom: 10px !important; }
    [data-testid="stMainBlockContainer"] h3, [data-testid="stMainBlockContainer"] h3 * { font-size: var(--ecp-font-size-h3) !important; font-weight: 600 !important; margin-top: 14px !important; margin-bottom: 8px !important; }
    [data-testid="stMainBlockContainer"] h4, [data-testid="stMainBlockContainer"] h4 * { font-size: calc(var(--ecp-output-font-size) * 1.05) !important; font-weight: 600 !important; margin-top: 12px !important; margin-bottom: 8px !important; }
    [data-testid="stMainBlockContainer"] h5, [data-testid="stMainBlockContainer"] h5 * { font-size: var(--ecp-output-font-size) !important; font-weight: 600 !important; margin-top: 10px !important; margin-bottom: 6px !important; }

    /* General Body Text outside inputs */
    [data-testid="stMainBlockContainer"] p:not([data-testid="stWidgetLabel"] *),
    [data-testid="stMainBlockContainer"] span:not([data-testid="stWidgetLabel"] *):not([data-baseweb="select"] *),
    [data-testid="stMainBlockContainer"] li,
    [data-testid="stMainBlockContainer"] strong:not([data-testid="stWidgetLabel"] *),
    [data-testid="stMainBlockContainer"] em {
        font-size: var(--ecp-font-size-body);
        line-height: 1.45;
    }

    /* Calculation Tables, DataFrames, Headers & Cell Numbers */
    [data-testid="stMainBlockContainer"] div[data-testid="stTable"],
    [data-testid="stMainBlockContainer"] div[data-testid="stTable"] *,
    [data-testid="stMainBlockContainer"] div[data-testid="stDataFrame"],
    [data-testid="stMainBlockContainer"] div[data-testid="stDataFrame"] *,
    [data-testid="stMainBlockContainer"] .stDataFrame,
    [data-testid="stMainBlockContainer"] .stDataFrame *,
    [data-testid="stMainBlockContainer"] table:not(.ecp-styled-dark-table),
    [data-testid="stMainBlockContainer"] table:not(.ecp-styled-dark-table) *,
    [data-testid="stMainBlockContainer"] table:not(.ecp-styled-dark-table) th,
    [data-testid="stMainBlockContainer"] table:not(.ecp-styled-dark-table) th *,
    [data-testid="stMainBlockContainer"] table:not(.ecp-styled-dark-table) td,
    [data-testid="stMainBlockContainer"] table:not(.ecp-styled-dark-table) td *,
    [data-testid="stMainBlockContainer"] div[data-testid="glide-cell"],
    [data-testid="stMainBlockContainer"] div[data-testid="glide-cell"] *,
    [data-testid="stMainBlockContainer"] .dvn-scroller,
    [data-testid="stMainBlockContainer"] .dvn-scroller * {
        font-size: var(--ecp-font-size-table-cell) !important;
        line-height: 1.35 !important;
    }

    [data-testid="stMainBlockContainer"] table:not(.ecp-styled-dark-table) th,
    [data-testid="stMainBlockContainer"] table:not(.ecp-styled-dark-table) th * {
        font-size: var(--ecp-font-size-table-hdr) !important;
        font-weight: 700 !important;
    }

    /* Metric Cards / Result Summaries */
    [data-testid="stMainBlockContainer"] [data-testid="stMetric"],
    [data-testid="stMainBlockContainer"] div[data-testid="metric-container"] {
        background: #f0f4ff !important;
        border: 1px solid #c8d4f0 !important;
        border-radius: 6px !important;
        padding: 6px 10px !important;
        box-sizing: border-box !important;
        margin-top: 4px !important;
        margin-bottom: 4px !important;
    }

    /* Metric Container Rows & Grids Spacing (Universal Across All Modules) */
    [data-testid="stMainBlockContainer"] [data-testid="stHorizontalBlock"]:has([data-testid="stMetric"]),
    [data-testid="stMainBlockContainer"] [data-testid="stHorizontalBlock"]:has(div[data-testid="metric-container"]),
    [data-testid="stMainBlockContainer"] [data-testid="stHorizontalBlock"]:has(.ecp-metric-box),
    [data-testid="stMainBlockContainer"] div:has(> [data-testid="column"] [data-testid="stMetric"]),
    [data-testid="stMainBlockContainer"] div:has(> [data-testid="column"] .ecp-metric-box) {
        margin-top: 14px !important;
        margin-bottom: 14px !important;
    }

    [data-testid="stMainBlockContainer"] [data-testid="stMetricValue"],
    [data-testid="stMainBlockContainer"] [data-testid="stMetricValue"] *,
    [data-testid="stMainBlockContainer"] [data-testid="stMetricValue"] > div,
    [data-testid="stMainBlockContainer"] div[data-testid="metric-container"] [data-testid="stMetricValue"],
    [data-testid="stMainBlockContainer"] div[data-testid="metric-container"] [data-testid="stMetricValue"] * {
        font-size: var(--ecp-font-size-metric-val) !important;
        white-space: normal !important;
        overflow: visible !important;
        line-height: 1.2 !important;
        font-weight: 700 !important;
        color: #1e3a8a !important;
    }

    [data-testid="stMainBlockContainer"] [data-testid="stMetricLabel"],
    [data-testid="stMainBlockContainer"] [data-testid="stMetricLabel"] *,
    [data-testid="stMainBlockContainer"] [data-testid="stMetricLabel"] p,
    [data-testid="stMainBlockContainer"] div[data-testid="metric-container"] [data-testid="stMetricLabel"],
    [data-testid="stMainBlockContainer"] div[data-testid="metric-container"] [data-testid="stMetricLabel"] * {
        color: #475569 !important;
        font-weight: 600 !important;
        font-size: var(--ecp-font-size-metric-lbl) !important;
        white-space: normal !important;
        line-height: 1.15 !important;
    }

    [data-testid="stMainBlockContainer"] [data-testid="stMetricDelta"],
    [data-testid="stMainBlockContainer"] [data-testid="stMetricDelta"] * {
        font-size: 11.25px !important;
        color: #1d4ed8 !important;
        font-weight: 600 !important;
    }
    [data-testid="stMainBlockContainer"] [data-testid="stMetricDelta"]:has([data-testid*="stMetricDeltaIcon-Up"]) * {
        color: #16a34a !important;
    }
    [data-testid="stMainBlockContainer"] [data-testid="stMetricDelta"]:has([data-testid*="stMetricDeltaIcon-Down"]) * {
        color: #dc2626 !important;
    }

    /* Result Highlight Cards & Structural Banners */
    [data-testid="stMainBlockContainer"] div[style*="border:2px solid"],
    [data-testid="stMainBlockContainer"] div[style*="border:2px solid"] *,
    [data-testid="stMainBlockContainer"] div[style*="border:3px solid"],
    [data-testid="stMainBlockContainer"] div[style*="border:3px solid"] * {
        font-size: var(--ecp-output-font-size) !important;
        line-height: 1.45;
    }

    [data-testid="stMainBlockContainer"] .result-ok,
    [data-testid="stMainBlockContainer"] .result-warn,
    [data-testid="stMainBlockContainer"] .result-fail {
        display: block !important;
        font-size: var(--ecp-output-font-size) !important;
        line-height: 1.45 !important;
        font-weight: 700 !important;
        padding: 8px 16px !important;
        margin-top: 6px !important;
        margin-bottom: 8px !important;
        border-radius: 8px !important;
        box-sizing: border-box !important;
    }

    [data-testid="stMainBlockContainer"] .result-ok *,
    [data-testid="stMainBlockContainer"] .result-warn *,
    [data-testid="stMainBlockContainer"] .result-fail * {
        font-size: var(--ecp-output-font-size) !important;
        line-height: 1.45 !important;
        font-weight: 700 !important;
    }

    [data-testid="stMainBlockContainer"] .result-ok {
        background: rgba(34, 197, 94, 0.12) !important;
        border: 1.5px solid #22c55e !important;
        color: #15803d !important;
    }
    [data-testid="stMainBlockContainer"] .result-ok * {
        color: #15803d !important;
    }

    [data-testid="stMainBlockContainer"] .result-warn {
        background: rgba(234, 179, 8, 0.12) !important;
        border: 1.5px solid #eab308 !important;
        color: #b45309 !important;
    }
    [data-testid="stMainBlockContainer"] .result-warn * {
        color: #b45309 !important;
    }

    [data-testid="stMainBlockContainer"] .result-fail {
        background: rgba(239, 68, 68, 0.12) !important;
        border: 1.5px solid #ef4444 !important;
        color: #b91c1c !important;
    }
    [data-testid="stMainBlockContainer"] .result-fail * {
        color: #b91c1c !important;
    }

    @media (prefers-color-scheme: dark) {
        [data-testid="stMainBlockContainer"] .result-ok,
        [data-testid="stMainBlockContainer"] .result-ok * {
            color: #4ade80 !important;
            background: rgba(34, 197, 94, 0.20) !important;
        }
        [data-testid="stMainBlockContainer"] .result-warn,
        [data-testid="stMainBlockContainer"] .result-warn * {
            color: #fde047 !important;
            background: rgba(234, 179, 8, 0.20) !important;
        }
        [data-testid="stMainBlockContainer"] .result-fail,
        [data-testid="stMainBlockContainer"] .result-fail * {
            color: #fca5a5 !important;
            background: rgba(239, 68, 68, 0.20) !important;
        }
    }
    [data-theme="dark"] .result-ok, [data-theme="dark"] .result-ok * { color: #4ade80 !important; background: rgba(34, 197, 94, 0.20) !important; }
    [data-theme="dark"] .result-warn, [data-theme="dark"] .result-warn * { color: #fde047 !important; background: rgba(234, 179, 8, 0.20) !important; }
    [data-theme="dark"] .result-fail, [data-theme="dark"] .result-fail * { color: #fca5a5 !important; background: rgba(239, 68, 68, 0.20) !important; }

    /* Separator Lines */
    [data-testid="stMainBlockContainer"] hr {
        margin-top: 14px !important;
        margin-bottom: 14px !important;
    }

    /* Alerts & Notifications - Right-to-Left Arabic Support */
    [data-testid="stMainBlockContainer"] .stAlert,
    [data-testid="stMainBlockContainer"] div[data-testid="stAlert"],
    div[data-testid="stAlert"] {
        direction: rtl !important;
        text-align: right !important;
        padding: calc(var(--ecp-output-font-size) * 0.35) calc(var(--ecp-output-font-size) * 0.65) !important;
        border-radius: 8px !important;
        margin-top: 8px !important;
        margin-bottom: 10px !important;
        unicode-bidi: isolate !important;
    }
    [data-testid="stMainBlockContainer"] .stAlert p,
    [data-testid="stMainBlockContainer"] .stAlert span,
    [data-testid="stMainBlockContainer"] .stAlert div,
    [data-testid="stMainBlockContainer"] .stAlert li,
    [data-testid="stMainBlockContainer"] .stAlert strong,
    div[data-testid="stAlert"] p,
    div[data-testid="stAlert"] span,
    div[data-testid="stAlert"] div,
    div[data-testid="stAlert"] strong {
        direction: rtl !important;
        text-align: right !important;
        font-size: var(--ecp-output-font-size) !important;
        line-height: 1.5 !important;
        unicode-bidi: isolate !important;
    }

    /* ═══════════════════════════════════════════════════════════════════════════
       EXPANDER HEADERS (عناوين الأقسام المطوية / Collapsed Sections) - 15.75px BOLD with Background
       ═══════════════════════════════════════════════════════════════════════════ */
    div[data-testid="stExpander"] details summary,
    div[data-testid="stExpander"] summary,
    .stExpander details summary,
    .stExpander summary,
    details summary,
    .streamlit-expanderHeader {
        background: #ffffff !important;
        border: 1px solid #cbd5e1 !important;
        border-radius: 8px !important;
        padding: 6px 12px !important;
        box-shadow: 0 1px 3px 0 rgba(0, 0, 0, 0.04) !important;
        transition: background-color 0.2s ease, border-color 0.2s ease !important;
    }

    div[data-testid="stExpander"] details summary:hover,
    div[data-testid="stExpander"] summary:hover,
    .stExpander summary:hover {
        background: #f8fafc !important;
        border-color: #94a3b8 !important;
    }

    div[data-testid="stExpander"] details[open] > summary,
    div[data-testid="stExpander"] details[open] > summary:hover {
        border-bottom-left-radius: 0px !important;
        border-bottom-right-radius: 0px !important;
        border-bottom: 1px solid #cbd5e1 !important;
    }

    div[data-testid="stExpander"] details summary p,
    div[data-testid="stExpander"] details summary span,
    div[data-testid="stExpander"] details summary div,
    div[data-testid="stExpander"] summary p,
    div[data-testid="stExpander"] summary span,
    div[data-testid="stExpander"] summary [data-testid="stMarkdownContainer"] p,
    .streamlit-expanderHeader p,
    .streamlit-expanderHeader span {
        font-size: 15.75px !important;
        font-weight: 800 !important;
        line-height: 1.35 !important;
        color: #000000 !important;
        -webkit-text-fill-color: #000000 !important;
    }

    div[data-testid="stExpander"] details summary svg,
    div[data-testid="stExpander"] summary svg,
    .stExpander summary svg,
    details summary svg {
        width: 15px !important;
        height: 15px !important;
        min-width: 15px !important;
        fill: currentColor !important;
        stroke: currentColor !important;
        color: #000000 !important;
    }

    /* Dark Mode Theme Adaptive Rules */
    @media (prefers-color-scheme: dark) {
        div[data-testid="stExpander"] details summary,
        div[data-testid="stExpander"] summary,
        .stExpander summary {
            background: #ffffff !important;
            border-color: #cbd5e1 !important;
            box-shadow: 0 1px 3px 0 rgba(0, 0, 0, 0.05) !important;
        }
        div[data-testid="stExpander"] details summary:hover,
        div[data-testid="stExpander"] summary:hover,
        .stExpander summary:hover {
            background: #334155 !important;
            border-color: #475569 !important;
        }
        div[data-testid="stExpander"] details[open] > summary {
            border-bottom-color: #334155 !important;
        }
        div[data-testid="stExpander"] summary p,
        div[data-testid="stExpander"] summary span,
        div[data-testid="stExpander"] summary * {
            color: #f8fafc !important;
        }
        div[data-testid="stExpander"] summary svg {
            color: #60a5fa !important;
        }
    }
    [data-theme="dark"] div[data-testid="stExpander"] summary,
    .stApp[data-theme="dark"] div[data-testid="stExpander"] summary {
        background: #1e293b !important;
        border-color: #334155 !important;
    }
    [data-theme="dark"] div[data-testid="stExpander"] summary:hover,
    .stApp[data-theme="dark"] div[data-testid="stExpander"] summary:hover {
        background: #334155 !important;
        border-color: #475569 !important;
    }
    [data-theme="dark"] div[data-testid="stExpander"] summary *,
    .stApp[data-theme="dark"] div[data-testid="stExpander"] summary * {
        color: #f8fafc !important;
    }
    [data-theme="dark"] div[data-testid="stExpander"] summary svg,
    .stApp[data-theme="dark"] div[data-testid="stExpander"] summary svg {
        color: #60a5fa !important;
    }
    [data-theme="light"] div[data-testid="stExpander"] summary,
    .stApp[data-theme="light"] div[data-testid="stExpander"] summary {
        background: #f1f5f9 !important;
        border-color: #cbd5e1 !important;
    }
    [data-theme="light"] div[data-testid="stExpander"] summary *,
    .stApp[data-theme="light"] div[data-testid="stExpander"] summary * {
        color: #0f172a !important;
    }
    [data-theme="light"] div[data-testid="stExpander"] summary svg,
    .stApp[data-theme="light"] div[data-testid="stExpander"] summary svg {
        color: #1e40af !important;
    }

    /* ═══════════════════════════════════════════════════════════════════════════
       PROFILES DASHBOARD & METRIC BOXES THEME-ADAPTIVE STYLING (75% Compact Scale)
       ═══════════════════════════════════════════════════════════════════════════ */
    .profile-card {
        background: #ffffff;
        border: 2px solid #cbd5e1;
        border-radius: 10px;
        padding: 10px 14px;
        margin-bottom: 8px;
        box-shadow: 0 2px 6px rgba(0,0,0,0.06);
        transition: all 0.2s ease;
    }
    .profile-card.active {
        border: 2.5px solid #2563eb !important;
        background: #eff6ff;
    }
    .profile-card-title {
        font-size: 23px;
        font-weight: 800;
        color: #0f172a;
    }
    .profile-card-meta {
        font-size: 17px;
        color: #64748b;
        margin-bottom: 6px;
    }
    .profile-card-specs {
        background: #f8fafc;
        border: 1.5px solid #e2e8f0;
        border-radius: 6px;
        padding: 8px 12px;
        font-size: 18px;
        color: #1e293b;
        line-height: 1.5;
        margin-bottom: 8px;
    }
    .profile-card-specs div {
        font-size: 18px !important;
        color: #1e293b !important;
    }
    .profile-card-specs b {
        font-size: 18px !important;
        color: #0f172a !important;
    }

    .ecp-metric-box {
        background: #f8fafc;
        border: 1.5px solid #cbd5e1;
        border-radius: 6px;
        padding: 6px 8px;
        text-align: center;
    }
    .ecp-metric-lbl {
        font-size: 9.75px !important;
        font-weight: 700 !important;
        color: #64748b;
        margin-bottom: 2px !important;
        line-height: 1.2 !important;
    }
    .ecp-metric-val {
        font-size: 13.5px !important;
        font-weight: 800 !important;
        color: #1e40af;
        line-height: 1.2 !important;
    }

    /* Proportional font sizes for all interactive widgets in Profile Manager View */
    div[data-testid="stAppViewContainer"]:has(.profile-mgr-active-flag) button,
    div[data-testid="stAppViewContainer"]:has(.profile-mgr-active-flag) button p,
    div[data-testid="stAppViewContainer"]:has(.profile-mgr-active-flag) button span,
    div[data-testid="stAppViewContainer"]:has(.profile-mgr-active-flag) label p,
    div[data-testid="stAppViewContainer"]:has(.profile-mgr-active-flag) div[data-baseweb="select"] span {
        font-size: 1.0rem !important;
        font-weight: 700 !important;
    }
    div[data-testid="stAppViewContainer"]:has(.profile-mgr-active-flag) input {
        font-size: 1.0rem !important;
        font-weight: 800 !important;
        padding: 6px 10px !important;
    }
    div[data-testid="stAppViewContainer"]:has(.profile-mgr-active-flag) button {
        min-height: 36px !important;
        padding: 6px 12px !important;
    }

    /* Sidebar Profile Manager Font Scale */
    div[data-testid="stSidebar"]:has(.sidebar-profile-mgr-badge) button,
    div[data-testid="stSidebar"]:has(.sidebar-profile-mgr-badge) button p,
    div[data-testid="stSidebar"]:has(.sidebar-profile-mgr-badge) button span {
        font-size: 0.95rem !important;
        font-weight: 800 !important;
        min-height: 36px !important;
    }
    div[data-testid="stSidebar"]:has(.sidebar-profile-mgr-badge) small {
        font-size: 14px !important;
    }

    /* Dark Mode Adaptive Rules */
    @media (prefers-color-scheme: dark) {
        .profile-card {
            background: #1e293b !important;
            border-color: #334155 !important;
        }
        .profile-card.active {
            border-color: #3b82f6 !important;
            background: #1e3a8a !important;
        }
        .profile-card-title {
            color: #f8fafc !important;
        }
        .profile-card-meta {
            color: #94a3b8 !important;
        }
        .profile-card-specs {
            background: #0f172a !important;
            border-color: #334155 !important;
            color: #e2e8f0 !important;
        }
        .profile-card-specs div {
            color: #e2e8f0 !important;
        }
        .profile-card-specs b {
            color: #93c5fd !important;
        }
        .ecp-metric-box {
            background: #1e293b !important;
            border-color: #334155 !important;
        }
        .ecp-metric-lbl {
            color: #94a3b8 !important;
        }
        .ecp-metric-val {
            color: #60a5fa !important;
        }
    }

    [data-theme="dark"] .profile-card,
    .stApp[data-theme="dark"] .profile-card {
        background: #1e293b !important;
        border-color: #334155 !important;
    }
    [data-theme="dark"] .profile-card.active,
    .stApp[data-theme="dark"] .profile-card.active {
        border-color: #3b82f6 !important;
        background: #1e3a8a !important;
    }
    [data-theme="dark"] .profile-card-title,
    .stApp[data-theme="dark"] .profile-card-title {
        color: #f8fafc !important;
    }
    [data-theme="dark"] .profile-card-meta,
    .stApp[data-theme="dark"] .profile-card-meta {
        color: #94a3b8 !important;
    }
    [data-theme="dark"] .profile-card-specs,
    .stApp[data-theme="dark"] .profile-card-specs {
        background: #0f172a !important;
        border-color: #334155 !important;
        color: #e2e8f0 !important;
    }
    [data-theme="dark"] .profile-card-specs div,
    .stApp[data-theme="dark"] .profile-card-specs div {
        color: #e2e8f0 !important;
    }
    [data-theme="dark"] .profile-card-specs b,
    .stApp[data-theme="dark"] .profile-card-specs b {
        color: #93c5fd !important;
    }
    [data-theme="dark"] .ecp-metric-box,
    .stApp[data-theme="dark"] .ecp-metric-box {
        background: #1e293b !important;
        border-color: #334155 !important;
    }
    [data-theme="dark"] .ecp-metric-lbl,
    .stApp[data-theme="dark"] .ecp-metric-lbl {
        color: #94a3b8 !important;
    }
    [data-theme="dark"] .ecp-metric-val,
    .stApp[data-theme="dark"] .ecp-metric-val {
        color: #60a5fa !important;
    }

    /* ═══════════════════════════════════════════════════════════════════════════
       PROJECT NAME & OWNER NAME HIGH-CONTRAST BRIGHT BADGES (DARK MODE OPTIMIZED)
       ═══════════════════════════════════════════════════════════════════════════ */
    .profile-project-badge {
        font-size: 24px !important;
        font-weight: 800 !important;
        color: #0369a1 !important;
        background: #e0f2fe !important;
        border: 2px solid #38bdf8 !important;
        padding: 4px 14px !important;
        border-radius: 8px !important;
        display: inline-flex !important;
        align-items: center !important;
        gap: 6px !important;
    }
    .profile-owner-badge {
        font-size: 23px !important;
        font-weight: 800 !important;
        color: #15803d !important;
        background: #dcfce7 !important;
        border: 2px solid #4ade80 !important;
        padding: 4px 14px !important;
        border-radius: 8px !important;
        display: inline-flex !important;
        align-items: center !important;
        gap: 6px !important;
    }

    /* Dark Mode Adaptation - Vivid Luminous High Contrast */
    @media (prefers-color-scheme: dark) {
        .profile-project-badge {
            color: #38bdf8 !important;
            background: rgba(56, 189, 248, 0.22) !important;
            border-color: #38bdf8 !important;
            box-shadow: 0 0 10px rgba(56, 189, 248, 0.25) !important;
        }
        .profile-owner-badge {
            color: #4ade80 !important;
            background: rgba(74, 222, 128, 0.22) !important;
            border-color: #4ade80 !important;
            box-shadow: 0 0 10px rgba(74, 222, 128, 0.25) !important;
        }
    }
    [data-theme="dark"] .profile-project-badge,
    .stApp[data-theme="dark"] .profile-project-badge {
        color: #38bdf8 !important;
        background: rgba(56, 189, 248, 0.22) !important;
        border-color: #38bdf8 !important;
        box-shadow: 0 0 10px rgba(56, 189, 248, 0.25) !important;
    }
    [data-theme="dark"] .profile-owner-badge,
    .stApp[data-theme="dark"] .profile-owner-badge {
        color: #4ade80 !important;
        background: rgba(74, 222, 128, 0.22) !important;
        border-color: #4ade80 !important;
        box-shadow: 0 0 10px rgba(74, 222, 128, 0.25) !important;
    }

    /* ═══════════════════════════════════════════════════════════════════════════
       CENTERED & ENLARGED LOADING ANIMATION (مؤشر التحميل والتنفيذ بمنتصف الشاشة)
       ═══════════════════════════════════════════════════════════════════════════ */

    /* Hide unnecessary Deploy button from top toolbar */
    [data-testid="stDeployButton"],
    .stDeployButton {
        display: none !important;
    }

    /* Center and Enlarge the Running Man / Status Widget (Green Theme) */
    div[data-testid="stStatusWidget"]:has(svg),
    div[data-testid="stStatusWidget"]:has(button),
    div[data-testid="stStatusWidget"]:not(:empty) {
        position: fixed !important;
        top: 48% !important;
        left: 50% !important;
        transform: translate(-50%, -50%) !important;
        z-index: 9999999 !important;
        background: linear-gradient(135deg, #064e3b 0%, #14532d 50%, #064e3b 100%) !important;
        border: 2.5px solid #22c55e !important;
        border-radius: 20px !important;
        padding: 20px 36px !important;
        box-shadow: 0 0 50px rgba(34, 197, 94, 0.6), 0 20px 70px rgba(0, 0, 0, 0.95) !important;
        backdrop-filter: blur(14px) !important;
        display: inline-flex !important;
        align-items: center !important;
        justify-content: center !important;
        gap: 18px !important;
        animation: st-center-pulse-green 1.4s infinite alternate ease-in-out !important;
    }

    @keyframes st-center-pulse-green {
        0% {
            box-shadow: 0 0 30px rgba(34, 197, 94, 0.45), 0 15px 50px rgba(0, 0, 0, 0.9);
            border-color: #22c55e;
        }
        100% {
            box-shadow: 0 0 60px rgba(74, 222, 128, 0.8), 0 25px 80px rgba(0, 0, 0, 1);
            border-color: #4ade80;
        }
    }

    /* Magnify the Running Man SVG Icon */
    div[data-testid="stStatusWidget"] svg {
        width: 52px !important;
        height: 52px !important;
        transform: scale(1.6) !important;
        filter: drop-shadow(0 0 12px rgba(74, 222, 128, 0.9)) !important;
    }

    /* Enlarge Running Status Text */
    div[data-testid="stStatusWidget"] span,
    div[data-testid="stStatusWidget"] p {
        font-size: 24px !important;
        font-weight: 900 !important;
        color: #ffffff !important;
        text-shadow: 0 0 12px rgba(74, 222, 128, 0.7) !important;
        letter-spacing: 0.5px !important;
    }

    /* Enlarge & Style Stop Button */
    div[data-testid="stStatusWidget"] button {
        background: rgba(239, 68, 68, 0.25) !important;
        border: 2px solid #ef4444 !important;
        border-radius: 12px !important;
        color: #fca5a5 !important;
        font-size: 13.5px !important;
        font-weight: 800 !important;
        padding: 6px 16px !important;
        cursor: pointer !important;
        transition: all 0.2s ease !important;
    }

    div[data-testid="stStatusWidget"] button:hover {
        background: #ef4444 !important;
        color: #ffffff !important;
        box-shadow: 0 0 16px rgba(239, 68, 68, 0.6) !important;
    }

    /* ═══════════════════════════════════════════════════════════════════════════
       GLOBAL PROJECT NAME (اسم المشروع) LUXURY CENTERED STYLING (75% Compact Scale)
       ═══════════════════════════════════════════════════════════════════════════ */
    
    /* Target ANY Project Name Text Input container across ALL modules and forms */
    div[data-testid="stTextInput"]:has(input[aria-label*="Project Name"]),
    div[data-testid="stTextInput"]:has(input[aria-label*="اسم المشروع"]) {
        text-align: center !important;
        margin: 2px auto 6px auto !important;
        width: 100% !important;
        background: linear-gradient(135deg, #0b1329 0%, #1e293b 50%, #0b1329 100%) !important;
        border: 2px solid #fbbf24 !important;
        border-radius: 10px !important;
        padding: 4px 12px 6px 12px !important;
        box-shadow: 0 4px 18px rgba(0, 0, 0, 0.6), 0 0 14px rgba(251, 191, 36, 0.2) !important;
    }

    /* Target the Label */
    div[data-testid="stTextInput"]:has(input[aria-label*="Project Name"]) label,
    div[data-testid="stTextInput"]:has(input[aria-label*="اسم المشروع"]) label,
    div[data-testid="stTextInput"]:has(input[aria-label*="Project Name"]) label p,
    div[data-testid="stTextInput"]:has(input[aria-label*="اسم المشروع"]) label p,
    div[data-testid="stTextInput"]:has(input[aria-label*="Project Name"]) [data-testid="stWidgetLabel"] p,
    div[data-testid="stTextInput"]:has(input[aria-label*="اسم المشروع"]) [data-testid="stWidgetLabel"] p {
        font-size: 1.20rem !important;
        font-weight: 900 !important;
        color: #fbbf24 !important;
        text-align: center !important;
        display: block !important;
        width: 100% !important;
        margin: 0 auto 2px auto !important;
        line-height: 1.2 !important;
        text-shadow: 0 0 12px rgba(251, 191, 36, 0.45) !important;
        letter-spacing: 0.4px !important;
    }

    /* Target the Input Box (Distinctive Luminous Cyan / Sky Blue Text) */
    div[data-testid="stTextInput"]:has(input[aria-label*="Project Name"]) input,
    div[data-testid="stTextInput"]:has(input[aria-label*="اسم المشروع"]) input {
        font-size: 1.24rem !important;
        font-weight: 900 !important;
        color: #38bdf8 !important;
        background: #080f1d !important;
        border: 1.8px solid #38bdf8 !important;
        border-radius: 6px !important;
        padding: 4px 10px !important;
        text-align: center !important;
        box-shadow: 0 0 14px rgba(56, 189, 248, 0.25), 0 4px 14px rgba(0, 0, 0, 0.5) !important;
        text-shadow: 0 0 10px rgba(56, 189, 248, 0.4) !important;
        transition: all 0.25s ease-in-out !important;
    }

    div[data-testid="stTextInput"]:has(input[aria-label*="Project Name"]) input:focus,
    div[data-testid="stTextInput"]:has(input[aria-label*="اسم المشروع"]) input:focus {
        border-color: #67e8f9 !important;
        box-shadow: 0 0 22px rgba(103, 232, 249, 0.55) !important;
        color: #67e8f9 !important;
    }

    /* Responsive Safeguards */
    div[data-testid="column"] { min-width: 0 !important; }
    div[data-testid="stDataFrame"] { width: 100% !important; overflow-x: auto !important; }
    section[data-testid="stMain"],
    div[data-testid="stAppViewContainer"],
    [data-testid="stMainBlockContainer"],
    section.main {
        overflow-anchor: none !important;
    }

    /* Collapse hidden 1x1 st.iframe script/audio bridges out of Flexbox flow (0px height, 0px flex gap, 0ms shift) */
    div[data-testid="stElementContainer"]:has(iframe[title="__st_hidden_bridge__"]),
    div[data-testid="element-container"]:has(iframe[title="__st_hidden_bridge__"]) {
        position: absolute !important;
        width: 0px !important;
        height: 0px !important;
        min-width: 0px !important;
        min-height: 0px !important;
        margin: 0px !important;
        padding: 0px !important;
        overflow: hidden !important;
        opacity: 0 !important;
        pointer-events: none !important;
        border: none !important;
    }
    </style>

    <script>
    (function() {
        try {
            const root = document.documentElement;
            root.style.setProperty('--ecp-modules-base-font-size', '12px');
            root.style.setProperty('--ecp-input-font-size', '14.25px');
            root.style.setProperty('--ecp-output-font-size', '14.25px');
        } catch(e) {
            console.warn('Init error:', e);
        }
    })();
    </script>
    """,
    unsafe_allow_html=True,
)

# ── Global Button Policy & Lightweight Non-Blocking Running-Man Guard V6 (Zero Layout Thrashing) ─
_ECP_HOST_GUARD_CSS_V6 = """
button:not(:disabled):not([aria-disabled="true"]),
button:not(:disabled):not([aria-disabled="true"]) *,
a[href],
a[href] *,
[role="button"]:not([aria-disabled="true"]),
[role="button"]:not([aria-disabled="true"]) *,
[role="tab"],
[role="tab"] *,
summary,
summary *,
label[data-baseweb="radio"],
label[data-baseweb="radio"] *,
label[data-baseweb="checkbox"],
label[data-baseweb="checkbox"] *,
[data-testid="stLinkButton"] a,
[data-testid="stLinkButton"] a * {
    user-select: text !important;
    -webkit-user-select: text !important;
    -moz-user-select: text !important;
    -ms-user-select: text !important;
    cursor: pointer !important;
}

button:disabled,
button:disabled *,
[aria-disabled="true"],
[aria-disabled="true"] * {
    cursor: not-allowed !important;
}

/* Single O(1) class toggle on body while loading (avoids expensive :has(...) * style invalidations) */
body.ecp-app-loading,
body.ecp-app-loading * {
    cursor: wait !important;
}

/* Keep Stop button clickable even while loading */
div[data-testid="stStatusWidget"] button,
div[data-testid="stStatusWidget"] button * {
    cursor: pointer !important;
}

/* Permanent Green Running-Man Loading Banner */
#ecp-running-man-overlay {
    position: fixed;
    top: 48%;
    left: 50%;
    transform: translate(-50%, -50%);
    z-index: 9999998;
    background: linear-gradient(135deg, #064e3b 0%, #14532d 50%, #064e3b 100%);
    border: 2.5px solid #22c55e;
    border-radius: 20px;
    padding: 18px 34px;
    box-shadow: 0 0 50px rgba(34, 197, 94, 0.65), 0 20px 70px rgba(0, 0, 0, 0.95);
    display: none;
    align-items: center;
    justify-content: center;
    gap: 16px;
    direction: rtl;
    pointer-events: none !important;
    will-change: opacity;
}
#ecp-running-man-overlay.ecp-visible {
    display: inline-flex !important;
}
/* Prompt #65: Suppress ALL generic running overlays immediately on Excel Export click */
body.ecp-xl-export-active #ecp-running-man-overlay,
body.ecp-xl-export-active #ecp-running-man-overlay.ecp-visible,
body.ecp-xl-export-active div[data-testid="stStatusWidget"],
body.ecp-xl-export-active div[data-testid="stStatusWidget"]:has(svg),
body.ecp-xl-export-active div[data-testid="stStatusWidget"]:has(button),
body.ecp-xl-export-active div[data-testid="stStatusWidget"]:not(:empty) {
    display: none !important;
    visibility: hidden !important;
    opacity: 0 !important;
}
#ecp-running-man-overlay .ecp-runner-svg {
    width: 48px;
    height: 48px;
    color: #4ade80;
    filter: drop-shadow(0 0 12px rgba(74, 222, 128, 0.95));
    animation: ecp-runner-bob-v6 0.55s infinite alternate ease-in-out;
}
#ecp-running-man-overlay .ecp-runner-text {
    font-family: 'Cairo', 'Tajawal', 'Segoe UI', Tahoma, sans-serif;
    font-size: 22px;
    font-weight: 900;
    color: #ffffff;
    text-shadow: 0 0 12px rgba(74, 222, 128, 0.75);
    letter-spacing: 0.4px;
    white-space: nowrap;
}
@keyframes ecp-runner-bob-v6 {
    0%   { transform: translateX(0px) translateY(0px) scale(1.02); }
    100% { transform: translateX(-5px) translateY(-4px) scale(1.12); }
}
"""

_ECP_HOST_GUARD_JS_V6 = r"""
(function() {
    if (window.__ecpHostGuardRuntimeV8Active) {
        window.__ecpLastRerunBootAt = Date.now();
        if (typeof window.__ecpForceGuardTick === 'function') {
            window.__ecpForceGuardTick();
        }
        return;
    }
    window.__ecpHostGuardRuntimeV8Active = true;
    window.__ecpLastRerunBootAt = Date.now();

    // Clean up any legacy timers or observers from older versions
    try { if (window.__ecpLoadingPoll) clearInterval(window.__ecpLoadingPoll); } catch(e) {}
    try { if (window.__ecpGlobalBtnCopyInterval) clearInterval(window.__ecpGlobalBtnCopyInterval); } catch(e) {}
    try { if (window.__ecpGuardIntervalId) clearInterval(window.__ecpGuardIntervalId); } catch(e) {}
    try { if (window.__ecpGuardObserver) window.__ecpGuardObserver.disconnect(); } catch(e) {}

    var doc = window.document;
    try {
        var oldStyle = doc.getElementById('ecp-host-guard-style-v5');
        if (oldStyle) oldStyle.remove();
    } catch(e) {}

    var clickPendingUntil = 0;
    var BOOT_SETTLE_MS = 260;
    var rafPending = false;
    var observedAppNode = null;

    var BTN_SELECTOR = [
        'button:not(:disabled):not([aria-disabled="true"])',
        '[data-testid="stLinkButton"] a',
        '[role="button"]:not([aria-disabled="true"])',
        '[role="tab"]',
        'summary'
    ].join(', ');

    function ensureRunningManOverlay() {
        var el = doc.getElementById('ecp-running-man-overlay');
        if (!el && doc.body) {
            el = doc.createElement('div');
            el.id = 'ecp-running-man-overlay';
            el.innerHTML =
                '<svg class="ecp-runner-svg" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">' +
                '<circle cx="13.5" cy="4.2" r="2.1"/>' +
                '<path d="M15.2 8.2c-.6-.9-1.7-1.4-2.8-1.2l-3.9.8c-.7.1-1.2.8-1.1 1.5.1.7.8 1.2 1.5 1.1l2.5-.5-1.1 3.7-2.8 2.2c-.6.5-.7 1.3-.2 1.9.3.3.7.5 1.1.5.3 0 .6-.1.9-.3l3.3-2.6c.3-.2.5-.5.6-.9l.5-1.8 2.1 1.7-.7 3.7c-.1.7.4 1.4 1.1 1.6h.3c.6 0 1.2-.4 1.3-1.1l.9-4.6c.1-.5-.1-1.1-.5-1.4l-2.3-1.9.8-2.4 1.4 1.2c.3.3.7.4 1.1.3l2.2-.5c.7-.2 1.2-.9 1-1.6-.2-.7-.9-1.2-1.6-1l-1.5.4-2.1-1.9z"/>' +
                '</svg>' +
                '<span class="ecp-runner-text">جاري التحميل...</span>';
            doc.body.appendChild(el);
        }
        if (doc.body && !doc.body.classList.contains('ecp-js-guard-v6')) {
            doc.body.classList.add('ecp-js-guard-v6');
        }
        return el;
    }

    function bindAppObserverIfNeeded(appEl) {
        if (!appEl || appEl === observedAppNode || typeof MutationObserver === 'undefined') return;
        try {
            if (window.__ecpGuardObserver) window.__ecpGuardObserver.disconnect();
            var mo = new MutationObserver(function() {
                scheduleLoadingCheck();
            });
            mo.observe(appEl, {
                attributes: true,
                attributeFilter: ['data-test-script-state', 'data-test-connection-state']
            });
            window.__ecpGuardObserver = mo;
            observedAppNode = appEl;
        } catch(e) {}
    }

    function checkStatusState(now) {
        var nativeVisible = false;
        var busy = false;
        try {
            if (doc.readyState !== 'complete') return { busy: true, nativeVisible: false };
            var bootAt = window.__ecpLastRerunBootAt || 0;
            if ((now - bootAt) < BOOT_SETTLE_MS) busy = true;

            var appEl = doc.querySelector('[data-testid="stApp"]');
            if (appEl) {
                bindAppObserverIfNeeded(appEl);
                var sState = appEl.getAttribute('data-test-script-state');
                if (sState && sState !== 'notRunning') busy = true;
                var cState = appEl.getAttribute('data-test-connection-state');
                if (cState && cState !== 'CONNECTED') busy = true;
            }
            var sw = doc.querySelector('div[data-testid="stStatusWidget"]');
            if (sw && (sw.querySelector('svg') || sw.querySelector('button'))) {
                nativeVisible = true;
                busy = true;
            }
            if (!busy && (doc.querySelector('[data-stale="true"]') || doc.querySelector('[data-testid="stSkeleton"]'))) {
                busy = true;
            }
        } catch(e) {}
        return { busy: busy, nativeVisible: nativeVisible };
    }

    function updateLoadingState() {
        rafPending = false;
        try {
            if (doc.hidden) return;
            var now = Date.now();
            var st = checkStatusState(now);
            var overlay = ensureRunningManOverlay();
            var suppressExcel = (now < (window.__ecpSuppressLoadingUntil || 0)) || !!doc.querySelector('[data-m16-xl-banner="1"]');
            if (!suppressExcel && doc.body && doc.body.classList.contains('ecp-xl-export-active')) {
                doc.body.classList.remove('ecp-xl-export-active');
            }
            var shouldShowWait = !suppressExcel && (st.busy || (now < clickPendingUntil));

            if (shouldShowWait) {
                if (doc.body && !doc.body.classList.contains('ecp-app-loading')) {
                    doc.body.classList.add('ecp-app-loading');
                }
                if (overlay) {
                    if (st.nativeVisible) {
                        overlay.classList.remove('ecp-visible');
                    } else {
                        overlay.classList.add('ecp-visible');
                    }
                }
            } else {
                if (doc.body && doc.body.classList.contains('ecp-app-loading')) {
                    doc.body.classList.remove('ecp-app-loading');
                }
                if (overlay && overlay.classList.contains('ecp-visible')) {
                    overlay.classList.remove('ecp-visible');
                }
            }
        } catch(e) {}
    }

    function scheduleLoadingCheck() {
        if (rafPending) return;
        rafPending = true;
        if (typeof window.requestAnimationFrame === 'function') {
            window.requestAnimationFrame(updateLoadingState);
        } else {
            setTimeout(updateLoadingState, 16);
        }
    }

    window.__ecpForceGuardTick = scheduleLoadingCheck;

    // Lazy O(1) tooltip title assignment on hover of a single button (uses textContent — zero layout reflow!)
    doc.addEventListener('mouseover', function(e) {
        try {
            var btn = e.target && e.target.closest ? e.target.closest('button') : null;
            if (btn && !btn.hasAttribute('title')) {
                var txt = (btn.textContent || '').trim();
                if (txt) btn.setAttribute('title', txt);
            }
        } catch(err) {}
    }, { capture: true, passive: true });

    function isExcelExportBtn(el) {
        try {
            if (!el) return false;
            if (el.closest && el.closest('div[class*="m16_btn_export_xl"]')) return true;
            var txt = (el.textContent || '').trim();
            if (txt && txt.indexOf('تصدير المقايسة الهندسية الموحدة') !== -1) return true;
        } catch(e) {}
        return false;
    }

    function armExcelSuppress() {
        try {
            window.__ecpSuppressLoadingUntil = Date.now() + 6000;
            if (doc.body) doc.body.classList.add('ecp-xl-export-active');
            var ovXl = doc.getElementById('ecp-running-man-overlay');
            if (ovXl) ovXl.classList.remove('ecp-visible');
        } catch(e) {}
    }

    doc.addEventListener('pointerdown', function(e) {
        var b = e.target && e.target.closest ? e.target.closest('button') : null;
        if (b && isExcelExportBtn(b)) armExcelSuppress();
    }, { capture: true, passive: true });

    // Drag-to-copy guard + Immediate loading feedback on button click
    var downX = 0, downY = 0, didDrag = false, activeBtn = null;
    doc.addEventListener('mousedown', function(e) {
        var b = e.target && e.target.closest ? e.target.closest('button') : null;
        if (b) {
            if (isExcelExportBtn(b)) armExcelSuppress();
            activeBtn = b;
            downX = e.clientX;
            downY = e.clientY;
            didDrag = false;
        } else {
            activeBtn = null;
            didDrag = false;
        }
    }, { capture: true, passive: true });

    doc.addEventListener('mousemove', function(e) {
        if (activeBtn && (e.buttons & 1) && !didDrag) {
            if (Math.abs(e.clientX - downX) > 4 || Math.abs(e.clientY - downY) > 4) {
                didDrag = true;
            }
        }
    }, { capture: true, passive: true });

    doc.addEventListener('click', function(e) {
        try {
            var b = e.target && e.target.closest ? e.target.closest('button') : null;
            if (b) {
                var sel = '';
                try { sel = (window.getSelection ? window.getSelection().toString() : '').trim(); } catch(err) {}
                if (didDrag || sel.length > 0) {
                    e.preventDefault();
                    e.stopPropagation();
                    e.stopImmediatePropagation();
                    didDrag = false;
                    activeBtn = null;
                    return;
                }
            }
            didDrag = false;
            activeBtn = null;

            var trig = e.target && e.target.closest ? e.target.closest(BTN_SELECTOR) : null;
            if (!trig || trig.disabled || trig.getAttribute('aria-disabled') === 'true') return;
            if (trig.closest && trig.closest('div[data-testid="stStatusWidget"]')) return;
            if (trig.closest && trig.closest('[data-testid="stDownloadButton"]')) return;
            if (isExcelExportBtn(trig)) {
                armExcelSuppress();
                return;
            }
            if (trig.tagName === 'A' && trig.getAttribute('target') === '_blank') return;
            clickPendingUntil = Date.now() + 500;
            scheduleLoadingCheck();
        } catch(err) {}
    }, true);

    window.__ecpGuardIntervalId = window.setInterval(updateLoadingState, 240);
    updateLoadingState();
})();
"""

_ecp_v6_css_compact = "".join(line.strip() for line in _ECP_HOST_GUARD_CSS_V6.splitlines() if line.strip())
if hasattr(st, "html"):
    st.html(f"<style>{_ecp_v6_css_compact}</style>")
else:
    st.markdown(f"<style>{_ecp_v6_css_compact}</style>", unsafe_allow_html=True)

_ecp_v6_css_json = json.dumps(_ECP_HOST_GUARD_CSS_V6).replace("</", "<\\/")
_ecp_v6_js_json = json.dumps(_ECP_HOST_GUARD_JS_V6).replace("</", "<\\/")
render_html_iframe(
    f"""<!DOCTYPE html><html><head><meta charset="utf-8"></head><body><script>
    (function() {{
        try {{
            var pWin = window.parent || window;
            var pDoc = pWin.document || document;
            pWin.__ecpLastRerunBootAt = Date.now();
            if (pDoc && pDoc.head) {{
                var stEl = pDoc.getElementById('ecp-host-guard-style-v8');
                if (!stEl) {{
                    stEl = pDoc.createElement('style');
                    stEl.id = 'ecp-host-guard-style-v8';
                    stEl.textContent = {_ecp_v6_css_json};
                    pDoc.head.appendChild(stEl);
                }}
                var jsCode = {_ecp_v6_js_json};
                var scEl = pDoc.getElementById('ecp-host-guard-script-v8');
                if (!scEl) {{
                    scEl = pDoc.createElement('script');
                    scEl.id = 'ecp-host-guard-script-v8';
                    scEl.textContent = jsCode;
                    pDoc.head.appendChild(scEl);
                }}
                if (!pWin.__ecpHostGuardRuntimeV8Active && typeof pWin.Function === 'function') {{
                    try {{ (new pWin.Function(jsCode))(); }} catch(errFn) {{}}
                }}
                if (typeof pWin.__ecpForceGuardTick === 'function') {{
                    pWin.__ecpForceGuardTick();
                }}
            }}
        }} catch(e) {{}}
    }})();
    </script></body></html>""",
    height=1,
    width=1,
)

# ── PROFILE MANAGEMENT & NAVIGATION HELPERS ─────────────────────────────────

# ── PROJECT MANAGEMENT & NAVIGATION HELPERS ─────────────────────────────────

def render_custom_html(html_str: str) -> None:
    """Render HTML safely without markdown indentation or pre-code issues."""
    clean_lines = [
        line.strip() for line in html_str.splitlines()
        if line.strip() and not line.strip().startswith("<!--")
    ]
    clean_html = "".join(clean_lines)
    if hasattr(st, "html"):
        st.html(clean_html)
    else:
        st.markdown(clean_html, unsafe_allow_html=True)


def render_delete_alarm_beep() -> None:
    """
    Centralized Delete Blocked Alarm:
    Invokes the multi-layer play_warning_sound() mechanism across browser and host OS.
    """
    play_warning_sound()


def render_top_profile_bar():
    """Top navigation banner displayed when viewing design modules."""
    active_pname = get_active_project_name()
    all_projects = list(get_all_projects().keys())
    if active_pname not in all_projects and all_projects:
        active_pname = all_projects[0]

    render_custom_html(
        f"""
        <style>
            [data-testid="stElementContainer"]:has(.top-active-project-banner),
            [data-testid="element-container"]:has(.top-active-project-banner) {{
                margin-top: 0 !important;
                margin-bottom: -14px !important;
                padding-top: 0 !important;
                padding-bottom: 0 !important;
                pointer-events: none !important;
            }}
            .top-active-project-banner {{
                pointer-events: auto !important;
            }}
            [data-testid="stElementContainer"]:has(.module-unified-title-banner),
            [data-testid="element-container"]:has(.module-unified-title-banner) {{
                margin-top: 0 !important;
                padding-top: 0 !important;
            }}
            [data-testid="stLayoutWrapper"]:has(.m1-title-banner-center),
            [data-testid="stHorizontalBlock"]:has(.m1-title-banner-center) {{
                margin-top: 0 !important;
                padding-top: 0 !important;
            }}
            [data-testid="stElementContainer"]:has([data-testid="stMarkdownContainer"] > style:only-child),
            [data-testid="element-container"]:has([data-testid="stMarkdownContainer"] > style:only-child) {{
                display: none !important;
            }}
            [data-testid="stElementContainer"]:has(iframe[height="0"]),
            [data-testid="stElementContainer"]:has(iframe[height="1"]),
            [data-testid="element-container"]:has(iframe[height="0"]),
            [data-testid="element-container"]:has(iframe[height="1"]) {{
                margin: 0 !important;
                padding: 0 !important;
                margin-bottom: -1rem !important;
                height: 0 !important;
                min-height: 0 !important;
                overflow: hidden !important;
            }}
        </style>
        <div class="top-active-project-banner" style="background: linear-gradient(135deg, #020617 0%, #0b0f19 50%, #020617 100%); border: 1.5px solid rgba(248, 113, 113, 0.45); border-radius: 10px; padding: 6px 18px; margin-top: 0px; margin-bottom: 0px; box-shadow: 0 4px 22px rgba(0, 0, 0, 0.70), 0 0 16px rgba(248, 113, 113, 0.12); display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 12px; min-height: 58px;">
            <div style="display: flex; align-items: center; gap: 8px; flex: 1 1 0; min-width: 170px; justify-content: flex-start;">
                <span style="font-size: 20px; filter: drop-shadow(0 0 6px rgba(248, 113, 113, 0.4)); line-height: 1;">🏗️</span>
                <span style="font-size: 13px; font-weight: 700; color: #cbd5e1; font-family: 'Noto Kufi Arabic', 'Reem Kufi', sans-serif;">المشروع النشط:</span>
                <span style="background: rgba(34, 197, 94, 0.18); color: #4ade80; border: 1px solid #22c55e; padding: 2px 9px; border-radius: 12px; font-size: 11px; font-weight: 800; line-height: 1.4;">🟢 متزامن</span>
            </div>
            <div style="display: flex; align-items: center; justify-content: center; flex: 2 1 auto; text-align: center; min-width: 280px;">
                <div style="background: rgba(3, 7, 18, 0.90); border: 1.5px solid rgba(255, 107, 120, 0.50); border-radius: 10px; padding: 2px 24px; box-shadow: 0 0 20px rgba(255, 80, 100, 0.22), inset 0 0 12px rgba(0, 0, 0, 0.6); display: inline-flex; align-items: center; justify-content: center;">
                    <span style="font-family: 'Noto Kufi Arabic', 'Reem Kufi', 'Amiri', 'Cairo', sans-serif; font-size: 45px; font-weight: 800; color: #ff7575; text-shadow: 0 0 8px rgba(255, 255, 255, 0.45), 0 0 18px #ff4757, 0 0 32px #ff6b81, 0 0 45px rgba(255, 100, 120, 0.35); letter-spacing: 0.5px; display: inline-flex; align-items: center; justify-content: center; gap: 10px;">
                        <span style="font-size: 34px; filter: drop-shadow(0 0 10px rgba(255, 107, 107, 0.65));">📁</span>
                        <span>{active_pname}</span>
                    </span>
                </div>
            </div>
            <div style="display: flex; align-items: center; gap: 8px; flex: 1 1 0; min-width: 200px; justify-content: flex-end;">
                <span style="
                    background: linear-gradient(135deg, rgba(15, 23, 42, 0.96) 0%, rgba(30, 58, 138, 0.65) 50%, rgba(15, 23, 42, 0.98) 100%);
                    border: 1.5px solid rgba(56, 189, 248, 0.6);
                    border-top: 1.5px solid rgba(186, 230, 253, 0.9);
                    border-bottom: 1.5px solid rgba(129, 140, 248, 0.75);
                    padding: 6px 18px;
                    min-width: 185px;
                    border-radius: 9px;
                    box-shadow: 0 4px 16px rgba(0, 0, 0, 0.65), 0 0 16px rgba(56, 189, 248, 0.28), inset 0 1px 1px rgba(255, 255, 255, 0.22);
                    font-family: 'Montserrat', 'Poppins', -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
                    display: inline-flex;
                    flex-direction: column;
                    align-items: center;
                    justify-content: center;
                    text-align: center;
                    line-height: 1.35;
                ">
                    <span style="font-size: 11px; font-weight: 800; letter-spacing: 1.2px; text-transform: uppercase; color: #93c5fd; display: inline-flex; align-items: center; justify-content: center; gap: 4px; white-space: nowrap;">
                        <span style="color: #fbbf24; filter: drop-shadow(0 0 6px rgba(251, 191, 36, 0.85));">✨</span>
                        <span style="background: linear-gradient(90deg, #bae6fd 0%, #7dd3fc 100%); -webkit-background-clip: text; -webkit-text-fill-color: transparent;">Designed by</span>
                    </span>
                    <span style="font-size: 13.5px; font-weight: 900; color: #ffffff; letter-spacing: 0.8px; text-shadow: 0 0 12px rgba(56, 189, 248, 0.8), 0 2px 4px rgba(0, 0, 0, 0.9); white-space: nowrap;">Eng. Hesham Zayed</span>
                </span>
            </div>
        </div>
        """
    )


def get_windows_github_token():
    """Extracts GitHub OAuth token directly from Windows Credential Vault if available.
    Prevents Git Credential Manager subprocess deadlocks in non-interactive / background sessions."""
    try:
        import ctypes
        import ctypes.wintypes
        Advapi32 = ctypes.windll.Advapi32

        class CREDENTIAL(ctypes.Structure):
            _fields_ = [
                ('Flags', ctypes.wintypes.DWORD), ('Type', ctypes.wintypes.DWORD),
                ('TargetName', ctypes.c_wchar_p), ('Comment', ctypes.c_wchar_p),
                ('LastWritten', ctypes.wintypes.FILETIME), ('CredentialBlobSize', ctypes.wintypes.DWORD),
                ('CredentialBlob', ctypes.c_void_p), ('Persist', ctypes.wintypes.DWORD),
                ('AttributeCount', ctypes.wintypes.DWORD), ('Attributes', ctypes.c_void_p),
                ('TargetAlias', ctypes.c_wchar_p), ('UserName', ctypes.c_wchar_p)
            ]

        CredReadW = Advapi32.CredReadW
        CredReadW.argtypes = [ctypes.c_wchar_p, ctypes.wintypes.DWORD, ctypes.wintypes.DWORD, ctypes.POINTER(ctypes.POINTER(CREDENTIAL))]
        CredReadW.restype = ctypes.wintypes.BOOL
        CredFree = Advapi32.CredFree
        CredFree.argtypes = [ctypes.c_void_p]

        pcred = ctypes.POINTER(CREDENTIAL)()
        for target in ['git:https://github.com', 'git:https://x-access-token@github.com']:
            if CredReadW(target, 1, 0, ctypes.byref(pcred)):
                cred = pcred.contents
                blob = ctypes.string_at(cred.CredentialBlob, cred.CredentialBlobSize)
                try:
                    token = blob.decode('utf-16-le')
                except Exception:
                    token = blob.decode('utf-8', errors='ignore')
                CredFree(pcred)
                if token and any(token.startswith(pfx) for pfx in ('ghp_', 'gho_', 'github_pat_')):
                    return token.strip()
    except Exception:
        pass
    return None


def get_saved_github_token(repo_dir: str = None) -> str:
    """
    Retrieves GitHub Personal Access Token from:
    1. Environment variable GITHUB_TOKEN
    2. Local secure token file .github_token in repo_dir
    3. Windows Credential Vault fallback
    """
    tok = os.environ.get("GITHUB_TOKEN")
    if tok and tok.strip():
        return tok.strip()

    if repo_dir:
        tok_file = os.path.join(repo_dir, ".github_token")
        if os.path.exists(tok_file):
            try:
                with open(tok_file, "r", encoding="utf-8") as f:
                    content = f.read().strip()
                    if content:
                        return content
            except Exception:
                pass

    return get_windows_github_token() or ""


def save_github_token(token: str, repo_dir: str = None) -> bool:
    """Saves GitHub Personal Access Token into local .github_token file."""
    if not token or not token.strip():
        return False
    token = token.strip()
    if repo_dir:
        try:
            tok_file = os.path.join(repo_dir, ".github_token")
            with open(tok_file, "w", encoding="utf-8") as f:
                f.write(token)
            return True
        except Exception:
            return False
    return False


def delete_saved_github_token(repo_dir: str = None) -> bool:
    """Deletes saved GitHub Token from local .github_token file."""
    if repo_dir:
        tok_file = os.path.join(repo_dir, ".github_token")
        if os.path.exists(tok_file):
            try:
                os.remove(tok_file)
                return True
            except OSError:
                pass
    return False


def sync_project_to_github(commit_msg: str, repo_dir: str, custom_token: str = None):
    """
    Executes a fully automated, rock-solid, non-hanging Git sync (add, commit, push) to GitHub.
    - Cleans stale locks & automatically aborts any hanging rebase/merge states.
    - Sets GCM_INTERACTIVE=never and GIT_TERMINAL_PROMPT=0 so git NEVER hangs waiting for prompts.
    - Subprocess execution uses process-tree kill (taskkill /F /T) on Windows to prevent zombie child processes.
    - Uses personal access token (custom_token, saved .github_token, or Windows Vault) for direct token authentication.
    - Statically ensures author identity (user.name & user.email).
    - Stages all changes cleanly via git add -A.
    - Commits with UTF-8 message support.
    - Safely reconciles remote changes (-X ours) if remote is ahead.
    - Returns: (success: bool, user_message: str, detailed_log: str)
    """
    git_env = os.environ.copy()
    git_env["PYTHONIOENCODING"] = "utf-8"
    git_env["LC_ALL"] = "C.UTF-8"
    git_env["GIT_TERMINAL_PROMPT"] = "0"
    git_env["GCM_INTERACTIVE"] = "never"
    git_env["GIT_ASKPASS"] = ""

    logs = []
    def log(step, res=None):
        line = f"[{step}]"
        if res is not None:
            line += f" exit={res.returncode}"
            if (res.stdout or "").strip():
                line += f"\n  STDOUT: {(res.stdout or '').strip()}"
            if (res.stderr or "").strip():
                line += f"\n  STDERR: {(res.stderr or '').strip()}"
        logs.append(line)

    def run_cmd(args, timeout=35):
        try:
            p = subprocess.Popen(
                ["git"] + args,
                cwd=repo_dir,
                env=git_env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            try:
                stdout, stderr = p.communicate(timeout=timeout)
                return subprocess.CompletedProcess(p.args, p.returncode, stdout, stderr)
            except subprocess.TimeoutExpired:
                # Forcefully kill process tree on Windows to prevent hung helper processes
                try:
                    subprocess.run(
                        ["taskkill", "/F", "/T", "/PID", str(p.pid)],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        timeout=5
                    )
                except Exception:
                    p.kill()
                try:
                    stdout, stderr = p.communicate(timeout=2)
                except Exception:
                    stdout, stderr = "", "تم إنهاء العملية لتجاوز المهلة الزمنية (Process timed out)."
                return subprocess.CompletedProcess(p.args, 124, stdout, f"Timeout after {timeout}s: " + stderr)
        except Exception as ex:
            return subprocess.CompletedProcess(["git"] + args, 1, "", str(ex))

    # 1. Clean stale locks & interrupted states (with Windows zombie git termination & recursive lock sweep)
    import time
    if sys.platform == "win32":
        try:
            subprocess.run(["taskkill", "/F", "/IM", "git.exe"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=3)
        except Exception:
            pass
        time.sleep(0.2)

    def _sweep_git_locks():
        git_dir = os.path.join(repo_dir, ".git")
        if os.path.isdir(git_dir):
            for root, dirs, files in os.walk(git_dir):
                for f in files:
                    if f.endswith(".lock"):
                        lp = os.path.join(root, f)
                        for _ in range(3):
                            try:
                                os.chmod(lp, 0o777)
                                os.remove(lp)
                                break
                            except Exception:
                                time.sleep(0.15)

    _sweep_git_locks()

    run_cmd(["rebase", "--abort"], timeout=10)
    run_cmd(["merge", "--abort"], timeout=10)
    for stale_dir in [os.path.join(".git", "rebase-merge"), os.path.join(".git", "rebase-apply")]:
        dp = os.path.join(repo_dir, stale_dir)
        if os.path.exists(dp):
            shutil.rmtree(dp, ignore_errors=True)

    # 2. Author identity guarantee & SSL configuration
    run_cmd(["config", "http.sslBackend", "openssl"], timeout=10)
    run_cmd(["config", "http.version", "HTTP/1.1"], timeout=10)
    git_id = ["-c", "user.name=hzayed3030-cell", "-c", "user.email=hzayed3030@hotmail.com"]

    # 3. Determine current active branch
    r_br = run_cmd(["rev-parse", "--abbrev-ref", "HEAD"], timeout=10)
    current_branch = (r_br.stdout or "main").strip() or "main"

    # 4. Stage all files (with automatic lock retry)
    r_add = run_cmd(["add", "-A"], timeout=30)
    if r_add.returncode != 0 and "index.lock" in ((r_add.stdout or "") + (r_add.stderr or "")):
        time.sleep(0.4)
        _sweep_git_locks()
        time.sleep(0.2)
        r_add = run_cmd(["add", "-A"], timeout=30)
    log("git add -A", r_add)
    if r_add.returncode != 0:
        return False, "تعذر تجهيز الملفات (git add)", "\n\n".join(logs)

    # 4.5 Verification: Check if there are actual modifications in working tree / staged
    # Check if only profiles timestamp changed
    prof_path = os.path.join(repo_dir, "profiles.json")
    if os.path.exists(prof_path):
        try:
            with open(prof_path, "r", encoding="utf-8") as f:
                cur_p = json.load(f)
            r_head_p = run_cmd(["show", "HEAD:profiles.json"], timeout=8)
            if r_head_p.returncode == 0:
                head_p = json.loads(r_head_p.stdout)
                if _strip_ephemeral_profile_timestamps(cur_p) == _strip_ephemeral_profile_timestamps(head_p):
                    run_cmd(["restore", "--staged", "profiles.json", "profiles.json.bak"], timeout=5)
                    run_cmd(["restore", "profiles.json", "profiles.json.bak"], timeout=5)
        except Exception:
            pass

    r_diff_cached = run_cmd(["diff", "--cached", "--quiet"], timeout=10)
    has_staged_changes = (r_diff_cached.returncode != 0)
    
    # Check if local commits are ahead of remote
    r_ahead = run_cmd(["rev-list", f"origin/{current_branch}..HEAD", "--count"], timeout=10)
    try:
        ahead_count = int((r_ahead.stdout or "0").strip())
    except Exception:
        ahead_count = 0
    log(f"changes check: has_staged={has_staged_changes}, ahead_count={ahead_count}")

    if not has_staged_changes and ahead_count == 0:
        return True, "💡 لا توجد أي تعديلات جديدة في الملفات أو المشروعات لرفعها، المشروع على هذا الجهاز مطابق بالفعل لما هو موجود على GitHub.", "\n\n".join(logs)

    # 5. Commit changes only if there are actual staged modifications (clean commit without --allow-empty)
    if has_staged_changes:
        r_commit = run_cmd(git_id + ["commit", "-m", commit_msg], timeout=30)
        log("git commit", r_commit)
        if r_commit.returncode != 0 and "nothing to commit" not in (r_commit.stdout + r_commit.stderr).lower():
            return False, "تعذر حفظ التعديل محلياً (git commit)", "\n\n".join(logs)

    # 6. Push strategy: Direct Token Push first (if token provided), OR Fallback Standard Push (if other PC already has saved credentials)
    token = (custom_token or "").strip() or get_saved_github_token(repo_dir)
    pushed = False

    if token:
        # Token-based push (immune to GCM hang on fresh/unauthenticated machines)
        auth_url = f"https://x-access-token:{token}@github.com/hzayed3030-cell/Concrete-design.git"
        r_push = run_cmd(["-c", "credential.helper=", "push", auth_url, current_branch], timeout=60)
        log("git push (direct token)", r_push)
        if r_push.returncode == 0:
            pushed = True
        else:
            push_err = (r_push.stderr or r_push.stdout or "").lower()
            if any(k in push_err for k in ("fetch first", "non-fast-forward", "behind", "rejected")):
                log("syncing remote changes via merge -X ours")
                run_cmd(["fetch", auth_url, current_branch], timeout=45)
                r_merge = run_cmd(git_id + ["merge", "--no-edit", "-X", "ours", "FETCH_HEAD"], timeout=45)
                log("git merge -X ours FETCH_HEAD", r_merge)
                if r_merge.returncode != 0:
                    run_cmd(["merge", "--abort"], timeout=10)
                r_push2 = run_cmd(["-c", "credential.helper=", "push", auth_url, current_branch], timeout=60)
                log("git push retry after merge", r_push2)
                if r_push2.returncode == 0:
                    pushed = True
    else:
        # Standard push: Works out-of-the-box on other computers that already have GitHub credentials/GCM authenticated
        r_push_std = run_cmd(["push", "origin", current_branch], timeout=45)
        log("git push (standard system auth)", r_push_std)
        if r_push_std.returncode == 0:
            pushed = True
        else:
            push_err = (r_push_std.stderr or r_push_std.stdout or "").lower()
            if any(k in push_err for k in ("fetch first", "non-fast-forward", "behind", "rejected")):
                run_cmd(["fetch", "origin", current_branch], timeout=45)
                r_merge = run_cmd(git_id + ["merge", "--no-edit", "-X", "ours", f"origin/{current_branch}"], timeout=45)
                log("standard git merge -X ours", r_merge)
                if r_merge.returncode != 0:
                    run_cmd(["merge", "--abort"], timeout=10)
                r_push_std2 = run_cmd(["push", "origin", current_branch], timeout=45)
                log("standard push retry", r_push_std2)
                if r_push_std2.returncode == 0:
                    pushed = True

    if pushed:
        run_cmd(["update-ref", f"refs/remotes/origin/{current_branch}", f"refs/heads/{current_branch}"], timeout=10)
        return True, f"تم رفع وتحديث المشروع إلى GitHub بنجاح! باسم التعديل: «{commit_msg}»", "\n\n".join(logs)
    else:
        last_log = "\n\n".join(logs).lower()
        if not token and any(kw in last_log for kw in ["fatal: could not read", "empty reply", "authentication failed", "terminal prompts disabled", "exit=128", "exit=1", "401", "403"]):
            return False, "⚠️ هذا الجهاز غير مسجل الدخول إلى GitHub بعد. يرجى إدخال رمز Personal Access Token لمرة واحدة لحفظه محلياً وإتمام الرفع بنجاح.", "\n\n".join(logs)
        if token and any(kw in last_log for kw in ["bad credentials", "invalid username", "authentication failed", "401", "403"]):
            return False, "❌ فشل الرفع: رمز GitHub Token غير صحيح أو منتهي الصلاحية أو يفتقر لصلاحية repo. يرجى تجديد الرمز وإعادة المحاولة.", "\n\n".join(logs)
        return False, "تعذر إرسال التحديثات إلى مستودع GitHub (تحقق من اتصال الإنترنت أو صلاحيات الرمز)", "\n\n".join(logs)


@st.cache_data(ttl=600, show_spinner=False)
def _read_github_repo_url_fast(repo_dir: str) -> str:
    """Fast zero-subprocess read of GitHub remote URL directly from .git/config."""
    default_url = "https://github.com/hzayed3030-cell/Concrete-design"
    try:
        git_cfg_path = os.path.join(repo_dir, ".git", "config")
        if os.path.isfile(git_cfg_path):
            with open(git_cfg_path, "r", encoding="utf-8", errors="ignore") as f:
                in_origin = False
                for raw_line in f:
                    line = raw_line.strip()
                    if line.startswith("["):
                        in_origin = (line.lower() == '[remote "origin"]')
                    elif in_origin and line.lower().startswith("url"):
                        parts = line.split("=", 1)
                        if len(parts) == 2:
                            url = parts[1].strip()
                            if url.endswith(".git"):
                                url = url[:-4]
                            if url.startswith("git@github.com:"):
                                url = "https://github.com/" + url[len("git@github.com:"):]
                            if url:
                                return url
    except Exception:
        pass
    return default_url


def get_github_repo_url():
    cached = st.session_state.get("_cached_github_repo_url")
    if cached:
        return cached
    url = _read_github_repo_url_fast(app_dir)
    st.session_state["_cached_github_repo_url"] = url
    return url


def _strip_ephemeral_profile_timestamps(obj):
    """Recursively strip volatile runtime timestamps from profile dictionaries for pure data comparison."""
    if isinstance(obj, dict):
        return {
            k: _strip_ephemeral_profile_timestamps(v)
            for k, v in obj.items()
            if k not in ("updated_at", "last_used_at", "timestamp", "last_opened")
        }
    elif isinstance(obj, list):
        return [_strip_ephemeral_profile_timestamps(x) for x in obj]
    return obj


def check_has_unpushed_changes(repo_dir: str):
    """
    Checks if there are real changes to push (code, new/deleted files, or project data changes).
    Ignores ephemeral runtime timestamp updates in profiles.json / profiles.json.bak / user_settings.json.
    Returns: (has_changes: bool, info_message: str)
    """
    git_env = os.environ.copy()
    git_env["GIT_TERMINAL_PROMPT"] = "0"
    git_env["GCM_INTERACTIVE"] = "never"

    try:
        # Check 1: Branch ahead of origin
        res_br = subprocess.run(
            ["git", "rev-parse", "--abbrev-ref", "HEAD"],
            cwd=repo_dir,
            env=git_env,
            capture_output=True,
            text=True,
            timeout=8
        )
        current_branch = (res_br.stdout or "main").strip() or "main"

        res_ahead = subprocess.run(
            ["git", "rev-list", f"origin/{current_branch}..HEAD", "--count"],
            cwd=repo_dir,
            env=git_env,
            capture_output=True,
            text=True,
            timeout=8
        )
        try:
            ahead_count = int((res_ahead.stdout or "0").strip())
        except Exception:
            ahead_count = 0

        if ahead_count > 0:
            return True, ""

        # Check 2: Working tree / staged modifications
        res_stat = subprocess.run(
            ["git", "status", "--porcelain"],
            cwd=repo_dir,
            env=git_env,
            capture_output=True,
            text=True,
            timeout=10
        )
        status_lines = [line.strip() for line in (res_stat.stdout or "").splitlines() if line.strip()]
        if not status_lines:
            return False, "💡 لا توجد أي تعديلات جديدة في الملفات أو المشروعات لرفعها، المشروع على هذا الجهاز مطابق بالفعل لما هو موجود على GitHub."

        real_files_changed = []
        profiles_changed = False

        for line in status_lines:
            parts = line.split(maxsplit=1)
            if len(parts) == 2:
                path = parts[1].strip('"').strip("'")
                norm_path = os.path.normpath(path).replace("\\", "/")
                basename = os.path.basename(norm_path)
                if basename in ("profiles.json", "profiles.json.bak"):
                    profiles_changed = True
                elif basename == "user_settings.json":
                    continue
                else:
                    real_files_changed.append(norm_path)
            else:
                real_files_changed.append(line)

        # If any code, module, template or other file changed -> REAL CHANGE
        if real_files_changed:
            return True, ""

        # If only profiles.json / profiles.json.bak changed, check if actual project data changed
        if profiles_changed:
            prof_path = os.path.join(repo_dir, "profiles.json")
            if os.path.exists(prof_path):
                with open(prof_path, "r", encoding="utf-8") as f:
                    cur_prof = json.load(f)
                res_head = subprocess.run(
                    ["git", "show", "HEAD:profiles.json"],
                    cwd=repo_dir,
                    env=git_env,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    timeout=8
                )
                if res_head.returncode == 0:
                    head_prof = json.loads(res_head.stdout)
                    if _strip_ephemeral_profile_timestamps(cur_prof) != _strip_ephemeral_profile_timestamps(head_prof):
                        return True, ""
                    else:
                        # Project data is identical, only timestamps changed!
                        # Silently revert the volatile timestamp modifications
                        subprocess.run(["git", "restore", "profiles.json", "profiles.json.bak"], cwd=repo_dir, env=git_env, capture_output=True, timeout=5)
                        return False, "💡 لا توجد أي تعديلات جديدة في الملفات أو المشروعات لرفعها، المشروع على هذا الجهاز مطابق بالفعل لما هو موجود على GitHub."

        return False, "💡 لا توجد أي تعديلات جديدة في الملفات أو المشروعات لرفعها، المشروع على هذا الجهاز مطابق بالفعل لما هو موجود على GitHub."

    except Exception:
        return True, ""


def check_local_code_newer_than_github(repo_dir: str, custom_token: str = None) -> dict:
    """Fast, non-hanging check to determine whether the local workspace has uncommitted
    code modifications or unpushed local commits ahead of origin/<branch>.
    Excludes auto-managed profile/settings JSON files (profiles.json, profiles.json.bak, user_settings.json).
    """
    info = {
        "is_local_newer": False,
        "modified_files": [],
        "ahead_count": 0,
        "behind_count": 0,
        "branch": "main",
        "fetched": False,
    }
    try:
        if not os.path.isdir(os.path.join(repo_dir, ".git")):
            return info

        git_env = os.environ.copy()
        git_env["PYTHONIOENCODING"] = "utf-8"
        git_env["LC_ALL"] = "C.UTF-8"
        git_env["GIT_TERMINAL_PROMPT"] = "0"
        git_env["GCM_INTERACTIVE"] = "never"
        git_env["GIT_ASKPASS"] = ""

        def _run_chk(args, timeout=8):
            try:
                p = subprocess.Popen(
                    ["git"] + args,
                    cwd=repo_dir,
                    env=git_env,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                )
                try:
                    out, err = p.communicate(timeout=timeout)
                    return subprocess.CompletedProcess(p.args, p.returncode, out, err)
                except subprocess.TimeoutExpired:
                    try:
                        p.kill()
                    except Exception:
                        pass
                    return subprocess.CompletedProcess(p.args, 124, "", "timeout")
            except Exception as ex:
                return subprocess.CompletedProcess(["git"] + args, 1, "", str(ex))

        r_br = _run_chk(["rev-parse", "--abbrev-ref", "HEAD"], timeout=4)
        cur_br = (r_br.stdout or "main").strip() or "main"
        if cur_br == "HEAD":
            cur_br = "main"
        info["branch"] = cur_br

        # 1. Inspect uncommitted local code modifications (ignore auto-managed settings/profile files)
        _ignored_auto_files = {"profiles.json", "profiles.json.bak", "user_settings.json"}
        r_st = _run_chk(["status", "--porcelain"], timeout=6)
        mod_files = []
        if r_st.returncode == 0:
            for raw_ln in (r_st.stdout or "").splitlines():
                if len(raw_ln) < 4:
                    continue
                xy = raw_ln[:2]
                fpath = raw_ln[3:].strip().strip('"').replace("\\", "/")
                if " -> " in fpath:
                    fpath = fpath.split(" -> ")[-1].strip().strip('"').replace("\\", "/")
                if not fpath or fpath in _ignored_auto_files:
                    continue
                if xy == "??":
                    # Only treat untracked Python source files as local code edits
                    if fpath.endswith(".py"):
                        mod_files.append(fpath)
                else:
                    mod_files.append(fpath)
        info["modified_files"] = mod_files

        # 2. Refresh origin/<branch> silently if online so ahead/behind counts are accurate
        remote_ref = f"refs/remotes/origin/{cur_br}"
        refspec = f"+refs/heads/{cur_br}:{remote_ref}"
        token = (custom_token or "").strip() or get_saved_github_token(repo_dir)
        fetched = False
        if token:
            auth_url = f"https://x-access-token:{token}@github.com/hzayed3030-cell/Concrete-design.git"
            rf = _run_chk(["-c", "credential.helper=", "fetch", "--no-tags", "--quiet", auth_url, refspec], timeout=8)
            if rf.returncode == 0:
                fetched = True
        if not fetched:
            rf2 = _run_chk(["fetch", "--no-tags", "--quiet", "origin", refspec], timeout=8)
            if rf2.returncode == 0:
                fetched = True
        info["fetched"] = fetched

        # 3. Compare HEAD vs origin/<branch>
        r_ahead = _run_chk(["rev-list", "--count", f"{remote_ref}..HEAD"], timeout=4)
        if r_ahead.returncode == 0:
            info["ahead_count"] = int((r_ahead.stdout or "0").strip() or "0")
        r_behind = _run_chk(["rev-list", "--count", f"HEAD..{remote_ref}"], timeout=4)
        if r_behind.returncode == 0:
            info["behind_count"] = int((r_behind.stdout or "0").strip() or "0")

        info["is_local_newer"] = bool(len(mod_files) > 0 or info["ahead_count"] > 0)
    except Exception:
        pass
    return info


def pull_project_from_github(repo_dir: str, custom_token: str = None, mode: str = "merge"):
    """
    Executes a clean, rock-solid, non-hanging Git pull from GitHub.
    mode:
      - 'merge' (default): stashes local uncommitted edits, merges origin/<branch> cleanly (--no-edit),
        and re-applies local edits via stash pop. If a line-level conflict occurs, safely aborts/restores
        without silently dropping local edits and returns clear Arabic conflict diagnostics.
      - 'overwrite': backs up any local uncommitted edits into git stash (without popping them), fetches
        origin/<branch>, and resets local HEAD + working tree cleanly to the exact GitHub version.
    Returns: (success: bool, user_message: str, detailed_log: str)
    """
    git_env = os.environ.copy()
    git_env["PYTHONIOENCODING"] = "utf-8"
    git_env["LC_ALL"] = "C.UTF-8"
    git_env["GIT_TERMINAL_PROMPT"] = "0"
    git_env["GCM_INTERACTIVE"] = "never"
    git_env["GIT_ASKPASS"] = ""

    logs = []
    def log(step, res=None):
        line = f"[{step}]"
        if res is not None:
            line += f" exit={res.returncode}"
            if (res.stdout or "").strip():
                line += f"\n  STDOUT: {(res.stdout or '').strip()}"
            if (res.stderr or "").strip():
                line += f"\n  STDERR: {(res.stderr or '').strip()}"
        logs.append(line)

    def run_cmd(args, timeout=40):
        try:
            p = subprocess.Popen(
                ["git"] + args,
                cwd=repo_dir,
                env=git_env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            try:
                stdout, stderr = p.communicate(timeout=timeout)
                return subprocess.CompletedProcess(p.args, p.returncode, stdout, stderr)
            except subprocess.TimeoutExpired:
                try:
                    subprocess.run(
                        ["taskkill", "/F", "/T", "/PID", str(p.pid)],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        timeout=5
                    )
                except Exception:
                    p.kill()
                try:
                    stdout, stderr = p.communicate(timeout=2)
                except Exception:
                    stdout, stderr = "", "تم إنهاء العملية لتجاوز المهلة الزمنية (Process timed out)."
                return subprocess.CompletedProcess(p.args, 124, stdout, f"Timeout after {timeout}s: " + stderr)
        except Exception as ex:
            return subprocess.CompletedProcess(["git"] + args, 1, "", str(ex))

    # 1. Clean stale locks & interrupted states
    import time
    if sys.platform == "win32":
        try:
            subprocess.run(["taskkill", "/F", "/IM", "git.exe"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=3)
        except Exception:
            pass
        time.sleep(0.2)

    def _sweep_git_locks():
        git_dir = os.path.join(repo_dir, ".git")
        if os.path.isdir(git_dir):
            for root, dirs, files in os.walk(git_dir):
                for f in files:
                    if f.endswith(".lock"):
                        lp = os.path.join(root, f)
                        for _ in range(3):
                            try:
                                os.chmod(lp, 0o777)
                                os.remove(lp)
                                break
                            except Exception:
                                time.sleep(0.15)

    _sweep_git_locks()

    run_cmd(["rebase", "--abort"], timeout=10)
    run_cmd(["merge", "--abort"], timeout=10)

    # 2. Guarantee SSL backend & HTTP version
    run_cmd(["config", "http.sslBackend", "openssl"], timeout=10)
    run_cmd(["config", "http.version", "HTTP/1.1"], timeout=10)

    # 3. Discard local tracking changes on profile/settings files
    files_to_restore = ["profiles.json", "profiles.json.bak", "user_settings.json"]
    existing_restore_files = [f for f in files_to_restore if os.path.exists(os.path.join(repo_dir, f))]
    if existing_restore_files:
        r_restore = run_cmd(["restore"] + existing_restore_files, timeout=15)
        log(f"git restore {' '.join(existing_restore_files)}", r_restore)
        if r_restore.returncode != 0:
            r_co = run_cmd(["checkout", "--"] + existing_restore_files, timeout=15)
            log(f"git checkout -- {' '.join(existing_restore_files)} fallback", r_co)

    # 3.5 Auto-stash any remaining local modifications (code files, etc.) so pull/reset never aborts
    _stash_lbl = (
        f"backup_before_pull_older_{int(time.time())}"
        if mode == "overwrite"
        else "auto_stash_before_pull"
    )
    r_stash = run_cmd(["stash", "push", "-m", _stash_lbl], timeout=20)
    has_stash = (r_stash.returncode == 0 and "No local changes to save" not in (r_stash.stdout + r_stash.stderr))
    if has_stash:
        log(f"git stash push ({_stash_lbl})", r_stash)

    # 4. Determine current active branch
    r_br = run_cmd(["rev-parse", "--abbrev-ref", "HEAD"], timeout=10)
    current_branch = (r_br.stdout or "main").strip() or "main"
    if current_branch == "HEAD":
        current_branch = "main"

    # 5. Fetch / Pull strategy (Token auth if available, standard origin fallback otherwise)
    token = (custom_token or "").strip() or get_saved_github_token(repo_dir)
    auth_url = f"https://x-access-token:{token}@github.com/hzayed3030-cell/Concrete-design.git" if token else ""
    _restart_note = (
        "\n\n🔄 **جاري اعادة التشغيل اللازمة بعد سحب التعديلات** "
        "لضمان تحميل جميع التعديلات البرمجية المحدّثة في الذاكرة بشكل نظيف وكامل."
    )

    if mode == "overwrite":
        fetched = False
        if token:
            r_fetch = run_cmd(["-c", "credential.helper=", "fetch", "--no-tags", auth_url, current_branch], timeout=60)
            log("git fetch (token auth - overwrite mode)", r_fetch)
            if r_fetch.returncode == 0:
                fetched = True
        if not fetched:
            r_fetch_std = run_cmd(["fetch", "--no-tags", "origin", current_branch], timeout=45)
            log("git fetch (origin fallback - overwrite mode)", r_fetch_std)
            if r_fetch_std.returncode == 0:
                fetched = True

        if fetched:
            r_rst = run_cmd(["reset", "--hard", "FETCH_HEAD"], timeout=20)
            log("git reset --hard FETCH_HEAD", r_rst)
            if r_rst.returncode == 0:
                run_cmd(["update-ref", f"refs/remotes/origin/{current_branch}", "HEAD"], timeout=10)
                try:
                    load_settings()
                except Exception:
                    pass
                backup_note = " (وتم حفظ نسخة احتياطية من تعديلاتك المحلية السابقة في git stash)" if has_stash else ""
                msg = f"تم سحب النسخة المرفوعة على GitHub واستبدال التعديلات المحلية بنجاح{backup_note}!{_restart_note}"
                return True, msg, "\n\n".join(logs)

        if has_stash:
            run_cmd(["stash", "pop"], timeout=20)
        last_log = "\n\n".join(logs).lower()
        if not token and any(kw in last_log for kw in ["fatal: could not read", "empty reply", "authentication failed", "terminal prompts disabled", "exit=128", "exit=1", "401", "403"]):
            return False, "⚠️ هذا الجهاز يحتاج رمز Personal Access Token للوصول إلى GitHub. يرجى إدخال الرمز من زر (Update git hub) أولاً.", "\n\n".join(logs)
        return False, "تعذر سحب النسخة من GitHub (تحقق من اتصال الإنترنت أو الصلاحيات).", "\n\n".join(logs)

    # Default / 'merge' mode: merge remote commits with local commits & re-apply local uncommitted edits
    pulled = False
    merge_conflict = False
    stdout_result = ""

    if token:
        r_pull = run_cmd(["-c", "credential.helper=", "pull", "--no-edit", auth_url, current_branch], timeout=60)
        log("git pull --no-edit (token auth)", r_pull)
        if r_pull.returncode == 0:
            pulled = True
            stdout_result = r_pull.stdout or ""
        elif "CONFLICT" in ((r_pull.stdout or "") + (r_pull.stderr or "")):
            merge_conflict = True
        else:
            r_pull_std = run_cmd(["pull", "--no-edit", "origin", current_branch], timeout=45)
            log("git pull --no-edit (origin standard fallback)", r_pull_std)
            if r_pull_std.returncode == 0:
                pulled = True
                stdout_result = r_pull_std.stdout or ""
            elif "CONFLICT" in ((r_pull_std.stdout or "") + (r_pull_std.stderr or "")):
                merge_conflict = True
    else:
        r_pull_std = run_cmd(["pull", "--no-edit", "origin", current_branch], timeout=45)
        log("git pull --no-edit (origin standard)", r_pull_std)
        if r_pull_std.returncode == 0:
            pulled = True
            stdout_result = r_pull_std.stdout or ""
        elif "CONFLICT" in ((r_pull_std.stdout or "") + (r_pull_std.stderr or "")):
            merge_conflict = True

    if merge_conflict:
        r_cf = run_cmd(["diff", "--name-only", "--diff-filter=U"], timeout=10)
        cf_files = [ln.strip() for ln in (r_cf.stdout or "").splitlines() if ln.strip()]
        run_cmd(["merge", "--abort"], timeout=15)
        if has_stash:
            run_cmd(["stash", "pop"], timeout=20)
        cf_str = f" ({'، '.join(cf_files)})" if cf_files else ""
        return (
            False,
            f"⚠️ تعذر الدمج التلقائي لوجود تعارض مباشر على نفس الأسطر مع نسخة GitHub{cf_str}. تم إلغاء الدمج بأمان والإبقاء على كودك المحلي كما هو دون فقدان.",
            "\n\n".join(logs),
        )

    if pulled:
        run_cmd(["update-ref", f"refs/remotes/origin/{current_branch}", "FETCH_HEAD"], timeout=10)
        if has_stash:
            r_pop = run_cmd(["stash", "pop"], timeout=20)
            log("git stash pop", r_pop)
            if r_pop.returncode != 0:
                r_cf2 = run_cmd(["diff", "--name-only", "--diff-filter=U"], timeout=10)
                cf_files2 = [ln.strip() for ln in (r_cf2.stdout or "").splitlines() if ln.strip()]
                run_cmd(["reset", "--hard", "HEAD"], timeout=15)
                log("git stash pop conflict -> preserved stash and restored clean pulled state")
                try:
                    load_settings()
                except Exception:
                    pass
                cf_str2 = f" ({'، '.join(cf_files2)})" if cf_files2 else ""
                return (
                    False,
                    f"⚠️ تم سحب نسخة GitHub ولكن حدث تعارض مباشر عند دمج تعديلاتك المحلية{cf_str2}. تعديلاتك محفوظة بأمان داخل git stash (باسم auto_stash_before_pull) ولم تُفقد، ويمكنك مراجعتها أو حل التعارض يدوياً.",
                    "\n\n".join(logs),
                )
        try:
            load_settings()
        except Exception:
            pass

        if "already up to date" in stdout_result.lower() and not has_stash:
            msg = "المشروع على هذا الجهاز محدث بالفعل ومطابق تماماً لأحدث نسخة على GitHub! (Already up to date)"
        elif "already up to date" in stdout_result.lower() and has_stash:
            msg = f"تمت مراجعة GitHub والاحتفاظ بتعديلاتك المحلية المدمجة بنجاح!{_restart_note}"
        else:
            if has_stash:
                msg = f"تم الدمج بنجاح بين تعديلاتك الحالية وأحدث التعديلات المسحوبة من GitHub!{_restart_note}"
            else:
                msg = f"تم سحب أحدث التعديلات والمشاريع بنجاح من GitHub وتحديث التطبيق!{_restart_note}"
        return True, msg, "\n\n".join(logs)
    else:
        if has_stash:
            run_cmd(["stash", "pop"], timeout=20)
        last_log = "\n\n".join(logs).lower()
        if not token and any(kw in last_log for kw in ["fatal: could not read", "empty reply", "authentication failed", "terminal prompts disabled", "exit=128", "exit=1", "401", "403"]):
            return False, "⚠️ هذا الجهاز يحتاج رمز Personal Access Token للوصول إلى GitHub. يرجى إدخال الرمز من زر (Update git hub) أولاً.", "\n\n".join(logs)
        return False, "تعذر سحب التحديثات من GitHub (تحقق من اتصال الإنترنت أو وجود تعارض)", "\n\n".join(logs)


def check_github_updates_available(repo_dir: str) -> dict:
    """Fast, non-blocking startup check to detect if GitHub remote has newer commits
    not yet pulled to this local machine. Never modifies working tree files.
    Returns status in: 'has_updates', 'up_to_date', 'offline', or 'no_git'.
    """
    result = {
        "status": "offline",
        "has_updates": False,
        "behind_count": 0,
        "latest_msg": "",
        "branch": "main",
        "checked": False,
    }
    try:
        if not os.path.isdir(os.path.join(repo_dir, ".git")):
            result["status"] = "no_git"
            return result

        # Quick connectivity check to GitHub (avoids waiting for long git timeouts when offline)
        import socket
        try:
            with socket.create_connection(("github.com", 443), timeout=2.5):
                pass
        except Exception:
            result["status"] = "offline"
            return result

        git_env = os.environ.copy()
        git_env["PYTHONIOENCODING"] = "utf-8"
        git_env["LC_ALL"] = "C.UTF-8"
        git_env["GIT_TERMINAL_PROMPT"] = "0"
        git_env["GCM_INTERACTIVE"] = "never"
        git_env["GIT_ASKPASS"] = ""

        popen_kwargs = {
            "cwd": repo_dir,
            "env": git_env,
            "stdin": subprocess.DEVNULL,
            "stdout": subprocess.PIPE,
            "stderr": subprocess.PIPE,
            "text": True,
            "encoding": "utf-8",
            "errors": "replace",
        }
        if sys.platform == "win32":
            popen_kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)

        def _run_quick(args, timeout=5):
            try:
                p = subprocess.Popen(["git"] + args, **popen_kwargs)
                try:
                    stdout, stderr = p.communicate(timeout=timeout)
                    return subprocess.CompletedProcess(p.args, p.returncode, stdout, stderr)
                except subprocess.TimeoutExpired:
                    try:
                        p.kill()
                    except Exception:
                        pass
                    try:
                        p.communicate(timeout=1)
                    except Exception:
                        pass
                    return subprocess.CompletedProcess(p.args, 124, "", "timeout")
            except Exception as ex:
                return subprocess.CompletedProcess(["git"] + args, 1, "", str(ex))

        # 1. Active branch name
        r_br = _run_quick(["rev-parse", "--abbrev-ref", "HEAD"], timeout=3)
        current_branch = (r_br.stdout or "main").strip() or "main"
        if current_branch == "HEAD":
            current_branch = "main"
        result["branch"] = current_branch

        # 2. Fetch remote branch ref cleanly without touching local files
        remote_ref = f"refs/remotes/origin/{current_branch}"
        refspec = f"{current_branch}:{remote_ref}"
        token = get_saved_github_token(repo_dir)
        fetched = False

        if token:
            auth_url = f"https://x-access-token:{token}@github.com/hzayed3030-cell/Concrete-design.git"
            r_fetch = _run_quick(["-c", "credential.helper=", "fetch", "--no-tags", "--quiet", auth_url, refspec], timeout=6)
            if r_fetch.returncode == 0:
                fetched = True

        if not fetched:
            r_fetch_std = _run_quick(["fetch", "--no-tags", "--quiet", "origin", current_branch], timeout=6)
            if r_fetch_std.returncode == 0:
                fetched = True

        if not fetched:
            result["status"] = "offline"
            return result

        result["checked"] = True

        # 3. Count commits on origin/<branch> that are not in local HEAD
        r_cnt = _run_quick(["rev-list", "--count", f"HEAD..{remote_ref}"], timeout=3)
        if r_cnt.returncode == 0:
            behind_count = int((r_cnt.stdout or "0").strip() or "0")
            result["behind_count"] = behind_count
            if behind_count > 0:
                result["has_updates"] = True
                result["status"] = "has_updates"
                r_msg = _run_quick(["log", "-1", "--pretty=%s", remote_ref], timeout=3)
                if r_msg.returncode == 0:
                    result["latest_msg"] = (r_msg.stdout or "").strip()
            else:
                result["status"] = "up_to_date"
        else:
            result["status"] = "offline"
    except Exception:
        result["status"] = "offline"
    return result


def _dialog_kwargs_no_dismiss(width: str = "small") -> dict:
    """Returns st.dialog kwargs with dismissible=False when supported by the installed Streamlit version."""
    import inspect
    kw = {"width": width}
    try:
        params = inspect.signature(st.dialog).parameters
        if "dismissible" in params:
            kw["dismissible"] = False
    except Exception:
        pass
    return kw


def _play_github_update_whistle() -> None:
    """Emits a single crisp whistle immediately BEFORE showing the GitHub updates dialog.
    Uses Windows winsound.Beep synchronously (0.28s) so it fires right before the dialog
    appears on screen and bypasses browser autoplay restrictions; falls back to browser
    play_warning_sound() if winsound is unavailable.
    """
    played_native = False
    if sys.platform == "win32":
        try:
            import winsound
            winsound.Beep(2600, 280)
            played_native = True
        except Exception:
            played_native = False
    if not played_native:
        st.session_state["_gh_update_whistle_browser_fallback"] = True


@st.dialog("🔔 تنبيه تحديثات GitHub", **_dialog_kwargs_no_dismiss("small"))
def _show_github_startup_update_dialog():
    import html as _html
    if st.session_state.pop("_gh_update_whistle_browser_fallback", False):
        try:
            play_warning_sound(force=True)
        except Exception:
            pass
    info = st.session_state.get("_gh_startup_update_info", {}) or {}
    behind_count = int(info.get("behind_count", 0) or 0)
    latest_msg = str(info.get("latest_msg", "") or "").strip()
    latest_msg_html = ""
    if behind_count > 0:
        msg_part = f" — آخر تعديل: «{_html.escape(latest_msg)}»" if latest_msg else ""
        latest_msg_html = (
            f"<div style='margin-top: 10px; font-size: 0.92rem; color: #cbd5e1; "
            f"background: rgba(15, 23, 42, 0.55); border: 1px solid rgba(56, 189, 248, 0.3); "
            f"border-radius: 8px; padding: 8px 12px;'>"
            f"عدد التحديثات الجديدة: <b>{behind_count}</b>{msg_part}"
            f"</div>"
        )

    st.markdown(
        f"""
        <style>
            div[data-testid="stDialog"] button[aria-label="Close"],
            div[role="dialog"] button[aria-label="Close"] {{
                display: none !important;
                visibility: hidden !important;
                pointer-events: none !important;
            }}
        </style>
        <div dir="rtl" style="
            text-align: center;
            padding: 16px 14px 12px 14px;
            border-radius: 12px;
            background: linear-gradient(135deg, rgba(15, 23, 42, 0.92), rgba(30, 41, 59, 0.92));
            border: 1.5px solid rgba(56, 189, 248, 0.55);
            margin-bottom: 16px;
        ">
            <div style="font-size: 2rem; margin-bottom: 8px;">☁️⬇️</div>
            <div style="font-size: 1.15rem; font-weight: 700; color: #f8fafc; line-height: 1.65;">
                يوجد تحديثات في منصة GitHub لم يتم سحبها حالياً على هذا الجهاز
            </div>
            {latest_msg_html}
        </div>
        """,
        unsafe_allow_html=True,
    )

    err_info = st.session_state.get("_gh_startup_pull_error")
    if err_info:
        st.error(f"❌ {err_info.get('msg', 'تعذر سحب التحديثات من GitHub')}")
        if err_info.get("log"):
            with st.expander("🔍 تفاصيل التشخيص الفني (Git Log)", expanded=False):
                st.code(err_info["log"], language="text")

    c1, c2 = st.columns([1.6, 1.0])
    with c1:
        btn_pull = st.button(
            "⬇️ اسحب التحديثات من Github",
            type="primary",
            use_container_width=True,
            key="btn_startup_gh_pull_now",
        )
    with c2:
        btn_cancel = st.button(
            "إلغاء",
            use_container_width=True,
            key="btn_startup_gh_pull_cancel",
        )

    if btn_pull:
        active_pull_token = get_saved_github_token(app_dir)
        with st.spinner("⏳ جاري فحص التعديلات المحلية مقارنةً بمنصة GitHub..."):
            local_chk = check_local_code_newer_than_github(app_dir, custom_token=active_pull_token)
        if local_chk.get("is_local_newer"):
            st.session_state["_gh_pull_older_ctx"] = {
                "local_info": local_chk,
                "token": active_pull_token,
                "source": "startup",
            }
            st.session_state.pop("_gh_pull_older_err", None)
            st.session_state["_gh_startup_modal_state"] = "confirm_pull_older"
            st.rerun()
        with st.spinner("⏳ جاري سحب أحدث التحديثات والمشروعات من مستودع GitHub..."):
            try:
                success, user_msg, detailed_log = pull_project_from_github(app_dir, custom_token=active_pull_token, mode="merge")
                if success:
                    st.session_state["_gh_startup_modal_state"] = "done"
                    st.session_state.pop("_gh_startup_pull_error", None)
                    st.session_state["pm_git_pull_confirm"] = False
                    st.session_state["show_git_pull_form"] = False
                    st.session_state["pm_git_pull_success_modal"] = True
                    st.session_state["pm_git_pull_output"] = str(user_msg or "").split("\n")[0].strip()
                    st.session_state.pop("git_pull_success_msg", None)
                    st.rerun()
                else:
                    st.session_state["_gh_startup_pull_error"] = {"msg": user_msg, "log": detailed_log}
                    st.rerun()
            except Exception as ex:
                st.session_state["_gh_startup_pull_error"] = {"msg": f"حدث خطأ أثناء سحب التعديلات: {ex}", "log": ""}
                st.rerun()

    if btn_cancel:
        st.session_state.pop("_gh_startup_pull_error", None)
        st.session_state["_gh_startup_modal_state"] = "cancelled_warning"
        st.rerun()


@st.dialog("⚠️ تحذير — لم يتم سحب التحديثات", **_dialog_kwargs_no_dismiss("small"))
def _show_github_startup_cancelled_dialog():
    st.markdown(
        """
        <style>
            div[data-testid="stDialog"] button[aria-label="Close"],
            div[role="dialog"] button[aria-label="Close"] {
                display: none !important;
                visibility: hidden !important;
                pointer-events: none !important;
            }
        </style>
        <div dir="rtl" style="
            text-align: center;
            padding: 22px 18px;
            border-radius: 12px;
            background: linear-gradient(135deg, #991b1b, #dc2626);
            border: 2px solid #fca5a5;
            box-shadow: 0 8px 24px rgba(220, 38, 38, 0.35);
            margin-bottom: 18px;
        ">
            <div style="font-size: 2rem; margin-bottom: 8px;">🚨</div>
            <div style="font-size: 1.15rem; font-weight: 700; color: #ffffff; line-height: 1.7;">
                لم يتم سحب التعديلات من منصة GitHub — أنت تعمل حالياً على النسخة القديمة على هذا الجهاز
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )
    _, c_ok, _ = st.columns([1.0, 1.4, 1.0])
    with c_ok:
        if st.button("OK", type="primary", use_container_width=True, key="btn_startup_gh_cancel_ok"):
            st.session_state["_gh_startup_modal_state"] = "done"
            st.rerun()


@st.dialog("📡 تنبيه اتصال الإنترنت", **_dialog_kwargs_no_dismiss("small"))
def _show_github_startup_offline_dialog():
    st.markdown(
        """
        <style>
            div[data-testid="stDialog"] button[aria-label="Close"],
            div[role="dialog"] button[aria-label="Close"] {
                display: none !important;
                visibility: hidden !important;
                pointer-events: none !important;
            }
        </style>
        <div dir="rtl" style="
            text-align: center;
            padding: 22px 18px;
            border-radius: 12px;
            background: linear-gradient(135deg, #92400e, #b45309);
            border: 2px solid #fcd34d;
            box-shadow: 0 8px 24px rgba(180, 83, 9, 0.35);
            margin-bottom: 18px;
        ">
            <div style="font-size: 2rem; margin-bottom: 8px;">📡⚠️</div>
            <div style="font-size: 1.15rem; font-weight: 700; color: #ffffff; line-height: 1.7;">
                الجهاز غير متصل بالانترنت .. لا يمكن التعرف ان هناك تحديثات علي منصة Git Hub ام لا
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )
    _, c_ok, _ = st.columns([1.0, 1.4, 1.0])
    with c_ok:
        if st.button("OK", type="primary", use_container_width=True, key="btn_startup_gh_offline_ok"):
            st.session_state["_gh_startup_modal_state"] = "done"
            st.rerun()


@st.dialog("✅ حالة التحديثات — GitHub", **_dialog_kwargs_no_dismiss("small"))
def _show_github_startup_up_to_date_dialog():
    import time as _t_gh_utd
    st.markdown(
        """
        <style>
            div[data-testid="stDialog"] button[aria-label="Close"],
            div[role="dialog"] button[aria-label="Close"] {
                display: none !important;
                visibility: hidden !important;
                pointer-events: none !important;
            }
            @keyframes ghUtdBarShrink {
                from { width: 100%; }
                to { width: 0%; }
            }
        </style>
        <div dir="rtl" style="
            text-align: center;
            padding: 22px 18px 18px 18px;
            border-radius: 12px;
            background: linear-gradient(135deg, #065f46, #047857);
            border: 2px solid #6ee7b7;
            box-shadow: 0 8px 24px rgba(4, 120, 87, 0.35);
        ">
            <div style="font-size: 2rem; margin-bottom: 8px;">✅</div>
            <div style="font-size: 1.15rem; font-weight: 700; color: #ffffff; line-height: 1.7;">
                لاتوجد تحديثات حاليا علي منصة Git Hub
            </div>
            <div style="margin-top: 14px; width: 100%; height: 5px; background: rgba(255,255,255,0.22); border-radius: 99px; overflow: hidden;">
                <div style="height: 100%; background: #a7f3d0; animation: ghUtdBarShrink 3s linear forwards;"></div>
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )
    _t_gh_utd.sleep(3)
    st.session_state["_gh_startup_modal_state"] = "done"
    st.rerun()


@st.dialog("🚨 تحذير — الكود الحالي أحدث من GitHub", **_dialog_kwargs_no_dismiss("medium"))
def _show_github_pull_older_confirm_dialog():
    import html as _html
    play_warning_sound()

    ctx = st.session_state.get("_gh_pull_older_ctx", {}) or {}
    local_info = ctx.get("local_info", {}) or {}
    active_tok = ctx.get("token", "") or get_saved_github_token(app_dir)
    mod_files = list(local_info.get("modified_files", []) or [])
    ahead_cnt = int(local_info.get("ahead_count", 0) or 0)
    behind_cnt = int(local_info.get("behind_count", 0) or 0)

    detail_lines = []
    if mod_files:
        shown = mod_files[:6]
        extra = f" (+{len(mod_files) - 6} ملفات أخرى)" if len(mod_files) > 6 else ""
        files_badges = " ، ".join(f"<code style='background:rgba(0,0,0,0.35); color:#fef08a; padding:1px 6px; border-radius:4px;' dir='ltr'>{_html.escape(f)}</code>" for f in shown)
        detail_lines.append(f"• <b>ملفات كود معدّلة محلياً لم تُرفع بعد:</b> {files_badges}{extra}")
    if ahead_cnt > 0:
        detail_lines.append(f"• <b>تعديلات محفوظة محلياً (Commits) أحدث من GitHub:</b> {ahead_cnt}")
    if behind_cnt > 0:
        detail_lines.append(f"• <b>تعديلات موجودة على GitHub لم تُسحب بعد:</b> {behind_cnt}")

    details_html = ""
    if detail_lines:
        details_html = (
            "<div dir='rtl' style='margin-top: 12px; text-align: right; font-size: 0.96rem; font-weight: 600; "
            "color: #fef2f2; background: rgba(15, 23, 42, 0.42); border: 1px solid rgba(254, 202, 202, 0.45); "
            "border-radius: 8px; padding: 10px 14px; line-height: 1.85;'>"
            + "<br>".join(detail_lines)
            + "</div>"
        )

    st.markdown(
        f"""
        <style>
            div[data-testid="stDialog"] button[aria-label="Close"],
            div[role="dialog"] button[aria-label="Close"] {{
                display: none !important;
                visibility: hidden !important;
                pointer-events: none !important;
            }}
            div[class*="btn_gh_older_merge_both"] button {{
                background: linear-gradient(135deg, #0f766e 0%, #0d9488 100%) !important;
                color: #ffffff !important;
                border: 2px solid #5eead4 !important;
                font-weight: 800 !important;
                font-size: 1.02rem !important;
                min-height: 48px !important;
                border-radius: 10px !important;
            }}
            div[class*="btn_gh_older_merge_both"] button:hover {{
                background: linear-gradient(135deg, #115e59 0%, #0f766e 100%) !important;
                box-shadow: 0 4px 16px rgba(45, 212, 191, 0.45) !important;
            }}
            div[class*="btn_gh_older_confirm_overwrite"] button {{
                background: linear-gradient(135deg, #b91c1c 0%, #dc2626 100%) !important;
                color: #ffffff !important;
                border: 2px solid #fca5a5 !important;
                font-weight: 800 !important;
                font-size: 1.00rem !important;
                min-height: 48px !important;
                border-radius: 10px !important;
            }}
            div[class*="btn_gh_older_confirm_overwrite"] button:hover {{
                background: linear-gradient(135deg, #991b1b 0%, #b91c1c 100%) !important;
                box-shadow: 0 4px 16px rgba(239, 68, 68, 0.45) !important;
            }}
            div[class*="btn_gh_older_cancel"] button {{
                background: linear-gradient(135deg, #1e293b 0%, #334155 100%) !important;
                color: #ffffff !important;
                border: 2px solid #94a3b8 !important;
                font-weight: 800 !important;
                font-size: 1.00rem !important;
                min-height: 48px !important;
                border-radius: 10px !important;
            }}
            div[class*="btn_gh_older_cancel"] button:hover {{
                border-color: #f8fafc !important;
            }}
            div[class*="btn_gh_older_"] button * {{
                color: #ffffff !important;
                -webkit-text-fill-color: #ffffff !important;
            }}
        </style>
        <div dir="rtl" style="
            text-align: center;
            padding: 20px 18px;
            border-radius: 12px;
            background: linear-gradient(135deg, #991b1b, #dc2626);
            border: 2px solid #fca5a5;
            box-shadow: 0 8px 26px rgba(220, 38, 38, 0.40);
            margin-bottom: 16px;
        ">
            <div style="font-size: 2.1rem; margin-bottom: 8px;">🚨⚠️</div>
            <div style="font-size: 1.16rem; font-weight: 800; color: #ffffff; line-height: 1.75;">
                الكود الجاري العمل عليه حالياً أحدث من المرفوع فعلياً على منصة GitHub!
            </div>
            <div style="font-size: 1.04rem; font-weight: 700; color: #fef08a; margin-top: 8px; line-height: 1.65;">
                هل تريد الاستمرار في سحب الرفع القديم من GitHub أم الدمج بين التعديلات أم إلغاء السحب؟
            </div>
            {details_html}
        </div>
        """,
        unsafe_allow_html=True,
    )

    err_box = st.session_state.get("_gh_pull_older_err")
    if err_box:
        st.error(f"❌ {err_box.get('msg', 'تعذر إتمام العملية')}")
        if err_box.get("log"):
            with st.expander("🔍 تفاصيل التشخيص الفني ومخرجات Git (Diagnostics Log)", expanded=False):
                st.code(err_box["log"], language="text")

    btn_merge = st.button(
        "🔀 الدمج بين التعديلات الحالية والقديم المرفوع على GitHub",
        use_container_width=True,
        key="btn_gh_older_merge_both",
        help="يدمج تعديلاتك المحلية الحالية مع النسخة المرفوعة على GitHub بأمان دون فقدان أي تعديل.",
    )
    c_ow, c_can = st.columns([1.25, 1.0], gap="medium")
    with c_ow:
        btn_overwrite = st.button(
            "⚠️ تأكيد سحب القديم من GitHub",
            use_container_width=True,
            key="btn_gh_older_confirm_overwrite",
            help="يستبدل الكود المحلي بنسخة GitHub الأقدم مع حفظ نسخة احتياطية آمنة من تعديلاتك في git stash.",
        )
    with c_can:
        btn_cancel_older = st.button(
            "❌ إلغاء السحب",
            use_container_width=True,
            key="btn_gh_older_cancel",
            help="يلغي عملية السحب فوراً ويحتفظ بالكود الحالي على جهازك كما هو.",
        )

    if btn_cancel_older:
        st.session_state["_gh_pull_older_modal_active"] = False
        st.session_state.pop("_gh_pull_older_ctx", None)
        st.session_state.pop("_gh_pull_older_err", None)
        if st.session_state.get("_gh_startup_modal_state") == "confirm_pull_older":
            st.session_state["_gh_startup_modal_state"] = "done"
        st.rerun()

    if btn_merge:
        with st.spinner("⏳ جاري الدمج الآمن بين التعديلات الحالية ونسخة GitHub..."):
            try:
                success, user_msg, detailed_log = pull_project_from_github(app_dir, custom_token=active_tok, mode="merge")
                if success:
                    st.session_state["show_git_pull_form"] = False
                    st.session_state["pm_git_pull_confirm"] = False
                    st.session_state["_gh_pull_older_modal_active"] = False
                    st.session_state.pop("_gh_pull_older_ctx", None)
                    st.session_state.pop("_gh_pull_older_err", None)
                    st.session_state["_gh_startup_modal_state"] = "done"
                    st.session_state["pm_git_pull_success_modal"] = True
                    st.session_state["pm_git_pull_output"] = str(user_msg or "").split("\n")[0].strip()
                    st.session_state.pop("git_pull_success_msg", None)
                    st.rerun()
                else:
                    st.session_state["_gh_pull_older_err"] = {"msg": user_msg, "log": detailed_log}
                    st.rerun()
            except Exception as ex:
                st.session_state["_gh_pull_older_err"] = {"msg": f"حدث خطأ أثناء الدمج: {ex}", "log": ""}
                st.rerun()

    if btn_overwrite:
        with st.spinner("⏳ جاري حفظ نسخة احتياطية وسحب النسخة المرفوعة على GitHub..."):
            try:
                success, user_msg, detailed_log = pull_project_from_github(app_dir, custom_token=active_tok, mode="overwrite")
                if success:
                    st.session_state["show_git_pull_form"] = False
                    st.session_state["pm_git_pull_confirm"] = False
                    st.session_state["_gh_pull_older_modal_active"] = False
                    st.session_state.pop("_gh_pull_older_ctx", None)
                    st.session_state.pop("_gh_pull_older_err", None)
                    st.session_state["_gh_startup_modal_state"] = "done"
                    st.session_state["pm_git_pull_success_modal"] = True
                    st.session_state["pm_git_pull_output"] = str(user_msg or "").split("\n")[0].strip()
                    st.session_state.pop("git_pull_success_msg", None)
                    st.rerun()
                else:
                    st.session_state["_gh_pull_older_err"] = {"msg": user_msg, "log": detailed_log}
                    st.rerun()
            except Exception as ex:
                st.session_state["_gh_pull_older_err"] = {"msg": f"حدث خطأ أثناء السحب: {ex}", "log": ""}
                st.rerun()


def restart_streamlit_once(repo_dir: str) -> bool:
    """Silently restarts the current Streamlit server ONCE (equivalent to Ctrl+C then
    `python -m streamlit run app.py`) without opening a visible CMD window.
    Sets `_CONCRETE_DESIGN_GH_STARTUP_CHECKED=1` in the new process so the startup
    GitHub check does NOT loop after restart.
    """
    if os.environ.get("_CONCRETE_DESIGN_RESTARTING_NOW") == "1":
        return False
    os.environ["_CONCRETE_DESIGN_RESTARTING_NOW"] = "1"

    try:
        from streamlit import config as _st_config
        port = int(_st_config.get_option("server.port") or 8501)
    except Exception:
        port = 8501

    app_py = os.path.join(repo_dir, "app.py")

    new_env = os.environ.copy()
    new_env.pop("_CONCRETE_DESIGN_RESTARTING_NOW", None)
    new_env["_CONCRETE_DESIGN_GH_STARTUP_CHECKED"] = "1"
    new_env["_CONCRETE_DESIGN_JUST_RESTARTED_AFTER_PULL"] = "1"

    helper_code = (
        "import os, socket, subprocess, sys, time\n"
        "port = int(sys.argv[1])\n"
        "app_py = sys.argv[2]\n"
        "repo_dir = sys.argv[3]\n"
        "deadline = time.time() + 20.0\n"
        "while time.time() < deadline:\n"
        "    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)\n"
        "    try:\n"
        "        s.settimeout(0.25)\n"
        "        in_use = (s.connect_ex(('127.0.0.1', port)) == 0)\n"
        "    except Exception:\n"
        "        in_use = False\n"
        "    finally:\n"
        "        try:\n"
        "            s.close()\n"
        "        except Exception:\n"
        "            pass\n"
        "    if not in_use:\n"
        "        break\n"
        "    time.sleep(0.2)\n"
        "time.sleep(0.4)\n"
        "flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0) | getattr(subprocess, 'CREATE_NEW_PROCESS_GROUP', 0)\n"
        "subprocess.Popen(\n"
        "    [sys.executable, '-m', 'streamlit', 'run', app_py, '--server.port', str(port), '--server.headless', 'true'],\n"
        "    cwd=repo_dir,\n"
        "    env=os.environ.copy(),\n"
        "    stdin=subprocess.DEVNULL,\n"
        "    stdout=subprocess.DEVNULL,\n"
        "    stderr=subprocess.DEVNULL,\n"
        "    creationflags=flags,\n"
        "    close_fds=True,\n"
        ")\n"
    )

    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    try:
        subprocess.Popen(
            [sys.executable, "-c", helper_code, str(port), app_py, repo_dir],
            cwd=repo_dir,
            env=new_env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=creationflags,
            close_fds=True,
        )
    except Exception:
        os.environ.pop("_CONCRETE_DESIGN_RESTARTING_NOW", None)
        return False

    import threading as _threading
    _threading.Timer(1.2, lambda: os._exit(0)).start()
    return True


@st.dialog("🔄 جاري إعادة تشغيل البرنامج", **_dialog_kwargs_no_dismiss("small"))
def _show_github_pull_success_dialog():
    import html as _html
    import streamlit.components.v1 as _components

    pull_summary = str(st.session_state.get("pm_git_pull_output", "") or "").strip()
    summary_html = ""
    if pull_summary:
        summary_html = (
            f"<div dir='rtl' style='margin-top: 12px; font-size: 0.92rem; color: #d1fae5; "
            f"background: rgba(2, 44, 34, 0.55); border: 1px solid rgba(110, 231, 183, 0.45); "
            f"border-radius: 8px; padding: 8px 12px; line-height: 1.65; text-align: right;'>"
            f"<b>ملخص عملية السحب:</b> {_html.escape(pull_summary)}"
            f"</div>"
        )

    st.markdown(
        f"""
        <style>
            div[data-testid="stDialog"] button[aria-label="Close"],
            div[role="dialog"] button[aria-label="Close"] {{
                display: none !important;
                visibility: hidden !important;
                pointer-events: none !important;
            }}
            @keyframes _ghRestartSpin {{
                0% {{ transform: rotate(0deg); }}
                100% {{ transform: rotate(360deg); }}
            }}
            ._gh-restart-spinner {{
                width: 34px;
                height: 34px;
                margin: 0 auto 12px auto;
                border: 4px solid rgba(110, 231, 183, 0.28);
                border-top-color: #6ee7b7;
                border-radius: 50%;
                animation: _ghRestartSpin 0.85s linear infinite;
            }}
        </style>
        <div dir="rtl" style="
            text-align: right;
            padding: 20px 18px;
            border-radius: 12px;
            background: linear-gradient(135deg, #064e3b 0%, #047857 55%, #065f46 100%);
            border: 2px solid #6ee7b7;
            box-shadow: 0 8px 26px rgba(4, 120, 87, 0.40);
            margin-bottom: 10px;
        ">
            <div class="_gh-restart-spinner"></div>
            <div style="text-align: center; margin-bottom: 10px;">
                <span style="
                    display: inline-block;
                    background: rgba(16, 185, 129, 0.25);
                    border: 1px solid #6ee7b7;
                    color: #ecfdf5;
                    font-size: 0.88rem;
                    font-weight: 800;
                    padding: 4px 14px;
                    border-radius: 999px;
                ">✅ تم سحب التعديلات من GitHub بنجاح</span>
            </div>
            <div style="font-size: 1.15rem; font-weight: 900; color: #ffffff; line-height: 1.75; text-align: center; margin-bottom: 8px;">
                جاري اعادة التشغيل اللازمة بعد سحب التعديلات
            </div>
            <div style="font-size: 0.92rem; font-weight: 500; color: #a7f3d0; line-height: 1.65; text-align: center;">
                يرجى الانتظار بضع ثوانٍ، سيتم إعادة تحميل الصفحة تلقائياً فور جاهزية البرنامج...
            </div>
            {summary_html}
        </div>
        """,
        unsafe_allow_html=True,
    )

    restart_started = restart_streamlit_once(app_dir)

    _components.html(
        """
        <script>
        (function() {
            const targetUrl = window.parent.location.href;
            let attempts = 0;
            const maxAttempts = 50;
            function checkAndReload() {
                attempts += 1;
                fetch(targetUrl, { method: 'GET', cache: 'no-store' })
                    .then(function(resp) {
                        if (resp && resp.ok) {
                            window.parent.location.reload();
                        } else if (attempts < maxAttempts) {
                            setTimeout(checkAndReload, 600);
                        }
                    })
                    .catch(function() {
                        if (attempts < maxAttempts) {
                            setTimeout(checkAndReload, 600);
                        }
                    });
            }
            setTimeout(checkAndReload, 2400);
        })();
        </script>
        """,
        height=0,
    )

    if not restart_started and os.environ.get("_CONCRETE_DESIGN_RESTARTING_NOW") != "1":
        _, c_ok, _ = st.columns([0.8, 1.8, 0.8])
        with c_ok:
            if st.button("OK", type="primary", use_container_width=True, key="btn_pm_git_pull_success_ok"):
                st.session_state["pm_git_pull_success_modal"] = False
                st.session_state.pop("pm_git_pull_output", None)
                st.rerun()


def run_startup_github_update_check(repo_dir: str):
    """Runs ONCE per Streamlit server launch (python -m streamlit run app.py / Run_App.bat).
    Uses a process-level flag in os.environ so switching/opening projects (which clears
    st.session_state) or reloading the browser NEVER re-triggers the GitHub check.
    """
    if os.environ.pop("_CONCRETE_DESIGN_JUST_RESTARTED_AFTER_PULL", None) == "1":
        st.session_state["_gh_just_restarted_toast"] = True
    if st.session_state.pop("_gh_just_restarted_toast", False):
        try:
            st.toast("✅ تم سحب التعديلات وإعادة تشغيل البرنامج بنجاح!", icon="✅")
        except Exception:
            pass

    _env_flag = "_CONCRETE_DESIGN_GH_STARTUP_CHECKED"
    if os.environ.get(_env_flag) != "1":
        os.environ[_env_flag] = "1"
        st.session_state["_gh_startup_checked"] = True
        info = check_github_updates_available(repo_dir)
        st.session_state["_gh_startup_update_info"] = info
        status = info.get("status", "done")
        if status == "has_updates":
            _play_github_update_whistle()
            st.session_state["_gh_startup_modal_state"] = "prompt"
        elif status == "offline":
            st.session_state["_gh_startup_modal_state"] = "offline"
        elif status == "up_to_date":
            st.session_state["_gh_startup_modal_state"] = "up_to_date"
        else:
            st.session_state["_gh_startup_modal_state"] = "done"

    modal_state = st.session_state.get("_gh_startup_modal_state", "done")
    if modal_state == "prompt":
        _show_github_startup_update_dialog()
    elif modal_state == "confirm_pull_older":
        _show_github_pull_older_confirm_dialog()
    elif modal_state == "cancelled_warning":
        _show_github_startup_cancelled_dialog()
    elif modal_state == "offline":
        _show_github_startup_offline_dialog()
    elif modal_state == "up_to_date":
        _show_github_startup_up_to_date_dialog()
    elif st.session_state.get("_gh_pull_older_modal_active", False):
        _show_github_pull_older_confirm_dialog()
    elif st.session_state.get("pm_git_pull_success_modal", False):
        _show_github_pull_success_dialog()


def trigger_rocket_celebration():
    """Renders a dynamic, high-tech full-screen celebratory rocket launch animation.
    Non-blocking, GPU-accelerated CSS animation with flying rockets, trails, and sparkle stars.
    """
    rocket_items = [
        {"left": 6, "delay": 0.0, "dur": 2.2, "size": 42, "tilt": -6, "trail": "🔥✨"},
        {"left": 14, "delay": 0.35, "dur": 2.4, "size": 48, "tilt": 4, "trail": "🚀🔥"},
        {"left": 22, "delay": 0.15, "dur": 2.1, "size": 38, "tilt": -3, "trail": "✨🌟"},
        {"left": 31, "delay": 0.5, "dur": 2.3, "size": 54, "tilt": 7, "trail": "🔥💨"},
        {"left": 40, "delay": 0.1, "dur": 2.0, "size": 44, "tilt": -5, "trail": "🌟✨"},
        {"left": 49, "delay": 0.4, "dur": 2.5, "size": 52, "tilt": 2, "trail": "🚀✨"},
        {"left": 58, "delay": 0.2, "dur": 2.2, "size": 46, "tilt": -8, "trail": "🔥🌟"},
        {"left": 67, "delay": 0.6, "dur": 2.4, "size": 50, "tilt": 5, "trail": "✨💨"},
        {"left": 76, "delay": 0.25, "dur": 2.1, "size": 40, "tilt": -4, "trail": "🚀🔥"},
        {"left": 84, "delay": 0.45, "dur": 2.3, "size": 48, "tilt": 6, "trail": "🌟✨"},
        {"left": 92, "delay": 0.1, "dur": 2.2, "size": 44, "tilt": -7, "trail": "🔥✨"},
    ]
    
    stars = [
        {"top": 18, "left": 15, "delay": 0.3, "scale": 1.4, "sym": "✨"},
        {"top": 28, "left": 45, "delay": 0.1, "scale": 1.8, "sym": "🌟"},
        {"top": 22, "left": 75, "delay": 0.5, "scale": 1.5, "sym": "💫"},
        {"top": 40, "left": 28, "delay": 0.7, "scale": 1.3, "sym": "⭐"},
        {"top": 35, "left": 62, "delay": 0.4, "scale": 1.6, "sym": "✨"},
        {"top": 50, "left": 82, "delay": 0.6, "scale": 1.4, "sym": "🌟"},
        {"top": 45, "left": 10, "delay": 0.2, "scale": 1.5, "sym": "⚡"},
        {"top": 55, "left": 50, "delay": 0.8, "scale": 1.7, "sym": "💫"},
    ]

    rockets_html = "".join([
        f"""<div class="cg-rocket-unit" style="left: {r['left']}vw; animation-delay: {r['delay']}s; animation-duration: {r['dur']}s; font-size: {r['size']}px; transform: rotate({r['tilt']}deg);">
            <div class="cg-rocket-body">🚀</div>
            <div class="cg-rocket-exhaust">{r['trail']}</div>
        </div>"""
        for r in rocket_items
    ])

    stars_html = "".join([
        f"""<div class="cg-star" style="top: {s['top']}vh; left: {s['left']}vw; animation-delay: {s['delay']}s; transform: scale({s['scale']});">{s['sym']}</div>"""
        for s in stars
    ])

    html_content = f"""
    <div class="cg-celebration-container" aria-hidden="true">
        <style>
            .cg-celebration-container {{
                position: fixed;
                top: 0;
                left: 0;
                width: 100vw;
                height: 100vh;
                pointer-events: none;
                z-index: 9999999;
                overflow: hidden;
            }}
            .cg-rocket-unit {{
                position: absolute;
                bottom: -120px;
                display: flex;
                flex-direction: column;
                align-items: center;
                animation: cgRocketFlight 2.3s cubic-bezier(0.25, 0.46, 0.45, 0.94) forwards;
                filter: drop-shadow(0 0 16px rgba(255, 140, 0, 0.85)) drop-shadow(0 0 28px rgba(56, 189, 248, 0.75));
                will-change: transform, opacity;
            }}
            .cg-rocket-body {{
                animation: cgRocketWiggle 0.18s ease-in-out infinite alternate;
                user-select: none;
            }}
            .cg-rocket-exhaust {{
                font-size: 0.45em;
                margin-top: -6px;
                opacity: 0.9;
                filter: drop-shadow(0 0 8px #ff4500);
                animation: cgExhaustPulse 0.12s ease-in-out infinite alternate;
                user-select: none;
            }}
            .cg-star {{
                position: absolute;
                font-size: 26px;
                animation: cgStarSparkle 1.6s ease-in-out infinite;
                opacity: 0;
                pointer-events: none;
                filter: drop-shadow(0 0 10px #fbbf24);
                user-select: none;
            }}
            @keyframes cgRocketFlight {{
                0% {{
                    bottom: -120px;
                    opacity: 0;
                    transform: translateY(0) scale(0.65);
                }}
                10% {{
                    opacity: 1;
                    transform: translateY(-40px) scale(1.05);
                }}
                75% {{
                    opacity: 1;
                }}
                100% {{
                    bottom: 115vh;
                    opacity: 0;
                    transform: translateY(-80px) scale(1.15);
                }}
            }}
            @keyframes cgRocketWiggle {{
                from {{ transform: rotate(-4deg); }}
                to {{ transform: rotate(4deg); }}
            }}
            @keyframes cgExhaustPulse {{
                from {{ transform: scale(0.9) translateY(0); opacity: 0.75; }}
                to {{ transform: scale(1.25) translateY(3px); opacity: 1; }}
            }}
            @keyframes cgStarSparkle {{
                0% {{ opacity: 0; transform: scale(0.4) rotate(0deg); }}
                50% {{ opacity: 1; transform: scale(1.3) rotate(180deg); }}
                100% {{ opacity: 0; transform: scale(0.3) rotate(360deg); }}
            }}
        </style>
        {rockets_html}
        {stars_html}
    </div>
    """
    try:
        render_custom_html(html_content)
    except Exception:
        st.markdown(html_content, unsafe_allow_html=True)


@st.dialog("🧭 نسخ محاور وأعمدة من مشروع (إنشاء مشروع جديد)", width="large")
def _copy_axes_columns_dialog():
    """Dialog: إنشاء مشروع جديد كلياً بالاعتماد على نسخ (المحاور، الأبعاد، الأعمدة، الترحيل، الاتجاه) من مشروع قائم."""
    import modules.axes_columns_copy as ACR

    st.markdown(
        """
        <div dir="rtl" style="text-align:right; font-size:0.95rem; line-height:1.7; margin-bottom:12px;">
            سيتم <b>إنشاء مشروع جديد كلياً</b> ونقل <b>(المحاور + أبعاد البحور + الأعمدة بقطاعاتها + قيم الترحيل Offsets + اتجاهات ضرب الأعمدة Orientation)</b> 
            إليه مباشرة من المشروع المصدر المحدد، مع تهيئة باقي بيانات المشروع الجديد بالقيم الافتراضية النظيفة.
        </div>
        """,
        unsafe_allow_html=True,
    )

    with st.expander("🗺️ خريطة توافق الموديولات (Compatibility Map)", expanded=False):
        cmap = ACR.get_compatibility_map()
        rows = []
        for idx, info in cmap.items():
            rows.append({
                "الموديول": info["short"],
                "مؤهل للنسخ": "✅" if info["eligible"] else "⛔ مستبعد",
                "بنية البيانات": ACR.FAMILY_LABEL.get(info["family"], "—"),
                "الموديولات المتوافقة": "، ".join(ACR._mod_short(j) for j in info["compatible_with"]) or "—",
            })
        st.dataframe(rows, use_container_width=True, hide_index=True)
        st.caption("يُسمح بالنسخ فقط بين الموديولات التي تتطابق في حقول الإدخال الخمسة: المحاور، الأبعاد، الأعمدة، الترحيل، والاتجاه. الموديولات الأخرى مستبعدة تماماً.")

    sources = ACR.list_sources()
    if not sources:
        st.warning("لا توجد مشاريع حالية تحتوي على شبكة محاور وأعمدة في موديول مؤهل للنسخ.")
        return

    src_labels = {ACR.endpoint_label(s): s for s in sources}
    src_choice = st.selectbox(
        "📤 1. اختر المشروع المصدر الموجود بالفعل (Existing Source Project):",
        options=list(src_labels.keys()),
        key="acr_src_sel",
    )
    source = src_labels[src_choice]

    try:
        st.info(f"📊 بيانات المصدر المتاحة: **{ACR.summarize(*source)}**")
    except Exception:
        pass

    # 2. تحديد موديول المشروع الجديد (فقط الموديولات المتوافقة مع المصدر)
    compatible_mods = ACR.list_compatible_target_modules(source[1])
    mod_options = {ACR._mod_name(m): m for m in compatible_mods}
    selected_mod_name = st.selectbox(
        "🎯 2. حدد موديول المشروع الجديد (Target Module for New Project):",
        options=list(mod_options.keys()),
        key="acr_tgt_mod_sel",
    )
    target_module_idx = mod_options[selected_mod_name]

    # 3. اسم المشروع الجديد المراد إنشاؤه
    default_new_name = f"مشروع جديد - محاور {source[0]}"
    new_proj_name = st.text_input(
        "📝 3. اسم المشروع الجديد المراد إنشاؤه (New Project Name):",
        value=default_new_name,
        key="acr_new_pname_input",
    )

    c_ok, c_cancel = st.columns(2)
    with c_ok:
        if st.button("🚀 إنشاء المشروع الجديد وتطبيق المحاور والأعمدة", type="primary", use_container_width=True, key="acr_do_create"):
            try:
                res = ACR.create_project_with_copied_axes(
                    source=source,
                    target_module_idx=target_module_idx,
                    new_project_name=new_proj_name,
                )
                st.session_state["_acr_flash"] = (
                    f"✅ تم إنشاء المشروع الجديد «{res['project_name']}» ({res['target_mod_name']}) "
                    f"بنجاح ونقل شبكة المحاور ({res['n_x']}×{res['n_y']}) و ({res['n_cols']} عمود) بترحيلاتها واتجاهاتها من «{source[0]}»."
                    + (f" (تم تنظيف {res['pruned']} عنصر غير متطابق)" if res.get("pruned") else "")
                )
                st.rerun()
            except ValueError as e:
                st.error(f"⚠️ {e}")
            except Exception as e:
                st.error(f"❌ تعذر إنشاء المشروع: {e}")
    with c_cancel:
        if st.button("إلغاء", use_container_width=True, key="acr_cancel"):
            st.rerun()


def _on_exit_to_projects_manager() -> None:
    """Unified single-run callback for exiting an open project back to Projects Manager (shared by Sidebar button & Floating Exit icon)."""
    from utils.template_manager import is_master_boq_locked, request_master_boq_lock_alert
    if is_master_boq_locked():
        request_master_boq_lock_alert()
        return
    save_settings()
    st.session_state["nav_view"] = "profile_manager"
    st.session_state["in_module"] = False
    st.session_state["_collapse_sidebar_on_mgr_open"] = True
    st.session_state.pop("_m8_sync_toast_shown", None)


def _on_launch_project(project_name: str, target_mod: int) -> None:
    """Callback for 🚀 تشغيل buttons — switches state before rerun so Projects Manager is skipped (single run, no st.rerun)."""
    set_active_project(project_name)
    st.session_state["nav_view"] = "module"
    st.session_state["in_module"] = True
    st.session_state["_collapse_sidebar_on_project_open"] = True
    st.session_state["_scroll_top_on_project_open"] = True
    st.session_state.pop("_m8_sync_toast_shown", None)
    try:
        from utils.template_manager import is_master_boq_locked as _launch_is_boq_locked
        if not _launch_is_boq_locked():
            st.session_state["active_central_tool"] = None
    except Exception:
        st.session_state["active_central_tool"] = None
    # Reset bottom/heavy lazy-loaded expanders across ALL modules so opening any project starts fast & at the top
    for _exp_k in (
        "m15_3d_viewer_expander",
        "m15_boq_main_expander",
        "m15_agreement_wo_expander",
        "m15_export_pdf_expander",
        "m15_presets_lib_expander",
        "_m15_keep_manual_expander_open",
        "_m15_keep_plib_expander_open",
        "m10_eq_cad_exp",
        "m10_tk_cad_exp",
        "m2_draw_exp",
        "m3_draw_exp",
        "m3_rebar_layout_exp",
        "m3_calc_sheet_exp",
        "m7_tut_exp",
        "tcf_quick_plan_exp",
        "m9_plan_exp",
        "m9_elev_exp",
        "m9_det_plan_exp",
        "m9_bmd_exp",
        "m9_gs_tut2_exp",
        "m9_gs_tut3_exp",
        "m9_gs_tut4_exp",
        "gs_draw_show",
        "m10_plan_exp",
        "m10_elev_exp",
        "m10_det_plan_exp",
        "m10_bmd_exp",
        "m11_sec_exp",
        "m11_elev_exp",
        "cs_draw_exp",
    ):
        st.session_state[_exp_k] = False
    for _k in list(st.session_state.keys()):
        if isinstance(_k, str) and (
            _k.startswith("m15_lc_exp_")
            or _k.startswith("bim_3d_exp_")
            or _k.startswith("m12_sb_")
        ):
            st.session_state[_k] = False
    if cfg_val("selected_module_idx") != target_mod:
        cfg_set("selected_module_idx", target_mod)
    st.session_state["selected_module_idx"] = target_mod
    st.session_state["_force_module_idx"] = target_mod


def render_profile_manager():
    """Start Screen: Ultra-Compact High-Density Dark Mode Projects Dashboard."""
    projects = get_all_projects()
    active_name = get_active_project_name()

    if st.session_state.get("_acr_flash"):
        _flash = st.session_state.pop("_acr_flash")
        try:
            st.toast(_flash, icon="✅")
        except Exception:
            pass
        st.success(_flash)

    if st.session_state.get("git_push_success_msg"):
        st.success(st.session_state["git_push_success_msg"])
        st.balloons()
        del st.session_state["git_push_success_msg"]

    if st.session_state.get("git_pull_success_msg"):
        st.success(st.session_state["git_pull_success_msg"])
        trigger_rocket_celebration()
        del st.session_state["git_pull_success_msg"]

    # ── Centered Distinctive Header Banner ──
    render_custom_html(
        f"""
        <style>
            div[data-testid="stElementContainer"]:has(.projects-manager-top-header),
            div[data-testid="element-container"]:has(.projects-manager-top-header) {{
                position: relative !important;
                width: 100% !important;
                height: auto !important;
                min-height: 72px !important;
                opacity: 1 !important;
                overflow: visible !important;
                pointer-events: auto !important;
            }}
        </style>
        <div class="projects-manager-top-header" style="
            background: linear-gradient(135deg, #12101f 0%, #1f1b38 48%, #142634 100%);
            padding: 14px 24px;
            border-radius: 12px;
            margin-bottom: 12px;
            border: 1.5px solid rgba(251, 191, 36, 0.55);
            box-shadow: 0 6px 24px rgba(0, 0, 0, 0.55), 0 0 18px rgba(251, 191, 36, 0.16);
            display: flex;
            justify-content: space-between;
            align-items: center;
            direction: ltr;
            min-height: 72px;
        ">
            <!-- Far Left: Designed by on exactly 2 lines with increased width & center text alignment -->
            <div style="flex: 0 0 240px; min-width: 240px; display: flex; justify-content: flex-start; align-items: center;">
                <span style="
                    background: linear-gradient(135deg, rgba(24, 18, 12, 0.95) 0%, rgba(120, 53, 15, 0.52) 50%, rgba(24, 18, 12, 0.97) 100%);
                    border: 1.5px solid rgba(251, 191, 36, 0.72);
                    border-top: 1.5px solid rgba(254, 240, 138, 0.95);
                    border-bottom: 1.5px solid rgba(217, 119, 6, 0.85);
                    padding: 8px 22px;
                    min-width: 215px;
                    border-radius: 10px;
                    box-shadow: 0 4px 20px rgba(0, 0, 0, 0.72), 0 0 18px rgba(251, 191, 36, 0.30), inset 0 1px 1px rgba(254, 249, 195, 0.25);
                    font-family: 'Montserrat', 'Poppins', -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
                    display: inline-flex;
                    flex-direction: column;
                    align-items: center;
                    justify-content: center;
                    text-align: center;
                    line-height: 1.40;
                ">
                    <span style="font-size: 12px; font-weight: 800; letter-spacing: 1.3px; text-transform: uppercase; color: #fde68a; display: inline-flex; align-items: center; justify-content: center; gap: 5px; white-space: nowrap;">
                        <span style="color: #fde047; filter: drop-shadow(0 0 7px rgba(253, 224, 71, 0.95));">✨</span>
                        <span style="background: linear-gradient(90deg, #fef08a 0%, #fbbf24 100%); -webkit-background-clip: text; -webkit-text-fill-color: transparent;">Designed by</span>
                    </span>
                    <span style="font-size: 15px; font-weight: 900; color: #fef9c3; letter-spacing: 0.9px; text-shadow: 0 0 14px rgba(251, 191, 36, 0.75), 0 2px 4px rgba(0, 0, 0, 0.95); white-space: nowrap;">Eng. Hesham Zayed</span>
                </span>
            </div>

            <!-- Center: Title + Project Count exactly centered in panel -->
            <div style="flex: 1 1 auto; display: flex; justify-content: center; align-items: center; gap: 10px; flex-wrap: wrap; text-align: center; direction: rtl;">
                <span style="font-size: 32px; filter: drop-shadow(0 0 10px rgba(251, 191, 36, 0.55));">📁</span>
                <span style="
                    font-size: 28px;
                    font-weight: 900;
                    background: linear-gradient(90deg, #ffffff 0%, #fef08a 55%, #fde68a 100%);
                    -webkit-background-clip: text;
                    -webkit-text-fill-color: transparent;
                    filter: drop-shadow(0 2px 8px rgba(0, 0, 0, 0.70));
                    letter-spacing: 0.5px;
                ">
                    إدارة المشاريع (Projects Manager)
                </span>
                <span style="
                    background: linear-gradient(135deg, rgba(16, 185, 129, 0.24) 0%, rgba(5, 150, 105, 0.30) 100%);
                    color: #6ee7b7;
                    border: 1.5px solid #34d399;
                    padding: 3px 14px;
                    border-radius: 16px;
                    font-size: 15px;
                    font-weight: 800;
                    box-shadow: 0 0 14px rgba(52, 211, 153, 0.30);
                ">
                    📊 {len(projects)} مشاريع
                </span>
            </div>

            <!-- Right balance spacer to guarantee true center alignment of the title -->
            <div style="flex: 0 0 240px; min-width: 240px;"></div>
        </div>
        """
    )

    # ── Hidden bridge & handler for centered project-delete confirmation modal (Module 15 style) ──
    render_custom_html(
        """
        <style>
        div[data-testid="stElementContainer"]:has(input[aria-label="app_proj_del_sync_payload"]),
        div[data-testid="element-container"]:has(input[aria-label="app_proj_del_sync_payload"]),
        div[class*="st-key-app_proj_del_sync_input"],
        div[data-testid="stTextInput"]:has(input[aria-label="app_proj_del_sync_payload"]) {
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
        }
        div[class*="st-key-btn_del_saved_proj_"] button,
        div[class*="st-key-btn_del_saved_proj_"] button * {
            cursor: pointer !important;
        }
        div[class*="st-key-btn_del_saved_proj_"] button {
            background: rgba(220, 38, 38, 0.16) !important;
            border: 1.5px solid rgba(239, 68, 68, 0.55) !important;
            color: #fca5a5 !important;
            padding: 4px 6px !important;
            transition: all 0.15s ease !important;
        }
        div[class*="st-key-btn_del_saved_proj_"] button:hover {
            background: rgba(220, 38, 38, 0.42) !important;
            border-color: #ef4444 !important;
            color: #ffffff !important;
            box-shadow: 0 0 10px rgba(239, 68, 68, 0.45) !important;
        }
        </style>
        """
    )

    def _on_app_proj_del_sync_change():
        raw_val = str(st.session_state.get("app_proj_del_sync_input", "") or "").strip()
        if raw_val:
            st.session_state["_app_queued_proj_del_payload"] = raw_val
            st.session_state["app_proj_del_sync_input"] = ""

    _proj_del_sync_val = st.text_input(
        "app_proj_del_sync_payload",
        value="",
        key="app_proj_del_sync_input",
        on_change=_on_app_proj_del_sync_change,
        label_visibility="collapsed",
    )
    _active_proj_del_raw = st.session_state.pop("_app_queued_proj_del_payload", None) or _proj_del_sync_val
    if _active_proj_del_raw:
        try:
            _del_payload = json.loads(_active_proj_del_raw)
            if isinstance(_del_payload, dict):
                _act = _del_payload.get("action")
                if _act == "confirm_delete_project":
                    _target_p = str(_del_payload.get("project_name") or "").strip()
                    _ts_tok = str(_del_payload.get("ts") or "")
                    if _target_p and _ts_tok != st.session_state.get("_app_last_proj_del_ts"):
                        st.session_state["_app_last_proj_del_ts"] = _ts_tok
                        _del_ok = delete_project(_target_p)
                        if _del_ok:
                            st.session_state["_app_proj_del_toast_msg"] = f"✅ تم حذف المشروع «{_target_p}» نهائياً بنجاح"
                        else:
                            st.session_state["_app_proj_del_toast_err"] = f"⚠️ تعذر حذف المشروع «{_target_p}»"
                        st.rerun()
                elif _act == "confirm_delete_modules_batch":
                    _target_p = str(_del_payload.get("project_name") or "").strip()
                    _ts_tok = str(_del_payload.get("ts") or "")
                    _raw_indices = _del_payload.get("indices", [])
                    _phrase_norm = re.sub(r"\s+", " ", str(_del_payload.get("phrase") or "").strip()).lower()
                    if (
                        _target_p
                        and isinstance(_raw_indices, list)
                        and _phrase_norm == "i am sure"
                        and _ts_tok != st.session_state.get("_app_last_mod_del_ts")
                    ):
                        st.session_state["_app_last_mod_del_ts"] = _ts_tok
                        _indices_int = [int(i) for i in _raw_indices]
                        _ok_mod, _msg_mod = soft_delete_modules_batch(_target_p, _indices_int)
                        st.session_state.pop(f"_pending_batch_del_{_target_p}", None)
                        st.session_state.pop("_last_del_confirm_whistle_token", None)
                        st.session_state[f"_show_delete_mod_{_target_p}"] = False
                        if _ok_mod:
                            st.session_state["_app_proj_del_toast_msg"] = f"✅ {_msg_mod}"
                        else:
                            st.session_state["_app_proj_del_toast_err"] = f"❌ {_msg_mod}"
                        st.rerun()
                elif _act == "cancel_delete_modules_batch":
                    _target_p = str(_del_payload.get("project_name") or "").strip()
                    _ts_tok = str(_del_payload.get("ts") or "")
                    if _target_p and _ts_tok != st.session_state.get("_app_last_mod_cancel_ts"):
                        st.session_state["_app_last_mod_cancel_ts"] = _ts_tok
                        st.session_state.pop(f"_pending_batch_del_{_target_p}", None)
                        st.session_state.pop("_last_del_confirm_whistle_token", None)
                        st.rerun()
        except Exception:
            pass

    _proj_del_toast_ok = st.session_state.pop("_app_proj_del_toast_msg", None)
    if _proj_del_toast_ok:
        import html as _html_app_toast
        _ok_esc = _html_app_toast.escape(str(_proj_del_toast_ok))
        st.markdown(
            f"""
            <style>
            @keyframes appProjDelToast {{
                0%   {{ opacity: 0; transform: translate(-50%, -50%) scale(0.92); visibility: visible; }}
                8%   {{ opacity: 1; transform: translate(-50%, -50%) scale(1.0);  visibility: visible; }}
                86%  {{ opacity: 1; transform: translate(-50%, -50%) scale(1.0);  visibility: visible; }}
                100% {{ opacity: 0; transform: translate(-50%, -50%) scale(0.95); visibility: hidden; }}
            }}
            .app-proj-del-toast {{
                position: fixed;
                top: 50%;
                left: 50%;
                transform: translate(-50%, -50%);
                z-index: 999999;
                pointer-events: none;
                max-width: 72vw;
                background: linear-gradient(135deg, rgba(6, 78, 59, 0.97) 0%, rgba(16, 185, 129, 0.95) 50%, rgba(4, 120, 87, 0.97) 100%);
                border: 2.5px solid #34d399;
                border-radius: 14px;
                padding: 18px 34px;
                text-align: center;
                color: #ffffff;
                font-size: 1.28rem;
                font-weight: 800;
                line-height: 1.55;
                box-shadow: 0 16px 44px rgba(0, 0, 0, 0.60), 0 0 28px rgba(16, 185, 129, 0.55);
                text-shadow: 0 1px 4px rgba(0, 0, 0, 0.55);
                animation: appProjDelToast 3.0s ease-in-out forwards;
            }}
            </style>
            <div dir="rtl" class="app-proj-del-toast">{_ok_esc}</div>
            """,
            unsafe_allow_html=True,
        )
    _proj_del_toast_err = st.session_state.pop("_app_proj_del_toast_err", None)
    if _proj_del_toast_err:
        st.error(_proj_del_toast_err)

    # ── Global Actions Toolbar (Compact) & Cohesive Distinctive Buttons ───
    render_custom_html(
        """
        <style>
        /* Ensure Global Toolbar row sits cleanly above all surrounding containers */
        div[data-testid="stHorizontalBlock"]:has([class*="st-key-btn_global_"]) {
            position: relative !important;
            z-index: 25 !important;
        }

        /* Explicit hand pointer cursor on ALL Global Toolbar buttons, links, download wrappers, and tooltips */
        div[class*="st-key-btn_global_"],
        div[class*="st-key-btn_global_"] *,
        div[class*="st-key-btn_global_"] button,
        div[class*="st-key-btn_global_"] button *,
        div[class*="st-key-btn_global_"] a,
        div[class*="st-key-btn_global_"] a *,
        div[class*="st-key-btn_global_"] [data-testid="stTooltipHoverTarget"],
        div[class*="st-key-btn_global_"] [data-testid="stTooltipHoverTarget"] *,
        div[class*="st-key-btn_run_saved_"] button,
        div[class*="st-key-btn_run_saved_"] button *,
        div[class*="st-key-btn_run_saved_"] [data-testid="stTooltipHoverTarget"],
        div[class*="st-key-btn_run_saved_"] [data-testid="stTooltipHoverTarget"] *,
        div[class*="st-key-btn_set_active_"] button,
        div[class*="st-key-btn_set_active_"] button *,
        div[class*="st-key-btn_set_active_"] [data-testid="stTooltipHoverTarget"],
        div[class*="st-key-btn_set_active_"] [data-testid="stTooltipHoverTarget"] * {
            cursor: pointer !important;
        }

        /* Compact toolbar buttons styling */
        div[class*="st-key-btn_global_"] button,
        div[class*="st-key-btn_global_"] a,
        .st-key-btn_global_new button,
        .st-key-btn_global_import button,
        .st-key-btn_global_backup button,
        .st-key-btn_global_github_sync button,
        .st-key-btn_global_github_explore a,
        .st-key-btn_global_github_pull button,
        .st-key-btn_global_copy_axes_cols button {
            padding: 0.30rem 0.25rem !important;
            font-size: 0.77rem !important;
            font-weight: 800 !important;
            white-space: nowrap !important;
            min-height: 2.25rem !important;
            line-height: 1.2 !important;
            cursor: pointer !important;
        }

        /* New Project button - Bright Sky Blue gradient with Deep Navy text (distinct from Run buttons) */
        div[class*="st-key-btn_global_new"] button,
        .st-key-btn_global_new button {
            background: linear-gradient(135deg, #bae6fd 0%, #38bdf8 100%) !important;
            border: 2px solid #0284c7 !important;
            color: #0f172a !important;
            font-weight: 900 !important;
            box-shadow: 0 2px 10px rgba(56, 189, 248, 0.35) !important;
            transition: all 0.2s ease-in-out !important;
        }
        div[class*="st-key-btn_global_new"] button p,
        div[class*="st-key-btn_global_new"] button span,
        .st-key-btn_global_new button p,
        .st-key-btn_global_new button span {
            color: #0f172a !important;
            font-weight: 900 !important;
        }
        div[class*="st-key-btn_global_new"] button:hover,
        .st-key-btn_global_new button:hover {
            background: linear-gradient(135deg, #e0f2fe 0%, #7dd3fc 100%) !important;
            border-color: #38bdf8 !important;
            color: #020617 !important;
            box-shadow: 0 4px 18px rgba(56, 189, 248, 0.55) !important;
            transform: translateY(-1px) !important;
        }
        div[class*="st-key-btn_global_new"] button:hover p,
        div[class*="st-key-btn_global_new"] button:hover span,
        .st-key-btn_global_new button:hover p,
        .st-key-btn_global_new button:hover span {
            color: #020617 !important;
        }
        div[class*="st-key-btn_global_new"] button:active,
        div[class*="st-key-btn_global_new"] button:focus,
        .st-key-btn_global_new button:active,
        .st-key-btn_global_new button:focus {
            background: linear-gradient(135deg, #7dd3fc 0%, #0ea5e9 100%) !important;
            border-color: #0369a1 !important;
            color: #0f172a !important;
            box-shadow: 0 0 0 0.2rem rgba(56, 189, 248, 0.40) !important;
        }

        /* Import JSON button - Emerald Green glassy gradient */
        div[class*="st-key-btn_global_import"] button,
        .st-key-btn_global_import button {
            background: linear-gradient(135deg, rgba(16, 185, 129, 0.28) 0%, rgba(5, 150, 105, 0.34) 100%) !important;
            border: 2px solid rgba(52, 211, 153, 0.80) !important;
            color: #ffffff !important;
            box-shadow: 0 2px 10px rgba(16, 185, 129, 0.25) !important;
            transition: all 0.2s ease-in-out !important;
        }
        div[class*="st-key-btn_global_import"] button p,
        div[class*="st-key-btn_global_import"] button span,
        .st-key-btn_global_import button p,
        .st-key-btn_global_import button span {
            color: #ffffff !important;
        }
        div[class*="st-key-btn_global_import"] button:hover,
        .st-key-btn_global_import button:hover {
            background: linear-gradient(135deg, rgba(16, 185, 129, 0.45) 0%, rgba(5, 150, 105, 0.50) 100%) !important;
            border-color: #34d399 !important;
            box-shadow: 0 4px 18px rgba(52, 211, 153, 0.50) !important;
            transform: translateY(-1px) !important;
        }

        /* Backup JSON button - Warm Orange/Amber glassy gradient */
        div[class*="st-key-btn_global_backup"] button,
        .st-key-btn_global_backup button {
            background: linear-gradient(135deg, rgba(249, 115, 22, 0.28) 0%, rgba(217, 119, 6, 0.34) 100%) !important;
            border: 2px solid rgba(251, 146, 60, 0.85) !important;
            color: #ffffff !important;
            box-shadow: 0 2px 10px rgba(249, 115, 22, 0.25) !important;
            transition: all 0.2s ease-in-out !important;
        }
        div[class*="st-key-btn_global_backup"] button p,
        div[class*="st-key-btn_global_backup"] button span,
        .st-key-btn_global_backup button p,
        .st-key-btn_global_backup button span {
            color: #ffffff !important;
        }
        div[class*="st-key-btn_global_backup"] button:hover,
        .st-key-btn_global_backup button:hover {
            background: linear-gradient(135deg, rgba(249, 115, 22, 0.45) 0%, rgba(217, 119, 6, 0.50) 100%) !important;
            border-color: #fb923c !important;
            box-shadow: 0 4px 18px rgba(251, 146, 60, 0.50) !important;
            transform: translateY(-1px) !important;
        }

        /* Update GitHub button - Indigo/Royal Blue glassy gradient */
        div[class*="st-key-btn_global_github_sync"] button,
        .st-key-btn_global_github_sync button {
            background: linear-gradient(135deg, rgba(79, 70, 229, 0.34) 0%, rgba(37, 99, 235, 0.34) 100%) !important;
            border: 2px solid rgba(129, 140, 248, 0.85) !important;
            color: #ffffff !important;
            box-shadow: 0 2px 10px rgba(99, 102, 241, 0.28) !important;
            transition: all 0.2s ease-in-out !important;
        }
        div[class*="st-key-btn_global_github_sync"] button p,
        div[class*="st-key-btn_global_github_sync"] button span,
        .st-key-btn_global_github_sync button p,
        .st-key-btn_global_github_sync button span {
            color: #ffffff !important;
        }
        div[class*="st-key-btn_global_github_sync"] button:hover,
        .st-key-btn_global_github_sync button:hover {
            background: linear-gradient(135deg, rgba(79, 70, 229, 0.52) 0%, rgba(37, 99, 235, 0.52) 100%) !important;
            border-color: #818cf8 !important;
            box-shadow: 0 4px 18px rgba(129, 140, 248, 0.52) !important;
            transform: translateY(-1px) !important;
        }

        /* Explore GitHub link button - Rose/Fuchsia glassy gradient */
        div[class*="st-key-btn_global_github_explore"] a,
        .st-key-btn_global_github_explore a {
            background: linear-gradient(135deg, rgba(219, 39, 119, 0.30) 0%, rgba(147, 51, 234, 0.30) 100%) !important;
            border: 2px solid rgba(244, 114, 182, 0.82) !important;
            color: #ffffff !important;
            box-shadow: 0 2px 10px rgba(236, 72, 153, 0.25) !important;
            transition: all 0.2s ease-in-out !important;
        }
        div[class*="st-key-btn_global_github_explore"] a p,
        div[class*="st-key-btn_global_github_explore"] a span,
        .st-key-btn_global_github_explore a p,
        .st-key-btn_global_github_explore a span {
            color: #ffffff !important;
        }
        div[class*="st-key-btn_global_github_explore"] a:hover,
        .st-key-btn_global_github_explore a:hover {
            background: linear-gradient(135deg, rgba(219, 39, 119, 0.48) 0%, rgba(147, 51, 234, 0.48) 100%) !important;
            border-color: #f472b6 !important;
            box-shadow: 0 4px 18px rgba(244, 114, 182, 0.50) !important;
            transform: translateY(-1px) !important;
        }

        /* Pull from GitHub button - Dark Teal Tint at 30% with enhanced prominent turquoise border */
        div[class*="st-key-btn_global_github_pull"] button,
        .st-key-btn_global_github_pull button {
            background: linear-gradient(135deg, rgba(20, 184, 166, 0.30) 0%, rgba(13, 148, 136, 0.30) 100%) !important;
            border: 2px solid rgba(45, 212, 191, 0.80) !important;
            color: #ffffff !important;
            box-shadow: 0 2px 10px rgba(45, 212, 191, 0.25) !important;
            transition: all 0.2s ease-in-out !important;
        }
        div[class*="st-key-btn_global_github_pull"] button:hover,
        .st-key-btn_global_github_pull button:hover {
            background: linear-gradient(135deg, rgba(20, 184, 166, 0.45) 0%, rgba(13, 148, 136, 0.45) 100%) !important;
            border-color: #2dd4bf !important;
            box-shadow: 0 4px 18px rgba(45, 212, 191, 0.50) !important;
            transform: translateY(-1px) !important;
        }

        /* Copy Axes & Columns button - distinctive amber/violet, compact */
        div[class*="st-key-btn_global_copy_axes_cols"] button,
        .st-key-btn_global_copy_axes_cols button {
            background: linear-gradient(135deg, rgba(168, 85, 247, 0.32) 0%, rgba(245, 158, 11, 0.32) 100%) !important;
            border: 2px solid rgba(251, 191, 36, 0.85) !important;
            color: #ffffff !important;
            font-weight: 800 !important;
            box-shadow: 0 2px 10px rgba(251, 191, 36, 0.25) !important;
            transition: all 0.2s ease-in-out !important;
        }
        div[class*="st-key-btn_global_copy_axes_cols"] button:hover,
        .st-key-btn_global_copy_axes_cols button:hover {
            background: linear-gradient(135deg, rgba(168, 85, 247, 0.48) 0%, rgba(245, 158, 11, 0.48) 100%) !important;
            border-color: #fbbf24 !important;
            box-shadow: 0 4px 18px rgba(251, 191, 36, 0.5) !important;
            transform: translateY(-1px) !important;
        }
        </style>
        """
    )

    g1, g2, g3, g4, g5, g6, g7 = st.columns([0.9, 0.9, 1.15, 1.1, 1.05, 1.3, 1.45])
    with g1:
        if st.button("➕ مشروع جديد", use_container_width=True, type="primary", key="btn_global_new"):
            is_open = st.session_state.get("show_create_profile_form", False)
            st.session_state["show_create_profile_form"] = not is_open
            st.session_state["_new_proj_step"] = 1
            st.session_state["show_import_profile_form"] = False
            st.session_state["show_git_update_form"] = False
            st.session_state["show_git_pull_form"] = False
            st.session_state["pm_git_pull_confirm"] = False
            if not is_open:
                st.session_state.pop("_new_proj_saved_name", None)
                st.session_state.pop("_new_proj_selected_indices", None)
                for m in ALL_MODULES:
                    st.session_state.pop(f"chk_new_proj_{m['idx']}", None)
            st.rerun()
    with g2:
        if st.button("📥 استيراد JSON", use_container_width=True, key="btn_global_import"):
            st.session_state["show_import_profile_form"] = not st.session_state.get("show_import_profile_form", False)
            st.session_state["show_create_profile_form"] = False
            st.session_state["show_git_update_form"] = False
            st.session_state["show_git_pull_form"] = False
            st.session_state["pm_git_pull_confirm"] = False
            st.rerun()
    with g3:
        st.download_button(
            label="📤 تصدير الكل (Backup JSON)",
            data=export_all_projects_json,
            file_name="ECP203_All_Projects_Backup.json",
            mime="application/json",
            use_container_width=True,
            key="btn_global_backup",
        )
    with g4:
        if st.button("🚀 رفع التعديلات إلى GitHub", use_container_width=True, key="btn_global_github_sync"):
            if st.session_state.get("show_git_update_form", False):
                st.session_state["show_git_update_form"] = False
                st.rerun()
            else:
                has_changes, changes_msg = check_has_unpushed_changes(app_dir)
                if not has_changes:
                    st.session_state["git_push_info_msg"] = changes_msg
                    st.session_state["show_git_update_form"] = False
                    st.rerun()
                else:
                    st.session_state["show_git_update_form"] = True
                    st.session_state["show_create_profile_form"] = False
                    st.session_state["show_import_profile_form"] = False
                    st.session_state["show_git_pull_form"] = False
                    st.session_state["pm_git_pull_confirm"] = False
                    st.rerun()
    with g5:
        gh_url = get_github_repo_url()
        st.link_button("🌐 Explore git hub", gh_url, use_container_width=True, key="btn_global_github_explore")
    with g6:
        if st.button("⬇️ سحب التعديلات من Github", use_container_width=True, key="btn_global_github_pull"):
            _next_pull_open = not st.session_state.get("show_git_pull_form", False)
            if _next_pull_open:
                with st.spinner("⏳ جاري فحص التحديثات على منصة GitHub..."):
                    _btn_gh_info = check_github_updates_available(app_dir)
                if _btn_gh_info.get("status") == "has_updates":
                    _play_github_update_whistle()
                    st.session_state["_gh_startup_update_info"] = _btn_gh_info
                    st.session_state.pop("_gh_startup_pull_error", None)
                    st.session_state["_gh_startup_modal_state"] = "prompt"
                    st.session_state["show_git_pull_form"] = False
                    st.session_state["pm_git_pull_confirm"] = False
                    st.session_state["show_create_profile_form"] = False
                    st.session_state["show_import_profile_form"] = False
                    st.session_state["show_git_update_form"] = False
                    st.rerun()
            st.session_state["show_git_pull_form"] = _next_pull_open
            st.session_state["pm_git_pull_confirm"] = _next_pull_open
            st.session_state["show_create_profile_form"] = False
            st.session_state["show_import_profile_form"] = False
            st.session_state["show_git_update_form"] = False
            st.rerun()
    with g7:
        if st.button(
            "🧭 نسخ محاور وأعمدة من مشروع",
            use_container_width=True,
            key="btn_global_copy_axes_cols",
            help="إنشاء مشروع جديد بنسخ المحاور والأبعاد والأعمدة وترحيلاتها واتجاهاتها من مشروع مصدر متوافق",
        ):
            _copy_axes_columns_dialog()

    # ── Immediate Notification Banner (Positioned directly below the toolbar) ─
    if st.session_state.get("git_push_info_msg"):
        _info_text = st.session_state.pop("git_push_info_msg")
        try:
            st.toast(_info_text, icon="💡")
        except Exception:
            pass
        _clean_text = _info_text.replace("💡", "").strip()
        st.markdown(
            f"""
            <div style="
                background: linear-gradient(135deg, rgba(15, 23, 42, 0.95) 0%, rgba(30, 58, 138, 0.40) 50%, rgba(15, 23, 42, 0.95) 100%);
                border: 2px solid #38bdf8;
                border-radius: 10px;
                padding: 14px 22px;
                margin-top: 10px;
                margin-bottom: 14px;
                box-shadow: 0 4px 20px rgba(56, 189, 248, 0.35);
                display: flex;
                align-items: center;
                justify-content: center;
                gap: 12px;
                direction: rtl;
                text-align: center;
            ">
                <span style="font-size: 26px; filter: drop-shadow(0 0 8px rgba(56, 189, 248, 0.8));">💡</span>
                <span style="color: #ffffff; font-size: 1.15rem; font-weight: 800; text-shadow: 0 1px 4px rgba(0,0,0,0.7); letter-spacing: 0.3px;">
                    {_clean_text}
                </span>
            </div>
            """,
            unsafe_allow_html=True,
        )

    # ── Update GitHub Form & Verification ──────────────────────────────────
    if st.session_state.get("show_git_update_form", False):
        col_git_pad1, col_git_center, col_git_pad2 = st.columns([0.6, 6.8, 0.6])
        with col_git_center:
            with st.container(border=True):
                # 1. Check for dist / build directories
                dist_dirs = [d for d in ["dist", "build", "built"] if os.path.exists(os.path.join(app_dir, d))]
                if dist_dirs:
                    st.markdown(
                        f"""
                        <div style="background: rgba(239, 68, 68, 0.15); border: 2px solid #ef4444; border-radius: 10px; padding: 14px 18px; color: #fecaca; margin-bottom: 12px; box-shadow: 0 4px 16px rgba(239, 68, 68, 0.25);">
                            <div style="color: #f87171; font-weight: 900; font-size: 1.15rem; display:flex; align-items:center; gap:8px;">
                                <span>⛔</span> تم رفض الرفع إلى GitHub (الحجم كبير لوجود مجلدات dist / build)
                            </div>
                            <div style="font-size: 0.95rem; margin-top: 8px; line-height: 1.5; color: #ffffff;">
                                تم اكتشاف وجود فهارس بناء وتوزيع (<b>{' / '.join(dist_dirs)}</b>) في المجلد الرئيسي للمشروع.<br>
                                تم رفض عملية الرفع لتفادي تجاوز سعة المستودع ورفع ملفات ضخمة غير مرغوبة إلى GitHub.<br>
                                <b>الحل:</b> يرجى حذف مجلدات <code>dist</code> أو <code>build</code> أولاً ثم إعادة المحاولة.
                            </div>
                        </div>
                        """,
                        unsafe_allow_html=True,
                    )
                    cg1, cg2 = st.columns([2, 1])
                    with cg1:
                        if st.button("🗑️ حذف مجلدات dist و build والمتابعة فوراً", use_container_width=True, type="primary", key="btn_clean_dist_build"):
                            for d in dist_dirs:
                                shutil.rmtree(os.path.join(app_dir, d), ignore_errors=True)
                            st.success("تم حذف مجلدات البناء بنجاح.")
                            st.rerun()
                    with cg2:
                        if st.button("❌ إلغاء", use_container_width=True, key="btn_cancel_dist_error"):
                            st.session_state["show_git_update_form"] = False
                            st.rerun()
                else:
                    saved_gh_token = get_saved_github_token(app_dir)

                    if saved_gh_token:
                        col_t_stat, col_t_act = st.columns([4.2, 1.2])
                        with col_t_stat:
                            st.markdown(
                                """
                                <div style="display:flex; align-items:center; gap:8px; background: rgba(34, 197, 94, 0.12); border: 1px solid #22c55e; border-radius: 8px; padding: 9px 14px; margin-bottom: 10px;">
                                    <span style="font-size: 1.1rem;">🔒</span>
                                    <span style="color: #4ade80; font-size: 0.88rem; font-weight: 700;">رمز GitHub Token موثق ومحفوظ محلياً — جاهز للرفع الفوري بنقرة واحدة</span>
                                </div>
                                """,
                                unsafe_allow_html=True,
                            )
                        with col_t_act:
                            if st.button("🗑️ حذف الرمز", key="btn_clear_saved_gh_tok", help="حذف الرمز المحفوظ لإدخال رمز جديد"):
                                delete_saved_github_token(app_dir)
                                st.warning("تم إزالة الرمز المحفوظ.")
                                st.rerun()

                    with st.form("git_commit_push_form", clear_on_submit=False):
                        st.markdown(
                            """
                            <div style="background: linear-gradient(135deg, #0b1329 0%, #1e293b 50%, #0b1329 100%); border: 2px solid #38bdf8; border-radius: 10px; padding: 14px 18px; margin-bottom: 12px; box-shadow: 0 4px 16px rgba(56, 189, 248, 0.2);">
                                <div style="display:flex; align-items:center; gap:8px; font-weight:900; font-size:1.15rem; color:#38bdf8;">
                                    <span>🚀</span> تأكيد رفع التحديثات إلى مستودع GitHub (Update git hub)
                                </div>
                                <div style="color:#cbd5e1; font-size:0.92rem; margin-top:6px; line-height: 1.4;">
                                    سيتم حفظ كافة الملفات والتعديلات وإرسالها إلى مستودع GitHub الرئيسي عبر الأوامر (<code>git add -A</code> ⬅️ <code>git commit</code> ⬅️ <code>git push</code>).
                                </div>
                            </div>
                            """,
                            unsafe_allow_html=True,
                        )

                        now_str = datetime.datetime.now().strftime('%Y-%m-%d %H:%M')
                        default_fallback = f"Update project - {now_str}"

                        col_in1, col_in2 = st.columns([3.2, 1.2])
                        with col_in1:
                            commit_msg_input = st.text_input(
                                "🏷️ اسم أو وصف التعديل (Update Name / Commit):",
                                value="",
                                placeholder="اكتب اسم التعديل هنا (مثال: حصر الطوب والمحارة أو تعديل القواعد)...",
                                key="input_git_commit_msg",
                                help="اكتب اسم أو وصف التعديل الذي ترغب في ظهوره على GitHub ليحل محل «Update project»."
                            )
                        with col_in2:
                            st.markdown("<div style='height: 28px;'></div>", unsafe_allow_html=True)
                            append_timestamp = st.checkbox("إلحاق التاريخ والوقت", value=True, help="إضافة (YYYY-MM-DD HH:MM) تلقائياً في نهاية اسم التعديل")

                        token_input_val = ""
                        save_token_chk = True
                        if not saved_gh_token:
                            st.markdown(
                                """
                                <div style="background: rgba(245, 158, 11, 0.12); border: 1px solid #f59e0b; border-radius: 8px; padding: 12px 16px; margin-top: 4px; margin-bottom: 10px;">
                                    <div style="color: #fbbf24; font-weight: 800; font-size: 0.95rem; display:flex; align-items:center; gap:6px;">
                                        <span>🔑</span> مطلوب رمز الوصول الشخصي (Personal Access Token) لأول مرة:
                                    </div>
                                    <div style="color: #cbd5e1; font-size: 0.85rem; margin-top: 4px; line-height: 1.5;">
                                        لحماية حسابك وتفادي توقف عملية الرفع، يتطلب GitHub رمز Token بصلاحية (repo) بدلاً من كلمة المرور.<br>
                                        سيتم حفظ الرمز تلقائياً وبأمان على جهازك لتتمكن من الرفع بنقرة واحدة دائماً.
                                    </div>
                                </div>
                                """,
                                unsafe_allow_html=True,
                            )
                            token_input_val = st.text_input(
                                "🔑 رمز الوصول لـ GitHub (Personal Access Token):",
                                type="password",
                                placeholder="ghp_xxxxxxxxxxxxxxxxxxxx أو github_pat_xxxxxxxx...",
                                key="input_gh_pat_token",
                                help="انتقل في GitHub إلى: Settings ➡️ Developer Settings ➡️ Personal Access Tokens (Tokens classic) ➡️ Generate new token واضبط صلاحية repo."
                            )
                            save_token_chk = st.checkbox("حفظ الرمز تلقائياً على هذا الجهاز لعدم طلبه مجدداً", value=True)

                        st.markdown(
                            f"""
                            <div style="font-size: 0.85rem; color: #94a3b8; margin-top: -6px; margin-bottom: 12px;">
                                💡 <b>ملاحظة:</b> إذا تركت حقل الاسم فارغاً، سيتم التسمية تلقائياً: <code>{default_fallback}</code>. وعند كتابة أي اسم مخصص سيتم استبدال <code>Update project</code> به فوراً في سجل GitHub.
                            </div>
                            """,
                            unsafe_allow_html=True,
                        )

                        col_gbtn1, col_gbtn2, col_gbtn3 = st.columns([2, 1.3, 1])
                        with col_gbtn1:
                            btn_exec = st.form_submit_button("🚀 تأكيد ورفع التحديثات إلى GitHub", use_container_width=True, type="primary")
                        with col_gbtn2:
                            btn_quick = st.form_submit_button("⚡ رفع فوري وتلقائي", use_container_width=True)
                        with col_gbtn3:
                            btn_cancel = st.form_submit_button("❌ إلغاء", use_container_width=True)

                        if btn_cancel:
                            st.session_state["show_git_update_form"] = False
                            st.session_state["show_git_pull_form"] = False
                            st.session_state["pm_git_pull_confirm"] = False
                            st.session_state.pop("input_git_commit_msg", None)
                            st.rerun()

                        if btn_exec or btn_quick:
                            # Final safety check
                            cur_dist_dirs = [d for d in ["dist", "build", "built"] if os.path.exists(os.path.join(app_dir, d))]
                            if cur_dist_dirs:
                                st.error("⛔ تم رفض الرفع لوجود مجلدات dist أو build!")
                            else:
                                active_token = saved_gh_token or (token_input_val or "").strip()
                                if not saved_gh_token and save_token_chk and active_token:
                                    save_github_token(active_token, app_dir)

                                now_str = datetime.datetime.now().strftime('%Y-%m-%d %H:%M')
                                if btn_quick:
                                    msg_final = f"Update project - {now_str}"
                                else:
                                    user_text = (commit_msg_input or "").strip()
                                    if not user_text:
                                        msg_final = f"Update project - {now_str}"
                                    elif append_timestamp and not bool(re.search(r'\d{4}-\d{2}-\d{2}', user_text)):
                                        msg_final = f"{user_text} - {now_str}"
                                    else:
                                        msg_final = user_text

                                with st.spinner(f"⏳ جاري حفظ وتأمين ورفع التحديثات باسم «{msg_final}» إلى GitHub..."):
                                    try:
                                        success, user_msg, detailed_log = sync_project_to_github(msg_final, app_dir, custom_token=active_token)
                                        if success:
                                            if "💡" in user_msg or "لا توجد أي تعديلات" in user_msg:
                                                st.session_state["git_push_info_msg"] = user_msg
                                            else:
                                                st.session_state["git_push_success_msg"] = f"✅ {user_msg}"
                                                st.balloons()
                                            st.session_state["show_git_update_form"] = False
                                            st.session_state.pop("input_git_commit_msg", None)
                                            st.rerun()
                                        else:
                                            st.error(f"❌ {user_msg}")
                                            with st.expander("🔍 تفاصيل التشخيص الفني ومخرجات Git (Diagnostics Log)", expanded=True):
                                                st.code(detailed_log, language="text")
                                    except Exception as ex:
                                        st.error(f"❌ حدث خطأ أثناء معالجة الرفع: {ex}")

                    st.markdown("<hr style='margin: 10px 0; border-color: rgba(148, 163, 184, 0.2);'>", unsafe_allow_html=True)

    # ── Pull from GitHub Confirmation Form ────────────────────────────────
    if st.session_state.get("show_git_pull_form", False):
        col_pull_pad1, col_pull_center, col_pull_pad2 = st.columns([0.6, 6.8, 0.6])
        with col_pull_center:
            with st.container(border=True):
                st.markdown(
                    """
                    <div style="background: linear-gradient(135deg, #042f2e 0%, #115e59 50%, #042f2e 100%);
                                border: 2px solid #2dd4bf; border-radius: 10px; padding: 16px 20px; margin-bottom: 12px;
                                box-shadow: 0 4px 18px rgba(45, 212, 191, 0.25);">
                        <div style="display:flex; align-items:center; gap:8px; font-weight:900; font-size:1.18rem; color:#2dd4bf;">
                            <span>⬇️</span> سحب وتحديث التعديلات من منصة GitHub (Git Pull)
                        </div>
                        <div style="color:#f1f5f9; font-size:0.95rem; margin-top:8px; line-height: 1.7;">
                            • سيتم استعادة وتصفير ملفات المشروعات والإعدادات المؤقتة محلياً عبر:<br>
                            &nbsp;&nbsp;<code style="background:rgba(0,0,0,0.4); color:#a7f3d0; padding:2px 8px; border-radius:4px;">git restore profiles.json profiles.json.bak user_settings.json</code><br>
                            • ثم سحب وتطبيق أحدث التعديلات والملفات والمشاريع من مستودع GitHub عبر:<br>
                            &nbsp;&nbsp;<code style="background:rgba(0,0,0,0.4); color:#a7f3d0; padding:2px 8px; border-radius:4px;">git pull</code><br>
                            • بعد انتهاء العملية سيتم تحديث شاشة التطبيق فوراً لعرض أحدث المشروعات والتحديثات البرمجية.
                        </div>
                    </div>
                    """,
                    unsafe_allow_html=True,
                )

                saved_pull_gh_token = get_saved_github_token(app_dir)
                token_pull_val = ""
                if not saved_pull_gh_token:
                    col_tok1, col_tok2 = st.columns([3.2, 1.2])
                    with col_tok1:
                        token_pull_val = st.text_input(
                            "🔑 رمز GitHub Token (اختياري - مطلوب فقط للمستودعات الخاصة):",
                            type="password",
                            placeholder="ghp_xxxxxxxxxxxxxxxxxxxx...",
                            key="input_pull_gh_pat_token",
                            help="إذا كان المستودع خاصاً ولم تقم بحفظ الرمز بعد، يمكنك إدخاله هنا."
                        )

                col_pbtn1, col_pbtn2 = st.columns([2, 1])
                with col_pbtn1:
                    btn_exec_pull = st.button("✅ تأكيد وسحب التعديلات الآن (Pull)", use_container_width=True, type="primary", key="btn_confirm_git_pull")
                with col_pbtn2:
                    btn_cancel_pull = st.button("❌ إلغاء السحب (Cancel)", use_container_width=True, key="btn_cancel_git_pull")

                if btn_cancel_pull:
                    st.session_state["show_git_pull_form"] = False
                    st.session_state["pm_git_pull_confirm"] = False
                    st.rerun()

                if btn_exec_pull:
                    active_pull_token = saved_pull_gh_token or (token_pull_val or "").strip()
                    with st.spinner("⏳ جاري فحص التعديلات المحلية مقارنةً بمنصة GitHub..."):
                        local_chk_mgr = check_local_code_newer_than_github(app_dir, custom_token=active_pull_token)
                    if local_chk_mgr.get("is_local_newer"):
                        st.session_state["_gh_pull_older_ctx"] = {
                            "local_info": local_chk_mgr,
                            "token": active_pull_token,
                            "source": "manager",
                        }
                        st.session_state.pop("_gh_pull_older_err", None)
                        st.session_state["_gh_pull_older_modal_active"] = True
                        st.rerun()
                    with st.spinner("⏳ جاري سحب أحدث التحديثات والمشروعات من مستودع GitHub..."):
                        try:
                            success, user_msg, detailed_log = pull_project_from_github(app_dir, custom_token=active_pull_token, mode="merge")
                            if success:
                                st.session_state["show_git_pull_form"] = False
                                st.session_state["pm_git_pull_confirm"] = False
                                st.session_state["pm_git_pull_success_modal"] = True
                                st.session_state["pm_git_pull_output"] = str(user_msg or "").split("\n")[0].strip()
                                st.session_state.pop("git_pull_success_msg", None)
                                st.rerun()
                            else:
                                st.error(f"❌ {user_msg}")
                                with st.expander("🔍 تفاصيل التشخيص الفني ومخرجات Git (Diagnostics Log)", expanded=True):
                                    st.code(detailed_log, language="text")
                        except Exception as ex:
                            st.error(f"❌ حدث خطأ أثناء سحب التعديلات: {ex}")

                st.markdown("<hr style='margin: 10px 0; border-color: rgba(148, 163, 184, 0.2);'>", unsafe_allow_html=True)

    # ── Create New Project Form (Enhanced 2-Step Workflow with Dependency Validation) ──
    if st.session_state.get("show_create_profile_form", False):
        col_cf_pad1, col_cf_center, col_cf_pad2 = st.columns([0.5, 7.0, 0.5])
        with col_cf_center:
            with st.container(border=True):
                st.markdown(
                    """
                    <style>
                    div.new-project-box div[data-testid="stTextInput"] label,
                    div.new-project-box div[data-testid="stTextInput"] label p {
                        font-size: 1.40rem !important;
                        font-weight: 900 !important;
                        color: #fbbf24 !important;
                        line-height: 1.2 !important;
                        text-align: center !important;
                        display: block !important;
                        width: 100% !important;
                        margin-bottom: 4px !important;
                        text-shadow: 0 0 12px rgba(251, 191, 36, 0.45) !important;
                    }
                    div.new-project-box div[data-testid="stTextInput"] input {
                        font-size: 1.45rem !important;
                        font-weight: 900 !important;
                        color: #38bdf8 !important;
                        background: #080f1d !important;
                        border: 1.8px solid #38bdf8 !important;
                        border-radius: 8px !important;
                        padding: 6px 14px !important;
                        text-align: center !important;
                        box-shadow: 0 0 14px rgba(56, 189, 248, 0.25) !important;
                        text-shadow: 0 0 10px rgba(56, 189, 248, 0.4) !important;
                    }
                    div.new-project-box div[data-testid="stTextInput"] input:focus {
                        border-color: #67e8f9 !important;
                        box-shadow: 0 0 22px rgba(103, 232, 249, 0.55) !important;
                        color: #67e8f9 !important;
                    }
                    </style>
                    <div class="new-project-box" style="margin-bottom: 4px;">
                        <div style="
                            background: linear-gradient(135deg, #b45309 0%, #d97706 50%, #b45309 100%);
                            color: #ffffff !important;
                            padding: 6px 16px;
                            border-radius: 8px;
                            font-weight: 900;
                            font-size: 18px;
                            margin-bottom: 12px;
                            display: flex;
                            align-items: center;
                            justify-content: center;
                            gap: 10px;
                            border: 1.5px solid #fbbf24;
                            box-shadow: 0 0 16px rgba(251, 191, 36, 0.35);
                        ">
                            <span style="font-size: 24px;">✨</span>
                            <span style="color: #ffffff !important; font-size: 20px; font-weight: 900;">إنشاء مشروع إنشائي جديد — New Project</span>
                        </div>
                    </div>
                    """,
                    unsafe_allow_html=True,
                )

                # Track workflow step (Step 1: Selection & Check, Step 2: Confirmation & Default Values)
                curr_step = st.session_state.get("_new_proj_step", 1)

                if curr_step == 1:
                    # ── Step 1: Project Name & Module Selection ──────────────────────
                    st.markdown('<div class="new-project-box">', unsafe_allow_html=True)
                    new_p_name = st.text_input(
                        "اسم المشروع الجديد (Project Name):",
                        value=st.session_state.get("_new_proj_saved_name", f"مشروع {len(projects) + 1}"),
                        placeholder="أدخل اسم المشروع (مثلاً: حصر الخرسانات، برج النور...)",
                        key="input_new_project_name",
                    )
                    st.session_state["_new_proj_saved_name"] = new_p_name
                    st.markdown('</div>', unsafe_allow_html=True)

                    st.markdown(
                        """
                        <div style="background: linear-gradient(135deg, #1e1b4b 0%, #312e81 100%); border: 1.5px solid #818cf8; border-radius: 10px; padding: 12px 18px; margin: 10px 0 12px 0;">
                            <div style="font-weight: 900; font-size: 17px; color: #ffffff; display: flex; align-items: center; gap: 8px;">
                                <span>🎛️</span> New Project – Select Modules (تحديد الموديولات للمشروع الجديد)
                            </div>
                            <div style="font-size: 14px; color: #cbd5e1; margin-top: 4px; font-weight: 600;">
                                Please select the Modules you want to open in this new Project. (يرجى اختيار الموديولات التي ترغب في تفعيلها وفتحها في هذا المشروع الجديد).
                            </div>
                        </div>
                        <style>
                        /* ── New Project Module Selection Checkbox Cards & Text Wrap (Compact) ── */
                        [data-testid="stMainBlockContainer"] div[data-testid="stColumn"] > div[data-testid="stVerticalBlock"]:has(div[class*="st-key-chk_new_proj_"]) {
                            gap: 4px !important;
                        }
                        [data-testid="stMainBlockContainer"] div[data-testid="stColumn"]:has(div[class*="st-key-chk_new_proj_"]) div[data-testid="stVerticalBlock"] {
                            gap: 4px !important;
                        }
                        [data-testid="stMainBlockContainer"] div[class*="st-key-chk_new_proj_"] {
                            background: rgba(15, 23, 42, 0.65) !important;
                            border: 1.2px solid rgba(148, 163, 184, 0.25) !important;
                            border-radius: 8px !important;
                            padding: 4px 10px !important;
                            margin-bottom: 4px !important;
                            min-height: 38px !important;
                            display: flex !important;
                            align-items: center !important;
                            box-sizing: border-box !important;
                            transition: all 0.2s ease-in-out !important;
                        }
                        [data-testid="stMainBlockContainer"] div[class*="st-key-chk_new_proj_"]:hover {
                            background: rgba(30, 27, 75, 0.75) !important;
                            border-color: #818cf8 !important;
                            box-shadow: 0 2px 8px rgba(99, 102, 241, 0.25) !important;
                        }
                        [data-testid="stMainBlockContainer"] div[class*="st-key-chk_new_proj_"] div[data-baseweb="checkbox"],
                        [data-testid="stMainBlockContainer"] div[class*="st-key-chk_new_proj_"] label[data-baseweb="checkbox"] {
                            margin: 0 !important;
                            padding: 0 !important;
                        }
                        [data-testid="stMainBlockContainer"] div[class*="st-key-chk_new_proj_"] > label {
                            display: flex !important;
                            flex-direction: row !important;
                            align-items: center !important;
                            gap: 8px !important;
                            width: 100% !important;
                            margin: 0 !important;
                            padding: 0 !important;
                            cursor: pointer !important;
                        }
                        [data-testid="stMainBlockContainer"] div[class*="st-key-chk_new_proj_"] label div[data-testid="stMarkdownContainer"] {
                            flex: 1 1 auto !important;
                            min-width: 0 !important;
                            width: 100% !important;
                            white-space: normal !important;
                            word-break: break-word !important;
                            overflow-wrap: break-word !important;
                        }
                        [data-testid="stMainBlockContainer"] div[class*="st-key-chk_new_proj_"] label div[data-testid="stMarkdownContainer"] p,
                        [data-testid="stMainBlockContainer"] div[class*="st-key-chk_new_proj_"] label span {
                            white-space: normal !important;
                            word-break: break-word !important;
                            overflow-wrap: break-word !important;
                            line-height: 1.24 !important;
                            font-size: 12.8px !important;
                            font-weight: 700 !important;
                            color: #f1f5f9 !important;
                            margin: 0 !important;
                            padding: 0 !important;
                            display: block !important;
                            unicode-bidi: plaintext !important;
                        }
                        </style>
                        """,
                        unsafe_allow_html=True,
                    )

                    # Quick Select / Deselect Toolbar
                    c_sel_all, c_desel_all, _ = st.columns([1.5, 1.8, 4.7])
                    with c_sel_all:
                        if st.button("☑️ تحديد الكل", key="btn_new_proj_sel_all", use_container_width=True):
                            for m in ALL_MODULES:
                                st.session_state[f"chk_new_proj_{m['idx']}"] = True
                            st.rerun()
                    with c_desel_all:
                        if st.button("🔄 إلغاء تحديد الكل", key="btn_new_proj_desel_all", use_container_width=True):
                            for m in ALL_MODULES:
                                st.session_state[f"chk_new_proj_{m['idx']}"] = False
                            st.rerun()

                    # Grid of Module Checkboxes
                    grid_del_cols = 2
                    del_cols = st.columns(grid_del_cols)
                    selected_module_indices = []

                    for ci, mod in enumerate(ALL_MODULES):
                        default_val = st.session_state.get(f"chk_new_proj_{mod['idx']}", True)
                        with del_cols[ci % grid_del_cols]:
                            is_checked = st.checkbox(
                                mod["name"],
                                value=default_val,
                                key=f"chk_new_proj_{mod['idx']}",
                            )
                            if is_checked:
                                selected_module_indices.append(mod["idx"])

                    # ── Live Dependency Validation ─────────────────────────────
                    is_valid_sel, sel_violations = validate_new_project_module_selection(selected_module_indices)

                    if not is_valid_sel:
                        violation_items_html = "".join([
                            f"""<li style="margin: 6px 0; color: #ffffff; font-size: 15px;">
                                ⚠️ <b>{v.get('message', '')}</b>
                                {f"<div style='color: #fecaca; font-size: 13px; margin-top: 2px;'>🔗 طبيعة الاعتمادية: {v['relationship']}</div>" if 'relationship' in v else ''}
                            </li>"""
                            for v in sel_violations
                        ])

                        st.markdown(
                            f"""
                            <div style="background: linear-gradient(135deg, #450a0a 0%, #7f1d1d 50%, #3f0a0a 100%); border: 2.5px solid #ef4444; border-radius: 12px; padding: 16px 20px; margin: 14px 0 10px 0; box-shadow: 0 6px 25px rgba(239, 68, 68, 0.40);">
                                <div style="color: #ffffff; font-weight: 900; font-size: 18px; display: flex; align-items: center; gap: 10px; border-bottom: 1.5px solid rgba(239, 68, 68, 0.6); padding-bottom: 8px;">
                                    <span style="font-size: 24px;">⛔</span>
                                    <span>اختيار الموديولات غير مسموح — MODULE SELECTION NOT ALLOWED</span>
                                </div>
                                <div style="margin-top: 10px;">
                                    <ul style="margin: 0; padding-right: 20px; list-style: disc;">
                                        {violation_items_html}
                                    </ul>
                                </div>
                                <div style="color: #fef08a; font-size: 13.5px; font-weight: 700; margin-top: 10px; background: rgba(0, 0, 0, 0.35); padding: 8px 12px; border-radius: 6px; border-right: 4px solid #fef08a;">
                                    ℹ️ <b>تعليمات الارتباط الهندسي:</b> عند اختيار Module 1 (التصميم الإنشائي المتكامل)، يجب تفعيل موديولات الأعمدة والقواعد والميدات (Modules 2..7) معه لأن حساباته تستدعي معادلاتها.
                                </div>
                            </div>
                            """,
                            unsafe_allow_html=True,
                        )

                    # Action Buttons
                    c_next, c_cancel, _ = st.columns([2.2, 1.2, 4.6])
                    with c_next:
                        btn_next_disabled = not is_valid_sel or not new_p_name.strip()
                        if st.button(
                            "🚀 متابعة وتأكيد إنشاء المشروع (Create & Open)",
                            type="primary",
                            use_container_width=True,
                            disabled=btn_next_disabled,
                            help="إنشاء المشروع الجديد وفتحه للعمل فوراً" if not btn_next_disabled else "يرجى تصحيح اختيار الموديولات وإدخال اسم المشروع أولاً",
                            key="btn_create_proj_direct",
                        ):
                            p_name_final = new_p_name.strip()
                            chosen_indices = selected_module_indices
                            # Clean Creation: strictly using ECP_DEFAULTS (copy_from=None)
                            created_name = create_project(p_name_final, copy_from=None, enabled_modules=chosen_indices)
                            set_project_enabled_modules(created_name, chosen_indices)
                            st.session_state["show_create_profile_form"] = False
                            st.session_state["_new_proj_step"] = 1
                            st.session_state.pop("_new_proj_saved_name", None)
                            st.session_state.pop("_new_proj_selected_indices", None)
                            for m in ALL_MODULES:
                                st.session_state.pop(f"chk_new_proj_{m['idx']}", None)
                            st.session_state["nav_view"] = "module"
                            st.session_state["in_module"] = True
                            st.session_state["_collapse_sidebar_on_project_open"] = True
                            cfg_set("selected_module_idx", chosen_indices[0])
                            st.session_state["selected_module_idx"] = chosen_indices[0]
                            st.session_state["_force_module_idx"] = chosen_indices[0]
                            st.success(f"✅ تم إنشاء وتفعيل المشروع الجديد «{created_name}» بنجاح!")
                            st.rerun()
                    with c_cancel:
                        if st.button("❌ إلغاء", key="btn_cancel_step1", use_container_width=True):
                            st.session_state["show_create_profile_form"] = False
                            st.session_state["_new_proj_step"] = 1
                            st.session_state.pop("_new_proj_saved_name", None)
                            st.session_state.pop("_new_proj_selected_indices", None)
                            for m in ALL_MODULES:
                                st.session_state.pop(f"chk_new_proj_{m['idx']}", None)
                            st.rerun()

        st.markdown("<hr style='margin: 10px 0; border-color: rgba(148, 163, 184, 0.2);'>", unsafe_allow_html=True)

    # ── Import Project Form (Compact) ──────────────────────────────────────
    if st.session_state.get("show_import_profile_form", False):
        st.markdown(
            """<div style="background: rgba(22, 101, 52, 0.2); border: 1.5px solid #4ade80; border-radius: 8px; padding: 10px 16px; margin: 8px 0 10px 0;">
                <div style="font-weight: 800; color: #4ade80; font-size: 18px;">📥 استيراد مشاريع من ملف JSON</div>
            </div>""",
            unsafe_allow_html=True,
        )
        ci1, ci2 = st.columns([3, 1])
        with ci1:
            uploaded_json = st.file_uploader("📂 اختر ملف JSON:", type=["json"], key="uploader_project_json_file")
            overwrite_choice = st.checkbox("استبدال المشاريع الموجودة بنفس الاسم (Overwrite)", value=False)
        with ci2:
            st.markdown("<div style='margin-top:24px;'></div>", unsafe_allow_html=True)
            ci_a, ci_b = st.columns(2)
            with ci_a:
                if st.button("📥 استيراد", use_container_width=True, type="primary"):
                    if uploaded_json is not None:
                        try:
                            json_raw = uploaded_json.read().decode("utf-8")
                            ok, msg = import_project_json(json_raw, overwrite=overwrite_choice)
                            if ok:
                                st.session_state["show_import_profile_form"] = False
                                st.success(msg)
                                st.rerun()
                            else:
                                st.error(msg)
                        except Exception as ex:
                            st.error(f"خطأ: {ex}")
                    else:
                        st.warning("يرجى اختيار ملف أولاً.")
            with ci_b:
                if st.button("❌ إلغاء", use_container_width=True, key="btn_cancel_import"):
                    st.session_state["show_import_profile_form"] = False
                    st.rerun()
        st.markdown("<hr style='margin:6px 0; border-color: rgba(148, 163, 184, 0.2);'>", unsafe_allow_html=True)

    # ── Delete Confirmation Dialog (ENLARGED + WARNING BEEP) ───────────────
    if st.session_state.get("_profile_to_delete"):
        del_target = st.session_state["_profile_to_delete"]
        # Trigger strong emergency warning whistle before the confirmation message
        play_delete_confirmation_whistle(f"app_del_proj_{del_target}")
        st.markdown(
            f"""
            <div dir="rtl" style="background: linear-gradient(135deg, #450a0a 0%, #7f1d1d 50%, #3f0a0a 100%); border: 3.5px solid #ef4444; border-radius: 14px; padding: 22px 26px; margin: 12px 0 16px 0; box-shadow: 0 10px 35px rgba(239, 68, 68, 0.45); text-align: right;">
                <div style="color: #ffffff; font-weight: 900; font-size: 24px; margin-bottom: 12px; display: flex; align-items: center; gap: 12px; border-bottom: 2px solid rgba(239, 68, 68, 0.6); padding-bottom: 10px;">
                    <span style="font-size: 32px;">🚨</span>
                    <span>تأكيد حذف المشروع بالكامل — DELETE PROJECT CONFIRMATION</span>
                </div>
                <div style="font-size: 20px; color: #fef08a; font-weight: 900; line-height: 1.7; margin-bottom: 10px;">
                    ⚠️ سيتم حذف المشروع بالكامل بجميع البيانات والموديولات  !
                </div>
                <div style="font-size: 17px; color: #fee2e2; font-weight: 700; line-height: 1.6; margin-bottom: 12px;">
                    المشروع المستهدف بالحذف: <b style="color: #ffffff; font-size: 20px; text-decoration: underline;">«{del_target}»</b>
                </div>
                <div style="background: rgba(0, 0, 0, 0.45); border: 1.5px solid rgba(254, 202, 202, 0.3); border-radius: 8px; padding: 12px 18px; color: #fca5a5; font-size: 15px; font-weight: 700;">
                    🚨 <b>تحذير:</b> سيتم حذف ملفات المشروع وجميع الحسابات والتصميمات الخاصة به بشكل نهائي.
                </div>
            </div>
            """,
            unsafe_allow_html=True,
        )

        col_in_sure, col_btn_sure, col_btn_cancel = st.columns([3.4, 2.2, 1.4])
        with col_in_sure:
            sure_text = st.text_input(
                'اكتب العبارة "I am sure" أو "نعم" لتأكيد حذف المشروع:',
                key=f"input_sure_del_proj_{del_target}",
                placeholder="I am sure أو نعم",
                help="اكتب I am sure أو نعم لتفعيل زر حذف المشروع النهائي",
            )
        clean_sure = (sure_text or "").strip().lower()
        is_sure_matched = clean_sure in ["i am sure", "i'm sure", "im sure", "sure", "yes", "نعم", "تأكيد", "تاكيد", "حذف"]

        with col_btn_sure:
            st.markdown("<div style='margin-top: 28px;'></div>", unsafe_allow_html=True)
            if st.button(
                "🗑️ نعم، احذف المشروع",
                key=f"btn_confirm_del_proj_{del_target}",
                use_container_width=True,
                type="primary",
                disabled=not is_sure_matched,
            ):
                del_ok = delete_project(del_target)
                st.session_state["_profile_to_delete"] = None
                st.session_state.pop("_play_strong_whistle_now", None)
                st.session_state.pop("_last_del_confirm_whistle_token", None)
                st.session_state.pop(f"input_sure_del_proj_{del_target}", None)
                if del_ok:
                    st.success(f"✅ تم حذف المشروع «{del_target}» بالكامل بنجاح.")
                else:
                    st.error(f"تعذر حذف المشروع «{del_target}».")
                st.rerun()

        with col_btn_cancel:
            st.markdown("<div style='margin-top: 28px;'></div>", unsafe_allow_html=True)
            if st.button("❌ تراجع / إلغاء", key=f"btn_cancel_del_proj_{del_target}", use_container_width=True):
                st.session_state["_profile_to_delete"] = None
                st.session_state.pop("_play_strong_whistle_now", None)
                st.session_state.pop("_last_del_confirm_whistle_token", None)
                st.session_state.pop(f"input_sure_del_proj_{del_target}", None)
                st.rerun()

        if not is_sure_matched:
            st.caption("💡 اكتب **I am sure** أو **نعم** في الحقل أعلاه لتفعيل زر الحذف النهائي للمشروع.")

        st.markdown("<hr style='margin:6px 0; border-color: rgba(148, 163, 184, 0.2);'>", unsafe_allow_html=True)

    # ── CSS for Project Manager: Active Project Card (Green Theme) & Saved Projects Directory ─────────
    render_custom_html(
        """
        <style>
        /* ── Top Pinned Active Project Card (Vibrant Thick Cheerful Emerald-Cyan Frame) ── */
        div[data-testid="stVerticalBlockBorderWrapper"]:has(.project-box-active),
        div[class*="st-key-app_active_project_card"] {
            border: 4px solid #10b981 !important;
            border-radius: 16px !important;
            background: linear-gradient(135deg, rgba(6, 78, 59, 0.42) 0%, rgba(15, 23, 42, 0.95) 50%, rgba(14, 116, 144, 0.32) 100%) !important;
            box-shadow: 0 8px 32px rgba(16, 185, 129, 0.38), 0 0 22px rgba(56, 189, 248, 0.26), inset 0 1px 1px rgba(167, 243, 208, 0.22) !important;
            padding: 16px 20px 18px 20px !important;
            margin-bottom: 22px !important;
            transition: all 0.25s ease-in-out !important;
        }

        div[data-testid="stVerticalBlockBorderWrapper"]:has(.project-box-active):hover,
        div[class*="st-key-app_active_project_card"]:hover {
            border-color: #10b981 !important;
            box-shadow: 0 8px 34px rgba(16, 185, 129, 0.42), 0 0 24px rgba(56, 189, 248, 0.28) !important;
        }

        div[data-testid="stVerticalBlockBorderWrapper"]:has(.project-box-active) > div[data-testid="stVerticalBlock"],
        div[class*="st-key-app_active_project_card"] > div[data-testid="stVerticalBlock"] {
            background: transparent !important;
        }

        /* Ensure Active Project Card action row sits cleanly above any sibling wrappers */
        div[class*="st-key-app_active_project_card"] [data-testid="stHorizontalBlock"],
        div[data-testid="stVerticalBlockBorderWrapper"]:has(.project-box-active) [data-testid="stHorizontalBlock"] {
            position: relative !important;
            z-index: 3 !important;
        }
        div[class*="st-key-app_active_project_card"] button:not(:disabled),
        div[class*="st-key-app_active_project_card"] button:not(:disabled) *,
        div[class*="st-key-app_active_project_card"] [data-testid="stTooltipHoverTarget"]:not(:has(button:disabled)),
        div[class*="st-key-app_active_project_card"] [data-testid="stTooltipHoverTarget"]:not(:has(button:disabled)) * {
            cursor: pointer !important;
        }

        /* Red background styling for ALL "🚀 تشغيل" (Run) buttons in Projects Manager (Active & Saved Projects) */
        div[class*="st-key-btn_run_"] button,
        div[class*="st-key-btn_run_saved_"] button,
        div[class*="st-key-app_active_project_card"] button[kind="primary"],
        div[data-testid="stVerticalBlockBorderWrapper"]:has(.project-box-active) button[kind="primary"] {
            background: linear-gradient(135deg, #dc2626 0%, #b91c1c 100%) !important;
            background-color: #dc2626 !important;
            border: 1.5px solid #f87171 !important;
            color: #ffffff !important;
            font-weight: 900 !important;
            box-shadow: 0 3px 10px rgba(220, 38, 38, 0.40) !important;
            transition: all 0.2s ease-in-out !important;
        }
        div[class*="st-key-btn_run_"] button *,
        div[class*="st-key-btn_run_saved_"] button * {
            color: #ffffff !important;
            font-weight: 900 !important;
        }

        div[class*="st-key-btn_run_"] button:hover,
        div[class*="st-key-btn_run_saved_"] button:hover,
        div[class*="st-key-app_active_project_card"] button[kind="primary"]:hover,
        div[data-testid="stVerticalBlockBorderWrapper"]:has(.project-box-active) button[kind="primary"]:hover {
            background: linear-gradient(135deg, #ef4444 0%, #dc2626 100%) !important;
            background-color: #ef4444 !important;
            border-color: #fca5a5 !important;
            box-shadow: 0 5px 16px rgba(239, 68, 68, 0.60) !important;
            transform: translateY(-1px) !important;
        }

        /* Distinct styling for secondary buttons and download button inside Active Project Card */
        div[class*="st-key-app_active_project_card"] button[kind="secondary"],
        div[class*="st-key-app_active_project_card"] [data-testid="stDownloadButton"] button,
        div[data-testid="stVerticalBlockBorderWrapper"]:has(.project-box-active) button[kind="secondary"],
        div[data-testid="stVerticalBlockBorderWrapper"]:has(.project-box-active) [data-testid="stDownloadButton"] button {
            background: #ffffff !important;
            border: 1.5px solid #059669 !important;
            color: #064e3b !important;
            font-weight: 800 !important;
            box-shadow: 0 1px 4px rgba(0, 0, 0, 0.08) !important;
            transition: all 0.2s ease !important;
        }

        div[class*="st-key-app_active_project_card"] button[kind="secondary"]:hover,
        div[class*="st-key-app_active_project_card"] [data-testid="stDownloadButton"] button:hover,
        div[data-testid="stVerticalBlockBorderWrapper"]:has(.project-box-active) button[kind="secondary"]:hover,
        div[data-testid="stVerticalBlockBorderWrapper"]:has(.project-box-active) [data-testid="stDownloadButton"] button:hover {
            background: #ecfdf5 !important;
            border-color: #047857 !important;
            color: #047857 !important;
            box-shadow: 0 3px 10px rgba(5, 150, 105, 0.25) !important;
        }

        /* Distinct Delete Project button */
        div[class*="st-key-btn_del_"] button {
            border-color: #ef4444 !important;
            color: #dc2626 !important;
        }
        div[class*="st-key-btn_del_"] button:hover {
            background: #fef2f2 !important;
            border-color: #b91c1c !important;
            color: #b91c1c !important;
            box-shadow: 0 3px 10px rgba(239, 68, 68, 0.25) !important;
        }

        /* ── Saved Projects Cards - Dark (Odd items) ── */
        div[data-testid="stVerticalBlockBorderWrapper"]:has(.project-box-saved.project-box-dark),
        div[data-testid="stVerticalBlockBorderWrapper"]:has(.project-box-saved):has(.project-box-dark) {
            border: 1.8px solid rgba(148, 163, 184, 0.25) !important;
            border-radius: 12px !important;
            background: linear-gradient(135deg, #090d16 0%, #0f172a 60%, #1e293b 100%) !important;
            box-shadow: 0 4px 16px rgba(0, 0, 0, 0.40) !important;
            padding: 10px 14px !important;
            margin-bottom: 8px !important;
            transition: border-color 0.2s ease, box-shadow 0.2s ease;
        }

        div[data-testid="stVerticalBlockBorderWrapper"]:has(.project-box-saved.project-box-dark):hover,
        div[data-testid="stVerticalBlockBorderWrapper"]:has(.project-box-saved):has(.project-box-dark):hover {
            border-color: #38bdf8 !important;
            box-shadow: 0 6px 22px rgba(0, 0, 0, 0.55), 0 0 14px rgba(56, 189, 248, 0.25) !important;
        }

        /* ── Saved Projects Cards - Light Gray (Even items) ── */
        div[data-testid="stVerticalBlockBorderWrapper"]:has(.project-box-saved.project-box-light),
        div[data-testid="stVerticalBlockBorderWrapper"]:has(.project-box-saved):has(.project-box-light) {
            border: 1.8px solid rgba(15, 23, 42, 0.35) !important;
            border-radius: 12px !important;
            background: linear-gradient(135deg, #94a3b8 0%, #64748b 50%, #475569 100%) !important;
            box-shadow: 0 4px 16px rgba(0, 0, 0, 0.25) !important;
            padding: 10px 14px !important;
            margin-bottom: 8px !important;
            transition: border-color 0.2s ease, box-shadow 0.2s ease;
        }

        div[data-testid="stVerticalBlockBorderWrapper"]:has(.project-box-saved.project-box-light):hover,
        div[data-testid="stVerticalBlockBorderWrapper"]:has(.project-box-saved):has(.project-box-light):hover {
            border-color: #38bdf8 !important;
            box-shadow: 0 6px 22px rgba(0, 0, 0, 0.35), 0 0 14px rgba(56, 189, 248, 0.30) !important;
        }

        /* Ensure inner vertical block doesn't set conflicting background */
        div[data-testid="stVerticalBlockBorderWrapper"]:has(.project-box-saved) > div[data-testid="stVerticalBlock"] {
            background: transparent !important;
        }

        /* ── Set Active Button Styling ── */
        div[class*="st-key-btn_set_active_"] button {
            background: linear-gradient(135deg, #0284c7 0%, #0369a1 100%) !important;
            color: #ffffff !important;
            border: 1.5px solid #38bdf8 !important;
            font-weight: 800 !important;
            font-size: 13.5px !important;
            border-radius: 8px !important;
            padding: 6px 10px !important;
            transition: all 0.2s ease !important;
        }
        div[class*="st-key-btn_set_active_"] button:hover {
            background: linear-gradient(135deg, #0369a1 0%, #075985 100%) !important;
            border-color: #7dd3fc !important;
            box-shadow: 0 3px 12px rgba(56, 189, 248, 0.45) !important;
            transform: translateY(-1px) !important;
        }
        </style>
        """
    )

    all_pnames = list(projects.keys())
    if not all_pnames:
        st.info("ℹ️ لا توجد مشاريع مسجلة حالياً. يمكنك إنشاء أول مشروع عبر زر «➕ مشروع جديد» بالأعلى.")
        return

    # Ensure active_name is valid and exists in projects
    if active_name not in all_pnames and all_pnames:
        active_name = all_pnames[0]
        set_active_project(active_name)

    ACCENT_PALETTE = [
        {"accent": "#0ea5e9", "bg": "rgba(14, 165, 233, 0.12)", "border": "rgba(14, 165, 233, 0.40)", "tag": "#38bdf8"},  # Sky Cyan
        {"accent": "#a855f7", "bg": "rgba(168, 85, 247, 0.12)", "border": "rgba(168, 85, 247, 0.40)", "tag": "#c084fc"},  # Purple
        {"accent": "#f59e0b", "bg": "rgba(245, 158, 11, 0.12)", "border": "rgba(245, 158, 11, 0.40)", "tag": "#fbbf24"},  # Amber
        {"accent": "#14b8a6", "bg": "rgba(20, 184, 166, 0.12)", "border": "rgba(20, 184, 166, 0.40)", "tag": "#2dd4bf"},  # Teal
        {"accent": "#6366f1", "bg": "rgba(99, 102, 241, 0.12)", "border": "rgba(99, 102, 241, 0.40)", "tag": "#818cf8"},  # Indigo
        {"accent": "#f43f5e", "bg": "rgba(244, 63, 94, 0.12)", "border": "rgba(244, 63, 94, 0.40)", "tag": "#fb7185"},   # Rose
    ]

    # ── SECTION 1: ACTIVE PROJECT (PINNED AT THE TOP IN GREEN) ──────────────
    st.markdown(
        "<div style='margin:10px 0 8px 0; font-weight: 800; font-size: 18px; color: #4ade80; display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 8px;'>"
        "<span>🟢 المشروع الحالي النشط (Active Project):</span>"
        "<span style='font-size: 12.5px; font-weight: 800; color: #4ade80; background: rgba(34, 197, 94, 0.15); padding: 3px 12px; border-radius: 8px; border: 1px solid rgba(34, 197, 94, 0.4);'>⭐ Pinned Active</span>"
        "</div>",
        unsafe_allow_html=True,
    )

    pname = active_name
    summary = get_project_summary(pname)
    safe_pname = get_safe_project_filename_prefix(pname)
    p_updated = summary.get("updated_at", "-")
    p_last_used = summary.get("last_used_at", p_updated)
    enabled_mods = get_project_enabled_modules(pname)

    # Detect clone/copy count
    copy_count = pname.count("(نسخة)")
    if copy_count >= 2:
        copy_badge_html = f'<span style="background: rgba(245, 158, 11, 0.22); color: #92400e; border: 1.5px solid #d97706; padding: 2px 9px; border-radius: 6px; font-size: 12px; font-weight: 800;">📋 نسخة مكررة ({copy_count})</span>'
    elif copy_count == 1:
        copy_badge_html = '<span style="background: rgba(245, 158, 11, 0.18); color: #b45309; border: 1.5px solid #d97706; padding: 2px 9px; border-radius: 6px; font-size: 12px; font-weight: 800;">📋 نسخة</span>'
    else:
        copy_badge_html = ""

    # Modules badge
    mod_map = {m["idx"]: m for m in ALL_MODULES}
    valid_enabled = [i for i in enabled_mods if i in mod_map]
    if len(valid_enabled) < len(ALL_MODULES):
        short_names = ", ".join([mod_map[i]["short"] for i in valid_enabled])
        custom_badge_html = f'<span style="background: rgba(245, 158, 11, 0.18); color: #b45309; border: 1.5px solid #f59e0b; padding: 3px 10px; border-radius: 14px; font-size: 12.5px; font-weight: 800;">🎛️ مخصص ({len(valid_enabled)}): {short_names}</span>'
    else:
        custom_badge_html = f'<span style="background: rgba(2, 132, 199, 0.15); color: #0369a1; border: 1.5px solid #0284c7; padding: 3px 10px; border-radius: 14px; font-size: 12px; font-weight: 800;">🧩 كافة الموديولات ({len(ALL_MODULES)})</span>'

    p_last_used_clean = p_last_used[:16] if p_last_used and len(p_last_used) >= 16 else (p_last_used or "-")
    p_updated_clean = p_updated[:16] if p_updated and len(p_updated) >= 16 else (p_updated or "-")

    last_used_pill_html = f'''<div style="color: #94a3b8; display: inline-flex; align-items: center; gap: 5px; font-size: 13px; text-shadow: 0 1px 2px rgba(0,0,0,0.85);">
        <span style="font-weight: 700;">🕒 آخر تشغيل:</span>
        <span style="font-weight: 800; font-family: monospace;">{p_last_used_clean}</span>
    </div>'''

    if p_last_used_clean != p_updated_clean and p_updated_clean != "-":
        updated_pill_html = f'''<div style="color: #94a3b8; display: inline-flex; align-items: center; gap: 5px; font-size: 13px; text-shadow: 0 1px 2px rgba(0,0,0,0.85);">
            <span style="font-weight: 700;">✏️ آخر تعديل:</span>
            <span style="font-weight: 800; font-family: monospace;">{p_updated_clean}</span>
        </div>'''
    else:
        updated_pill_html = ""

    # ── SPLIT ROW: [المشروع النشط (compact)] + [الأدوات المركزية للمكتب الفني (equal height)] ──
    render_custom_html(
        """
        <style>
        /* Equal-height row: both bordered panels stretch to the tallest one */
        div[data-testid="stHorizontalBlock"]:has(.st-key-app_active_project_card):has(.st-key-pm_central_tools_card) {
            align-items: stretch !important;
            margin-bottom: 22px !important;
        }
        div[data-testid="stColumn"]:has(.st-key-app_active_project_card),
        div[data-testid="stColumn"]:has(.st-key-pm_central_tools_card) {
            display: flex !important;
            flex-direction: column !important;
        }
        div[data-testid="stColumn"]:has(.st-key-app_active_project_card) div:has(.st-key-app_active_project_card),
        div[data-testid="stColumn"]:has(.st-key-pm_central_tools_card) div:has(.st-key-pm_central_tools_card),
        div[data-testid="stColumn"] div[class*="st-key-app_active_project_card"],
        div[data-testid="stColumn"] div[class*="st-key-pm_central_tools_card"] {
            flex: 1 1 auto !important;
            height: 100% !important;
            box-sizing: border-box !important;
        }
        div[data-testid="stColumn"]:has(.st-key-app_active_project_card) div:has(.st-key-app_active_project_card),
        div[data-testid="stColumn"]:has(.st-key-pm_central_tools_card) div:has(.st-key-pm_central_tools_card) {
            display: flex !important;
            flex-direction: column !important;
        }
        div[data-testid="stColumn"] div[class*="st-key-app_active_project_card"],
        div[data-testid="stColumn"] div[class*="st-key-pm_central_tools_card"] {
            margin-bottom: 0 !important;
        }

        /* ── Compact action buttons inside #pm-active-project-panel ── */
        div[data-testid="stVerticalBlockBorderWrapper"]:has(#pm-active-project-panel) div[class*="st-key-btn_run_"] button,
        div[data-testid="stVerticalBlockBorderWrapper"]:has(#pm-active-project-panel) div[class*="st-key-btn_rename_"] button,
        div[data-testid="stVerticalBlockBorderWrapper"]:has(#pm-active-project-panel) div[class*="st-key-btn_mod_cfg_"] button,
        div[data-testid="stVerticalBlockBorderWrapper"]:has(#pm-active-project-panel) div[class*="st-key-btn_delete_mod_"] button,
        div[data-testid="stVerticalBlockBorderWrapper"]:has(#pm-active-project-panel) div[class*="st-key-btn_restore_mod_"] button,
        div[data-testid="stVerticalBlockBorderWrapper"]:has(#pm-active-project-panel) div[class*="st-key-btn_exp_"] button,
        div[data-testid="stVerticalBlockBorderWrapper"]:has(#pm-active-project-panel) div[class*="st-key-btn_dup_"] button,
        div[data-testid="stVerticalBlockBorderWrapper"]:has(#pm-active-project-panel) div[class*="st-key-btn_del_"] button {
            padding: 0.35rem 0.55rem !important;
            font-size: 0.84rem !important;
            white-space: nowrap !important;
            min-height: 36px !important;
        }
        div[data-testid="stVerticalBlockBorderWrapper"]:has(#pm-active-project-panel) div[class*="st-key-btn_run_"] button *,
        div[data-testid="stVerticalBlockBorderWrapper"]:has(#pm-active-project-panel) div[class*="st-key-btn_rename_"] button *,
        div[data-testid="stVerticalBlockBorderWrapper"]:has(#pm-active-project-panel) div[class*="st-key-btn_mod_cfg_"] button *,
        div[data-testid="stVerticalBlockBorderWrapper"]:has(#pm-active-project-panel) div[class*="st-key-btn_delete_mod_"] button *,
        div[data-testid="stVerticalBlockBorderWrapper"]:has(#pm-active-project-panel) div[class*="st-key-btn_restore_mod_"] button *,
        div[data-testid="stVerticalBlockBorderWrapper"]:has(#pm-active-project-panel) div[class*="st-key-btn_exp_"] button *,
        div[data-testid="stVerticalBlockBorderWrapper"]:has(#pm-active-project-panel) div[class*="st-key-btn_dup_"] button *,
        div[data-testid="stVerticalBlockBorderWrapper"]:has(#pm-active-project-panel) div[class*="st-key-btn_del_"] button * {
            font-size: 0.84rem !important;
            white-space: nowrap !important;
            line-height: 1.25 !important;
        }

        /* ── #pm-central-tools-panel: equal-height companion panel (same frame as the active project card) ── */
        div[data-testid="stColumn"] div[class*="st-key-pm_central_tools_card"],
        div[data-testid="stVerticalBlockBorderWrapper"]:has(#pm-central-tools-panel) {
            border: 4px solid #10b981 !important;
            border-radius: 16px !important;
            background: linear-gradient(135deg, rgba(6, 78, 59, 0.42) 0%, rgba(15, 23, 42, 0.95) 50%, rgba(14, 116, 144, 0.32) 100%) !important;
            box-shadow: 0 8px 32px rgba(16, 185, 129, 0.38), 0 0 22px rgba(56, 189, 248, 0.26), inset 0 1px 1px rgba(167, 243, 208, 0.22) !important;
            padding: 14px 16px 16px 16px !important;
            height: 100% !important;
            display: flex !important;
            flex-direction: column !important;
            justify-content: space-between !important;
            box-sizing: border-box !important;
        }
        div[class*="st-key-pm_central_tools_card"] > div[data-testid="stVerticalBlock"] {
            flex: 1 1 auto !important;
            height: 100% !important;
            display: flex !important;
            flex-direction: column !important;
            justify-content: space-between !important;
            background: transparent !important;
            gap: 0.55rem !important;
        }
        #pm-central-tools-panel {
            direction: rtl;
            text-align: center;
            font-size: 15px;
            font-weight: 900;
            color: #a7f3d0;
            padding: 2px 6px 8px 6px;
            margin-bottom: 2px;
            border-bottom: 1.5px solid rgba(5, 150, 105, 0.35);
            height: auto;
            box-sizing: border-box;
        }
        div[class*="st-key-pm_open_master_db_btn"] button,
        div[class*="st-key-pm_open_multi_boq_btn"] button,
        div[class*="st-key-pm_open_quick_rc_btn"] button {
            width: 100% !important;
            min-height: 46px !important;
            border-radius: 10px !important;
            padding: 0.35rem 0.6rem !important;
            font-weight: 900 !important;
            white-space: normal !important;
            line-height: 1.35 !important;
            transition: all 0.2s ease !important;
        }
        div[class*="st-key-pm_open_master_db_btn"] button * ,
        div[class*="st-key-pm_open_multi_boq_btn"] button * ,
        div[class*="st-key-pm_open_quick_rc_btn"] button * {
            font-size: 0.9rem !important;
            font-weight: 900 !important;
            white-space: normal !important;
        }
        div[class*="st-key-pm_open_master_db_btn"] button {
            background: linear-gradient(135deg, #f59e0b 0%, #d97706 100%) !important;
            border: 2px solid #fde047 !important;
            box-shadow: 0 3px 12px rgba(245, 158, 11, 0.40) !important;
        }
        div[class*="st-key-pm_open_master_db_btn"] button * { color: #1c1917 !important; }
        div[class*="st-key-pm_open_multi_boq_btn"] button {
            background: linear-gradient(135deg, #6d28d9 0%, #4c1d95 100%) !important;
            border: 2px solid #c4b5fd !important;
            box-shadow: 0 3px 12px rgba(109, 40, 217, 0.45) !important;
            min-height: 44px !important;
            height: auto !important;
            padding: 0.28rem 0.5rem !important;
            white-space: pre-line !important;
            line-height: 1.2 !important;
            text-align: center !important;
        }
        div[class*="st-key-pm_open_multi_boq_btn"] button * {
            color: #ffffff !important;
            font-size: 0.84rem !important;
            white-space: pre-line !important;
            line-height: 1.15 !important;
            margin: 0 !important;
            text-align: center !important;
        }
        div[class*="st-key-pm_open_quick_rc_btn"] button {
            background: linear-gradient(135deg, #0ea5e9 0%, #0369a1 100%) !important;
            border: 2px solid #7dd3fc !important;
            box-shadow: 0 3px 12px rgba(14, 165, 233, 0.45) !important;
        }
        div[class*="st-key-pm_open_quick_rc_btn"] button * { color: #ffffff !important; }
        div[class*="st-key-pm_open_master_db_btn"] button:hover,
        div[class*="st-key-pm_open_multi_boq_btn"] button:hover,
        div[class*="st-key-pm_open_quick_rc_btn"] button:hover {
            transform: translateY(-1px) !important;
            filter: brightness(1.12) !important;
        }
        </style>
        """
    )

    col_active_proj, col_central_tools = st.columns([3.1, 1.15], gap="small")

    with col_active_proj:
        with st.container(border=True, key="app_active_project_card"):
            row_html = f"""<div class="project-box-active" id="pm-active-project-panel">
                <div style="
                    background: transparent;
                    border-radius: 8px;
                    border-right: 7px solid #059669;
                    padding: 4px 12px 10px 12px;
                    margin-bottom: 12px;
                    border-bottom: 1.5px solid rgba(5, 150, 105, 0.25);
                ">
                    <!-- Top Row: Number Badge (Right), Centered Project Title, Status Badges (Left) -->
                    <div style="display: grid; grid-template-columns: 1fr auto 1fr; align-items: center; gap: 10px; margin-bottom: 8px;">
                        <div style="display: flex; align-items: center; justify-content: flex-start; gap: 8px;">
                            <span style="background: linear-gradient(135deg, #059669 0%, #047857 100%); color: #ffffff; font-weight: 900; font-size: 13.5px; padding: 3px 10px; border-radius: 6px; border: 1.5px solid #047857; letter-spacing: 0.5px; white-space: nowrap;">★ المشروع النشط</span>
                        </div>
                        <div style="display: flex; align-items: center; justify-content: center; gap: 8px; text-align: center;">
                            <span style="font-size: 21px; font-weight: 900; color: #fde047; letter-spacing: 0.3px; text-shadow: 0 1px 2px rgba(0, 0, 0, 0.45), 0 0 1px rgba(0, 0, 0, 0.5); line-height: 1.3;">⭐ 🏗️ {pname}</span>
                            {copy_badge_html}
                        </div>
                        <div style="display: flex; align-items: center; justify-content: flex-end; gap: 8px; flex-wrap: wrap;">
                            <span style="background: rgba(5, 150, 105, 0.15); color: #065f46; border: 1.5px solid #059669; padding: 3px 12px; border-radius: 16px; font-size: 13px; font-weight: 800; display: inline-flex; align-items: center; gap: 6px; white-space: nowrap;">🟢 المشروع النشط حالياً</span>
                            {custom_badge_html}
                        </div>
                    </div>
                    <!-- Bottom Sub-Row: Timestamps & Activity Chips -->
                    <div style="display: flex; align-items: center; gap: 14px; flex-wrap: wrap; padding-top: 4px; font-size: 12.5px;">
                        {last_used_pill_html}
                        {updated_pill_html}
                    </div>
                </div>
            </div>"""
            render_custom_html(row_html)

            # Action buttons — Run, Rename, Modules Config, Delete Module, Restore Module, JSON Export, Clone, Delete Project
            trash_for_pname = get_deleted_modules_trash(pname)
            has_trash = len(trash_for_pname) > 0

            b1, b_rn, b2, b3, b4, b5, b6, b7 = st.columns([1.05, 1.25, 1.5, 1.2, 1.1, 1.15, 0.85, 0.5], gap="small")
            with b1:
                saved_mod = summary.get("module_idx", 0)
                target_mod = saved_mod if saved_mod in enabled_mods else enabled_mods[0]
                st.button(
                    "🚀 تشغيل",
                    key=f"btn_run_{pname}",
                    type="primary",
                    use_container_width=True,
                    on_click=_on_launch_project,
                    args=(pname, target_mod),
                )
            with b_rn:
                is_rn_open = st.session_state.get(f"_show_rename_{pname}", False)
                btn_rn_label = "🔼 إخفاء" if is_rn_open else "✏️ تغيير الاسم"
                if st.button(
                    btn_rn_label,
                    key=f"btn_rename_{pname}",
                    use_container_width=True,
                    help=f"تغيير اسم مشروع {pname}",
                ):
                    st.session_state[f"_show_rename_{pname}"] = not is_rn_open
                    st.session_state[f"_show_mod_config_{pname}"] = False
                    st.session_state[f"_show_delete_mod_{pname}"] = False
                    st.session_state[f"_show_restore_mod_{pname}"] = False
                    st.session_state[f"input_rename_proj_{safe_pname}"] = pname
                    st.rerun()
            with b2:
                is_mod_open = st.session_state.get(f"_show_mod_config_{pname}", False)
                btn_mod_label = "🔼 إخفاء" if is_mod_open else "🎛️ تخصيص موديولات"
                if st.button(
                    btn_mod_label,
                    key=f"btn_mod_cfg_{pname}",
                    use_container_width=True,
                    help=f"تخصيص الموديولات المتاحة لمشروع {pname}",
                ):
                    st.session_state[f"_show_mod_config_{pname}"] = not is_mod_open
                    st.session_state[f"_show_rename_{pname}"] = False
                    st.session_state[f"_show_delete_mod_{pname}"] = False
                    st.session_state[f"_show_restore_mod_{pname}"] = False
                    st.rerun()
            with b3:
                is_del_mod_open = st.session_state.get(f"_show_delete_mod_{pname}", False)
                btn_del_mod_label = "🔼 إخفاء" if is_del_mod_open else "🗑️ حذف موديولات"
                if st.button(
                    btn_del_mod_label,
                    key=f"btn_delete_mod_{pname}",
                    use_container_width=True,
                    help=f"حذف (soft delete) موديولات من مشروع {pname} مع إمكانية الاستعادة لاحقاً",
                ):
                    st.session_state[f"_show_delete_mod_{pname}"] = not is_del_mod_open
                    st.session_state[f"_show_rename_{pname}"] = False
                    st.session_state[f"_show_mod_config_{pname}"] = False
                    st.session_state[f"_show_restore_mod_{pname}"] = False
                    st.session_state.pop(f"_pending_batch_del_{pname}", None)
                    st.session_state.pop(f"_batch_warning_{pname}", None)
                    st.rerun()
            with b4:
                is_restore_open = st.session_state.get(f"_show_restore_mod_{pname}", False)
                btn_restore_label = "🔼 إخفاء" if is_restore_open else "♻️ استعادة"
                if st.button(
                    btn_restore_label,
                    key=f"btn_restore_mod_{pname}",
                    use_container_width=True,
                    help=f"استعادة موديول محذوف في مشروع {pname}" if has_trash else "لا توجد موديولات محذوفة في هذا المشروع",
                    disabled=not has_trash,
                ):
                    st.session_state[f"_show_restore_mod_{pname}"] = not is_restore_open
                    st.session_state[f"_show_rename_{pname}"] = False
                    st.session_state[f"_show_mod_config_{pname}"] = False
                    st.session_state[f"_show_delete_mod_{pname}"] = False
                    st.rerun()

            with b5:
                st.download_button(
                    label="📤 تصدير JSON",
                    data=lambda _p=pname: export_project_json(_p),
                    file_name=f"{safe_pname}project.json",
                    mime="application/json",
                    key=f"btn_exp_{pname}",
                    use_container_width=True,
                )
            with b6:
                if st.button(
                    "📋 نسخ",
                    key=f"btn_dup_{pname}",
                    use_container_width=True,
                ):
                    new_cloned = duplicate_project(pname)
                    st.success(f"تم نسخ المشروع: {new_cloned}")
                    st.rerun()
            with b7:
                if st.button(
                    "🗑️",
                    key=f"btn_del_{pname}",
                    use_container_width=True,
                    help=f"حذف مشروع «{pname}» نهائياً" if len(projects) > 1 else "لا يمكن حذف المشروع الوحيد المتبقي",
                    disabled=(len(projects) <= 1),
                ):
                    import time as _t_act_del
                    st.session_state["_profile_to_delete"] = None
                    st.session_state["_app_center_del_proj_modal"] = {
                        "name": pname,
                        "token": f"app_proj_del_{int(_t_act_del.time() * 1000)}",
                    }

            # ── Interactive Rename Project Drawer (Hide/Show) ───────────────────
            if st.session_state.get(f"_show_rename_{pname}", False):
                with st.container(border=True):
                    st.markdown(
                        f"""
                        <div style="background: linear-gradient(135deg, #0b1f3a 0%, #1e3a8a 100%); border: 1.5px solid #38bdf8; border-radius: 8px; padding: 10px 16px; margin-bottom: 10px;">
                            <div style="font-weight: 800; font-size: 16px; color: #ffffff; display: flex; align-items: center; gap: 8px;">
                                <span>✏️</span> تغيير اسم المشروع (Rename Project): <b style="color: #fef08a;">«{pname}»</b>
                            </div>
                            <div style="font-size: 13px; color: #cbd5e1; margin-top: 4px;">
                                أدخل الاسم الجديد للمشروع واضغط «حفظ الاسم الجديد» أو اضغط Enter. سيتم تحديث اسم المشروع في كافة السجلات مع الحفاظ الكامل على جميع الحسابات والموديولات والتصميمات.
                            </div>
                        </div>
                        """,
                        unsafe_allow_html=True,
                    )

                    rn_input_key = f"input_rename_proj_{safe_pname}"
                    if rn_input_key not in st.session_state:
                        st.session_state[rn_input_key] = pname

                    with st.form(key=f"form_rename_proj_{safe_pname}", clear_on_submit=False):
                        col_rn_input, col_rn_save, col_rn_cancel, _rn_pad = st.columns([4.2, 1.8, 1.2, 2.8])
                        with col_rn_input:
                            new_name_val = st.text_input(
                                "اسم المشروع الجديد:",
                                key=rn_input_key,
                                label_visibility="collapsed",
                                placeholder="اكتب الاسم الجديد للمشروع...",
                            )
                        with col_rn_save:
                            btn_save_rn = st.form_submit_button(
                                "💾 حفظ الاسم الجديد",
                                type="primary",
                                use_container_width=True,
                            )
                        with col_rn_cancel:
                            btn_cancel_rn = st.form_submit_button(
                                "❌ إلغاء",
                                use_container_width=True,
                            )

                        if btn_cancel_rn:
                            st.session_state[f"_show_rename_{pname}"] = False
                            st.session_state.pop(rn_input_key, None)
                            st.rerun()

                        if btn_save_rn:
                            submitted_val = st.session_state.get(rn_input_key, new_name_val)
                            cleaned_name = (submitted_val or "").strip()
                            if not cleaned_name:
                                st.error("⚠️ يرجى إدخال اسم صحيح وغير فارغ للمشروع.")
                            elif cleaned_name == pname:
                                st.warning("⚠️ الاسم المدخل مطابق للاسم الحالي للمشروع دون تغيير.")
                            elif cleaned_name in projects:
                                st.error(f"⛔ يوجد مشروع آخر بالفعل بنفس الاسم «{cleaned_name}». يرجى اختيار اسم فريد.")
                            else:
                                if rename_project(pname, cleaned_name):
                                    st.session_state[f"_show_rename_{pname}"] = False
                                    st.session_state[f"_show_rename_{cleaned_name}"] = False
                                    st.session_state.pop(rn_input_key, None)
                                    st.success(f"✅ تم تغيير اسم المشروع بنجاح إلى: «{cleaned_name}»")
                                    st.rerun()
                                else:
                                    st.error("❌ تعذر تغيير اسم المشروع. يرجى المحاولة مرة أخرى.")

            # ── Interactive Module Customizer Drawer (Hide/Show) ─────────────────
            if st.session_state.get(f"_show_mod_config_{pname}", False):
                with st.container(border=True):
                    cur_enabled = get_project_enabled_modules(pname)
                    cur_trash = get_deleted_modules_trash(pname)
                    deleted_indices = [int(k) for k in cur_trash.keys()]
                    # Available modules that are currently active (NOT in trash)
                    avail_mods = [m for m in ALL_MODULES if m["idx"] not in deleted_indices]

                    with st.form(key=f"form_mod_config_{pname}"):
                        # Top Row with Info Banner + Submit Save Button
                        col_head_info, col_head_save = st.columns([5.4, 1.6])
                        with col_head_info:
                            st.markdown(
                                f"""
                                <div style="background: linear-gradient(135deg, #1e1b4b 0%, #312e81 100%); border: 1.5px solid #818cf8; border-radius: 8px; padding: 8px 14px;">
                                    <div style="font-weight: 800; font-size: 16px; color: #ffffff; display: flex; align-items: center; gap: 8px;">
                                        <span>🎛️</span> تخصيص الموديولات المتاحة لمشروع: <b style="color: #38bdf8;">«{pname}»</b>
                                    </div>
                                    <div style="font-size: 13px; color: #cbd5e1; margin-top: 2px;">
                                        اختر الموديولات التي ترغب في إظهارها في القائمة الجانبية لهذا المشروع، وسيتم إخفاء باقي الموديولات غير المحددة.
                                    </div>
                                </div>
                                """,
                                unsafe_allow_html=True,
                            )
                        with col_head_save:
                            st.markdown("<div style='margin-top: 6px;'></div>", unsafe_allow_html=True)
                            submit_save = st.form_submit_button("💾 حفظ التخصيص", type="primary", use_container_width=True)

                        st.markdown("<div style='margin-top: 8px;'></div>", unsafe_allow_html=True)

                        # Dynamically render checkboxes ONLY for available (non-deleted) modules
                        checkbox_results = {}
                        if avail_mods:
                            st.markdown(
                                """
                                <style>
                                [data-testid="stMainBlockContainer"] div[class*="st-key-chk_mod_cfg_"] {
                                    background: rgba(15, 23, 42, 0.65) !important;
                                    border: 1.2px solid rgba(148, 163, 184, 0.25) !important;
                                    border-radius: 10px !important;
                                    padding: 10px 14px !important;
                                    margin-bottom: 10px !important;
                                    min-height: 66px !important;
                                    display: flex !important;
                                    align-items: center !important;
                                    box-sizing: border-box !important;
                                    transition: all 0.2s ease-in-out !important;
                                }
                                [data-testid="stMainBlockContainer"] div[class*="st-key-chk_mod_cfg_"]:hover {
                                    background: rgba(30, 41, 59, 0.90) !important;
                                    border-color: #38bdf8 !important;
                                    box-shadow: 0 4px 14px rgba(56, 189, 248, 0.25) !important;
                                }
                                [data-testid="stMainBlockContainer"] div[class*="st-key-chk_mod_cfg_"] > label {
                                    display: flex !important;
                                    flex-direction: row !important;
                                    align-items: flex-start !important;
                                    gap: 12px !important;
                                    width: 100% !important;
                                    margin: 0 !important;
                                    cursor: pointer !important;
                                }
                                [data-testid="stMainBlockContainer"] div[class*="st-key-chk_mod_cfg_"] label div[data-testid="stMarkdownContainer"] {
                                    flex: 1 1 auto !important;
                                    min-width: 0 !important;
                                    width: 100% !important;
                                    white-space: normal !important;
                                    word-break: break-word !important;
                                    overflow-wrap: break-word !important;
                                }
                                [data-testid="stMainBlockContainer"] div[class*="st-key-chk_mod_cfg_"] label div[data-testid="stMarkdownContainer"] p,
                                [data-testid="stMainBlockContainer"] div[class*="st-key-chk_mod_cfg_"] label span {
                                    white-space: normal !important;
                                    word-break: break-word !important;
                                    overflow-wrap: break-word !important;
                                    line-height: 1.25 !important;
                                    font-size: 13px !important;
                                    font-weight: 700 !important;
                                    color: #f1f5f9 !important;
                                    margin: 0 !important;
                                    padding: 0 !important;
                                    display: block !important;
                                    unicode-bidi: plaintext !important;
                                }
                                </style>
                                """,
                                unsafe_allow_html=True,
                            )
                            grid_num_cols = 2
                            grid_cols = st.columns(grid_num_cols)
                            for ci, mod in enumerate(avail_mods):
                                with grid_cols[ci % grid_num_cols]:
                                    checkbox_results[mod["idx"]] = st.checkbox(
                                        mod["name"],
                                        value=(mod["idx"] in cur_enabled),
                                        key=f"chk_mod_cfg_{pname}_{mod['idx']}",
                                    )
                        else:
                            st.info("ℹ️ جميع الموديولات في هذا المشروع محذوفة. يمكنك استعادتها من زر ♻️ استعادة.")

                        if submit_save:
                            chosen_mods = [idx for idx, checked in checkbox_results.items() if checked]
                            if not chosen_mods and avail_mods:
                                st.warning("⚠️ يرجى اختيار موديول واحد على الأقل.")
                            else:
                                set_project_enabled_modules(pname, chosen_mods)
                                st.session_state[f"_show_mod_config_{pname}"] = False
                                st.rerun()

                    # Close button
                    c_close, _ = st.columns([1.5, 8.5])
                    with c_close:
                        if st.button("❌ إغلاق بدون حفظ", key=f"btn_close_mods_{pname}", use_container_width=True):
                            st.session_state[f"_show_mod_config_{pname}"] = False
                            st.rerun()

                st.markdown("<hr style='margin:6px 0; border-color: rgba(148, 163, 184, 0.2);'>", unsafe_allow_html=True)

            # ── Delete Modules Drawer (Checklist + Smart Dependency Validation + "I am sure" Confirmation) ──
            if st.session_state.get(f"_show_delete_mod_{pname}", False):
                with st.container(border=True):
                    cur_trash_del = get_deleted_modules_trash(pname)
                    deleted_idxs_del = [int(k) for k in cur_trash_del.keys()]
                    # Available modules that are currently active (NOT in trash)
                    deletable_mods = [m for m in ALL_MODULES if m["idx"] not in deleted_idxs_del]

                    # Informational Header on Linked & Unlinked Modules
                    links_map_html = (
                        f'<div dir="rtl" style="direction: rtl !important; text-align: right !important; background: linear-gradient(135deg, #0f172a 0%, #1e1b4b 50%, #2e1065 100%); border: 2.5px solid #8b5cf6; border-radius: 14px; padding: 20px 24px; margin-bottom: 16px; box-shadow: 0 6px 24px rgba(139, 92, 246, 0.25);">'
                        f'<div style="font-weight: 900; font-size: 20px; color: #f5d0fe; display: flex; align-items: center; justify-content: flex-start; gap: 10px; margin-bottom: 16px; border-bottom: 1.5px solid rgba(216, 180, 254, 0.30); padding-bottom: 10px; direction: rtl; text-align: right;">'
                        f'<span style="font-size: 26px;">🔗</span>'
                        f'<span>خريطة وقواعد الارتباطات الهندسية لحذف الموديولات — مشروع: <b style="color: #fbcfe8;">«{pname}»</b></span>'
                        f'</div>'

                        # Rule 1: Module 1 (Can be deleted alone)
                        f'<div style="background: rgba(15, 23, 42, 0.75); border: 2px solid #3b82f6; border-right: 7px solid #2563eb; border-radius: 12px; padding: 16px 20px; margin-bottom: 16px; direction: rtl !important; text-align: right !important;">'
                        f'<div style="color: #93c5fd; font-weight: 900; font-size: 16.5px; margin-bottom: 10px; display: flex; align-items: center; gap: 8px; direction: rtl; text-align: right;">'
                        f'<span style="font-size: 22px;">🔹</span>'
                        f'<span>1️⃣ موديول 1: التصميم الإنشائي المتكامل (Module 1: Integrated Structural Design) — [مسموح حذفه بمفرده]:</span>'
                        f'</div>'
                        f'<div style="color: #cbd5e1; font-size: 14px; font-weight: 700; margin-bottom: 10px; line-height: 1.6; direction: rtl; text-align: right;">'
                        f'يمكن حذف هذا الموديول بمفرده بأمان تام؛ وستستمر الموديولات التابعة التالية بالعمل في المشروع كأنظمة مستقلة بمدخلات تصميم يدوية:'
                        f'</div>'
                        f'<div style="color: #ffffff; font-size: 14.5px; font-weight: 700; line-height: 2.1; padding-right: 12px; direction: rtl; text-align: right;">'
                        f'• <span style="color: #818cf8;">موديول 2: الأعمدة المستطيلة (Module 2: Rectangular Columns)</span><br/>'
                        f'• <span style="color: #fbbf24;">موديول 3: القواعد المنفصلة (Module 3: Isolated Footings ECP 203)</span><br/>'
                        f'• <span style="color: #fbbf24;">موديول 4: تصميم قاعدة مشتركة لعمودين (Module 4: Two-columns combined footings)</span><br/>'
                        f'• <span style="color: #fbbf24;">موديول 5: قواعد الشدادات - الجار (Module 5: Reinforced Concrete Strap Footing)</span><br/>'
                        f'• <span style="color: #fbbf24;">موديول 6: قاعدة جار ركن بشداد مائل (Module 6: Corner Footing with Diagonal Strap)</span><br/>'
                        f'• <span style="color: #34d399;">موديول 7: تصميم وتفاصيل الميدات والسملات (Module 7: Ground Beam Design & Detailing)</span>'
                        f'</div>'
                        f'<div style="color: #38bdf8; font-size: 13.5px; font-weight: 700; margin-top: 10px; background: rgba(56, 189, 248, 0.10); padding: 8px 12px; border-radius: 6px; border-right: 4px solid #38bdf8; direction: rtl; text-align: right;">'
                        f'← لا يتأثر عمل أي موديول من الموديولات التابعة الستة المذكورة أعلاه عند حذف موديول 1 منفرداً.'
                        f'</div>'
                        f'</div>'

                        # Rule 2: Modules 2..7 (Cannot be deleted alone while Module 1 is active)
                        f'<div style="background: rgba(15, 23, 42, 0.75); border: 2px solid #ef4444; border-right: 7px solid #dc2626; border-radius: 12px; padding: 16px 20px; margin-bottom: 16px; direction: rtl !important; text-align: right !important;">'
                        f'<div style="color: #fca5a5; font-weight: 900; font-size: 16.5px; margin-bottom: 10px; display: flex; align-items: center; gap: 8px; direction: rtl; text-align: right;">'
                        f'<span style="font-size: 22px;">🔒</span>'
                        f'<span>2️⃣ الموديولات التابعة لموديول 1 (لا يمكن حذف أي منها بمفرده طالما موديول 1 نشط في المشروع):</span>'
                        f'</div>'
                        f'<div style="color: #fecaca; font-size: 13.5px; font-weight: 700; margin-bottom: 10px; line-height: 1.6; direction: rtl; text-align: right;">'
                        f'⚠️ السبب: موديول 1 يستدعي معادلات وحسابات هذه الموديولات لشبكة الأعمدة والأساسات والميدات، لذا لا يمكن حذف أي منها إلا بحذف موديول 1 معها في نفس الدفعة، أو إذا كان موديول 1 محذوفاً بالفعل:'
                        f'</div>'
                        f'<div style="color: #ffffff; font-size: 14.5px; font-weight: 700; line-height: 2.1; padding-right: 12px; direction: rtl; text-align: right;">'
                        f'• <span style="color: #818cf8;">موديول 2: الأعمدة المستطيلة (Module 2: Rectangular Columns)</span><br/>'
                        f'• <span style="color: #fbbf24;">موديول 3: القواعد المنفصلة (Module 3: Isolated Footings ECP 203)</span><br/>'
                        f'• <span style="color: #fbbf24;">موديول 4: تصميم قاعدة مشتركة لعمودين (Module 4: Two-columns combined footings)</span><br/>'
                        f'• <span style="color: #fbbf24;">موديول 5: قواعد الشدادات - الجار (Module 5: Reinforced Concrete Strap Footing)</span><br/>'
                        f'• <span style="color: #fbbf24;">موديول 6: قاعدة جار ركن بشداد مائل (Module 6: Corner Footing with Diagonal Strap)</span><br/>'
                        f'• <span style="color: #34d399;">موديول 7: تصميم وتفاصيل الميدات والسملات (Module 7: Ground Beam Design & Detailing)</span>'
                        f'</div>'
                        f'</div>'

                        # Rule 3: Modules 8..14 (Standalone, can be deleted freely)
                        f'<div style="background: rgba(15, 23, 42, 0.75); border: 2px solid #22c55e; border-right: 7px solid #16a34a; border-radius: 12px; padding: 16px 20px; direction: rtl !important; text-align: right !important;">'
                        f'<div style="color: #86efac; font-weight: 900; font-size: 16.5px; margin-bottom: 10px; display: flex; align-items: center; gap: 8px; direction: rtl; text-align: right;">'
                        f'<span style="font-size: 22px;">🔓</span>'
                        f'<span>3️⃣ باقي الموديولات المستقلة (يمكن حذف أي موديول منها بحرية تامة دون أي ارتباط):</span>'
                        f'</div>'
                        f'<div style="color: #bbf7d0; font-size: 13.5px; font-weight: 700; margin-bottom: 10px; line-height: 1.6; direction: rtl; text-align: right;">'
                        f'✅ هذه الموديولات مستقلة بـ 0 اعتماديات متبادلة، ويمكن حذف أي منها منفرداً أو ضمن مجموعة دون التأثير على أي موديول آخر:'
                        f'</div>'
                        f'<div style="color: #ffffff; font-size: 14.5px; font-weight: 700; line-height: 2.1; padding-right: 12px; direction: rtl; text-align: right;">'
                        f'• <span style="color: #60a5fa;">موديول 8: اللبشة المسلحة (Module 8: Raft Foundations)</span><br/>'
                        f'• <span style="color: #a7f3d0;">موديول 9: بلاطات الأرضيات الخرسانية SOG (Module 9: Ground Slabs)</span><br/>'
                        f'• <span style="color: #34d399;">موديول 10: قواعد الخزانات الدائرية (Module 10: Circular Tank Foundations)</span><br/>'
                        f'• <span style="color: #93c5fd;">موديول 11: البلاطة اللاكمرية المستقلة (Module 11: Standalone - Flat Slabs)</span><br/>'
                        f'• <span style="color: #f472b6;">موديول 12: أقطار وأوزان حديد التسليح (Module 12: Steel Rebar Dimensions & Weights)</span><br/>'
                        f'• <span style="color: #c084fc;">موديول 13: حصر الكميات الخرسانية (Module 13: Concrete Quantity Survey)</span><br/>'
                        f'• <span style="color: #fb923c;">موديول 15: اعمال المباني والمحارة (Module 15: Masonry & Plastering Works)</span><br/>'
                        f'• <span style="color: #34d399;">موديول 16: المقايسة الهندسية الموحدة والبيان المجمع (Module 16: Integrated Survey & Cost Estimate)</span>'
                        f'</div>'
                        f'</div>'

                        f'</div>'
                    )
                    st.markdown(links_map_html, unsafe_allow_html=True)

                    if not deletable_mods:
                        st.info("✅ لا توجد موديولات نشطة يمكن حذفها في هذا المشروع.")
                    else:
                        pending_batch = st.session_state.get(f"_pending_batch_del_{pname}", None)
                        batch_warning = st.session_state.get(f"_batch_warning_{pname}", None)

                        # Stage 1: Checklist of Available Modules
                        if pending_batch is None and batch_warning is None:
                            st.markdown(
                                """
                                <div style='font-size: 15px; color: #cbd5e1; margin-bottom: 10px; font-weight: 700;'>حدد الموديولات التي ترغب في حذفها من المشروع (Checklist):</div>
                                <style>
                                [data-testid="stMainBlockContainer"] div[class*="st-key-chk_batch_del_"] {
                                    background: rgba(15, 23, 42, 0.65) !important;
                                    border: 1.2px solid rgba(148, 163, 184, 0.25) !important;
                                    border-radius: 10px !important;
                                    padding: 10px 14px !important;
                                    margin-bottom: 10px !important;
                                    min-height: 66px !important;
                                    display: flex !important;
                                    align-items: center !important;
                                    box-sizing: border-box !important;
                                    transition: all 0.2s ease-in-out !important;
                                }
                                [data-testid="stMainBlockContainer"] div[class*="st-key-chk_batch_del_"]:hover {
                                    background: rgba(69, 10, 10, 0.45) !important;
                                    border-color: #ef4444 !important;
                                    box-shadow: 0 4px 14px rgba(239, 68, 68, 0.25) !important;
                                }
                                [data-testid="stMainBlockContainer"] div[class*="st-key-chk_batch_del_"] > label {
                                    display: flex !important;
                                    flex-direction: row !important;
                                    align-items: flex-start !important;
                                    gap: 12px !important;
                                    width: 100% !important;
                                    margin: 0 !important;
                                    cursor: pointer !important;
                                }
                                [data-testid="stMainBlockContainer"] div[class*="st-key-chk_batch_del_"] label div[data-testid="stMarkdownContainer"] {
                                    flex: 1 1 auto !important;
                                    min-width: 0 !important;
                                    width: 100% !important;
                                    white-space: normal !important;
                                    word-break: break-word !important;
                                    overflow-wrap: break-word !important;
                                }
                                [data-testid="stMainBlockContainer"] div[class*="st-key-chk_batch_del_"] label div[data-testid="stMarkdownContainer"] p,
                                [data-testid="stMainBlockContainer"] div[class*="st-key-chk_batch_del_"] label span {
                                    white-space: normal !important;
                                    word-break: break-word !important;
                                    overflow-wrap: break-word !important;
                                    line-height: 1.45 !important;
                                    font-size: 13.5px !important;
                                    font-weight: 700 !important;
                                    color: #f1f5f9 !important;
                                    margin: 0 !important;
                                    display: block !important;
                                    unicode-bidi: plaintext !important;
                                }
                                </style>
                                """,
                                unsafe_allow_html=True,
                            )
                            selected_for_del = {}
                            grid_del_cols = min(len(deletable_mods), 2)
                            del_cols = st.columns(grid_del_cols)
                            for ci, mod in enumerate(deletable_mods):
                                with del_cols[ci % grid_del_cols]:
                                    selected_for_del[mod["idx"]] = st.checkbox(
                                        f"🗑️ {mod['name']}",
                                        key=f"chk_batch_del_{pname}_{mod['idx']}",
                                        value=False,
                                    )

                            st.markdown("<div style='margin-top: 12px;'></div>", unsafe_allow_html=True)
                            btn_c1, btn_c2, _ = st.columns([2.0, 1.2, 6.8])
                            with btn_c1:
                                if st.button("🔍 متابعة ومراجعة الحذف", key=f"btn_review_del_{pname}", type="primary", use_container_width=True):
                                    chosen_indices = [idx for idx, checked in selected_for_del.items() if checked]
                                    if not chosen_indices:
                                        st.warning("⚠️ يرجى تحديد موديول واحد على الأقل للحذف.")
                                    else:
                                        is_valid, violations, linked_pairs = validate_batch_module_deletion(pname, chosen_indices)
                                        if not is_valid:
                                            play_warning_sound()
                                            st.session_state[f"_batch_warning_{pname}"] = violations
                                            st.rerun()
                                        else:
                                            play_warning_sound()
                                            st.session_state[f"_pending_batch_del_{pname}"] = {
                                                "indices": chosen_indices,
                                                "linked_pairs": linked_pairs,
                                            }
                                            st.rerun()
                            with btn_c2:
                                if st.button("❌ إلغاء", key=f"btn_cancel_del_drawer_{pname}", use_container_width=True):
                                    st.session_state[f"_show_delete_mod_{pname}"] = False
                                    st.rerun()

                        # Stage 2a: Broken Dependency Warning (Blocked)
                        elif batch_warning is not None:
                            play_warning_sound()
                            viol_items_html = "".join([
                                f"<li style='margin: 8px 0; color: #fee2e2; font-size: 15px; font-weight: 600;'>{v}</li>"
                                for v in batch_warning
                            ])
                            warn_dialog_html = (
                                f'<div dir="rtl" style="direction: rtl !important; text-align: right !important; background: linear-gradient(135deg, #450a0a 0%, #7f1d1d 50%, #3f0a0a 100%); border: 3px solid #ef4444; border-radius: 12px; padding: 20px 24px; margin: 10px 0 14px 0; box-shadow: 0 10px 35px rgba(239, 68, 68, 0.45);">'
                                f'<div style="color: #ffffff; font-weight: 900; font-size: 22px; margin-bottom: 12px; display: flex; align-items: center; justify-content: flex-start; gap: 10px; border-bottom: 2px solid rgba(239, 68, 68, 0.6); padding-bottom: 10px; direction: rtl; text-align: right;">'
                                f'<span style="font-size: 28px;">🚫</span>'
                                f'<span>تعذر إتمام الحذف لوجود ارتباطات هندسية غير مكتملة</span>'
                                f'</div>'
                                f'<div style="color: #fee2e2; font-size: 16px; font-weight: 700; line-height: 1.6; margin-bottom: 12px; direction: rtl; text-align: right;">'
                                f'تم رفض تنفيذ عملية الحذف للأسباب التالية:'
                                f'</div>'
                                f'<ul style="margin: 0 0 14px 0; padding-right: 24px; list-style: disc; direction: rtl; text-align: right;">'
                                f'{viol_items_html}'
                                f'</ul>'
                                f'<div style="background: rgba(0, 0, 0, 0.35); border: 1.5px solid rgba(254, 202, 202, 0.25); border-radius: 8px; padding: 10px 16px; color: #fef08a; font-size: 14px; font-weight: 700; direction: rtl; text-align: right;">'
                                f'💡 <b>الحل الهندسي:</b> لحذف أي موديول من موديولات الأعمدة أو القواعد أو الميدات (Modules 2..7)، يجب إما تحديد Module 1 لحذفه معها في نفس الدفعة، أو إلغاء تحديد الموديول التابع والإبقاء عليه نشطاً.'
                                f'</div>'
                                f'</div>'
                            )
                            st.markdown(warn_dialog_html, unsafe_allow_html=True)
                            btn_back, _ = st.columns([2.5, 7.5])
                            with btn_back:
                                if st.button("↩️ العودة وتعديل قائمة الاختيار", key=f"btn_back_from_warn_{pname}", type="primary", use_container_width=True):
                                    st.session_state.pop(f"_batch_warning_{pname}", None)
                                    st.rerun()

                        # Stage 2b: Valid Selection -> "I am sure" Confirmation Dialog
                        elif pending_batch is not None:
                            indices_to_del = pending_batch["indices"]
                            play_delete_confirmation_whistle(f"app_del_batch_{pname}_{sorted(indices_to_del)}")
                            linked_pairs = pending_batch.get("linked_pairs", [])

                            del_names = [
                                next((m["name"] for m in ALL_MODULES if m["idx"] == idx), f"Module {idx}")
                                for idx in indices_to_del
                            ]
                            del_names_html = "".join([
                                f"<li style='margin: 6px 0; color: #ffffff; font-size: 16px; font-weight: 700;'><span style='color: #fef08a;'>{name}</span></li>"
                                for name in del_names
                            ])

                            linked_banner_html = ""
                            if linked_pairs:
                                linked_items = "".join([f"<li style='margin: 4px 0;'>{lp}</li>" for lp in linked_pairs])
                                linked_banner_html = (
                                    f'<div dir="rtl" style="direction: rtl !important; text-align: right !important; background: rgba(234, 179, 8, 0.18); border: 1.5px solid #eab308; border-radius: 8px; padding: 10px 16px; color: #fef08a; font-size: 14px; font-weight: 700; margin-bottom: 12px;">'
                                    f'⚠️ <b>تنبيه ارتباط متبادل:</b> تحتوي هذه العملية على موديولات مرتبطة ببعضها وسيتم حذفها معاً كحزمة متكاملة:'
                                    f'<ul style="margin: 6px 0 0 0; padding-right: 20px; list-style: circle;">'
                                    f'{linked_items}'
                                    f'</ul>'
                                    f'</div>'
                                )

                            confirm_dialog_html = (
                                f'<div dir="rtl" style="direction: rtl !important; text-align: right !important; background: linear-gradient(135deg, #450a0a 0%, #7f1d1d 50%, #3f0a0a 100%); border: 3.5px solid #ef4444; border-radius: 14px; padding: 22px 26px; margin: 10px 0 14px 0; box-shadow: 0 10px 35px rgba(239, 68, 68, 0.45);">'
                                f'<div style="color: #ffffff; font-weight: 900; font-size: 23px; margin-bottom: 12px; display: flex; align-items: center; justify-content: flex-start; gap: 12px; border-bottom: 2px solid rgba(239, 68, 68, 0.6); padding-bottom: 10px; direction: rtl; text-align: right;">'
                                f'<span style="font-size: 30px;">⚠️</span>'
                                f'<span>تأكيد حذف الموديولات المحددة ({len(del_names)} موديول) — مشروع: «{pname}»</span>'
                                f'</div>'
                                f'<div style="color: #fee2e2; font-size: 16px; font-weight: 700; margin-bottom: 10px; direction: rtl; text-align: right;">'
                                f'سيتم حذف الموديولات التالية من المشروع ونقلها إلى سلة المحذوفات:'
                                f'</div>'
                                f'<ul style="margin: 0 0 12px 0; padding-right: 24px; list-style: disc; direction: rtl; text-align: right;">'
                                f'{del_names_html}'
                                f'</ul>'
                                f'{linked_banner_html}'
                                f'<div style="background: rgba(0, 0, 0, 0.35); border: 1.5px solid rgba(254, 202, 202, 0.25); border-radius: 8px; padding: 10px 16px; color: #86efac; font-size: 14px; font-weight: 700; margin-bottom: 14px; direction: rtl; text-align: right;">'
                                f'✅ <b>الحفظ الآمن:</b> سيتم حفظ نسخة كاملة (Snapshot) من جميع بيانات ومدخلات هذه الموديولات، ويمكنك استعادتها لاحقاً في أي وقت عبر زر ♻️ استعادة.'
                                f'</div>'
                                f'</div>'
                            )
                            st.markdown(confirm_dialog_html, unsafe_allow_html=True)

                            _mod_del_cfg = {
                                "project_name": pname,
                                "indices": [int(i) for i in indices_to_del],
                            }
                            _mod_del_json = json.dumps(_mod_del_cfg, ensure_ascii=False).replace("</", "<\\/")
                            render_html_iframe(
                                f"""
                                <!DOCTYPE html>
                                <html dir="rtl" lang="ar">
                                <head>
                                <meta charset="utf-8" />
                                <style>
                                    * {{ box-sizing: border-box; margin: 0; padding: 0; }}
                                    html, body {{
                                        background: transparent;
                                        font-family: 'Segoe UI', 'Cairo', 'Tajawal', Tahoma, sans-serif;
                                        overflow: hidden;
                                        padding: 4px 2px 10px 2px;
                                    }}
                                    .confirm-bar {{
                                        display: flex;
                                        align-items: flex-end;
                                        gap: 12px;
                                        width: 100%;
                                        direction: rtl;
                                    }}
                                    .input-col {{
                                        flex: 3.6;
                                        display: flex;
                                        flex-direction: column;
                                        gap: 6px;
                                        min-width: 0;
                                    }}
                                    .input-lbl {{
                                        font-size: 14px;
                                        font-weight: 800;
                                        color: #fde68a;
                                        display: flex;
                                        align-items: center;
                                        justify-content: space-between;
                                        gap: 8px;
                                        white-space: nowrap;
                                    }}
                                    .status-chip {{
                                        font-size: 12.5px;
                                        font-weight: 800;
                                        color: #94a3b8;
                                        transition: color 0.15s ease;
                                    }}
                                    .status-chip.ready {{
                                        color: #4ade80;
                                    }}
                                    .sure-input {{
                                        width: 100%;
                                        height: 44px;
                                        padding: 0 14px;
                                        border-radius: 10px;
                                        border: 2px solid #64748b;
                                        background: #0f172a;
                                        color: #ffffff;
                                        font-size: 15.5px;
                                        font-weight: 800;
                                        text-align: center;
                                        outline: none;
                                        transition: border-color 0.18s ease, box-shadow 0.18s ease;
                                    }}
                                    .sure-input::placeholder {{
                                        color: #64748b;
                                        font-weight: 600;
                                    }}
                                    .sure-input:focus {{
                                        border-color: #94a3b8;
                                        box-shadow: 0 0 0 3px rgba(148, 163, 184, 0.22);
                                    }}
                                    .sure-input.matched {{
                                        border-color: #22c55e;
                                        box-shadow: 0 0 14px rgba(34, 197, 94, 0.40);
                                    }}
                                    .btn-col-del {{
                                        flex: 2.3;
                                        min-width: 185px;
                                    }}
                                    .btn-col-cancel {{
                                        flex: 1.25;
                                        min-width: 105px;
                                    }}
                                    .btn-action {{
                                        width: 100%;
                                        height: 44px;
                                        border-radius: 10px;
                                        font-size: 15px;
                                        font-weight: 900;
                                        font-family: inherit;
                                        transition: all 0.18s ease;
                                        display: inline-flex;
                                        align-items: center;
                                        justify-content: center;
                                        gap: 6px;
                                        white-space: nowrap;
                                    }}
                                    .btn-del {{
                                        border: 1.5px solid rgba(148, 163, 184, 0.30);
                                        background: rgba(51, 65, 85, 0.55);
                                        color: rgba(226, 232, 240, 0.45);
                                        cursor: not-allowed;
                                        opacity: 0.72;
                                    }}
                                    @keyframes redGlowPulse {{
                                        0%, 100% {{
                                            box-shadow: 0 0 18px rgba(239, 68, 68, 0.85), 0 4px 14px rgba(220, 38, 38, 0.60);
                                        }}
                                        50% {{
                                            box-shadow: 0 0 28px rgba(248, 113, 113, 1.0), 0 4px 20px rgba(239, 68, 68, 0.80);
                                        }}
                                    }}
                                    .btn-del.ready {{
                                        border: 2px solid #fca5a5;
                                        background: linear-gradient(135deg, #ef4444 0%, #dc2626 55%, #b91c1c 100%);
                                        color: #ffffff;
                                        cursor: pointer;
                                        opacity: 1;
                                        text-shadow: 0 1px 3px rgba(0, 0, 0, 0.45);
                                        animation: redGlowPulse 1.6s ease-in-out infinite;
                                    }}
                                    .btn-del.ready:hover {{
                                        background: linear-gradient(135deg, #f87171 0%, #ef4444 50%, #dc2626 100%);
                                        transform: translateY(-1px);
                                    }}
                                    .btn-cancel {{
                                        border: 1.5px solid #475569;
                                        background: #1e293b;
                                        color: #f1f5f9;
                                        cursor: pointer;
                                    }}
                                    .btn-cancel:hover {{
                                        background: #334155;
                                        border-color: #94a3b8;
                                    }}
                                </style>
                                </head>
                                <body>
                                <div class="confirm-bar">
                                    <div class="input-col">
                                        <div class="input-lbl">
                                            <span>🔐 اكتب العبارة "I am sure" لتأكيد الحذف (حروف صغيرة أو كبيرة):</span>
                                            <span id="status-chip" class="status-chip">بانتظار كتابة i am sure</span>
                                        </div>
                                        <input
                                            id="sure-input"
                                            class="sure-input"
                                            type="text"
                                            dir="ltr"
                                            placeholder="i am sure"
                                            autocomplete="off"
                                            spellcheck="false"
                                        />
                                    </div>
                                    <div class="btn-col-del">
                                        <button id="btn-del" class="btn-action btn-del" type="button" disabled>
                                            🗑️ تأكيد الحذف النهائي
                                        </button>
                                    </div>
                                    <div class="btn-col-cancel">
                                        <button id="btn-cancel" class="btn-action btn-cancel" type="button">
                                            ❌ تراجع
                                        </button>
                                    </div>
                                </div>
                                <script>
                                (function() {{
                                    const cfg = {_mod_del_json};
                                    const sureInput = document.getElementById('sure-input');
                                    const btnDel = document.getElementById('btn-del');
                                    const btnCancel = document.getElementById('btn-cancel');
                                    const statusChip = document.getElementById('status-chip');
                                    let submitted = false;

                                    function normalizePhrase(val) {{
                                        return (val || '').trim().replace(/\\s+/g, ' ').toLowerCase();
                                    }}

                                    function isMatched() {{
                                        return normalizePhrase(sureInput.value) === 'i am sure';
                                    }}

                                    function syncVisualState() {{
                                        if (submitted) return;
                                        const ok = isMatched();
                                        btnDel.disabled = !ok;
                                        btnDel.classList.toggle('ready', ok);
                                        sureInput.classList.toggle('matched', ok);
                                        statusChip.classList.toggle('ready', ok);
                                        statusChip.textContent = ok ? '✅ الحذف متاح الآن — اضغط الزر الأحمر' : 'بانتظار كتابة i am sure';
                                    }}

                                    function sendPayloadToParent(payloadObj) {{
                                        const jsonStr = JSON.stringify(payloadObj);
                                        try {{
                                            if (window.parent && window.parent.document) {{
                                                const pDoc = window.parent.document;
                                                const input = pDoc.querySelector('input[aria-label="app_proj_del_sync_payload"]');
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
                                                }}
                                            }}
                                        }} catch (err) {{}}
                                    }}

                                    sureInput.addEventListener('input', syncVisualState);
                                    sureInput.addEventListener('keyup', syncVisualState);
                                    sureInput.addEventListener('paste', function() {{ setTimeout(syncVisualState, 10); }});
                                    sureInput.addEventListener('keydown', function(ev) {{
                                        if (ev.key === 'Enter' && isMatched()) {{
                                            ev.preventDefault();
                                            btnDel.click();
                                        }}
                                    }});

                                    btnDel.addEventListener('click', function() {{
                                        if (submitted || !isMatched()) return;
                                        submitted = true;
                                        btnDel.disabled = true;
                                        btnCancel.disabled = true;
                                        btnDel.textContent = '⏳ جارٍ الحذف...';
                                        sendPayloadToParent({{
                                            action: 'confirm_delete_modules_batch',
                                            project_name: cfg.project_name,
                                            indices: cfg.indices,
                                            phrase: sureInput.value,
                                            ts: Date.now()
                                        }});
                                    }});

                                    btnCancel.addEventListener('click', function() {{
                                        if (submitted) return;
                                        submitted = true;
                                        btnDel.disabled = true;
                                        btnCancel.disabled = true;
                                        sendPayloadToParent({{
                                            action: 'cancel_delete_modules_batch',
                                            project_name: cfg.project_name,
                                            ts: Date.now()
                                        }});
                                    }});

                                    syncVisualState();
                                    setTimeout(function() {{ try {{ sureInput.focus(); }} catch(e) {{}} }}, 60);
                                }})();
                                </script>
                                </body>
                                </html>
                                """,
                                height=112,
                            )

                    # Close Delete Drawer button
                    c_close_del, _ = st.columns([1.8, 8.2])
                    with c_close_del:
                        if st.button("❌ إغلاق", key=f"btn_close_del_mod_{pname}", use_container_width=True):
                            st.session_state[f"_show_delete_mod_{pname}"] = False
                            st.session_state.pop(f"_pending_batch_del_{pname}", None)
                            st.session_state.pop(f"_batch_warning_{pname}", None)
                            st.session_state.pop("_last_del_confirm_whistle_token", None)
                            st.rerun()

                st.markdown("<hr style='margin:6px 0; border-color: rgba(148, 163, 184, 0.2);'>", unsafe_allow_html=True)

            # ── Restore Module Drawer ────────────────────────────────────────────
            if st.session_state.get(f"_show_restore_mod_{pname}", False):
                with st.container(border=True):
                    trash_restore = get_deleted_modules_trash(pname)

                    st.markdown(
                        f'<div style="background: linear-gradient(135deg, #052e16 0%, #14532d 100%); border: 1.5px solid #4ade80; border-radius: 8px; padding: 8px 14px; margin-bottom: 10px;">'
                        f'<div style="font-weight: 800; font-size: 16px; color: #ffffff; display: flex; align-items: center; gap: 8px;">'
                        f'<span>♻️</span> استعادة موديول محذوف — مشروع: <b style="color: #86efac;">«{pname}»</b>'
                        f'</div>'
                        f'<div style="font-size: 13px; color: #bbf7d0; margin-top: 2px;">'
                        f'سيتم استعادة الموديول وجميع بياناته وإعداداته كما كانت قبل الحذف.'
                        f'</div>'
                        f'</div>',
                        unsafe_allow_html=True,
                    )

                    if not trash_restore:
                        st.info("✅ لا توجد موديولات محذوفة يمكن استعادتها في هذا المشروع.")
                    else:
                        st.markdown(
                            "<div style='font-size: 14px; color: #cbd5e1; margin-bottom: 8px; font-weight: 600;'>الموديولات المحذوفة المتاحة للاستعادة:</div>",
                            unsafe_allow_html=True,
                        )
                        for mod_idx_str, trash_entry in trash_restore.items():
                            mod_idx_int = int(mod_idx_str)
                            t_name = trash_entry.get("module_name", f"Module {mod_idx_str}")
                            t_date = trash_entry.get("deleted_at", "—")
                            t_snap_count = len(trash_entry.get("snapshot", {}))

                            rc1, rc2 = st.columns([5, 1.6])
                            with rc1:
                                st.markdown(
                                    f'<div style="background: rgba(74, 222, 128, 0.08); border: 1px solid rgba(74, 222, 128, 0.3); border-radius: 6px; padding: 8px 12px; margin-bottom: 4px;">'
                                    f'<div style="color: #4ade80; font-weight: 700; font-size: 14px;">{t_name}</div>'
                                    f'<div style="color: #94a3b8; font-size: 12px; margin-top: 2px;">'
                                    f'🕒 حُذف في: {t_date} &nbsp;|&nbsp; 💾 {t_snap_count} قيمة محفوظة في الـ snapshot'
                                    f'</div>'
                                    f'</div>',
                                    unsafe_allow_html=True,
                                )
                            with rc2:
                                st.markdown("<div style='margin-top: 4px;'></div>", unsafe_allow_html=True)
                                if st.button(
                                    "♻️ استعادة",
                                    key=f"btn_do_restore_{pname}_{mod_idx_str}",
                                    use_container_width=True,
                                    type="primary",
                                ):
                                    ok, msg = restore_module(pname, mod_idx_int)
                                    st.session_state[f"_show_restore_mod_{pname}"] = False
                                    if ok:
                                        st.success(f"✅ {msg}")
                                    else:
                                        st.error(f"❌ {msg}")
                                    st.rerun()

                    # Close Restore Drawer button
                    c_close_res, _ = st.columns([1.8, 8.2])
                    with c_close_res:
                        if st.button("❌ إغلاق", key=f"btn_close_restore_mod_{pname}", use_container_width=True):
                            st.session_state[f"_show_restore_mod_{pname}"] = False
                            st.rerun()

                st.markdown("<hr style='margin:6px 0; border-color: rgba(148, 163, 184, 0.2);'>", unsafe_allow_html=True)

    with col_central_tools:
        with st.container(border=True, key="pm_central_tools_card"):
            st.markdown(
                '<div id="pm-central-tools-panel">🛠️ الأدوات المركزية للمكتب الفني</div>',
                unsafe_allow_html=True,
            )
            if st.button(
                "🗄️ قاعدة بيانات البنود وفئات الأسعار",
                key="pm_open_master_db_btn",
                use_container_width=True,
                help="فتح شاشة قاعدة بيانات البنود وفئات الأسعار (Items & Unit Rate Database)",
            ):
                st.session_state["active_central_tool"] = "master_db"
                st.rerun()
            if st.button(
                "📊 المقايسة المجمعة السريعة وتصدير Excel\nبدون حفظ مشروع (لحفظ مشروع استخدم موديول 16)",
                key="pm_open_multi_boq_btn",
                use_container_width=True,
                help="فتح أداة المقايسة المجمعة السريعة لعدة مشروعات وتصدير Excel (بدون إنشاء أو حفظ مشروع)",
            ):
                st.session_state["active_central_tool"] = "multi_project_boq"
                st.rerun()
            if st.button(
                "⚡ تصميم سريع (أعمدة وقواعد)",
                key="pm_open_quick_rc_btn",
                use_container_width=True,
                help="فتح شاشة التصميم المبدئي السريع للأعمدة والقواعد طبقاً للكود المصري (Quick Preliminary RC Design — ECP 203)",
            ):
                st.session_state["active_central_tool"] = "quick_rc_design"
                st.rerun()


    # ── SECTION 2: SAVED PROJECTS DIRECTORY (سائر المشروعات المحفوظة) ───────
    other_pnames = [p for p in all_pnames if p != active_name]

    st.markdown(
        "<div style='margin:28px 0 10px 0; font-weight: 800; font-size: 18px; color: #e2e8f0; display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 8px;'>"
        "<span>📋 سائر المشروعات المحفوظة (Saved Projects Directory):</span>"
        f"<span style='font-size: 13px; font-weight: 800; color: #38bdf8; background: rgba(56, 189, 248, 0.12); padding: 3px 12px; border-radius: 8px; border: 1px solid rgba(56, 189, 248, 0.3);'>📁 {len(other_pnames)} مشاريع محفوظة</span>"
        "</div>",
        unsafe_allow_html=True,
    )

    if not other_pnames:
        st.info("ℹ️ لا توجد مشاريع أخرى محفوظة حالياً. يمكنك إنشاء مشروع جديد من زر «➕ مشروع جديد» أعلاه.")
    else:
        for p_idx, s_pname in enumerate(other_pnames, 2):
            s_summary = get_project_summary(s_pname)
            is_odd = (p_idx % 2 == 1)
            stripe_class = "project-box-dark" if is_odd else "project-box-light"
            marker_class = f"project-box-saved {stripe_class}"
            s_updated = s_summary.get("updated_at", "-")
            s_last_used = s_summary.get("last_used_at", s_updated)
            s_enabled_mods = get_project_enabled_modules(s_pname)

            copy_count = s_pname.count("(نسخة)")
            if copy_count >= 2:
                copy_badge_html = f'<span style="background: rgba(245, 158, 11, 0.22); color: #fbbf24; border: 1.5px solid #f59e0b; padding: 2px 9px; border-radius: 6px; font-size: 12px; font-weight: 800;">📋 نسخة مكررة ({copy_count})</span>'
            elif copy_count == 1:
                copy_badge_html = '<span style="background: rgba(245, 158, 11, 0.18); color: #fde047; border: 1.5px solid rgba(245, 158, 11, 0.5); padding: 2px 9px; border-radius: 6px; font-size: 12px; font-weight: 800;">📋 نسخة</span>'
            else:
                copy_badge_html = ""

            pal = ACCENT_PALETTE[(p_idx - 2) % len(ACCENT_PALETTE)]
            panel_accent = pal["accent"]

            if is_odd:
                num_badge_bg = "rgba(15, 23, 42, 0.85)"
                num_badge_color = pal["tag"]
                num_badge_border = pal["accent"]
                num_badge_text = f"#{p_idx:02d}"
                title_color = "#f8fafc"
                title_shadow = "0 2px 4px rgba(0,0,0,0.6)"
                badge_html = f'<span style="background: rgba(148, 163, 184, 0.15); color: #cbd5e1; border: 1px solid rgba(148, 163, 184, 0.3); padding: 2px 10px; border-radius: 12px; font-size: 12px; font-weight: 700;">📁 محفوظ #{p_idx}</span>'
            else:
                num_badge_bg = "rgba(15, 23, 42, 0.90)"
                num_badge_color = pal["tag"]
                num_badge_border = pal["accent"]
                num_badge_text = f"#{p_idx:02d}"
                title_color = "#f8fafc"
                title_shadow = "0 2px 4px rgba(15, 23, 42, 0.95), 0 0 3px rgba(0, 0, 0, 0.90)"
                badge_html = f'<span style="background: rgba(15, 23, 42, 0.85); color: #f1f5f9; border: 1.5px solid #475569; padding: 2px 10px; border-radius: 12px; font-size: 12px; font-weight: 700;">📁 محفوظ #{p_idx}</span>'

            mod_map = {m["idx"]: m for m in ALL_MODULES}
            valid_s_enabled = [i for i in s_enabled_mods if i in mod_map]
            if len(valid_s_enabled) < len(ALL_MODULES):
                short_names = ", ".join([mod_map[i]["short"] for i in valid_s_enabled])
                custom_badge_html = f'<span style="background: rgba(251, 191, 36, 0.2); color: #fbbf24; border: 1.5px solid #f59e0b; padding: 2px 8px; border-radius: 12px; font-size: 12px; font-weight: 800;">🎛️ ({len(valid_s_enabled)}): {short_names}</span>'
            else:
                custom_badge_html = f'<span style="background: rgba(56, 189, 248, 0.15); color: #7dd3fc; border: 1px solid rgba(56, 189, 248, 0.35); padding: 2px 8px; border-radius: 12px; font-size: 11.5px; font-weight: 700;">🧩 كافة الموديولات ({len(ALL_MODULES)})</span>'

            s_last_used_clean = s_last_used[:16] if s_last_used and len(s_last_used) >= 16 else (s_last_used or "-")
            s_updated_clean = s_updated[:16] if s_updated and len(s_updated) >= 16 else (s_updated or "-")

            last_used_pill_html = f'''<div style="color: #94a3b8; display: inline-flex; align-items: center; gap: 5px; font-size: 12.5px; text-shadow: 0 1px 2px rgba(0,0,0,0.85);">
                <span style="font-weight: 700;">🕒 آخر تشغيل:</span>
                <span style="font-weight: 800; font-family: monospace;">{s_last_used_clean}</span>
            </div>'''

            if s_last_used_clean != s_updated_clean and s_updated_clean != "-":
                updated_pill_html = f'''<div style="color: #94a3b8; display: inline-flex; align-items: center; gap: 5px; font-size: 12.5px; text-shadow: 0 1px 2px rgba(0,0,0,0.85);">
                    <span style="font-weight: 700;">✏️ آخر تعديل:</span>
                    <span style="font-weight: 800; font-family: monospace;">{s_updated_clean}</span>
                </div>'''
            else:
                updated_pill_html = ""

            with st.container(border=True):
                col_row_info, col_row_btn = st.columns([7.2, 2.8])
                with col_row_info:
                    row_html = f"""<div class="{marker_class}">
                        <div style="
                            background: transparent;
                            border-radius: 8px;
                            border-right: 6px solid {panel_accent};
                            padding: 2px 10px 4px 10px;
                        ">
                            <!-- Top Row: Number Badge (Right), Centered Project Title, Status Badges (Left) -->
                            <div style="display: grid; grid-template-columns: 1fr auto 1fr; align-items: center; gap: 8px; margin-bottom: 4px;">
                                <div style="display: flex; align-items: center; justify-content: flex-start; gap: 6px;">
                                    <span style="background: {num_badge_bg}; color: {num_badge_color}; font-weight: 900; font-size: 12.5px; padding: 2px 8px; border-radius: 5px; border: 1.5px solid {num_badge_border}; white-space: nowrap;">{num_badge_text}</span>
                                </div>
                                <div style="display: flex; align-items: center; justify-content: center; gap: 8px; text-align: center;">
                                    <span style="font-size: 17px; font-weight: 800; color: {title_color}; letter-spacing: 0.3px; text-shadow: {title_shadow}; line-height: 1.3;">📁 {s_pname}</span>
                                    {copy_badge_html}
                                </div>
                                <div style="display: flex; align-items: center; justify-content: flex-end; gap: 6px; flex-wrap: wrap;">
                                    {badge_html}
                                    {custom_badge_html}
                                </div>
                            </div>
                            <!-- Bottom Sub-Row: Timestamps & Activity Chips -->
                            <div style="display: flex; align-items: center; gap: 12px; flex-wrap: wrap; font-size: 12px;">
                                {last_used_pill_html}
                                {updated_pill_html}
                            </div>
                        </div>
                    </div>"""
                    render_custom_html(row_html)
                with col_row_btn:
                    st.markdown("<div style='margin-top: 5px;'></div>", unsafe_allow_html=True)
                    b_sub1, b_sub2, b_sub3 = st.columns([1.15, 1.15, 0.55])
                    with b_sub1:
                        s_proj_info = projects.get(s_pname, {})
                        s_data = s_proj_info.get("data", {}) if isinstance(s_proj_info, dict) else {}
                        s_saved_mod = int(s_summary.get("module_idx", s_data.get("selected_module_idx", 0)))
                        s_target_mod = s_saved_mod if (s_enabled_mods and s_saved_mod in s_enabled_mods) else (s_enabled_mods[0] if s_enabled_mods else 0)
                        st.button(
                            "🚀 تشغيل",
                            key=f"btn_run_saved_{s_pname}",
                            type="primary",
                            use_container_width=True,
                            help=f"تشغيل مشروع «{s_pname}» والانتقال مباشرة لواجهة تصميمه",
                            on_click=_on_launch_project,
                            args=(s_pname, s_target_mod),
                        )
                    with b_sub2:
                        if st.button(
                            "📌 كنشط",
                            key=f"btn_set_active_{s_pname}",
                            use_container_width=True,
                            help=f"تعيين مشروع «{s_pname}» كمشروع نشط ليظهر بالأعلى وتتاح كافة أزراره",
                        ):
                            set_active_project(s_pname)
                            s_proj_info = get_all_projects().get(s_pname, {})
                            s_data = s_proj_info.get("data", {}) if isinstance(s_proj_info, dict) else {}
                            s_saved_mod = int(s_summary.get("module_idx", s_data.get("selected_module_idx", 0)))
                            s_target_mod = s_saved_mod if (s_enabled_mods and s_saved_mod in s_enabled_mods) else (s_enabled_mods[0] if s_enabled_mods else 0)
                            cfg_set("selected_module_idx", s_target_mod)
                            st.session_state["selected_module_idx"] = s_target_mod
                            st.session_state["_force_module_idx"] = s_target_mod
                            st.rerun()
                    with b_sub3:
                        if st.button(
                            "🗑️",
                            key=f"btn_del_saved_proj_{s_pname}",
                            use_container_width=True,
                            help=f"حذف مشروع «{s_pname}» نهائياً" if len(projects) > 1 else "لا يمكن حذف المشروع الوحيد المتبقي",
                            disabled=(len(projects) <= 1),
                        ):
                            import time as _t_proj_del
                            st.session_state["_app_center_del_proj_modal"] = {
                                "name": s_pname,
                                "token": f"app_proj_del_{int(_t_proj_del.time() * 1000)}",
                            }

    # ── عرض نافذة تأكيد حذف المشروع في منتصف الشاشة بنفس تصميم بانيل حذف البند في Module 15 ──
    _del_modal_cfg = st.session_state.pop("_app_center_del_proj_modal", None)
    if isinstance(_del_modal_cfg, dict) and _del_modal_cfg.get("name"):
        _modal_pname = str(_del_modal_cfg["name"])
        _modal_tok = str(_del_modal_cfg.get("token") or "app_proj_del")
        _modal_safe = {
            "title": "⚠️ تأكيد حذف المشروع نهائياً",
            "message": f"هل أنت متأكد من حذف المشروع: [{_modal_pname}] بالكامل بجميع بياناته وموديولاته نهائياً؟",
            "confirm_label": "✅ تأكيد الحذف",
            "cancel_label": "❌ إلغاء",
            "loading_label": "⏳ جارٍ الحذف...",
            "project_name": _modal_pname,
        }
        _modal_json = json.dumps(_modal_safe, ensure_ascii=False).replace("</", "<\\/")
        render_html_iframe(
            f"""
            <script>
            // app-proj-del-modal-{_modal_tok}
            (function() {{
                const cfg = {_modal_json};

                function playProjDelBeep() {{
                    try {{
                        const pWin = window.parent || window;
                        const AudioCtx = pWin.AudioContext || pWin.webkitAudioContext || window.AudioContext || window.webkitAudioContext;
                        if (!AudioCtx) return;
                        const ctx = pWin.__appProjDelBeepCtx || new AudioCtx();
                        pWin.__appProjDelBeepCtx = ctx;
                        if (ctx.state === 'suspended') ctx.resume().catch(function(){{}});
                        const now = ctx.currentTime;
                        [0, 0.14].forEach(function(offset, idx) {{
                            const osc = ctx.createOscillator();
                            const gain = ctx.createGain();
                            osc.type = 'triangle';
                            osc.frequency.setValueAtTime(idx === 0 ? 920 : 680, now + offset);
                            gain.gain.setValueAtTime(0.001, now + offset);
                            gain.gain.exponentialRampToValueAtTime(0.28, now + offset + 0.015);
                            gain.gain.exponentialRampToValueAtTime(0.001, now + offset + 0.12);
                            osc.connect(gain);
                            gain.connect(ctx.destination);
                            osc.start(now + offset);
                            osc.stop(now + offset + 0.13);
                        }});
                    }} catch (e) {{}}
                }}

                function sendProjDelToParent(payloadObj) {{
                    const jsonStr = JSON.stringify(payloadObj);
                    try {{
                        if (window.parent && window.parent.document) {{
                            const pDoc = window.parent.document;
                            let input = pDoc.querySelector('input[aria-label="app_proj_del_sync_payload"]');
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
                            }}
                        }}
                    }} catch (err) {{}}
                }}

                function showProjDeleteModal() {{
                    const targetDoc = (window.parent && window.parent.document) ? window.parent.document : document;
                    const MODAL_ID = 'app-proj-del-confirm-modal';
                    const existing = targetDoc.getElementById(MODAL_ID);
                    if (existing) existing.remove();

                    const backdrop = targetDoc.createElement('div');
                    backdrop.id = MODAL_ID;
                    backdrop.setAttribute('dir', 'rtl');
                    backdrop.style.cssText = 'position:fixed;inset:0;background:rgba(2,6,23,0.72);backdrop-filter:blur(4px);z-index:9999999;display:flex;align-items:center;justify-content:center;padding:16px;font-family:Segoe UI,Cairo,Tahoma,sans-serif;';

                    const card = targetDoc.createElement('div');
                    card.style.cssText = 'width:100%;max-width:480px;background:linear-gradient(145deg,#0f172a 0%,#1e293b 100%);border:2px solid #ef4444;border-radius:14px;padding:22px 24px;box-shadow:0 20px 50px rgba(0,0,0,0.65),0 0 24px rgba(239,68,68,0.28);color:#f8fafc;text-align:right;';

                    const hdr = targetDoc.createElement('div');
                    hdr.style.cssText = 'display:flex;align-items:center;gap:10px;font-size:1.15rem;font-weight:900;color:#fca5a5;margin-bottom:12px;';
                    hdr.textContent = cfg.title;

                    const msg = targetDoc.createElement('div');
                    msg.style.cssText = 'font-size:1.05rem;font-weight:700;color:#f1f5f9;line-height:1.7;margin-bottom:14px;background:rgba(239,68,68,0.10);border:1px solid rgba(239,68,68,0.35);border-radius:10px;padding:12px 14px;';
                    msg.textContent = cfg.message;

                    const sureWrap = targetDoc.createElement('div');
                    sureWrap.style.cssText = 'margin-bottom:18px;';

                    const sureLbl = targetDoc.createElement('div');
                    sureLbl.style.cssText = 'font-size:0.95rem;font-weight:800;color:#fde68a;margin-bottom:8px;';
                    sureLbl.textContent = '🔐 اكتب "I am sure" لتأكيد حذف المشروع نهائياً:';

                    const sureInput = targetDoc.createElement('input');
                    sureInput.type = 'text';
                    sureInput.placeholder = 'I am sure';
                    sureInput.setAttribute('dir', 'ltr');
                    sureInput.autocomplete = 'off';
                    sureInput.style.cssText = 'width:100%;box-sizing:border-box;padding:10px 14px;border-radius:9px;border:1.5px solid #f87171;background:#020617;color:#ffffff;font-size:1.02rem;font-weight:800;text-align:center;outline:none;box-shadow:inset 0 1px 4px rgba(0,0,0,0.6);';

                    sureWrap.appendChild(sureLbl);
                    sureWrap.appendChild(sureInput);

                    const btnsRow = targetDoc.createElement('div');
                    btnsRow.style.cssText = 'display:flex;gap:12px;justify-content:flex-start;';

                    const btnConfirm = targetDoc.createElement('button');
                    btnConfirm.type = 'button';
                    btnConfirm.textContent = cfg.confirm_label;
                    btnConfirm.disabled = true;
                    const enabledConfirmCss = 'flex:1;padding:10px 16px;border-radius:9px;border:2px solid #fca5a5;background:linear-gradient(135deg,#ef4444 0%,#dc2626 55%,#b91c1c 100%);color:#ffffff;font-size:1rem;font-weight:900;cursor:pointer;box-shadow:0 0 22px rgba(239,68,68,0.85),0 4px 16px rgba(220,38,38,0.65);text-shadow:0 1px 3px rgba(0,0,0,0.45);opacity:1;transition:all 0.15s ease;';
                    const disabledConfirmCss = 'flex:1;padding:10px 16px;border-radius:9px;border:1.5px solid rgba(148,163,184,0.30);background:rgba(51,65,85,0.55);color:rgba(226,232,240,0.45);font-size:1rem;font-weight:900;cursor:not-allowed;opacity:0.72;transition:all 0.15s ease;';
                    btnConfirm.style.cssText = disabledConfirmCss;

                    function isSureMatched() {{
                        const v = (sureInput.value || '').trim().replace(/\\s+/g, ' ').toLowerCase();
                        return ['i am sure', "i'm sure", 'im sure', 'نعم'].indexOf(v) !== -1;
                    }}

                    function updateConfirmState() {{
                        const ok = isSureMatched();
                        btnConfirm.disabled = !ok;
                        btnConfirm.style.cssText = ok ? enabledConfirmCss : disabledConfirmCss;
                        sureInput.style.borderColor = ok ? '#34d399' : '#f87171';
                    }}

                    sureInput.addEventListener('input', updateConfirmState);
                    sureInput.addEventListener('keydown', function(ev) {{
                        if (ev.key === 'Enter' && isSureMatched()) {{
                            ev.preventDefault();
                            btnConfirm.click();
                        }}
                    }});

                    const btnCancel = targetDoc.createElement('button');
                    btnCancel.type = 'button';
                    btnCancel.textContent = cfg.cancel_label;
                    btnCancel.style.cssText = 'flex:1;padding:10px 16px;border-radius:9px;border:1.5px solid #475569;background:#1e293b;color:#e2e8f0;font-size:1rem;font-weight:800;cursor:pointer;';

                    function onKeyDown(ev) {{
                        if (ev.key === 'Escape') closeModal();
                    }}
                    function closeModal() {{
                        try {{ targetDoc.removeEventListener('keydown', onKeyDown); }} catch(e) {{}}
                        try {{ backdrop.remove(); }} catch(e) {{}}
                    }}

                    targetDoc.addEventListener('keydown', onKeyDown);
                    btnCancel.addEventListener('click', closeModal);
                    backdrop.addEventListener('click', function(ev) {{
                        if (ev.target === backdrop) closeModal();
                    }});
                    btnConfirm.addEventListener('click', function() {{
                        if (!isSureMatched()) return;
                        btnConfirm.disabled = true;
                        btnConfirm.textContent = cfg.loading_label;
                        closeModal();
                        sendProjDelToParent({{
                            action: 'confirm_delete_project',
                            project_name: cfg.project_name,
                            ts: Date.now()
                        }});
                    }});

                    btnsRow.appendChild(btnConfirm);
                    btnsRow.appendChild(btnCancel);
                    card.appendChild(hdr);
                    card.appendChild(msg);
                    card.appendChild(sureWrap);
                    card.appendChild(btnsRow);
                    backdrop.appendChild(card);
                    targetDoc.body.appendChild(backdrop);
                    setTimeout(function() {{ try {{ sureInput.focus(); }} catch(e) {{}} }}, 60);
                }}

                playProjDelBeep();
                showProjDeleteModal();
            }})();
            </script>
            """,
            height=1,
            width=1,
        )


# ── MAIN EXECUTION & SIDEBAR CONDITIONAL ROUTING ──────────────────────────────
# 1. Fresh application startup: Default to the Projects Manager screen
if "_app_session_started" not in st.session_state:
    st.session_state["_app_session_started"] = True
    try:
        from modules.settings import purge_legacy_additional_items_from_projects as _purge_legacy_add_v40
        _purge_legacy_add_v40()
    except Exception:
        pass
    if not st.session_state.get("_thumbnails_synced", False):
        try:
            from utils.preview_thumbnails import sync_all_project_thumbnails as _sync_thumbs_v47
            _sync_thumbs_v47()
        except Exception:
            pass
        st.session_state["_thumbnails_synced"] = True
    if "m12_op_move" in st.query_params:
        st.session_state["nav_view"] = "module"
        st.session_state["in_module"] = True
        cfg_set("selected_module_idx", 13)
    else:
        st.session_state["nav_view"] = "profile_manager"
        st.session_state["in_module"] = False

# 2. Strict Navigation Guard: Once inside a module, modifying ANY input NEVER exits to Projects screen!
_prev_rendered_nav = st.session_state.get("_last_rendered_nav_view", None)
if st.session_state.get("in_module", False) or st.session_state.get("nav_view") == "module" or "m12_op_move" in st.query_params:
    current_nav = "module"
    st.session_state["nav_view"] = "module"
    st.session_state["in_module"] = True
    if _prev_rendered_nav != "module":
        st.session_state["_collapse_sidebar_on_project_open"] = True
        st.session_state["_scroll_top_on_project_open"] = True
    if "m12_op_move" in st.query_params:
        cfg_set("selected_module_idx", 13)
else:
    current_nav = "profile_manager"
    st.session_state["nav_view"] = "profile_manager"
    st.session_state["in_module"] = False
    st.session_state.pop("_m8_sync_toast_shown", None)
st.session_state["_last_rendered_nav_view"] = current_nav

# ── EXCLUSIVE FULL-SCREEN CENTRAL TOOLS ROUTING (Hides Dashboard, Sidebar, Floating Bar & Project Manager) ──
from modules.central_tools import VALID_CENTRAL_TOOLS, get_active_central_tool, render_central_tool_screen
_active_central_tool = get_active_central_tool()
if _active_central_tool in VALID_CENTRAL_TOOLS:
    st.session_state["nav_view"] = "profile_manager"
    st.session_state["in_module"] = False
    st.session_state["_last_rendered_nav_view"] = f"central_{_active_central_tool}"
    render_central_tool_screen(_active_central_tool)
    st.stop()

# Ensure Master DB floating scroll arrows never linger on Project Manager or inside Module 1 / Module 15
st.markdown(
    """
    <style>
    #boq-margin-scroll-arrows,
    #boq-margin-up-btn,
    #boq-margin-down-btn {
        display: none !important;
        visibility: hidden !important;
        pointer-events: none !important;
    }
    </style>
    """,
    unsafe_allow_html=True,
)

# Inject Floating Right-Side Toolbar at a single stable DOM position (never unmounts across view transitions)
inject_floating_calculator(
    is_project_open=(current_nav == "module"),
    active_project_name=get_active_project_name(),
)

# ── One-Time Startup Check for Remote GitHub Updates ──
run_startup_github_update_check(app_dir)

if current_nav != "profile_manager" and st.session_state.get("git_pull_success_msg"):
    st.success(st.session_state["git_pull_success_msg"])
    trigger_rocket_celebration()
    del st.session_state["git_pull_success_msg"]

if current_nav == "profile_manager":

    # Auto-collapse Sidebar once when returning from an open project to Projects Manager
    if _prev_rendered_nav == "module" or bool(st.session_state.pop("_collapse_sidebar_on_mgr_open", False)):
        import time as _t_mgr_sb
        _mgr_sb_nonce = int(_t_mgr_sb.time() * 1000000)
        render_html_iframe(
            f"""<!DOCTYPE html><html><head><meta charset="utf-8"></head><body>
            <!-- mgr-collapse-token:{_mgr_sb_nonce} -->
            <script>
            (function() {{
              var pWin = (window.parent && window.parent.document) ? window.parent : window;
              var pDoc = pWin.document;
              var token = "{_mgr_sb_nonce}";
              if (pWin.__ecp_last_mgr_collapse_token === token) return;
              pWin.__ecp_last_mgr_collapse_token = token;
              try {{
                if (typeof pWin.scrollTo === 'function') pWin.scrollTo({{ top: 0, left: 0, behavior: 'instant' }});
                if (pDoc.documentElement) pDoc.documentElement.scrollTop = 0;
                if (pDoc.body) pDoc.body.scrollTop = 0;
              }} catch(e) {{}}
              var attempts = 0;
              function tryCollapseMgrSb() {{
                attempts++;
                try {{
                  var sb = pDoc.querySelector('[data-testid="stSidebar"]');
                  if (sb && sb.getAttribute('aria-expanded') === 'false') return;
                  if (sb && (sb.getAttribute('aria-expanded') === 'true' || sb.offsetWidth > 20)) {{
                    var btn =
                      pDoc.querySelector('[data-testid="stSidebarCollapseButton"] button') ||
                      pDoc.querySelector('[data-testid="stSidebarHeader"] button[data-testid="stBaseButton-headerNoPadding"]') ||
                      pDoc.querySelector('[data-testid="stSidebarHeader"] button[data-testid="baseButton-headerNoPadding"]') ||
                      pDoc.querySelector('[data-testid="stSidebar"] [data-testid="stSidebarHeader"] button') ||
                      pDoc.querySelector('[data-testid="stSidebar"] button[aria-label*="Close" i]') ||
                      pDoc.querySelector('[data-testid="stSidebar"] button[aria-label*="Collapse" i]');
                    if (btn) {{ btn.click(); return; }}
                  }}
                }} catch(e) {{}}
                if (attempts < 10) setTimeout(tryCollapseMgrSb, 80);
              }}
              setTimeout(tryCollapseMgrSb, 30);
            }})();
            </script></body></html>""",
            height=1,
            width=1,
        )

    st.markdown(
        """
        <style>
        #boq-margin-scroll-arrows,
        #boq-margin-up-btn,
        #boq-margin-down-btn {
            display: none !important;
        }
        section.main > div.block-container {
            max-width: 98% !important;
            padding-top: 1rem !important;
            padding-bottom: 2rem !important;
            padding-left: 2rem !important;
            padding-right: 2rem !important;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )

    # ── SIDEBAR in Projects Manager Mode (Quick Launch & Active Project Modules) ──
    with st.sidebar:
        active_proj_mgr_sb = get_active_project_name()
        all_projs_mgr_dict = get_all_projects()
        all_projs_mgr_list = list(all_projs_mgr_dict.keys())
        if active_proj_mgr_sb not in all_projs_mgr_list and all_projs_mgr_list:
            active_proj_mgr_sb = all_projs_mgr_list[0]

        mgr_enabled_idxs = get_project_enabled_modules(active_proj_mgr_sb) if active_proj_mgr_sb else [0]
        mgr_mod_map = {m["idx"]: m for m in ALL_MODULES}
        mgr_mod_options = [mgr_mod_map[i]["name"] for i in mgr_enabled_idxs if i in mgr_mod_map]
        if not mgr_mod_options:
            mgr_mod_options = [ALL_MODULES[0]["name"]]
            mgr_enabled_idxs = [ALL_MODULES[0]["idx"]]

        mgr_saved_mod_idx = int(cfg_val("selected_module_idx", mgr_enabled_idxs[0]))
        if mgr_saved_mod_idx not in mgr_enabled_idxs:
            mgr_saved_mod_idx = mgr_enabled_idxs[0]

        render_custom_html(
            f"""
            <div class="sidebar-profile-mgr-badge" style="background: linear-gradient(135deg, #064e3b 0%, #0f172a 100%); border: 1.5px solid #10b981; border-radius: 10px; padding: 10px 12px; margin-bottom: 10px; text-align: right; direction: rtl;">
                <div style="font-size: 12px; font-weight: 800; color: #6ee7b7;">📁 إدارة المشاريع — المشروع النشط:</div>
                <div style="font-size: 14.5px; font-weight: 900; color: #fde047; margin-top: 4px; word-break: break-word;">⭐ {active_proj_mgr_sb}</div>
            </div>
            """
        )

        st.markdown(
            """
            <style>
            [data-testid="stSidebar"] div[class*="st-key-sb_mgr_btn_open_active"] button {
                min-height: 42px !important;
                background: linear-gradient(135deg, #059669 0%, #047857 100%) !important;
                border: 2px solid #34d399 !important;
                border-radius: 10px !important;
                box-shadow: 0 4px 14px rgba(16, 185, 129, 0.35) !important;
                margin-bottom: 8px !important;
            }
            [data-testid="stSidebar"] div[class*="st-key-sb_mgr_btn_open_active"] button * {
                color: #ffffff !important;
                font-size: 14px !important;
                font-weight: 900 !important;
            }
            [data-testid="stSidebar"] div[class*="st-key-sb_mgr_btn_open_active"] button:hover {
                background: linear-gradient(135deg, #10b981 0%, #059669 100%) !important;
                border-color: #fde047 !important;
                box-shadow: 0 0 18px rgba(52, 211, 153, 0.65) !important;
            }
            </style>
            """,
            unsafe_allow_html=True,
        )
        st.button(
            "🚀 تشغيل المشروع النشط",
            key="sb_mgr_btn_open_active",
            type="primary",
            use_container_width=True,
            on_click=_on_launch_project,
            args=(active_proj_mgr_sb, mgr_saved_mod_idx),
            help=f"فتح وتشغيل المشروع النشط «{active_proj_mgr_sb}» فوراً",
        )

        mgr_radio_key = f"sb_mgr_mod_radio_{active_proj_mgr_sb}"
        mgr_default_name = next(
            (m["name"] for m in ALL_MODULES if m["idx"] == mgr_saved_mod_idx and m["name"] in mgr_mod_options),
            mgr_mod_options[0],
        )
        if mgr_radio_key not in st.session_state or st.session_state[mgr_radio_key] not in mgr_mod_options:
            st.session_state[mgr_radio_key] = mgr_default_name

        def _on_mgr_sidebar_mod_select():
            chosen_mod_name = st.session_state.get(mgr_radio_key)
            for _m_item in ALL_MODULES:
                if _m_item["name"] == chosen_mod_name:
                    _on_launch_project(active_proj_mgr_sb, _m_item["idx"])
                    break

        st.radio(
            "📂 موديولات المشروع النشط (انقر للفتح المباشر):",
            options=mgr_mod_options,
            key=mgr_radio_key,
            label_visibility="collapsed",
            on_change=_on_mgr_sidebar_mod_select,
        )

        render_custom_html(
            """
            <div style="background: linear-gradient(135deg, #0b1329 0%, #1e293b 100%); border: 1.5px solid rgba(56, 189, 248, 0.40); border-radius: 10px; padding: 10px 14px; margin-top: 14px; margin-bottom: 10px; text-align: center; box-shadow: 0 4px 12px rgba(0,0,0,0.35);">
                <div style="font-size: 22px; margin-bottom: 2px;">🏗️</div>
                <div style="font-size: 16px; font-weight: 900; color: #38bdf8; letter-spacing: 0.5px;">ECP 203 DASHBOARD</div>
                <div style="font-size: 11.5px; color: #94a3b8; font-weight: 600; margin-top: 2px;">الكود المصري للمنشآت الخرسانية</div>
            </div>
            """
        )
        st.markdown("<small>Units: **ton · kg · cm · kg/cm²**</small>", unsafe_allow_html=True)
        st.markdown("<small>Code: **ECP 203-2018**</small>", unsafe_allow_html=True)

    render_profile_manager()

else:
    # ── Auto-collapse Sidebar (Dashboard) & Scroll to Top (Inputs + Floor Plan) on project open ───
    _do_collapse_sb = bool(st.session_state.pop("_collapse_sidebar_on_project_open", False))
    _do_scroll_top = bool(st.session_state.pop("_scroll_top_on_project_open", False)) or _do_collapse_sb
    if _do_collapse_sb or _do_scroll_top:
        import time as _t_sb_collapse
        _sb_nonce = int(_t_sb_collapse.time() * 1000000)
        _js_collapse_flag = "true" if _do_collapse_sb else "false"
        _js_scroll_flag = "true" if _do_scroll_top else "false"
        render_html_iframe(
            f"""<!DOCTYPE html><html><head><meta charset="utf-8"></head><body>
            <!-- open-project-token:{_sb_nonce} -->
            <script>
            (function() {{
              var token = "{_sb_nonce}";
              var doCollapse = {_js_collapse_flag};
              var doScrollTop = {_js_scroll_flag};
              var pWin = (window.parent && window.parent.document) ? window.parent : window;
              var pDoc = pWin.document;
              if (pWin.__ecp_last_project_open_token === token) return;
              pWin.__ecp_last_project_open_token = token;

              // 1. Force scroll to very top (Inputs & 2D Floor Plan) until user scrolls manually
              if (doScrollTop) {{
                var userInteracted = false;
                var stopScrollLock = function() {{
                  userInteracted = true;
                  try {{
                    pWin.removeEventListener('wheel', stopScrollLock, true);
                    pWin.removeEventListener('touchmove', stopScrollLock, true);
                    pWin.removeEventListener('pointerdown', stopScrollLock, true);
                    pWin.removeEventListener('keydown', stopScrollLock, true);
                  }} catch(e) {{}}
                }};
                try {{
                  pWin.addEventListener('wheel', stopScrollLock, {{ capture: true, passive: true }});
                  pWin.addEventListener('touchmove', stopScrollLock, {{ capture: true, passive: true }});
                  pWin.addEventListener('pointerdown', stopScrollLock, {{ capture: true, passive: true }});
                  pWin.addEventListener('keydown', stopScrollLock, {{ capture: true, passive: true }});
                }} catch(e) {{}}

                function forceScrollTop() {{
                  if (userInteracted) return;
                  try {{
                    if (pDoc.activeElement && pDoc.activeElement !== pDoc.body && typeof pDoc.activeElement.blur === 'function') {{
                      pDoc.activeElement.blur();
                    }}
                  }} catch(e) {{}}
                  try {{
                    if (typeof pWin.scrollTo === 'function') {{
                      pWin.scrollTo({{ top: 0, left: 0, behavior: 'instant' }});
                    }}
                  }} catch(e) {{
                    try {{ pWin.scrollTo(0, 0); }} catch(e2) {{}}
                  }}
                  try {{
                    if (pDoc.documentElement) pDoc.documentElement.scrollTop = 0;
                    if (pDoc.body) pDoc.body.scrollTop = 0;
                  }} catch(e) {{}}
                  var selectors = [
                    'section[data-testid="stMain"]',
                    'div[data-testid="stAppViewContainer"]',
                    '[data-testid="stApp"]',
                    'section.main',
                    '.stAppViewContainer',
                    '.main'
                  ];
                  for (var s = 0; s < selectors.length; s++) {{
                    try {{
                      var nodes = pDoc.querySelectorAll(selectors[s]);
                      for (var n = 0; n < nodes.length; n++) {{
                        if (nodes[n]) nodes[n].scrollTop = 0;
                      }}
                    }} catch(e) {{}}
                  }}
                  try {{
                    var mainBlock = pDoc.querySelector('[data-testid="stMainBlockContainer"]') || pDoc.querySelector('.block-container');
                    var cur = mainBlock;
                    while (cur && cur !== pDoc.body) {{
                      if (cur.scrollTop > 0) cur.scrollTop = 0;
                      cur = cur.parentElement;
                    }}
                  }} catch(e) {{}}
                }}

                forceScrollTop();
                if (typeof pWin.requestAnimationFrame === 'function') {{
                  pWin.requestAnimationFrame(forceScrollTop);
                }}
                var delays = [40, 120, 260, 480, 800];
                for (var di = 0; di < delays.length; di++) {{
                  setTimeout(forceScrollTop, delays[di]);
                }}
                setTimeout(stopScrollLock, 1200);
              }}

              // 2. Auto-collapse Sidebar (Dashboard) once when opening any project
              if (doCollapse) {{
                var attempts = 0;
                var maxAttempts = 18;
                var clicked = false;

                function tryCollapse() {{
                  attempts++;
                  try {{
                    var sb = pDoc.querySelector('[data-testid="stSidebar"]');
                    if (sb) {{
                      var expanded = sb.getAttribute('aria-expanded');
                      if (expanded === 'false') {{
                        return; // Already collapsed
                      }}
                      if (expanded === 'true' || sb.offsetWidth > 20) {{
                        var btn =
                          pDoc.querySelector('[data-testid="stSidebarCollapseButton"] button') ||
                          pDoc.querySelector('[data-testid="stSidebarHeader"] button[data-testid="stBaseButton-headerNoPadding"]') ||
                          pDoc.querySelector('[data-testid="stSidebarHeader"] button[data-testid="baseButton-headerNoPadding"]') ||
                          pDoc.querySelector('[data-testid="stSidebar"] [data-testid="stSidebarHeader"] button') ||
                          pDoc.querySelector('[data-testid="stSidebar"] button[aria-label*="Close" i]') ||
                          pDoc.querySelector('[data-testid="stSidebar"] button[aria-label*="Collapse" i]');
                        if (btn && !clicked) {{
                          clicked = true;
                          btn.click();
                        }}
                      }}
                    }}
                  }} catch(e) {{}}

                  if (attempts < maxAttempts) {{
                    setTimeout(function() {{
                      try {{
                        var sbCheck = pDoc.querySelector('[data-testid="stSidebar"]');
                        if (sbCheck && sbCheck.getAttribute('aria-expanded') === 'false') return;
                        if (clicked && attempts >= 5) {{
                          clicked = false; // Retry click if React ignored the very first hydration click
                        }}
                      }} catch(e) {{}}
                      tryCollapse();
                    }}, 80);
                  }}
                }}

                setTimeout(tryCollapse, 30);
              }}
            }})();
            </script></body></html>""",
            height=1,
            width=1,
        )

    # ── SIDEBAR: Design Modules Dashboard Mode ─────────────────────────────
    with st.sidebar:
        active_project_sidebar = get_active_project_name()
        all_projects_dict = get_all_projects()
        all_projects_list = list(all_projects_dict.keys())
        if active_project_sidebar not in all_projects_list and all_projects_list:
            active_project_sidebar = all_projects_list[0]

        st.markdown(
            """
            <style>
            [data-testid="stSidebar"] div[class*="st-key-sb_btn_projects_mgr"] button,
            div[class*="st-key-sb_btn_projects_mgr"] button,
            .st-key-sb_btn_projects_mgr button {
                min-height: 42px !important;
                background: linear-gradient(135deg, #18181b 0%, #09090b 100%) !important;
                background-color: #18181b !important;
                border: 2px solid #ef4444 !important;
                border-radius: 10px !important;
                box-shadow: 0 4px 14px rgba(0, 0, 0, 0.65), 0 0 12px rgba(239, 68, 68, 0.25) !important;
            }
            [data-testid="stSidebar"] div[class*="st-key-sb_btn_projects_mgr"] button *,
            [data-testid="stSidebar"] div[class*="st-key-sb_btn_projects_mgr"] button p,
            [data-testid="stSidebar"] div[class*="st-key-sb_btn_projects_mgr"] button span,
            div[class*="st-key-sb_btn_projects_mgr"] button *,
            div[class*="st-key-sb_btn_projects_mgr"] button p,
            div[class*="st-key-sb_btn_projects_mgr"] button span,
            .st-key-sb_btn_projects_mgr button *,
            .st-key-sb_btn_projects_mgr button p,
            .st-key-sb_btn_projects_mgr button span {
                color: #ff3344 !important;
                font-size: 14.5px !important;
                font-weight: 900 !important;
                text-shadow: 0 0 10px rgba(255, 51, 68, 0.50) !important;
            }
            [data-testid="stSidebar"] div[class*="st-key-sb_btn_projects_mgr"] button:hover,
            div[class*="st-key-sb_btn_projects_mgr"] button:hover,
            .st-key-sb_btn_projects_mgr button:hover {
                background: linear-gradient(135deg, #7f1d1d 0%, #991b1b 100%) !important;
                background-color: #991b1b !important;
                border-color: #ff4d5a !important;
                box-shadow: 0 0 20px rgba(239, 68, 68, 0.70) !important;
                transform: translateY(-1px) !important;
            }
            [data-testid="stSidebar"] div[class*="st-key-sb_btn_projects_mgr"] button:hover *,
            [data-testid="stSidebar"] div[class*="st-key-sb_btn_projects_mgr"] button:hover p,
            [data-testid="stSidebar"] div[class*="st-key-sb_btn_projects_mgr"] button:hover span,
            div[class*="st-key-sb_btn_projects_mgr"] button:hover *,
            div[class*="st-key-sb_btn_projects_mgr"] button:hover p,
            div[class*="st-key-sb_btn_projects_mgr"] button:hover span,
            .st-key-sb_btn_projects_mgr button:hover *,
            .st-key-sb_btn_projects_mgr button:hover p,
            .st-key-sb_btn_projects_mgr button:hover span {
                color: #ffffff !important;
                text-shadow: 0 0 12px rgba(255, 255, 255, 0.75) !important;
            }
            </style>
            """,
            unsafe_allow_html=True,
        )
        st.button(
            "🏠 العودة إلى قائمة المشاريع",
            use_container_width=True,
            key="sb_btn_projects_mgr",
            on_click=_on_exit_to_projects_manager,
            help="العودة إلى شاشة إدارة المشاريع الرئيسية",
        )

        # Load enabled modules for this specific active project
        proj_enabled_indices = get_project_enabled_modules(active_project_sidebar)
        mod_map = {m["idx"]: m for m in ALL_MODULES}
        project_module_options = [
            mod_map[i]["name"] for i in proj_enabled_indices if i in mod_map
        ]
        if not project_module_options:
            project_module_options = [ALL_MODULES[0]["name"]]
            proj_enabled_indices = [ALL_MODULES[0]["idx"]]

        # Determine current active selection
        raw_saved_idx = int(cfg_val("selected_module_idx", proj_enabled_indices[0]))
        if raw_saved_idx not in proj_enabled_indices:
            raw_saved_idx = proj_enabled_indices[0]
            cfg_set("selected_module_idx", raw_saved_idx)

        default_radio_idx = 0
        for opt_i, mod_i in enumerate(proj_enabled_indices):
            if mod_i == raw_saved_idx:
                default_radio_idx = opt_i
                break

        radio_key = f"sb_mod_radio_{active_project_sidebar}"

        # Handle programmatic override if explicitly requested (e.g. from launch buttons, project cards)
        if "_force_module_idx" in st.session_state:
            forced_idx = int(st.session_state.pop("_force_module_idx"))
            forced_name = next((m["name"] for m in ALL_MODULES if m["idx"] == forced_idx), None)
            if forced_name and forced_name in project_module_options:
                st.session_state[radio_key] = forced_name
                if cfg_val("selected_module_idx") != forced_idx:
                    cfg_set("selected_module_idx", forced_idx)

        # Initialize radio_key ONLY if not yet in session_state, or if current value is invalid for this project
        if radio_key not in st.session_state or st.session_state[radio_key] not in project_module_options:
            target_mod_name = next((m["name"] for m in ALL_MODULES if m["idx"] == raw_saved_idx), None)
            if target_mod_name and target_mod_name in project_module_options:
                st.session_state[radio_key] = target_mod_name
            else:
                st.session_state[radio_key] = project_module_options[default_radio_idx]

        from utils.template_manager import (
            is_master_boq_locked as _app_is_master_boq_locked,
            enforce_master_boq_section_lock as _app_enforce_master_boq_lock,
            request_master_boq_lock_alert as _app_req_master_boq_lock_alert,
        )

        def _on_module_radio_change():
            if _app_is_master_boq_locked():
                locked_idx = st.session_state.get(
                    "_master_boq_locked_module_idx",
                    st.session_state.get("selected_module_idx", cfg_val("selected_module_idx", proj_enabled_indices[0])),
                )
                locked_name = next((m["name"] for m in ALL_MODULES if m["idx"] == locked_idx), None)
                if locked_name and locked_name in project_module_options and st.session_state.get(radio_key) != locked_name:
                    st.session_state[radio_key] = locked_name
                _app_req_master_boq_lock_alert()
                return
            sel_val = st.session_state.get(radio_key)
            for m in ALL_MODULES:
                if m["name"] == sel_val:
                    cfg_set("selected_module_idx", m["idx"])
                    st.session_state["selected_module_idx"] = m["idx"]
                    st.session_state["_scroll_top_on_project_open"] = True
                    break



        if st.session_state.get("master_boq_edit_mode", False):
            st.markdown(
                "<div dir='rtl' style='background:rgba(120,53,15,0.85); border:1.5px solid #f59e0b; "
                "border-radius:8px; padding:8px 10px; margin-bottom:8px; color:#fef3c7; "
                "font-size:0.82rem; font-weight:800; line-height:1.5; text-align:right;'>"
                "🔒 وضع التعديل مفعل في قاعدة البيانات — اعتمد التعديلات أو تراجع أولاً"
                "</div>",
                unsafe_allow_html=True,
            )

        selected_module_name = st.radio(
            "📂 Select Design Module / Engineering Module:",
            options=project_module_options,
            key=radio_key,
            label_visibility="collapsed",
            on_change=_on_module_radio_change,
        )

        if _app_is_master_boq_locked():
            _locked_idx_guard = st.session_state.get(
                "_master_boq_locked_module_idx",
                st.session_state.get("selected_module_idx", raw_saved_idx),
            )
            _locked_name_guard = next((m["name"] for m in ALL_MODULES if m["idx"] == _locked_idx_guard), None)
            if _locked_name_guard and _locked_name_guard in project_module_options:
                if selected_module_name != _locked_name_guard:
                    selected_module_name = _locked_name_guard
                    _app_req_master_boq_lock_alert()
                st.session_state["_master_boq_locked_module_idx"] = _locked_idx_guard
                st.session_state["_master_boq_locked_module_name"] = _locked_name_guard

        # Sync the selected module global index back to cfg and session_state
        for m in ALL_MODULES:
            if m["name"] == selected_module_name:
                if cfg_val("selected_module_idx") != m["idx"]:
                    cfg_set("selected_module_idx", m["idx"])
                st.session_state["selected_module_idx"] = m["idx"]
                if _app_is_master_boq_locked() and "_master_boq_locked_module_idx" not in st.session_state:
                    st.session_state["_master_boq_locked_module_idx"] = m["idx"]
                    st.session_state["_master_boq_locked_module_name"] = m["name"]
                break
        module = selected_module_name

        # ── ECP 203 DASHBOARD Banner (Moved to Bottom of Screen) ────────────
        render_custom_html(
            """
            <div style="background: linear-gradient(135deg, #0b1329 0%, #1e293b 100%); border: 1.5px solid rgba(56, 189, 248, 0.40); border-radius: 10px; padding: 10px 14px; margin-top: 14px; margin-bottom: 10px; text-align: center; box-shadow: 0 4px 12px rgba(0,0,0,0.35);">
                <div style="font-size: 22px; margin-bottom: 2px;">🏗️</div>
                <div style="font-size: 16px; font-weight: 900; color: #38bdf8; letter-spacing: 0.5px;">ECP 203 DASHBOARD</div>
                <div style="font-size: 11.5px; color: #94a3b8; font-weight: 600; margin-top: 2px;">الكود المصري للمنشآت الخرسانية</div>
            </div>
            """
        )

        st.markdown("<small>Units: **ton · kg · cm · kg/cm²**</small>", unsafe_allow_html=True)
        st.markdown("<small>Code: **ECP 203-2018**</small>", unsafe_allow_html=True)
        st.markdown("<hr style='margin: 8px 0; border-color: rgba(148, 163, 184, 0.2);'>", unsafe_allow_html=True)



    # ── Render Top Profile Bar & Selected Module ──────────────────────────
    render_top_profile_bar()
    if _app_is_master_boq_locked():
        _app_enforce_master_boq_lock(trigger_alert=False, show_top_alert=False)

    mod_info = next((m for m in ALL_MODULES if m["name"] == module or m.get("short") == module), None)
    mod_key = mod_info["key"] if mod_info else ""

    target_k = mod_key
    if target_k == "module_16":
        target_k = "integrated_boq"
    if not target_k:
        if "16 - Integrated Survey" in module or "Module 16" in module or "integrated_boq" in module or "المقايسة الهندسية الموحدة" in module:
            target_k = "integrated_boq"
        elif "Module 15" in module or "masonry_plaster" in module or "اعمال المباني" in module:
            target_k = "masonry_plaster"
        elif "Module 13" in module or "concrete_survey" in module or ("Concrete" in module and "Survey" in module) or "حصر الكميات" in module:
            target_k = "concrete_survey"
        elif "Module 12" in module or "steel_bars" in module or "Steel Rebar" in module or "أقطار" in module or "اقطار" in module:
            target_k = "steel_bars"
        elif "Module 11" in module or "standalone_flat_slab" in module or "المستقلة" in module:
            target_k = "standalone_flat_slab"
        elif "Module 10" in module or "circular_tank" in module or "الخزانات" in module:
            target_k = "circular_tank_foundations"
        elif "Module 9" in module or "ground_slab" in module or "Ground Slabs" in module or "الأرضية" in module or "SOG" in module:
            target_k = "ground_slab"
        elif "Module 8" in module or "raft" in module or "اللبشة" in module:
            target_k = "raft_foundations"
        elif "Module 7" in module or "ground_beam" in module or "الميدات" in module or "السملات" in module:
            target_k = "ground_beam"
        elif "Module 6" in module or "diagonal_strap" in module or "بشداد مائل" in module:
            target_k = "diagonal_strap_footing"
        elif "Module 5" in module or "strap_footing" in module or "قواعد الشدادات" in module:
            target_k = "strap_footing"
        elif "Module 4" in module or "Two-columns" in module or "Two-Column" in module or "two_col_footings" in module or "مشتركة لعمودين" in module:
            target_k = "two_col_footings"
        elif "Module 3" in module or "footings" in module or "Isolated Footings" in module or "المنفصلة" in module:
            target_k = "footings"
        elif "Module 2" in module or "columns" in module or "Rectangular Columns" in module or "الأعمدة" in module:
            target_k = "columns"
        elif "Module 1" in module or "Integrated" in module or "flat_slab" in module:
            target_k = "flat_slab"

    # Reset Module 8 entry toast flag whenever user visits any other module so re-entering Module 8 re-announces status
    if target_k and target_k != "raft_foundations":
        st.session_state.pop("_m8_sync_toast_shown", None)

    # ── Unified Centered Amber Title Banner & Philosophy Modal (Modules 2 to 16) ───
    if target_k and target_k != "flat_slab":
        from modules.module_philosophy import render_module_header_and_philosophy
        pref = get_safe_profile_filename_prefix()
        render_module_header_and_philosophy(target_k, prefix=pref)

    if mod_key in ("module_16", "integrated_boq") or "16 - Integrated Survey" in module or "Module 16" in module or "integrated_boq" in module or "المقايسة الهندسية الموحدة" in module:
        try:
            from modules.module_16_integrated_boq import render_integrated_boq_module
            render_integrated_boq_module(show_master_db=True, is_project_mode=True)
        except Exception as ex:
            st.error(f"⚠️ حدث خطأ أثناء تشغيل موديول 16: {ex}")
            st.exception(ex)
    elif mod_key == "masonry_plaster" or "Module 15" in module or "masonry_plaster" in module or "اعمال المباني" in module:
        try:
            from modules.module_15_masonry_plaster import render_masonry_plaster_module
            render_masonry_plaster_module()
        except Exception as ex:
            st.error(f"⚠️ حدث خطأ أثناء تشغيل موديول 15: {ex}")
            st.exception(ex)
    elif mod_key == "concrete_survey" or "Module 13" in module or "concrete_survey" in module or ("Concrete" in module and "Survey" in module) or "حصر الكميات" in module:
        try:
            from modules.concrete_survey import render as render_concrete_survey
            render_concrete_survey()
        except Exception as ex:
            st.error(f"⚠️ حدث خطأ أثناء تشغيل موديول 13: {ex}")
            st.exception(ex)
    elif mod_key == "steel_bars" or "Module 12" in module or "steel_bars" in module or "Steel Rebar" in module or "أقطار" in module or "اقطار" in module:
        from modules.steel_bars import render as render_steel_bars
        render_steel_bars()
    elif mod_key == "standalone_flat_slab" or "Module 11" in module or "standalone_flat_slab" in module or "المستقلة" in module:
        try:
            from modules.module_13_standalone_flat_slab import render as render_standalone_flat_slab
            render_standalone_flat_slab()
        except Exception as ex:
            st.error(f"⚠️ حدث خطأ أثناء تشغيل موديول 11: {ex}")
            st.exception(ex)
    elif mod_key == "circular_tank_foundations" or "Module 10" in module or "circular_tank" in module or "الخزانات" in module:
        try:
            from modules.circular_tank_foundations import render_circular_tank_foundations_module
            render_circular_tank_foundations_module()
        except Exception as ex:
            st.error(f"⚠️ حدث خطأ أثناء تشغيل موديول 10: {ex}")
            st.exception(ex)
    elif mod_key == "ground_slab" or "Module 9" in module or "ground_slab" in module or "Ground Slabs" in module or "الأرضية" in module or "SOG" in module:
        from modules.ground_slab import render as render_ground_slab
        render_ground_slab()
    elif mod_key == "raft_foundations" or "Module 8" in module or "raft" in module or "اللبشة" in module:
        try:
            from modules.raft_foundations import render_raft_foundations_module
            render_raft_foundations_module()
        except Exception as ex:
            st.error(f"⚠️ حدث خطأ أثناء تشغيل موديول 8: {ex}")
            st.exception(ex)
    elif mod_key == "ground_beam" or "Module 7" in module or "ground_beam" in module or "الميدات" in module or "السملات" in module:
        try:
            from modules.module_11_ground_beam import render_ground_beam_module
            render_ground_beam_module()
        except Exception as ex:
            st.error(f"⚠️ حدث خطأ أثناء تشغيل موديول 7: {ex}")
            st.exception(ex)
    elif mod_key == "diagonal_strap_footing" or "Module 6" in module or "diagonal_strap" in module or "بشداد مائل" in module:
        try:
            from modules.module_10_diagonal_strap import render_diagonal_strap_module
            render_diagonal_strap_module()
        except Exception as ex:
            st.error(f"⚠️ حدث خطأ أثناء تشغيل موديول 6: {ex}")
            st.exception(ex)
    elif mod_key == "strap_footing" or "Module 5" in module or "strap_footing" in module or "قواعد الشدادات" in module:
        try:
            from modules.module_9_strap_footing import render_strap_footing_module
            render_strap_footing_module()
        except Exception as ex:
            st.error(f"⚠️ حدث خطأ أثناء تشغيل موديول 5: {ex}")
            st.exception(ex)
    elif mod_key == "two_col_footings" or "Module 4" in module or "Two-columns" in module or "Two-Column" in module or "two_col_footings" in module or "مشتركة لعمودين" in module:
        try:
            from modules.two_col_footings import render as render_two_col_footings
            render_two_col_footings()
        except Exception as ex:
            st.error(f"⚠️ حدث خطأ أثناء تشغيل موديول 4: {ex}")
            st.exception(ex)
    elif mod_key == "footings" or "Module 3" in module or "footings" in module or "Isolated Footings" in module or "المنفصلة" in module or ("القواعد" in module and "الشدادات" not in module and "مشتركة" not in module and "الخزانات" not in module and "اللبشة" not in module):
        from modules.footings import render as render_footings
        render_footings()
    elif mod_key == "columns" or "Module 2" in module or "columns" in module or "Rectangular Columns" in module or "الأعمدة" in module:
        from modules.columns import render as render_columns
        render_columns()
    elif mod_key == "flat_slab" or "Module 1" in module or "Integrated" in module or "flat_slab" in module:
        try:
            from modules.flat_slab import render as render_flat_slab
            render_flat_slab()
        except Exception as ex:
            st.error(f"⚠️ حدث خطأ أثناء تشغيل موديول 1: {ex}")
            st.exception(ex)
    else:
        from modules.flat_slab import render as render_flat_slab
        render_flat_slab()

# ── GUARANTEED DISK PERSISTENCE (Skip redundant 2MB+ disk write on Projects Manager view) ──
if current_nav != "profile_manager":
    save_settings()
