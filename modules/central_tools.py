# -*- coding: utf-8 -*-
"""
Central Engineering Tools (الأدوات المركزية للمكتب الفني)
=========================================================

شاشتان مستقلتان بوضع ملء الشاشة (True Full-Screen Dedicated Workspace Mode) على مستوى التطبيق:

1. ``master_db``          → قاعدة بيانات البنود وفئات الأسعار (Items & Unit Rate Database)
2. ``multi_project_boq``  → المقايسة الهندسية الموحدة لعدة مشروعات (Integrated Survey & Cost Estimate)

عند تفعيل أي منهما عبر ``st.session_state["active_central_tool"]``:
- يتم إخفاء الداشبورد والـ Sidebar وشاشة إدارة المشاريع وشريط الآلة الحاسبة الجانبي بالكامل.
- يتم عرض الأداة المركزية بعرض 100% من الشاشة مع تمرير تلقائي إلى أعلى الصفحة.
- يظهر زر عائم أحمر بارز («⬅️ العودة إلى شاشة إدارة المشاريع») مثبت في أسفل يسار الشاشة
  للعودة الفورية إلى شاشة إدارة المشاريع.
"""
from __future__ import annotations

import time
from typing import Optional

import streamlit as st

ACTIVE_CENTRAL_TOOL_KEY = "active_central_tool"
TOOL_MASTER_DB = "master_db"
TOOL_MULTI_BOQ = "multi_project_boq"
TOOL_QUICK_RC = "quick_rc_design"
VALID_CENTRAL_TOOLS = (TOOL_MASTER_DB, TOOL_MULTI_BOQ, TOOL_QUICK_RC)

# مفتاح الـ module الخاص بواجهة قاعدة البيانات المستقلة (كل مفاتيح الـ widgets تُشتق منه)
MASTER_DB_MODULE_KEY = "central"

BACK_BUTTON_LABEL = "⬅️ العودة إلى شاشة إدارة المشاريع"


def get_active_central_tool() -> Optional[str]:
    tool = st.session_state.get(ACTIVE_CENTRAL_TOOL_KEY)
    return tool if tool in VALID_CENTRAL_TOOLS else None


def open_central_tool(tool: str) -> None:
    """فتح شاشة أداة مركزية بوضع ملء الشاشة (يستدعي المتصل st.rerun() إذا لزم)."""
    if tool in VALID_CENTRAL_TOOLS:
        st.session_state[ACTIVE_CENTRAL_TOOL_KEY] = tool


def close_central_tool() -> None:
    """العودة الفورية إلى شاشة إدارة المشاريع واستعادة الداشبورد."""
    st.session_state[ACTIVE_CENTRAL_TOOL_KEY] = None
    st.session_state.pop("_last_central_tool_scrolled", None)


def redirect_to_master_db_screen() -> None:
    """
    تحويل المستخدم إلى شاشة قاعدة بيانات البنود وفئات الأسعار (من أي موديول أو شاشة مقايسة)
    عند وجود قفل صارم (بنود غير مكتملة / أكواد مكررة) يلزم إصلاحه داخل قاعدة البيانات المركزية.
    """
    st.session_state[ACTIVE_CENTRAL_TOOL_KEY] = TOOL_MASTER_DB
    st.session_state["nav_view"] = "profile_manager"
    st.session_state["in_module"] = False
    st.rerun()


def _inject_fullscreen_workspace_css() -> None:
    """إخفاء الداشبورد والـ Sidebar وشريط الأدوات الجانبي وتوسيع مساحة العمل إلى 100% + تنسيق الزر الأحمر العائم."""
    st.markdown(
        """
        <style>
        /* ── True Full-Screen Dedicated Workspace Mode: hide Sidebar, Dashboard controls & module floating bar ── */
        [data-testid="stSidebar"],
        [data-testid="collapsedControl"],
        [data-testid="stSidebarCollapsedControl"],
        [data-testid="stExpandSidebarButton"],
        #ecp-floating-calc-root {
            display: none !important;
            visibility: hidden !important;
            width: 0 !important;
            min-width: 0 !important;
        }
        header[data-testid="stHeader"] {
            background: transparent !important;
            pointer-events: none !important;
            z-index: 100 !important;
        }
        .main .block-container,
        section.main > div.block-container,
        [data-testid="stMainBlockContainer"] {
            max-width: 100% !important;
            width: 100% !important;
            padding-top: 3.4rem !important;
            padding-left: 1.5rem !important;
            padding-right: 1.5rem !important;
            padding-bottom: 2rem !important;
        }

        /* ── Prominent Red Floating Return Action Button (top-right corner, above stHeader) ── */
        div[class*="st-key-floating_return_to_pm_btn"],
        #floating-pm-return-container {
            position: fixed !important;
            top: 16px !important;
            right: 20px !important;
            bottom: auto !important;
            left: auto !important;
            z-index: 999999 !important;
            width: auto !important;
            max-width: calc(100vw - 40px) !important;
            margin: 0 !important;
            padding: 0 !important;
            pointer-events: auto !important;
        }
        div[data-testid="stElementContainer"]:has(div[class*="st-key-floating_return_to_pm_btn"]),
        div[data-testid="element-container"]:has(div[class*="st-key-floating_return_to_pm_btn"]) {
            position: fixed !important;
            top: 16px !important;
            right: 20px !important;
            bottom: auto !important;
            left: auto !important;
            z-index: 999999 !important;
            width: auto !important;
            margin: 0 !important;
            padding: 0 !important;
            pointer-events: auto !important;
        }
        div[class*="st-key-floating_return_to_pm_btn"] button,
        #floating-pm-return-container button {
            background: linear-gradient(135deg, #dc2626 0%, #b91c1c 100%) !important;
            background-color: #dc2626 !important;
            color: #ffffff !important;
            border: 1.5px solid rgba(255, 255, 255, 0.35) !important;
            border-radius: 12px !important;
            padding: 0.65rem 1.25rem !important;
            font-weight: 800 !important;
            font-size: 14.5px !important;
            line-height: 1.35 !important;
            box-shadow: 0 8px 24px rgba(220, 38, 38, 0.45) !important;
            cursor: pointer !important;
            transition: all 0.2s ease !important;
            white-space: nowrap !important;
            min-height: 46px !important;
            width: auto !important;
        }
        div[class*="st-key-floating_return_to_pm_btn"] button *,
        div[class*="st-key-floating_return_to_pm_btn"] button p,
        div[class*="st-key-floating_return_to_pm_btn"] button span,
        #floating-pm-return-container button *,
        #floating-pm-return-container button p,
        #floating-pm-return-container button span {
            color: #ffffff !important;
            font-weight: 800 !important;
            font-size: 14.5px !important;
            margin: 0 !important;
        }
        div[class*="st-key-floating_return_to_pm_btn"] button:hover,
        #floating-pm-return-container button:hover {
            background: linear-gradient(135deg, #ef4444 0%, #dc2626 100%) !important;
            background-color: #ef4444 !important;
            border-color: rgba(255, 255, 255, 0.65) !important;
            transform: translateY(-2px) !important;
            box-shadow: 0 12px 28px rgba(220, 38, 38, 0.55) !important;
        }
        div[class*="st-key-floating_return_to_pm_btn"] button:active,
        #floating-pm-return-container button:active {
            transform: translateY(0px) !important;
        }

        .central-tool-title-banner {
            direction: rtl;
            text-align: center;
            background: linear-gradient(135deg, #12101f 0%, #1f1b38 48%, #142634 100%);
            border: 1.5px solid rgba(251, 191, 36, 0.55);
            border-radius: 12px;
            padding: 12px 20px;
            margin: 6px 0 12px 0;
            color: #fef9c3;
            font-size: 20px;
            font-weight: 900;
            box-shadow: 0 6px 20px rgba(0, 0, 0, 0.45);
        }
        </style>
        """,
        unsafe_allow_html=True,
    )


def _scroll_viewport_to_top_on_enter(tool: str) -> None:
    """تمرير الشاشة تلقائياً إلى الأعلى (0, 0) عند الدخول إلى أي أداة مركزية بوضع ملء الشاشة."""
    if st.session_state.get("_last_central_tool_scrolled") == tool:
        return
    st.session_state["_last_central_tool_scrolled"] = tool
    nonce = int(time.time() * 1000000)
    try:
        from modules.iframe_helper import render_html_iframe

        render_html_iframe(
            f"""<!DOCTYPE html><html><head><meta charset="utf-8"></head><body>
            <!-- central-tool-scroll-top:{tool}:{nonce} -->
            <script>
            (function() {{
              try {{
                var pWin = (window.parent && window.parent.document) ? window.parent : window;
                var pDoc = pWin.document;
                function scrollTopNow() {{
                  try {{
                    if (typeof pWin.scrollTo === 'function') pWin.scrollTo({{ top: 0, left: 0, behavior: 'instant' }});
                    if (pDoc.documentElement) pDoc.documentElement.scrollTop = 0;
                    if (pDoc.body) pDoc.body.scrollTop = 0;
                    var containers = pDoc.querySelectorAll('[data-testid="stAppViewContainer"], section.main, [data-testid="stMain"]');
                    for (var i = 0; i < containers.length; i++) {{
                      containers[i].scrollTop = 0;
                    }}
                  }} catch (e) {{}}
                }}
                scrollTopNow();
                setTimeout(scrollTopNow, 80);
                setTimeout(scrollTopNow, 250);
              }} catch (e) {{}}
            }})();
            </script></body></html>""",
            height=0,
            width=0,
            hidden=True,
        )
    except Exception:
        pass


def _render_floating_return_button() -> None:
    """
    عرض الزر العائم الأحمر البارز «⬅️ العودة إلى شاشة إدارة المشاريع» مثبتاً في أسفل يسار الشاشة.
    يعيد المستخدم فوراً إلى شاشة إدارة المشاريع مع استعادة الداشبورد عند النقر.
    """
    st.markdown('<div id="floating-pm-return-container" style="display:none;"></div>', unsafe_allow_html=True)
    if st.button(
        BACK_BUTTON_LABEL,
        key="floating_return_to_pm_btn",
        help="العودة الفورية إلى شاشة إدارة المشاريع الرئيسية واستعادة الداشبورد",
    ):
        from utils.template_manager import (
            enforce_master_boq_section_lock,
            is_master_boq_locked,
        )

        if is_master_boq_locked():
            # حماية وضع التعديل: لا يتم الخروج قبل اعتماد التعديلات أو التراجع عنها
            enforce_master_boq_section_lock(trigger_alert=True, show_top_alert=True)
        else:
            close_central_tool()
            st.rerun()


def render_master_database_screen() -> None:
    """الشاشة المستقلة بوضع ملء الشاشة لقاعدة بيانات البنود وفئات الأسعار (Items & Unit Rate Database)."""
    from utils.template_manager import (
        enforce_master_boq_section_lock,
        is_master_boq_locked,
        load_master_templates,
        render_master_template_manager_ui,
    )

    try:
        load_master_templates()
        # فتح القسم افتراضياً لأنه الغرض الوحيد من هذه الشاشة
        st.session_state[f"_{MASTER_DB_MODULE_KEY}_keep_master_boq_exp_open"] = True
        render_master_template_manager_ui(
            module_key=MASTER_DB_MODULE_KEY,
            default_category_hint="إنشاءات وتشطيبات",
        )
        if is_master_boq_locked():
            enforce_master_boq_section_lock(trigger_alert=False, show_top_alert=False)
    except Exception as err:  # pragma: no cover - defensive UI guard
        st.warning(f"⚠️ تعذر تحميل قاعدة بيانات البنود وفئات الأسعار المركزية: {err}")


# Backward-compatible alias
render_master_db_screen = render_master_database_screen


def render_multi_project_boq_screen() -> None:
    """الشاشة المستقلة بوضع ملء الشاشة للمقايسة الهندسية الموحدة لعدة مشروعات (كانت Module 16)."""
    from utils.template_manager import is_master_boq_locked

    if is_master_boq_locked():
        # قاعدة البيانات المركزية قيد التعديل أو بها أخطاء → إصلاحها أولاً في شاشتها
        redirect_to_master_db_screen()
        return

    try:
        from modules.module_philosophy import render_module_header_and_philosophy
        from modules.settings import get_safe_profile_filename_prefix

        render_module_header_and_philosophy(
            "integrated_boq", prefix=get_safe_profile_filename_prefix()
        )
    except Exception:
        st.markdown(
            '<div class="central-tool-title-banner">📊 المقايسة الهندسية الموحدة لعدة مشروعات '
            "(Integrated Survey &amp; Cost Estimate Table)</div>",
            unsafe_allow_html=True,
        )

    try:
        from modules.module_16_integrated_boq import render_integrated_boq_module

        render_integrated_boq_module()
    except Exception as ex:
        st.error(f"⚠️ حدث خطأ أثناء تشغيل المقايسة الهندسية الموحدة لعدة مشروعات: {ex}")
        st.exception(ex)


def render_quick_rc_design_screen() -> None:
    """الشاشة المستقلة بوضع ملء الشاشة للتصميم المبدئي السريع للأعمدة والقواعد (ECP 203)."""
    try:
        from modules.quick_rc_design import render_quick_rc_design_ui

        render_quick_rc_design_ui()
    except Exception as ex:
        st.error(f"⚠️ حدث خطأ أثناء تشغيل شاشة التصميم المبدئي السريع للأعمدة والقواعد: {ex}")
        st.exception(ex)


def render_central_tool_screen(tool: str) -> None:
    """نقطة الدخول الموحدة لوضع ملء الشاشة الكامل للأدوات المركزية مع الزر الأحمر العائم للعودة."""
    if tool not in VALID_CENTRAL_TOOLS:
        return
    _inject_fullscreen_workspace_css()
    _scroll_viewport_to_top_on_enter(tool)
    _render_floating_return_button()
    if tool == TOOL_MASTER_DB:
        render_master_database_screen()
    elif tool == TOOL_MULTI_BOQ:
        # إخفاء أسهم التمرير العائمة الخاصة بقاعدة البيانات المركزية إذا كانت لا تزال بالـ DOM
        st.markdown(
            "<style>#boq-margin-scroll-arrows, #boq-margin-up-btn, #boq-margin-down-btn { display: none !important; }</style>",
            unsafe_allow_html=True,
        )
        render_multi_project_boq_screen()
    elif tool == TOOL_QUICK_RC:
        st.markdown(
            "<style>#boq-margin-scroll-arrows, #boq-margin-up-btn, #boq-margin-down-btn { display: none !important; }</style>",
            unsafe_allow_html=True,
        )
        render_quick_rc_design_screen()
