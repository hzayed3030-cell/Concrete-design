# -*- coding: utf-8 -*-
"""
Module 1 Integrated BOQ & Cost Estimate Section (`modules/mod1_integrated_boq.py`)
=================================================================================
Exact 1-to-1 structural clone of Module 15's finalized "جداول الحصر والتكلفة لجميع البنود"
(Prompts #6–#24), adapted to Module 1's Structural Core (`SA-#`) and Structural
Additional (`SM-#`) items from `data/boq_templates_master.json`.
"""

from __future__ import annotations

import html as _html_mod
import json
import re as _re_mod
import time
from typing import Any, Dict, List, Optional, Tuple

import streamlit as st

from modules import settings as S
from modules.iframe_helper import render_html_iframe, components_shim as components
from utils.template_manager import (
    CORE_TEMPLATE_ID,
    MOD1_CORE_CODE_MAP,
    inject_bidi_auto_dir_script,
    load_master_templates,
    sort_master_database_items,
)


def _sort_boq_codes_naturally(codes: List[str]) -> List[str]:
    """Sort SA-# then SM-# codes in natural numeric order."""
    def _key(c: Any) -> Tuple[int, int, str]:
        cu = str(c or "").strip().upper()
        grp = 1 if cu.startswith("SA-") else (2 if cu.startswith("SM-") else 3)
        m = _re_mod.search(r"(\d+)$", cu)
        num = int(m.group(1)) if m else 10**9
        return (grp, num, cu)

    return sorted([str(c).strip().upper() for c in (codes or []) if str(c).strip()], key=_key)


def _load_mod1_master_structural_db() -> Tuple[Dict[str, Dict[str, Any]], List[Dict[str, Any]], Dict[str, Dict[str, Any]]]:
    """
    Load SA-# (core structural) and SM-# (additional structural) items exclusively
    from `data/boq_templates_master.json` via `utils.boq_master`, strictly excluding
    FA-# / FM-# finishing items.
    """
    from utils.boq_master import (
        get_master_additional_items,
        get_master_basic_items,
    )

    sa_list = get_master_basic_items("structural")
    sm_list = get_master_additional_items("structural")

    all_map: Dict[str, Dict[str, Any]] = {}
    sm_map: Dict[str, Dict[str, Any]] = {}

    for it in sa_list:
        code_u = str(it.get("code") or "").strip().upper()
        if code_u:
            all_map[code_u] = dict(it)

    for it in sm_list:
        code_u = str(it.get("code") or "").strip().upper()
        if code_u:
            all_map[code_u] = dict(it)
            sm_map[code_u] = dict(it)

    return all_map, [dict(it) for it in sm_list], sm_map


# ── Isolated Module 1 Project State Helpers (`mod1_*`) ────────────────────────

def _get_mod1_selected_sm_codes(valid_sm_codes: Optional[set] = None) -> List[str]:
    raw = st.session_state.get("mod1_selected_sm_codes")
    if not isinstance(raw, list):
        raw = S.cfg_val("mod1_selected_sm_codes", []) or []
    clean: List[str] = []
    seen = set()
    for c in (raw if isinstance(raw, list) else []):
        cu = str(c or "").strip().upper()
        if not cu.startswith("SM-") or cu in seen:
            continue
        if valid_sm_codes is not None and cu not in valid_sm_codes:
            continue
        seen.add(cu)
        clean.append(cu)
    clean = _sort_boq_codes_naturally(clean)
    st.session_state["mod1_selected_sm_codes"] = clean
    return clean


def _get_mod1_sm_quantities() -> Dict[str, float]:
    raw = st.session_state.get("mod1_sm_quantities")
    if not isinstance(raw, dict):
        raw = S.cfg_val("mod1_sm_quantities", {}) or {}
    clean: Dict[str, float] = {}
    if isinstance(raw, dict):
        for k, v in raw.items():
            ku = str(k or "").strip().upper()
            if not ku.startswith("SM-"):
                continue
            try:
                clean[ku] = round(max(0.0, float(v)), 2)
            except (ValueError, TypeError):
                clean[ku] = 0.0
    st.session_state["mod1_sm_quantities"] = clean
    return clean


def _persist_mod1_sm_state(selected_codes: List[str], sm_quantities: Dict[str, float]) -> None:
    clean_codes = _sort_boq_codes_naturally([c for c in (selected_codes or []) if str(c).strip().upper().startswith("SM-")])
    clean_qtys: Dict[str, float] = {}
    for k, v in (sm_quantities or {}).items():
        ku = str(k or "").strip().upper()
        if ku.startswith("SM-"):
            try:
                clean_qtys[ku] = round(max(0.0, float(v)), 2)
            except (ValueError, TypeError):
                clean_qtys[ku] = 0.0
    st.session_state["mod1_selected_sm_codes"] = list(clean_codes)
    st.session_state["mod1_sm_quantities"] = dict(clean_qtys)
    try:
        S.cfg_set("mod1_selected_sm_codes", list(clean_codes))
        S.cfg_set("mod1_sm_quantities", dict(clean_qtys))
        S.save_settings()
    except Exception:
        pass


def _get_mod1_deleted_boq_codes() -> List[str]:
    raw = st.session_state.get("mod1_deleted_boq_codes")
    if not isinstance(raw, list):
        raw = S.cfg_val("mod1_deleted_boq_codes", []) or []
    clean: List[str] = []
    seen = set()
    for c in (raw if isinstance(raw, list) else []):
        cu = str(c or "").strip().upper()
        if not cu.startswith(("SA-", "SM-")) or cu in seen:
            continue
        seen.add(cu)
        clean.append(cu)
    clean = _sort_boq_codes_naturally(clean)
    st.session_state["mod1_deleted_boq_codes"] = clean
    return clean


def _get_mod1_saved_row_cache() -> Dict[str, Dict[str, Any]]:
    raw = st.session_state.get("mod1_deleted_row_cache")
    if not isinstance(raw, dict):
        raw = S.cfg_val("mod1_deleted_row_cache", {}) or {}
    clean = dict(raw) if isinstance(raw, dict) else {}
    st.session_state["mod1_deleted_row_cache"] = clean
    return clean


def _persist_mod1_deleted_state(deleted_codes: List[str], row_cache: Dict[str, Dict[str, Any]]) -> None:
    clean_del = _sort_boq_codes_naturally([c for c in (deleted_codes or []) if str(c).strip().upper().startswith(("SA-", "SM-"))])
    clean_cache = dict(row_cache) if isinstance(row_cache, dict) else {}
    st.session_state["mod1_deleted_boq_codes"] = list(clean_del)
    st.session_state["mod1_deleted_row_cache"] = dict(clean_cache)
    try:
        S.cfg_set("mod1_deleted_boq_codes", list(clean_del))
        S.cfg_set("mod1_deleted_row_cache", dict(clean_cache))
        S.save_settings()
    except Exception:
        pass


def _get_mod1_project_rates(db_all_map: Dict[str, Dict[str, Any]], seed_from_db: bool = True) -> Dict[str, float]:
    rates = st.session_state.get("mod1_project_rates")
    if not isinstance(rates, dict):
        saved = S.cfg_val("mod1_project_rates", {}) or {}
        rates = {}
        if isinstance(saved, dict):
            from utils.template_manager import remap_legacy_sa_project_rates as _remap_sa_rates
            remapped, _ = _remap_sa_rates(saved)
            for k, v in remapped.items():
                ku = str(k or "").strip().upper()
                if ku.startswith(("SA-", "SM-")):
                    try:
                        rates[ku] = round(max(0.0, float(v)), 2)
                    except (ValueError, TypeError):
                        pass
    if seed_from_db:
        for code_u, it in (db_all_map or {}).items():
            if code_u not in rates:
                try:
                    rates[code_u] = round(max(0.0, float(it.get("unit_price", 0.0) or 0.0)), 2)
                except (ValueError, TypeError):
                    rates[code_u] = 0.0
    st.session_state["mod1_project_rates"] = rates
    return rates


def _persist_mod1_project_rates(rates_dict: Dict[str, float]) -> None:
    clean: Dict[str, float] = {}
    for k, v in (rates_dict or {}).items():
        ku = str(k or "").strip().upper()
        if ku.startswith(("SA-", "SM-")):
            try:
                clean[ku] = round(max(0.0, float(v)), 2)
            except (ValueError, TypeError):
                clean[ku] = 0.0
    st.session_state["mod1_project_rates"] = dict(clean)
    try:
        S.cfg_set("mod1_project_rates", dict(clean))
        S.save_settings()
    except Exception:
        pass


def _delete_mod1_boq_row_to_trash(item_code: str, db_all_map: Dict[str, Dict[str, Any]]) -> bool:
    code_u = str(item_code or "").strip().upper()
    if not code_u.startswith(("SA-", "SM-")):
        return False
    del_codes = _get_mod1_deleted_boq_codes()
    row_cache = _get_mod1_saved_row_cache()
    proj_rates = _get_mod1_project_rates(db_all_map, seed_from_db=True)
    sm_qtys = _get_mod1_sm_quantities()

    snap: Dict[str, Any] = {
        "unit_price": round(float(proj_rates.get(code_u, (db_all_map.get(code_u) or {}).get("unit_price", 0.0)) or 0.0), 2),
    }
    if code_u.startswith("SM-"):
        snap["qty"] = round(float(sm_qtys.get(code_u, 0.0) or 0.0), 2)
        sel_sm = [c for c in _get_mod1_selected_sm_codes() if c != code_u]
        _persist_mod1_sm_state(sel_sm, sm_qtys)

    row_cache[code_u] = snap
    if code_u not in del_codes:
        del_codes.append(code_u)
    _persist_mod1_deleted_state(del_codes, row_cache)
    st.session_state["mod1_output_editor_ver"] = int(st.session_state.get("mod1_output_editor_ver", 0) or 0) + 1
    return True


def _restore_mod1_boq_row_from_trash(item_code: str, db_all_map: Dict[str, Dict[str, Any]]) -> bool:
    code_u = str(item_code or "").strip().upper()
    del_codes = _get_mod1_deleted_boq_codes()
    if code_u not in del_codes:
        return False
    row_cache = _get_mod1_saved_row_cache()
    cached = row_cache.get(code_u) if isinstance(row_cache.get(code_u), dict) else {}

    if "unit_price" in cached:
        proj_rates = _get_mod1_project_rates(db_all_map, seed_from_db=True)
        proj_rates[code_u] = round(max(0.0, float(cached.get("unit_price", 0.0) or 0.0)), 2)
        _persist_mod1_project_rates(proj_rates)

    if code_u.startswith("SM-"):
        sel_sm = _get_mod1_selected_sm_codes()
        sm_qtys = _get_mod1_sm_quantities()
        if code_u not in sel_sm:
            sel_sm.append(code_u)
        if "qty" in cached:
            sm_qtys[code_u] = round(max(0.0, float(cached.get("qty", 0.0) or 0.0)), 2)
        _persist_mod1_sm_state(sel_sm, sm_qtys)

    remaining = [c for c in del_codes if c != code_u]
    _persist_mod1_deleted_state(remaining, row_cache)
    st.session_state["mod1_output_editor_ver"] = int(st.session_state.get("mod1_output_editor_ver", 0) or 0) + 1
    return True


def _restore_all_mod1_boq_rows_from_trash(db_all_map: Dict[str, Dict[str, Any]]) -> int:
    del_codes = list(_get_mod1_deleted_boq_codes())
    if not del_codes:
        return 0
    row_cache = _get_mod1_saved_row_cache()
    proj_rates = _get_mod1_project_rates(db_all_map, seed_from_db=True)
    sel_sm = _get_mod1_selected_sm_codes()
    sm_qtys = _get_mod1_sm_quantities()
    rates_changed = False
    sm_changed = False

    for code_u in del_codes:
        cached = row_cache.get(code_u) if isinstance(row_cache.get(code_u), dict) else {}
        if "unit_price" in cached:
            proj_rates[code_u] = round(max(0.0, float(cached.get("unit_price", 0.0) or 0.0)), 2)
            rates_changed = True
        if code_u.startswith("SM-"):
            if code_u not in sel_sm:
                sel_sm.append(code_u)
                sm_changed = True
            if "qty" in cached:
                sm_qtys[code_u] = round(max(0.0, float(cached.get("qty", 0.0) or 0.0)), 2)
                sm_changed = True

    if rates_changed:
        _persist_mod1_project_rates(proj_rates)
    if sm_changed:
        _persist_mod1_sm_state(sel_sm, sm_qtys)
    _persist_mod1_deleted_state([], row_cache)
    st.session_state["mod1_restore_select_ver"] = int(st.session_state.get("mod1_restore_select_ver", 0) or 0) + 1
    st.session_state["mod1_output_editor_ver"] = int(st.session_state.get("mod1_output_editor_ver", 0) or 0) + 1
    return len(del_codes)


def _restore_all_mod1_sa_rows_from_trash(db_all_map: Dict[str, Dict[str, Any]]) -> int:
    del_codes = list(_get_mod1_deleted_boq_codes())
    del_sa_codes = _sort_boq_codes_naturally([c for c in del_codes if str(c).upper().startswith("SA-")])
    if not del_sa_codes:
        return 0
    row_cache = _get_mod1_saved_row_cache()
    proj_rates = _get_mod1_project_rates(db_all_map, seed_from_db=True)
    rates_changed = False
    for code_u in del_sa_codes:
        cached = row_cache.get(code_u) if isinstance(row_cache.get(code_u), dict) else {}
        if "unit_price" in cached:
            proj_rates[code_u] = round(max(0.0, float(cached.get("unit_price", 0.0) or 0.0)), 2)
            rates_changed = True
    if rates_changed:
        _persist_mod1_project_rates(proj_rates)
    remaining = [c for c in del_codes if not str(c).upper().startswith("SA-")]
    _persist_mod1_deleted_state(remaining, row_cache)
    st.session_state["mod1_restore_select_ver"] = int(st.session_state.get("mod1_restore_select_ver", 0) or 0) + 1
    st.session_state["mod1_output_editor_ver"] = int(st.session_state.get("mod1_output_editor_ver", 0) or 0) + 1
    return len(del_sa_codes)


# ── Audio Beep & Center-Screen 2-Second Banners ───────────────────────────────

def _inject_mod1_delete_warning_beep() -> None:
    _nonce = int(time.time() * 1000)
    render_html_iframe(
        f"""<!-- m1_del_beep_{_nonce} -->
        <script>
        (function() {{
            try {{
                var w = window.parent || window;
                var AudioCtx = w.AudioContext || w.webkitAudioContext || window.AudioContext || window.webkitAudioContext;
                if (!AudioCtx) return;
                var ctx = new AudioCtx();
                if (ctx.state === 'suspended') {{ ctx.resume().catch(function(){{}}); }}
                var now = ctx.currentTime;
                var tones = [
                    {{ freq: 880, start: 0.00, dur: 0.14 }},
                    {{ freq: 660, start: 0.16, dur: 0.22 }}
                ];
                tones.forEach(function(t) {{
                    var osc = ctx.createOscillator();
                    var gain = ctx.createGain();
                    osc.type = 'sawtooth';
                    osc.frequency.setValueAtTime(t.freq, now + t.start);
                    gain.gain.setValueAtTime(0.001, now + t.start);
                    gain.gain.exponentialRampToValueAtTime(0.18, now + t.start + 0.02);
                    gain.gain.exponentialRampToValueAtTime(0.001, now + t.start + t.dur);
                    osc.connect(gain);
                    gain.connect(ctx.destination);
                    osc.start(now + t.start);
                    osc.stop(now + t.start + t.dur + 0.02);
                }});
            }} catch (e) {{}}
        }})();
        </script>
        """,
        height=0,
        width=0,
        hidden=True,
    )


def _inject_mod1_center_banner(msg_text: str, bg_color: str, border_color: str, elem_id: str) -> None:
    _nonce = int(time.time() * 1000)
    _msg_js = json.dumps(str(msg_text), ensure_ascii=False)
    render_html_iframe(
        f"""<!-- m1_banner_{elem_id}_{_nonce} -->
        <script>
        (function() {{
            try {{
                var doc = window.parent.document;
                var old = doc.getElementById('{elem_id}');
                if (old) old.remove();
                var div = doc.createElement('div');
                div.id = '{elem_id}';
                div.textContent = {_msg_js};
                div.style.cssText = [
                    'position: fixed',
                    'top: 50%',
                    'left: 50%',
                    'transform: translate(-50%, -50%)',
                    'z-index: 10000',
                    'background-color: {bg_color}',
                    'color: #ffffff',
                    'font-size: 18px',
                    'font-weight: 800',
                    'padding: 16px 28px',
                    'border-radius: 12px',
                    'border: 2px solid {border_color}',
                    'box-shadow: 0 12px 32px rgba(0, 0, 0, 0.42)',
                    'direction: rtl',
                    'text-align: center',
                    'pointer-events: none',
                    'opacity: 1',
                    'transition: opacity 0.35s ease'
                ].join(';');
                doc.body.appendChild(div);
                setTimeout(function() {{
                    var el = doc.getElementById('{elem_id}');
                    if (el) el.style.opacity = '0';
                }}, 2000);
                setTimeout(function() {{
                    var el = doc.getElementById('{elem_id}');
                    if (el) el.remove();
                }}, 2350);
            }} catch (e) {{}}
        }})();
        </script>
        """,
        height=0,
        width=0,
        hidden=True,
    )


# ── Confirmation Dialogs (Delete Row & Restore All Core SA-#) ─────────────────

def _on_dismiss_mod1_delete_dialog() -> None:
    st.session_state["mod1_pending_delete_row"] = None
    st.session_state["mod1_play_delete_beep"] = False
    st.session_state["mod1_output_editor_ver"] = int(st.session_state.get("mod1_output_editor_ver", 0) or 0) + 1


def _render_mod1_delete_confirm_dialog(db_all_map: Dict[str, Dict[str, Any]]) -> None:
    pending = st.session_state.get("mod1_pending_delete_row")
    if not isinstance(pending, dict) or not pending.get("code"):
        return

    if st.session_state.pop("mod1_play_delete_beep", False):
        _inject_mod1_delete_warning_beep()

    _p_code = str(pending.get("code", "")).strip().upper()
    _p_type = str(pending.get("type", "")).strip() or ("أساسي إنشاءات" if _p_code.startswith("SA-") else "إضافي إنشاءات")
    _p_desc = str(pending.get("desc", "")).strip() or "—"

    @st.dialog("⚠️ تحذير: تأكيد حذف البند من الجدول", on_dismiss=_on_dismiss_mod1_delete_dialog)
    def _m1_del_dialog_body():
        st.markdown(
            f"""
            <div dir="rtl" style="direction:rtl; text-align:right; background-color:#7f1d1d; border:2px solid #ef4444;
                 border-radius:12px; padding:16px 18px; color:#ffffff; margin-bottom:14px;
                 box-shadow:0 8px 24px rgba(127,29,29,0.45);">
                <div style="font-size:1.06rem; font-weight:900; color:#fecaca; margin-bottom:10px; line-height:1.6;">
                    ⚠️ تحذير: هل أنت متأكد من حذف البند التالي من جدول الحصر والتكلفة الإجمالية لهذا المشروع؟
                    (يمكنك استعادته لاحقاً من قائمة البنود المحذوفة)
                </div>
                <div style="background:rgba(15,23,42,0.55); border:1px solid rgba(252,165,165,0.45);
                     border-radius:9px; padding:10px 14px; font-size:0.94rem; line-height:1.8; color:#ffffff;">
                    <div><strong style="color:#fca5a5;">كود البند:</strong> <span dir="ltr" style="font-weight:900; color:#fde047;">{_html_mod.escape(_p_code)}</span></div>
                    <div><strong style="color:#fca5a5;">نوع البند:</strong> {_html_mod.escape(_p_type)}</div>
                    <div><strong style="color:#fca5a5;">توصيف البند الهندسي:</strong> {_html_mod.escape(_p_desc)}</div>
                </div>
            </div>
            """,
            unsafe_allow_html=True,
        )
        _dc1, _dc2 = st.columns(2, gap="small")
        with _dc1:
            if st.button("🗑️ تأكيد الحذف", key="m1_confirm_del_boq_row_btn", type="primary", use_container_width=True):
                _delete_mod1_boq_row_to_trash(_p_code, db_all_map)
                st.session_state["mod1_pending_delete_row"] = None
                st.session_state["mod1_play_delete_beep"] = False
                st.session_state["mod1_show_delete_red_banner"] = True
                st.rerun()
        with _dc2:
            if st.button("✖️ إلغاء", key="m1_cancel_del_boq_row_btn", use_container_width=True):
                st.session_state["mod1_pending_delete_row"] = None
                st.session_state["mod1_play_delete_beep"] = False
                st.session_state["mod1_output_editor_ver"] = int(st.session_state.get("mod1_output_editor_ver", 0) or 0) + 1
                st.rerun()

    _m1_del_dialog_body()


def _on_dismiss_mod1_restore_all_sa_dialog() -> None:
    st.session_state["mod1_confirm_restore_all_sa"] = False


def _render_mod1_restore_all_sa_dialog(db_all_map: Dict[str, Dict[str, Any]]) -> None:
    if not st.session_state.get("mod1_confirm_restore_all_sa", False):
        return
    del_sa_codes = _sort_boq_codes_naturally([c for c in _get_mod1_deleted_boq_codes() if str(c).upper().startswith("SA-")])
    if not del_sa_codes:
        st.session_state["mod1_confirm_restore_all_sa"] = False
        return

    @st.dialog("♻️ تأكيد استعادة جميع البنود الأساسية", on_dismiss=_on_dismiss_mod1_restore_all_sa_dialog)
    def _m1_restore_sa_dialog_body():
        badges_html = "".join(
            f"<span dir='ltr' style='display:inline-block; background:rgba(22,163,74,0.22); "
            f"border:1px solid #4ade80; color:#bbf7d0; padding:2px 8px; border-radius:6px; "
            f"font-size:0.84rem; font-weight:800; margin:2px 3px;'>{_html_mod.escape(c)}</span>"
            for c in del_sa_codes
        )
        items_preview = "".join(
            f"<div style='font-size:0.86rem; color:#e2e8f0; margin-top:4px;'>"
            f"<strong style='color:#86efac;' dir='ltr'>{_html_mod.escape(c)}</strong> — "
            f"{_html_mod.escape(str((db_all_map.get(c) or {}).get('category') or (db_all_map.get(c) or {}).get('description') or 'بند إنشائي أساسي')[:85])}"
            f"</div>"
            for c in del_sa_codes[:8]
        )
        more_note = (
            f"<div style='font-size:0.82rem; color:#94a3b8; margin-top:4px;'>... وعدد ({len(del_sa_codes) - 8}) بنود أساسية أخرى</div>"
            if len(del_sa_codes) > 8 else ""
        )
        st.markdown(
            f"""
            <div dir="rtl" style="direction:rtl; text-align:right; background-color:#064e3b; border:2px solid #22c55e;
                 border-radius:12px; padding:16px 18px; color:#ffffff; margin-bottom:14px;
                 box-shadow:0 8px 24px rgba(6,78,59,0.45);">
                <div style="font-size:1.04rem; font-weight:900; color:#bbf7d0; margin-bottom:10px; line-height:1.6;">
                    هل أنت متأكد من استعادة جميع البنود الإنشائية الأساسية (SA-#) المحذوفة ({len(del_sa_codes)} بند) وإعادتها إلى جدول الحصر والتكلفة الإجمالية؟
                </div>
                <div style="margin-bottom:8px;">{badges_html}</div>
                <div style="background:rgba(15,23,42,0.55); border:1px solid rgba(134,239,172,0.35);
                     border-radius:9px; padding:8px 12px; max-height:180px; overflow-y:auto;">
                    {items_preview}{more_note}
                </div>
            </div>
            """,
            unsafe_allow_html=True,
        )
        _rc1, _rc2 = st.columns(2, gap="small")
        with _rc1:
            if st.button("✅ تأكيد الاستعادة", key="m1_confirm_restore_all_sa_btn", type="primary", use_container_width=True):
                _restore_all_mod1_sa_rows_from_trash(db_all_map)
                st.session_state["mod1_confirm_restore_all_sa"] = False
                st.session_state["mod1_show_restore_sa_green_banner"] = True
                st.rerun()
        with _rc2:
            if st.button("✖️ إلغاء", key="m1_cancel_restore_all_sa_btn", use_container_width=True):
                st.session_state["mod1_confirm_restore_all_sa"] = False
                st.rerun()

    _m1_restore_sa_dialog_body()


# ── Main Section Renderer (1-to-1 Clone of Module 15 Finalized Section) ───────

def render_mod1_integrated_boq_section(
    *,
    prefix: str,
    qf_key: str,
    saved_qty_factor: float,
    core_sa_specs: List[Dict[str, Any]],
    summary_metrics: Dict[str, float],
    default_descriptions: Dict[str, str],
    active_profile_name: str = "",
    is_standalone: bool = False,
) -> Dict[str, Any]:
    """
    Render Module 1's finalized "📊 مخرجات جداول الحصر والتكلفة الاجمالية" section
    as an exact 1-to-1 clone of Module 15 (Prompts #6–#24) using SA-# & SM-# items.

    Returns compatibility data dict for downstream Module 1 expanders & exports.
    """
    db_all_map, db_sm_list, db_sm_map = _load_mod1_master_structural_db()

    # ── Hidden Bridge Callback (handles rate edits, SM-# qty edits, and delete requests) ──
    _bridge_key = f"{prefix}mod1_boq_sync_bridge_input"
    _bridge_aria = f"mod1_boq_sync_bridge_{prefix}"

    def _on_mod1_bridge_change():
        raw_payload = str(st.session_state.get(_bridge_key, "") or "").strip()
        if not raw_payload:
            return
        st.session_state[_bridge_key] = ""
        try:
            payload = json.loads(raw_payload)
        except Exception:
            return
        if not isinstance(payload, dict):
            return
        action = str(payload.get("action") or "").strip()

        if action == "update_mod1_project_rates":
            rates_in = payload.get("rates")
            if isinstance(rates_in, dict) and rates_in:
                cur_rates = _get_mod1_project_rates(db_all_map, seed_from_db=True)
                changed = False
                for rk, rv in rates_in.items():
                    cu = str(rk or "").strip().upper()
                    if not cu.startswith(("SA-", "SM-")):
                        continue
                    try:
                        vf = round(max(0.0, float(str(rv).replace(",", "").strip())), 2)
                    except (ValueError, TypeError):
                        continue
                    if cu not in cur_rates or abs(float(cur_rates[cu]) - vf) > 1e-4:
                        cur_rates[cu] = vf
                        changed = True
                if changed:
                    _persist_mod1_project_rates(cur_rates)
                    st.session_state["mod1_output_editor_ver"] = int(st.session_state.get("mod1_output_editor_ver", 0) or 0) + 1
            return

        if action == "update_mod1_sm_quantities":
            qtys_in = payload.get("quantities")
            if isinstance(qtys_in, dict) and qtys_in:
                cur_qtys = _get_mod1_sm_quantities()
                changed = False
                for qk, qv in qtys_in.items():
                    cu = str(qk or "").strip().upper()
                    if not cu.startswith("SM-"):
                        continue
                    try:
                        vf = round(max(0.0, float(str(qv).replace(",", "").strip())), 2)
                    except (ValueError, TypeError):
                        continue
                    if cu not in cur_qtys or abs(float(cur_qtys[cu]) - vf) > 1e-4:
                        cur_qtys[cu] = vf
                        changed = True
                if changed:
                    _persist_mod1_sm_state(_get_mod1_selected_sm_codes(), cur_qtys)
                    st.session_state["mod1_output_editor_ver"] = int(st.session_state.get("mod1_output_editor_ver", 0) or 0) + 1
            return

        if action == "request_mod1_delete_boq_row":
            req_code = str(payload.get("code") or "").strip().upper()
            if req_code.startswith(("SA-", "SM-")):
                st.session_state["mod1_pending_delete_row"] = {
                    "code": req_code,
                    "type": str(payload.get("type") or "").strip(),
                    "desc": str(payload.get("desc") or "").strip(),
                }
                st.session_state["mod1_play_delete_beep"] = True
                st.session_state["mod1_output_editor_ver"] = int(st.session_state.get("mod1_output_editor_ver", 0) or 0) + 1
            return

    # Collapse hidden bridge container completely
    st.markdown(
        f"""
        <style>
        div[class*="st-key-{_bridge_key}"],
        div[data-testid="stElementContainer"]:has(input[aria-label="{_bridge_aria}"]) {{
            position: fixed !important;
            left: -9999px !important;
            top: -9999px !important;
            width: 1px !important;
            height: 1px !important;
            opacity: 0 !important;
            pointer-events: none !important;
            margin: 0 !important;
            padding: 0 !important;
            overflow: hidden !important;
        }}
        div[class*='m1_boq_outputs_expander'] summary p {{
            font-size: 1.25rem !important;
            font-weight: 900 !important;
            color: #fbbf24 !important;
        }}
        </style>
        """,
        unsafe_allow_html=True,
    )
    st.text_input(
        _bridge_aria,
        key=_bridge_key,
        on_change=_on_mod1_bridge_change,
        label_visibility="collapsed",
    )

    _cw_boq_outputs_exp = st.expander(
        "📊 مخرجات جداول الحصر والتكلفة الاجمالية",
        expanded=True,
        key=f"{prefix}m1_boq_outputs_expander",
    )

    with _cw_boq_outputs_exp:
        try:
            inject_bidi_auto_dir_script()
        except Exception:
            pass

        # ── 1. Compact Single-Row Approved Structural Geometry Summary Panel (Prompt #20) ──
        _bldg_area_v = float(summary_metrics.get("bldg_area_m2", 0.0) or 0.0)
        _exc_bf_v = float(summary_metrics.get("exc_backfill_m3", 0.0) or 0.0)
        _pc_tot_v = float(summary_metrics.get("pc_total_m3", 0.0) or 0.0)
        _rc_tot_v = float(summary_metrics.get("rc_total_m3", 0.0) or 0.0)
        _steel_v = float(summary_metrics.get("steel_ton", 0.0) or 0.0)
        _damp_v = float(summary_metrics.get("damp_proof_m2", 0.0) or 0.0)

        st.markdown(
            f"""
            <div style="background: rgba(30, 41, 59, 0.72); border: 1.5px solid #334155; border-right: 5px solid #3b82f6; border-radius: 8px; padding: 7px 12px; margin: 4px 0 8px 0; line-height: 1.45;" dir="rtl">
                <div style="font-weight: 800; font-size: 0.90rem; color: #60a5fa; margin-bottom: 3px;">
                    📐 ملخص الكميات الهندسية المعتمدة للأعمال الإنشائية:
                </div>
                <div style="color: #f1f5f9; font-size: 0.84rem; display: flex; flex-wrap: nowrap; align-items: center; justify-content: space-between; gap: 6px 8px; overflow-x: auto; white-space: nowrap;">
                    <span><b style="font-size: 1.15rem; color: #38bdf8; line-height: 1; vertical-align: middle;">•</b> <b>مسطح المبنى:</b> {_bldg_area_v:,.2f} م²</span>
                    <span style="color: #64748b;">│</span>
                    <span><b style="font-size: 1.15rem; color: #38bdf8; line-height: 1; vertical-align: middle;">•</b> <b>الحفر والردم:</b> {_exc_bf_v:,.2f} م³</span>
                    <span style="color: #64748b;">│</span>
                    <span><b style="font-size: 1.15rem; color: #38bdf8; line-height: 1; vertical-align: middle;">•</b> <b>الخرسانة العادية:</b> {_pc_tot_v:,.2f} م³</span>
                    <span style="color: #64748b;">│</span>
                    <span><b style="font-size: 1.15rem; color: #38bdf8; line-height: 1; vertical-align: middle;">•</b> <b>الخرسانة المسلحة:</b> {_rc_tot_v:,.2f} م³</span>
                    <span style="color: #64748b;">│</span>
                    <span><b style="font-size: 1.15rem; color: #38bdf8; line-height: 1; vertical-align: middle;">•</b> <b>حديد التسليح:</b> {_steel_v:,.2f} طن</span>
                    <span style="color: #64748b;">│</span>
                    <span><b style="font-size: 1.15rem; color: #38bdf8; line-height: 1; vertical-align: middle;">•</b> <b>عزل الرطوبة:</b> {_damp_v:,.2f} م²</span>
                </div>
            </div>
            """,
            unsafe_allow_html=True,
        )

        # ── Quantity Increase Factor Bar (Preserved for Module 1 Live Structural Calculations) ──
        st.markdown(
            """
            <style>
            div[data-testid="stHorizontalBlock"]:has(div[class*="w_cw_qty_factor"]) {
                background: linear-gradient(135deg, #180828 0%, #311042 35%, #581c87 70%, #1e0933 100%) !important;
                border: 1.5px solid #c084fc !important;
                border-right: 6px solid #a855f7 !important;
                border-radius: 10px !important;
                padding: 6px 16px !important;
                margin: 4px 0 8px 0 !important;
                display: flex !important;
                flex-direction: row !important;
                flex-wrap: nowrap !important;
                align-items: center !important;
                justify-content: center !important;
                gap: 12px !important;
                direction: rtl !important;
                min-height: 40px !important;
            }
            div[data-testid="stHorizontalBlock"]:has(div[class*="w_cw_qty_factor"]) > div[data-testid="stColumn"]:first-child {
                flex: 0 0 auto !important;
                width: auto !important;
                min-width: unset !important;
            }
            div[data-testid="stHorizontalBlock"]:has(div[class*="w_cw_qty_factor"]) > div[data-testid="stColumn"]:last-child {
                flex: 0 0 135px !important;
                width: 135px !important;
                min-width: 125px !important;
                max-width: 150px !important;
            }
            div[class*="w_cw_qty_factor"] label,
            div[class*="w_cw_qty_factor"] [data-testid="stWidgetLabel"] {
                display: none !important;
            }
            div[class*="w_cw_qty_factor"] div[data-testid="stNumberInputContainer"] {
                background: #120624 !important;
                border: 1.5px solid #c084fc !important;
                border-radius: 8px !important;
                height: 34px !important;
            }
            div[class*="w_cw_qty_factor"] input {
                color: #f5f3ff !important;
                -webkit-text-fill-color: #f5f3ff !important;
                font-size: 1.08rem !important;
                font-weight: 900 !important;
                text-align: center !important;
            }
            </style>
            """,
            unsafe_allow_html=True,
        )

        def _sync_cw_qty_factor():
            _v_qf = float(st.session_state.get(qf_key, 1.20))
            S.cfg_set(f"{prefix}cw_qty_factor", _v_qf)
            S.cfg_set("cw_qty_factor", _v_qf)
            S.save_settings()
            st.session_state.pop(f"{prefix}_cached_report_html", None)
            st.session_state.pop(f"{prefix}_last_concise_pdf_bytes", None)

        if qf_key not in st.session_state:
            st.session_state[qf_key] = saved_qty_factor
        else:
            saved_qty_factor = float(st.session_state[qf_key])

        c_qf_lbl, c_qf_inp = st.columns([1, 1], gap="small")
        with c_qf_lbl:
            st.markdown(
                '<div dir="rtl" style="display:flex;align-items:center;justify-content:center;height:100%;'
                'font-size:1.02rem;font-weight:900;color:#ffffff;white-space:nowrap;">'
                '✨ معامل زيادة للكميات التي تم حسابها:</div>',
                unsafe_allow_html=True,
            )
        with c_qf_inp:
            cw_qty_factor = st.number_input(
                "معامل زيادة للكميات",
                min_value=0.10,
                max_value=5.00,
                value=saved_qty_factor,
                step=0.05,
                format="%.2f",
                key=qf_key,
                on_change=_sync_cw_qty_factor,
                label_visibility="collapsed",
            )
        if abs(cw_qty_factor - float(S.cfg_val(f"{prefix}cw_qty_factor", S.cfg_val("cw_qty_factor", 1.20)))) > 1e-4:
            S.cfg_set(f"{prefix}cw_qty_factor", cw_qty_factor)
            S.cfg_set("cw_qty_factor", cw_qty_factor)
            S.save_settings()

        # ── Build Active SA-# & SM-# Rows + Variance Summary ──
        deleted_codes = _get_mod1_deleted_boq_codes()
        deleted_set = set(deleted_codes)
        selected_sm_codes = _get_mod1_selected_sm_codes(valid_sm_codes=set(db_sm_map.keys()))
        sm_qtys_map = _get_mod1_sm_quantities()
        proj_rates = _get_mod1_project_rates(db_all_map, seed_from_db=True)

        active_entries: List[Dict[str, Any]] = []
        var_above_cnt = 0
        var_below_cnt = 0
        grand_total_cost = 0.0

        # 1) Core Structural Basic Items (SA-1, SA-2, ...) — sourced exclusively from data/boq_templates_master.json
        from utils.boq_master import get_master_basic_items as _get_m1_master_basic_sa

        master_basic_sa = _get_m1_master_basic_sa("structural")
        spec_by_code: Dict[str, Dict[str, Any]] = {
            str(s.get("sa_code") or "").strip().upper(): s
            for s in (core_sa_specs or [])
            if isinstance(s, dict) and str(s.get("sa_code") or "").strip()
        }

        for db_it in master_basic_sa:
            sa_code = str(db_it.get("code") or "").strip().upper()
            if not sa_code or sa_code in deleted_set:
                continue
            slot_code = str(db_it.get("canonical_slot") or sa_code).strip().upper()
            spec = spec_by_code.get(slot_code) or spec_by_code.get(sa_code) or {}
            db_rate = round(float(db_it.get("unit_rate", db_it.get("unit_price", 0.0)) or 0.0), 2)
            proj_rate = round(float(proj_rates.get(sa_code, proj_rates.get(slot_code, db_rate)) or 0.0), 2)
            item_type = str(db_it.get("item_type") or "أساسي إنشاءات").strip()
            category = str(db_it.get("name") or db_it.get("category") or "").strip()
            desc = str(db_it.get("description") or "").strip()
            unit = str(db_it.get("unit") or "").strip()
            net_qty = float(spec.get("net_qty", 0.0) or 0.0)
            tot_qty = round(net_qty * cw_qty_factor, 2)
            tot_cost = round(tot_qty * proj_rate, 2)
            grand_total_cost += tot_cost

            diff = round(proj_rate - db_rate, 2)
            if abs(diff) <= 0.009:
                v_status, v_label = "neutral", "⚪ مطابق"
            elif diff > 0:
                v_status, v_label = "above", f"🔴 أعلى (+{diff:,.2f})"
                var_above_cnt += 1
            else:
                v_status, v_label = "below", f"🟢 أقل ({diff:,.2f})"
                var_below_cnt += 1

            item_key = str(spec.get("item_key") or f"item_{sa_code.lower()}").strip()
            auto_idx = int(spec.get("auto_idx", 0) or 0)
            details_txt = str(spec.get("details") or "").strip()

            active_entries.append({
                "db_code": sa_code,
                "item_type": item_type,
                "category": category,
                "desc": desc,
                "unit": unit,
                "net_qty": net_qty,
                "tot_qty": tot_qty,
                "uprice": proj_rate,
                "db_rate": db_rate,
                "tot_cost": tot_cost,
                "var_status": v_status,
                "var_label": v_label,
                "is_manual": False,
                "item_key": item_key,
                "auto_idx": auto_idx,
                "details": details_txt,
                "legacy_name": f"{sa_code} - {category}" if category else sa_code,
            })

        # 2) Additional Structural SM-#
        for sm_code in _sort_boq_codes_naturally(selected_sm_codes):
            if sm_code in deleted_set or sm_code not in db_sm_map:
                continue
            db_it = db_sm_map[sm_code]
            db_rate = round(float(db_it.get("unit_price", 0.0) or 0.0), 2)
            proj_rate = round(float(proj_rates.get(sm_code, db_rate) or 0.0), 2)
            item_type = str(db_it.get("item_type") or "إضافي إنشاءات").strip()
            category = str(db_it.get("category") or "بند إنشائي إضافي").strip()
            desc = str(db_it.get("description") or category).strip()
            unit = str(db_it.get("unit") or "m³").strip()
            tot_qty = round(float(sm_qtys_map.get(sm_code, 0.0) or 0.0), 2)
            net_qty = round(tot_qty / cw_qty_factor, 4) if cw_qty_factor > 0 else tot_qty
            tot_cost = round(tot_qty * proj_rate, 2)
            grand_total_cost += tot_cost

            diff = round(proj_rate - db_rate, 2)
            if abs(diff) <= 0.009:
                v_status, v_label = "neutral", "⚪ مطابق"
            elif diff > 0:
                v_status, v_label = "above", f"🔴 أعلى (+{diff:,.2f})"
                var_above_cnt += 1
            else:
                v_status, v_label = "below", f"🟢 أقل ({diff:,.2f})"
                var_below_cnt += 1

            active_entries.append({
                "db_code": sm_code,
                "item_type": item_type,
                "category": category,
                "desc": desc,
                "unit": unit,
                "net_qty": net_qty,
                "tot_qty": tot_qty,
                "uprice": proj_rate,
                "db_rate": db_rate,
                "tot_cost": tot_cost,
                "var_status": v_status,
                "var_label": v_label,
                "is_manual": True,
                "item_key": f"manual_{sm_code}",
                "auto_idx": 0,
                "details": f"بند إنشائي إضافي من قاعدة البيانات ({sm_code})",
                "legacy_name": category,
            })

        # ── Project Rate Variance Summary Bar ──
        if var_above_cnt > 0 and var_below_cnt > 0:
            _var_summary_text = f"🔴 {var_above_cnt} بنود أعلى من القاعدة | 🟢 {var_below_cnt} بنود أقل من القاعدة"
            _var_summary_cls = "boq-var-summary-active"
        elif var_above_cnt > 0:
            _var_summary_text = f"🔴 {var_above_cnt} بنود أعلى من القاعدة"
            _var_summary_cls = "boq-var-summary-above"
        elif var_below_cnt > 0:
            _var_summary_text = f"🟢 {var_below_cnt} بنود أقل من القاعدة"
            _var_summary_cls = "boq-var-summary-below"
        else:
            _var_summary_text = "⚪ جميع الأسعار مطابقة للقاعدة"
            _var_summary_cls = "boq-var-summary-neutral"

        # ── 2. Top Add-Item Control Bar Above the Integrated BOQ Table (Prompts #9 & #10) ──
        _avail_sm_items = [
            it for it in db_sm_list
            if str(it.get("code") or "").strip().upper() not in set(selected_sm_codes)
            and str(it.get("code") or "").strip().upper() not in deleted_set
        ]
        st.markdown(
            f"""
            <style>
            div[class*="st-key-{prefix}m1_add_sm_item_sel"] label,
            div[class*="st-key-{prefix}m1_add_sm_item_sel"] label p {{
                color: #93c5fd !important;
                font-weight: 900 !important;
                font-size: 0.92rem !important;
            }}
            div[class*="st-key-{prefix}m1_add_sm_item_btn"] button:not(:disabled) {{
                background: #16a34a !important;
                background-color: #16a34a !important;
                color: #ffffff !important;
                border: 1.5px solid #4ade80 !important;
                border-radius: 8px !important;
                font-weight: 900 !important;
                font-size: 0.88rem !important;
                min-height: 40px !important;
                box-shadow: 0 3px 12px rgba(22, 163, 74, 0.40) !important;
                cursor: pointer !important;
                transition: all 0.18s ease !important;
            }}
            div[class*="st-key-{prefix}m1_add_sm_item_btn"] button:not(:disabled):hover {{
                background: #15803d !important;
                border-color: #86efac !important;
                transform: translateY(-1px) !important;
            }}
            div[class*="st-key-{prefix}m1_add_sm_item_btn"] button:not(:disabled) * {{
                color: #ffffff !important;
                font-weight: 900 !important;
            }}
            div[class*="st-key-{prefix}m1_add_sm_item_btn"] button:disabled {{
                background: #475569 !important;
                background-color: #475569 !important;
                border: 1.5px solid #64748b !important;
                color: #cbd5e1 !important;
                opacity: 0.75 !important;
                border-radius: 8px !important;
                min-height: 40px !important;
                cursor: not-allowed !important;
            }}
            div[class*="st-key-{prefix}m1_add_sm_item_btn"] button:disabled * {{
                color: #cbd5e1 !important;
                font-weight: 800 !important;
            }}
            </style>
            """,
            unsafe_allow_html=True,
        )

        if _avail_sm_items:
            _SM_PLACEHOLDER = "لم يتم اختيار بند إنشائي إضافي"
            _sm_opt_labels = [_SM_PLACEHOLDER]
            _sm_label_to_code: Dict[str, str] = {}
            for _sm_it in _avail_sm_items:
                _c = str(_sm_it.get("code") or "").strip().upper()
                _cat = str(_sm_it.get("category") or "بند إنشائي إضافي").strip()
                _dsc = str(_sm_it.get("description") or "").strip()
                _sh = (_dsc[:65] + "…") if len(_dsc) > 65 else _dsc
                _lbl = f"{_c} | {_cat} — {_sh}" if _sh else f"{_c} | {_cat}"
                _sm_opt_labels.append(_lbl)
                _sm_label_to_code[_lbl] = _c

            _sm_sel_ver = int(st.session_state.get("mod1_add_sm_select_ver", 0) or 0)
            _sm_c1, _sm_c2 = st.columns([4, 1.4], gap="small", vertical_alignment="bottom")
            with _sm_c1:
                _chosen_sm_lbl = st.selectbox(
                    "اختر بند إنشائي إضافي لإضافته إلى الجدول:",
                    options=_sm_opt_labels,
                    index=0,
                    key=f"{prefix}m1_add_sm_item_sel_{_sm_sel_ver}",
                )
            _is_sm_selected = (_chosen_sm_lbl != _SM_PLACEHOLDER) and (_chosen_sm_lbl in _sm_label_to_code)
            with _sm_c2:
                if st.button(
                    "➕ إضافة البند المحدد للجدول",
                    key=f"{prefix}m1_add_sm_item_btn",
                    use_container_width=True,
                    disabled=(not _is_sm_selected),
                ):
                    _add_code = _sm_label_to_code.get(_chosen_sm_lbl, "")
                    if _add_code and _add_code.startswith("SM-"):
                        _cur_sel = list(selected_sm_codes)
                        if _add_code not in _cur_sel:
                            _cur_sel.append(_add_code)
                        _cur_qtys = dict(sm_qtys_map)
                        _cur_qtys.setdefault(_add_code, 0.0)
                        _cur_pr = _get_mod1_project_rates(db_all_map, seed_from_db=True)
                        if _add_code not in _cur_pr and _add_code in db_sm_map:
                            _cur_pr[_add_code] = round(float(db_sm_map[_add_code].get("unit_price", 0.0) or 0.0), 2)
                            _persist_mod1_project_rates(_cur_pr)
                        _persist_mod1_sm_state(_cur_sel, _cur_qtys)
                        st.session_state["mod1_add_sm_select_ver"] = _sm_sel_ver + 1
                        st.session_state["mod1_output_editor_ver"] = int(st.session_state.get("mod1_output_editor_ver", 0) or 0) + 1
                        st.session_state["mod1_restore_green_banner_msg"] = f"✅ تم إضافة البند الإنشائي [{_add_code}] إلى جدول المشروع بنجاح"
                        st.rerun()
        else:
            _no_sm_msg = (
                "✅ تم إضافة جميع بنود الأعمال الإنشائية الإضافية (SM-#) المتاحة في قاعدة البيانات إلى الجدول."
                if db_sm_list
                else "ℹ️ لا توجد بنود أعمال إنشائية إضافية (SM-#) مسجلة حالياً في قاعدة البيانات المركزية — يمكنك إضافتها من جدول قاعدة البيانات أعلاه."
            )
            st.markdown(
                f"<div dir='rtl' style='background:rgba(15,23,42,0.70); border:1px solid rgba(56,189,248,0.35); "
                f"border-radius:8px; padding:7px 14px; color:#bae6fd; font-size:0.86rem; font-weight:700; margin-bottom:6px;'>"
                f"{_no_sm_msg}</div>",
                unsafe_allow_html=True,
            )

        # ── 3. Build Integrated BOQ Table HTML (Exact Module 15 Navy/Slate-Teal + Emerald/Gold Total + Royal-Purple Scrollbar) ──
        tbody_rows_html: List[str] = []
        for r_idx, row in enumerate(active_entries):
            row_cls = "boq-row boq-even-row" if r_idx % 2 == 0 else "boq-row boq-odd-row"
            code_esc = _html_mod.escape(row["db_code"])
            type_esc = _html_mod.escape(row["item_type"])
            cat_esc = _html_mod.escape(row["category"])
            desc_esc = _html_mod.escape(row["desc"])
            unit_esc = _html_mod.escape(row["unit"])
            tcost_esc = f"{row['tot_cost']:,.2f}"
            v_lbl_esc = _html_mod.escape(row["var_label"])
            v_cls = (
                "var-pill-above" if row["var_status"] == "above"
                else ("var-pill-below" if row["var_status"] == "below" else "var-pill-neutral")
            )
            v_title = _html_mod.escape(f"سعر القاعدة المرجعي في قاعدة البيانات: {row['db_rate']:,.2f} ج.م")
            code_chip_cls = "m1-code-chip m1-code-sm" if row["is_manual"] else "m1-code-chip m1-code-sa"
            type_pill_cls = "m1-type-pill m1-type-sm" if row["is_manual"] else "m1-type-pill m1-type-sa"

            if row["is_manual"]:
                qty_cell_html = (
                    f'<div class="cell-center-wrap" dir="ltr">'
                    f'<input type="text" inputmode="decimal" class="boq-qty-input" '
                    f'value="{row["tot_qty"]:.2f}" data-sm-code="{code_esc}" data-last-synced="{row["tot_qty"]:.2f}" '
                    f'title="أدخل الكمية اليدوية للبند الإنشائي الإضافي {code_esc}" />'
                    f'</div>'
                )
            else:
                qty_cell_html = (
                    f'<div class="cell-center-wrap boq-locked-qty" dir="ltr" '
                    f'title="كمية محسوبة تلقائياً من المحرك الإنشائي (× {cw_qty_factor:.2f})">{row["tot_qty"]:,.2f}</div>'
                )

            uprice_cell_html = (
                f'<div class="cell-center-wrap" dir="ltr">'
                f'<input type="text" inputmode="decimal" class="boq-uprice-input" '
                f'value="{row["uprice"]:.2f}" data-db-code="{code_esc}" data-db-rate="{row["db_rate"]:.2f}" '
                f'data-tot-qty="{row["tot_qty"]:.4f}" data-last-synced="{row["uprice"]:.2f}" '
                f'title="تعديل فئة السعر لهذا المشروع فقط (لا يغيّر قاعدة البيانات المركزية)" />'
                f'</div>'
            )

            tbody_rows_html.append(
                f"""
                <tr class="{row_cls}" data-row-idx="{r_idx}" data-db-code="{code_esc}" data-is-sm="{'1' if row['is_manual'] else '0'}">
                    <td class="boq-td cell-del-action">
                        <div class="cell-center-wrap">
                            <button type="button" class="boq-del-row-btn boq-del-x-btn"
                                data-code="{code_esc}" data-type="{type_esc}" data-desc="{desc_esc}"
                                title="حذف البند {code_esc} من جدول المشروع (قابل للاستعادة من قائمة المحذوفات)">❌</button>
                        </div>
                    </td>
                    <td class="boq-td cell-code"><div class="cell-center-wrap"><span class="{code_chip_cls}" dir="ltr">{code_esc}</span></div></td>
                    <td class="boq-td cell-type"><div class="cell-center-wrap"><span class="{type_pill_cls}">{type_esc}</span></div></td>
                    <td class="boq-td cell-category"><div class="cell-cat-wrap" dir="auto">{cat_esc}</div></td>
                    <td class="boq-td cell-desc"><div class="desc-readonly" dir="auto">{desc_esc}</div></td>
                    <td class="boq-td cell-unit"><div class="cell-center-wrap">{unit_esc}</div></td>
                    <td class="boq-td cell-qty">{qty_cell_html}</td>
                    <td class="boq-td cell-uprice">{uprice_cell_html}</td>
                    <td class="boq-td cell-variance"><div class="cell-center-wrap"><span class="boq-var-pill {v_cls}" title="{v_title}">{v_lbl_esc}</span></div></td>
                    <td class="boq-td cell-tcost"><div class="cell-center-wrap boq-tcost-val" dir="ltr">{tcost_esc}</div></td>
                </tr>
                """
            )

        # Final Vibrant Emerald & Gold Grand Total Row (Prompt #23)
        tbody_rows_html.append(
            f"""
            <tr class="boq-row boq-total-row" data-db-code="TOTAL">
                <td class="boq-td cell-del-action"><div class="cell-center-wrap" style="font-size:16px;">💰</div></td>
                <td class="boq-td" colspan="4" style="padding:10px 14px;">
                    <span class="item-name-txt boq-total-label">إجمالي تكلفة الأعمال الإنشائية</span>
                </td>
                <td class="boq-td cell-unit"><div class="cell-center-wrap">ج.م</div></td>
                <td class="boq-td cell-qty"><div class="cell-center-wrap">—</div></td>
                <td class="boq-td cell-uprice"><div class="cell-center-wrap">—</div></td>
                <td class="boq-td cell-variance"><div class="cell-center-wrap">—</div></td>
                <td class="boq-td cell-tcost"><div class="cell-center-wrap boq-tcost-val" dir="ltr">{grand_total_cost:,.2f}</div></td>
            </tr>
            """
        )

        _ed_ver = int(st.session_state.get("mod1_output_editor_ver", 0) or 0)
        _bridge_aria_js = json.dumps(_bridge_aria, ensure_ascii=False)
        _var_summary_esc = _html_mod.escape(_var_summary_text)
        _tbody_joined = "\n".join(tbody_rows_html)

        mod1_boq_html = f"""<!DOCTYPE html>
<html lang="ar" dir="rtl">
<head>
<!-- mod1_boq_ver: {_ed_ver} -->
<meta charset="utf-8">
<style>
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  body, html {{
    width: 100% !important; max-width: 100% !important; background: transparent;
    font-family: 'Segoe UI', 'Cairo', Tahoma, Geneva, Verdana, sans-serif;
    color: #f8fafc; direction: rtl; overflow-x: hidden !important;
  }}
  #mod1-boq-root-container {{
    box-sizing: border-box !important; width: 100% !important; max-width: 100% !important;
    margin-left: 0 !important; margin-right: 0 !important;
    padding: 2px 0 8px 0; direction: rtl; overflow-x: hidden !important;
  }}
  .boq-top-banner {{
    box-sizing: border-box !important; width: 100% !important; max-width: 100% !important;
    margin-left: 0 !important; margin-right: 0 !important;
    background: linear-gradient(90deg, #0f172a 0%, #1e3a5f 100%);
    border: 2px solid #0d9488;
    border-right: 6px solid #14b8a6;
    border-bottom: 2px solid #0d9488;
    border-radius: 10px;
    padding: 7px 14px;
    margin-bottom: 8px;
    box-shadow: 0 4px 16px rgba(13, 148, 136, 0.25);
    overflow: hidden;
  }}
  .boq-top-flex {{ display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 6px 8px; width: 100%; }}
  .boq-title-group {{ display: flex; align-items: center; flex-wrap: wrap; gap: 6px 8px; min-width: 0; max-width: 100%; }}
  .boq-main-title {{ font-weight: 800; font-size: 0.76rem; color: #ffffff; text-shadow: 0 1px 2px rgba(0,0,0,0.45); white-space: normal; word-break: break-word; }}
  .boq-var-summary-badge {{ font-size: 0.62rem; font-weight: 800; padding: 2px 8px; border-radius: 999px; white-space: nowrap; direction: rtl; }}
  .boq-var-summary-active {{ background: rgba(30,41,59,0.92); border: 1px solid rgba(251,191,36,0.60); color: #fef08a; }}
  .boq-var-summary-above {{ background: rgba(220,38,38,0.22); border: 1px solid rgba(248,113,113,0.65); color: #fecaca; }}
  .boq-var-summary-below {{ background: rgba(22,163,74,0.22); border: 1px solid rgba(74,222,128,0.65); color: #bbf7d0; }}
  .boq-var-summary-neutral {{ background: rgba(100,116,139,0.22); border: 1px solid rgba(148,163,184,0.45); color: #cbd5e1; }}

  /* Right-Edge Royal-Purple Scrollbar (Prompts #22 & #24) — 100% contained inside bordered frame */
  .boq-table-wrapper {{
    box-sizing: border-box !important; width: 100% !important; max-width: 100% !important;
    margin-left: 0 !important; margin-right: 0 !important;
    max-height: 540px;
    border: 2px solid #0d9488; border-radius: 10px;
    background: #0c1929; box-shadow: 0 8px 26px rgba(15, 23, 42, 0.55);
    overflow-x: hidden !important; overflow-y: auto !important; direction: ltr; position: relative;
  }}
  .boq-table-wrapper::-webkit-scrollbar {{ width: 12px; height: 12px; }}
  .boq-table-wrapper::-webkit-scrollbar-track {{ background: rgba(124, 58, 237, 0.14); border-radius: 6px; }}
  .boq-table-wrapper::-webkit-scrollbar-thumb {{ background: #7c3aed; border-radius: 6px; border: 2px solid #ede9fe; }}
  .boq-table-wrapper::-webkit-scrollbar-thumb:hover {{ background: #6d28d9; }}

  table#m1-boq-table {{
    box-sizing: border-box !important; width: 100% !important; max-width: 100% !important;
    table-layout: fixed;
    border-collapse: collapse; border-spacing: 0; direction: rtl; background: #0c1929;
  }}
  thead.boq-thead tr.boq-header-row {{ height: 40px; }}
  th.boq-th {{
    box-sizing: border-box; position: sticky; top: 0; z-index: 35;
    padding: 5px 3px; vertical-align: middle; text-align: center;
    background: linear-gradient(180deg, #0f766e 0%, #115e59 100%) !important;
    border-bottom: 2px solid #2dd4bf; border-left: 1px solid rgba(255,255,255,0.22);
    user-select: text; overflow: hidden; word-wrap: break-word; overflow-wrap: break-word;
  }}
  th.boq-th:last-child {{ border-left: none; }}
  th.boq-th .th-main-title {{ display: block; font-size: 0.70rem; font-weight: 800 !important; color: #ffffff !important; text-shadow: 0 1px 2px rgba(0,0,0,0.45); line-height: 1.25; }}
  th.boq-th .th-sub-title {{ display: block; font-size: 0.56rem; font-weight: 700 !important; color: #ccfbf1 !important; margin-top: 1px; line-height: 1.15; }}

  tr.boq-row {{ transition: background-color 0.12s ease; min-height: 30px; }}
  tr.boq-even-row {{ background-color: #102033; }}
  tr.boq-odd-row {{ background-color: #162a42; }}
  tr.boq-row:hover:not(.boq-total-row) {{ background-color: #1e3a5f; }}
  td.boq-td {{ box-sizing: border-box; position: relative; vertical-align: middle; border-bottom: 1px solid rgba(148,163,184,0.22); border-left: 1px solid rgba(148,163,184,0.16); overflow: hidden; word-wrap: break-word; overflow-wrap: break-word; }}
  td.boq-td:last-child {{ border-left: none; }}

  .cell-center-wrap {{ display: flex; align-items: center; justify-content: center; text-align: center; width: 100%; height: 100%; padding: 3px 2px; white-space: normal; word-wrap: break-word; user-select: text; }}
  .cell-cat-wrap {{ font-size: 0.68rem; font-weight: 800; color: #f1f5f9; text-align: start; unicode-bidi: plaintext; padding: 4px 6px; line-height: 1.35; }}
  .desc-readonly {{ width: 100%; min-height: 26px; padding: 4px 6px; text-align: start; unicode-bidi: plaintext; font-size: 0.68rem; font-weight: 700; color: #f8fafc; line-height: 1.45; white-space: pre-wrap; word-wrap: break-word; }}
  td.cell-unit .cell-center-wrap {{ font-size: 0.68rem; font-weight: 700; color: #cbd5e1; }}
  td.cell-qty .boq-locked-qty {{ background: rgba(15,23,42,0.62); border: 1px solid rgba(148,163,184,0.28); border-radius: 5px; padding: 2px 6px; margin: 2px auto; width: auto; min-width: 58px; font-size: 0.68rem; font-weight: 800; color: #cbd5e1; }}
  td.cell-tcost .cell-center-wrap {{ font-size: 0.70rem; font-weight: 900; color: #34d399; text-shadow: 0 0 6px rgba(52,211,153,0.28); }}

  .boq-del-x-btn {{ display: inline-flex; align-items: center; justify-content: center; width: 26px; height: 26px; padding: 0; border-radius: 6px; border: 1px solid rgba(239,68,68,0.45); background: rgba(220,38,38,0.14); color: #ef4444; font-size: 0.85rem; cursor: pointer; transition: all 0.15s ease; }}
  .boq-del-x-btn:hover {{ background: rgba(220,38,38,0.35); border-color: #ef4444; transform: scale(1.12); }}

  .m1-code-chip {{ display: inline-block; padding: 2px 6px; border-radius: 5px; background: rgba(15,23,42,0.88); border: 1px solid rgba(45,212,191,0.65); color: #99f6e4; font-size: 0.66rem; font-weight: 900; white-space: nowrap; }}
  .m1-code-sm {{ border-color: rgba(56,189,248,0.75); color: #bae6fd; }}
  .m1-type-pill {{ display: inline-block; padding: 2px 6px; border-radius: 999px; font-size: 0.62rem; font-weight: 800; white-space: nowrap; }}
  .m1-type-sa {{ background: rgba(13,148,136,0.24); border: 1px solid rgba(45,212,191,0.55); color: #99f6e4; }}
  .m1-type-sm {{ background: rgba(2,132,199,0.24); border: 1px solid rgba(56,189,248,0.60); color: #bae6fd; }}

  .boq-qty-input {{ width: 100%; max-width: 82px; padding: 3px 5px; border-radius: 5px; border: 1.5px solid #2dd4bf; background: rgba(13,148,136,0.20); color: #ccfbf1; font-family: inherit; font-size: 0.68rem; font-weight: 800; text-align: center; direction: ltr; outline: none; }}
  .boq-qty-input:focus {{ border-color: #5eead4; background: #0f172a; color: #ffffff; box-shadow: 0 0 0 2px rgba(45,212,191,0.35); }}
  .boq-uprice-input {{ width: 100%; max-width: 92px; padding: 3px 6px; border-radius: 5px; border: 1px solid rgba(56,189,248,0.55); background: rgba(15,23,42,0.88); color: #7dd3fc; font-family: inherit; font-size: 0.68rem; font-weight: 800; text-align: center; direction: ltr; outline: none; }}
  .boq-uprice-input:focus {{ border-color: #2dd4bf; background: #0f172a; color: #ffffff; box-shadow: 0 0 0 2px rgba(45,212,191,0.35); }}

  .boq-var-pill {{ display: inline-flex; align-items: center; justify-content: center; padding: 2px 7px; border-radius: 999px; font-size: 0.62rem; font-weight: 800; white-space: nowrap; direction: rtl; }}
  .var-pill-above {{ background: rgba(220,38,38,0.20); border: 1px solid rgba(248,113,113,0.65); color: #fecaca; }}
  .var-pill-below {{ background: rgba(22,163,74,0.22); border: 1px solid rgba(74,222,128,0.65); color: #bbf7d0; }}
  .var-pill-neutral {{ background: rgba(100,116,139,0.22); border: 1px solid rgba(148,163,184,0.45); color: #cbd5e1; }}

  /* Vibrant Emerald & Gold Grand Total Row (Prompt #23) — flush with table & frame width */
  tr.boq-total-row {{
    box-sizing: border-box !important;
    width: 100% !important;
    max-width: 100% !important;
    background: linear-gradient(90deg, #065f46 0%, #047857 50%, #059669 100%) !important;
    border-top: 3px solid #f59e0b !important;
    border-bottom: 3px solid #f59e0b !important;
    box-shadow: 0 4px 14px rgba(5, 150, 105, 0.28) !important;
  }}
  tr.boq-total-row td.boq-td {{
    box-sizing: border-box !important;
    max-width: 100% !important;
    overflow: hidden !important;
    background: transparent !important;
    border-top: 3px solid #f59e0b !important;
    border-bottom: 3px solid #f59e0b !important;
    border-left: 1px solid rgba(255, 255, 255, 0.20) !important;
    padding-top: 10px !important;
    padding-bottom: 10px !important;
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
    font-size: 13.5px !important; font-weight: 800 !important; color: #ecfdf5 !important;
  }}
  tr.boq-total-row td.cell-tcost .cell-center-wrap,
  tr.boq-total-row .boq-tcost-val {{
    font-size: clamp(14px, 1.35vw, 18px) !important; font-weight: 900 !important; color: #fde047 !important;
    text-shadow: 0 1px 2px rgba(0, 0, 0, 0.35); white-space: nowrap;
  }}
</style>
</head>
<body>
<div id="mod1-boq-root-container" class="mod1-integrated-boq-wrapper" dir="rtl">
    <div class="boq-top-banner">
        <div class="boq-top-flex">
            <div class="boq-title-group">
                <span class="boq-main-title">📋 الجدول المجمع للحصر وتكلفة البنود (SA-# أساسي + SM-# إضافي من قاعدة البيانات):</span>
                <span id="mod1-variance-summary-badge" class="boq-var-summary-badge {_var_summary_cls}">{_var_summary_esc}</span>
            </div>
        </div>
    </div>
    <div class="boq-table-wrapper" id="mod1-boq-table-wrapper">
        <table id="m1-boq-table" dir="rtl">
            <colgroup>
                <col style="width: 3.5%;">
                <col style="width: 6.0%;">
                <col style="width: 8.0%;">
                <col style="width: 11.0%;">
                <col style="width: 27.0%;">
                <col style="width: 5.5%;">
                <col style="width: 8.0%;">
                <col style="width: 9.5%;">
                <col style="width: 10.5%;">
                <col style="width: 11.0%;">
            </colgroup>
            <thead class="boq-thead">
                <tr class="boq-header-row">
                    <th class="boq-th"><span class="th-main-title">حذف</span></th>
                    <th class="boq-th"><span class="th-main-title">كود البند</span><span class="th-sub-title">(SA / SM)</span></th>
                    <th class="boq-th"><span class="th-main-title">نوع البند</span><span class="th-sub-title">(النوع)</span></th>
                    <th class="boq-th"><span class="th-main-title">اسم البند</span><span class="th-sub-title">(Item Name)</span></th>
                    <th class="boq-th"><span class="th-main-title">توصيف البند الهندسي</span><span class="th-sub-title">(Description)</span></th>
                    <th class="boq-th"><span class="th-main-title">وحدة القياس</span><span class="th-sub-title">(Unit)</span></th>
                    <th class="boq-th"><span class="th-main-title">الكمية</span><span class="th-sub-title">(Qty)</span></th>
                    <th class="boq-th"><span class="th-main-title">فئة السعر</span><span class="th-sub-title">(ج.م)</span></th>
                    <th class="boq-th"><span class="th-main-title">مؤشر السعر</span><span class="th-sub-title">(حالة السعر)</span></th>
                    <th class="boq-th"><span class="th-main-title">الإجمالي</span><span class="th-sub-title">(ج.م)</span></th>
                </tr>
            </thead>
            <tbody>
                {_tbody_joined}
            </tbody>
        </table>
    </div>
</div>
<script>
(function() {{
    const BRIDGE_ARIA = {_bridge_aria_js};
    const rootEl = document.getElementById('mod1-boq-root-container');
    const wrapper = document.getElementById('mod1-boq-table-wrapper');

    function updateIframeHeight() {{
        try {{
            if (!rootEl || !window.frameElement) return;
            window.frameElement.style.width = '100%';
            window.frameElement.style.maxWidth = '100%';
            window.frameElement.style.boxSizing = 'border-box';
            const rect = rootEl.getBoundingClientRect();
            const contentH = Math.ceil(Math.max(rect.height || 0, rootEl.scrollHeight || 0, rootEl.offsetHeight || 0));
            if (contentH < 150) return;
            const h = contentH + 8;
            window.frameElement.style.height = h + 'px';
            window.frameElement.style.minHeight = h + 'px';
            window.frameElement.style.maxHeight = h + 'px';
            window.frameElement.setAttribute('height', String(h));

            // Keep parent Streamlit iframe wrappers synchronized so the bottom scrollbar/Grand Total row is NEVER clipped
            let p = window.frameElement.parentElement;
            let depth = 0;
            while (p && depth < 5) {{
                const testId = (p.getAttribute && p.getAttribute('data-testid')) || '';
                const cls = (typeof p.className === 'string') ? p.className : '';
                if (
                    testId === 'stVerticalBlock' ||
                    testId === 'stVerticalBlockBorderWrapper' ||
                    testId === 'stExpander' ||
                    testId === 'stExpanderDetails' ||
                    testId === 'stColumn' ||
                    testId === 'stMainBlockContainer' ||
                    cls.indexOf('stExpander') !== -1 ||
                    p.tagName === 'DETAILS' ||
                    p.tagName === 'SECTION' ||
                    p.tagName === 'MAIN' ||
                    p.tagName === 'BODY'
                ) {{
                    break;
                }}
                p.style.height = h + 'px';
                p.style.minHeight = h + 'px';
                p.style.maxHeight = h + 'px';
                p = p.parentElement;
                depth++;
            }}
        }} catch (e) {{}}
    }}

    function sendToBridge(payload) {{
        try {{
            const pDoc = window.parent.document;
            const inp = pDoc.querySelector('input[aria-label="' + BRIDGE_ARIA + '"]');
            if (!inp) return;
            const setter = Object.getOwnPropertyDescriptor(window.parent.HTMLInputElement.prototype, 'value').set;
            setter.call(inp, JSON.stringify(payload));
            inp.dispatchEvent(new Event('input', {{ bubbles: true }}));
            inp.dispatchEvent(new Event('change', {{ bubbles: true }}));
            inp.dispatchEvent(new KeyboardEvent('keydown', {{ key: 'Enter', code: 'Enter', keyCode: 13, which: 13, bubbles: true }}));
        }} catch (e) {{}}
    }}

    function recalcGrandTotalLive() {{
        let grand = 0;
        document.querySelectorAll('tr.boq-row:not(.boq-total-row)').forEach(function(tr) {{
            const tcEl = tr.querySelector('.boq-tcost-val');
            if (!tcEl) return;
            const num = parseFloat(String(tcEl.textContent || '0').replace(/,/g, '')) || 0;
            grand += num;
        }});
        const totEl = document.querySelector('tr.boq-total-row .boq-tcost-val');
        if (totEl) totEl.textContent = grand.toLocaleString('en-US', {{ minimumFractionDigits: 2, maximumFractionDigits: 2 }});
    }}

    // Per-row delete buttons ❌
    document.querySelectorAll('.boq-del-row-btn').forEach(function(btn) {{
        btn.addEventListener('click', function(ev) {{
            ev.preventDefault();
            ev.stopPropagation();
            const code = btn.getAttribute('data-code') || '';
            if (!code) return;
            sendToBridge({{
                action: 'request_mod1_delete_boq_row',
                code: code,
                type: btn.getAttribute('data-type') || '',
                desc: btn.getAttribute('data-desc') || '',
                ts: Date.now()
            }});
        }});
    }});

    // Editable SM-# quantity inputs
    document.querySelectorAll('.boq-qty-input').forEach(function(inp) {{
        function commitQty() {{
            const code = inp.getAttribute('data-sm-code') || '';
            const val = Math.max(0, parseFloat(String(inp.value || '0').replace(/,/g, '')) || 0);
            inp.value = val.toFixed(2);
            const tr = inp.closest('tr');
            if (tr) {{
                const upInp = tr.querySelector('.boq-uprice-input');
                const up = upInp ? (parseFloat(String(upInp.value || '0').replace(/,/g, '')) || 0) : 0;
                if (upInp) upInp.setAttribute('data-tot-qty', val.toFixed(4));
                const tcEl = tr.querySelector('.boq-tcost-val');
                if (tcEl) tcEl.textContent = (val * up).toLocaleString('en-US', {{ minimumFractionDigits: 2, maximumFractionDigits: 2 }});
                recalcGrandTotalLive();
            }}
            const last = inp.getAttribute('data-last-synced') || '';
            if (last !== val.toFixed(2)) {{
                inp.setAttribute('data-last-synced', val.toFixed(2));
                const qObj = {{}};
                qObj[code] = val;
                sendToBridge({{ action: 'update_mod1_sm_quantities', quantities: qObj, ts: Date.now() }});
            }}
        }}
        inp.addEventListener('keydown', function(e) {{ if (e.key === 'Enter') {{ e.preventDefault(); inp.blur(); }} }});
        inp.addEventListener('blur', commitQty);
    }});

    // Project-isolated unit price inputs
    document.querySelectorAll('.boq-uprice-input').forEach(function(inp) {{
        function commitRate() {{
            const code = inp.getAttribute('data-db-code') || '';
            const val = Math.max(0, parseFloat(String(inp.value || '0').replace(/,/g, '')) || 0);
            inp.value = val.toFixed(2);
            const qty = parseFloat(inp.getAttribute('data-tot-qty') || '0') || 0;
            const tr = inp.closest('tr');
            if (tr) {{
                const tcEl = tr.querySelector('.boq-tcost-val');
                if (tcEl) tcEl.textContent = (qty * val).toLocaleString('en-US', {{ minimumFractionDigits: 2, maximumFractionDigits: 2 }});
                recalcGrandTotalLive();
            }}
            const last = inp.getAttribute('data-last-synced') || '';
            if (last !== val.toFixed(2)) {{
                inp.setAttribute('data-last-synced', val.toFixed(2));
                const rObj = {{}};
                rObj[code] = val;
                sendToBridge({{ action: 'update_mod1_project_rates', rates: rObj, ts: Date.now() }});
            }}
        }}
        inp.addEventListener('keydown', function(e) {{ if (e.key === 'Enter') {{ e.preventDefault(); inp.blur(); }} }});
        inp.addEventListener('blur', commitRate);
    }});

    // Expose scroll API for boundary-clamped margin arrows ⬆️ & ⬇️
    try {{
        const pWin = window.parent || window;
        pWin.__m1BoqScrollApi = {{
            getFrameElement: function() {{ return window.frameElement || null; }},
            getScroller: function() {{ return wrapper || document.getElementById('mod1-boq-table-wrapper') || null; }},
            scrollToTop: function() {{
                const sc = wrapper || document.getElementById('mod1-boq-table-wrapper');
                if (sc) {{
                    try {{ sc.scrollTo({{ top: 0, behavior: 'smooth' }}); }} catch (e) {{ sc.scrollTop = 0; }}
                    setTimeout(function() {{ sc.scrollTop = 0; }}, 180);
                }}
            }},
            scrollToBottom: function() {{
                const sc = wrapper || document.getElementById('mod1-boq-table-wrapper');
                if (sc) {{
                    const d = sc.scrollHeight;
                    try {{ sc.scrollTo({{ top: d, behavior: 'smooth' }}); }} catch (e) {{ sc.scrollTop = d; }}
                    setTimeout(function() {{
                        sc.scrollTop = sc.scrollHeight;
                        const totRow = document.querySelector('tr.boq-total-row');
                        if (totRow && typeof totRow.scrollIntoView === 'function') {{
                            try {{ totRow.scrollIntoView({{ block: 'end', behavior: 'smooth' }}); }} catch (e2) {{}}
                        }}
                    }}, 180);
                }}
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

        # ── Top Boundary Anchor + Strict Bordered Frame Containment & Right-Edge Royal-Purple Scrollbar CSS ──
        st.markdown(
            """
            <style>
            div[data-testid="stElementContainer"]:has(#mod1-integrated-boq-top-anchor),
            div[data-testid="stElementContainer"]:has(#mod1-integrated-boq-bottom-anchor),
            div[data-testid="element-container"]:has(#mod1-integrated-boq-top-anchor),
            div[data-testid="element-container"]:has(#mod1-integrated-boq-bottom-anchor) {
                height: 0 !important; min-height: 0 !important; margin: 0 !important;
                padding: 0 !important; overflow: hidden !important; line-height: 0 !important;
            }
            div[class*="m1_boq_outputs_expander"],
            div[class*="m1_boq_outputs_expander"] > details,
            div[class*="m1_boq_table_wrap"],
            div[class*="m1_boq_table_wrap"] > div,
            div[class*="m1_boq_table_wrap"] iframe,
            #mod1-integrated-boq-wrapper {
                box-sizing: border-box !important;
                width: 100% !important;
                max-width: 100% !important;
                margin-left: 0 !important;
                margin-right: 0 !important;
                overflow-x: hidden !important;
            }
            #mod1-integrated-boq-wrapper [data-testid="stDataFrameResizable"],
            #mod1-integrated-boq-wrapper .dvn-scroller,
            div[class*="m1_boq_table_wrap"] [data-testid="stDataFrameResizable"],
            div[class*="m1_boq_table_wrap"] .dvn-scroller {
                direction: ltr !important;
                box-sizing: border-box !important;
                max-width: 100% !important;
            }
            #mod1-integrated-boq-wrapper [role="columnheader"],
            #mod1-integrated-boq-wrapper [role="gridcell"],
            div[class*="st-key-m1_boq_table_wrap"] [role="columnheader"],
            div[class*="st-key-m1_boq_table_wrap"] [role="gridcell"] {
                direction: rtl !important; unicode-bidi: plaintext !important;
            }
            #mod1-integrated-boq-wrapper .dvn-scroller::-webkit-scrollbar,
            div[class*="st-key-m1_boq_table_wrap"] .dvn-scroller::-webkit-scrollbar {
                width: 12px !important; height: 12px !important;
            }
            #mod1-integrated-boq-wrapper .dvn-scroller::-webkit-scrollbar-track,
            div[class*="st-key-m1_boq_table_wrap"] .dvn-scroller::-webkit-scrollbar-track {
                background-color: rgba(124, 58, 237, 0.12) !important;
            }
            #mod1-integrated-boq-wrapper .dvn-scroller::-webkit-scrollbar-thumb,
            div[class*="st-key-m1_boq_table_wrap"] .dvn-scroller::-webkit-scrollbar-thumb {
                background-color: #7c3aed !important; border-radius: 6px !important;
                border: 2px solid #ede9fe !important; background-clip: content-box !important;
            }
            #mod1-integrated-boq-wrapper .dvn-scroller::-webkit-scrollbar-thumb:hover,
            div[class*="st-key-m1_boq_table_wrap"] .dvn-scroller::-webkit-scrollbar-thumb:hover {
                background-color: #6d28d9 !important;
            }
            </style>
            <div id="mod1-integrated-boq-top-anchor" style="height:0;margin:0;padding:0;line-height:0;overflow:hidden;"></div>
            """,
            unsafe_allow_html=True,
        )

        _boq_iframe_h = min(630, max(340, 200 + len(active_entries) * 52))
        with st.container(key=f"{prefix}m1_boq_table_wrap"):
            render_html_iframe(mod1_boq_html, height=_boq_iframe_h, scrolling=False)

        st.markdown(
            '<div id="mod1-integrated-boq-bottom-anchor" style="height:0;margin:0;padding:0;line-height:0;overflow:hidden;"></div>',
            unsafe_allow_html=True,
        )

        # ── 4. Boundary-Clamped Royal-Violet Floating Margin Arrows (Prompts #22 & #24) ──
        _m1_arrows_ver = f"{_ed_ver}_{len(active_entries)}_{len(deleted_codes)}"
        components.html(
            f"""
            <!-- mod1_ver: {_m1_arrows_ver} -->
            <script>
            (function() {{
              try {{
                const pWin = window.parent || window;
                const pDoc = pWin.document || document;
                if (typeof pWin.__m1BoqArrowsCleanup === 'function') {{
                  try {{ pWin.__m1BoqArrowsCleanup(); }} catch (eC) {{}}
                }}
                const STYLE_ID = 'mod1-boq-margin-arrows-css-v1';
                if (!pDoc.getElementById(STYLE_ID)) {{
                  const stEl = pDoc.createElement('style');
                  stEl.id = STYLE_ID;
                  stEl.textContent =
                    '#mod1-boq-margin-arrows{{' +
                    'position:fixed;top:0;transform:none;z-index:9989;' +
                    'display:flex;flex-direction:column;align-items:center;gap:5px;' +
                    'background:rgba(30,17,58,0.92);padding:4px 2px;border-radius:6px;' +
                    'border:1px solid #a78bfa;box-shadow:0 4px 12px rgba(109,40,217,0.35);' +
                    'backdrop-filter:blur(5px);direction:rtl;' +
                    'opacity:0;visibility:hidden;pointer-events:none;' +
                    'transition:opacity 0.15s ease,visibility 0.15s ease;}}' +
                    '#mod1-boq-margin-arrows.mod1-arrows-visible{{' +
                    'opacity:1;visibility:visible;pointer-events:auto;}}' +
                    '#mod1-boq-margin-arrows button.mod1-boq-arrow-btn{{' +
                    'width:18px;height:28px;min-width:18px;min-height:28px;padding:0;margin:0;' +
                    'font-size:12px;font-weight:900;line-height:1;background:linear-gradient(135deg,#6d28d9 0%,#7c3aed 100%) !important;' +
                    'color:#ffffff !important;border:2px solid #ddd6fe !important;border-radius:4px;cursor:pointer;' +
                    'display:flex;align-items:center;justify-content:center;' +
                    'box-shadow:0 4px 12px rgba(109,40,217,0.35) !important;' +
                    'transition:transform 0.13s ease,background 0.13s ease,box-shadow 0.13s ease,border-color 0.13s ease;' +
                    'user-select:none;outline:none;}}' +
                    '#mod1-boq-margin-arrows button.mod1-boq-arrow-btn:hover{{' +
                    'background:linear-gradient(135deg,#5b21b6 0%,#6d28d9 100%) !important;border-color:#fde047 !important;transform:scale(1.06);}}' +
                    '#mod1-boq-margin-arrows button.mod1-boq-arrow-btn:active{{' +
                    'background:linear-gradient(135deg,#5b21b6 0%,#6d28d9 100%) !important;border-color:#fde047 !important;transform:scale(0.94);}}';
                  (pDoc.head || pDoc.documentElement).appendChild(stEl);
                }}
                // Remove any orphaned Master DB or Module 15 floating arrows before mounting Module 1's own BOQ arrows
                try {{
                  if (typeof pWin.__boqScrollCleanup === 'function') pWin.__boqScrollCleanup();
                  if (typeof pWin.__m15BoqArrowsCleanup === 'function') pWin.__m15BoqArrowsCleanup();
                }} catch (eClean) {{}}
                ['boq-margin-scroll-arrows', 'mod15-boq-margin-arrows', 'mod1-boq-margin-arrows'].forEach(function(oldId) {{
                  const elOld = pDoc.getElementById(oldId);
                  if (elOld) elOld.remove();
                }});

                const bar = pDoc.createElement('div');
                bar.id = 'mod1-boq-margin-arrows';
                bar.setAttribute('dir', 'rtl');
                bar.innerHTML =
                  '<button type="button" id="mod1-boq-up-btn" class="mod1-boq-arrow-btn" title="العودة إلى أعلى الجدول المجمع للحصر والتكلفة" aria-label="العودة إلى أعلى الجدول المجمع للحصر والتكلفة">⬆️</button>' +
                  '<button type="button" id="mod1-boq-down-btn" class="mod1-boq-arrow-btn" title="الانتقال إلى نهاية الجدول المجمع للحصر والتكلفة" aria-label="الانتقال إلى نهاية الجدول المجمع للحصر والتكلفة">⬇️</button>';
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
                  bar.classList.remove('mod1-arrows-visible');
                  bar.style.display = 'none'; bar.style.opacity = '0'; bar.style.visibility = 'hidden'; bar.style.pointerEvents = 'none';
                }}
                function showBar() {{
                  bar.style.display = 'flex';
                  bar.classList.add('mod1-arrows-visible');
                  bar.style.opacity = '1'; bar.style.visibility = 'visible'; bar.style.pointerEvents = 'auto';
                }}
                function updatePosition() {{
                  try {{
                    const topAnchor = pDoc.getElementById('mod1-integrated-boq-top-anchor');
                    const bottomAnchor = pDoc.getElementById('mod1-integrated-boq-bottom-anchor');
                    if (!topAnchor || !bottomAnchor || !pDoc.contains(topAnchor) || !pDoc.contains(bottomAnchor)) {{ hideBar(); return; }}
                    const wrapEl = pDoc.querySelector('div[class*="m1_boq_table_wrap"]');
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

                    // Position centered in the corridor between the table's right edge and the outer bordered frame (nudged leftward ~half button width, >= 3px clearance from scrollbar)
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
                    // 1. Scroll internal right-edge table scroller all the way to true top / true bottom (including Grand Total row)
                    const api = pWin.__m1BoqScrollApi;
                    if (api) {{
                      if (dir === 'up' && typeof api.scrollToTop === 'function') api.scrollToTop();
                      if (dir === 'down' && typeof api.scrollToBottom === 'function') api.scrollToBottom();
                    }}
                    const wrapEl = pDoc.querySelector('div[class*="m1_boq_table_wrap"]');
                    if (wrapEl) {{
                      const dvn = wrapEl.querySelector('.dvn-scroller');
                      if (dvn) {{
                        const dDest = (dir === 'up') ? 0 : dvn.scrollHeight;
                        try {{ dvn.scrollTo({{ top: dDest, behavior: 'smooth' }}); }} catch (eD) {{ dvn.scrollTop = dDest; }}
                        setTimeout(function() {{ dvn.scrollTop = (dir === 'up') ? 0 : dvn.scrollHeight; }}, 180);
                      }}
                    }}

                    // 2. Smoothly scroll parent main container so top/bottom anchor & Grand Total strip sit comfortably in viewport
                    const anchor = pDoc.getElementById(
                      dir === 'up' ? 'mod1-integrated-boq-top-anchor' : 'mod1-integrated-boq-bottom-anchor'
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
                const upBtn = bar.querySelector('#mod1-boq-up-btn');
                const downBtn = bar.querySelector('#mod1-boq-down-btn');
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
                const MO = pWin.MutationObserver || MutationObserver;
                const mo = new MO(scheduleUpdate);
                if (pDoc.body) mo.observe(pDoc.body, {{ childList: true, subtree: true, attributes: true, attributeFilter: ['open', 'style', 'class'] }});

                pWin.__m1BoqArrowsCleanup = function() {{
                  try {{
                    if (mainSc) mainSc.removeEventListener('scroll', scheduleUpdate);
                    pWin.removeEventListener('scroll', scheduleUpdate);
                    pWin.removeEventListener('resize', scheduleUpdate);
                    mo.disconnect();
                    const cur = pDoc.getElementById('mod1-boq-margin-arrows');
                    if (cur) cur.remove();
                  }} catch (e) {{}}
                }};
                const onM1FrameUnload = function() {{
                  try {{ if (typeof pWin.__m1BoqArrowsCleanup === 'function') pWin.__m1BoqArrowsCleanup(); }} catch (e) {{}}
                }};
                try {{ window.addEventListener('pagehide', onM1FrameUnload); }} catch (e) {{}}
                try {{ window.addEventListener('unload', onM1FrameUnload); }} catch (e) {{}}
                updatePosition();
                setTimeout(updatePosition, 120);
                setTimeout(updatePosition, 350);
              }} catch (e) {{}}
            }})();
            </script>
            """,
            height=0,
        )

        # ── 5. Unified Bottom Restoration Bar Below the Table (Prompts #8, #9, #10 & #21) ──
        _del_sa_codes = _sort_boq_codes_naturally([c for c in deleted_codes if str(c).upper().startswith("SA-")])
        _has_any_deleted = len(deleted_codes) > 0
        _restore_sa_btn_lbl = (
            f"♻️ استعادة جميع البنود الأساسية ({len(_del_sa_codes)})"
            if _del_sa_codes
            else "♻️ استعادة جميع البنود الأساسية"
        )
        st.markdown(
            f"""
            <style>
            div[class*="st-key-{prefix}m1_deleted_restore_sel"] label,
            div[class*="st-key-{prefix}m1_deleted_restore_sel"] label p {{
                color: #fca5a5 !important;
                font-weight: 900 !important;
                font-size: 0.92rem !important;
            }}
            div[class*="st-key-{prefix}m1_deleted_restore_sel"] div[data-baseweb="select"] > div {{
                border: 1.5px solid #ef4444 !important;
                border-radius: 8px !important;
            }}
            div[class*="st-key-{prefix}m1_restore_one_deleted_btn"] button,
            div[class*="st-key-{prefix}m1_restore_all_deleted_btn"] button,
            div[class*="st-key-{prefix}m1_bottom_restore_all_sa_btn"] button {{
                white-space: nowrap !important;
                padding-left: 8px !important;
                padding-right: 8px !important;
                font-size: 13px !important;
                min-width: fit-content !important;
            }}
            div[class*="st-key-{prefix}m1_restore_one_deleted_btn"] button p,
            div[class*="st-key-{prefix}m1_restore_all_deleted_btn"] button p,
            div[class*="st-key-{prefix}m1_bottom_restore_all_sa_btn"] button p {{
                white-space: nowrap !important;
                font-size: 13px !important;
            }}
            div[class*="st-key-{prefix}m1_restore_one_deleted_btn"] button:not(:disabled) {{
                background: #2563eb !important; background-color: #2563eb !important;
                color: #ffffff !important; border: 1.5px solid #3b82f6 !important;
                border-radius: 8px !important; font-weight: 900 !important; font-size: 13px !important;
                min-height: 40px !important; box-shadow: 0 3px 12px rgba(37, 99, 235, 0.40) !important;
            }}
            div[class*="st-key-{prefix}m1_restore_one_deleted_btn"] button:not(:disabled):hover {{
                background: #1d4ed8 !important; border-color: #60a5fa !important; transform: translateY(-1px) !important;
            }}
            div[class*="st-key-{prefix}m1_restore_one_deleted_btn"] button:not(:disabled) * {{
                color: #ffffff !important; font-weight: 900 !important;
            }}
            div[class*="st-key-{prefix}m1_restore_all_deleted_btn"] button:not(:disabled) {{
                background: linear-gradient(135deg, #0d9488 0%, #0f766e 100%) !important;
                color: #ffffff !important; border: 1.5px solid #2dd4bf !important;
                border-radius: 8px !important; font-weight: 900 !important; font-size: 13px !important;
                min-height: 40px !important;
            }}
            div[class*="st-key-{prefix}m1_bottom_restore_all_sa_btn"] button:not(:disabled) {{
                background: linear-gradient(135deg, #16a34a 0%, #15803d 100%) !important;
                color: #ffffff !important; border: 1.5px solid #4ade80 !important;
                border-radius: 8px !important; font-weight: 900 !important; font-size: 13px !important;
                min-height: 40px !important; box-shadow: 0 3px 10px rgba(22, 163, 74, 0.30) !important;
            }}
            div[class*="st-key-{prefix}m1_restore_one_deleted_btn"] button:disabled,
            div[class*="st-key-{prefix}m1_restore_all_deleted_btn"] button:disabled,
            div[class*="st-key-{prefix}m1_bottom_restore_all_sa_btn"] button:disabled {{
                background: #475569 !important; background-color: #475569 !important;
                border: 1.5px solid #64748b !important; color: #cbd5e1 !important;
                opacity: 0.75 !important; border-radius: 8px !important;
                min-height: 40px !important; box-shadow: none !important; cursor: not-allowed !important;
            }}
            div[class*="st-key-{prefix}m1_restore_one_deleted_btn"] button:disabled *,
            div[class*="st-key-{prefix}m1_restore_all_deleted_btn"] button:disabled *,
            div[class*="st-key-{prefix}m1_bottom_restore_all_sa_btn"] button:disabled * {{
                color: #cbd5e1 !important; font-weight: 800 !important;
            }}
            </style>
            """,
            unsafe_allow_html=True,
        )

        _DEL_PLACEHOLDER = "لم يتم اختيار بند لاستعادته"
        _del_opt_labels = [_DEL_PLACEHOLDER]
        _del_lbl_to_code: Dict[str, str] = {}
        if _has_any_deleted:
            for _d_code in _sort_boq_codes_naturally(deleted_codes):
                _d_it = db_all_map.get(_d_code, {})
                _d_cat = str(_d_it.get("category") or ("أساسي إنشاءات" if _d_code.startswith("SA-") else "إضافي إنشاءات")).strip()
                _d_desc = str(_d_it.get("description") or "").strip()
                _d_short = (_d_desc[:65] + "…") if len(_d_desc) > 65 else _d_desc
                _d_lbl = f"{_d_code} | {_d_cat} — {_d_short}" if _d_short else f"{_d_code} | {_d_cat}"
                _del_opt_labels.append(_d_lbl)
                _del_lbl_to_code[_d_lbl] = _d_code

        _rst_sel_ver = int(st.session_state.get("mod1_restore_select_ver", 0) or 0)
        _bot_r1, _bot_r2, _bot_r3, _bot_r4 = st.columns([5.2, 1.15, 1.25, 1.4], gap="small", vertical_alignment="bottom")
        with _bot_r1:
            _del_sel_title = (
                f"اختر بنداً محذوفاً لاستعادته ({len(deleted_codes)}):"
                if _has_any_deleted
                else "اختر بنداً محذوفاً لاستعادته:"
            )
            _chosen_del_lbl = st.selectbox(
                _del_sel_title,
                options=_del_opt_labels,
                index=0,
                key=f"{prefix}m1_deleted_restore_sel_{_rst_sel_ver}",
                disabled=(not _has_any_deleted),
            )
        _is_del_selected = _has_any_deleted and (_chosen_del_lbl != _DEL_PLACEHOLDER) and (_chosen_del_lbl in _del_lbl_to_code)
        with _bot_r2:
            if st.button(
                "♻️ استعادة البند المحدد",
                key=f"{prefix}m1_restore_one_deleted_btn",
                use_container_width=True,
                disabled=(not _is_del_selected),
            ):
                _rst_code = _del_lbl_to_code.get(_chosen_del_lbl, "")
                if _rst_code and _restore_mod1_boq_row_from_trash(_rst_code, db_all_map):
                    st.session_state["mod1_restore_select_ver"] = _rst_sel_ver + 1
                    st.session_state["mod1_restore_green_banner_msg"] = f"✅ تم استعادة البند [{_rst_code}] إلى الجدول بنجاح"
                    st.rerun()
        with _bot_r3:
            if st.button(
                "♻️ استعادة جميع المحذوفات",
                key=f"{prefix}m1_restore_all_deleted_btn",
                use_container_width=True,
                disabled=(not _has_any_deleted),
            ):
                if _restore_all_mod1_boq_rows_from_trash(db_all_map) > 0:
                    st.session_state["mod1_restore_select_ver"] = _rst_sel_ver + 1
                    st.session_state["mod1_restore_green_banner_msg"] = "✅ تم استعادة جميع البنود المحذوفة بنجاح"
                    st.rerun()
        with _bot_r4:
            if st.button(
                _restore_sa_btn_lbl,
                key=f"{prefix}m1_bottom_restore_all_sa_btn",
                use_container_width=True,
                disabled=(len(_del_sa_codes) == 0),
                help="استعادة جميع بنود الأعمال الإنشائية الأساسية (SA-#) المحذوفة وإعادتها إلى الجدول بعد التأكيد",
            ):
                st.session_state["mod1_confirm_restore_all_sa"] = True
                st.rerun()

        # ── Center-Screen 2-Second Red / Green Banners ──
        if st.session_state.pop("mod1_show_delete_red_banner", False):
            _inject_mod1_center_banner("🗑️ تم نقل البند إلى قائمة المحذوفات", "#b91c1c", "#fca5a5", "mod1-center-delete-banner")
        if st.session_state.pop("mod1_show_restore_sa_green_banner", False):
            _inject_mod1_center_banner("✅ تم استعادة جميع البنود الأساسية بنجاح", "#16a34a", "#86efac", "mod1-center-restore-sa-banner")
        _custom_green = st.session_state.pop("mod1_restore_green_banner_msg", None)
        if _custom_green:
            _inject_mod1_center_banner(str(_custom_green), "#16a34a", "#86efac", "mod1-center-restore-custom-banner")

    # ── Render Confirmation Dialogs (Delete Row & Restore All SA-#) ──
    _render_mod1_delete_confirm_dialog(db_all_map)
    _render_mod1_restore_all_sa_dialog(db_all_map)

    # ── Build Compatibility Outputs for Downstream Module 1 Expanders, Excel Export & Module 16 ──
    cw_items_data = [
        (r["legacy_name"], r["net_qty"], r["unit"], r["uprice"], r["details"])
        for r in active_entries
    ]
    cw_orig_idx_list = [int(r["auto_idx"] or 0) for r in active_entries]
    cw_live_descriptions: Dict[str, str] = {r["item_key"]: r["desc"] for r in active_entries}
    cw_live_descriptions["total_cost"] = "إجمالي تكلفة جميع بنود الأعمال الإنشائية شامل معامل الزيادة"

    cw_boq_table_rows_data: List[Dict[str, Any]] = []
    for seq_i, r in enumerate(active_entries, start=1):
        cw_boq_table_rows_data.append({
            "code": r["item_key"],
            "db_code": r["db_code"],
            "item_id": r["db_code"],
            "source_type": "manual" if r["is_manual"] else "auto_calculated",
            "auto_idx": r["auto_idx"] if not r["is_manual"] else None,
            "uid": r["db_code"] if r["is_manual"] else "",
            "seq": str(seq_i),
            "seq_num": seq_i,
            "clean_name": r["category"],
            "item_type": r["item_type"],
            "unit": r["unit"],
            "tot_qty": f"{r['tot_qty']:,.2f}",
            "tot_qty_num": r["tot_qty"],
            "unit_price": f"{r['uprice']:,.2f}",
            "tot_cost": f"{r['tot_cost']:,.2f}",
            "tot_cost_num": r["tot_cost"],
            "desc": r["desc"],
            "is_total": False,
            "is_manual": r["is_manual"],
        })
    cw_boq_table_rows_data.append({
        "code": "total_cost",
        "db_code": "TOTAL",
        "item_id": "total_cost",
        "source_type": "total",
        "auto_idx": None,
        "uid": "",
        "seq": "💰",
        "seq_num": 0,
        "clean_name": "إجمالي تكلفة الأعمال الإنشائية",
        "unit": "ج.م",
        "tot_qty": "—",
        "tot_qty_num": 0.0,
        "unit_price": "—",
        "tot_cost": f"{grand_total_cost:,.2f}",
        "tot_cost_num": grand_total_cost,
        "desc": cw_live_descriptions["total_cost"],
        "is_total": True,
        "is_manual": False,
    })

    if not is_standalone and active_profile_name:
        try:
            from modules.module_16_integrated_boq import save_mod1_project_boq
            save_mod1_project_boq(active_profile_name, cw_boq_table_rows_data)
        except Exception:
            pass

    cw_excel_live_descs = {
        f"item_{i}": r["desc"]
        for i, r in enumerate(active_entries, start=1)
    }
    cw_excel_live_descs["total_cost"] = cw_live_descriptions["total_cost"]

    return {
        "cw_qty_factor": cw_qty_factor,
        "cw_items_data": cw_items_data,
        "cw_orig_idx_list": cw_orig_idx_list,
        "cw_boq_table_rows_data": cw_boq_table_rows_data,
        "cw_grand_total_cost": grand_total_cost,
        "cw_live_descriptions": cw_live_descriptions,
        "cw_excel_live_descs": cw_excel_live_descs,
        "cw_boq_exc_set": set(),
        "cur_manual_items_list": [
            {
                "uid": r["db_code"],
                "name": f"{r['db_code']} - {r['category']}",
                "net_qty": r["net_qty"],
                "unit": r["unit"],
                "unit_price": r["uprice"],
                "description": r["desc"],
            }
            for r in active_entries
            if r["is_manual"]
        ],
    }
