# -*- coding: utf-8 -*-
"""
Unified Master BOQ Database Loader (`utils/boq_master.py`)
==========================================================

Single Source of Truth reader for `data/boq_templates_master.json` shared across:
  - Module 1 (`SA-#` Basic Structural Works & `SM-#` Additional Structural Works)
  - Module 15 (`FA-#` Basic Finishing & Masonry Works & `FM-#` Additional Finishing Works)
  - Module 16 (Multi-Project Integrated Survey & Cost Estimate)

Strictly reads live from `data/boq_templates_master.json` (never from hardcoded item dictionaries)
so any edit to `اسم البند`, `توصيف البند الهندسي`, `وحدة القياس`, or `فئة السعر` in the central
"Items & Unit Rate Database" immediately propagates across all projects while preserving each
project's computed quantities, deleted-items state, and project-isolated custom unit rate overrides.
"""
from __future__ import annotations

import json
import os
import re
from typing import Any, Dict, List, Optional, Tuple

_DATA_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")
_MASTER_JSON_PATH = os.path.join(_DATA_DIR, "boq_templates_master.json")
_CORE_TPL_ID = "TPL_CORE_INTEGRATED_BOQ"

_STRUCTURAL_SCOPE_ALIASES = {
    "structural",
    "str",
    "mod1",
    "module1",
    "module_1",
    "sa",
    "إنشائي",
    "إنشاءات",
    "اعمال انشائية",
    "أعمال إنشائية",
}

_FINISHING_SCOPE_ALIASES = {
    "finishing",
    "fin",
    "mod15",
    "module15",
    "module_15",
    "fa",
    "تشطيبات",
    "مباني وتشطيبات",
    "أعمال التشطيبات",
    "اعمال المباني والتشطيبات",
}


def _normalize_scope(scope: str) -> str:
    s = str(scope or "").strip().lower()
    if s in _STRUCTURAL_SCOPE_ALIASES:
        return "structural"
    if s in _FINISHING_SCOPE_ALIASES:
        return "finishing"
    raise ValueError(f"Unsupported master BOQ scope: {scope!r}. Expected 'structural' or 'finishing'.")


def _natural_code_sort_key(code: Any) -> Tuple[int, int, str]:
    cu = str(code or "").strip().upper()
    if cu.startswith("SA-"):
        grp = 1
    elif cu.startswith("SM-"):
        grp = 2
    elif cu.startswith("FA-"):
        grp = 3
    elif cu.startswith("FM-"):
        grp = 4
    else:
        grp = 9
    m = re.search(r"(\d+)$", cu)
    num = int(m.group(1)) if m else 10**9
    return (grp, num, cu)


def _safe_rate(val: Any) -> float:
    try:
        return round(max(0.0, float(val)), 2)
    except (ValueError, TypeError):
        return 0.0


def _load_raw_master_items() -> List[Dict[str, Any]]:
    """
    Read all sanitized item dicts directly from `data/boq_templates_master.json`.
    Uses `utils.template_manager.load_master_templates()` when available (which is
    thread-safe and applies canonical migrations), with direct JSON file fallback.
    """
    raw_items: List[Dict[str, Any]] = []
    try:
        from utils.template_manager import (
            CORE_TEMPLATE_ID,
            load_master_templates,
        )

        store = load_master_templates(force_reload=False)
        templates = store.get("templates", {}) if isinstance(store, dict) else {}
        core_tpl = templates.get(CORE_TEMPLATE_ID)
        if isinstance(core_tpl, dict) and isinstance(core_tpl.get("items"), list):
            raw_items = [it for it in core_tpl["items"] if isinstance(it, dict)]
        elif isinstance(templates, dict):
            for tpl in templates.values():
                if isinstance(tpl, dict) and isinstance(tpl.get("items"), list):
                    raw_items.extend(it for it in tpl["items"] if isinstance(it, dict))
    except Exception:
        raw_items = []

    if not raw_items and os.path.isfile(_MASTER_JSON_PATH):
        try:
            with open(_MASTER_JSON_PATH, "r", encoding="utf-8") as mf:
                raw_json = json.load(mf)
            templates = raw_json.get("templates", {}) if isinstance(raw_json, dict) else {}
            core_tpl = templates.get(_CORE_TPL_ID)
            if isinstance(core_tpl, dict) and isinstance(core_tpl.get("items"), list):
                raw_items = [it for it in core_tpl["items"] if isinstance(it, dict)]
            elif isinstance(templates, dict):
                for tpl in templates.values():
                    if isinstance(tpl, dict) and isinstance(tpl.get("items"), list):
                        raw_items.extend(it for it in tpl["items"] if isinstance(it, dict))
        except Exception:
            raw_items = []

    return raw_items


def _normalize_master_record(raw: Dict[str, Any], default_item_type: str = "") -> Dict[str, Any]:
    """Return a clean standardized dict carrying exact fields from `data/boq_templates_master.json`."""
    code_u = str(raw.get("code") or "").strip().upper()
    name_str = str(raw.get("name") or raw.get("category") or "").strip()
    desc_str = str(raw.get("description") or "").strip()
    unit_str = str(raw.get("unit") or "").strip()
    item_type_str = str(raw.get("item_type") or default_item_type).strip()
    rate_val = _safe_rate(raw.get("unit_rate") if raw.get("unit_rate") is not None else raw.get("unit_price", 0.0))
    formula_key_str = str(raw.get("formula_key") or "").strip()
    canonical_slot = code_u
    if formula_key_str:
        try:
            from utils.template_manager import FORMULA_KEY_TO_SLOT
            canonical_slot = FORMULA_KEY_TO_SLOT.get(formula_key_str, code_u)
        except Exception:
            canonical_slot = code_u

    return {
        "code": code_u,
        "formula_key": formula_key_str,
        "canonical_slot": canonical_slot,
        "item_type": item_type_str,
        "name": name_str,
        "category": name_str,
        "description": desc_str,
        "unit": unit_str,
        "unit_rate": rate_val,
        "unit_price": rate_val,
    }


def _is_basic_structural(raw: Dict[str, Any]) -> bool:
    code_u = str(raw.get("code") or "").strip().upper()
    if code_u.startswith("SA-"):
        return True
    sec = str(raw.get("section") or "").strip().lower()
    it_type = str(raw.get("item_type") or "").strip()
    if sec == "structural" and "أساسي" in it_type:
        return True
    return False


def _is_basic_finishing(raw: Dict[str, Any]) -> bool:
    code_u = str(raw.get("code") or "").strip().upper()
    if code_u.startswith("FA-"):
        return True
    sec = str(raw.get("section") or "").strip().lower()
    it_type = str(raw.get("item_type") or "").strip()
    if sec == "finishing" and "أساسي" in it_type:
        return True
    return False


def _is_additional_structural(raw: Dict[str, Any]) -> bool:
    code_u = str(raw.get("code") or "").strip().upper()
    if code_u.startswith("SM-"):
        return True
    sec = str(raw.get("section") or "").strip().lower()
    it_type = str(raw.get("item_type") or "").strip()
    if sec == "structural" and "إضافي" in it_type:
        return True
    return False


def _is_additional_finishing(raw: Dict[str, Any]) -> bool:
    code_u = str(raw.get("code") or "").strip().upper()
    if code_u.startswith("FM-"):
        return True
    sec = str(raw.get("section") or "").strip().lower()
    it_type = str(raw.get("item_type") or "").strip()
    if sec == "finishing" and "إضافي" in it_type:
        return True
    return False


def get_master_basic_items(scope: str) -> List[Dict[str, Any]]:
    """
    Load all Basic/Core (`أساسي`) BOQ items directly from `data/boq_templates_master.json`.

    Parameters
    ----------
    scope : str
        - ``"structural"`` (for Module 1): returns all Structural Basic Items (`SA-1`, `SA-2`, ...).
        - ``"finishing"`` (for Module 15): returns all Finishing/Masonry Basic Items (`FA-1`, `FA-2`, ...).

    Returns
    -------
    list[dict]
        Naturally sorted list of dicts with exact central-database fields:
        ``code``, ``item_type``, ``name`` (and ``category`` alias),
        ``description``, ``unit``, ``unit_rate`` (and ``unit_price`` alias).
    """
    norm_scope = _normalize_scope(scope)
    raw_items = _load_raw_master_items()

    predicate = _is_basic_structural if norm_scope == "structural" else _is_basic_finishing
    default_type = "أساسي إنشاءات" if norm_scope == "structural" else "أساسي تشطيبات"

    matched: List[Dict[str, Any]] = []
    seen_codes = set()
    for raw in raw_items:
        if not predicate(raw):
            continue
        rec = _normalize_master_record(raw, default_item_type=default_type)
        code_u = rec["code"]
        if not code_u or code_u in seen_codes:
            continue
        seen_codes.add(code_u)
        matched.append(rec)

    matched.sort(key=lambda it: _natural_code_sort_key(it["code"]))
    return matched


def get_master_additional_items(scope: str) -> List[Dict[str, Any]]:
    """
    Load all Additional (`إضافي`) BOQ items directly from `data/boq_templates_master.json`.
    - ``scope == "structural"`` -> `SM-#` items naturally sorted.
    - ``scope == "finishing"`` -> `FM-#` items naturally sorted.
    """
    norm_scope = _normalize_scope(scope)
    raw_items = _load_raw_master_items()

    predicate = _is_additional_structural if norm_scope == "structural" else _is_additional_finishing
    default_type = "إضافي إنشاءات" if norm_scope == "structural" else "إضافي تشطيبات"

    matched: List[Dict[str, Any]] = []
    seen_codes = set()
    for raw in raw_items:
        if not predicate(raw):
            continue
        rec = _normalize_master_record(raw, default_item_type=default_type)
        code_u = rec["code"]
        if not code_u or code_u in seen_codes:
            continue
        seen_codes.add(code_u)
        matched.append(rec)

    matched.sort(key=lambda it: _natural_code_sort_key(it["code"]))
    return matched


def get_master_items_by_code(scope: Optional[str] = None) -> Dict[str, Dict[str, Any]]:
    """
    Return a live lookup dictionary ``{CODE_UPPER: record}`` directly from
    `data/boq_templates_master.json`.
    If ``scope`` is provided (``"structural"`` or ``"finishing"``), returns only
    items belonging to that discipline (basic + additional).
    """
    if scope is not None:
        norm_scope = _normalize_scope(scope)
        items = get_master_basic_items(norm_scope) + get_master_additional_items(norm_scope)
        return {it["code"]: it for it in items if it.get("code")}

    out: Dict[str, Dict[str, Any]] = {}
    for raw in _load_raw_master_items():
        rec = _normalize_master_record(raw)
        code_u = rec["code"]
        if code_u:
            out[code_u] = rec
    return out
