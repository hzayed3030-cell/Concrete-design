# -*- coding: utf-8 -*-
"""
Shared Central BOQ Master Store Manager (`utils/template_manager.py`)
=====================================================================
Provides a centralized, project-independent BOQ Master Template database
persisted at `data/boq_templates_master.json` and shared live across
Module 1 (The Great Structure Design) and Module 15 (Masonry, Plastering
& Work-Order Generation), as well as Module 16 (Integrated BOQ).

Key guarantees:
  - Thread-safe atomic UTF-8 JSON load/save synced with `st.session_state["master_templates"]`.
  - Strict Data Sanitization: ONLY (`code`, `category`, `description`, `unit`, `unit_price`)
    are persisted in master templates — zero project quantities, dimensions, contractor names,
    or calculated totals.
  - One-Time Auto-Seeding from Module 16 inside `Control Room Finishing`
    ("المقايسة الهندسية الموحدة (Integrated BOQ) - مباني Control Room") with `is_default: true`.
  - Manual fallback file uploader (`.json` / `.xlsx`) for external project archives.
  - Project Isolation: applying a template copies descriptions & unit prices into the active
    project's isolated `project_boq` state without mutating `data/boq_templates_master.json`.
"""

from __future__ import annotations

import copy
from datetime import datetime
import html as _html
import io
import json
import math
import os
import re
import tempfile
import threading
import time
import uuid
from typing import Any, Callable, Dict, List, Optional, Tuple

import pandas as pd

try:
    import streamlit as st
except Exception:  # pragma: no cover
    st = None  # type: ignore


# ═══════════════════════════════════════════════════════════════════════════════
#  1. PATHS, CONSTANTS & CORE MAPPINGS
# ═══════════════════════════════════════════════════════════════════════════════

PROJECT_ROOT: str = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR: str = os.path.join(PROJECT_ROOT, "data")
MASTER_TEMPLATES_PATH: str = os.path.join(DATA_DIR, "boq_templates_master.json")

CORE_TEMPLATE_ID: str = "TPL_CORE_INTEGRATED_BOQ"
CORE_TEMPLATE_NAME: str = "قاعدة بيانات البنود وفئات الأسعار - أعمال إنشائية وتشطيبات (Items & Unit Rate Database)"
MASTER_BOQ_TABLE_HEADER_TITLE: str = "قاعدة بيانات البنود وفئات الأسعار - أعمال إنشائية وتشطيبات (Items & Unit Rate Database)"
CORE_TEMPLATE_SOURCE: str = "Control Room Finishing - Module 16"

CREATE_NEW_OPTION: str = "➕ إنشاء قالب جديد (إضافة يدوية)"

ITEM_TYPE_CORE_STR: str = "أساسي إنشاءات"
ITEM_TYPE_CORE_FIN: str = "أساسي تشطيبات"
ITEM_TYPE_ADD_STR: str = "إضافي إنشاءات"
ITEM_TYPE_ADD_FIN: str = "إضافي تشطيبات"

# Backward-compatible default aliases
ITEM_TYPE_CORE: str = ITEM_TYPE_CORE_STR
ITEM_TYPE_ADDITIONAL: str = ITEM_TYPE_ADD_STR

VALID_ITEM_TYPES: Tuple[str, ...] = (
    ITEM_TYPE_CORE_STR,
    ITEM_TYPE_CORE_FIN,
    ITEM_TYPE_ADD_STR,
    ITEM_TYPE_ADD_FIN,
)

ITEM_TYPE_CODE_PREFIX: Dict[str, str] = {
    ITEM_TYPE_CORE_STR: "SA-",
    ITEM_TYPE_ADD_STR: "SM-",
    ITEM_TYPE_CORE_FIN: "FA-",
    ITEM_TYPE_ADD_FIN: "FM-",
}

ITEM_FIELDS: Tuple[str, ...] = ("code", "item_type", "category", "description", "unit", "unit_price")

EXCEL_IMPORT_REQUIRED_COLS: Tuple[str, ...] = (
    "كود البند",
    "نوع البند",
    "اسم البند",
    "توصيف البند الهندسي",
    "وحدة القياس",
    "سعر الوحدة (ج.م)",
)

SCOPE_LABELS: Dict[str, str] = {
    "all": "الكل (جميع البنود)",
    ITEM_TYPE_CORE_STR: "أساسي إنشاءات",
    ITEM_TYPE_CORE_FIN: "أساسي تشطيبات",
    ITEM_TYPE_ADD_STR: "إضافي إنشاءات",
    ITEM_TYPE_ADD_FIN: "إضافي تشطيبات",
}

STANDARD_UNITS: Tuple[str, ...] = ("m²", "m³", "Lot", "L.M", "No.", "KG")

COMMON_UNITS: List[str] = list(STANDARD_UNITS)

COMMON_CATEGORIES: List[str] = [
    "أعمال ترابية وحفر وردم",
    "خرسانات عادية",
    "خرسانات مسلحة",
    "حديد تسليح",
    "مباني وأساسات",
    "عزل رطوبة وأساسات",
    "مباني",
    "بياض ومحارة",
    "دهانات",
    "تشطيبات أرضيات وحوائط",
    "أعمال موقع عام وأرصفة",
    "عزل وأعمال أسطح",
    "نجارة وألوميتال",
    "تشطيبات",
    "إنشائي",
    "مباني وتشطيبات",
    "أعمال كهرباء وميكانيكا",
]

# Deterministic 1-to-1 mapping for Module 1 core structural items (SA-1 .. SA-12)
MOD1_CORE_CODE_MAP: Dict[str, Dict[str, str]] = {
    "SA-1": {"item_key": "item_excavation", "rate_key": "cw_rate_excavation"},
    "SA-2": {"item_key": "item_5", "rate_key": "cw_rate_backfill"},
    "SA-3": {"item_key": "item_4", "rate_key": "cw_rate_pc"},
    "SA-4": {"item_key": "item_pc_ground_slab", "rate_key": "cw_rate_pc_ground_slab"},
    "SA-5": {"item_key": "item_pc_walkway_slab", "rate_key": "cw_rate_pc_walkway_slab"},
    "SA-6": {"item_key": "item_rc_ground_slab", "rate_key": "cw_rate_rc_ground_slab"},
    "SA-7": {"item_key": "item_rc_walkway_slab", "rate_key": "cw_rate_rc_walkway_slab"},
    "SA-8": {"item_key": "item_3", "rate_key": "cw_rate_ftgs_gb"},
    "SA-9": {"item_key": "item_1", "rate_key": "cw_rate_slabs_beams"},
    "SA-10": {"item_key": "item_2", "rate_key": "cw_rate_cols"},
    "SA-11": {"item_key": "item_6", "rate_key": "cw_rate_bricks"},
    "SA-12": {"item_key": "item_9", "rate_key": "cw_rate_damp_proof"},
}

# Deterministic 1-to-1 mapping for Module 15 core finishing items (FA-1 .. FA-22)
MOD15_CORE_CODE_MAP: Dict[str, Dict[str, str]] = {
    "FA-1": {"item_key": "item_1", "rate_key": "m15_rate_brick_12"},
    "FA-2": {"item_key": "item_2", "rate_key": "m15_rate_brick_25"},
    "FA-3": {"item_key": "item_3", "rate_key": "m15_rate_ceiling_plaster"},
    "FA-4": {"item_key": "item_4", "rate_key": "m15_rate_ceiling_paint"},
    "FA-5": {"item_key": "item_5", "rate_key": "m15_rate_wall_plaster"},
    "FA-6": {"item_key": "item_6", "rate_key": "m15_rate_wall_paint"},
    "FA-7": {"item_key": "item_7", "rate_key": "m15_rate_facade_plaster"},
    "FA-8": {"item_key": "item_8", "rate_key": "m15_rate_facade_paint"},
    "FA-9": {"item_key": "item_9", "rate_key": "m15_rate_floor_ceramic"},
    "FA-10": {"item_key": "item_10", "rate_key": "m15_rate_bath_floor_ceramic"},
    "FA-11": {"item_key": "item_11", "rate_key": "m15_rate_kitchen_floor_ceramic"},
    "FA-12": {"item_key": "item_12", "rate_key": "m15_rate_bath_wall_ceramic"},
    "FA-13": {"item_key": "item_13", "rate_key": "m15_rate_kitchen_wall_ceramic"},
    "FA-14": {"item_key": "item_14", "rate_key": "m15_rate_interlock"},
    "FA-15": {"item_key": "item_15", "rate_key": "m15_rate_curbs"},
    "FA-16": {"item_key": "item_16", "rate_key": "m15_rate_waterproof"},
    "FA-17": {"item_key": "item_17", "rate_key": "m15_rate_thermal"},
    "FA-18": {"item_key": "item_18", "rate_key": "m15_rate_slope_concrete"},
    "FA-19": {"item_key": "item_19", "rate_key": "m15_rate_roof_tiles"},
    "FA-20": {"item_key": "item_20", "rate_key": "m15_rate_alum_windows"},
    "FA-21": {"item_key": "item_21", "rate_key": "m15_rate_bath_doors"},
    "FA-22": {"item_key": "item_22", "rate_key": "m15_rate_room_doors"},
}

# Prompt #56: Immutable internal `formula_key` for every Core Structural (SA-1..SA-12) and
# Core Finishing (FA-1..FA-22) item. Decouples engineering formulas, methodology descriptions,
# and project rate keys from display order / sequential display codes when rows are reordered.
SLOT_TO_FORMULA_KEY: Dict[str, str] = {
    "SA-1": "sa_excavation",
    "SA-2": "sa_backfill",
    "SA-3": "sa_pc_foundation",
    "SA-4": "sa_pc_building_slab",
    "SA-5": "sa_pc_walkway_slab",
    "SA-6": "sa_rc_building_slab",
    "SA-7": "sa_rc_walkway_slab",
    "SA-8": "sa_rc_foundation_gb",
    "SA-9": "sa_rc_ceiling",
    "SA-10": "sa_rc_columns",
    "SA-11": "sa_foundation_bricks",
    "SA-12": "sa_damp_proof",
    "FA-1": "fa_masonry_12cm",
    "FA-2": "fa_masonry_25cm",
    "FA-3": "fa_ceiling_plaster",
    "FA-4": "fa_ceiling_paint",
    "FA-5": "fa_wall_plaster",
    "FA-6": "fa_wall_paint",
    "FA-7": "fa_facade_plaster",
    "FA-8": "fa_facade_paint",
    "FA-9": "fa_floor_ceramic",
    "FA-10": "fa_toilet_floor_ceramic",
    "FA-11": "fa_kitchen_floor_ceramic",
    "FA-12": "fa_toilet_wall_ceramic",
    "FA-13": "fa_kitchen_wall_ceramic",
    "FA-14": "fa_walkway_interlock",
    "FA-15": "fa_walkway_curb",
    "FA-16": "fa_roof_waterproof",
    "FA-17": "fa_roof_thermal",
    "FA-18": "fa_roof_plain_concrete",
    "FA-19": "fa_roof_mosaic_tiles",
    "FA-20": "fa_aluminum_windows",
    "FA-21": "fa_toilet_kitchen_doors",
    "FA-22": "fa_room_doors",
}
FORMULA_KEY_TO_SLOT: Dict[str, str] = {v: k for k, v in SLOT_TO_FORMULA_KEY.items()}


def resolve_canonical_slot_from_item(item: Any) -> Optional[str]:
    """
    Resolve the canonical engineering formula slot (`SA-1`..`SA-12` or `FA-1`..`FA-22`)
    for a Master BOQ item, prioritizing its immutable `formula_key` over its display `code`.
    """
    if not isinstance(item, dict):
        return None
    fk = str(item.get("formula_key") or "").strip()
    if fk and fk in FORMULA_KEY_TO_SLOT:
        return FORMULA_KEY_TO_SLOT[fk]
    code_u = str(item.get("code") or "").strip().upper()
    if code_u in SLOT_TO_FORMULA_KEY:
        return code_u
    return None

# Canonical Prompt #40, #41, #44, #49, #50, #52 & #53 definitions & units for Core Items (SA-1..SA-12 & FA-1..FA-22)
# (Applied idempotently on load while strictly preserving user-entered unit rates)
CANONICAL_SA3_SA5_SPECS: Dict[str, Dict[str, str]] = {
    "SA-3": {"category": "Plain concrete under the RC foundation", "unit": "m³"},
    "SA-4": {"category": "Plain concrete slab above backfilling of the entire building", "unit": "m³"},
    "SA-5": {"category": "Plain concrete slab above for the walkways", "unit": "m³"},
    "SA-6": {"category": "Reinforced concrete above backfilling of the entire building", "unit": "m³"},
    "SA-7": {"category": "Reinforced concrete slab above for the walkways", "unit": "m³"},
    "SA-9": {"category": "Reinforced concrete for the ceiling", "unit": "m³"},
    "SA-10": {"category": "Reinforced concrete for the columns", "unit": "m³"},
}

CANONICAL_FA1_FA22_SPECS: Dict[str, Dict[str, str]] = {
    "SA-3": CANONICAL_SA3_SA5_SPECS["SA-3"],
    "SA-4": CANONICAL_SA3_SA5_SPECS["SA-4"],
    "SA-5": CANONICAL_SA3_SA5_SPECS["SA-5"],
    "SA-6": CANONICAL_SA3_SA5_SPECS["SA-6"],
    "SA-7": CANONICAL_SA3_SA5_SPECS["SA-7"],
    "SA-9": CANONICAL_SA3_SA5_SPECS["SA-9"],
    "SA-10": CANONICAL_SA3_SA5_SPECS["SA-10"],
    "FA-1": {"category": "Red clay blocks wall thickness is 12 cm", "unit": "m²"},
    "FA-2": {"category": "Red clay blocks wall thickness is 25 cm", "unit": "m³"},
    "FA-3": {"category": "Ceiling internal cement sand rendered plastering", "unit": "m²"},
    "FA-4": {"category": "Internal painting for ceiling", "unit": "m²"},
    "FA-5": {"category": "Walls internal cement sand rendering", "unit": "m²"},
    "FA-6": {"category": "Internal painting for walls", "unit": "m²"},
    "FA-7": {"category": "External facades cement sand render plastering", "unit": "m²"},
    "FA-8": {"category": "External painting for facades", "unit": "m²"},
    "FA-9": {"category": "Ceramic tiles for floor room receptions", "unit": "m²"},
    "FA-10": {"category": "Ceramic tiles for toilet floors", "unit": "m²"},
    "FA-11": {"category": "Ceramic tiles for kitchen floor", "unit": "m²"},
    "FA-12": {"category": "Ceramic tiles for toilet walls", "unit": "m²"},
    "FA-13": {"category": "Ceramic tiles for kitchen walls", "unit": "m²"},
    "FA-14": {"category": "Walkway Interlock", "unit": "m²"},
    "FA-15": {"category": "Walkway Curb", "unit": "L.M"},
    "FA-16": {"category": "Roof Insulation Bituminous Waterproofing", "unit": "m²"},
    "FA-17": {"category": "Heat Insulation Board", "unit": "m²"},
    "FA-18": {"category": "Roof Slab Plain Concrete", "unit": "m²"},
    "FA-19": {"category": "Roof Mosaic Tiles", "unit": "m²"},
    "FA-20": {"category": "Aluminum Windows", "unit": "m²"},
    "FA-21": {"category": "Wooden Door for Toilet Kitchen", "unit": "No."},
    "FA-22": {"category": "Wooden Doors for Rooms", "unit": "No."},
}
# Backward-compatible aliases
CANONICAL_FA1_FA13_SPECS = CANONICAL_FA1_FA22_SPECS
CANONICAL_FA1_FA7_SPECS = CANONICAL_FA1_FA22_SPECS

_LEGACY_FA1_FA13_NAMES = {
    "SA-3": {
        "plain concrete under r.c foundations",
        "plain concrete under rc foundations",
        "plain concrete under the r.c foundations",
        "plain concrete under the rc foundation",
    },
    "SA-4": {
        "plain concrete slab above backfilling of the entire building",
        "plain concrete slab above backfilling of    the entire building",
    },
    "SA-5": {
        "plain concrete slab above for the walk ways",
        "plain concrete slab above for the walkways",
    },
    "SA-6": {
        "reinforced concrete slab above backfilling of the entire building",
        "reinforced concrete slab above backfilling of    the entire building",
        "reinforced concrete above backfilling of the entire building",
    },
    "SA-7": {
        "reinforced concrete slab above for the walk ways",
        "reinforced concrete slab above for the walkways",
    },
    "SA-9": {
        "reinforced concrete for the ceiling",
        "reinforced concrete  for the ceiling",
    },
    "SA-10": {
        "reinforced concrete for the columns",
        "reinforced concrete  for the columns",
    },
    "FA-1": {
        "red clay blocks , wall thickness is 12 cm",
        "red clay blocks, wall thickness is 12 cm",
        "red clay blocks wall thickness is " + "15",
        "red clay blocks wall thickness is " + "15 cm",
        "red clay blocks , wall thickness is " + "15",
        "red clay blocks, wall thickness is " + "15",
    },
    "FA-2": {"red clay blocks , wall thickness is 25 cm", "red clay blocks, wall thickness is 25 cm"},
    "FA-3": {"ceiling internal cement - sand rendered (plastering)"},
    "FA-4": {"internal painting for ceiling"},
    "FA-5": {"walls internal cement - sand rendered (plastering)"},
    "FA-6": {"internal painting for walls"},
    "FA-7": {"external (facades) cement - sand rendered (plastering)"},
    "FA-8": {"external painting for facades"},
    "FA-9": {"ceramic tiles for floor room, receptions", "ceramic tiles for floor room , receptions"},
    "FA-10": {"ceramic tiles for toiles floor", "ceramic tiles for  toiles floor", "ceramic tiles for toilet floor"},
    "FA-11": {"ceramic tiles for kitchen floor", "ceramic tiles for   kitchen floor", "ceramic tiles for  kitchen floor"},
    "FA-12": {"ceramic tiles for toiles walls", "ceramic tiles for  toiles walls"},
    "FA-13": {"ceramic tiles for kitchen walls", "ceramic tiles for  kitchen walls"},
    "FA-14": {"floor interlock", "interlock", "walkway interlock", "walk way interlock"},
    "FA-15": {"paving curb", "curb", "walkway curb", "walk way curb"},
    "FA-16": {"roof insumat bituminous waterproofing", "roof insulation bituminous waterproofing"},
    "FA-17": {"heat insulation board"},
    "FA-18": {"roof slope plain concrete", "roof slab plain concrete"},
    "FA-19": {"roof mosaic tiles"},
    "FA-20": {"aluminum windows"},
    "FA-21": {"woden doors for toilets & kitchens", "wooden doors for toilets & kitchens", "wooden door for toilet kitchen"},
    "FA-22": {"woden doors for rooms", "wooden doors for rooms"},
}

_FA13_DEFAULT_ITEM: Dict[str, Any] = {
    "code": "FA-13",
    "item_type": "أساسي تشطيبات",
    "category": "Ceramic tiles for kitchen walls",
    "description": "Supply and apply ceramic tiles for kitchen walls, type should be good brand (Cleopatra or Royal or equivalent), subject to the Client's approval. The installation includes clean sand, cement mortar, etc.",
    "unit": "m²",
    "unit_price": 290.0,
}


_LEGACY_SA_TO_V3_CODE_MAP: Dict[str, str] = {
    "SM-5": "SA-5",
    "SA-5": "SA-6",
    "SM-6": "SA-7",
    "SA-6": "SA-8",
    "SA-7": "SA-9",
    "SA-8": "SA-10",
    "SA-9": "SA-11",
    "SA-10": "SA-12",
}


def remap_legacy_sa_project_rates(rates: Any) -> Tuple[Dict[str, float], bool]:
    """
    Backward-compatible migration for project-level SA/SM rate override dicts saved before Prompt #53
    (when SA-1..SA-10 did not include walkway slabs SA-5 & SA-7, and walkways were SM-5/SM-6).
    Preserves all custom project rates without mutating the central database.
    """
    if not isinstance(rates, dict) or not rates:
        return {}, False
    upper_keys = {str(k or "").strip().upper() for k in rates.keys()}
    # Already v3 if SA-11 or SA-12 exists (or no legacy keys present)
    if "SA-11" in upper_keys or "SA-12" in upper_keys:
        return {str(k).strip().upper(): round(float(v), 2) for k, v in rates.items() if str(k).strip()}, False
    needs_remap = any(k in upper_keys for k in ("SM-5", "SM-6"))
    if not needs_remap:
        return {str(k).strip().upper(): round(float(v), 2) for k, v in rates.items() if str(k).strip()}, False
    out: Dict[str, float] = {}
    for k, v in rates.items():
        ku = str(k or "").strip().upper()
        if not ku:
            continue
        new_k = _LEGACY_SA_TO_V3_CODE_MAP.get(ku, ku)
        try:
            out[new_k] = round(float(v), 2)
        except Exception:
            pass
    return out, True


def _apply_sa_walkway_promotion_migration(store: Dict[str, Any]) -> bool:
    """
    Idempotent Prompt #53 migration:
      - Promotes former SM-5 (`Plain concrete slab above for the walkways`) -> SA-5 (`أساسي إنشاءات`).
      - Promotes former SM-6 (`Reinforced concrete slab above for the walkways`) -> SA-7 (`أساسي إنشاءات`).
      - Shifts former SA-5..SA-10 -> SA-6, SA-8, SA-9, SA-10, SA-11, SA-12 cleanly, preserving all unit rates.
      - Removes old SM-5/SM-6 entries and keeps SA-1..SA-12 in exact sequential order.
    """
    if not isinstance(store, dict) or not isinstance(store.get("templates"), dict):
        return False
    changed = False
    for tpl in store["templates"].values():
        if not isinstance(tpl, dict) or not isinstance(tpl.get("items"), list):
            continue
        items_list = tpl["items"]
        by_code = {
            str(it.get("code") or "").strip().upper(): it
            for it in items_list
            if isinstance(it, dict) and str(it.get("code") or "").strip()
        }
        has_sa12 = "SA-12" in by_code
        has_legacy_sm_walkways = ("SM-5" in by_code) or ("SM-6" in by_code)
        sa5_cat = str((by_code.get("SA-5") or {}).get("category") or "").strip().lower()
        sa5_already_walkway = ("walk" in sa5_cat)
        if has_sa12 and not has_legacy_sm_walkways and sa5_already_walkway:
            continue

        # Only run promotion when we detect legacy layout (no SA-12 yet OR SM-5/SM-6 present)
        if (not has_sa12 and "SA-10" in by_code) or has_legacy_sm_walkways:
            # Remap in one pass on existing item dicts so prices/units/descriptions are 100% preserved
            for it in items_list:
                if not isinstance(it, dict):
                    continue
                cu = str(it.get("code") or "").strip().upper()
                if cu in _LEGACY_SA_TO_V3_CODE_MAP:
                    new_code = _LEGACY_SA_TO_V3_CODE_MAP[cu]
                    it["code"] = new_code
                    it["item_type"] = ITEM_TYPE_CORE_STR
                    if new_code == "SA-5":
                        it["category"] = "Plain concrete slab above for the walkways"
                        it["unit"] = "m³"
                    elif new_code == "SA-7":
                        it["category"] = "Reinforced concrete slab above for the walkways"
                        it["unit"] = "m³"
                    changed = True

            # Ensure SA-5 and SA-7 exist if a template did not have SM-5/SM-6 yet
            cur_codes = {str(it.get("code") or "").strip().upper() for it in items_list if isinstance(it, dict)}
            if "SA-5" not in cur_codes:
                items_list.append({
                    "code": "SA-5",
                    "item_type": ITEM_TYPE_CORE_STR,
                    "category": "Plain concrete slab above for the walkways",
                    "description": "Plain concrete slab above for the external walkways, minimum compression strength of 250 kg/cm2 (Cube Strength) after 28 days.",
                    "unit": "m³",
                    "unit_price": 800.0,
                })
                changed = True
            if "SA-7" not in cur_codes:
                items_list.append({
                    "code": "SA-7",
                    "item_type": ITEM_TYPE_CORE_STR,
                    "category": "Reinforced concrete slab above for the walkways",
                    "description": "Reinforced concrete slab above for the external walkways, minimum compression strength of 350 kg/cm2 (Cube Strength) after 28 days.",
                    "unit": "m³",
                    "unit_price": 5000.0,
                })
                changed = True

            if changed:
                tpl["items"] = sort_master_database_items(items_list)
    return changed


def _apply_fa1_fa7_canonical_migration(store: Dict[str, Any]) -> bool:
    """
    Safe idempotent migration for Core Items (SA-1..SA-12 & FA-1..FA-22) in the central database:
      - Runs Prompt #53 SM-5/SM-6 -> SA-5/SA-7 promotion & SA-# re-indexing first.
      - Normalizes legacy code alias `FA13` -> `FA-13`.
      - Standardizes legacy item names and enforces exact units while preserving user-entered unit_price values.
      - Inserts `FA-13` (`Ceramic tiles for kitchen walls`) immediately after `FA-12` if missing.
    Returns True if any field or item was updated.
    """
    if not isinstance(store, dict) or not isinstance(store.get("templates"), dict):
        return False
    changed = _apply_sa_walkway_promotion_migration(store)
    for tpl in store["templates"].values():
        if not isinstance(tpl, dict) or not isinstance(tpl.get("items"), list):
            continue
        items_list = tpl["items"]
        has_fa12_idx = -1
        has_fa13 = False
        for idx_i, it in enumerate(items_list):
            if not isinstance(it, dict):
                continue
            raw_cu = str(it.get("code") or "").strip().upper()
            if raw_cu == "FA13":
                it["code"] = "FA-13"
                raw_cu = "FA-13"
                changed = True
            if raw_cu == "FA-12":
                has_fa12_idx = idx_i
            elif raw_cu == "FA-13":
                has_fa13 = True

            # Prompt #56: Stamp immutable `formula_key` once if missing, then match specs by `formula_key`
            cur_fk = str(it.get("formula_key") or "").strip()
            if not cur_fk and raw_cu in SLOT_TO_FORMULA_KEY:
                cur_fk = SLOT_TO_FORMULA_KEY[raw_cu]
                it["formula_key"] = cur_fk
                changed = True

            spec_slot = FORMULA_KEY_TO_SLOT.get(cur_fk) or raw_cu
            spec = CANONICAL_FA1_FA13_SPECS.get(spec_slot)
            if not spec:
                continue
            cur_cat = str(it.get("category") or "").strip()
            cur_cat_norm = " ".join(cur_cat.lower().split())
            legacy_set = {" ".join(x.lower().split()) for x in _LEGACY_FA1_FA13_NAMES.get(spec_slot, set())}
            if (not cur_cat) or (cur_cat_norm in legacy_set):
                if cur_cat != spec["category"]:
                    it["category"] = spec["category"]
                    changed = True
            if spec_slot == "FA-1":
                # One-time sync of old seed default (160) to the new default (177); any other user rate is preserved.
                try:
                    if abs(float(it.get("unit_price")) - 160.0) < 1e-9:
                        it["unit_price"] = 177.0
                        changed = True
                except (TypeError, ValueError):
                    pass
            cur_unit = str(it.get("unit") or "").strip()
            if cur_unit != spec["unit"]:
                it["unit"] = spec["unit"]
                changed = True

        # Ensure FA-13 exists immediately after FA-12 if the template contains FA-12
        if has_fa12_idx >= 0 and not has_fa13:
            items_list.insert(has_fa12_idx + 1, copy.deepcopy(_FA13_DEFAULT_ITEM))
            changed = True
    return changed

_MASTER_FILE_LOCK = threading.RLock()


# ═══════════════════════════════════════════════════════════════════════════════
#  2. DATA SANITIZATION & CLASSIFICATION HELPERS
# ═══════════════════════════════════════════════════════════════════════════════

def _safe_float(val: Any, default: float = 0.0) -> float:
    if val is None or val == "" or val == "—":
        return default
    if isinstance(val, (int, float)):
        if math.isnan(val) or math.isinf(val):
            return default
        return round(max(0.0, float(val)), 2)
    try:
        cleaned = str(val).replace(",", "").strip()
        if not cleaned or cleaned == "—":
            return default
        num = float(cleaned)
        if math.isnan(num) or math.isinf(num):
            return default
        return round(max(0.0, num), 2)
    except Exception:
        return default


def _normalize_match_key(text: Any) -> str:
    """Normalize names for case/punctuation-insensitive matching (e.g., Control Room Finishing)."""
    s = str(text or "").strip().lower()
    s = re.sub(r"[\s_\-–—/\\]+", " ", s)
    return s.strip()


def _is_control_room_finishing_name(name: Any) -> bool:
    norm = _normalize_match_key(name)
    return "control room" in norm and "finishing" in norm


def _clean_item_title(raw_name: Any) -> str:
    s = str(raw_name or "").strip()
    return re.sub(r"^\d+\s*[-–.]\s*", "", s).strip()


def _classify_engineering_category(
    item_title: str,
    description: str,
    section_hint: str = "",
) -> str:
    """Infer a concise Arabic engineering BOQ category prioritizing the item title over secondary prose."""
    def _match(text: str) -> Optional[str]:
        t = text.lower()
        if not t.strip():
            return None
        # Highest-specificity engineering trades first
        if any(k in t for k in ("شبابيك", "أبواب", "ابواب", "الوميتال", "aluminum", "wood door", "sliding windows")):
            return "نجارة وألوميتال"
        if any(k in t for k in ("انترلوك", "بردورة", "بردورات", "interlock", "concrete curb")):
            return "أعمال موقع عام وأرصفة"
        if any(k in t for k in ("عزل الرطوبة", "عزل رطوبة", "igasol", "buried concrete", "bituminous emulsion")):
            return "عزل رطوبة وأساسات"
        if any(k in t for k in ("عزل مائي", "العزل المائي", "انسومات", "عازل حراري", "خرسانة ميول", "بلاط اسطح", "بلاط أسطح", "insumat", "polystyrene", "mosaic tiles")):
            return "عزل وأعمال أسطح"
        if any(k in t for k in ("طوب اسمنتي", "الطوب الاسمنتي", "قصة الرديم", "قصة الردم", "cement solid blocks")):
            return "مباني وأساسات"
        if any(k in t for k in ("خرسانة مسلحة", "خرسانه مسلحة", "خرسانة مسحة", "reinforced concrete")):
            return "خرسانات مسلحة"
        if any(k in t for k in ("خرسانة عادية", "plain concrete")):
            return "خرسانات عادية"
        if any(k in t for k in ("حفر", "ردم", "excavation", "laying of fill")):
            return "أعمال ترابية وحفر وردم"
        if any(k in t for k in ("حديد تسليح", "rebar", "steel reinforcement")):
            return "حديد تسليح"
        if any(k in t for k in ("طوب أحمر", "طوب احمر", "red clay", "مباني")):
            return "مباني"
        if any(k in t for k in ("محارة", "بياض", "rendered coatings", "plaster")):
            return "بياض ومحارة"
        if any(k in t for k in ("سيراميك", "ceramic", "بورسلين", "رخام", "جرانيت")):
            return "تشطيبات أرضيات وحوائط"
        if any(k in t for k in ("دهان", "دهانات", "acrylic plastic paint", "grivyato", "jotun")):
            return "دهانات"
        return None

    res = _match(item_title)
    if res:
        return res
    res = _match(description)
    if res:
        return res
    if section_hint == "structural":
        return "خرسانات"
    if section_hint == "finishing":
        return "تشطيبات"
    return "تشطيبات"


def normalize_standard_unit(raw_unit: Any, allow_empty: bool = False) -> str:
    """
    Map legacy/Arabic/variant unit strings onto the standardized units list:
    ['m²', 'm³', 'Lot', 'L.M', 'No.', 'KG'].
    """
    s = str(raw_unit or "").strip()
    if not s or s.lower() == "nan":
        return "" if allow_empty else "m²"
    if s in STANDARD_UNITS:
        return s

    low = s.lower()
    if low == "kg" or any(k in low for k in ("kg", "كجم", "كغ", "كيلو", "kilogram")):
        return "KG"
    if any(k in low for k in ("m³", "m3", "م³", "م3", "متر مكعب", "مكعب", "cum", "cbm")):
        return "m³"
    if any(k in low for k in ("m²", "m2", "م²", "م2", "متر مسطح", "متر مربع", "مسطح", "مربع", "sqm")):
        return "m²"
    if any(k in low for k in ("l.m", "lm", "م.ط", "م طولي", "متر طولي", "طولي", "(m)")):
        return "L.M"
    if low in ("m", "م"):
        return "L.M"
    if any(k in low for k in ("lot", "مقطوعية", "مقطوعيه", "مقطوع", "l.s", "ls", "lump")):
        return "Lot"
    if any(k in low for k in ("no.", "no", "num", "عدد", "رقم", "قطعة", "قطعه", "طوبة", "طوبه", "brick", "pcs", "pc", "unit", "each")):
        return "No."

    return "" if allow_empty else "No."


_AR_DIACRITICS_RE = re.compile(r"[\u064B-\u065F\u0670\u0640]")
_CODE_SEQ_RE = re.compile(r"^([A-Za-z\u0600-\u06FF\-_]*?)(\d+)$")


def normalize_ar_text(text: Any) -> str:
    """
    Normalize Arabic & whitespace variants for resilient header and category matching:
      - Strips leading/trailing whitespace & collapses internal whitespace
      - Removes diacritics/tashkeel and tatweel
      - Alef variants (أ/إ/آ/ٱ) -> ا
      - Alef Maqsura (ى) -> ي
      - Ta Marbuta (ة) -> ه
      - Lowercases Latin characters
    """
    s = str(text or "")
    s = s.replace("\u00a0", " ").replace("\u200b", "").replace("\u200c", "").replace("\u200d", "").replace("\u200e", "").replace("\u200f", "")
    s = _AR_DIACRITICS_RE.sub("", s)
    s = s.replace("أ", "ا").replace("إ", "ا").replace("آ", "ا").replace("ٱ", "ا")
    s = s.replace("ى", "ي")
    s = s.replace("ة", "ه")
    s = re.sub(r"\s+", " ", s).strip().lower()
    return s


_NORMALIZED_ITEM_TYPE_MAP: Dict[str, str] = {
    normalize_ar_text(t): t for t in VALID_ITEM_TYPES
}


def get_next_item_code(item_type: str, existing_items: List[Dict[str, Any]]) -> str:
    """
    Generate the next deterministic sequential item code for a given `item_type`:
      - "أساسي إنشاءات"  -> "SA-1", "SA-2", ...
      - "إضافي إنشاءات"  -> "SM-1", "SM-2", ...
      - "أساسي تشطيبات"  -> "FA-1", "FA-2", ...
      - "إضافي تشطيبات"  -> "FM-1", "FM-2", ...
    Scans all existing `code` entries matching `^{PREFIX}(\\d+)$` (case-insensitive),
    finds `max_n = max(numbers, default=0)`, and returns `f"{PREFIX}{max_n + 1}"`.
    """
    norm_type = _NORMALIZED_ITEM_TYPE_MAP.get(normalize_ar_text(item_type), str(item_type or "").strip())
    prefix = ITEM_TYPE_CODE_PREFIX.get(norm_type, ITEM_TYPE_CODE_PREFIX[ITEM_TYPE_ADD_STR])
    pat = re.compile(rf"^{re.escape(prefix)}(\d+)$", re.IGNORECASE)
    numbers: List[int] = []
    for it in (existing_items or []):
        if not isinstance(it, dict):
            continue
        code_s = re.sub(r"\s+", " ", str(it.get("code") or "")).strip()
        m = pat.match(code_s)
        if m:
            try:
                numbers.append(int(m.group(1)))
            except Exception:
                pass
    max_n = max(numbers, default=0)
    return f"{prefix}{max_n + 1}"


_GROUP_RANK_BY_PREFIX: Dict[str, int] = {
    "SA-": 1,
    "FA-": 2,
    "SM-": 3,
    "FM-": 4,
}

_GROUP_RANK_BY_ITEM_TYPE: Dict[str, int] = {
    ITEM_TYPE_CORE_STR: 1,
    ITEM_TYPE_CORE_FIN: 2,
    ITEM_TYPE_ADD_STR: 3,
    ITEM_TYPE_ADD_FIN: 4,
}


def _master_item_sort_key(item: Dict[str, Any]) -> Tuple[int, int, str]:
    """
    Compute canonical engineering sort key `(group_rank, numeric_suffix, item_code)`:
      1 -> أساسي إنشاءات (SA-#)
      2 -> أساسي تشطيبات (FA-#)
      3 -> إضافي إنشاءات (SM-#)
      4 -> إضافي تشطيبات (FM-#)
      5 -> Any other custom prefix
    Prioritizes `item_type` first so category edits always group into their target section.
    """
    code_u = re.sub(r"\s+", " ", str((item or {}).get("code") or "")).strip().upper()
    itype_raw = str((item or {}).get("item_type") or "").strip()
    itype_norm = _NORMALIZED_ITEM_TYPE_MAP.get(normalize_ar_text(itype_raw), itype_raw)

    group_rank = _GROUP_RANK_BY_ITEM_TYPE.get(itype_norm, 5)
    if group_rank == 5:
        for pfx, rnk in _GROUP_RANK_BY_PREFIX.items():
            if code_u.startswith(pfx):
                group_rank = rnk
                break

    m_num = re.search(r"(\d+)$", code_u)
    num_suffix = int(m_num.group(1)) if m_num else 10**9
    return (group_rank, num_suffix, code_u)


def sort_master_database_items(items: Any) -> Any:
    """
    Sort and hierarchically group Items & Unit Rate Database records in canonical order:
      SA-# (1..n) -> FA-# (1..n) -> SM-# (1..n) -> FM-# (1..n) -> custom prefixes.
    Supports both `list[dict]` and `pd.DataFrame`, returning the same type.
    """
    if isinstance(items, pd.DataFrame):
        if items.empty:
            return items.copy()
        records = items.to_dict(orient="records")
        sorted_records = sorted(records, key=_master_item_sort_key)
        return pd.DataFrame(sorted_records, columns=list(items.columns)).reset_index(drop=True)
    if isinstance(items, list):
        valid_dicts = [it for it in items if isinstance(it, dict)]
        return sorted(valid_dicts, key=_master_item_sort_key)
    return items


def _format_item_type_display_label(item_type: str) -> str:
    """Format canonical item_type into clear Arabic section label with hyphen."""
    t = _NORMALIZED_ITEM_TYPE_MAP.get(normalize_ar_text(item_type), str(item_type or "").strip())
    if t == ITEM_TYPE_CORE_STR:
        return "أساسي - إنشاءات"
    if t == ITEM_TYPE_CORE_FIN:
        return "أساسي - تشطيبات"
    if t == ITEM_TYPE_ADD_STR:
        return "إضافي - إنشاءات"
    if t == ITEM_TYPE_ADD_FIN:
        return "إضافي - تشطيبات"
    return t


def relocate_and_reindex_master_items(
    cleaned_rows: List[Dict[str, Any]],
    prev_committed_rows: Optional[List[Dict[str, Any]]] = None,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, str]]]:
    """
    Prompt #54: Auto-relocate items whose category (`item_type`) changed on Save,
    assign matching sequential codes (`SA-#`, `FA-#`, `SM-#`, `FM-#`), close any gaps
    in affected groups, and return `(relocated_rows, moved_items_summary)`.
    """
    prev_type_by_code: Dict[str, str] = {}
    for pr in (prev_committed_rows or []):
        if not isinstance(pr, dict):
            continue
        pc = re.sub(r"\s+", " ", str(pr.get("code") or "")).strip().upper()
        pt_raw = str(pr.get("item_type") or "").strip()
        pt = _NORMALIZED_ITEM_TYPE_MAP.get(normalize_ar_text(pt_raw), pt_raw)
        if pc and pt:
            prev_type_by_code[pc] = pt

    existing_by_type: Dict[str, List[Dict[str, Any]]] = {t: [] for t in VALID_ITEM_TYPES}
    moved_in_by_type: Dict[str, List[Tuple[Dict[str, Any], str, str]]] = {t: [] for t in VALID_ITEM_TYPES}
    other_rows: List[Dict[str, Any]] = []
    affected_types: set = set()

    for row in cleaned_rows:
        if not isinstance(row, dict):
            continue
        it = dict(row)
        code_u = re.sub(r"\s+", " ", str(it.get("code") or "")).strip().upper()
        it_type_raw = str(it.get("item_type") or "").strip()
        it_type = _NORMALIZED_ITEM_TYPE_MAP.get(normalize_ar_text(it_type_raw), it_type_raw)
        if it_type not in ITEM_TYPE_CODE_PREFIX:
            other_rows.append(it)
            continue

        expected_pfx = ITEM_TYPE_CODE_PREFIX[it_type]
        old_type = prev_type_by_code.get(code_u, "")
        prefix_mismatch = bool(code_u) and (not code_u.startswith(expected_pfx))
        type_changed = bool(old_type) and (old_type != it_type)

        if type_changed or prefix_mismatch:
            if old_type in ITEM_TYPE_CODE_PREFIX:
                affected_types.add(old_type)
            else:
                for t_k, p_k in ITEM_TYPE_CODE_PREFIX.items():
                    if code_u.startswith(p_k):
                        affected_types.add(t_k)
                        if not old_type:
                            old_type = t_k
                        break
            affected_types.add(it_type)
            moved_in_by_type[it_type].append((it, code_u, old_type))
        else:
            existing_by_type[it_type].append(it)

    canonical_type_order = (
        ITEM_TYPE_CORE_STR,
        ITEM_TYPE_CORE_FIN,
        ITEM_TYPE_ADD_STR,
        ITEM_TYPE_ADD_FIN,
    )

    final_rows: List[Dict[str, Any]] = []
    moved_summary: List[Dict[str, str]] = []

    for t in canonical_type_order:
        pfx = ITEM_TYPE_CODE_PREFIX[t]
        staying = sorted(existing_by_type[t], key=_master_item_sort_key)
        incoming = moved_in_by_type[t]
        group_items: List[Tuple[Dict[str, Any], Optional[Tuple[str, str]]]] = (
            [(x, None) for x in staying] + [(x, (old_c, old_t)) for (x, old_c, old_t) in incoming]
        )

        if t in affected_types:
            for seq_idx, (it_obj, move_meta) in enumerate(group_items, start=1):
                new_code = f"{pfx}{seq_idx}"
                it_obj["code"] = new_code
                it_obj["item_type"] = t
                final_rows.append(it_obj)
                if move_meta is not None:
                    old_c, old_t = move_meta
                    moved_summary.append({
                        "old_code": old_c,
                        "new_code": new_code,
                        "name": str(it_obj.get("category") or it_obj.get("description") or new_code).strip(),
                        "old_type": old_t,
                        "new_type": t,
                        "new_type_label": _format_item_type_display_label(t),
                    })
        else:
            for it_obj, _ in group_items:
                final_rows.append(it_obj)

    final_rows.extend(other_rows)
    return final_rows, moved_summary


def reorder_master_item_within_category(
    items: List[Dict[str, Any]],
    target_code: str,
    direction: str,
) -> Tuple[List[Dict[str, Any]], Optional[str], bool]:
    """
    Prompt #56: Move a single item one step up ('up') or down ('down') STRICTLY within
    its own category (`أساسي إنشاءات`, `أساسي تشطيبات`, `إضافي إنشاءات`, `إضافي تشطيبات`),
    re-indexing sequential display codes (`SA-1..N`, `FA-1..N`, `SM-1..N`, `FM-1..N`)
    while preserving every item's immutable `formula_key`, name, description, unit, and rate.

    Returns `(reordered_rows, new_target_code, moved_bool)`.
    """
    dir_norm = str(direction or "").strip().lower()
    t_code = re.sub(r"\s+", " ", str(target_code or "")).strip().upper()
    if dir_norm not in ("up", "down") or not t_code:
        return [dict(r) for r in (items or []) if isinstance(r, dict)], None, False

    canonical_order = [
        ITEM_TYPE_CORE_STR,
        ITEM_TYPE_CORE_FIN,
        ITEM_TYPE_ADD_STR,
        ITEM_TYPE_ADD_FIN,
    ]
    grouped: Dict[str, List[Dict[str, Any]]] = {t: [] for t in canonical_order}
    other_rows: List[Dict[str, Any]] = []

    for row in (items or []):
        if not isinstance(row, dict):
            continue
        it = dict(row)
        raw_t = str(it.get("item_type") or "").strip()
        norm_t = _NORMALIZED_ITEM_TYPE_MAP.get(normalize_ar_text(raw_t), raw_t)
        if norm_t in grouped:
            it["item_type"] = norm_t
            grouped[norm_t].append(it)
        else:
            other_rows.append(it)

    moved = False
    new_target_code: Optional[str] = None

    for cat_type in canonical_order:
        grp = grouped[cat_type]
        idx_found = -1
        for i, it in enumerate(grp):
            cu = re.sub(r"\s+", " ", str(it.get("code") or "")).strip().upper()
            if cu == t_code:
                idx_found = i
                break
        if idx_found < 0:
            continue

        # Strict intra-category boundary enforcement
        swap_idx = idx_found - 1 if dir_norm == "up" else idx_found + 1
        if swap_idx < 0 or swap_idx >= len(grp):
            return [dict(r) for r in (items or []) if isinstance(r, dict)], None, False

        grp[idx_found], grp[swap_idx] = grp[swap_idx], grp[idx_found]
        pfx = ITEM_TYPE_CODE_PREFIX[cat_type]
        for seq_i, it_obj in enumerate(grp, start=1):
            it_obj["code"] = f"{pfx}{seq_i}"
            it_obj["item_type"] = cat_type
        new_target_code = grp[swap_idx]["code"]
        moved = True
        break

    if not moved:
        return [dict(r) for r in (items or []) if isinstance(r, dict)], None, False

    final_rows: List[Dict[str, Any]] = []
    for cat_type in canonical_order:
        final_rows.extend(grouped[cat_type])
    final_rows.extend(other_rows)
    return final_rows, new_target_code, True


def assign_sequential_codes(
    existing_rows: List[Dict[str, Any]],
    imported_rows: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """
    Assign unique sequential item codes (`كود البند`) to imported rows using the
    standardized engineering prefixes (`SA-#`, `SM-#`, `FA-#`, `FM-#`):
      - Any imported row with a blank code OR a code colliding with an existing/earlier code
        automatically receives `get_next_item_code(row_item_type, accumulated_rows)`.
      - Manually supplied unique codes are normalized to uppercase (`code.strip().upper()`).
    """
    def _norm_code_key(raw_c: Any) -> str:
        return re.sub(r"\s+", " ", str(raw_c or "")).strip().upper()

    accumulated: List[Dict[str, Any]] = [dict(r) for r in (existing_rows or []) if isinstance(r, dict)]
    used_codes: set = set()
    for r in accumulated:
        ck = _norm_code_key(r.get("code"))
        if ck:
            used_codes.add(ck)

    result: List[Dict[str, Any]] = []
    for raw_r in (imported_rows or []):
        if not isinstance(raw_r, dict):
            continue
        r_copy = dict(raw_r)
        raw_c = _norm_code_key(r_copy.get("code"))
        row_type = _NORMALIZED_ITEM_TYPE_MAP.get(
            normalize_ar_text(r_copy.get("item_type")),
            str(r_copy.get("item_type") or "").strip(),
        )
        if row_type not in VALID_ITEM_TYPES:
            row_type = ITEM_TYPE_ADD_STR
        if not raw_c or raw_c in used_codes:
            cand = get_next_item_code(row_type, accumulated)
            while _norm_code_key(cand) in used_codes:
                m_c = _CODE_SEQ_RE.match(cand)
                if m_c:
                    cand = f"{m_c.group(1)}{int(m_c.group(2)) + 1}"
                else:
                    cand = f"{cand}-1"
            r_copy["code"] = cand
            used_codes.add(_norm_code_key(cand))
        else:
            r_copy["code"] = raw_c
            used_codes.add(raw_c)
        accumulated.append(r_copy)
        result.append(r_copy)
    return result


def validate_master_template_rows(rows: List[Dict[str, Any]]) -> List[str]:
    """
    Validate all 6 mandatory fields for every row before saving to Master BOQ Store:
      - code: non-empty trimmed string
      - item_type: must belong to VALID_ITEM_TYPES (4 approved engineering options)
      - category: non-empty trimmed string
      - description: non-empty trimmed string
      - unit: non-empty and must belong to STANDARD_UNITS
      - unit_price: valid numeric value strictly > 0
    Returns a list of Arabic error strings (empty list means all rows are valid).
    """
    errors: List[str] = []
    for idx, raw_r in enumerate(rows, start=1):
        if not isinstance(raw_r, dict):
            continue
        missing: List[str] = []
        code_val = re.sub(r"\s+", " ", str(raw_r.get("code") or "")).strip().upper()
        if not code_val or code_val == "NAN":
            missing.append("كود البند")

        type_norm = _NORMALIZED_ITEM_TYPE_MAP.get(normalize_ar_text(raw_r.get("item_type")), "")
        if type_norm not in VALID_ITEM_TYPES:
            missing.append("نوع البند")

        cat_val = str(raw_r.get("category") or raw_r.get("اسم البند") or raw_r.get("التصنيف الرئيسي") or "").strip()
        if not cat_val or cat_val.lower() == "nan":
            missing.append("اسم البند")

        desc_val = str(raw_r.get("description") or "").strip()
        if not desc_val or desc_val.lower() == "nan":
            missing.append("توصيف البند الهندسي")

        unit_raw = str(raw_r.get("unit") or "").strip()
        unit_norm = normalize_standard_unit(unit_raw, allow_empty=True)
        if not unit_norm or unit_norm not in STANDARD_UNITS:
            missing.append("وحدة القياس")

        price_val = _safe_float(raw_r.get("unit_price"), -1.0)
        if price_val <= 0.0:
            missing.append("سعر الوحدة (> 0)")

        if missing:
            row_tag = f"الصف رقم {idx}" + (f" (كود {code_val})" if code_val else "")
            errors.append(f"{row_tag}: ينقصه ({'، '.join(missing)})")
    return errors


def get_incomplete_boq_item_codes(rows: List[Dict[str, Any]]) -> List[str]:
    """
    Inspect all rows in the Master BOQ table and collect the exact `كود البند` (`code`)
    of every row missing any mandatory field:
      - `item_type` (`نوع البند`) must be in `VALID_ITEM_TYPES`
      - `category` (`اسم البند`) must be non-empty trimmed text
      - `description` (`توصيف البند الهندسي`) must be non-empty trimmed text
      - `unit` (`وحدة القياس`) must be in `STANDARD_UNITS`
      - `unit_price` (`سعر الوحدة (ج.م)`) must be strictly > 0
      - `code` (`كود البند`) must be non-empty (falls back to `صف رقم X` if code itself is blank)

    Persists the extracted list in `st.session_state["master_boq_incomplete_codes"]` when active.
    """
    incomplete_codes: List[str] = []
    for idx, raw_r in enumerate(rows or [], start=1):
        if not isinstance(raw_r, dict):
            continue
        code_val = re.sub(r"\s+", " ", str(raw_r.get("code") or "")).strip().upper()
        code_missing = (not code_val) or (code_val == "NAN")

        type_norm = _NORMALIZED_ITEM_TYPE_MAP.get(normalize_ar_text(raw_r.get("item_type")), "")
        type_missing = type_norm not in VALID_ITEM_TYPES

        cat_val = str(raw_r.get("category") or "").strip()
        cat_missing = (not cat_val) or (cat_val.lower() == "nan")

        desc_val = str(raw_r.get("description") or "").strip()
        desc_missing = (not desc_val) or (desc_val.lower() == "nan")

        unit_raw = str(raw_r.get("unit") or "").strip()
        unit_norm = normalize_standard_unit(unit_raw, allow_empty=True)
        unit_missing = (not unit_norm) or (unit_norm not in STANDARD_UNITS)

        price_val = _safe_float(raw_r.get("unit_price"), -1.0)
        price_missing = price_val <= 0.0

        if code_missing or type_missing or cat_missing or desc_missing or unit_missing or price_missing:
            incomplete_codes.append(f"صف رقم {idx}" if code_missing else code_val)

    if st is not None:
        try:
            st.session_state["master_boq_incomplete_codes"] = list(incomplete_codes)
        except Exception:
            pass
    return incomplete_codes


def find_duplicate_boq_codes(rows: List[Dict[str, Any]]) -> List[str]:
    """
    Detect duplicate non-empty `كود البند` (`code`) values across all rows using
    case-insensitive and whitespace-normalized comparison:
      `re.sub(r'\\s+', ' ', str(code)).strip().upper()`
    so variants like `"c-33"`, `"C-33"`, and `" C-33 "` are recognized as identical.

    Returns an ordered list of normalized codes appearing more than once, and
    persists it into `st.session_state["master_boq_duplicate_codes"]` when active.
    """
    counts: Dict[str, int] = {}
    duplicates: List[str] = []
    seen_dup: set = set()
    for raw_r in (rows or []):
        if not isinstance(raw_r, dict):
            continue
        raw_code = raw_r.get("code")
        if raw_code is None:
            continue
        norm_code = re.sub(r"\s+", " ", str(raw_code)).strip().upper()
        if not norm_code or norm_code == "NAN":
            continue
        counts[norm_code] = counts.get(norm_code, 0) + 1
        if counts[norm_code] > 1 and norm_code not in seen_dup:
            seen_dup.add(norm_code)
            duplicates.append(norm_code)

    if st is not None:
        try:
            st.session_state["master_boq_duplicate_codes"] = list(duplicates)
        except Exception:
            pass
    return duplicates


def format_duplicate_boq_codes_warning(duplicate_codes: List[str]) -> str:
    """Format the RTL Arabic duplicate-code rejection message."""
    cleaned = [str(c).strip() for c in (duplicate_codes or []) if str(c).strip()]
    joined_duplicate_codes = "، ".join(cleaned)
    return (
        f"⚠️ خطأ: كود البند ({joined_duplicate_codes}) موجود مسبقاً في المخزن المركزي "
        f"ولا يمكن تكراره — يرجى إدخال كود فريد غير مكرر"
    )


def format_incomplete_boq_codes_ar(codes: List[str]) -> str:
    """
    Format incomplete item codes cleanly in Arabic:
      - Single incomplete item:   "بند C-34"
      - Multiple incomplete items: "بند C-34، وبند C-45، وبند C-46"
    """
    cleaned = [str(c).strip() for c in (codes or []) if str(c).strip()]
    if not cleaned:
        return ""
    parts = [c if c.startswith("صف رقم") else f"بند {c}" for c in cleaned]
    if len(parts) == 1:
        return parts[0]
    return "، و".join(parts)


MASTER_BOQ_BASE_LOCK_MESSAGE: str = (
    "⚠️ لن يتم التعامل مع أي قسم بدون عمل حفظ في المخزن المركزي في قسم إدارة القوالب والأسعار المركزية"
)


def get_master_boq_lock_warning_message(
    codes: Optional[List[str]] = None,
    duplicate_codes: Optional[List[str]] = None,
) -> str:
    """Build the RTL Arabic global section-lock warning message naming exact duplicate or incomplete item codes."""
    active_dups: List[str] = []
    if duplicate_codes is not None:
        active_dups = [str(c).strip() for c in duplicate_codes if str(c).strip()]
    elif st is not None:
        try:
            raw_dups = st.session_state.get("master_boq_duplicate_codes") or []
            if isinstance(raw_dups, (list, tuple)):
                active_dups = [str(c).strip() for c in raw_dups if str(c).strip()]
        except Exception:
            active_dups = []

    if active_dups:
        return format_duplicate_boq_codes_warning(active_dups)

    active_codes: List[str] = []
    if codes is not None:
        active_codes = [str(c).strip() for c in codes if str(c).strip()]
    elif st is not None:
        try:
            raw_codes = st.session_state.get("master_boq_incomplete_codes") or []
            if isinstance(raw_codes, (list, tuple)):
                active_codes = [str(c).strip() for c in raw_codes if str(c).strip()]
        except Exception:
            active_codes = []

    if active_codes:
        formatted = format_incomplete_boq_codes_ar(active_codes)
        return (
            f"⚠️ تم غلق جميع الأقسام لاستكمال إدخال الخانات في: {formatted} "
            f"— لن يتم التعامل مع أي قسم بدون عمل حفظ في المخزن المركزي"
        )
    if st is not None:
        try:
            if bool(st.session_state.get("master_boq_edit_mode", False)):
                return (
                    "⚠️ لا يمكن الانتقال إلى قسم آخر أثناء تفعيل وضع التعديل في قاعدة البيانات — "
                    "يجب الضغط أولاً على (✅ اعتماد وحفظ التعديلات) أو (↩️ تراجع وقفل الجدول)."
                )
        except Exception:
            pass
    return MASTER_BOQ_BASE_LOCK_MESSAGE


def is_master_boq_edit_mode_active() -> bool:
    """Return True whenever Edit Mode (`وضع التعديل`) is currently active in Items & Unit Rate Database."""
    if st is None:
        return False
    try:
        return bool(st.session_state.get("master_boq_edit_mode", False))
    except Exception:
        return False


def is_master_boq_hard_error_locked() -> bool:
    """Return True ONLY when the Master BOQ Store has incomplete rows or duplicate item codes requiring top-of-page error gating."""
    if st is None:
        return False
    try:
        return bool(
            st.session_state.get("master_boq_has_incomplete_rows", False)
            or st.session_state.get("master_boq_has_duplicate_codes", False)
        )
    except Exception:
        return False


def is_master_boq_locked() -> bool:
    """Return True whenever the Master BOQ Store has incomplete rows, duplicate codes, OR active Edit Mode locking navigation."""
    if st is None:
        return False
    try:
        return bool(
            st.session_state.get("master_boq_has_incomplete_rows", False)
            or st.session_state.get("master_boq_has_duplicate_codes", False)
            or st.session_state.get("master_boq_edit_mode", False)
        )
    except Exception:
        return False


def request_master_boq_lock_alert() -> None:
    """Queue a one-shot global lock audio beep + centered warning overlay across a Streamlit rerun/callback."""
    if st is None:
        return
    try:
        st.session_state["boq_global_lock_alert_pending"] = {
            "created_at": time.time(),
            "nonce": uuid.uuid4().hex[:8],
        }
    except Exception:
        pass


def _render_zero_height_html(html_str: str) -> None:
    """Render a zero-height HTML/JS snippet safely via `components_shim` or `streamlit.components.v1`."""
    if st is None:
        return
    try:
        from modules.iframe_helper import components_shim as _components
        _components.html(html_str, height=0)
    except Exception:
        try:
            import streamlit.components.v1 as _st_components
            _st_components.html(html_str, height=0)
        except Exception:
            pass


def play_master_boq_lock_beep(trigger_ts: Optional[float] = None) -> None:
    """Play a crisp Web Audio API double-beep warning tone (440Hz -> 330Hz) on every blocked attempt."""
    ts_val = trigger_ts if trigger_ts is not None else time.time()
    nonce = f"{ts_val:.6f}_{uuid.uuid4().hex[:6]}"
    _render_zero_height_html(
        f"""
        <script>
        // boq_global_lock_beep: {nonce}
        (function() {{
          try {{
            const pWin = window.parent || window;
            const AudioCtx = pWin.AudioContext || pWin.webkitAudioContext || window.AudioContext || window.webkitAudioContext;
            if (!AudioCtx) return;
            const ctx = new AudioCtx();
            if (ctx.state === 'suspended') ctx.resume();
            const now = ctx.currentTime;
            const freqs = [440, 330];
            freqs.forEach(function(freq, idx) {{
              const startAt = now + idx * 0.16;
              const osc = ctx.createOscillator();
              const gain = ctx.createGain();
              osc.type = 'triangle';
              osc.frequency.setValueAtTime(freq, startAt);
              gain.gain.setValueAtTime(0.001, startAt);
              gain.gain.linearRampToValueAtTime(0.30, startAt + 0.015);
              gain.gain.exponentialRampToValueAtTime(0.001, startAt + 0.14);
              osc.connect(gain);
              gain.connect(ctx.destination);
              osc.start(startAt);
              osc.stop(startAt + 0.15);
            }});
          }} catch (e) {{}}
        }})();
        </script>
        """
    )


def is_deletable_additional_boq_code(code: Any) -> bool:
    """Return True ONLY for manual/additional items (`SM-#` or `FM-#`). Core `SA-#`/`FA-#` items are strictly protected."""
    cu = re.sub(r"\s+", " ", str(code or "")).strip().upper()
    return cu.startswith(("SM-", "FM-"))


def _delete_additional_item_from_master_db(item_code: str) -> Tuple[bool, str, List[Dict[str, Any]]]:
    """
    Safely delete a single additional/manual item (`SM-#` or `FM-#`) from `data/boq_templates_master.json`,
    re-sort remaining items via `sort_master_database_items`, and persist synchronously to disk.
    Hard-rejects any attempt to delete core `SA-#` or `FA-#` items.
    """
    code_u = re.sub(r"\s+", " ", str(item_code or "")).strip().upper()
    if not is_deletable_additional_boq_code(code_u):
        return False, "⚠️ لا يمكن حذف البنود الأساسية (SA-# / FA-#) — الحذف متاح للبنود الإضافية (SM-# / FM-#) فقط.", []

    fresh_store = load_master_templates(force_reload=True)
    fresh_tpls = fresh_store.setdefault("templates", {})
    cur_tpl = fresh_tpls.get(CORE_TEMPLATE_ID, {})
    cur_items = cur_tpl.get("items", []) if isinstance(cur_tpl, dict) and isinstance(cur_tpl.get("items"), list) else []

    remaining = [
        it for it in cur_items
        if isinstance(it, dict) and re.sub(r"\s+", " ", str(it.get("code") or "")).strip().upper() != code_u
    ]
    if len(remaining) == len(cur_items):
        return False, f"⚠️ البند ({code_u}) غير موجود في قاعدة البيانات.", cur_items

    sorted_remaining = sort_master_database_items(remaining)
    fresh_tpls[CORE_TEMPLATE_ID] = {
        "name": CORE_TEMPLATE_NAME,
        "is_default": True,
        "scope": "all",
        "source": str(cur_tpl.get("source") or CORE_TEMPLATE_SOURCE),
        "items": sorted_remaining,
    }
    ok = save_master_templates(fresh_store)
    if not ok:
        return False, "⚠️ تعذر حفظ التغييرات في ملف قاعدة البيانات data/boq_templates_master.json.", cur_items
    return True, f"✅ تم حذف البند الإضافي ({code_u}) من قاعدة البيانات بنجاح", sorted_remaining


def play_delete_confirm_warning_beep(trigger_ts: Optional[float] = None) -> None:
    """Play a distinct two-tone Web Audio API warning alert (880Hz -> 660Hz) when delete confirmation opens."""
    ts_val = trigger_ts if trigger_ts is not None else time.time()
    nonce = f"{ts_val:.6f}_{uuid.uuid4().hex[:6]}"
    _render_zero_height_html(
        f"""
        <script>
        // boq_delete_confirm_beep: {nonce}
        (function() {{
          try {{
            const pWin = window.parent || window;
            const nowMs = Date.now();
            if (pWin.__mboqLastDelBeepMs && (nowMs - pWin.__mboqLastDelBeepMs) < 450) return;
            pWin.__mboqLastDelBeepMs = nowMs;
            const AudioCtx = pWin.AudioContext || pWin.webkitAudioContext || window.AudioContext || window.webkitAudioContext;
            if (!AudioCtx) return;
            const ctx = new AudioCtx();
            if (ctx.state === 'suspended') ctx.resume();
            const now = ctx.currentTime;
            [880, 660].forEach(function(freq, idx) {{
              const t0 = now + idx * 0.14;
              const osc = ctx.createOscillator();
              const gain = ctx.createGain();
              osc.type = 'triangle';
              osc.frequency.setValueAtTime(freq, t0);
              gain.gain.setValueAtTime(0.001, t0);
              gain.gain.linearRampToValueAtTime(0.30, t0 + 0.015);
              gain.gain.exponentialRampToValueAtTime(0.001, t0 + 0.12);
              osc.connect(gain);
              gain.connect(ctx.destination);
              osc.start(t0);
              osc.stop(t0 + 0.13);
            }});
          }} catch (e) {{}}
        }})();
        </script>
        """
    )


def play_delete_warning_beep(trigger_ts: float) -> None:
    """Play a crisp Web Audio API warning beep (520Hz -> 340Hz triangle) once per row delete click."""
    _render_zero_height_html(
        f"""
        <script>
        // trigger_id: {trigger_ts}
        (function() {{
          try {{
            const pWin = window.parent || window;
            const AudioCtx = pWin.AudioContext || pWin.webkitAudioContext || window.AudioContext || window.webkitAudioContext;
            if (!AudioCtx) return;
            const ctx = new AudioCtx();
            if (ctx.state === 'suspended') ctx.resume();
            const now = ctx.currentTime;

            const osc = ctx.createOscillator();
            const gain = ctx.createGain();
            osc.type = "triangle";
            osc.frequency.setValueAtTime(520, now);
            osc.frequency.exponentialRampToValueAtTime(340, now + 0.18);

            gain.gain.setValueAtTime(0.28, now);
            gain.gain.exponentialRampToValueAtTime(0.001, now + 0.22);

            osc.connect(gain);
            gain.connect(ctx.destination);
            osc.start(now);
            osc.stop(now + 0.23);
          }} catch (e) {{}}
        }})();
        </script>
        """
    )


def _inject_parent_global_lock_guard(
    locked: bool,
    incomplete_codes: Optional[List[str]] = None,
    duplicate_codes: Optional[List[str]] = None,
    edit_mode: bool = False,
) -> None:
    """
    Sync Python lock state (`master_boq_has_incomplete_rows`, `master_boq_incomplete_codes`,
    `master_boq_has_duplicate_codes`, `master_boq_duplicate_codes`, and `master_boq_edit_mode`)
    to `window.parent.__ecpMasterBoqGlobalLock` and install a single capture-phase DOM interceptor
    + `beforeunload` guard so any click/navigation outside the Master BOQ editing zone (including
    sidebar module switching, tabs, and collapsing the expander) is immediately blocked with an
    audible warning beep (880Hz -> 660Hz), centered 3s warning overlay, and smooth scroll back to
    the Edit Control Bar (`✅ اعتماد وحفظ التعديلات` / `↩️ تراجع وقفل الجدول`).
    """
    _edit_mode_msg = (
        "⚠️ لن يتم السماح بالانتقال إلى قسم آخر — يرجى الضغط على "
        "(✅ اعتماد وحفظ التعديلات) أو (↩️ تراجع وقفل الجدول) أولاً."
    )
    payload_json = json.dumps(
        {
            "python_locked": bool(locked),
            "edit_mode": bool(edit_mode),
            "python_codes": [str(c).strip() for c in (incomplete_codes or []) if str(c).strip()],
            "python_dup_codes": [str(c).strip() for c in (duplicate_codes or []) if str(c).strip()],
            "base_msg": MASTER_BOQ_BASE_LOCK_MESSAGE,
            "edit_mode_msg": _edit_mode_msg,
            "nonce": uuid.uuid4().hex[:8],
        },
        ensure_ascii=False,
    ).replace("</", "<\\/")
    _render_zero_height_html(
        f"""
        <script>
        (function() {{
          try {{
            const pWin = window.parent || window;
            const pDoc = pWin.document || document;
            const data = {payload_json};

            if (!pWin.__ecpMasterBoqGlobalLock) {{
              pWin.__ecpMasterBoqGlobalLock = {{
                pythonLocked: false,
                editMode: false,
                pythonCodes: [],
                pythonDuplicateCodes: [],
                liveCodes: [],
                liveDuplicateCodes: [],
                lastAlertTs: 0,
                baseMsg: data.base_msg,
                editModeMsg: data.edit_mode_msg
              }};
            }}
            const state = pWin.__ecpMasterBoqGlobalLock;
            state.pythonLocked = !!data.python_locked;
            state.editMode = !!data.edit_mode;
            state.pythonCodes = Array.isArray(data.python_codes) ? data.python_codes.slice() : [];
            state.pythonDuplicateCodes = Array.isArray(data.python_dup_codes) ? data.python_dup_codes.slice() : [];
            state.baseMsg = data.base_msg || state.baseMsg;
            state.editModeMsg = data.edit_mode_msg || state.editModeMsg;
            if (!state.pythonLocked && (!state.liveCodes || state.liveCodes.length === 0)) {{
              state.liveCodes = [];
            }}
            if (!state.pythonLocked && (!state.liveDuplicateCodes || state.liveDuplicateCodes.length === 0)) {{
              state.liveDuplicateCodes = [];
            }}

            // ── Browser Tab Close / Refresh Guard (beforeunload) while Edit Mode is active ──
            if (state.editMode) {{
              if (!pWin.__ecpMasterBoqBeforeUnloadHandler) {{
                pWin.__ecpMasterBoqBeforeUnloadHandler = function(e) {{
                  if (pWin.__ecpMasterBoqGlobalLock && pWin.__ecpMasterBoqGlobalLock.editMode) {{
                    e.preventDefault();
                    e.returnValue = '';
                    return '';
                  }}
                }};
                pWin.addEventListener('beforeunload', pWin.__ecpMasterBoqBeforeUnloadHandler);
              }}
            }} else {{
              if (pWin.__ecpMasterBoqBeforeUnloadHandler) {{
                try {{ pWin.removeEventListener('beforeunload', pWin.__ecpMasterBoqBeforeUnloadHandler); }} catch (e) {{}}
                pWin.__ecpMasterBoqBeforeUnloadHandler = null;
              }}
              try {{ pWin.onbeforeunload = null; }} catch (e) {{}}
            }}

            function formatCodesAr(codes) {{
              const cleaned = (codes || []).map(function(c) {{ return String(c || '').trim(); }}).filter(Boolean);
              if (!cleaned.length) return '';
              const parts = cleaned.map(function(c) {{
                return c.indexOf('صف رقم') === 0 ? c : ('بند ' + c);
              }});
              return parts.length === 1 ? parts[0] : parts.join('، و');
            }}

            function buildMsg() {{
              const dupCodes = (state.liveDuplicateCodes && state.liveDuplicateCodes.length > 0)
                ? state.liveDuplicateCodes
                : (state.pythonDuplicateCodes || []);
              if (dupCodes.length > 0) {{
                return '⚠️ خطأ: كود البند (' + dupCodes.join('، ') + ') موجود مسبقاً في المخزن المركزي ولا يمكن تكراره — يرجى إدخال كود فريد غير مكرر';
              }}
              const codes = (state.liveCodes && state.liveCodes.length > 0) ? state.liveCodes : (state.pythonCodes || []);
              if (codes.length > 0) {{
                return '⚠️ تم غلق جميع الأقسام لاستكمال إدخال الخانات في: ' + formatCodesAr(codes) + ' — لن يتم التعامل مع أي قسم بدون عمل حفظ في المخزن المركزي';
              }}
              if (state.editMode) {{
                return state.editModeMsg || '⚠️ لن يتم السماح بالانتقال إلى قسم آخر — يرجى الضغط على (✅ اعتماد وحفظ التعديلات) أو (↩️ تراجع وقفل الجدول) أولاً.';
              }}
              return state.baseMsg || '⚠️ لن يتم التعامل مع أي قسم بدون عمل حفظ في المخزن المركزي في قسم إدارة القوالب والأسعار المركزية';
            }}

            function playBeep() {{
              try {{
                const AudioCtx = pWin.AudioContext || pWin.webkitAudioContext || window.AudioContext || window.webkitAudioContext;
                if (!AudioCtx) return;
                const ctx = new AudioCtx();
                if (ctx.state === 'suspended') ctx.resume();
                const now = ctx.currentTime;
                [880, 660].forEach(function(freq, idx) {{
                  const t0 = now + idx * 0.16;
                  const osc = ctx.createOscillator();
                  const gain = ctx.createGain();
                  osc.type = 'sawtooth';
                  osc.frequency.setValueAtTime(freq, t0);
                  gain.gain.setValueAtTime(0.001, t0);
                  gain.gain.linearRampToValueAtTime(0.22, t0 + 0.015);
                  gain.gain.exponentialRampToValueAtTime(0.001, t0 + 0.14);
                  osc.connect(gain);
                  gain.connect(ctx.destination);
                  osc.start(t0);
                  osc.stop(t0 + 0.15);
                }});
              }} catch (e) {{}}
            }}

            function showOverlay(msg) {{
              try {{
                const STYLE_ID = 'boq-global-lock-overlay-style';
                const BOX_ID = 'boq-nav-lock-warning';
                const old = pDoc.getElementById(BOX_ID) || pDoc.getElementById('boq-global-lock-overlay-live');
                if (old) old.remove();
                if (!pDoc.getElementById(STYLE_ID)) {{
                  const stEl = pDoc.createElement('style');
                  stEl.id = STYLE_ID;
                  stEl.textContent =
                    '@keyframes boqLockPulseLive{{0%{{opacity:1;transform:translate(-50%,-50%) scale(1.02);}}82%{{opacity:1;transform:translate(-50%,-50%) scale(1);}}100%{{opacity:0;pointer-events:none;}}}}' +
                    '.boq-global-lock-overlay-live{{position:fixed;top:50%;left:50%;transform:translate(-50%,-50%);z-index:9999999;background-color:#7f1d1d;color:#ffffff;border:3px solid #f59e0b;border-radius:14px;padding:20px 30px;font-size:18px;font-weight:800;line-height:1.65;text-align:center;direction:rtl;max-width:min(92vw,760px);font-family:Segoe UI,Cairo,Tahoma,sans-serif;box-shadow:0 16px 40px rgba(0,0,0,0.55);animation:boqLockPulseLive 3.0s forwards;pointer-events:none;}}';
                  (pDoc.head || pDoc.documentElement).appendChild(stEl);
                }}
                const box = pDoc.createElement('div');
                box.id = BOX_ID;
                box.className = 'boq-global-lock-overlay boq-global-lock-overlay-live';
                box.textContent = msg;
                pDoc.body.appendChild(box);
                setTimeout(function() {{
                  try {{ if (box && box.parentNode) box.remove(); }} catch (e) {{}}
                }}, 3050);
              }} catch (e) {{}}
            }}

            function scrollBackToEditBar() {{
              try {{
                const editAnchor = pDoc.getElementById('master-boq-edit-control-bar') || pDoc.querySelector('.ecp-master-boq-unlocked-zone');
                if (editAnchor && editAnchor.scrollIntoView) {{
                  editAnchor.scrollIntoView({{ behavior: 'smooth', block: 'center' }});
                }}
              }} catch (e) {{}}
            }}

            state.triggerAlert = function(customMsg) {{
              const nowMs = Date.now();
              if (nowMs - (state.lastAlertTs || 0) < 260) return;
              state.lastAlertTs = nowMs;
              playBeep();
              showOverlay(customMsg || buildMsg());
              if (state.editMode) {{
                scrollBackToEditBar();
              }}
            }};
            state.isLocked = function() {{
              return Boolean(
                state.pythonLocked
                || state.editMode
                || (state.liveDuplicateCodes && state.liveDuplicateCodes.length > 0)
                || (state.liveCodes && state.liveCodes.length > 0)
              );
            }};

            function findMasterExpander() {{
              const marker = pDoc.querySelector('.ecp-master-boq-unlocked-zone');
              return marker ? marker.closest('[data-testid="stExpander"]') : null;
            }}

            function isTargetAllowed(target) {{
              if (!target || !target.closest) return true;
              if (target.closest('#boq-margin-scroll-arrows, #boq-margin-up-btn, #boq-margin-down-btn, .mboq-quick-nav-btn')) return true;
              if (target.closest('#mboq-row-delete-confirm-modal')) return true;
              if (target.closest('[data-testid="stDialog"], [role="dialog"]')) return true;
              if (target.closest('[data-baseweb="popover"], [data-baseweb="menu"]')) return true;
              if (target.closest('[data-testid="stExpandSidebarButton"], [data-testid="stSidebarCollapsedControl"], [data-testid="stSidebarCollapseButton"]')) return true;
              const masterExp = findMasterExpander();
              if (masterExp && masterExp.contains(target)) {{
                // Block collapsing the Master BOQ expander header while locked
                const directSummary = masterExp.querySelector('details > summary');
                if (directSummary && (target === directSummary || directSummary.contains(target))) {{
                  return false;
                }}
                return true;
              }}
              return false;
            }}

            function isInteractiveTarget(target) {{
              if (!target || !target.closest) return false;
              return Boolean(target.closest(
                'summary, button, a, input, select, textarea, label, [role="button"], [role="tab"], [role="radio"], [role="checkbox"], [data-baseweb="select"], [data-testid="stExpander"], [data-testid="stSidebar"] [role="radiogroup"]'
              ));
            }}

            if (!pWin.__ecpMasterBoqLockListenerInstalled) {{
              pWin.__ecpMasterBoqLockListenerInstalled = true;
              pDoc.addEventListener('click', function(ev) {{
                const stObj = pWin.__ecpMasterBoqGlobalLock;
                if (!stObj || !stObj.isLocked()) return;
                if (isTargetAllowed(ev.target)) return;
                if (!isInteractiveTarget(ev.target)) return;
                ev.preventDefault();
                ev.stopPropagation();
                ev.stopImmediatePropagation();
                stObj.triggerAlert();
              }}, true);

              pDoc.addEventListener('mousedown', function(ev) {{
                const stObj = pWin.__ecpMasterBoqGlobalLock;
                if (!stObj || !stObj.isLocked()) return;
                if (isTargetAllowed(ev.target)) return;
                if (ev.target && ev.target.closest && ev.target.closest('[data-baseweb="select"], input, textarea, select')) {{
                  ev.preventDefault();
                  ev.stopPropagation();
                  ev.stopImmediatePropagation();
                  stObj.triggerAlert();
                }}
              }}, true);

              pDoc.addEventListener('keydown', function(ev) {{
                if (ev.key !== 'Enter' && ev.key !== ' ') return;
                const stObj = pWin.__ecpMasterBoqGlobalLock;
                if (!stObj || !stObj.isLocked()) return;
                if (isTargetAllowed(ev.target)) return;
                if (!isInteractiveTarget(ev.target)) return;
                ev.preventDefault();
                ev.stopPropagation();
                ev.stopImmediatePropagation();
                stObj.triggerAlert();
              }}, true);
            }}
          }} catch (e) {{}}
        }})();
        </script>
        """
    )


def _inject_master_boq_quick_nav_js(module_key: str, editor_ver: int = 0) -> None:
    """
    Inject and maintain the vertical floating side toolbar (`#boq-margin-scroll-arrows`)
    on `window.parent.document.body` containing `#boq-margin-up-btn` (`⬆️`) stacked above
    `#boq-margin-down-btn` (`⬇️`), positioned cleanly in the right-side margin gap between
    the Master BOQ table edge and the sidebar/floating calculator area.

    - Pure client-side DOM/JS buttons (`type="button"` with `preventDefault` + `stopPropagation`)
      so clicks NEVER submit a form or trigger a Streamlit rerun ("جاري التحميل").
    - Cleans up any stale listeners/observers/elements via `window.parent.__boqScrollCleanup`
      and re-binds dynamically to freshly mounted DOM nodes after every save/rerun.
    """
    mod_json = json.dumps(str(module_key or ""), ensure_ascii=False).replace("</", "<\\/")
    ver_int = int(editor_ver or 0)
    nonce = uuid.uuid4().hex[:8]
    _render_zero_height_html(
        f"""<!-- ver: {ver_int} | nonce: {nonce} -->
        <script>
        (function() {{
          try {{
            const pWin = window.parent || window;
            const pDoc = pWin.document || document;
            const activeMod = {mod_json};
            pWin.__ecpMasterBoqActiveModule = activeMod;

            // Clean up any stale listeners, observers, timers, or detached arrows from prior reruns
            if (typeof pWin.__boqScrollCleanup === 'function') {{
              try {{ pWin.__boqScrollCleanup(); }} catch (e) {{}}
              pWin.__boqScrollCleanup = null;
            }}
            const trackedTimers = [];
            function trackTimer(fn, ms) {{
              const tid = pWin.setTimeout(fn, ms);
              trackedTimers.push(tid);
              return tid;
            }}

            // Remove any legacy sticky-override CSS from previous versions
            try {{
              const legacyCss = pDoc.getElementById('ecp-mboq-sticky-wrapper-css-v1');
              if (legacyCss) legacyCss.remove();
            }} catch (e) {{}}

            function findScrollablePageContainers(doc, startNode) {{
              const list = [];
              const seen = new Set();
              const view = doc.defaultView || pWin;
              function addIfScrollable(el) {{
                if (!el || seen.has(el)) return;
                try {{
                  const cs = view.getComputedStyle(el);
                  const oy = cs ? cs.overflowY : '';
                  if ((oy === 'auto' || oy === 'scroll' || oy === 'overlay') && el.scrollHeight > el.clientHeight + 2) {{
                    seen.add(el);
                    list.push(el);
                  }}
                }} catch (e) {{}}
              }}
              let cur = startNode ? startNode.parentElement : null;
              while (cur && cur !== doc.body && cur !== doc.documentElement) {{
                addIfScrollable(cur);
                cur = cur.parentElement;
              }}
              const candidates = doc.querySelectorAll(
                'section[data-testid="stMain"], section.main, [data-testid="stAppViewContainer"], .main'
              );
              candidates.forEach(addIfScrollable);
              return list;
            }}

            function computeStickyTopPx(scrollContainer) {{
              try {{
                const stHeader = pDoc.querySelector('header[data-testid="stHeader"]');
                if (!stHeader) return 0;
                const hCs = pWin.getComputedStyle(stHeader);
                if (!hCs || hCs.display === 'none' || hCs.visibility === 'hidden') return 0;
                const hRect = stHeader.getBoundingClientRect();
                if (!hRect || hRect.height <= 0) return 0;
                const scTop = scrollContainer ? scrollContainer.getBoundingClientRect().top : 0;
                if (hRect.bottom > scTop + 1 && hRect.top <= scTop + 4) {{
                  return Math.max(0, Math.round(hRect.bottom - scTop));
                }}
              }} catch (e) {{}}
              return 0;
            }}

            function findActiveMasterExpander() {{
              try {{
                const markers = pDoc.querySelectorAll('.ecp-master-boq-unlocked-zone');
                for (let i = 0; i < markers.length; i++) {{
                  const exp = markers[i].closest('[data-testid="stExpander"]');
                  if (exp && pDoc.contains(exp)) return {{ exp: exp, mod: markers[i].getAttribute('data-mboq-module') || activeMod }};
                }}
              }} catch (e) {{}}
              return null;
            }}

            function isMasterBoqExpanded(info) {{
              if (!info || !info.exp) return false;
              try {{
                const det = info.exp.querySelector('details');
                if (det) return Boolean(det.open);
                const rect = info.exp.getBoundingClientRect();
                return rect && rect.height > 120;
              }} catch (e) {{
                return false;
              }}
            }}

            function computeViewportTopLimit(scrollContainer) {{
              let limit = 0;
              try {{
                if (scrollContainer && typeof scrollContainer.getBoundingClientRect === 'function') {{
                  const scTop = scrollContainer.getBoundingClientRect().top;
                  if (isFinite(scTop) && scTop > limit) limit = scTop;
                }}
                const stHeader = pDoc.querySelector('header[data-testid="stHeader"]');
                if (stHeader) {{
                  const hCs = pWin.getComputedStyle(stHeader);
                  if (hCs && hCs.display !== 'none' && hCs.visibility !== 'hidden') {{
                    const hRect = stHeader.getBoundingClientRect();
                    if (hRect && hRect.height > 0 && hRect.bottom > limit && hRect.top <= limit + 8) {{
                      limit = hRect.bottom;
                    }}
                  }}
                }}
              }} catch (e) {{}}
              return Math.max(0, Math.round(limit));
            }}

            function removeLegacyToolbars() {{
              try {{
                [
                  'boq-floating-scroll-toolbar',
                  'boq-floating-scroll-toolbar-css',
                  'boq-margin-scroll-arrows-css',
                  'ecp-mboq-sticky-wrapper-css-v1'
                ].forEach(function(id) {{
                  const el = pDoc.getElementById(id);
                  if (el) el.remove();
                }});
              }} catch (e) {{}}
            }}

            function ensureMarginArrowsStyles() {{
              const STYLE_ID = 'boq-margin-scroll-arrows-css-v4';
              try {{
                ['boq-margin-scroll-arrows-css-v2', 'boq-margin-scroll-arrows-css-v3'].forEach(function(oldId) {{
                  const prev = pDoc.getElementById(oldId);
                  if (prev) prev.remove();
                }});
              }} catch (e) {{}}
              if (pDoc.getElementById(STYLE_ID)) return;
              const stEl = pDoc.createElement('style');
              stEl.id = STYLE_ID;
              stEl.textContent =
                '#boq-margin-scroll-arrows{{' +
                'position:fixed;top:0;transform:none;z-index:9990;' +
                'display:flex;flex-direction:column;align-items:center;gap:5px;' +
                'background:rgba(44,30,22,0.92);padding:4px 2px;border-radius:6px;' +
                'border:1px solid #ea580c;box-shadow:0 3px 10px rgba(0,0,0,0.22);' +
                'backdrop-filter:blur(5px);direction:rtl;' +
                'opacity:0;visibility:hidden;pointer-events:none;' +
                'transition:opacity 0.15s ease,visibility 0.15s ease;}}' +
                '#boq-margin-scroll-arrows.boq-arrows-visible{{' +
                'opacity:1;visibility:visible;pointer-events:auto;}}' +
                '#boq-margin-scroll-arrows button.boq-margin-arrow-btn{{' +
                'width:18px;height:28px;min-width:18px;min-height:28px;padding:0;margin:0;' +
                'font-size:12px;font-weight:900;line-height:1;background-color:#ea580c;' +
                'color:#ffffff;border:1px solid #fdba74;border-radius:4px;cursor:pointer;' +
                'display:flex;align-items:center;justify-content:center;' +
                'box-shadow:0 1px 4px rgba(234,88,12,0.38);' +
                'transition:transform 0.13s ease,background-color 0.13s ease,box-shadow 0.13s ease,border-color 0.13s ease;' +
                'user-select:none;outline:none;}}' +
                '#boq-margin-scroll-arrows button.boq-margin-arrow-btn:hover{{' +
                'background-color:#f97316;border-color:#ffedd5;transform:scale(1.06);' +
                'box-shadow:0 2px 8px rgba(249,115,22,0.58);}}' +
                '#boq-margin-scroll-arrows button.boq-margin-arrow-btn:active{{' +
                'transform:scale(0.94);}}';
              (pDoc.head || pDoc.documentElement).appendChild(stEl);
            }}

            function removeMarginArrows() {{
              try {{
                const old = pDoc.getElementById('boq-margin-scroll-arrows');
                if (old) old.remove();
              }} catch (e) {{}}
            }}

            function setMarginArrowsVisible(bar, visible) {{
              if (!bar) return;
              if (visible) {{
                bar.classList.add('boq-arrows-visible');
                bar.style.opacity = '1';
                bar.style.visibility = 'visible';
                bar.style.pointerEvents = 'auto';
              }} else {{
                bar.classList.remove('boq-arrows-visible');
                bar.style.opacity = '0';
                bar.style.visibility = 'hidden';
                bar.style.pointerEvents = 'none';
              }}
            }}

            function ensureMarginArrows(modKey) {{
              removeLegacyToolbars();
              ensureMarginArrowsStyles();
              let bar = pDoc.getElementById('boq-margin-scroll-arrows');
              if (!bar) {{
                bar = pDoc.createElement('div');
                bar.id = 'boq-margin-scroll-arrows';
                bar.setAttribute('dir', 'rtl');
                bar.innerHTML =
                  '<button type="button" id="boq-margin-up-btn" class="boq-margin-arrow-btn mboq-quick-nav-btn" data-mboq-scroll-dir="up" title="العودة الفورية إلى أول كود بند" aria-label="العودة الفورية إلى أول كود بند">⬆️</button>' +
                  '<button type="button" id="boq-margin-down-btn" class="boq-margin-arrow-btn mboq-quick-nav-btn" data-mboq-scroll-dir="down" title="الانتقال الفوري إلى آخر كود بند" aria-label="الانتقال الفوري إلى آخر كود بند">⬇️</button>';
                pDoc.body.appendChild(bar);
              }}
              bar.setAttribute('data-mboq-module', modKey || activeMod || '');
              const upBtn = bar.querySelector('#boq-margin-up-btn');
              const downBtn = bar.querySelector('#boq-margin-down-btn');
              if (upBtn) upBtn.setAttribute('data-mboq-module', modKey || activeMod || '');
              if (downBtn) downBtn.setAttribute('data-mboq-module', modKey || activeMod || '');
              return bar;
            }}

            function getFloatingSidebarInnerLeft(vw) {{
              let minLeft = vw - 10;
              try {{
                const fabIds = [
                  'ecp-floating-calc-fab',
                  'ecp-scroll-top-fab',
                  'ecp-scroll-bottom-fab',
                  'ecp-toggle-sidebar-fab',
                  'ecp-exit-project-fab'
                ];
                fabIds.forEach(function(fid) {{
                  const el = pDoc.getElementById(fid);
                  if (!el) return;
                  const r = el.getBoundingClientRect();
                  if (r && r.width > 0 && r.height > 0 && r.left > vw * 0.5 && r.left < minLeft) {{
                    minLeft = r.left;
                  }}
                }});
              }} catch (e) {{}}
              return minLeft;
            }}

            function getMasterTableFrameElement(info) {{
              try {{
                const apiMap = pWin.__ecpMasterBoqNavApi || {{}};
                const api = (info && info.mod && apiMap[info.mod]) || apiMap.__latest || null;
                if (api && typeof api.getFrameElement === 'function') {{
                  const f = api.getFrameElement();
                  if (f && pDoc.contains(f) && (!info || !info.exp || info.exp.contains(f))) {{
                    return f;
                  }}
                }}
              }} catch (e) {{}}
              try {{
                if (info && info.exp) {{
                  const iframes = info.exp.querySelectorAll('iframe');
                  for (let i = 0; i < iframes.length; i++) {{
                    const r = iframes[i].getBoundingClientRect();
                    if (r && r.width > 200 && r.height > 150) {{
                      return iframes[i];
                    }}
                  }}
                }}
              }} catch (e) {{}}
              return null;
            }}

            function getMasterTableViewportBounds(info) {{
              if (!info || !info.exp || !isMasterBoqExpanded(info)) return null;
              try {{
                const frameEl = getMasterTableFrameElement(info);
                if (!frameEl || frameEl.offsetParent === null) return null;
                const fRect = frameEl.getBoundingClientRect();
                if (!fRect || fRect.width <= 0 || fRect.height <= 40) return null;

                let headerTop = fRect.top;
                let headerBottom = fRect.top + 46;
                let footerBottom = fRect.bottom;
                let tableRight = fRect.right - 14;

                try {{
                  const apiMap = pWin.__ecpMasterBoqNavApi || {{}};
                  const api = (info && info.mod && apiMap[info.mod]) || apiMap.__latest || null;
                  if (api && typeof api.getTableWrapBounds === 'function') {{
                    const wb = api.getTableWrapBounds();
                    if (wb && isFinite(wb.top) && isFinite(wb.bottom) && wb.height > 40) {{
                      headerTop = isFinite(wb.headerTop) ? wb.headerTop : wb.top;
                      headerBottom = isFinite(wb.headerBottom) ? wb.headerBottom : (headerTop + 46);
                      footerBottom = isFinite(wb.footerBottom) ? wb.footerBottom : wb.bottom;
                      if (isFinite(wb.right) && wb.width > 100) tableRight = wb.right;
                    }}
                  }}
                }} catch (e) {{}}

                return {{
                  el: frameEl,
                  top: headerTop,
                  headerTop: headerTop,
                  headerBottom: headerBottom,
                  bottom: footerBottom,
                  footerBottom: footerBottom,
                  left: fRect.left,
                  right: tableRight,
                  width: fRect.width,
                  height: Math.max(40, footerBottom - headerTop)
                }};
              }} catch (e) {{
                return null;
              }}
            }}

            function isMasterTableInViewport(bounds, arrowHeight) {{
              if (!bounds) return false;
              const vh = pWin.innerHeight || pDoc.documentElement.clientHeight || 800;
              const ah = (typeof arrowHeight === 'number' && arrowHeight > 0) ? arrowHeight : 72;
              const topEdge = bounds.headerTop;
              const headerBottomEdge = bounds.headerBottom;
              const bottomEdge = bounds.footerBottom;
              const minTop = Math.max(topEdge, 60);
              const maxTop = bottomEdge - ah;
              return Boolean(
                topEdge <= (vh - 40) &&
                bottomEdge >= Math.max(headerBottomEdge + ah + 8, 120) &&
                maxTop >= minTop
              );
            }}

            function getMasterTableXEdgeRight(info) {{
              try {{
                const apiMap = pWin.__ecpMasterBoqNavApi || {{}};
                const api = (info && info.mod && apiMap[info.mod]) || apiMap.__latest || null;
                if (api && typeof api.getTableWrapBounds === 'function') {{
                  const b = api.getTableWrapBounds();
                  if (b && isFinite(b.right) && b.width > 100) return b.right;
                }}
              }} catch (e) {{}}
              try {{
                const frameEl = getMasterTableFrameElement(info);
                if (frameEl) {{
                  const r = frameEl.getBoundingClientRect();
                  if (r && r.width > 200) return r.right - 14;
                }}
                if (info && info.exp) {{
                  const er = info.exp.getBoundingClientRect();
                  if (er && er.width > 200) return er.right - 14;
                }}
              }} catch (e) {{}}
              return null;
            }}

            function positionMarginArrows(bar, info, bounds) {{
              if (!bar || !info || !info.exp) return;
              try {{
                const vw = pWin.innerWidth || pDoc.documentElement.clientWidth || 1280;
                const vh = pWin.innerHeight || pDoc.documentElement.clientHeight || 800;
                const pillW = bar.offsetWidth || 24;
                const arrowHeight = bar.offsetHeight || 72;
                const tableRightXEdge = (bounds && isFinite(bounds.right)) ? bounds.right : getMasterTableXEdgeRight(info);
                const floatingSidebarLeft = getFloatingSidebarInnerLeft(vw);

                let leftPx;
                if (tableRightXEdge !== null && isFinite(tableRightXEdge)) {{
                  const corridorW = floatingSidebarLeft - tableRightXEdge;
                  if (corridorW >= pillW + 2) {{
                    // Center arrow strip inside the corridor between table right edge & viewport/sidebar edge
                    leftPx = Math.round(tableRightXEdge + (corridorW - pillW) / 2);
                  }} else {{
                    // Keep strictly outside the right edge / sidebar
                    leftPx = Math.max(6, Math.round(floatingSidebarLeft - pillW - 4));
                  }}
                }} else {{
                  leftPx = Math.max(6, Math.round(floatingSidebarLeft - pillW - 4));
                }}

                // Prompt #44: Shift both ⬆️ and ⬇️ buttons leftward toward the database table by exact 0.5 * buttonWidth,
                // clamped safely >= tableRightXEdge + 2 so they never overlap the table border or right-edge scrollbar.
                const btnEl = bar.querySelector('button.boq-margin-arrow-btn');
                const btnW = (btnEl && btnEl.offsetWidth) ? btnEl.offsetWidth : pillW;
                const halfBtnShift = Math.round(btnW * 0.5);
                leftPx = Math.max(6, leftPx - halfBtnShift);
                if (tableRightXEdge !== null && isFinite(tableRightXEdge)) {{
                  leftPx = Math.max(Math.round(tableRightXEdge + 2), leftPx);
                }}

                // Clamp vertically strictly between top of dark-brown table header and bottom of "➕ إضافة بند جديد"
                let clampedTop = Math.round((vh - arrowHeight) / 2);
                if (bounds && isFinite(bounds.headerTop) && isFinite(bounds.footerBottom)) {{
                  const idealTop = (vh - arrowHeight) / 2;
                  const minTop = Math.max(bounds.headerTop, 60);
                  const maxTop = bounds.footerBottom - arrowHeight;
                  clampedTop = Math.round(Math.min(Math.max(idealTop, minTop), maxTop));
                }}

                bar.style.left = leftPx + 'px';
                bar.style.right = 'auto';
                bar.style.top = clampedTop + 'px';
                bar.style.transform = 'none';
              }} catch (e) {{}}
            }}

            function updateMarginArrowsViewportVisibility(bar, info) {{
              try {{
                const activeInfo = info || findActiveMasterExpander();
                if (!activeInfo || !isMasterBoqExpanded(activeInfo)) {{
                  removeMarginArrows();
                  return;
                }}
                const targetBar = bar || pDoc.getElementById('boq-margin-scroll-arrows');
                if (!targetBar) return;
                const arrowHeight = targetBar.offsetHeight || 72;
                const bounds = getMasterTableViewportBounds(activeInfo);
                const inView = isMasterTableInViewport(bounds, arrowHeight);
                if (inView) {{
                  positionMarginArrows(targetBar, activeInfo, bounds);
                  setMarginArrowsVisible(targetBar, true);
                }} else {{
                  setMarginArrowsVisible(targetBar, false);
                }}
              }} catch (e) {{}}
            }}

            function observeMasterTableIntersection(info) {{
              try {{
                if (typeof pWin.IntersectionObserver !== 'function') return;
                const frameEl = getMasterTableFrameElement(info);
                if (!frameEl || frameEl.__ecpMboqIoObserved) return;
                frameEl.__ecpMboqIoObserved = true;
                const io = new pWin.IntersectionObserver(
                  function() {{
                    updateMarginArrowsViewportVisibility(null, null);
                  }},
                  {{ threshold: [0, 0.05, 0.15, 0.5, 1.0] }}
                );
                io.observe(frameEl);
              }} catch (e) {{}}
            }}

            function getParentPageBgColor() {{
              try {{
                const nodes = [
                  pDoc.querySelector('[data-testid="stAppViewContainer"]'),
                  pDoc.querySelector('section[data-testid="stMain"]'),
                  pDoc.querySelector('.stApp'),
                  pDoc.body,
                  pDoc.documentElement
                ];
                for (let i = 0; i < nodes.length; i++) {{
                  const el = nodes[i];
                  if (!el) continue;
                  const bg = pWin.getComputedStyle(el).backgroundColor;
                  if (bg && bg !== 'transparent' && bg !== 'rgba(0, 0, 0, 0)') {{
                    return bg;
                  }}
                }}
              }} catch (e) {{}}
              return '#0e1117';
            }}

            let stackedRafPending = false;
            function syncAllStackedTableHeaders() {{
              stackedRafPending = false;
              try {{
                const pageBg = getParentPageBgColor();
                const apiMap = pWin.__ecpMasterBoqNavApi || {{}};
                Object.keys(apiMap).forEach(function(k) {{
                  if (k === '__latest') return;
                  const api = apiMap[k];
                  if (!api || typeof api.syncStackedHeadersToViewport !== 'function') return;
                  const frameEl = typeof api.getFrameElement === 'function' ? api.getFrameElement() : null;
                  if (!frameEl || !pDoc.contains(frameEl)) return;
                  const containers = findScrollablePageContainers(pDoc, frameEl);
                  const sc = containers.length > 0 ? containers[0] : null;
                  const topLimit = computeViewportTopLimit(sc);
                  api.syncStackedHeadersToViewport(topLimit, pageBg);
                }});
                // Strictly couple margin arrow visibility to Master BOQ table viewport visibility on every scroll frame
                updateMarginArrowsViewportVisibility(null, null);
              }} catch (e) {{}}
            }}

            function scheduleStackedHeadersSync() {{
              if (stackedRafPending) return;
              stackedRafPending = true;
              const raf = pWin.requestAnimationFrame || function(fn) {{ return setTimeout(fn, 16); }};
              raf(syncAllStackedTableHeaders);
            }}

            function bindParentScrollTrackersForStackedHeaders(info) {{
              try {{
                pWin.__ecpMasterBoqOnParentScroll = scheduleStackedHeadersSync;
                const startNode = (info && info.exp) || pDoc.querySelector('.ecp-master-boq-unlocked-zone');
                const scList = findScrollablePageContainers(pDoc, startNode);
                scList.forEach(function(sc) {{
                  if (sc && !sc.__ecpMboqStackedHdrBoundV2) {{
                    sc.__ecpMboqStackedHdrBoundV2 = true;
                    sc.addEventListener('scroll', function() {{
                      if (typeof pWin.__ecpMasterBoqOnParentScroll === 'function') {{
                        pWin.__ecpMasterBoqOnParentScroll();
                      }}
                    }}, {{ passive: true }});
                  }}
                }});
                syncAllStackedTableHeaders();
              }} catch (e) {{}}
            }}

            function syncFloatingToolbarState() {{
              try {{
                removeLegacyToolbars();
                const info = findActiveMasterExpander();
                if (!info || !isMasterBoqExpanded(info)) {{
                  removeMarginArrows();
                  return;
                }}
                const det = info.exp.querySelector('details');
                if (det && !det.__ecpMboqFloatToggleBound) {{
                  det.__ecpMboqFloatToggleBound = true;
                  det.addEventListener('toggle', function() {{
                    setTimeout(syncFloatingToolbarState, 20);
                  }});
                }}
                const bar = ensureMarginArrows(info.mod);
                observeMasterTableIntersection(info);
                updateMarginArrowsViewportVisibility(bar, info);
                bindParentScrollTrackersForStackedHeaders(info);
              }} catch (e) {{}}
            }}

            function scrollPageToAnchor(anchorEl, direction) {{
              if (!anchorEl) return;
              const isDown = direction === 'down';
              let scrolledExplicit = false;
              try {{
                const containers = findScrollablePageContainers(pDoc, anchorEl);
                if (containers.length > 0) {{
                  const sc = containers[0];
                  const scRect = sc.getBoundingClientRect();
                  const aRect = anchorEl.getBoundingClientRect();
                  const topClearance = computeStickyTopPx(sc) + 12;
                  let targetTop = isDown
                    ? (sc.scrollTop + (aRect.bottom - scRect.bottom) + 24)
                    : (sc.scrollTop + (aRect.top - scRect.top) - topClearance);
                  targetTop = Math.max(0, Math.min(Math.max(0, sc.scrollHeight - sc.clientHeight), targetTop));
                  sc.scrollTo({{ top: targetTop, behavior: 'smooth' }});
                  scrolledExplicit = true;
                }}
              }} catch (e) {{}}

              if (!scrolledExplicit) {{
                try {{
                  anchorEl.scrollIntoView({{
                    behavior: 'smooth',
                    block: isDown ? 'end' : 'start',
                    inline: 'nearest'
                  }});
                }} catch (e) {{
                  try {{
                    const aRect = anchorEl.getBoundingClientRect();
                    const curY = pWin.scrollY || pDoc.documentElement.scrollTop || 0;
                    const topClearance = computeStickyTopPx(null) + 12;
                    const targetY = Math.max(
                      0,
                      isDown ? (curY + aRect.bottom - pWin.innerHeight + 24) : (curY + aRect.top - topClearance)
                    );
                    pWin.scrollTo({{ top: targetY, behavior: 'smooth' }});
                  }} catch (e2) {{}}
                }}
              }}
            }}

            function scrollMasterBoqTableInternal(masterExp, modKey, direction) {{
              const isDown = direction === 'down';
              let handledByApi = false;

              // 1. Registered direct API from the CURRENT live Master BOQ editable table iframe
              try {{
                const apiMap = pWin.__ecpMasterBoqNavApi || {{}};
                const api = (modKey && apiMap[modKey]) || apiMap.__latest || null;
                if (api) {{
                  const frameEl = typeof api.getFrameElement === 'function' ? api.getFrameElement() : null;
                  if (frameEl && pDoc.contains(frameEl) && (!masterExp || masterExp.contains(frameEl))) {{
                    if (isDown && typeof api.scrollToBottom === 'function') {{
                      api.scrollToBottom();
                      handledByApi = true;
                    }} else if (!isDown && typeof api.scrollToTop === 'function') {{
                      api.scrollToTop();
                      handledByApi = true;
                    }}
                  }}
                }}
              }} catch (e) {{}}

              const scopeRoot = masterExp || pDoc;

              // 2. Same-origin iframe DOM traversal fallback (#mboq-scroll)
              if (!handledByApi) {{
                try {{
                  const iframes = scopeRoot.querySelectorAll('iframe');
                  iframes.forEach(function(ifr) {{
                    try {{
                      const iDoc = ifr.contentDocument || (ifr.contentWindow && ifr.contentWindow.document);
                      if (!iDoc) return;
                      const mboqScroll = iDoc.getElementById('mboq-scroll');
                      if (mboqScroll && typeof mboqScroll.scrollTo === 'function') {{
                        mboqScroll.scrollTo({{
                          top: isDown ? mboqScroll.scrollHeight : 0,
                          behavior: 'smooth'
                        }});
                      }}
                    }} catch (e) {{}}
                  }});
                }} catch (e) {{}}
              }}

              // 3. Streamlit st.data_editor internal grid scroller support
              try {{
                const gridScrollers = scopeRoot.querySelectorAll(
                  '[data-testid="stDataFrameResizable"] .dvn-scroller, [data-testid="stDataEditor"] .dvn-scroller, .dvn-scroller, [data-testid="stDataFrameResizable"]'
                );
                gridScrollers.forEach(function(sc) {{
                  if (sc && typeof sc.scrollTo === 'function' && sc.scrollHeight > sc.clientHeight) {{
                    sc.scrollTo({{
                      top: isDown ? sc.scrollHeight : 0,
                      behavior: 'smooth'
                    }});
                  }}
                }});
              }} catch (e) {{}}
            }}

            function findAnchor(masterExp, anchorId, modKey) {{
              const root = masterExp || pDoc;
              let el = null;
              if (modKey) {{
                try {{
                  el = root.querySelector('#' + anchorId + '[data-mboq-module="' + modKey + '"]');
                }} catch (e) {{}}
              }}
              if (!el) {{
                try {{
                  el = root.querySelector('#' + anchorId);
                }} catch (e) {{}}
              }}
              if (!el) {{
                el = pDoc.getElementById(anchorId);
              }}
              if (!el && anchorId === 'master-boq-top-anchor') {{
                try {{
                  el = root.querySelector('.original-boq-table-sticky-top') || pDoc.querySelector('.original-boq-table-sticky-top');
                }} catch (e) {{}}
              }}
              return el;
            }}

            function handleMarginArrowClick(ev) {{
              const btn = ev.target && ev.target.closest
                ? ev.target.closest('#boq-margin-up-btn, #boq-margin-down-btn')
                : null;
              if (!btn) return;
              ev.preventDefault();
              ev.stopPropagation();
              if (typeof ev.stopImmediatePropagation === 'function') {{
                ev.stopImmediatePropagation();
              }}

              const dir = (btn.id === 'boq-margin-up-btn' || btn.getAttribute('data-mboq-scroll-dir') === 'up') ? 'up' : 'down';
              const info = findActiveMasterExpander();
              const masterExp = info ? info.exp : null;
              const modKey = (info && info.mod) || btn.getAttribute('data-mboq-module') || pWin.__ecpMasterBoqActiveModule || '';

              // Target 1: Internal table scrollbar (Master BOQ iframe #mboq-scroll & st.data_editor)
              scrollMasterBoqTableInternal(masterExp, modKey, dir);

              // Target 2: Main page viewport to top or bottom anchor
              const targetAnchorId = dir === 'down' ? 'master-boq-bottom-anchor' : 'master-boq-top-anchor';
              const anchorEl = findAnchor(masterExp, targetAnchorId, modKey);
              scrollPageToAnchor(anchorEl, dir);
              scheduleStackedHeadersSync();
              trackTimer(scheduleStackedHeadersSync, 280);
            }}

            function onParentScroll() {{
              if (typeof pWin.__ecpMasterBoqOnParentScroll === 'function') {{
                pWin.__ecpMasterBoqOnParentScroll();
              }}
            }}

            function onParentResize() {{
              if (typeof pWin.__ecpMasterBoqSyncFloatingToolbar === 'function') {{
                pWin.__ecpMasterBoqSyncFloatingToolbar();
              }}
            }}

            // Remove any stale arrows element before mounting fresh listeners so post-save reruns re-bind cleanly
            removeMarginArrows();

            // Always sync floating toolbar visibility & position on render
            pWin.__ecpMasterBoqSyncFloatingToolbar = syncFloatingToolbarState;
            pWin.__ecpMasterBoqOnParentScroll = scheduleStackedHeadersSync;
            syncFloatingToolbarState();
            trackTimer(syncFloatingToolbarState, 120);
            trackTimer(syncFloatingToolbarState, 380);

            // Bind & sync live staged approval bar buttons + pending-changes badge on the CURRENT live table iframe
            function syncLiveApprovalBar() {{
              try {{
                const apiMapNow = pWin.__ecpMasterBoqNavApi || {{}};
                const activeApiNow = (activeMod && apiMapNow[activeMod]) || apiMapNow.__latest || null;
                if (activeApiNow) {{
                  if (typeof activeApiNow.bindParentApprovalBarButtons === 'function') {{
                    activeApiNow.bindParentApprovalBarButtons();
                  }}
                  if (typeof activeApiNow.syncStagingPendingBadge === 'function') {{
                    activeApiNow.syncStagingPendingBadge();
                  }}
                }}
              }} catch (e) {{}}
            }}
            syncLiveApprovalBar();
            trackTimer(syncLiveApprovalBar, 80);
            trackTimer(syncLiveApprovalBar, 260);

            // Register fresh parent-window listeners & MutationObserver (always cleaned up on next rerun)
            pDoc.addEventListener('click', handleMarginArrowClick, true);
            pWin.addEventListener('scroll', onParentScroll, {{ passive: true }});
            pWin.addEventListener('resize', onParentResize, {{ passive: true }});

            let mo = null;
            let mutTimer = null;
            try {{
              const MO = pWin.MutationObserver || MutationObserver;
              mo = new MO(function() {{
                if (mutTimer) return;
                mutTimer = pWin.setTimeout(function() {{
                  mutTimer = null;
                  if (typeof pWin.__ecpMasterBoqSyncFloatingToolbar === 'function') {{
                    pWin.__ecpMasterBoqSyncFloatingToolbar();
                  }}
                }}, 80);
              }});
              if (pDoc.body) {{
                mo.observe(pDoc.body, {{ childList: true, subtree: true, attributes: true, attributeFilter: ['open', 'aria-expanded'] }});
              }}
            }} catch (e) {{}}

            pWin.__boqScrollCleanup = function() {{
              try {{ pDoc.removeEventListener('click', handleMarginArrowClick, true); }} catch (e) {{}}
              try {{ pWin.removeEventListener('scroll', onParentScroll); }} catch (e) {{}}
              try {{ pWin.removeEventListener('resize', onParentResize); }} catch (e) {{}}
              try {{ if (mo) mo.disconnect(); }} catch (e) {{}}
              try {{ if (mutTimer) pWin.clearTimeout(mutTimer); }} catch (e) {{}}
              try {{
                if (pWin.__ecpMboqIo) {{
                  pWin.__ecpMboqIo.disconnect();
                  pWin.__ecpMboqIo = null;
                  pWin.__ecpMboqIoTarget = null;
                }}
              }} catch (e) {{}}
              trackedTimers.forEach(function(tid) {{
                try {{ pWin.clearTimeout(tid); }} catch (e) {{}}
              }});
              try {{ removeMarginArrows(); }} catch (e) {{}}
            }};
            // Immediately remove Master DB floating arrows when leaving the standalone Master DB screen
            const onFrameUnload = function() {{
              try {{
                if (typeof pWin.__boqScrollCleanup === 'function') {{
                  pWin.__boqScrollCleanup();
                }}
              }} catch (e) {{}}
            }};
            try {{ window.addEventListener('pagehide', onFrameUnload); }} catch (e) {{}}
            try {{ window.addEventListener('unload', onFrameUnload); }} catch (e) {{}}
          }} catch (e) {{}}
        }})();
        </script>
        """
    )


def enforce_master_boq_section_lock(trigger_alert: bool = False, show_top_alert: bool = False) -> bool:
    """
    Shared system-wide section-lock enforcer for Module 1, Module 15, and sidebar navigation.
    - When `is_master_boq_locked()` is True, ensures the parent-DOM interceptor is synchronized.
    - When `trigger_alert=True` (or when a deferred callback alert is queued), plays the audible
      440Hz -> 330Hz double-beep warning tone and renders the centered 2.5s RTL red warning overlay
      explicitly listing all incomplete item codes (`كود البند`).
    Returns True if the Master BOQ Store is currently locked.
    """
    if st is None:
        return False

    locked = is_master_boq_locked()
    incomplete_codes = list(st.session_state.get("master_boq_incomplete_codes") or [])
    duplicate_codes = list(st.session_state.get("master_boq_duplicate_codes") or [])
    pending_alert = st.session_state.pop("boq_global_lock_alert_pending", None)
    has_pending = False
    if isinstance(pending_alert, dict):
        created_at = float(pending_alert.get("created_at", 0.0) or 0.0)
        if created_at > 0.0 and (time.time() - created_at) < 20.0:
            has_pending = True

    should_alert = bool(trigger_alert or has_pending)
    msg_text = get_master_boq_lock_warning_message(incomplete_codes, duplicate_codes=duplicate_codes)
    msg_esc = _html.escape(msg_text)

    if locked:
        _inject_parent_global_lock_guard(True, incomplete_codes, duplicate_codes=duplicate_codes)

    if locked and show_top_alert:
        st.markdown(
            f"""
            <div dir="rtl" class="boq-global-lock-top-alert" style="
                background: #fee2e2;
                color: #991b1b;
                border: 2.5px solid #dc2626;
                border-right: 7px solid #b91c1c;
                border-radius: 10px;
                padding: 12px 18px;
                margin: 8px 0 12px 0;
                font-size: 15.5px;
                font-weight: 800;
                line-height: 1.65;
                text-align: right;
                box-shadow: 0 6px 18px rgba(220, 38, 38, 0.22);
            ">
                {msg_esc}
            </div>
            """,
            unsafe_allow_html=True,
        )

    if should_alert:
        nonce = uuid.uuid4().hex[:8]
        st.markdown(
            f"""
            <style>
            @keyframes boqLockPulse_{nonce} {{
              0% {{ opacity: 1; transform: translate(-50%, -50%) scale(1.02); }}
              80% {{ opacity: 1; transform: translate(-50%, -50%) scale(1); }}
              100% {{ opacity: 0; pointer-events: none; }}
            }}
            .boq-global-lock-overlay.boq-lock-{nonce} {{
              position: fixed;
              top: 50%;
              left: 50%;
              transform: translate(-50%, -50%);
              z-index: 999999;
              background-color: #fee2e2;
              color: #991b1b;
              border: 3px solid #dc2626;
              border-radius: 12px;
              padding: 18px 30px;
              font-size: 18px;
              font-weight: 800;
              line-height: 1.6;
              text-align: center;
              direction: rtl;
              max-width: min(92vw, 760px);
              box-shadow: 0 12px 32px rgba(220, 38, 38, 0.35);
              animation: boqLockPulse_{nonce} 2.5s forwards;
            }}
            </style>
            <div class="boq-global-lock-overlay boq-lock-{nonce}" data-lock-nonce="{nonce}">
              {msg_esc}
            </div>
            """,
            unsafe_allow_html=True,
        )
        play_master_boq_lock_beep(trigger_ts=time.time())

    return locked


def render_locked_sections_gate(module_key: str, sections: List[str]) -> None:
    """
    Render locked section gates below `⚙️ إدارة القوالب والأسعار المركزية` whenever
    `is_master_boq_locked()` is True. Clicking any locked section immediately triggers
    `enforce_master_boq_section_lock(trigger_alert=True)` (audible beep + centered overlay).
    """
    if st is None or not sections:
        return
    st.markdown(
        f"""
        <style>
        div[class*="st-key-{module_key}_locked_sec_btn_"] button {{
            background: linear-gradient(135deg, rgba(30, 41, 59, 0.92) 0%, rgba(15, 23, 42, 0.96) 100%) !important;
            color: #fca5a5 !important;
            border: 1.5px dashed rgba(239, 68, 68, 0.65) !important;
            border-right: 5px solid #dc2626 !important;
            border-radius: 9px !important;
            text-align: right !important;
            justify-content: flex-start !important;
            padding: 10px 16px !important;
            min-height: 44px !important;
            font-weight: 800 !important;
            font-size: 14.5px !important;
            opacity: 0.90 !important;
            transition: all 0.18s ease !important;
        }}
        div[class*="st-key-{module_key}_locked_sec_btn_"] button:hover {{
            background: linear-gradient(135deg, rgba(127, 29, 29, 0.72) 0%, rgba(69, 10, 10, 0.85) 100%) !important;
            border-color: #f87171 !important;
            color: #ffffff !important;
        }}
        div[class*="st-key-{module_key}_locked_sec_btn_"] button p,
        div[class*="st-key-{module_key}_locked_sec_btn_"] button span {{
            color: inherit !important;
            font-weight: 800 !important;
        }}
        </style>
        """,
        unsafe_allow_html=True,
    )
    for idx, sec_label in enumerate(sections):
        if st.button(
            f"🔒 {sec_label}  —  (مغلق لحين الحفظ في المخزن المركزي)",
            key=f"{module_key}_locked_sec_btn_{idx}",
            use_container_width=True,
        ):
            enforce_master_boq_section_lock(trigger_alert=True, show_top_alert=False)


def parse_master_boq_excel_upload(
    file_bytes: bytes,
    filename: str = "uploaded.xlsx",
    existing_rows: Optional[List[Dict[str, Any]]] = None,
) -> Tuple[bool, List[Dict[str, Any]], str]:
    """
    Strictly validate and parse an uploaded Excel file (.xlsx / .xls) for Master BOQ Store import.

    Rules:
      1. Read the first sheet (`sheet_name=0`) and match all 6 required headers using `normalize_ar_text()`.
         If any required header is missing even after normalization, block import and list missing column(s).
      2. Constrained `نوع البند` validation using `normalize_ar_text()`:
         - Keep canonical value if it matches one of the 4 `VALID_ITEM_TYPES`.
         - Otherwise leave `item_type = ""` so the user must select from the dropdown before saving.
      3. Normalize `وحدة القياس` using `normalize_standard_unit(..., allow_empty=True)` (blank if unrecognized).
      4. Assign automatic sequential item codes (`assign_sequential_codes`) continuing after existing rows.
    """
    try:
        df = pd.read_excel(io.BytesIO(file_bytes), sheet_name=0, dtype=object)
    except ImportError:
        return (
            False,
            [],
            "❌ تعذّر قراءة ملف .xls القديم لعدم توفر مكتبة xlrd؛ يرجى حفظ الملف بصيغة .xlsx (Excel Workbook) وإعادة الرفع.",
        )
    except Exception as exc:
        return (
            False,
            [],
            f"❌ تعذّر قراءة ملف الإكسيل ({filename}): {exc}",
        )

    norm_col_map: Dict[str, Any] = {}
    for orig_col in df.columns:
        nk = normalize_ar_text(orig_col)
        if nk and nk not in norm_col_map:
            norm_col_map[nk] = orig_col

    resolved_cols: Dict[str, Any] = {}
    missing_cols: List[str] = []
    for req_col in EXCEL_IMPORT_REQUIRED_COLS:
        nk = normalize_ar_text(req_col)
        if nk in norm_col_map:
            resolved_cols[req_col] = norm_col_map[nk]
        elif req_col == "اسم البند" and normalize_ar_text("التصنيف الرئيسي") in norm_col_map:
            # Backward compatibility for legacy Excel exports using "التصنيف الرئيسي"
            resolved_cols[req_col] = norm_col_map[normalize_ar_text("التصنيف الرئيسي")]
        else:
            missing_cols.append(req_col)

    if missing_cols:
        joined_missing = "، ".join(missing_cols)
        return (
            False,
            [],
            f"❌ تعذّر الرفع بسبب اختلاف في أسماء الأعمدة. الأعمدة التالية غير متواجدة أو غير مطابقة في ملف الإكسيل: {joined_missing}",
        )

    def _clean_cell_str(v: Any) -> str:
        if v is None:
            return ""
        try:
            if pd.isna(v):
                return ""
        except Exception:
            pass
        s = str(v).strip()
        return "" if s.lower() == "nan" else s

    imported_rows: List[Dict[str, Any]] = []
    for _, row in df.iterrows():
        code_val = _clean_cell_str(row.get(resolved_cols["كود البند"]))
        raw_type_val = _clean_cell_str(row.get(resolved_cols["نوع البند"]))
        cat_val = _clean_cell_str(row.get(resolved_cols["اسم البند"]))
        desc_val = _clean_cell_str(row.get(resolved_cols["توصيف البند الهندسي"]))
        raw_unit_val = _clean_cell_str(row.get(resolved_cols["وحدة القياس"]))
        raw_price_val = row.get(resolved_cols["سعر الوحدة (ج.م)"])
        price_num = _safe_float(None if (raw_price_val is None or _clean_cell_str(raw_price_val) == "") else raw_price_val, 0.0)

        # Skip completely empty rows
        if not any((code_val, raw_type_val, cat_val, desc_val, raw_unit_val)) and price_num == 0.0:
            continue

        # Constrained 4-option item_type check with Arabic normalization; blank "" if unrecognized
        valid_type = _NORMALIZED_ITEM_TYPE_MAP.get(normalize_ar_text(raw_type_val), "")
        # Standard unit normalization; blank "" if unrecognized
        norm_unit = normalize_standard_unit(raw_unit_val, allow_empty=True)

        imported_rows.append(
            {
                "code": code_val,
                "item_type": valid_type,
                "category": cat_val,
                "description": desc_val,
                "unit": norm_unit,
                "unit_price": price_num,
            }
        )

    if not imported_rows:
        return (
            False,
            [],
            "⚠️ ملف الإكسيل مطابق للأعمدة المطلوبة ولكنه لا يحتوي على أي صفوف بيانات صالحة للرفع.",
        )

    # Auto-assign sequential codes continuing after existing table rows (and resolve collisions)
    if existing_rows is not None:
        imported_rows = assign_sequential_codes(existing_rows, imported_rows)
    else:
        imported_rows = assign_sequential_codes([], imported_rows)

    return True, imported_rows, ""


def _infer_item_discipline(
    code: str = "",
    category: str = "",
    description: str = "",
    scope_hint: str = "",
) -> str:
    """Infer whether an item belongs to 'تشطيبات' (finishing) or 'إنشاءات' (structural)."""
    code_l = str(code or "").strip().lower()
    if code_l.startswith(("fa-", "fm-", "fin")):
        return "تشطيبات"
    if code_l.startswith(("sa-", "sm-", "str")):
        return "إنشاءات"

    text = f"{category} {description}".lower()
    # 1. Explicit high-specificity structural rules first (avoid false matches like 'بلاطة' vs 'بلاط' or 'bituminous emulsion paint')
    high_priority_structural_kw = (
        "igasol", "buried concrete", "bituminous emulsion", "عزل رطوبة", "بالبيتومين",
        "بلاطة مسلحة", "قصة رديم", "قصة الردم", "cement solid blocks", "طوب اسمنتي",
    )
    if any(k in text for k in high_priority_structural_kw):
        return "إنشاءات"

    # 2. Specific finishing keywords (including plain concrete under roof tiles / slope concrete)
    finishing_kw = (
        "under roof tiles", "roof tiles", "slope concrete", "خرسانة ميول",
        "بلاط ", "بلاط أسطح", "بلاط اسطح", "بلاط موزايكو", "سيراميك", "ceramic", "mosaic", "موزايكو", "بورسلين", "رخام", "جرانيت",
        "طوب أحمر", "طوب احمر", "red clay",
        "بياض", "محارة", "rendered", "plaster",
        "دهان", "دهانات", "acrylic plastic paint", "decor painting", "jotun", "grivyato",
        "انترلوك", "interlock", "بردور", "curb",
        "انسومات", "insumat", "عازل حراري", "polystyrene", "عزل مائي", "عزل وأعمال أسطح",
        "شبابيك", "أبواب", "ابواب", "windows", "wood door", "نجارة", "ألوميتال", "الوميتال",
        "تشطيب", "أعمال موقع عام",
    )
    if any(k in text for k in finishing_kw):
        return "تشطيبات"

    structural_kw = (
        "excavation", "حفر", "backfill", "ردم", "laying of fill",
        "قصة رديم", "قصة الردم", "cement solid blocks", "طوب اسمنتي",
        "igasol", "buried concrete", "عزل رطوبة",
        "قواعد", "سملات", "ميدات", "أسقف", "اسقف", "أعمدة", "اعمدة", "سلالم", "بلاطة مسلحة",
        "خرسانة مسلحة", "خرسانات مسلحة", "خرسانة عادية", "خرسانات عادية",
        "reinforced concrete", "plain concrete", "تكسير", "demolsh", "demolish",
        "حديد تسليح", "rebar", "إنشائ", "انشائ",
    )
    if any(k in text for k in structural_kw):
        return "إنشاءات"

    # Generic masonry ('مباني') without 'قصة رديم' / 'طوب اسمنتي' is finishing
    if "مباني" in text:
        return "تشطيبات"

    if scope_hint in ("finishing", ITEM_TYPE_CORE_FIN, ITEM_TYPE_ADD_FIN):
        return "تشطيبات"
    return "إنشاءات"


def normalize_item_type(
    raw_type: Any,
    *,
    code: str = "",
    category: str = "",
    description: str = "",
    default_item_type: str = ITEM_TYPE_ADD_STR,
    scope_hint: str = "",
) -> str:
    """
    Normalize `item_type` strictly into one of the 4 approved options:
      - 'أساسي إنشاءات'
      - 'أساسي تشطيبات'
      - 'إضافي إنشاءات'
      - 'إضافي تشطيبات'
    Automatically migrates legacy 2-option values ('أساسي' / 'إضافي').
    """
    s = re.sub(r"\s+", " ", str(raw_type or "").strip())
    if s in VALID_ITEM_TYPES:
        return s
    if s == "أساسي":
        disc = _infer_item_discipline(code, category, description, scope_hint=scope_hint)
        return ITEM_TYPE_CORE_FIN if disc == "تشطيبات" else ITEM_TYPE_CORE_STR
    if s == "إضافي":
        disc = _infer_item_discipline(code, category, description, scope_hint=scope_hint)
        return ITEM_TYPE_ADD_FIN if disc == "تشطيبات" else ITEM_TYPE_ADD_STR
    if default_item_type in VALID_ITEM_TYPES:
        return default_item_type
    return ITEM_TYPE_ADD_STR


def normalize_template_scope(raw_scope: Any) -> str:
    """Normalize legacy or current template scope onto SCOPE_LABELS keys."""
    s = str(raw_scope or "all").strip()
    if s in SCOPE_LABELS:
        return s
    low = s.lower()
    if low == "all":
        return "all"
    if low == "structural":
        return ITEM_TYPE_CORE_STR
    if low == "finishing":
        return ITEM_TYPE_CORE_FIN
    return "all"


def sanitize_template_item(
    raw_item: Dict[str, Any],
    default_code: str = "",
    default_category: str = "",
    default_item_type: str = ITEM_TYPE_ADD_STR,
    scope_hint: str = "",
) -> Optional[Dict[str, Any]]:
    """
    Data Sanitization Rule:
    Strictly extract ONLY (`code`, `item_type`, `category`, `description`, `unit`, `unit_price`).
    Strip all project-specific quantities, dimensions, contractor names, and calculated totals.
    """
    if not isinstance(raw_item, dict):
        return None

    code = re.sub(r"\s+", " ", str(raw_item.get("code") or default_code or "")).strip().upper()
    category = str(raw_item.get("category") or default_category or "").strip()
    description = str(raw_item.get("description") or "").strip()
    unit = normalize_standard_unit(raw_item.get("unit"), allow_empty=False)
    unit_price = _safe_float(raw_item.get("unit_price"), 0.0)

    if not description and not code:
        return None

    if not category:
        category = default_category or _classify_engineering_category("", description)

    item_type = normalize_item_type(
        raw_item.get("item_type"),
        code=code,
        category=category,
        description=description,
        default_item_type=default_item_type,
        scope_hint=scope_hint,
    )

    formula_key = str(raw_item.get("formula_key") or "").strip()
    if not formula_key and code in SLOT_TO_FORMULA_KEY and item_type in (ITEM_TYPE_CORE_STR, ITEM_TYPE_CORE_FIN):
        formula_key = SLOT_TO_FORMULA_KEY[code]

    sanitized_out: Dict[str, Any] = {
        "code": code,
        "item_type": item_type,
        "category": category,
        "description": description,
        "unit": unit,
        "unit_price": unit_price,
    }
    if formula_key:
        sanitized_out["formula_key"] = formula_key
    return sanitized_out


def sanitize_master_store(raw_store: Any) -> Dict[str, Any]:
    """Validate and sanitize the full master store dictionary."""
    templates_in = {}
    if isinstance(raw_store, dict):
        if isinstance(raw_store.get("templates"), dict):
            templates_in = raw_store["templates"]
        elif all(isinstance(v, dict) and "items" in v for v in raw_store.values()):
            templates_in = raw_store

    templates_out: Dict[str, Dict[str, Any]] = {}
    for tpl_id, tpl_obj in templates_in.items():
        if not isinstance(tpl_obj, dict):
            continue
        tid = str(tpl_id).strip()
        if not tid:
            continue
        is_default = bool(tpl_obj.get("is_default", False))
        if tid == CORE_TEMPLATE_ID:
            is_default = True
        scope = normalize_template_scope(tpl_obj.get("scope"))
        raw_items = tpl_obj.get("items") if isinstance(tpl_obj.get("items"), list) else []
        clean_items: List[Dict[str, Any]] = []
        for idx, it in enumerate(raw_items, start=1):
            it_cat = str(it.get("category") or "") if isinstance(it, dict) else ""
            it_desc = str(it.get("description") or "") if isinstance(it, dict) else ""
            raw_it_code = str(it.get("code") or "").strip() if isinstance(it, dict) else ""
            disc = _infer_item_discipline(raw_it_code, it_cat, it_desc, scope_hint=scope)
            if tid == CORE_TEMPLATE_ID or is_default:
                fallback_item_type = ITEM_TYPE_CORE_FIN if disc == "تشطيبات" else ITEM_TYPE_CORE_STR
            else:
                fallback_item_type = ITEM_TYPE_ADD_FIN if disc == "تشطيبات" else ITEM_TYPE_ADD_STR
            eff_type = normalize_item_type(
                it.get("item_type") if isinstance(it, dict) else "",
                code=raw_it_code,
                category=it_cat,
                description=it_desc,
                default_item_type=fallback_item_type,
                scope_hint=scope,
            )
            fallback_code = raw_it_code.upper() if raw_it_code else get_next_item_code(eff_type, clean_items)
            sanitized = sanitize_template_item(
                it,
                default_code=fallback_code,
                default_category="إنشائي" if scope in (ITEM_TYPE_CORE_STR, ITEM_TYPE_ADD_STR) else ("مباني وتشطيبات" if scope in (ITEM_TYPE_CORE_FIN, ITEM_TYPE_ADD_FIN) else ""),
                default_item_type=fallback_item_type,
                scope_hint=scope,
            )
            if sanitized is not None:
                clean_items.append(sanitized)
        clean_items = sort_master_database_items(clean_items)
        templates_out[tid] = {
            "name": str(tpl_obj.get("name") or tid).strip(),
            "is_default": is_default,
            "scope": scope,
            "source": str(tpl_obj.get("source") or ("Control Room Finishing - Module 16" if is_default else "Manual Master Entry")).strip(),
            "items": clean_items,
        }

    return {"templates": templates_out}


def _sync_session_state(store: Dict[str, Any]) -> None:
    """Sync live master store into both st.session_state['master_templates'] and st.session_state['central_items_db']."""
    if st is None:
        return
    try:
        cloned = copy.deepcopy(store)
        st.session_state["master_templates"] = cloned
        st.session_state["central_items_db"] = copy.deepcopy(cloned)
    except Exception:
        pass


def _extract_flat_code_map(store: Optional[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    """Extract {CODE_UPPER: item_dict} from a master store structure."""
    out: Dict[str, Dict[str, Any]] = {}
    if not isinstance(store, dict):
        return out
    templates = store.get("templates")
    if not isinstance(templates, dict):
        return out
    for tpl in templates.values():
        if not isinstance(tpl, dict):
            continue
        for it in (tpl.get("items") or []):
            if not isinstance(it, dict):
                continue
            cu = str(it.get("code") or "").strip().upper()
            if cu:
                out[cu] = it
    return out


def _propagate_central_db_update_to_modules(
    prev_store: Optional[Dict[str, Any]],
    new_store: Dict[str, Any],
) -> None:
    """
    Real-Time Cross-Module Synchronization (Modules 1, 15, and 16):
    Whenever the central Items & Unit Rate Database is saved from ANY module:
      1. Bump shared `central_items_db_version` & per-module table versions.
      2. Invalidate stale in-memory Module 16 registries (`mod1_projects` / `mod15_projects`).
      3. Sync changed unit rates & item metadata (name/unit/description) into live
         session rates and saved project BOQ snapshots where rates followed the central DB,
         so Module 1, Module 15, and Module 16 recalculate live instantaneously.
    """
    old_map = _extract_flat_code_map(prev_store)
    new_map = _extract_flat_code_map(new_store)

    changed_codes: Dict[str, Tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]]]] = {}
    all_codes = set(old_map.keys()) | set(new_map.keys())
    for cu in all_codes:
        o_it = old_map.get(cu)
        n_it = new_map.get(cu)
        if o_it != n_it:
            changed_codes[cu] = (o_it, n_it)

    if st is not None:
        try:
            st.session_state["central_items_db_version"] = int(st.session_state.get("central_items_db_version", 0)) + 1
            st.session_state["_m1_boq_table_ver"] = int(st.session_state.get("_m1_boq_table_ver", 0)) + 1
            st.session_state["_m15_boq_table_ver"] = int(st.session_state.get("_m15_boq_table_ver", 0)) + 1
            st.session_state.pop("mod1_projects", None)
            st.session_state.pop("mod15_projects", None)

            # Project-level unit rates are intentionally NOT touched here (Prompt #46):
            # master catalog rates never overwrite rates saved/edited inside a project.
        except Exception:
            pass

    # Propagate changed central DB metadata & rates to saved project BOQ snapshots in profiles.json
    if changed_codes:
        try:
            import modules.settings as _S_prof
            full_pdata = _S_prof.load_profiles_data()
            all_projs = full_pdata.get("profiles", {}) if isinstance(full_pdata, dict) else {}
            if isinstance(all_projs, dict) and all_projs:
                projs_modified = False
                for _pname, _pinfo in all_projs.items():
                    if not isinstance(_pinfo, dict):
                        continue
                    pdata = _pinfo.get("data")
                    if not isinstance(pdata, dict):
                        continue

                    # Sync saved BOQ snapshot records (`mod1_boq_saved` & `mod15_boq_saved`)
                    for snap_key in ("mod1_boq_saved", "mod15_boq_saved"):
                        snap = pdata.get(snap_key)
                        if not isinstance(snap, dict) or not isinstance(snap.get("records"), list):
                            continue
                        new_recs = []
                        snap_changed = False
                        for rec in snap["records"]:
                            if not isinstance(rec, dict):
                                new_recs.append(rec)
                                continue
                            cu = str(rec.get("كود البند") or rec.get("db_code") or rec.get("code") or "").strip().upper()
                            if cu and cu in changed_codes:
                                o_it, n_it = changed_codes[cu]
                                if n_it is None:
                                    # Deleted from central DB -> remove additional manual item from snapshot
                                    if cu.startswith(("SM-", "FM-")):
                                        snap_changed = True
                                        continue
                                else:
                                    new_p = round(float(n_it.get("unit_price", 0.0) or 0.0), 2)
                                    old_p = round(float(o_it.get("unit_price", 0.0) or 0.0), 2) if isinstance(o_it, dict) else None
                                    # Sync item name / unit / description metadata
                                    n_cat = str(n_it.get("category") or "").strip()
                                    n_unit = str(n_it.get("unit") or "").strip()
                                    n_desc = str(n_it.get("description") or "").strip()
                                    for ik in ("اسم البند", "البند (Item)"):
                                        if ik in rec and n_cat and rec.get(ik) != n_cat:
                                            rec[ik] = n_cat
                                            snap_changed = True
                                    for uk in ("وحدة القياس", "الوحدة (Unit)"):
                                        if uk in rec and n_unit and rec.get(uk) != n_unit:
                                            rec[uk] = n_unit
                                            snap_changed = True
                                    for dk in ("توصيف البند الهندسي", "توصيف البند (Description)"):
                                        if dk in rec and n_desc and rec.get(dk) != n_desc:
                                            rec[dk] = n_desc
                                            snap_changed = True
                            new_recs.append(rec)
                        if snap_changed:
                            snap["records"] = new_recs
                            projs_modified = True
                if projs_modified:
                    _S_prof.save_profiles_data(full_pdata)
        except Exception:
            pass


# ═══════════════════════════════════════════════════════════════════════════════
#  3. SEEDING ENGINE FROM `Control Room Finishing` (MODULE 16 INTEGRATED BOQ)
# ═══════════════════════════════════════════════════════════════════════════════

def _build_item_from_boq_row(
    row: Dict[str, Any],
    code: str,
    section_hint: str = "",
    explicit_category: str = "",
) -> Optional[Dict[str, Any]]:
    """Convert a raw Module 1 / Module 15 / Module 16 BOQ record into a sanitized master item."""
    if not isinstance(row, dict):
        return None

    # Ignore total / summary rows
    if row.get("is_total", False) or row.get("code") == "total_cost" or row.get("source_type") == "total":
        return None

    raw_title = (
        row.get("البند (Item)")
        or row.get("البند Item")
        or row.get("البند")
        or row.get("clean_name")
        or row.get("name")
        or row.get("item")
        or ""
    )
    title = _clean_item_title(raw_title)
    if any(t in title for t in ("إجمالي التكلفة", "الإجمالي العام", "Grand Total", "Total Cost")):
        return None

    raw_desc = (
        row.get("توصيف البند (Description)")
        or row.get("توصيف البند")
        or row.get("description")
        or row.get("desc")
        or ""
    )
    desc_clean = str(raw_desc or "").strip()

    if title and desc_clean:
        if title.lower() in desc_clean.lower():
            full_desc = desc_clean
        else:
            full_desc = f"{title} — {desc_clean}"
    else:
        full_desc = title or desc_clean

    if not full_desc:
        return None

    unit = str(
        row.get("الوحدة (Unit)")
        or row.get("الوحدة")
        or row.get("unit")
        or "م² (m²)"
    ).strip() or "م² (m²)"

    unit_price = _safe_float(
        row.get("سعر الوحدة (ج.م)")
        if "سعر الوحدة (ج.م)" in row
        else (
            row.get("سعر الوحدة")
            if "سعر الوحدة" in row
            else (
                row.get("unit_price")
                if "unit_price" in row
                else (
                    row.get("u_price")
                    if "u_price" in row
                    else row.get("unit_price_num", 0.0)
                )
            )
        ),
        0.0,
    )

    cat_from_row = str(
        explicit_category
        or row.get("category")
        or ""
    ).strip()
    if not cat_from_row or "Module 1" in cat_from_row or "Module 15" in cat_from_row:
        cat_from_row = _classify_engineering_category(title, desc_clean, section_hint=section_hint)

    default_seeded_type = ITEM_TYPE_CORE_FIN if section_hint == "finishing" else ITEM_TYPE_CORE_STR
    return sanitize_template_item(
        {
            "code": code,
            "item_type": str(row.get("item_type") or default_seeded_type).strip(),
            "category": cat_from_row,
            "description": full_desc,
            "unit": unit,
            "unit_price": unit_price,
        },
        default_item_type=default_seeded_type,
        scope_hint=section_hint,
    )


def _extract_items_from_profiles_payload(payload: Dict[str, Any]) -> Tuple[List[Dict[str, Any]], str]:
    """
    Locate `Control Room Finishing` inside a profiles.json / backup JSON payload and extract
    Module 16's Integrated BOQ items (both Module 1 structural + Module 15 finishing).
    """
    profiles = payload.get("profiles") if isinstance(payload.get("profiles"), dict) else None
    if profiles is None:
        # Handle single-project export format: {"name": "...", "data": {...}}
        if isinstance(payload.get("data"), dict):
            profiles = {str(payload.get("name") or "Control Room Finishing"): payload}
        else:
            return [], ""

    # 1. Locate Control Room Finishing project (case-insensitive)
    target_name: Optional[str] = None
    target_data: Dict[str, Any] = {}
    for pname, pinfo in profiles.items():
        if _is_control_room_finishing_name(pname):
            target_name = pname
            target_data = pinfo.get("data", pinfo) if isinstance(pinfo, dict) else {}
            break

    if not target_data:
        # Fallback: locate any profile whose Module 16 master name mentions Control Room & Integrated BOQ
        for pname, pinfo in profiles.items():
            d = pinfo.get("data", pinfo) if isinstance(pinfo, dict) else {}
            m16_name = str(d.get("m16_calc_master_name") or d.get("m16_master_project_name") or "")
            if "control room" in m16_name.lower() and ("integrated boq" in m16_name.lower() or "المقايسة" in m16_name):
                target_name = pname
                target_data = d
                break

    if not target_data:
        return [], ""

    # 2. Identify Module 16 linked sub-projects (Module 1 structural + Module 15 finishing)
    mod1_proj_name = str(
        target_data.get("m16_calc_mod1_proj")
        or target_data.get("m16_sel_mod1_proj")
        or ""
    ).strip()
    mod15_proj_name = str(
        target_data.get("m16_calc_mod15_proj")
        or target_data.get("m16_sel_mod15_proj")
        or target_name
        or ""
    ).strip()

    mod1_records: List[Dict[str, Any]] = []
    mod15_records: List[Dict[str, Any]] = []

    # Extract Module 1 records from linked structural project (or inside target_data directly)
    if mod1_proj_name and mod1_proj_name in profiles:
        m1_d = profiles[mod1_proj_name].get("data", profiles[mod1_proj_name])
        saved1 = m1_d.get("mod1_boq_saved") if isinstance(m1_d, dict) else None
        if isinstance(saved1, dict) and isinstance(saved1.get("records"), list):
            mod1_records = saved1["records"]
    if not mod1_records and isinstance(target_data.get("mod1_boq_saved"), dict):
        mod1_records = target_data["mod1_boq_saved"].get("records", []) or []

    # Fallback: search sibling Control Room Structure profile if link wasn't exact
    if not mod1_records:
        for pname, pinfo in profiles.items():
            norm = _normalize_match_key(pname)
            if "control room" in norm and ("structure" in norm or norm == "control room"):
                d = pinfo.get("data", pinfo) if isinstance(pinfo, dict) else {}
                saved1 = d.get("mod1_boq_saved")
                if isinstance(saved1, dict) and isinstance(saved1.get("records"), list) and saved1["records"]:
                    mod1_records = saved1["records"]
                    break

    # Extract Module 15 records from Control Room Finishing (or linked mod15 project)
    if mod15_proj_name and mod15_proj_name in profiles:
        m15_d = profiles[mod15_proj_name].get("data", profiles[mod15_proj_name])
        saved15 = m15_d.get("mod15_boq_saved") if isinstance(m15_d, dict) else None
        if isinstance(saved15, dict) and isinstance(saved15.get("records"), list):
            mod15_records = saved15["records"]
    if not mod15_records and isinstance(target_data.get("mod15_boq_saved"), dict):
        mod15_records = target_data["mod15_boq_saved"].get("records", []) or []

    items: List[Dict[str, Any]] = []
    for idx, rec in enumerate(mod1_records, start=1):
        built = _build_item_from_boq_row(rec, code=f"SA-{idx}", section_hint="structural")
        if built is not None:
            items.append(built)

    for idx, rec in enumerate(mod15_records, start=1):
        built = _build_item_from_boq_row(rec, code=f"FA-{idx}", section_hint="finishing")
        if built is not None:
            items.append(built)

    # Also support explicit integrated_boq list if present in a custom export JSON
    if not items:
        for key_cand in ("integrated_boq", "m16_integrated_boq", "boq_items", "records", "items"):
            raw_list = target_data.get(key_cand)
            if isinstance(raw_list, list) and raw_list:
                for rec in raw_list:
                    built = _build_item_from_boq_row(rec, code="")
                    if built is not None:
                        if not built.get("code"):
                            built["code"] = get_next_item_code(built.get("item_type", ITEM_TYPE_ADD_STR), items)
                        items.append(built)
                break

    src_label = f"{target_name or 'Control Room Finishing'} - Module 16"
    return items, src_label


def _extract_items_from_xlsx_bytes(file_bytes: bytes, source_name: str = "Uploaded Excel") -> Tuple[List[Dict[str, Any]], str]:
    """
    Parse a Module 16 exported Excel workbook (.xlsx) — locating sheet `Integrated BOQ`
    or any sheet containing `المقايسة الهندسية الموحدة` — and extract sanitized BOQ items.
    """
    import openpyxl

    wb = openpyxl.load_workbook(io.BytesIO(file_bytes), data_only=True)
    candidate_sheets = []
    for sname in wb.sheetnames:
        low = sname.lower()
        if "integrated" in low or "boq" in low or "المقايسة" in sname:
            candidate_sheets.insert(0, sname)
        else:
            candidate_sheets.append(sname)

    items: List[Dict[str, Any]] = []
    str_counter = 0
    fin_counter = 0

    for sname in candidate_sheets:
        ws = wb[sname]
        header_row_idx: Optional[int] = None
        col_map: Dict[str, int] = {}

        for r_idx in range(1, min(ws.max_row + 1, 35)):
            row_vals = [str(ws.cell(r_idx, c).value or "").strip() for c in range(1, min(ws.max_column + 1, 20))]
            joined = " | ".join(row_vals)
            if (
                ("البند" in joined or "Item" in joined or "Description" in joined or "توصيف" in joined)
                and ("الوحدة" in joined or "Unit" in joined or "سعر" in joined or "Price" in joined)
            ):
                header_row_idx = r_idx
                for c_idx, h_txt in enumerate(row_vals, start=1):
                    hl = h_txt.lower()
                    if "القسم" in h_txt or "المرحلة" in h_txt or "category" in hl or "التصنيف" in h_txt or "اسم البند" in h_txt:
                        col_map["category"] = c_idx
                    elif "توصيف" in h_txt or "description" in hl:
                        col_map["description"] = c_idx
                    elif "البند" in h_txt or ("item" in hl and "no" not in hl):
                        col_map["item"] = c_idx
                    elif "الوحدة" in h_txt or "unit" in hl:
                        if "سعر" not in h_txt and "price" not in hl:
                            col_map["unit"] = c_idx
                        else:
                            col_map["unit_price"] = c_idx
                    elif "سعر" in h_txt or "price" in hl or "rate" in hl:
                        col_map["unit_price"] = c_idx
                    elif "code" in hl or "كود" in h_txt:
                        col_map["code"] = c_idx
                break

        if header_row_idx is None or not (col_map.get("item") or col_map.get("description")):
            continue

        for r_idx in range(header_row_idx + 1, ws.max_row + 1):
            item_val = str(ws.cell(r_idx, col_map["item"]).value or "").strip() if "item" in col_map else ""
            desc_val = str(ws.cell(r_idx, col_map["description"]).value or "").strip() if "description" in col_map else ""
            cat_val = str(ws.cell(r_idx, col_map["category"]).value or "").strip() if "category" in col_map else ""
            unit_val = str(ws.cell(r_idx, col_map["unit"]).value or "").strip() if "unit" in col_map else "م² (m²)"
            price_val = ws.cell(r_idx, col_map["unit_price"]).value if "unit_price" in col_map else 0.0
            code_val = str(ws.cell(r_idx, col_map["code"]).value or "").strip() if "code" in col_map else ""

            if not item_val and not desc_val:
                continue
            if any(skip in f"{item_val} {desc_val} {cat_val}" for skip in ("الإجمالي", "إجمالي التكلفة", "Grand Total", "Subtotal", "إجمالي القسم")):
                continue

            sec_hint = ""
            if "module 15" in cat_val.lower() or "التشطيبات" in cat_val or "المباني" in cat_val:
                sec_hint = "finishing"
            elif "module 1" in cat_val.lower() or "الهيكل" in cat_val or "تحت الأرض" in cat_val:
                sec_hint = "structural"

            if not code_val:
                if sec_hint == "structural":
                    str_counter += 1
                    code_val = f"SA-{str_counter}"
                else:
                    fin_counter += 1
                    code_val = f"FA-{fin_counter}"

            built = _build_item_from_boq_row(
                {
                    "البند (Item)": item_val,
                    "توصيف البند (Description)": desc_val,
                    "الوحدة (Unit)": unit_val,
                    "سعر الوحدة (ج.م)": price_val,
                    "category": cat_val,
                },
                code=code_val,
                section_hint=sec_hint,
            )
            if built is not None:
                items.append(built)

        if items:
            break

    return items, f"{source_name} - Module 16"


def _discover_workspace_seed_items() -> Tuple[List[Dict[str, Any]], str]:
    """
    Search workspace & project folders (.json / .xlsx) for `Control Room Finishing`
    (case-insensitive) and extract Module 16's Integrated BOQ items.
    """
    candidate_json_paths: List[str] = []
    for base_fn in ("profiles.json", "ECP203_All_Projects_Backup.json"):
        p = os.path.join(PROJECT_ROOT, base_fn)
        if os.path.isfile(p):
            candidate_json_paths.append(p)

    # Scan projects/, data/, and root for additional matching .json / .xlsx files
    search_dirs = [
        PROJECT_ROOT,
        os.path.join(PROJECT_ROOT, "projects"),
        os.path.join(PROJECT_ROOT, "data"),
    ]
    candidate_xlsx_paths: List[str] = []
    for sdir in search_dirs:
        if not os.path.isdir(sdir):
            continue
        try:
            for fn in sorted(os.listdir(sdir)):
                fpath = os.path.join(sdir, fn)
                if not os.path.isfile(fpath):
                    continue
                low = fn.lower()
                if low == "boq_templates_master.json":
                    continue
                if low.endswith(".json") and fpath not in candidate_json_paths:
                    if "control" in low or "finishing" in low or "profile" in low or "backup" in low:
                        candidate_json_paths.append(fpath)
                elif low.endswith(".xlsx"):
                    if "control" in low or "integrated" in low or "boq" in low or "finishing" in low:
                        candidate_xlsx_paths.append(fpath)
        except Exception:
            continue

    # 1. Try JSON project stores first
    for jpath in candidate_json_paths:
        try:
            with open(jpath, "r", encoding="utf-8") as f:
                payload = json.load(f)
            if isinstance(payload, dict):
                items, src = _extract_items_from_profiles_payload(payload)
                if items:
                    return items, CORE_TEMPLATE_SOURCE
        except Exception:
            continue

    # 2. Try matching .xlsx workbooks if no JSON matched
    for xpath in candidate_xlsx_paths:
        try:
            with open(xpath, "rb") as f:
                items, src = _extract_items_from_xlsx_bytes(f.read(), source_name=os.path.basename(xpath))
            if items:
                return items, CORE_TEMPLATE_SOURCE
        except Exception:
            continue

    return [], CORE_TEMPLATE_SOURCE


def seed_from_control_room_finishing(
    uploaded_file: Any = None,
    force_reseed: bool = False,
) -> Dict[str, Any]:
    """
    One-Time Auto-Migration:
    If `data/boq_templates_master.json` does not exist yet (or `force_reseed=True` / `uploaded_file` supplied),
    extracts all structural + finishing items from Module 16 inside `Control Room Finishing`
    and saves them as a protected Core Default Template (`is_default: true`).
    """
    with _MASTER_FILE_LOCK:
        if os.path.isfile(MASTER_TEMPLATES_PATH) and not force_reseed and uploaded_file is None:
            return load_master_templates(force_reload=True)

        extracted_items: List[Dict[str, Any]] = []
        source_desc: str = CORE_TEMPLATE_SOURCE

        if uploaded_file is not None:
            fname = str(getattr(uploaded_file, "name", "uploaded_file"))
            raw_bytes = uploaded_file.getvalue() if hasattr(uploaded_file, "getvalue") else uploaded_file.read()
            if fname.lower().endswith(".xlsx"):
                extracted_items, source_desc = _extract_items_from_xlsx_bytes(raw_bytes, source_name=fname)
            else:
                try:
                    payload = json.loads(raw_bytes.decode("utf-8-sig"))
                    if isinstance(payload, dict):
                        # Support uploading a master store JSON directly OR a project/profiles JSON
                        if isinstance(payload.get("templates"), dict):
                            first_tpl = next(iter(payload["templates"].values()), {})
                            raw_list = first_tpl.get("items", []) if isinstance(first_tpl, dict) else []
                            extracted_items = []
                            for it in raw_list:
                                s = sanitize_template_item(it, default_code="")
                                if s is not None:
                                    if not s.get("code"):
                                        s["code"] = get_next_item_code(s.get("item_type", ITEM_TYPE_ADD_STR), extracted_items)
                                    extracted_items.append(s)
                            source_desc = str(first_tpl.get("source") or f"{fname} - Module 16")
                        else:
                            extracted_items, source_desc = _extract_items_from_profiles_payload(payload)
                    elif isinstance(payload, list):
                        for rec in payload:
                            built = _build_item_from_boq_row(rec, code="")
                            if built is not None:
                                if not built.get("code"):
                                    built["code"] = get_next_item_code(built.get("item_type", ITEM_TYPE_ADD_STR), extracted_items)
                                extracted_items.append(built)
                        source_desc = f"{fname} - Module 16"
                except Exception:
                    extracted_items = []
        else:
            extracted_items, source_desc = _discover_workspace_seed_items()

        # Merge with existing custom templates if reseeding an existing file
        existing_templates: Dict[str, Any] = {}
        if os.path.isfile(MASTER_TEMPLATES_PATH):
            try:
                with open(MASTER_TEMPLATES_PATH, "r", encoding="utf-8") as f:
                    prev = sanitize_master_store(json.load(f))
                existing_templates = prev.get("templates", {})
            except Exception:
                existing_templates = {}

        if extracted_items or CORE_TEMPLATE_ID not in existing_templates:
            existing_templates[CORE_TEMPLATE_ID] = {
                "name": CORE_TEMPLATE_NAME,
                "is_default": True,
                "scope": "all",
                "source": source_desc or CORE_TEMPLATE_SOURCE,
                "items": extracted_items,
            }

        store = sanitize_master_store({"templates": existing_templates})
        save_master_templates(store)
        return store


# ═══════════════════════════════════════════════════════════════════════════════
#  4. THREAD-SAFE MASTER STORE LOAD / SAVE API
# ═══════════════════════════════════════════════════════════════════════════════

def load_master_templates(force_reload: bool = False) -> Dict[str, Any]:
    """
    Thread-safe UTF-8 JSON read helper synced with `st.session_state["master_templates"]`.
    Automatically triggers one-time seeding if `data/boq_templates_master.json` does not exist yet.
    """
    with _MASTER_FILE_LOCK:
        if not os.path.isfile(MASTER_TEMPLATES_PATH):
            return seed_from_control_room_finishing()

        store: Optional[Dict[str, Any]] = None
        needs_item_type_migration = False
        try:
            with open(MASTER_TEMPLATES_PATH, "r", encoding="utf-8") as f:
                raw = json.load(f)
            if isinstance(raw, dict) and isinstance(raw.get("templates"), dict):
                for _t in raw["templates"].values():
                    if isinstance(_t, dict) and isinstance(_t.get("items"), list):
                        for _it in _t["items"]:
                            if isinstance(_it, dict) and _it.get("item_type") not in VALID_ITEM_TYPES:
                                needs_item_type_migration = True
                                break
                    if needs_item_type_migration:
                        break
            store = sanitize_master_store(raw)
        except Exception:
            store = {"templates": {}}

        if not store.get("templates"):
            store = seed_from_control_room_finishing(force_reseed=True)
            if _apply_fa1_fa7_canonical_migration(store):
                save_master_templates(store)
        else:
            fa_migrated = _apply_fa1_fa7_canonical_migration(store)
            if needs_item_type_migration or fa_migrated:
                save_master_templates(store)

        _sync_session_state(store)
        return copy.deepcopy(store)


def save_master_templates(store_data: Dict[str, Any]) -> bool:
    """
    Thread-safe atomic UTF-8 JSON write helper synced immediately with
    `st.session_state["master_templates"]`, `st.session_state["central_items_db"]`,
    and live cross-module caches (Modules 1, 15, and 16).
    """
    with _MASTER_FILE_LOCK:
        prev_store: Optional[Dict[str, Any]] = None
        try:
            if os.path.isfile(MASTER_TEMPLATES_PATH):
                with open(MASTER_TEMPLATES_PATH, "r", encoding="utf-8") as pf:
                    prev_store = sanitize_master_store(json.load(pf))
        except Exception:
            prev_store = None

        sanitized = sanitize_master_store(store_data)
        os.makedirs(DATA_DIR, exist_ok=True)
        tmp_path: Optional[str] = None
        try:
            fd, tmp_path = tempfile.mkstemp(prefix=".boq_master_", suffix=".tmp", dir=DATA_DIR)
            with os.fdopen(fd, "w", encoding="utf-8") as tf:
                json.dump(sanitized, tf, ensure_ascii=False, indent=2)
                tf.flush()
                os.fsync(tf.fileno())
            os.replace(tmp_path, MASTER_TEMPLATES_PATH)
            _sync_session_state(sanitized)
            _propagate_central_db_update_to_modules(prev_store, sanitized)
            return True
        except Exception:
            if tmp_path and os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except Exception:
                    pass
            return False


def get_master_template_items(
    template_id: Optional[str] = None,
    scope_filter: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Return a clean deep-copied list of sanitized items from the master store."""
    store = load_master_templates()
    templates = store.get("templates", {})
    if template_id:
        tpl = templates.get(template_id)
        if not isinstance(tpl, dict):
            return []
        return copy.deepcopy(tpl.get("items", []))

    out: List[Dict[str, Any]] = []
    for tpl in templates.values():
        if scope_filter and tpl.get("scope") not in ("all", scope_filter):
            continue
        out.extend(copy.deepcopy(tpl.get("items", [])))
    return out


def build_project_boq_snapshot_from_template(
    template_id: str,
    template_obj: Dict[str, Any],
    module_key: str = "",
) -> Dict[str, Any]:
    """
    Build an isolated copy of a master template for the active project (`project_boq`).
    Modifying quantities or unit prices inside `project_boq` NEVER affects
    `data/boq_templates_master.json`.
    """
    copied_items: List[Dict[str, Any]] = []
    tpl_scope_norm = normalize_template_scope(template_obj.get("scope"))
    is_core_tpl = (template_id == CORE_TEMPLATE_ID or bool(template_obj.get("is_default")))
    for item in template_obj.get("items", []):
        disc = _infer_item_discipline(
            str(item.get("code") or "") if isinstance(item, dict) else "",
            str(item.get("category") or "") if isinstance(item, dict) else "",
            str(item.get("description") or "") if isinstance(item, dict) else "",
            scope_hint=tpl_scope_norm,
        )
        default_tpl_type = (
            (ITEM_TYPE_CORE_FIN if disc == "تشطيبات" else ITEM_TYPE_CORE_STR)
            if is_core_tpl
            else (ITEM_TYPE_ADD_FIN if disc == "تشطيبات" else ITEM_TYPE_ADD_STR)
        )
        sanitized = sanitize_template_item(item, default_item_type=default_tpl_type, scope_hint=tpl_scope_norm)
        if sanitized is not None:
            copied_items.append({
                "code": sanitized["code"],
                "item_type": sanitized["item_type"],
                "category": sanitized["category"],
                "description": sanitized["description"],
                "unit": sanitized["unit"],
                "unit_price": sanitized["unit_price"],
                "quantity": 0.0,
            })
    return {
        "applied_template_id": template_id,
        "applied_template_name": str(template_obj.get("name") or template_id),
        "applied_from_module": module_key,
        "applied_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "isolated": True,
        "items": copied_items,
    }


_STANDARD_TO_DISPLAY_UNIT: Dict[str, str] = {
    "m²": "م² (m²)",
    "m³": "م³ (m³)",
    "L.M": "متر طولي L.M",
    "No.": "عدد (No.)",
    "Lot": "مقطوعية (L.S)",
    "KG": "كجم (KG)",
}


def format_master_display_unit(unit: Any, fallback: str = "م² (m²)") -> str:
    """Convert standardized Master BOQ unit (`m²`, `m³`, `L.M`, `No.`, `Lot`, `KG`) into bilingual display label."""
    norm = normalize_standard_unit(unit, allow_empty=True)
    if norm and norm in _STANDARD_TO_DISPLAY_UNIT:
        return _STANDARD_TO_DISPLAY_UNIT[norm]
    raw = str(unit or "").strip()
    return raw or fallback


def _get_core_master_items() -> List[Dict[str, Any]]:
    store = load_master_templates()
    tpl = store.get("templates", {}).get(CORE_TEMPLATE_ID, {})
    items = tpl.get("items", []) if isinstance(tpl, dict) else []
    return [it for it in items if isinstance(it, dict)]


def get_master_basic_items(scope: str) -> List[Dict[str, Any]]:
    """Re-export unified live loader from `utils.boq_master`."""
    from utils.boq_master import get_master_basic_items as _get_master_basic_items
    return _get_master_basic_items(scope)


def get_master_core_items_for_mod1() -> Dict[str, Dict[str, Any]]:
    """
    Read Module 1's 10 core structural BOQ items directly from `data/boq_templates_master.json`,
    returning a map keyed by `rate_key` (`cw_rate_excavation` .. `cw_rate_damp_proof`).
    """
    items = _get_core_master_items()
    ordered_codes = list(MOD1_CORE_CODE_MAP.keys())  # SA-1 .. SA-10
    matched: Dict[str, Dict[str, Any]] = {}

    # Pass 0 (Prompt #56): exact immutable `formula_key` match (immune to row reordering)
    for it in items:
        fk = str(it.get("formula_key") or "").strip()
        if fk and fk in FORMULA_KEY_TO_SLOT:
            slot_from_fk = FORMULA_KEY_TO_SLOT[fk]
            if slot_from_fk in MOD1_CORE_CODE_MAP and slot_from_fk not in matched:
                matched[slot_from_fk] = it

    # Pass 1: exact SA-# (or legacy STR-## / numeric 1..12) code match
    for it in items:
        code_raw = str(it.get("code") or "").strip()
        code_u = code_raw.upper()
        slot_code: Optional[str] = None
        if code_u in MOD1_CORE_CODE_MAP:
            slot_code = code_u
        else:
            m_sa = re.match(r"^(?:SA|STR)-0*(\d+)$", code_u)
            if m_sa:
                idx = int(m_sa.group(1))
                if 1 <= idx <= len(ordered_codes):
                    slot_code = ordered_codes[idx - 1]
            elif code_raw.isdigit():
                idx = int(code_raw)
                if 1 <= idx <= len(ordered_codes):
                    slot_code = ordered_codes[idx - 1]
        if slot_code and slot_code not in matched:
            matched[slot_code] = it

    # Pass 2: positional fallback across `أساسي إنشاءات` items for any unfilled slot
    core_str_items = [it for it in items if str(it.get("item_type") or "").strip() == ITEM_TYPE_CORE_STR]
    for pos, slot_code in enumerate(ordered_codes):
        if slot_code not in matched and pos < len(core_str_items):
            matched[slot_code] = core_str_items[pos]

    out: Dict[str, Dict[str, Any]] = {}
    for slot_code, mapping in MOD1_CORE_CODE_MAP.items():
        it = matched.get(slot_code)
        if not it:
            continue
        rk = mapping["rate_key"]
        ik = mapping["item_key"]
        std_unit = normalize_standard_unit(it.get("unit"), allow_empty=True)
        out[rk] = {
            "code": str(it.get("code") or slot_code),
            "item_key": ik,
            "rate_key": rk,
            "category": str(it.get("category") or "").strip(),
            "description": str(it.get("description") or "").strip(),
            "unit": std_unit,
            "display_unit": format_master_display_unit(std_unit, fallback="م³ (m³)"),
            "unit_price": _safe_float(it.get("unit_price"), 0.0),
        }
    return out


def get_master_core_items_for_mod15() -> Dict[str, Dict[str, Any]]:
    """
    Read Module 15's 22 core finishing BOQ items directly from `data/boq_templates_master.json`,
    returning a map keyed by `rate_key` (`m15_rate_brick_12` .. `m15_rate_room_doors`).
    """
    items = _get_core_master_items()
    ordered_codes = list(MOD15_CORE_CODE_MAP.keys())  # FA-1 .. FA-22
    matched: Dict[str, Dict[str, Any]] = {}

    # Pass 0 (Prompt #56): exact immutable `formula_key` match (immune to row reordering)
    for it in items:
        fk = str(it.get("formula_key") or "").strip()
        if fk and fk in FORMULA_KEY_TO_SLOT:
            slot_from_fk = FORMULA_KEY_TO_SLOT[fk]
            if slot_from_fk in MOD15_CORE_CODE_MAP and slot_from_fk not in matched:
                matched[slot_from_fk] = it

    # Pass 1: exact FA-# (or legacy FIN-## / numeric 11..32) code match
    for it in items:
        code_raw = str(it.get("code") or "").strip()
        code_u = code_raw.upper()
        slot_code: Optional[str] = None
        if code_u in MOD15_CORE_CODE_MAP:
            slot_code = code_u
        else:
            m_fa = re.match(r"^(?:FA|FIN)-0*(\d+)$", code_u)
            if m_fa:
                idx = int(m_fa.group(1))
                if 1 <= idx <= len(ordered_codes):
                    slot_code = ordered_codes[idx - 1]
            elif code_raw.isdigit():
                idx = int(code_raw)
                if 11 <= idx <= 10 + len(ordered_codes):
                    slot_code = ordered_codes[idx - 11]
        if slot_code and slot_code not in matched:
            matched[slot_code] = it

    # Pass 2: positional fallback across `أساسي تشطيبات` items for any unfilled slot
    core_fin_items = [it for it in items if str(it.get("item_type") or "").strip() == ITEM_TYPE_CORE_FIN]
    for pos, slot_code in enumerate(ordered_codes):
        if slot_code not in matched and pos < len(core_fin_items):
            matched[slot_code] = core_fin_items[pos]

    out: Dict[str, Dict[str, Any]] = {}
    for slot_code, mapping in MOD15_CORE_CODE_MAP.items():
        it = matched.get(slot_code)
        if not it:
            continue
        rk = mapping["rate_key"]
        ik = mapping["item_key"]
        std_unit = normalize_standard_unit(it.get("unit"), allow_empty=True)
        out[rk] = {
            "code": str(it.get("code") or slot_code),
            "item_key": ik,
            "rate_key": rk,
            "category": str(it.get("category") or "").strip(),
            "description": str(it.get("description") or "").strip(),
            "unit": std_unit,
            "display_unit": format_master_display_unit(std_unit, fallback="م² (m²)"),
            "unit_price": _safe_float(it.get("unit_price"), 0.0),
        }
    return out


def get_master_additional_presets(
    prefer_types: Tuple[str, ...] = (ITEM_TYPE_ADD_STR, ITEM_TYPE_ADD_FIN),
) -> List[Dict[str, Any]]:
    """
    Read additional BOQ items (`إضافي إنشاءات` / `إضافي تشطيبات`) directly from
    `data/boq_templates_master.json` for use in Module 1 and Module 15 per-project manual item pickers.
    """
    items = _get_core_master_items()
    add_types = {ITEM_TYPE_ADD_STR, ITEM_TYPE_ADD_FIN}
    priority = {t: idx for idx, t in enumerate(prefer_types)}

    add_items = [it for it in items if str(it.get("item_type") or "").strip() in add_types]
    add_items.sort(key=lambda it: priority.get(str(it.get("item_type") or "").strip(), 99))

    presets: List[Dict[str, Any]] = [
        {
            "label": "✨ بند حر مخصص (إدخال يدوي حر)",
            "name": "بند إضافي مخصص",
            "unit": "م² (m²)",
            "unit_price": 500.0,
            "mat_category": "supply_install",
            "description": "بالمتر المربع، توريد وتركيب وتنفيذ البند طبقاً للمواصفات الفنية وأصول الصناعة المعتمدة واشتراطات المهندس المشرف والكود المصري ECP.",
        }
    ]
    for it in add_items:
        code = str(it.get("code") or "").strip()
        cat = str(it.get("category") or "").strip()
        desc = str(it.get("description") or "").strip()
        itype = str(it.get("item_type") or "").strip()
        if not desc:
            continue
        if " — " in desc:
            it_name, it_desc = desc.split(" — ", 1)
            it_name = it_name.strip() or cat or code
            it_desc = it_desc.strip() or desc
        else:
            it_name = (desc[:72].rstrip() + ("..." if len(desc) > 72 else "")) if desc else (cat or code)
            it_desc = desc
        icon = "🏗️" if itype == ITEM_TYPE_ADD_STR else "🎨"
        prefix_tag = f"[{code}] " if code else ""
        label = f"{icon} {prefix_tag}{cat}: {it_name}" if cat else f"{icon} {prefix_tag}{it_name}"
        presets.append(
            {
                "label": label,
                "name": it_name,
                "unit": format_master_display_unit(it.get("unit"), fallback="م² (m²)"),
                "unit_price": _safe_float(it.get("unit_price"), 0.0),
                "mat_category": "supply_install",
                "description": it_desc,
                "code": code,
                "item_type": itype,
                "category": cat,
            }
        )
    return presets


def sync_master_additional_items_for_project(
    existing_items: Optional[List[Dict[str, Any]]],
    item_type_target: str,
) -> List[Dict[str, Any]]:
    """
    Merge additional BOQ items (`إضافي إنشاءات` for Module 1 or `إضافي تشطيبات` for Module 15)
    directly from `data/boq_templates_master.json` into the active project's combined BOQ items list,
    preserving each project's isolated `net_qty` while keeping unit, unit_price, and description
    synced directly from the centralized Master BOQ Store.
    """
    existing_list = [dict(x) for x in (existing_items or []) if isinstance(x, dict)]
    master_items = [
        it for it in _get_core_master_items()
        if str(it.get("item_type") or "").strip() == item_type_target
    ]

    by_code: Dict[str, Tuple[int, Dict[str, Any]]] = {}
    by_uid: Dict[str, Tuple[int, Dict[str, Any]]] = {}
    by_desc: Dict[str, Tuple[int, Dict[str, Any]]] = {}
    for idx_e, ex in enumerate(existing_list):
        mc = str(ex.get("master_code") or "").strip().lower()
        if mc and mc not in by_code:
            by_code[mc] = (idx_e, ex)
        uid_s = str(ex.get("uid") or "").strip()
        if uid_s and uid_s not in by_uid:
            by_uid[uid_s] = (idx_e, ex)
        dk = _normalize_match_key(ex.get("description") or ex.get("name") or "")
        if dk and dk not in by_desc:
            by_desc[dk] = (idx_e, ex)

    matched_existing_indices: set = set()
    synced_out: List[Dict[str, Any]] = []

    fallback_pfx = ITEM_TYPE_CODE_PREFIX.get(item_type_target, "SM-")
    for m_idx, mit in enumerate(master_items, start=1):
        code = str(mit.get("code") or f"{fallback_pfx}{m_idx}").strip().upper()
        code_low = code.lower()
        cat = str(mit.get("category") or "").strip()
        desc = str(mit.get("description") or "").strip()
        if not desc:
            continue
        safe_slug = re.sub(r"[^A-Za-z0-9_]+", "_", code).strip("_") or f"{m_idx}"
        stable_uid = f"mboq_{safe_slug}"

        if " — " in desc:
            it_name, it_desc = desc.split(" — ", 1)
            it_name = it_name.strip() or cat or code
            it_desc = it_desc.strip() or desc
        else:
            it_name = cat or (desc[:72].rstrip() + ("..." if len(desc) > 72 else ""))
            it_desc = desc

        matched_pair = (
            by_code.get(code_low)
            or by_uid.get(stable_uid)
            or by_desc.get(_normalize_match_key(it_desc))
            or by_desc.get(_normalize_match_key(desc))
        )

        if matched_pair is not None:
            ex_idx, ex_obj = matched_pair
            matched_existing_indices.add(ex_idx)
            uid_final = str(ex_obj.get("uid") or stable_uid).strip() or stable_uid
            net_qty_val = _safe_float(ex_obj.get("net_qty"), 0.0)
            mat_cat_val = str(ex_obj.get("mat_category") or "supply_install")
            # Project-level override wins; master rate is only the initial default for new items.
            _ex_price = ex_obj.get("unit_price")
            unit_price_final = _safe_float(_ex_price, 0.0) if _ex_price not in (None, "") else _safe_float(mit.get("unit_price"), 0.0)
        else:
            unit_price_final = _safe_float(mit.get("unit_price"), 0.0)
            uid_final = stable_uid
            net_qty_val = 0.0
            mat_cat_val = "supply_install"

        synced_out.append(
            {
                "uid": uid_final,
                "master_code": code,
                "item_type": item_type_target,
                "category": cat,
                "name": it_name,
                "unit": format_master_display_unit(mit.get("unit"), fallback="م² (m²)"),
                "net_qty": net_qty_val,
                "unit_price": unit_price_final,
                "mat_category": mat_cat_val,
                "description": it_desc,
                "from_master_store": True,
            }
        )

    # Preserve any previously saved project-local manual entries not already represented in Master Store
    for idx_e, ex in enumerate(existing_list):
        if idx_e in matched_existing_indices:
            continue
        if ex.get("from_master_store"):
            # Item was removed from Master BOQ Store -> do not keep stale ghost copy
            continue
        synced_out.append(ex)

    return synced_out


# ═══════════════════════════════════════════════════════════════════════════════
#  5. AUDIO CHIME HELPER (WEB AUDIO API)
# ═══════════════════════════════════════════════════════════════════════════════

def _play_master_save_chime() -> None:
    """Play a gentle two-tone confirmation chime via Web Audio API when audio alerts are enabled."""
    if st is None:
        return
    try:
        from modules.iframe_helper import render_html_iframe
        ts_nonce = int(time.time() * 1000)
        render_html_iframe(
            f"""
            <script>
            // master-save-chime-{ts_nonce}
            (function() {{
                try {{
                    const pWin = window.parent || window;
                    const AudioCtx = pWin.AudioContext || pWin.webkitAudioContext || window.AudioContext || window.webkitAudioContext;
                    if (!AudioCtx) return;
                    const ctx = new AudioCtx();
                    if (ctx.state === 'suspended') ctx.resume();
                    const now = ctx.currentTime;
                    const notes = [587.33, 880.0];
                    notes.forEach(function(freq, idx) {{
                        const osc = ctx.createOscillator();
                        const gain = ctx.createGain();
                        osc.type = 'sine';
                        osc.frequency.setValueAtTime(freq, now + idx * 0.11);
                        gain.gain.setValueAtTime(0.0001, now + idx * 0.11);
                        gain.gain.linearRampToValueAtTime(0.18, now + idx * 0.11 + 0.015);
                        gain.gain.exponentialRampToValueAtTime(0.0001, now + idx * 0.11 + 0.17);
                        osc.connect(gain);
                        gain.connect(ctx.destination);
                        osc.start(now + idx * 0.11);
                        osc.stop(now + idx * 0.11 + 0.18);
                    }});
                }} catch (e) {{}}
            }})();
            </script>
            """,
            height=1,
            width=1,
        )
    except Exception:
        pass


# ═══════════════════════════════════════════════════════════════════════════════
#  6. SHARED STREAMLIT UI COMPONENT (MODULE 1 & MODULE 15)
# ═══════════════════════════════════════════════════════════════════════════════

def _make_new_template_id(name: str, existing_ids: set) -> str:
    slug = re.sub(r"[^A-Za-z0-9]+", "_", name).strip("_").upper()[:24]
    base = f"TPL_CUSTOM_{slug}" if slug else f"TPL_CUSTOM_{uuid.uuid4().hex[:6].upper()}"
    cand = base
    n = 2
    while cand in existing_ids:
        cand = f"{base}_{n}"
        n += 1
    return cand


def _items_to_editor_df(
    items: List[Dict[str, Any]],
    default_category_hint: str = "",
    default_item_type: str = ITEM_TYPE_ADD_STR,
) -> pd.DataFrame:
    if items:
        rows = [
            {
                "code": str(it.get("code") or ""),
                "item_type": normalize_item_type(
                    it.get("item_type"),
                    code=str(it.get("code") or ""),
                    category=str(it.get("category") or default_category_hint or ""),
                    description=str(it.get("description") or ""),
                    default_item_type=default_item_type,
                ),
                "category": str(it.get("category") or default_category_hint or ""),
                "description": str(it.get("description") or ""),
                "unit": normalize_standard_unit(it.get("unit"), allow_empty=False),
                "unit_price": _safe_float(it.get("unit_price"), 0.0),
                "formula_key": str(it.get("formula_key") or "").strip(),
            }
            for it in items
        ]
    else:
        rows = [
            {
                "code": "CUSTOM-01",
                "item_type": ITEM_TYPE_ADD_STR,
                "category": default_category_hint or "تشطيبات",
                "description": "",
                "unit": "m²",
                "unit_price": 0.0,
                "formula_key": "",
            }
        ]
    return pd.DataFrame(rows, columns=list(ITEM_FIELDS) + ["formula_key"])


def _normalize_boq_row_for_diff(raw: Any) -> Dict[str, Any]:
    """Normalize a single BOQ item dict for deterministic cell-by-cell comparison."""
    if not isinstance(raw, dict):
        return {
            "code": "",
            "item_type": "",
            "category": "",
            "description": "",
            "unit": "",
            "unit_price": 0.0,
        }
    return {
        "code": re.sub(r"\s+", " ", str(raw.get("code") or "")).strip(),
        "item_type": str(raw.get("item_type") or "").strip(),
        "category": str(raw.get("category") or "").strip(),
        "description": str(raw.get("description") or "").strip(),
        "unit": normalize_standard_unit(raw.get("unit"), allow_empty=True),
        "unit_price": round(_safe_float(raw.get("unit_price"), 0.0), 2),
    }


def _df_to_boq_rows(data: Any) -> List[Dict[str, Any]]:
    """Convert a DataFrame or list of item dicts into a clean list of BOQ row dicts."""
    if isinstance(data, pd.DataFrame):
        if data.empty:
            return []
        rows: List[Dict[str, Any]] = []
        for rec in data.to_dict(orient="records"):
            cleaned = {}
            for f in ITEM_FIELDS:
                v = rec.get(f, "" if f != "unit_price" else 0.0)
                if f != "unit_price" and (v is None or (isinstance(v, float) and math.isnan(v))):
                    v = ""
                cleaned[f] = v
            fk_raw = rec.get("formula_key", "")
            if fk_raw is not None and not (isinstance(fk_raw, float) and math.isnan(fk_raw)):
                fk_str = str(fk_raw).strip()
                if fk_str:
                    cleaned["formula_key"] = fk_str
            rows.append(cleaned)
        return rows
    if isinstance(data, list):
        return [dict(r) for r in data if isinstance(r, dict)]
    return []


def compute_master_boq_pending_changes(committed_data: Any, working_data: Any) -> int:
    """
    Compare a working Master BOQ dataset cell-by-cell against the committed snapshot,
    tracking added rows, deleted rows, and modified cells.
    Matches rows by normalized item code first so middle-row deletions/additions do not
    cascade false diffs onto subsequent unchanged rows, then compares unmatched rows
    cell-by-cell before counting purely added/deleted rows.
    """
    committed_rows = [_normalize_boq_row_for_diff(r) for r in _df_to_boq_rows(committed_data)]
    working_rows = [_normalize_boq_row_for_diff(r) for r in _df_to_boq_rows(working_data)]

    def _row_key_list(rows: List[Dict[str, Any]]) -> List[Tuple[str, int]]:
        occ: Dict[str, int] = {}
        keys: List[Tuple[str, int]] = []
        for idx, r in enumerate(rows):
            ck = r["code"].upper()
            base = ck if ck else f"__BLANK_{idx}"
            cnt = occ.get(base, 0)
            occ[base] = cnt + 1
            keys.append((base, cnt))
        return keys

    c_keys = _row_key_list(committed_rows)
    w_keys = _row_key_list(working_rows)
    w_map: Dict[Tuple[str, int], int] = {k: i for i, k in enumerate(w_keys)}

    matched_w_indices: set = set()
    unmatched_c: List[Dict[str, Any]] = []
    changes: int = 0

    non_code_fields = ("item_type", "category", "description", "unit", "unit_price")
    for idx, c_row in enumerate(committed_rows):
        ck = c_keys[idx]
        if ck in w_map:
            w_idx = w_map[ck]
            matched_w_indices.add(w_idx)
            w_row = working_rows[w_idx]
            for f in non_code_fields:
                if c_row[f] != w_row[f]:
                    changes += 1
        else:
            unmatched_c.append(c_row)

    unmatched_w = [w_row for idx, w_row in enumerate(working_rows) if idx not in matched_w_indices]

    pair_cnt = min(len(unmatched_c), len(unmatched_w))
    for k in range(pair_cnt):
        c_row = unmatched_c[k]
        w_row = unmatched_w[k]
        diff_cells = sum(1 for f in ITEM_FIELDS if c_row[f] != w_row[f])
        changes += max(1, diff_cells)

    changes += abs(len(unmatched_c) - len(unmatched_w))
    return int(changes)


def _get_latest_working_df(
    base_df: Any,
    editor_key: Optional[str] = None,
) -> pd.DataFrame:
    """
    Reconstruct the exact latest working Master BOQ DataFrame by applying any
    Streamlit `st.data_editor` delta state (`edited_rows`, `added_rows`, `deleted_rows`)
    stored at `st.session_state[editor_key]` on top of `base_df`.
    Works reliably even when an Approve/Save button renders above the editor widget.
    """
    if isinstance(base_df, pd.DataFrame):
        df = base_df.copy().reset_index(drop=True)
        for col in ITEM_FIELDS:
            if col not in df.columns:
                df[col] = 0.0 if col == "unit_price" else ""
        df = df[list(ITEM_FIELDS)].copy()
    else:
        rows = _df_to_boq_rows(base_df)
        df = pd.DataFrame(rows, columns=list(ITEM_FIELDS)) if rows else pd.DataFrame(columns=list(ITEM_FIELDS))

    if st is None or not editor_key:
        return df

    editor_state = st.session_state.get(editor_key)
    if isinstance(editor_state, pd.DataFrame):
        out = editor_state.copy().reset_index(drop=True)
        for col in ITEM_FIELDS:
            if col not in out.columns:
                out[col] = 0.0 if col == "unit_price" else ""
        return out[list(ITEM_FIELDS)].copy()

    if not isinstance(editor_state, dict):
        return df

    # 1. Apply cell edits (`edited_rows`: {row_idx_str: {col: new_val}})
    edited_rows = editor_state.get("edited_rows")
    if isinstance(edited_rows, dict) and not df.empty:
        for row_idx_raw, changes_dict in edited_rows.items():
            if not isinstance(changes_dict, dict):
                continue
            try:
                row_idx = int(row_idx_raw)
            except Exception:
                continue
            if 0 <= row_idx < len(df):
                for col_name, new_val in changes_dict.items():
                    if col_name in df.columns:
                        if col_name == "unit_price":
                            df.at[row_idx, col_name] = _safe_float(new_val, 0.0)
                        else:
                            df.at[row_idx, col_name] = "" if new_val is None else str(new_val)

    # 2. Apply row deletions (`deleted_rows`: [row_idx, ...])
    deleted_rows = editor_state.get("deleted_rows")
    if isinstance(deleted_rows, (list, tuple)) and not df.empty:
        valid_drop = sorted(
            {
                int(idx_raw)
                for idx_raw in deleted_rows
                if isinstance(idx_raw, (int, str)) and str(idx_raw).lstrip("-").isdigit() and 0 <= int(idx_raw) < len(df)
            },
            reverse=True,
        )
        if valid_drop:
            df = df.drop(index=valid_drop).reset_index(drop=True)

    # 3. Apply added rows (`added_rows`: [{col: val, ...}, ...])
    added_rows = editor_state.get("added_rows")
    if isinstance(added_rows, list) and added_rows:
        new_recs: List[Dict[str, Any]] = []
        for raw_add in added_rows:
            if not isinstance(raw_add, dict):
                continue
            rec = {
                "code": str(raw_add.get("code") or ""),
                "item_type": str(raw_add.get("item_type") or ""),
                "category": str(raw_add.get("category") or ""),
                "description": str(raw_add.get("description") or ""),
                "unit": str(raw_add.get("unit") or ""),
                "unit_price": _safe_float(raw_add.get("unit_price"), 0.0),
            }
            new_recs.append(rec)
        if new_recs:
            df = pd.concat([df, pd.DataFrame(new_recs, columns=list(ITEM_FIELDS))], ignore_index=True)

    return df.reset_index(drop=True)


def _build_master_boq_editable_table_html(
    items: List[Dict[str, Any]],
    *,
    module_key: str,
    selected_opt: str,
    is_new: bool,
    template_title: str,
    default_category_hint: str,
    sync_aria_lbl: str,
    name_widget_key: str,
    editor_ver: int,
    default_existing_item_type: str = ITEM_TYPE_ADD_STR,
    active_scope_filter: str = "all",
    imported_batch: Optional[Dict[str, Any]] = None,
    is_python_locked: bool = False,
    python_incomplete_codes: Optional[List[str]] = None,
    python_duplicate_codes: Optional[List[str]] = None,
    show_inner_banner: bool = True,
    banner_title: Optional[str] = None,
    is_edit_mode: bool = False,
    committed_items: Optional[List[Dict[str, Any]]] = None,
    sync_input_key: str = "",
) -> str:
    """
    Build the interactive inline-editable Master BOQ Store HTML table matching
    Module 1's Primary Calculated BOQ table (`_PLIB_TABLE_STYLE_CSS` / `_cw_boq_table_html`)
    pixel-for-pixel with:
      - Safe Read-Only Default Lock (`is_edit_mode=False`) preventing accidental edits/deletes
      - Staged Edit Mode (`is_edit_mode=True`) with live cell-by-cell pending-change tracking
      - Unified `نوع البند` 4-category dropdown (`أساسي إنشاءات`, `أساسي تشطيبات`, `إضافي إنشاءات`, `إضافي تشطيبات`)
      - Live filtering synchronized with `نطاق القالب` dropdown without dropping hidden rows on save
      - Standardized `وحدة القياس` dropdown (`["m²", "m³", "Lot", "L.M", "No."]`)
      - Solid red `X` delete action with centered confirmation modal (Edit Mode only)
      - Mandatory 6-field & duplicate-code validation before saving
      - Multi-line text wrapping, dynamic row add/delete, draft preservation, and atomic save
    """
    norm_filter = normalize_template_scope(active_scope_filter)

    def _prep_rows(raw_list: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        return [
            {
                "code": str(it.get("code") or ""),
                "item_type": normalize_item_type(
                    it.get("item_type"),
                    code=str(it.get("code") or ""),
                    category=str(it.get("category") or default_category_hint or ""),
                    description=str(it.get("description") or ""),
                    default_item_type=default_existing_item_type,
                )
                if str(it.get("item_type") or "").strip()
                else "",
                "category": str(it.get("category") or default_category_hint or "")
                if not is_edit_mode
                else str(it.get("category") or ""),
                "description": str(it.get("description") or ""),
                "unit": normalize_standard_unit(it.get("unit"), allow_empty=is_edit_mode),
                "unit_price": _safe_float(it.get("unit_price"), 0.0),
                "formula_key": str(it.get("formula_key") or "").strip(),
            }
            for it in raw_list
        ]

    init_rows = _prep_rows(items)
    if not init_rows:
        starter_type = norm_filter if norm_filter in VALID_ITEM_TYPES else ITEM_TYPE_ADD_STR
        init_rows = [
            {
                "code": get_next_item_code(starter_type, []),
                "item_type": starter_type,
                "category": "",
                "description": "",
                "unit": "",
                "unit_price": 0.0,
                "_isNewRow": True,
                "_codeAutoAssigned": True,
            }
        ]

    committed_rows_payload = (
        [
            {
                "code": str(it.get("code") or ""),
                "item_type": normalize_item_type(
                    it.get("item_type"),
                    code=str(it.get("code") or ""),
                    category=str(it.get("category") or default_category_hint or ""),
                    description=str(it.get("description") or ""),
                    default_item_type=default_existing_item_type,
                ),
                "category": str(it.get("category") or default_category_hint or ""),
                "description": str(it.get("description") or ""),
                "unit": normalize_standard_unit(it.get("unit"), allow_empty=False),
                "unit_price": _safe_float(it.get("unit_price"), 0.0),
            }
            for it in committed_items
        ]
        if committed_items is not None
        else list(init_rows)
    )

    cfg_payload = {
        "module_key": module_key,
        "selected_opt": selected_opt,
        "is_new": bool(is_new),
        "is_edit_mode": bool(is_edit_mode),
        "template_title": str(template_title or "قالب جديد"),
        "default_category": default_category_hint or "تشطيبات",
        "sync_aria_lbl": sync_aria_lbl,
        "sync_input_key": sync_input_key,
        "name_widget_key": name_widget_key,
        "editor_ver": int(editor_ver),
        "draft_key": f"{module_key}::{selected_opt}::v{int(editor_ver)}",
        "active_filter": norm_filter,
        "imported_batch": imported_batch if isinstance(imported_batch, dict) else None,
        "is_python_locked": bool(is_python_locked),
        "python_incomplete_codes": [str(c).strip() for c in (python_incomplete_codes or []) if str(c).strip()],
        "python_duplicate_codes": [str(c).strip() for c in (python_duplicate_codes or []) if str(c).strip()],
        "items": init_rows,
        "committed_items": committed_rows_payload,
    }
    cfg_json = (
        json.dumps(cfg_payload, ensure_ascii=False)
        .replace("</", "<\\/")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )
    banner_title_esc = _html.escape(str(banner_title or template_title or "قالب جديد (إضافة يدوية)"))
    wrap_radius_css = "10px" if show_inner_banner else "0 0 10px 10px"
    wrap_border_top_css = "2px solid #ea580c" if show_inner_banner else "none"
    wrap_mode_cls = "mboq-wrap mboq-editing" if is_edit_mode else "mboq-wrap mboq-readonly"
    reorder_col_html = '        <col style="width: 6%;" />\n' if is_edit_mode else ""
    reorder_th_html = (
        '          <th class="mboq-th-orange mboq-th-reorder" title="إعادة ترتيب البند داخل نفس التصنيف فقط (⬆️ / ⬇️)">ترتيب</th>\n'
        if is_edit_mode
        else ""
    )
    desc_col_width = "33%" if is_edit_mode else "39%"
    inner_banner_html = (
        f'  <div class="mboq-sec-banner original-boq-table-sticky-top" dir="rtl">\n'
        f'    <span class="mboq-sec-title-wrap">🗄️ {banner_title_esc} <span id="mboq-row-count" class="mboq-sec-count"></span></span>\n'
        f'  </div>\n'
        if show_inner_banner
        else ""
    )

    return f"""<!DOCTYPE html>
<html lang="ar" dir="rtl">
<head>
<!-- master_boq_editor_ver: {editor_ver} | edit_mode: {int(bool(is_edit_mode))} -->
<meta charset="utf-8" />
<style>
  * {{
    box-sizing: border-box;
    margin: 0;
    padding: 0;
  }}
  html, body {{
    width: 100%;
    height: 100%;
    background: transparent;
    font-family: 'Segoe UI', 'Cairo', Tahoma, Geneva, Verdana, sans-serif;
    color: #f8fafc;
    direction: rtl;
    overflow: hidden;
  }}
  /* ── قناع علوي معتم يغلق أي فراغ فوق الشريط البني أثناء التمرير لمنع ظهور الصفوف خلفه أو أعلاه ── */
  #mboq-top-ceiling-mask {{
    position: fixed;
    top: 0;
    left: 0;
    right: 0;
    height: 0;
    background-color: #0e1117;
    opacity: 1 !important;
    z-index: 45;
    pointer-events: none;
  }}
  /* ── حاوية الجدول الموحد المطابقة لجدول البنود الأساسية في Module 1 ── */
  /* هامش أيمن مضبوط (14px) بجوار عمود أزرار الحذف X لإحكام الممر حول شريط الأسهم بدون فراغ زائد */
  .mboq-wrap {{
    width: calc(100% - 14px);
    margin-right: 14px;
    height: 100%;
    border: 2px solid #ea580c;
    border-top: {wrap_border_top_css};
    border-radius: {wrap_radius_css};
    background: #0f172a;
    box-shadow: 0 8px 26px rgba(0, 0, 0, 0.45);
    overflow: hidden;
    direction: rtl;
    display: flex;
    flex-direction: column;
    --mboq-thead-sticky-top: 0px;
  }}
  .mboq-sec-banner {{
    position: relative;
    z-index: 50;
    flex-shrink: 0;
    width: 100%;
    box-sizing: border-box;
    padding: 10px 16px;
    margin-bottom: 0;
    background-color: #2c1e16 !important;
    opacity: 1 !important;
    border-radius: 10px 10px 0 0;
    border-bottom: 2px solid #ea580c;
    display: flex;
    flex-direction: row;
    align-items: center;
    justify-content: center;
    gap: 10px;
    direction: rtl;
    will-change: transform;
  }}
  .mboq-sec-title-wrap {{
    color: #fb923c;
    font-size: 15.5px;
    font-weight: 800;
    line-height: 1.4;
    text-align: center;
    display: inline-block;
    margin: 0;
    padding: 0;
    letter-spacing: 0.2px;
    text-shadow: 0 1px 3px rgba(0, 0, 0, 0.75);
  }}
  .mboq-sec-count {{
    display: inline-block;
    margin-right: 8px;
    padding: 2px 10px;
    border-radius: 999px;
    background: rgba(15, 23, 42, 0.65);
    border: 1px solid rgba(251, 191, 36, 0.55);
    color: #fef08a;
    font-size: 0.78rem;
    font-weight: 800;
    vertical-align: middle;
  }}
  .mboq-scroll {{
    width: 100%;
    flex: 1 1 auto;
    min-height: 140px;
    overflow-y: auto;
    overflow-x: hidden;
    background: #0f172a;
    direction: ltr;
  }}
  .mboq-scroll::-webkit-scrollbar {{
    width: 12px;
    height: 12px;
  }}
  .mboq-scroll::-webkit-scrollbar-track {{
    background: #0f172a;
  }}
  .mboq-scroll::-webkit-scrollbar-thumb {{
    background: #64748b;
    border-radius: 6px;
    border: 2px solid #0f172a;
  }}
  .mboq-scroll::-webkit-scrollbar-thumb:hover {{
    background: #f97316;
  }}
  table.mboq-table {{
    width: 100%;
    border-collapse: collapse;
    table-layout: fixed;
    direction: rtl;
    font-family: 'Segoe UI', 'Cairo', Tahoma, Geneva, Verdana, sans-serif;
    background: #0f172a;
  }}
  /* ── عناوين الأعمدة المدمجة (لون برتقالي دافئ موحّد لجميع الأعمدة) ── */
  table.mboq-table thead,
  table.mboq-table thead tr {{
    position: relative;
    z-index: 35;
    background-color: #0f172a !important;
    opacity: 1 !important;
  }}
  table.mboq-table thead th,
  table.mboq-table thead th.mboq-th-orange {{
    position: sticky;
    top: var(--mboq-thead-sticky-top, 0px);
    z-index: 35;
    opacity: 1 !important;
    background: linear-gradient(180deg, rgba(234, 88, 12, 0.42) 0%, rgba(194, 65, 12, 0.26) 100%), #0f172a;
    color: #fb923c;
    text-shadow: 0 0 8px rgba(251, 146, 60, 0.55), 0 1px 2px #000000;
    box-shadow: 0 -2px 0 0 #ea580c;
    padding: 10px 8px;
    text-align: center;
    vertical-align: middle;
    font-size: 0.94rem;
    font-weight: 900;
    line-height: 1.35;
    white-space: normal;
    word-wrap: break-word;
    overflow-wrap: break-word;
    border-bottom: 2px solid #ea580c;
    border-left: 1.5px solid rgba(251, 146, 60, 0.45);
    user-select: none;
  }}
  table.mboq-table thead th:last-child {{
    border-left: none;
  }}
  /* ── صفوف الجدول الفردية والزوجية وتأثير التحويم ── */
  tr.mboq-row {{
    position: relative;
    z-index: 1;
    transition: background-color 0.12s ease;
  }}
  tr.mboq-row:nth-of-type(odd) {{
    background-color: rgba(15, 23, 42, 0.94);
  }}
  tr.mboq-row:nth-of-type(even) {{
    background-color: rgba(30, 41, 59, 0.82);
  }}
  tr.mboq-row:hover {{
    background-color: rgba(51, 65, 85, 0.72) !important;
  }}
  td.mboq-td {{
    position: relative;
    padding: 6px 7px;
    vertical-align: middle;
    border-bottom: 1px solid rgba(148, 163, 184, 0.20);
    border-left: 1px solid rgba(148, 163, 184, 0.18);
    word-wrap: break-word;
    overflow-wrap: break-word;
  }}
  td.mboq-td:last-child {{
    border-left: none;
  }}
  td.mboq-td-code {{
    background: rgba(234, 88, 12, 0.04);
    text-align: center;
    padding: 6px 4px 6px 6px;
  }}
  td.mboq-td-desc {{
    background: rgba(2, 132, 199, 0.04);
    padding: 5px 7px;
  }}
  /* ── خلايا التحرير المباشر داخل الجدول مع التفاف الأسطر التلقائي ── */
  .cell-edit {{
    width: 100%;
    min-height: 28px;
    padding: 4px 6px;
    border: 1.5px solid transparent;
    border-radius: 6px;
    background: transparent;
    outline: none;
    white-space: pre-wrap;
    word-wrap: break-word;
    overflow-wrap: break-word;
    transition: border-color 0.15s ease, background-color 0.15s ease, box-shadow 0.15s ease;
    cursor: text;
    user-select: text;
  }}
  .cell-edit:hover {{
    border-color: rgba(251, 146, 60, 0.45);
    background: rgba(15, 23, 42, 0.55);
  }}
  .cell-edit:focus {{
    border-color: #f97316;
    background: rgba(15, 23, 42, 0.95);
    box-shadow: 0 0 0 2px rgba(249, 115, 22, 0.25);
  }}
  .cell-code-wrap {{
    display: flex;
    align-items: center;
    justify-content: center;
    gap: 3px;
    width: 100%;
  }}
  .row-del-btn {{
    flex-shrink: 0;
    width: 24px;
    height: 24px;
    border-radius: 6px;
    border: 1.5px solid #f87171;
    background-color: #dc3545;
    color: #ffffff;
    font-size: 13px;
    font-weight: bold;
    line-height: 1;
    cursor: pointer;
    opacity: 1;
    display: inline-flex;
    align-items: center;
    justify-content: center;
    box-shadow: 0 2px 6px rgba(220, 53, 69, 0.45);
    transition: all 0.15s ease;
  }}
  .row-del-btn:hover {{
    background-color: #ef4444;
    border-color: #fecaca;
    color: #ffffff;
    transform: scale(1.08);
    box-shadow: 0 0 10px rgba(239, 68, 68, 0.78);
  }}
  .cell-edit:empty::before {{
    content: attr(data-placeholder);
    color: #64748b;
    font-weight: 600;
    font-style: italic;
    pointer-events: none;
  }}
  @keyframes emptyFieldGlow {{
    0%, 100% {{
      box-shadow: 0 0 0 2px rgba(245, 158, 11, 0.45), 0 0 10px rgba(239, 68, 68, 0.55);
      border-color: #f59e0b;
    }}
    50% {{
      box-shadow: 0 0 0 3px rgba(239, 68, 68, 0.70), 0 0 18px rgba(245, 158, 11, 0.85);
      border-color: #ef4444;
    }}
  }}
  .cell-invalid {{
    border-color: #f59e0b !important;
    background: rgba(245, 158, 11, 0.16) !important;
    animation: emptyFieldGlow 1.35s ease-in-out infinite !important;
  }}
  .cell-code {{
    flex: 1;
    min-width: 0;
    direction: ltr;
    text-align: center;
    unicode-bidi: isolate;
    font-size: 0.88rem;
    font-weight: 900;
    color: #fb923c;
    line-height: 1.35;
  }}
  .cell-category {{
    font-size: 0.90rem;
    font-weight: 800;
    color: #f8fafc;
    line-height: 1.45;
    unicode-bidi: plaintext;
  }}
  .cell-desc {{
    font-size: 0.90rem;
    font-weight: 600;
    color: #f1f5f9;
    line-height: 1.55;
    unicode-bidi: plaintext;
  }}
  .cell-desc:hover {{
    border-color: rgba(56, 189, 248, 0.45);
    background: rgba(15, 23, 42, 0.65);
  }}
  .cell-desc:focus {{
    border-color: #38bdf8;
    background: rgba(15, 23, 42, 0.95);
    box-shadow: 0 0 0 2px rgba(56, 189, 248, 0.25);
  }}
  .cell-unit-select {{
    width: 100%;
    padding: 5px 6px;
    border-radius: 7px;
    border: 1.5px solid rgba(148, 163, 184, 0.38);
    background: rgba(15, 23, 42, 0.88);
    color: #e2e8f0;
    font-family: inherit;
    font-size: 0.86rem;
    font-weight: 800;
    direction: ltr;
    text-align: center;
    text-align-last: center;
    cursor: pointer;
    outline: none;
    transition: all 0.15s ease;
  }}
  .cell-unit-select:hover {{
    border-color: rgba(251, 146, 60, 0.65);
  }}
  .cell-unit-select:focus {{
    border-color: #f97316;
    box-shadow: 0 0 0 2px rgba(249, 115, 22, 0.28);
  }}
  .cell-unit-select.unit-empty {{
    color: #94a3b8;
    border-color: rgba(251, 191, 36, 0.55);
  }}
  .cell-unit-select option {{
    background: #0f172a;
    color: #f8fafc;
    font-weight: 800;
  }}
  @keyframes emptyBannerGlow {{
    0%, 100% {{
      box-shadow: inset 0 0 14px rgba(245, 158, 11, 0.35), 0 0 12px rgba(239, 68, 68, 0.45);
      border-top-color: #f59e0b;
    }}
    50% {{
      box-shadow: inset 0 0 22px rgba(239, 68, 68, 0.50), 0 0 22px rgba(245, 158, 11, 0.75);
      border-top-color: #ef4444;
    }}
  }}
  .cell-price {{
    direction: ltr;
    text-align: center;
    font-size: 0.92rem;
    font-weight: 900;
    color: #fbbf24;
    line-height: 1.4;
  }}
  /* ── شريط الإجراءات السفلي (إضافة صف + حفظ في المخزن المركزي) ── */
  .mboq-footer {{
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 10px;
    padding: 10px 14px;
    background: linear-gradient(135deg, rgba(30, 41, 59, 0.98) 0%, rgba(15, 23, 42, 0.98) 100%);
    border-top: 2px solid rgba(234, 88, 12, 0.65);
    flex-wrap: wrap;
  }}
  .mboq-footer-right {{
    display: flex;
    align-items: center;
    gap: 10px;
    flex-wrap: wrap;
  }}
  .mboq-add-btn {{
    padding: 10px 18px;
    border-radius: 8px;
    border: 2px solid #0369a1;
    background-color: #0284c7;
    color: #ffffff;
    font-family: inherit;
    font-size: 15px;
    font-weight: 700;
    cursor: pointer;
    box-shadow: 0 2px 8px rgba(2, 132, 199, 0.35);
    transition: background-color 0.2s ease, transform 0.1s ease;
    white-space: nowrap;
  }}
  .mboq-add-btn:hover {{
    background-color: #0369a1;
    border-color: #075985;
    color: #ffffff;
    transform: translateY(-1px);
  }}
  .mboq-toggle-edit-btn {{
    padding: 10px 18px;
    border-radius: 8px;
    border: 1.5px solid #7dd3fc;
    background: linear-gradient(135deg, #0284c7 0%, #0ea5e9 100%);
    color: #ffffff;
    font-family: inherit;
    font-size: 15px;
    font-weight: 800;
    cursor: pointer;
    box-shadow: 0 3px 10px rgba(14, 165, 233, 0.32);
    transition: all 0.18s ease;
    white-space: nowrap;
  }}
  .mboq-toggle-edit-btn:hover:not(:disabled) {{
    background: linear-gradient(135deg, #0369a1 0%, #0284c7 100%);
    border-color: #bae6fd;
    color: #ffffff;
    transform: translateY(-1px);
    box-shadow: 0 4px 14px rgba(14, 165, 233, 0.45);
  }}
  .mboq-wrap.mboq-editing .mboq-toggle-edit-btn {{
    background: rgba(15, 23, 42, 0.88);
    color: #fecaca;
    border: 1.5px solid #f87171;
    box-shadow: 0 2px 8px rgba(239, 68, 68, 0.22);
  }}
  .mboq-wrap.mboq-editing .mboq-toggle-edit-btn:hover:not(:disabled) {{
    background: rgba(153, 27, 27, 0.85);
    border-color: #fca5a5;
    color: #ffffff;
    transform: translateY(-1px);
  }}
  .mboq-toggle-edit-btn:disabled {{
    opacity: 0.72;
    cursor: wait;
  }}
  .mboq-dirty-pill {{
    display: none;
    padding: 4px 10px;
    border-radius: 999px;
    background: rgba(245, 158, 11, 0.20);
    border: 1px solid rgba(251, 191, 36, 0.55);
    color: #fde68a;
    font-size: 0.80rem;
    font-weight: 800;
    white-space: nowrap;
  }}
  .mboq-dirty-pill.visible {{
    display: inline-block;
  }}
  .mboq-save-btn {{
    flex: 1;
    min-width: 240px;
    max-width: 440px;
    padding: 10px 24px;
    border-radius: 8px;
    border: 2px solid #b02a37;
    background-color: #dc3545;
    color: #ffffff;
    font-family: inherit;
    font-size: 16px;
    font-weight: 700;
    cursor: pointer;
    box-shadow: 0 3px 10px rgba(220, 53, 69, 0.38);
    transition: background-color 0.2s ease, transform 0.1s ease;
    white-space: nowrap;
  }}
  .mboq-save-btn:hover {{
    background-color: #c82333;
    border-color: #a71d2a;
    color: #ffffff;
  }}
  /* ── قائمة تصنيف نوع البند (4 فئات هندسية) مطابقة لشارات Module 1 ── */
  tr.mboq-row.row-odd {{
    background-color: rgba(15, 23, 42, 0.94);
  }}
  tr.mboq-row.row-even {{
    background-color: rgba(30, 41, 59, 0.82);
  }}
  tr.mboq-empty-filter-row td {{
    padding: 18px 14px;
    text-align: center;
    color: #94a3b8;
    font-size: 0.92rem;
    font-weight: 700;
    background: rgba(15, 23, 42, 0.90);
    border-bottom: 1px solid rgba(148, 163, 184, 0.20);
  }}
  .cell-type-select {{
    width: 100%;
    padding: 4px 6px;
    border-radius: 999px;
    font-family: inherit;
    font-size: 0.80rem;
    font-weight: 900;
    text-align: center;
    text-align-last: center;
    cursor: pointer;
    outline: none;
    transition: all 0.15s ease;
  }}
  .cell-type-select.type-core-str {{
    background: rgba(245, 158, 11, 0.22);
    border: 1.5px solid #f59e0b;
    color: #fde68a;
  }}
  .cell-type-select.type-core-str:hover,
  .cell-type-select.type-core-str:focus {{
    background: rgba(245, 158, 11, 0.34);
    box-shadow: 0 0 8px rgba(245, 158, 11, 0.45);
  }}
  .cell-type-select.type-core-fin {{
    background: rgba(16, 185, 129, 0.22);
    border: 1.5px solid #10b981;
    color: #a7f3d0;
  }}
  .cell-type-select.type-core-fin:hover,
  .cell-type-select.type-core-fin:focus {{
    background: rgba(16, 185, 129, 0.34);
    box-shadow: 0 0 8px rgba(16, 185, 129, 0.45);
  }}
  .cell-type-select.type-add-str {{
    background: rgba(14, 165, 233, 0.22);
    border: 1.5px solid #38bdf8;
    color: #bae6fd;
  }}
  .cell-type-select.type-add-str:hover,
  .cell-type-select.type-add-str:focus {{
    background: rgba(14, 165, 233, 0.34);
    box-shadow: 0 0 8px rgba(56, 189, 248, 0.45);
  }}
  .cell-type-select.type-add-fin {{
    background: rgba(168, 85, 247, 0.22);
    border: 1.5px solid #a855f7;
    color: #e9d5ff;
  }}
  .cell-type-select.type-add-fin:hover,
  .cell-type-select.type-add-fin:focus {{
    background: rgba(168, 85, 247, 0.34);
    box-shadow: 0 0 8px rgba(168, 85, 247, 0.45);
  }}
  .cell-type-select.type-empty {{
    background: rgba(15, 23, 42, 0.90);
    border: 1.5px dashed #fbbf24;
    color: #fcd34d;
  }}
  .cell-type-select option {{
    background: #0f172a;
    color: #f8fafc;
    font-weight: 800;
  }}
  /* ── وضع العرض الآمن (Read-Only Default Lock): منع أي تعديل أو مسح عشوائي ── */
  .mboq-wrap.mboq-readonly .cell-edit {{
    cursor: default !important;
    border-color: transparent !important;
    background: transparent !important;
    box-shadow: none !important;
  }}
  .mboq-wrap.mboq-readonly .cell-edit:hover,
  .mboq-wrap.mboq-readonly .cell-edit:focus {{
    border-color: transparent !important;
    background: transparent !important;
    box-shadow: none !important;
    outline: none !important;
  }}
  .mboq-th-del,
  .mboq-th-reorder {{
    text-align: center !important;
    padding: 8px 4px !important;
  }}
  td.mboq-td-del,
  td.mboq-td-reorder {{
    text-align: center;
    vertical-align: middle;
    padding: 4px 2px;
  }}
  .mboq-reorder-btns {{
    display: inline-flex;
    align-items: center;
    justify-content: center;
    gap: 3px;
  }}
  .row-reorder-btn {{
    display: inline-flex;
    align-items: center;
    justify-content: center;
    width: 24px;
    height: 24px;
    padding: 0;
    border-radius: 6px;
    border: 1px solid rgba(56, 189, 248, 0.55);
    background: rgba(15, 23, 42, 0.88);
    color: #e0f2fe;
    font-size: 12px;
    line-height: 1;
    cursor: pointer;
    transition: all 0.14s ease;
  }}
  .row-reorder-btn:hover:not(:disabled) {{
    background: rgba(2, 132, 199, 0.88);
    border-color: #7dd3fc;
    transform: translateY(-1px);
  }}
  .row-reorder-btn:disabled {{
    opacity: 0.28;
    cursor: not-allowed;
    border-color: rgba(148, 163, 184, 0.25);
    background: rgba(15, 23, 42, 0.45);
    transform: none;
  }}
  .mboq-del-empty {{
    display: inline-block;
    width: 24px;
    height: 24px;
  }}
  .mboq-wrap.mboq-readonly .row-del-btn {{
    opacity: 0.92;
  }}
  .mboq-wrap.mboq-readonly .cell-type-select,
  .mboq-wrap.mboq-readonly .cell-unit-select,
  .mboq-wrap.mboq-readonly .cell-type-select:disabled,
  .mboq-wrap.mboq-readonly .cell-unit-select:disabled {{
    cursor: default !important;
    pointer-events: none !important;
    opacity: 0.96 !important;
    box-shadow: none !important;
  }}
  .mboq-wrap.mboq-readonly .mboq-add-btn {{
    opacity: 0.45 !important;
    cursor: not-allowed !important;
    pointer-events: none !important;
    filter: grayscale(0.35);
    box-shadow: none !important;
  }}
  .mboq-wrap.mboq-readonly .mboq-save-btn {{
    background-color: rgba(15, 23, 42, 0.88) !important;
    border: 1.5px solid rgba(56, 189, 248, 0.55) !important;
    color: #7dd3fc !important;
    cursor: not-allowed !important;
    pointer-events: none !important;
    box-shadow: none !important;
    font-size: 14px !important;
    opacity: 0.92 !important;
  }}
  .mboq-wrap.mboq-editing .mboq-save-btn {{
    background: linear-gradient(135deg, #16a34a 0%, #15803d 100%) !important;
    border-color: #4ade80 !important;
    box-shadow: 0 3px 10px rgba(22, 163, 74, 0.38) !important;
  }}
  .mboq-wrap.mboq-editing .mboq-save-btn:hover {{
    background: linear-gradient(135deg, #15803d 0%, #166534 100%) !important;
    border-color: #86efac !important;
  }}
</style>
</head>
<body>
<div id="mboq-top-ceiling-mask"></div>
<div class="{wrap_mode_cls}" dir="rtl">
{inner_banner_html}  <div id="mboq-scroll" class="mboq-scroll">
    <table class="mboq-table" dir="rtl">
      <colgroup>
        <col style="width: 5%;" />
{reorder_col_html}        <col style="width: 8%;" />
        <col style="width: 13%;" />
        <col style="width: 14%;" />
        <col style="width: {desc_col_width};" />
        <col style="width: 10%;" />
        <col style="width: 11%;" />
      </colgroup>
      <thead>
        <tr>
          <th class="mboq-th-orange mboq-th-del" title="حذف البنود الإضافية (SM-# / FM-#) فقط">حذف</th>
{reorder_th_html}          <th class="mboq-th-orange">كود البند</th>
          <th class="mboq-th-orange">نوع البند</th>
          <th class="mboq-th-orange">اسم البند</th>
          <th class="mboq-th-orange">توصيف البند الهندسي</th>
          <th class="mboq-th-orange">وحدة القياس</th>
          <th class="mboq-th-orange">سعر الوحدة (ج.م)</th>
        </tr>
      </thead>
      <tbody id="mboq-tbody"></tbody>
    </table>
  </div>
  <div class="mboq-footer">
    <div class="mboq-footer-right">
      <button type="button" id="mboq-add-btn" class="mboq-add-btn">➕ إضافة بند جديد</button>
      <button type="button" id="mboq-toggle-edit-btn" class="mboq-toggle-edit-btn">🔓 تفعيل وضع التعديل</button>
      <span id="mboq-dirty-pill" class="mboq-dirty-pill">✍️ توجد تعديلات غير معتمدة</span>
    </div>
    <button type="button" id="mboq-save-btn" class="mboq-save-btn">✅ اعتماد وحفظ التعديلات</button>
  </div>
</div>
<script>
(function() {{
  const cfg = {cfg_json};
  const IS_EDIT_MODE = Boolean(cfg.is_edit_mode);
  const COMMITTED_ITEMS = Array.isArray(cfg.committed_items) ? cfg.committed_items : (Array.isArray(cfg.items) ? cfg.items : []);
  const ITEM_TYPE_OPTIONS = ['أساسي إنشاءات', 'أساسي تشطيبات', 'إضافي إنشاءات', 'إضافي تشطيبات'];
  const ITEM_TYPE_PREFIX_MAP = {{
    'أساسي إنشاءات': 'SA-',
    'إضافي إنشاءات': 'SM-',
    'أساسي تشطيبات': 'FA-',
    'إضافي تشطيبات': 'FM-'
  }};
  const DEFAULT_NEW_ITEM_TYPE = 'إضافي إنشاءات';
  const STANDARD_UNITS = ['m²', 'm³', 'Lot', 'L.M', 'No.', 'KG'];
  const ACTIVE_FILTER = cfg.active_filter || 'all';
  const tbody = document.getElementById('mboq-tbody');
  const scrollEl = document.getElementById('mboq-scroll');
  const countBadge = document.getElementById('mboq-row-count');
  const dirtyPill = document.getElementById('mboq-dirty-pill');
  const addBtn = document.getElementById('mboq-add-btn');
  const toggleEditBtn = document.getElementById('mboq-toggle-edit-btn');
  const saveBtn = document.getElementById('mboq-save-btn');
  let isDirty = false;

  if (!IS_EDIT_MODE) {{
    if (addBtn) {{
      addBtn.disabled = true;
      addBtn.setAttribute('aria-disabled', 'true');
      addBtn.title = 'الجدول في وضع العرض الآمن — فعّل وضع التعديل أولاً لإضافة بند جديد';
    }}
    if (toggleEditBtn) {{
      toggleEditBtn.disabled = false;
      toggleEditBtn.textContent = '🔓 تفعيل وضع التعديل';
      toggleEditBtn.title = 'فتح الجدول لتعديل البنود أو إضافة بند جديد';
    }}
    if (saveBtn) {{
      saveBtn.disabled = true;
      saveBtn.setAttribute('aria-disabled', 'true');
      saveBtn.textContent = '🔒 وضع العرض الآمن مفعل — التعديل والحذف مقفلان';
    }}
    if (tbody) {{
      ['beforeinput', 'paste', 'drop'].forEach(function(evName) {{
        tbody.addEventListener(evName, function(ev) {{
          ev.preventDefault();
          ev.stopPropagation();
        }}, true);
      }});
    }}
  }} else {{
    if (toggleEditBtn) {{
      toggleEditBtn.disabled = false;
      toggleEditBtn.textContent = '↩️ تراجع وقفل الجدول';
      toggleEditBtn.title = 'إلغاء التعديلات غير المعتمدة والعودة لوضع العرض الآمن';
    }}
    if (saveBtn) {{
      saveBtn.textContent = '✅ اعتماد وحفظ التعديلات';
    }}
  }}

  function getDraftStore() {{
    try {{
      const pWin = window.parent || window;
      if (!pWin.__ecpMasterBoqDrafts) pWin.__ecpMasterBoqDrafts = {{}};
      return pWin.__ecpMasterBoqDrafts;
    }} catch (e) {{
      return null;
    }}
  }}

  function clearAllModuleDrafts() {{
    const store = getDraftStore();
    if (!store) return;
    const prefix = String(cfg.module_key || '') + '::' + String(cfg.selected_opt || '') + '::';
    Object.keys(store).forEach(function(k) {{
      if (k === cfg.draft_key || k.indexOf(prefix) === 0) {{
        delete store[k];
      }}
    }});
  }}

  function setParentInlineValidationAlert(msg) {{
    try {{
      const pDoc = (window.parent && window.parent.document) ? window.parent.document : null;
      if (!pDoc) return;
      const box = pDoc.getElementById('mboq-inline-validation-alert-' + cfg.module_key);
      if (!box) return;
      const clean = String(msg || '').trim();
      if (clean) {{
        box.textContent = clean;
        box.style.display = 'block';
      }} else {{
        box.textContent = '';
        box.style.display = 'none';
      }}
    }} catch (e) {{}}
  }}

  function detectDirAlign(text) {{
    const s = String(text || '');
    for (let i = 0; i < s.length; i++) {{
      const ch = s.charCodeAt(i);
      if (
        (ch >= 0x0600 && ch <= 0x06FF) ||
        (ch >= 0x0750 && ch <= 0x077F) ||
        (ch >= 0x08A0 && ch <= 0x08FF) ||
        (ch >= 0xFB50 && ch <= 0xFDFF) ||
        (ch >= 0xFE70 && ch <= 0xFEFF)
      ) {{
        return {{ dir: 'rtl', direction: 'rtl', align: 'right' }};
      }}
      if ((ch >= 65 && ch <= 90) || (ch >= 97 && ch <= 122)) {{
        return {{ dir: 'ltr', direction: 'ltr', align: 'left' }};
      }}
    }}
    return {{ dir: 'auto', direction: '', align: 'start' }};
  }}

  function applyCellBidi(el, opts) {{
    if (!el) return;
    if (opts && opts.autoDir) {{
      const da = detectDirAlign(readCellText(el));
      el.setAttribute('dir', da.dir);
      el.style.direction = da.direction;
      el.style.textAlign = da.align;
      el.style.unicodeBidi = 'plaintext';
    }} else if (opts && opts.dir === 'ltr') {{
      el.setAttribute('dir', 'ltr');
      el.style.direction = 'ltr';
      el.style.textAlign = (opts && opts.align) ? opts.align : 'center';
      el.style.unicodeBidi = 'isolate';
    }} else {{
      if (opts && opts.dir) {{
        el.setAttribute('dir', opts.dir);
        el.style.direction = opts.dir === 'auto' ? '' : opts.dir;
      }}
      if (opts && opts.align) el.style.textAlign = opts.align;
      el.style.unicodeBidi = 'plaintext';
    }}
  }}

  function parsePrice(val) {{
    const cleaned = String(val || '').replace(/,/g, '').replace(/[^0-9.\\-]/g, '').trim();
    if (!cleaned) return 0.0;
    const num = parseFloat(cleaned);
    if (!isFinite(num) || num < 0) return 0.0;
    return Math.round(num * 100) / 100;
  }}

  function formatPrice(val) {{
    const num = parsePrice(val);
    return num.toLocaleString('en-US', {{ minimumFractionDigits: 2, maximumFractionDigits: 2 }});
  }}

  function readCellText(el) {{
    return (el.innerText || el.textContent || '').replace(/\\r/g, '').trim();
  }}

  function handlePlainPaste(ev) {{
    ev.preventDefault();
    const txt = (ev.clipboardData || window.clipboardData).getData('text/plain') || '';
    if (document.queryCommandSupported && document.queryCommandSupported('insertText')) {{
      document.execCommand('insertText', false, txt);
    }} else {{
      const sel = window.getSelection();
      if (sel && sel.rangeCount) {{
        sel.deleteFromDocument();
        sel.getRangeAt(0).insertNode(document.createTextNode(txt));
        sel.collapseToEnd();
      }}
    }}
  }}

  function normalizeUnitJs(rawUnit) {{
    const s = String(rawUnit || '').trim();
    if (!s) return '';
    if (STANDARD_UNITS.indexOf(s) !== -1) return s;
    const low = s.toLowerCase();
    if (low === 'kg' || low.indexOf('kg') !== -1 || low.indexOf('كجم') !== -1 || low.indexOf('كيلو') !== -1 || low.indexOf('كغ') !== -1) return 'KG';
    if (low.indexOf('m³') !== -1 || low.indexOf('m3') !== -1 || low.indexOf('م³') !== -1 || low.indexOf('م3') !== -1 || low.indexOf('مكعب') !== -1) return 'm³';
    if (low.indexOf('m²') !== -1 || low.indexOf('m2') !== -1 || low.indexOf('م²') !== -1 || low.indexOf('م2') !== -1 || low.indexOf('مسطح') !== -1 || low.indexOf('مربع') !== -1) return 'm²';
    if (low.indexOf('l.m') !== -1 || low.indexOf('lm') !== -1 || low.indexOf('م.ط') !== -1 || low.indexOf('طولي') !== -1 || low.indexOf('(m)') !== -1 || low === 'm' || low === 'م') return 'L.M';
    if (low.indexOf('lot') !== -1 || low.indexOf('مقطوع') !== -1 || low.indexOf('l.s') !== -1 || low === 'ls') return 'Lot';
    if (low.indexOf('no') !== -1 || low.indexOf('num') !== -1 || low.indexOf('عدد') !== -1 || low.indexOf('رقم') !== -1 || low.indexOf('طوب') !== -1 || low.indexOf('brick') !== -1) return 'No.';
    return '';
  }}

  function collectAllRows(includeMeta) {{
    const rows = [];
    const trs = tbody.querySelectorAll('tr.mboq-row');
    trs.forEach(function(tr) {{
      const codeEl = tr.querySelector('.cell-code');
      const typeEl = tr.querySelector('.cell-type-select');
      const catEl = tr.querySelector('.cell-category');
      const descEl = tr.querySelector('.cell-desc');
      const unitEl = tr.querySelector('.cell-unit-select');
      const priceEl = tr.querySelector('.cell-price');
      const rawType = typeEl ? String(typeEl.value || '').trim() : '';
      const rawUnit = unitEl ? String(unitEl.value || '').trim() : '';
      const rowObj = {{
        code: normalizeCodeKeyJs(readCellText(codeEl)),
        item_type: ITEM_TYPE_OPTIONS.indexOf(rawType) !== -1 ? rawType : '',
        category: readCellText(catEl),
        description: readCellText(descEl),
        unit: normalizeUnitJs(rawUnit),
        unit_price: parsePrice(readCellText(priceEl)),
        formula_key: String(tr.dataset.formulaKey || '').trim()
      }};
      if (includeMeta) {{
        rowObj._isNewRow = tr.dataset.isNewRow === '1';
        rowObj._codeAutoAssigned = tr.dataset.codeAutoAssigned === '1';
      }}
      rows.push(rowObj);
    }});
    return rows;
  }}

  function collectRowsExcluding(excludeTr) {{
    const rows = [];
    const trs = tbody.querySelectorAll('tr.mboq-row');
    trs.forEach(function(tr) {{
      if (tr === excludeTr) return;
      const codeEl = tr.querySelector('.cell-code');
      const typeEl = tr.querySelector('.cell-type-select');
      rows.push({{
        code: normalizeCodeKeyJs(readCellText(codeEl)),
        item_type: typeEl ? String(typeEl.value || '').trim() : ''
      }});
    }});
    return rows;
  }}

  function normalizeCodeKeyJs(raw) {{
    return String(raw || '').replace(/\\s+/g, ' ').trim().toUpperCase();
  }}

  function getNextItemCodeJs(itemType, existingRows) {{
    const t = String(itemType || '').trim();
    const prefix = ITEM_TYPE_PREFIX_MAP[t] || ITEM_TYPE_PREFIX_MAP[DEFAULT_NEW_ITEM_TYPE] || 'SM-';
    const rx = new RegExp('^' + prefix + '([0-9]+)$', 'i');
    let maxN = 0;
    const usedSet = new Set();
    (existingRows || []).forEach(function(r) {{
      const c = normalizeCodeKeyJs(r && r.code);
      if (!c) return;
      usedSet.add(c);
      const m = rx.exec(c);
      if (m) {{
        const n = parseInt(m[1], 10);
        if (isFinite(n) && n > maxN) maxN = n;
      }}
    }});
    let nextN = maxN + 1;
    let cand = prefix + String(nextN);
    while (usedSet.has(normalizeCodeKeyJs(cand))) {{
      nextN += 1;
      cand = prefix + String(nextN);
    }}
    return cand;
  }}

  function findDuplicateCodesJs() {{
    const trs = tbody.querySelectorAll('tr.mboq-row');
    const counts = {{}};
    const dupList = [];
    const dupSet = new Set();
    trs.forEach(function(tr) {{
      const codeTxt = readCellText(tr.querySelector('.cell-code'));
      const normKey = normalizeCodeKeyJs(codeTxt);
      if (!normKey || normKey === 'NAN') return;
      counts[normKey] = (counts[normKey] || 0) + 1;
      if (counts[normKey] > 1 && !dupSet.has(normKey)) {{
        dupSet.add(normKey);
        dupList.push(normKey);
      }}
    }});
    return {{ list: dupList, set: dupSet }};
  }}

  function buildDuplicateCodeWarningMessageJs(dupCodes) {{
    const cleaned = (dupCodes || []).map(function(c) {{ return String(c || '').trim(); }}).filter(Boolean);
    return '⚠️ خطأ: كود البند (' + cleaned.join('، ') + ') موجود مسبقاً في المخزن المركزي ولا يمكن تكراره — يرجى إدخال كود فريد غير مكرر';
  }}

  function formatIncompleteCodesArJs(codes) {{
    const cleaned = (codes || []).map(function(c) {{ return String(c || '').trim(); }}).filter(Boolean);
    if (!cleaned.length) return '';
    const parts = cleaned.map(function(c) {{
      return c.indexOf('صف رقم') === 0 ? c : ('بند ' + c);
    }});
    return parts.length === 1 ? parts[0] : parts.join('، و');
  }}

  function buildLockWarningMessageJs(codes, dupCodes) {{
    const cleanedDups = (dupCodes || []).map(function(c) {{ return String(c || '').trim(); }}).filter(Boolean);
    if (cleanedDups.length > 0) {{
      return buildDuplicateCodeWarningMessageJs(cleanedDups);
    }}
    const cleaned = (codes || []).map(function(c) {{ return String(c || '').trim(); }}).filter(Boolean);
    if (cleaned.length > 0) {{
      return '⚠️ تم غلق جميع الأقسام لاستكمال إدخال الخانات في: ' + formatIncompleteCodesArJs(cleaned) + ' — لن يتم التعامل مع أي قسم بدون عمل حفظ في المخزن المركزي';
    }}
    return '⚠️ لن يتم التعامل مع أي قسم بدون عمل حفظ في المخزن المركزي في قسم إدارة القوالب والأسعار المركزية';
  }}

  function getIncompleteItemCodesJs() {{
    const trs = tbody.querySelectorAll('tr.mboq-row');
    const codes = [];
    trs.forEach(function(tr, idx) {{
      const codeTxt = readCellText(tr.querySelector('.cell-code'));
      const typeVal = String((tr.querySelector('.cell-type-select') || {{}}).value || '').trim();
      const catVal = readCellText(tr.querySelector('.cell-category'));
      const descVal = readCellText(tr.querySelector('.cell-desc'));
      const unitVal = normalizeUnitJs((tr.querySelector('.cell-unit-select') || {{}}).value || '');
      const priceVal = parsePrice(readCellText(tr.querySelector('.cell-price')));
      if (!codeTxt || ITEM_TYPE_OPTIONS.indexOf(typeVal) === -1 || !catVal || !descVal || !unitVal || !(priceVal > 0)) {{
        codes.push(codeTxt ? codeTxt : ('صف رقم ' + (idx + 1)));
      }}
    }});
    return codes;
  }}

  function syncParentGlobalLockState(incompleteCodes, dupCodes) {{
    try {{
      const pWin = window.parent || window;
      const pDoc = pWin.document || document;
      if (!pWin.__ecpMasterBoqGlobalLock) {{
        pWin.__ecpMasterBoqGlobalLock = {{
          pythonLocked: false,
          pythonCodes: [],
          pythonDuplicateCodes: [],
          liveCodes: [],
          liveDuplicateCodes: [],
          lastAlertTs: 0,
          baseMsg: '⚠️ لن يتم التعامل مع أي قسم بدون عمل حفظ في المخزن المركزي في قسم إدارة القوالب والأسعار المركزية'
        }};
      }}
      const state = pWin.__ecpMasterBoqGlobalLock;
      state.pythonLocked = Boolean(cfg.is_python_locked);
      state.pythonCodes = Array.isArray(cfg.python_incomplete_codes) ? cfg.python_incomplete_codes.slice() : [];
      state.pythonDuplicateCodes = Array.isArray(cfg.python_duplicate_codes) ? cfg.python_duplicate_codes.slice() : [];
      state.liveCodes = Array.isArray(incompleteCodes) ? incompleteCodes.slice() : [];
      state.liveDuplicateCodes = Array.isArray(dupCodes) ? dupCodes.slice() : [];
      state.isLocked = function() {{
        return Boolean(
          state.pythonLocked
          || (state.liveDuplicateCodes && state.liveDuplicateCodes.length > 0)
          || (state.liveCodes && state.liveCodes.length > 0)
        );
      }};
      state.triggerAlert = function(customMsg) {{
        const nowMs = Date.now();
        if (nowMs - (state.lastAlertTs || 0) < 260) return;
        state.lastAlertTs = nowMs;
        const activeDups = (state.liveDuplicateCodes && state.liveDuplicateCodes.length > 0)
          ? state.liveDuplicateCodes
          : (state.pythonDuplicateCodes || []);
        const activeCodes = (state.liveCodes && state.liveCodes.length > 0) ? state.liveCodes : (state.pythonCodes || []);
        playIncompleteWarnBeep();
        showCenteredWarnBanner2s(customMsg || buildLockWarningMessageJs(activeCodes, activeDups));
      }};

      if (!pWin.__ecpMasterBoqLockListenerInstalled) {{
        pWin.__ecpMasterBoqLockListenerInstalled = true;
        function findMasterExp() {{
          const mk = pDoc.querySelector('.ecp-master-boq-unlocked-zone');
          return mk ? mk.closest('[data-testid="stExpander"]') : null;
        }}
        function isAllowed(target) {{
          if (!target || !target.closest) return true;
          if (target.closest('#mboq-row-delete-confirm-modal')) return true;
          if (target.closest('[data-testid="stDialog"], [role="dialog"]')) return true;
          if (target.closest('[data-baseweb="popover"], [data-baseweb="menu"]')) return true;
          if (target.closest('[data-testid="stExpandSidebarButton"], [data-testid="stSidebarCollapsedControl"], [data-testid="stSidebarCollapseButton"]')) return true;
          const mExp = findMasterExp();
          if (mExp && mExp.contains(target)) {{
            const directSummary = mExp.querySelector('details > summary');
            if (directSummary && (target === directSummary || directSummary.contains(target))) {{
              return false;
            }}
            return true;
          }}
          return false;
        }}
        function isInteractive(target) {{
          if (!target || !target.closest) return false;
          return Boolean(target.closest(
            'summary, button, a, input, select, textarea, label, [role="button"], [role="tab"], [role="radio"], [role="checkbox"], [data-baseweb="select"], [data-testid="stExpander"], [data-testid="stSidebar"] [role="radiogroup"]'
          ));
        }}
        pDoc.addEventListener('click', function(ev) {{
          const stObj = pWin.__ecpMasterBoqGlobalLock;
          if (!stObj || !stObj.isLocked()) return;
          if (isAllowed(ev.target)) return;
          if (!isInteractive(ev.target)) return;
          ev.preventDefault();
          ev.stopPropagation();
          ev.stopImmediatePropagation();
          stObj.triggerAlert();
        }}, true);
        pDoc.addEventListener('mousedown', function(ev) {{
          const stObj = pWin.__ecpMasterBoqGlobalLock;
          if (!stObj || !stObj.isLocked()) return;
          if (isAllowed(ev.target)) return;
          if (ev.target && ev.target.closest && ev.target.closest('[data-baseweb="select"], input, textarea, select')) {{
            ev.preventDefault();
            ev.stopPropagation();
            ev.stopImmediatePropagation();
            stObj.triggerAlert();
          }}
        }}, true);
        pDoc.addEventListener('keydown', function(ev) {{
          if (ev.key !== 'Enter' && ev.key !== ' ') return;
          const stObj = pWin.__ecpMasterBoqGlobalLock;
          if (!stObj || !stObj.isLocked()) return;
          if (isAllowed(ev.target)) return;
          if (!isInteractive(ev.target)) return;
          ev.preventDefault();
          ev.stopPropagation();
          ev.stopImmediatePropagation();
          stObj.triggerAlert();
        }}, true);
      }}
    }} catch (e) {{}}
  }}

  function validateAllRowsBeforeSave(focusFirst) {{
    if (typeof focusFirst === 'undefined') focusFirst = true;
    const trs = tbody.querySelectorAll('tr.mboq-row');
    const incompleteCodes = [];
    const dupInfo = findDuplicateCodesJs();
    const dupCodes = dupInfo.list;
    const dupSet = dupInfo.set;
    let firstDupEl = null;
    let firstInvalidEl = null;

    trs.forEach(function(tr, idx) {{
      const codeEl = tr.querySelector('.cell-code');
      const typeEl = tr.querySelector('.cell-type-select');
      const catEl = tr.querySelector('.cell-category');
      const descEl = tr.querySelector('.cell-desc');
      const unitEl = tr.querySelector('.cell-unit-select');
      const priceEl = tr.querySelector('.cell-price');

      [codeEl, typeEl, catEl, descEl, unitEl, priceEl].forEach(function(el) {{
        if (el) el.classList.remove('cell-invalid');
      }});

      let rowInvalid = false;
      const codeTxt = readCellText(codeEl);
      const normCodeKey = normalizeCodeKeyJs(codeTxt);
      if (!codeTxt) {{
        rowInvalid = true;
        if (codeEl) {{
          codeEl.classList.add('cell-invalid');
          if (!firstInvalidEl) firstInvalidEl = codeEl;
        }}
      }} else if (dupSet.has(normCodeKey)) {{
        if (codeEl) {{
          codeEl.classList.add('cell-invalid');
          firstDupEl = codeEl;
        }}
      }}
      const typeVal = typeEl ? String(typeEl.value || '').trim() : '';
      if (ITEM_TYPE_OPTIONS.indexOf(typeVal) === -1) {{
        rowInvalid = true;
        if (typeEl) {{
          typeEl.classList.add('cell-invalid');
          if (!firstInvalidEl) firstInvalidEl = typeEl;
        }}
      }}
      const catVal = readCellText(catEl);
      if (!catVal) {{
        rowInvalid = true;
        catEl.classList.add('cell-invalid');
        if (!firstInvalidEl) firstInvalidEl = catEl;
      }}
      const descVal = readCellText(descEl);
      if (!descVal) {{
        rowInvalid = true;
        descEl.classList.add('cell-invalid');
        if (!firstInvalidEl) firstInvalidEl = descEl;
      }}
      const unitVal = normalizeUnitJs(unitEl ? unitEl.value : '');
      if (!unitVal || STANDARD_UNITS.indexOf(unitVal) === -1) {{
        rowInvalid = true;
        if (unitEl) {{
          unitEl.classList.add('cell-invalid');
          if (!firstInvalidEl) firstInvalidEl = unitEl;
        }}
      }}
      const priceVal = parsePrice(readCellText(priceEl));
      if (!(priceVal > 0)) {{
        rowInvalid = true;
        priceEl.classList.add('cell-invalid');
        if (!firstInvalidEl) firstInvalidEl = priceEl;
      }}

      if (rowInvalid) {{
        incompleteCodes.push(codeTxt ? codeTxt : ('صف رقم ' + (idx + 1)));
      }}
    }});

    if (!IS_EDIT_MODE) {{
      syncParentGlobalLockState([], []);
      setParentInlineValidationAlert('');
      return true;
    }}

    syncParentGlobalLockState(incompleteCodes, dupCodes);

    if (dupCodes.length > 0 || incompleteCodes.length > 0) {{
      const targetFocus = firstDupEl || firstInvalidEl;
      if (focusFirst && targetFocus) {{
        try {{
          const parentTr = targetFocus.closest('tr.mboq-row');
          if (parentTr && parentTr.style.display === 'none') {{
            parentTr.style.display = '';
          }}
          targetFocus.scrollIntoView({{ behavior: 'smooth', block: 'center' }});
          targetFocus.focus();
        }} catch (e) {{}}
      }}
      return false;
    }}
    setParentInlineValidationAlert('');
    return true;
  }}

  function runLiveValidationCheck() {{
    validateAllRowsBeforeSave(false);
  }}

  function playDeleteWarningBeep() {{
    try {{
      const pWin = window.parent || window;
      const nowMs = Date.now();
      if (pWin.__mboqLastDelBeepMs && (nowMs - pWin.__mboqLastDelBeepMs) < 450) return;
      pWin.__mboqLastDelBeepMs = nowMs;
      const AudioCtx = pWin.AudioContext || pWin.webkitAudioContext || window.AudioContext || window.webkitAudioContext;
      if (!AudioCtx) return;
      const ctx = new AudioCtx();
      if (ctx.state === 'suspended') ctx.resume();
      const now = ctx.currentTime;

      [880, 660].forEach(function(freq, idx) {{
        const t0 = now + idx * 0.14;
        const osc = ctx.createOscillator();
        const gain = ctx.createGain();
        osc.type = 'triangle';
        osc.frequency.setValueAtTime(freq, t0);
        gain.gain.setValueAtTime(0.001, t0);
        gain.gain.linearRampToValueAtTime(0.30, t0 + 0.015);
        gain.gain.exponentialRampToValueAtTime(0.001, t0 + 0.12);
        osc.connect(gain);
        gain.connect(ctx.destination);
        osc.start(t0);
        osc.stop(t0 + 0.13);
      }});
    }} catch (e) {{}}
  }}

  function isDeletableAdditionalCodeJs(codeStr) {{
    const cu = normalizeCodeKeyJs(codeStr);
    return cu.indexOf('SM-') === 0 || cu.indexOf('FM-') === 0;
  }}

  function showDeleteRowModal(tr, codeText, typeVal, descText) {{
    // Fire crisp audible warning beep once at the exact moment the confirmation modal appears
    playDeleteWarningBeep();

    let targetDoc = document;
    try {{
      if (window.parent && window.parent.document && window.parent.document.body) {{
        targetDoc = window.parent.document;
      }}
    }} catch (e) {{
      targetDoc = document;
    }}

    const MODAL_ID = 'mboq-row-delete-confirm-modal';
    const existing = targetDoc.getElementById(MODAL_ID);
    if (existing) existing.remove();

    const backdrop = targetDoc.createElement('div');
    backdrop.id = MODAL_ID;
    backdrop.setAttribute('dir', 'rtl');
    backdrop.style.cssText = 'position:fixed;inset:0;background:rgba(2,6,23,0.74);backdrop-filter:blur(4px);z-index:9999999;display:flex;align-items:center;justify-content:center;padding:16px;font-family:Segoe UI,Cairo,Tahoma,sans-serif;';

    const card = targetDoc.createElement('div');
    card.style.cssText = 'width:100%;max-width:500px;background:linear-gradient(145deg,#0f172a 0%,#1e293b 100%);border:2.5px solid #dc3545;border-radius:14px;padding:22px 24px;box-shadow:0 22px 54px rgba(0,0,0,0.72),0 0 26px rgba(220,53,69,0.35);color:#f8fafc;text-align:right;direction:rtl;';

    const hdr = targetDoc.createElement('div');
    hdr.style.cssText = 'display:flex;align-items:center;gap:10px;font-size:1.18rem;font-weight:900;color:#fca5a5;margin-bottom:12px;border-bottom:1.5px solid rgba(239,68,68,0.40);padding-bottom:10px;';
    hdr.textContent = '⚠️ تأكيد حذف البند';

    const previewBox = targetDoc.createElement('div');
    previewBox.style.cssText = 'background:rgba(15,23,42,0.85);border:1.5px solid rgba(234,88,12,0.48);border-radius:10px;padding:12px 14px;margin-bottom:14px;';

    const metaRow = targetDoc.createElement('div');
    metaRow.style.cssText = 'display:flex;align-items:center;gap:8px;margin-bottom:8px;flex-wrap:wrap;';

    const codeChip = targetDoc.createElement('span');
    codeChip.style.cssText = 'padding:2px 10px;border-radius:6px;background:rgba(234,88,12,0.22);border:1px solid #f97316;color:#fb923c;font-size:0.86rem;font-weight:900;';
    codeChip.textContent = 'كود البند: ' + (codeText || '—');

    const typeChip = targetDoc.createElement('span');
    const chipStyles = {{
      'أساسي إنشاءات': 'padding:2px 10px;border-radius:999px;background:rgba(245,158,11,0.22);border:1px solid #f59e0b;color:#fde68a;font-size:0.82rem;font-weight:900;',
      'أساسي تشطيبات': 'padding:2px 10px;border-radius:999px;background:rgba(16,185,129,0.22);border:1px solid #10b981;color:#a7f3d0;font-size:0.82rem;font-weight:900;',
      'إضافي إنشاءات': 'padding:2px 10px;border-radius:999px;background:rgba(14,165,233,0.22);border:1px solid #38bdf8;color:#bae6fd;font-size:0.82rem;font-weight:900;',
      'إضافي تشطيبات': 'padding:2px 10px;border-radius:999px;background:rgba(168,85,247,0.22);border:1px solid #a855f7;color:#e9d5ff;font-size:0.82rem;font-weight:900;'
    }};
    typeChip.style.cssText = chipStyles[typeVal] || chipStyles[DEFAULT_NEW_ITEM_TYPE];
    typeChip.textContent = typeVal || DEFAULT_NEW_ITEM_TYPE;

    metaRow.appendChild(codeChip);
    metaRow.appendChild(typeChip);

    const descPreview = targetDoc.createElement('div');
    const clippedDesc = (descText && descText.length > 220) ? (descText.slice(0, 220) + '...') : (descText || '— (بدون توصيف)');
    const previewDir = detectDirAlign(clippedDesc);
    descPreview.setAttribute('dir', previewDir.dir);
    descPreview.style.cssText = 'font-size:0.90rem;font-weight:600;color:#e2e8f0;line-height:1.55;word-wrap:break-word;text-align:' + previewDir.align + ';';
    descPreview.textContent = clippedDesc;

    previewBox.appendChild(metaRow);
    previewBox.appendChild(descPreview);

    const promptMsg = targetDoc.createElement('div');
    promptMsg.style.cssText = 'font-size:1.02rem;font-weight:800;color:#fef08a;line-height:1.6;margin-bottom:18px;text-align:center;';
    promptMsg.textContent = 'هل أنت متأكد من حذف هذا البند نهائياً من القالب؟';

    const btnsRow = targetDoc.createElement('div');
    btnsRow.style.cssText = 'display:flex;gap:12px;justify-content:center;';

    const btnConfirm = targetDoc.createElement('button');
    btnConfirm.type = 'button';
    btnConfirm.textContent = '🗑️ تأكيد الحذف';
    btnConfirm.style.cssText = 'flex:1;padding:10px 18px;border-radius:9px;border:2px solid #fca5a5;background:linear-gradient(135deg,#dc3545 0%,#b91c1c 100%);color:#ffffff;font-family:inherit;font-size:0.98rem;font-weight:900;cursor:pointer;box-shadow:0 4px 16px rgba(220,53,69,0.50);transition:all 0.15s ease;';

    const btnCancel = targetDoc.createElement('button');
    btnCancel.type = 'button';
    btnCancel.textContent = 'إلغاء';
    btnCancel.style.cssText = 'flex:1;padding:10px 18px;border-radius:9px;border:1.5px solid #475569;background:#1e293b;color:#e2e8f0;font-family:inherit;font-size:0.98rem;font-weight:800;cursor:pointer;transition:all 0.15s ease;';

    function closeModal() {{
      try {{ targetDoc.removeEventListener('keydown', onKeyDown); }} catch (e) {{}}
      try {{ backdrop.remove(); }} catch (e) {{}}
    }}
    function onKeyDown(ev) {{
      if (ev.key === 'Escape') closeModal();
    }}

    targetDoc.addEventListener('keydown', onKeyDown);
    btnCancel.addEventListener('click', closeModal);
    backdrop.addEventListener('click', function(ev) {{
      if (ev.target === backdrop) closeModal();
    }});
    btnConfirm.addEventListener('click', function() {{
      closeModal();
      tr.remove();
      applyScopeFilter();
      markDirty();
    }});

    btnsRow.appendChild(btnConfirm);
    btnsRow.appendChild(btnCancel);
    card.appendChild(hdr);
    card.appendChild(previewBox);
    card.appendChild(promptMsg);
    card.appendChild(btnsRow);
    backdrop.appendChild(card);
    targetDoc.body.appendChild(backdrop);
    setTimeout(function() {{ try {{ btnCancel.focus(); }} catch (e) {{}} }}, 40);
  }}

  function normalizeRowForDiffJs(r) {{
    const row = (r && typeof r === 'object') ? r : {{}};
    return {{
      code: String(row.code || '').replace(/\\s+/g, ' ').trim(),
      item_type: String(row.item_type || '').trim(),
      category: String(row.category || '').trim(),
      description: String(row.description || '').trim(),
      unit: normalizeUnitJs(row.unit),
      unit_price: parsePrice(row.unit_price)
    }};
  }}

  function computePendingChangesCountJs(committedRaw, workingRaw) {{
    const committedRows = (committedRaw || []).map(normalizeRowForDiffJs);
    const workingRows = (workingRaw || []).map(normalizeRowForDiffJs);

    function buildKeys(rows) {{
      const occ = {{}};
      return rows.map(function(r, idx) {{
        const ck = r.code.toUpperCase();
        const base = ck ? ck : ('__BLANK_' + idx);
        const cnt = occ[base] || 0;
        occ[base] = cnt + 1;
        return base + '##' + cnt;
      }});
    }}

    const cKeys = buildKeys(committedRows);
    const wKeys = buildKeys(workingRows);
    const wMap = {{}};
    wKeys.forEach(function(k, idx) {{ wMap[k] = idx; }});

    const matchedW = new Set();
    const unmatchedC = [];
    let changes = 0;
    const nonCodeFields = ['item_type', 'category', 'description', 'unit', 'unit_price'];
    const allFields = ['code', 'item_type', 'category', 'description', 'unit', 'unit_price'];

    committedRows.forEach(function(cRow, idx) {{
      const ck = cKeys[idx];
      if (Object.prototype.hasOwnProperty.call(wMap, ck)) {{
        const wIdx = wMap[ck];
        matchedW.add(wIdx);
        const wRow = workingRows[wIdx];
        nonCodeFields.forEach(function(f) {{
          if (cRow[f] !== wRow[f]) changes += 1;
        }});
      }} else {{
        unmatchedC.push(cRow);
      }}
    }});

    const unmatchedW = [];
    workingRows.forEach(function(wRow, idx) {{
      if (!matchedW.has(idx)) unmatchedW.push(wRow);
    }});

    const pairCnt = Math.min(unmatchedC.length, unmatchedW.length);
    for (let k = 0; k < pairCnt; k++) {{
      let diffCells = 0;
      allFields.forEach(function(f) {{
        if (unmatchedC[k][f] !== unmatchedW[k][f]) diffCells += 1;
      }});
      changes += Math.max(1, diffCells);
    }}
    changes += Math.abs(unmatchedC.length - unmatchedW.length);
    return changes;
  }}

  function syncStagingPendingBadge() {{
    if (!IS_EDIT_MODE) {{
      if (dirtyPill) dirtyPill.classList.remove('visible');
      return 0;
    }}
    const pendingCnt = computePendingChangesCountJs(COMMITTED_ITEMS, collectAllRows());
    isDirty = pendingCnt > 0;
    if (dirtyPill) {{
      if (pendingCnt > 0) {{
        dirtyPill.textContent = '⚠️ يوجد ' + pendingCnt + ' تعديلات غير معتمدة بانتظار الحفظ';
        dirtyPill.classList.add('visible');
      }} else {{
        dirtyPill.classList.remove('visible');
      }}
    }}
    try {{
      const pDoc = (window.parent && window.parent.document) ? window.parent.document : null;
      if (pDoc) {{
        const badgeEl = pDoc.getElementById('mboq-staging-badge-' + cfg.module_key);
        if (badgeEl) {{
          if (pendingCnt > 0) {{
            badgeEl.textContent = '⚠️ وضع التعديل مفعل — يوجد ' + pendingCnt + ' تعديلات غير معتمدة بانتظار الحفظ';
            badgeEl.style.color = '#fef08a';
          }} else {{
            badgeEl.textContent = '✏️ وضع التعديل مفعل — يمكنك تعديل الأسعار أو التوصيفات أو اسم البند الآن';
            badgeEl.style.color = '#fef3c7';
          }}
        }}
      }}
    }} catch (e) {{}}
    return pendingCnt;
  }}

  function persistDraft() {{
    if (!IS_EDIT_MODE) return;
    const store = getDraftStore();
    if (store) {{
      store[cfg.draft_key] = collectAllRows(true);
    }}
  }}

  function clearDraft() {{
    clearAllModuleDrafts();
  }}

  function markDirty() {{
    if (!IS_EDIT_MODE) return;
    persistDraft();
    syncStagingPendingBadge();
    runLiveValidationCheck();
  }}

  function applyScopeFilter() {{
    const oldEmpty = tbody.querySelector('tr.mboq-empty-filter-row');
    if (oldEmpty) oldEmpty.remove();

    const trs = tbody.querySelectorAll('tr.mboq-row');
    let visibleIdx = 0;
    trs.forEach(function(tr) {{
      const sel = tr.querySelector('.cell-type-select');
      const val = sel ? String(sel.value || '').trim() : '';
      // Always keep rows with empty/unassigned item_type visible so user can classify them
      const show = (ACTIVE_FILTER === 'all') || (!val) || (val === ACTIVE_FILTER);
      tr.style.display = show ? '' : 'none';
      tr.classList.remove('row-odd', 'row-even');
      if (show) {{
        visibleIdx++;
        tr.classList.add(visibleIdx % 2 === 1 ? 'row-odd' : 'row-even');
      }}
    }});

    if (ACTIVE_FILTER !== 'all' && visibleIdx === 0) {{
      const emptyTr = document.createElement('tr');
      emptyTr.className = 'mboq-empty-filter-row';
      const emptyTd = document.createElement('td');
      emptyTd.colSpan = IS_EDIT_MODE ? 8 : 7;
      emptyTd.textContent = 'ℹ️ لا توجد بنود حالياً ضمن نطاق «' + ACTIVE_FILTER + '» — يمكنك تغيير «نطاق القالب» إلى «الكل» أو الضغط على «➕ إضافة بند جديد».';
      emptyTr.appendChild(emptyTd);
      tbody.appendChild(emptyTr);
    }}
    updateRowCount();
  }}

  function updateRowCount() {{
    const trs = tbody.querySelectorAll('tr.mboq-row');
    const counts = {{
      'أساسي إنشاءات': 0,
      'أساسي تشطيبات': 0,
      'إضافي إنشاءات': 0,
      'إضافي تشطيبات': 0
    }};
    let visibleCnt = 0;
    trs.forEach(function(tr) {{
      const sel = tr.querySelector('.cell-type-select');
      const val = sel ? sel.value : DEFAULT_NEW_ITEM_TYPE;
      if (counts.hasOwnProperty(val)) counts[val]++;
      if (tr.style.display !== 'none') visibleCnt++;
    }});
    let badgeText = '';
    if (ACTIVE_FILTER !== 'all') {{
      badgeText = 'عرض ' + visibleCnt + ' من ' + trs.length + ' بند — الفلتر: ' + ACTIVE_FILTER;
    }} else {{
      badgeText =
        trs.length + ' بند (' +
        counts['أساسي إنشاءات'] + ' أساسي إنشاءات • ' +
        counts['أساسي تشطيبات'] + ' أساسي تشطيبات • ' +
        counts['إضافي إنشاءات'] + ' إضافي إنشاءات • ' +
        counts['إضافي تشطيبات'] + ' إضافي تشطيبات)';
    }}
    if (countBadge) {{
      countBadge.textContent = badgeText;
    }}
    try {{
      const pDoc = (window.parent && window.parent.document) ? window.parent.document : null;
      if (pDoc) {{
        const stickyBadge = pDoc.getElementById('mboq-sticky-row-count-' + cfg.module_key);
        if (stickyBadge) stickyBadge.textContent = badgeText;
      }}
    }} catch (e) {{}}
  }}

  function createEditableDiv(clsName, textVal, opts) {{
    const div = document.createElement('div');
    div.className = 'cell-edit ' + clsName;
    div.contentEditable = IS_EDIT_MODE ? 'true' : 'false';
    div.spellcheck = false;
    div.textContent = textVal;
    if (opts && opts.placeholder) div.setAttribute('data-placeholder', opts.placeholder);
    applyCellBidi(div, opts);
    if (!IS_EDIT_MODE) {{
      div.setAttribute('aria-readonly', 'true');
      div.setAttribute('tabindex', '-1');
      return div;
    }}
    div.addEventListener('paste', function(ev) {{
      handlePlainPaste(ev);
      if (opts && opts.autoDir) {{
        setTimeout(function() {{ applyCellBidi(div, opts); }}, 0);
      }}
    }});
    function _syncLiveBidi() {{
      if (opts && opts.autoDir) {{
        applyCellBidi(div, opts);
      }}
    }}
    div.addEventListener('input', function() {{
      const curTxt = readCellText(div);
      _syncLiveBidi();
      if (opts && opts.isPrice) {{
        if (parsePrice(curTxt) > 0) div.classList.remove('cell-invalid');
      }} else if (curTxt) {{
        div.classList.remove('cell-invalid');
      }}
      markDirty();
    }});
    if (opts && opts.autoDir) {{
      div.addEventListener('keyup', _syncLiveBidi);
      div.addEventListener('compositionend', _syncLiveBidi);
      div.addEventListener('focus', _syncLiveBidi);
    }}
    if (opts && opts.singleLine) {{
      div.addEventListener('keydown', function(ev) {{
        if (ev.key === 'Enter') {{
          ev.preventDefault();
          div.blur();
        }}
      }});
    }}
    return div;
  }}

  function createRowElement(item) {{
    const tr = document.createElement('tr');
    tr.className = 'mboq-row';
    tr.dataset.isNewRow = item._isNewRow ? '1' : '0';
    tr.dataset.codeAutoAssigned = item._codeAutoAssigned ? '1' : '0';
    tr.dataset.lastAutoCode = item._codeAutoAssigned ? normalizeCodeKeyJs(item.code || '') : '';
    tr.dataset.formulaKey = String(item.formula_key || '').trim();

    // Col 0: Dedicated delete column (❌) EXCLUSIVELY for manual/additional items (SM-# / FM-#); empty for core SA-# / FA-#
    const tdDel = document.createElement('td');
    tdDel.className = 'mboq-td mboq-td-del';
    const delBtn = document.createElement('button');
    delBtn.type = 'button';
    delBtn.className = 'row-del-btn';
    delBtn.title = 'حذف البند الإضافي نهائياً (يتطلب تأكيد)';
    delBtn.setAttribute('aria-label', 'حذف البند الإضافي');
    delBtn.textContent = '❌';
    const delEmptyPlaceholder = document.createElement('span');
    delEmptyPlaceholder.className = 'mboq-del-empty';
    delEmptyPlaceholder.setAttribute('aria-hidden', 'true');

    // Col 1: code (كود البند)
    const tdCode = document.createElement('td');
    tdCode.className = 'mboq-td mboq-td-code';
    const codeWrap = document.createElement('div');
    codeWrap.className = 'cell-code-wrap';
    const codeDiv = createEditableDiv('cell-code', String(item.code || ''), {{ dir: 'ltr', singleLine: true }});

    function syncRowDeleteCell() {{
      const curCode = readCellText(codeDiv);
      const canDelete = isDeletableAdditionalCodeJs(curCode);
      tdDel.innerHTML = '';
      if (canDelete) {{
        delBtn.disabled = false;
        delBtn.style.display = 'inline-flex';
        tdDel.appendChild(delBtn);
      }} else {{
        delBtn.disabled = true;
        delBtn.style.display = 'none';
        tdDel.appendChild(delEmptyPlaceholder);
      }}
    }}
    syncRowDeleteCell();

    if (IS_EDIT_MODE) {{
      let dupDebounceTimer = null;
      function checkDuplicateCodeAlertForCell(immediate) {{
        const curKey = normalizeCodeKeyJs(readCellText(codeDiv));
        if (!curKey || curKey === 'NAN') return;
        const dupInfo = findDuplicateCodesJs();
        if (dupInfo.set.has(curKey)) {{
          validateAllRowsBeforeSave(false);
          const nowMs = Date.now();
          const pWin = window.parent || window;
          const stObj = pWin.__ecpMasterBoqGlobalLock;
          if (!stObj || immediate || (nowMs - (stObj.lastAlertTs || 0)) >= 350) {{
            if (stObj) stObj.lastAlertTs = nowMs;
            playIncompleteWarnBeep();
            showCenteredWarnBanner2s(buildDuplicateCodeWarningMessageJs(dupInfo.list));
          }}
        }}
      }}
      codeDiv.addEventListener('input', function() {{
        const liveNorm = normalizeCodeKeyJs(readCellText(codeDiv));
        if (!liveNorm) {{
          tr.dataset.codeAutoAssigned = '1';
        }} else if (liveNorm !== String(tr.dataset.lastAutoCode || '').toUpperCase()) {{
          tr.dataset.codeAutoAssigned = '0';
        }}
        syncRowDeleteCell();
        if (dupDebounceTimer) clearTimeout(dupDebounceTimer);
        dupDebounceTimer = setTimeout(function() {{
          checkDuplicateCodeAlertForCell(false);
        }}, 420);
      }});
      codeDiv.addEventListener('blur', function() {{
        const rawCodeTxt = readCellText(codeDiv);
        const upperCodeTxt = normalizeCodeKeyJs(rawCodeTxt);
        if (upperCodeTxt !== rawCodeTxt) {{
          codeDiv.textContent = upperCodeTxt;
          markDirty();
        }}
        syncRowDeleteCell();
        if (dupDebounceTimer) {{
          clearTimeout(dupDebounceTimer);
          dupDebounceTimer = null;
        }}
        checkDuplicateCodeAlertForCell(true);
      }});
    }}
    codeWrap.appendChild(codeDiv);
    tdCode.appendChild(codeWrap);

    // Col 2: item_type (نوع البند — 4 فئات هندسية، يسمح بالفراغ مؤقتاً للبنود المستوردة من إكسيل)
    const tdType = document.createElement('td');
    tdType.className = 'mboq-td';
    tdType.style.textAlign = 'center';
    const typeSel = document.createElement('select');
    typeSel.className = 'cell-type-select';
    typeSel.setAttribute('aria-label', 'نوع البند');
    const emptyTypeOpt = document.createElement('option');
    emptyTypeOpt.value = '';
    emptyTypeOpt.textContent = '— اختر النوع —';
    typeSel.appendChild(emptyTypeOpt);
    ITEM_TYPE_OPTIONS.forEach(function(optVal) {{
      const opt = document.createElement('option');
      opt.value = optVal;
      opt.textContent = optVal;
      typeSel.appendChild(opt);
    }});
    const initTypeVal = ITEM_TYPE_OPTIONS.indexOf(item.item_type) !== -1 ? item.item_type : '';
    typeSel.value = initTypeVal;
    function syncTypeClass() {{
      const v = typeSel.value;
      typeSel.classList.toggle('type-core-str', v === 'أساسي إنشاءات');
      typeSel.classList.toggle('type-core-fin', v === 'أساسي تشطيبات');
      typeSel.classList.toggle('type-add-str', v === 'إضافي إنشاءات');
      typeSel.classList.toggle('type-add-fin', v === 'إضافي تشطيبات');
      typeSel.classList.toggle('type-empty', !v);
      if (v) typeSel.classList.remove('cell-invalid');
    }}
    syncTypeClass();
    if (!IS_EDIT_MODE) {{
      typeSel.disabled = true;
      typeSel.setAttribute('tabindex', '-1');
    }} else {{
      typeSel.addEventListener('change', function() {{
        syncTypeClass();
        const newType = String(typeSel.value || '').trim();
        if (newType && ITEM_TYPE_PREFIX_MAP[newType]) {{
          const curCodeTxt = readCellText(codeDiv).trim();
          const shouldAutoUpdate = (tr.dataset.isNewRow === '1' && tr.dataset.codeAutoAssigned === '1') || !curCodeTxt;
          if (shouldAutoUpdate) {{
            const otherRows = collectRowsExcluding(tr);
            const suggestedCode = getNextItemCodeJs(newType, otherRows);
            codeDiv.textContent = suggestedCode;
            codeDiv.classList.remove('cell-invalid');
            tr.dataset.lastAutoCode = suggestedCode;
            tr.dataset.codeAutoAssigned = '1';
          }}
        }}
        syncRowDeleteCell();
        updateRowCount();
        markDirty();
      }});
    }}
    tdType.appendChild(typeSel);

    // Col 3: category (اسم البند) — automatic BiDi (LTR for English / RTL for Arabic)
    const tdCat = document.createElement('td');
    tdCat.className = 'mboq-td';
    const catText = String(item.category || '');
    const catDa = detectDirAlign(catText);
    const catDiv = createEditableDiv('cell-category', catText, {{
      dir: catDa.dir,
      align: catDa.align,
      autoDir: true,
      placeholder: 'أدخل اسم البند...'
    }});
    tdCat.appendChild(catDiv);

    // Col 4: description (توصيف البند الهندسي) — auto-dir & multi-line wrapping
    const tdDesc = document.createElement('td');
    tdDesc.className = 'mboq-td mboq-td-desc';
    const descText = String(item.description || '');
    const da = detectDirAlign(descText);
    const descDiv = createEditableDiv('cell-desc', descText, {{
      dir: da.dir,
      align: da.align,
      autoDir: true,
      placeholder: 'أدخل توصيف البند الهندسي...'
    }});
    tdDesc.appendChild(descDiv);

    // Col 5: unit (وحدة القياس — standardized dropdown: m², m³, Lot, L.M, No.)
    const tdUnit = document.createElement('td');
    tdUnit.className = 'mboq-td';
    tdUnit.style.textAlign = 'center';
    const unitSel = document.createElement('select');
    unitSel.className = 'cell-unit-select';
    unitSel.setAttribute('aria-label', 'وحدة القياس');
    const emptyOpt = document.createElement('option');
    emptyOpt.value = '';
    emptyOpt.textContent = '— اختر —';
    unitSel.appendChild(emptyOpt);
    STANDARD_UNITS.forEach(function(uOpt) {{
      const opt = document.createElement('option');
      opt.value = uOpt;
      opt.textContent = uOpt;
      unitSel.appendChild(opt);
    }});
    const normUnitVal = normalizeUnitJs(item.unit);
    unitSel.value = STANDARD_UNITS.indexOf(normUnitVal) !== -1 ? normUnitVal : '';
    function syncUnitClass() {{
      const isEmpty = !unitSel.value;
      unitSel.classList.toggle('unit-empty', isEmpty);
      if (!isEmpty) unitSel.classList.remove('cell-invalid');
    }}
    syncUnitClass();
    if (!IS_EDIT_MODE) {{
      unitSel.disabled = true;
      unitSel.setAttribute('tabindex', '-1');
    }} else {{
      unitSel.addEventListener('change', function() {{
        syncUnitClass();
        markDirty();
      }});
    }}
    tdUnit.appendChild(unitSel);

    // Col 6: unit_price (سعر الوحدة (ج.م))
    const tdPrice = document.createElement('td');
    tdPrice.className = 'mboq-td';
    const priceDiv = createEditableDiv('cell-price', formatPrice(item.unit_price), {{
      dir: 'ltr',
      singleLine: true,
      isPrice: true
    }});
    if (IS_EDIT_MODE) {{
      priceDiv.addEventListener('focus', function() {{
        const num = parsePrice(readCellText(priceDiv));
        priceDiv.textContent = num === 0 ? '0' : String(num);
        try {{
          const range = document.createRange();
          range.selectNodeContents(priceDiv);
          const sel = window.getSelection();
          sel.removeAllRanges();
          sel.addRange(range);
        }} catch (e) {{}}
      }});
      priceDiv.addEventListener('blur', function() {{
        const pVal = parsePrice(readCellText(priceDiv));
        priceDiv.textContent = formatPrice(pVal);
        if (pVal > 0) priceDiv.classList.remove('cell-invalid');
        persistDraft();
        syncStagingPendingBadge();
      }});
    }}
    tdPrice.appendChild(priceDiv);

    // Bind ❌ delete button -> ONLY for SM-# / FM-# items; NEVER deletes silently; plays warning beep & opens confirmation dialog
    delBtn.addEventListener('click', function(ev) {{
      if (ev) {{
        ev.preventDefault();
        ev.stopPropagation();
      }}
      const curCode = normalizeCodeKeyJs(readCellText(codeDiv));
      if (!isDeletableAdditionalCodeJs(curCode)) return;
      const curType = String(typeSel.value || '').trim();
      const curDesc = readCellText(descDiv);
      if (tr.dataset.isNewRow === '1') {{
        // Brand-new unsaved additional row in Edit Mode -> confirm locally with warning beep
        showDeleteRowModal(tr, curCode, curType, curDesc);
        return;
      }}
      // Committed SM-# / FM-# item -> play warning beep on user gesture & open centered Streamlit confirmation dialog
      playDeleteWarningBeep();
      sendPayloadToParent({{
        action: 'request_delete_master_item',
        code: curCode,
        item_type: curType,
        description: curDesc,
        ts: Date.now()
      }});
    }});

    tr.appendChild(tdDel);
    if (IS_EDIT_MODE) {{
      const tdReorder = document.createElement('td');
      tdReorder.className = 'mboq-td mboq-td-reorder';
      const reorderWrap = document.createElement('div');
      reorderWrap.className = 'mboq-reorder-btns';

      const upBtn = document.createElement('button');
      upBtn.type = 'button';
      upBtn.className = 'row-reorder-btn row-move-up';
      upBtn.textContent = '⬆️';
      upBtn.title = 'تحريك لأعلى داخل نفس التصنيف';
      upBtn.setAttribute('aria-label', 'تحريك لأعلى');
      upBtn.addEventListener('click', function(ev) {{
        if (ev) {{
          ev.preventDefault();
          ev.stopPropagation();
        }}
        reorderRowWithinCategory(tr, 'up');
      }});

      const downBtn = document.createElement('button');
      downBtn.type = 'button';
      downBtn.className = 'row-reorder-btn row-move-down';
      downBtn.textContent = '⬇️';
      downBtn.title = 'تحريك لأسفل داخل نفس التصنيف';
      downBtn.setAttribute('aria-label', 'تحريك لأسفل');
      downBtn.addEventListener('click', function(ev) {{
        if (ev) {{
          ev.preventDefault();
          ev.stopPropagation();
        }}
        reorderRowWithinCategory(tr, 'down');
      }});

      reorderWrap.appendChild(upBtn);
      reorderWrap.appendChild(downBtn);
      tdReorder.appendChild(reorderWrap);
      tr.appendChild(tdReorder);
    }}
    tr.appendChild(tdCode);
    tr.appendChild(tdType);
    tr.appendChild(tdCat);
    tr.appendChild(tdDesc);
    tr.appendChild(tdUnit);
    tr.appendChild(tdPrice);
    return tr;
  }}

  function syncReorderButtonsState() {{
    if (!IS_EDIT_MODE) return;
    const allTrs = Array.from(tbody.querySelectorAll('tr.mboq-row'));
    const groups = {{}};
    allTrs.forEach(function(tr) {{
      const tSel = tr.querySelector('.cell-type-select');
      const tVal = tSel ? String(tSel.value || '').trim() : '';
      const key = tVal || '__OTHER__';
      if (!groups[key]) groups[key] = [];
      groups[key].push(tr);
    }});
    Object.keys(groups).forEach(function(gKey) {{
      const list = groups[gKey];
      list.forEach(function(tr, idx) {{
        const upB = tr.querySelector('.row-move-up');
        const dnB = tr.querySelector('.row-move-down');
        if (upB) {{
          const atTop = (idx === 0);
          upB.disabled = atTop;
          upB.title = atTop
            ? 'هذا أول بند في هذا التصنيف — لا يمكن تجاوز حدود التصنيف'
            : 'تحريك لأعلى داخل نفس التصنيف';
        }}
        if (dnB) {{
          const atBot = (idx === list.length - 1);
          dnB.disabled = atBot;
          dnB.title = atBot
            ? 'هذا آخر بند في هذا التصنيف — لا يمكن تجاوز حدود التصنيف'
            : 'تحريك لأسفل داخل نفس التصنيف';
        }}
      }});
    }});
  }}

  let lastReorderClickTs = 0;
  function reorderRowWithinCategory(tr, direction) {{
    if (!IS_EDIT_MODE || !tr) return false;
    const nowTs = Date.now();
    if (nowTs - lastReorderClickTs < 350) return false;
    const tSel = tr.querySelector('.cell-type-select');
    const curType = tSel ? String(tSel.value || '').trim() : '';
    const sameCatTrs = Array.from(tbody.querySelectorAll('tr.mboq-row')).filter(function(r) {{
      const s = r.querySelector('.cell-type-select');
      return (s ? String(s.value || '').trim() : '') === curType;
    }});
    const idx = sameCatTrs.indexOf(tr);
    if (idx < 0) return false;
    if (direction === 'up' && idx === 0) return false;
    if (direction === 'down' && idx === sameCatTrs.length - 1) return false;

    const codeEl = tr.querySelector('.cell-code');
    const targetCode = normalizeCodeKeyJs(readCellText(codeEl));
    if (!targetCode) return false;

    lastReorderClickTs = nowTs;
    commitFocusedCellBeforeCollect();
    engageFooterScrollLock();
    const rows = collectAllRows();
    clearDraft();
    return sendPayloadToParent({{
      action: 'reorder_master_item',
      source: 'row_reorder',
      selected_opt: cfg.selected_opt,
      target_code: targetCode,
      direction: direction,
      items: rows,
      inner_scroll_top: scrollEl ? Math.round(scrollEl.scrollTop || 0) : 0,
      ts: nowTs
    }});
  }}

  function readParentTemplateName() {{
    try {{
      if (window.parent && window.parent.document) {{
        const pDoc = window.parent.document;
        let el = pDoc.querySelector('div[class*="st-key-' + cfg.name_widget_key + '"] input');
        if (!el) {{
          el = pDoc.querySelector('input[aria-label="📝 اسم القالب (Template Name):"]');
        }}
        if (el) return String(el.value || '').trim();
      }}
    }} catch (e) {{}}
    return null;
  }}

  function sendPayloadToParent(payloadObj) {{
    const jsonStr = JSON.stringify(payloadObj);
    try {{
      const pWin = window.parent || window;
      const pDoc = pWin && pWin.document ? pWin.document : null;
      if (pDoc) {{
        let input = pDoc.querySelector('input[aria-label="' + cfg.sync_aria_lbl + '"]');
        if (!input && cfg.sync_input_key) {{
          input = pDoc.querySelector('div[class*="st-key-' + cfg.sync_input_key + '"] input');
        }}
        if (input) {{
          const EvCtor = pWin.Event || Event;
          const KbCtor = pWin.KeyboardEvent || KeyboardEvent;
          const proto = (pWin.HTMLInputElement || window.HTMLInputElement).prototype;
          const desc = Object.getOwnPropertyDescriptor(proto, 'value');
          if (desc && desc.set) {{
            desc.set.call(input, jsonStr);
          }} else {{
            input.value = jsonStr;
          }}
          if (input._valueTracker) {{
            input._valueTracker.setValue('');
          }}
          input.dispatchEvent(new EvCtor('input', {{ bubbles: true }}));
          input.dispatchEvent(new EvCtor('change', {{ bubbles: true }}));
          input.dispatchEvent(new KbCtor('keydown', {{ bubbles: true, cancelable: true, key: 'Enter', code: 'Enter', keyCode: 13, which: 13 }}));
          input.dispatchEvent(new KbCtor('keyup', {{ bubbles: true, cancelable: true, key: 'Enter', code: 'Enter', keyCode: 13, which: 13 }}));
          input.dispatchEvent(new EvCtor('blur', {{ bubbles: true }}));
          return true;
        }}
      }}
    }} catch (err) {{}}
    return false;
  }}

  function getAppliedBatchStore() {{
    try {{
      const pWin = window.parent || window;
      if (!pWin.__ecpMasterBoqAppliedBatches) pWin.__ecpMasterBoqAppliedBatches = {{}};
      return pWin.__ecpMasterBoqAppliedBatches;
    }} catch (e) {{
      return null;
    }}
  }}

  function assignSequentialCodesJs(existingRows, incomingRows) {{
    const accumulated = (existingRows || []).map(function(r) {{ return Object.assign({{}}, r); }});
    const used = new Set();
    accumulated.forEach(function(r) {{
      const ck = normalizeCodeKeyJs(r && r.code);
      if (ck) used.add(ck);
    }});
    return (incomingRows || []).map(function(r) {{
      const copy = Object.assign({{}}, r);
      const rawKey = normalizeCodeKeyJs(copy.code);
      const rowType = ITEM_TYPE_OPTIONS.indexOf(String(copy.item_type || '').trim()) !== -1
        ? String(copy.item_type || '').trim()
        : DEFAULT_NEW_ITEM_TYPE;
      let wasAuto = false;
      if (!rawKey || used.has(rawKey)) {{
        const cand = getNextItemCodeJs(rowType, accumulated);
        copy.code = cand;
        used.add(normalizeCodeKeyJs(cand));
        wasAuto = true;
      }} else {{
        copy.code = rawKey;
        used.add(rawKey);
      }}
      copy._isNewRow = true;
      copy._codeAutoAssigned = wasAuto || !String(r && r.item_type || '').trim();
      accumulated.push(copy);
      return copy;
    }});
  }}

  // Hydrate initial rows (in Safe Read-Only Mode always use committed snapshot and clear stale drafts)
  const draftStore = getDraftStore();
  let startRows = cfg.items.slice();
  if (!IS_EDIT_MODE) {{
    clearAllModuleDrafts();
  }} else if (draftStore && Array.isArray(draftStore[cfg.draft_key])) {{
    startRows = draftStore[cfg.draft_key].slice();
  }}

  // Merge newly imported Excel batch once (deduped by batch_id) with sequential code collision guard
  let importedFirstIdx = -1;
  if (IS_EDIT_MODE && cfg.imported_batch && cfg.imported_batch.batch_id && Array.isArray(cfg.imported_batch.rows) && cfg.imported_batch.rows.length > 0) {{
    const appliedStore = getAppliedBatchStore();
    const bId = String(cfg.imported_batch.batch_id);
    if (!appliedStore || !appliedStore[bId]) {{
      if (appliedStore) appliedStore[bId] = true;
      const isSingleEmptyStarter = (
        startRows.length === 1 &&
        !String(startRows[0].category || '').trim() &&
        !String(startRows[0].description || '').trim() &&
        parsePrice(startRows[0].unit_price) === 0
      );
      if (isSingleEmptyStarter) {{
        importedFirstIdx = 0;
        startRows = assignSequentialCodesJs([], cfg.imported_batch.rows);
      }} else {{
        importedFirstIdx = startRows.length;
        const sequencedBatch = assignSequentialCodesJs(startRows, cfg.imported_batch.rows);
        startRows = startRows.concat(sequencedBatch);
      }}
      isDirty = true;
    }}
  }}

  startRows.forEach(function(it) {{
    tbody.appendChild(createRowElement(it));
  }});
  applyScopeFilter();
  syncReorderButtonsState();
  syncStagingPendingBadge();
  runLiveValidationCheck();
  if (importedFirstIdx >= 0) {{
    persistDraft();
    syncStagingPendingBadge();
    const allTrs = tbody.querySelectorAll('tr.mboq-row');
    if (allTrs[importedFirstIdx]) {{
      setTimeout(function() {{
        try {{ allTrs[importedFirstIdx].scrollIntoView({{ behavior: 'smooth', block: 'start' }}); }} catch (e) {{}}
      }}, 80);
    }}
  }}

  function getGroupRankJs(codeStr, itemTypeStr) {{
    const cu = normalizeCodeKeyJs(codeStr);
    if (cu.indexOf('SA-') === 0) return 1;
    if (cu.indexOf('SM-') === 0) return 2;
    if (cu.indexOf('FA-') === 0) return 3;
    if (cu.indexOf('FM-') === 0) return 4;
    const t = String(itemTypeStr || '').trim();
    if (t === 'أساسي إنشاءات') return 1;
    if (t === 'إضافي إنشاءات') return 2;
    if (t === 'أساسي تشطيبات') return 3;
    if (t === 'إضافي تشطيبات') return 4;
    return 5;
  }}

  function insertRowInCanonicalGroup(newRow, newCode, newType) {{
    const targetRank = getGroupRankJs(newCode, newType);
    const existingTrs = Array.from(tbody.querySelectorAll('tr.mboq-row'));
    let insertBeforeEl = null;
    for (let i = 0; i < existingTrs.length; i++) {{
      const tr = existingTrs[i];
      const rCode = readCellText(tr.querySelector('.cell-code'));
      const rType = String((tr.querySelector('.cell-type-select') || {{}}).value || '').trim();
      const rRank = getGroupRankJs(rCode, rType);
      if (rRank > targetRank) {{
        insertBeforeEl = tr;
        break;
      }}
    }}
    if (insertBeforeEl) {{
      tbody.insertBefore(newRow, insertBeforeEl);
    }} else {{
      tbody.appendChild(newRow);
    }}
  }}

  addBtn.addEventListener('click', function() {{
    if (!IS_EDIT_MODE) return;
    const curRows = collectAllRows();
    const defaultNewType = (ACTIVE_FILTER !== 'all' && ITEM_TYPE_OPTIONS.indexOf(ACTIVE_FILTER) !== -1)
      ? ACTIVE_FILTER
      : DEFAULT_NEW_ITEM_TYPE;
    const nextCode = getNextItemCodeJs(defaultNewType, curRows);
    const newRow = createRowElement({{
      code: nextCode,
      item_type: defaultNewType,
      category: '',
      description: '',
      unit: '',
      unit_price: 0.0,
      _isNewRow: true,
      _codeAutoAssigned: true
    }});
    insertRowInCanonicalGroup(newRow, nextCode, defaultNewType);
    applyScopeFilter();
    markDirty();
    try {{
      newRow.scrollIntoView({{ behavior: 'smooth', block: 'center' }});
    }} catch (e) {{
      scrollEl.scrollTop = scrollEl.scrollHeight;
    }}
    const catTarget = newRow.querySelector('.cell-category');
    if (catTarget) catTarget.focus();
  }});

  function playIncompleteWarnBeep() {{
    try {{
      const pWin = window.parent || window;
      const AudioCtx = pWin.AudioContext || pWin.webkitAudioContext || window.AudioContext || window.webkitAudioContext;
      if (!AudioCtx) return;
      const ctx = new AudioCtx();
      if (ctx.state === 'suspended') ctx.resume();
      const now = ctx.currentTime;
      const tones = [440.0, 330.0];
      tones.forEach(function(freq, idx) {{
        const startAt = now + idx * 0.16;
        const osc = ctx.createOscillator();
        const gain = ctx.createGain();
        osc.type = 'triangle';
        osc.frequency.setValueAtTime(freq, startAt);
        gain.gain.setValueAtTime(0.001, startAt);
        gain.gain.linearRampToValueAtTime(0.30, startAt + 0.015);
        gain.gain.exponentialRampToValueAtTime(0.001, startAt + 0.14);
        osc.connect(gain);
        gain.connect(ctx.destination);
        osc.start(startAt);
        osc.stop(startAt + 0.15);
      }});
    }} catch (e) {{}}
  }}

  function showCenteredWarnBanner2s(customMsg) {{
    let targetDoc = document;
    try {{
      if (window.parent && window.parent.document && window.parent.document.body) {{
        targetDoc = window.parent.document;
      }}
    }} catch (e) {{
      targetDoc = document;
    }}
    const STYLE_ID = 'boq-global-lock-overlay-style';
    const BANNER_ID = 'boq-global-lock-overlay-live';
    const oldBanner = targetDoc.getElementById(BANNER_ID);
    if (oldBanner) oldBanner.remove();
    if (!targetDoc.getElementById(STYLE_ID)) {{
      const stEl = targetDoc.createElement('style');
      stEl.id = STYLE_ID;
      stEl.textContent =
        '@keyframes boqLockPulseLive{{0%{{opacity:1;transform:translate(-50%,-50%) scale(1.02);}}80%{{opacity:1;transform:translate(-50%,-50%) scale(1);}}100%{{opacity:0;pointer-events:none;}}}}' +
        '.boq-global-lock-overlay-live{{position:fixed;top:50%;left:50%;transform:translate(-50%,-50%);z-index:9999999;background-color:#fee2e2;color:#991b1b;border:3px solid #dc2626;border-radius:12px;padding:18px 30px;font-size:18px;font-weight:800;line-height:1.6;text-align:center;direction:rtl;max-width:min(92vw,760px);font-family:Segoe UI,Cairo,Tahoma,sans-serif;box-shadow:0 12px 32px rgba(220,38,38,0.35);animation:boqLockPulseLive 2.5s forwards;pointer-events:none;}}';
      (targetDoc.head || targetDoc.documentElement).appendChild(stEl);
    }}
    const div = targetDoc.createElement('div');
    div.id = BANNER_ID;
    div.className = 'boq-global-lock-overlay boq-global-lock-overlay-live';
    const liveCodes = getIncompleteItemCodesJs();
    const liveDups = findDuplicateCodesJs().list;
    div.textContent = customMsg || buildLockWarningMessageJs(liveCodes, liveDups);
    targetDoc.body.appendChild(div);
    setTimeout(function() {{
      try {{ if (div && div.parentNode) div.remove(); }} catch (e) {{}}
    }}, 2550);
  }}

  function clearParentGlobalLockFlags() {{
    try {{
      const pWin = window.parent || window;
      if (pWin.__ecpMasterBoqGlobalLock) {{
        pWin.__ecpMasterBoqGlobalLock.liveCodes = [];
        pWin.__ecpMasterBoqGlobalLock.liveDuplicateCodes = [];
        pWin.__ecpMasterBoqGlobalLock.pythonLocked = false;
        pWin.__ecpMasterBoqGlobalLock.pythonCodes = [];
        pWin.__ecpMasterBoqGlobalLock.pythonDuplicateCodes = [];
      }}
    }} catch (e) {{}}
  }}

  function discardDraftAndUnlock() {{
    clearDraft();
    setParentInlineValidationAlert('');
    clearParentGlobalLockFlags();
  }}

  let lastSaveClickTs = 0;
  let lastEditedCode = '';
  function captureRowCodeFromEl(el) {{
    try {{
      const tr = el && el.closest ? el.closest('tr.mboq-row') : null;
      if (!tr) return;
      const codeEl = tr.querySelector('.cell-code');
      const codeTxt = codeEl ? String(codeEl.innerText || codeEl.textContent || '').trim().toUpperCase() : '';
      if (codeTxt) lastEditedCode = codeTxt;
    }} catch (e) {{}}
  }}
  if (tbody) {{
    ['input', 'change', 'focusin'].forEach(function(evName) {{
      tbody.addEventListener(evName, function(e) {{
        if (!IS_EDIT_MODE) return;
        captureRowCodeFromEl(e.target);
      }}, true);
    }});
  }}
  if (scrollEl) {{
    scrollEl.addEventListener('scroll', function() {{
      try {{
        const pW = window.parent || window;
        if (pW && pW.sessionStorage) {{
          pW.sessionStorage.setItem('boq_db_inner_scroll_top', String(Math.round(scrollEl.scrollTop || 0)));
        }}
      }} catch (e) {{}}
    }}, {{ passive: true }});
  }}

  function commitFocusedCellBeforeCollect() {{
    try {{
      const act = document.activeElement;
      if (act && act !== document.body) {{
        captureRowCodeFromEl(act);
        if (typeof act.blur === 'function') act.blur();
      }}
    }} catch (e) {{}}
  }}

  function approveAndSave() {{
    if (!IS_EDIT_MODE) return false;
    const nowTs = Date.now();
    if (nowTs - lastSaveClickTs < 500) return false;
    commitFocusedCellBeforeCollect();
    if (!validateAllRowsBeforeSave(true)) {{
      const dupCodes = findDuplicateCodesJs().list;
      const missingCodes = getIncompleteItemCodesJs();
      const errMsg = buildLockWarningMessageJs(missingCodes, dupCodes);
      playIncompleteWarnBeep();
      showCenteredWarnBanner2s(errMsg);
      setParentInlineValidationAlert(errMsg);
      return false;
    }}
    const rows = collectAllRows();
    if (!rows || rows.length === 0) {{
      const emptyMsg = '⚠️ لا يمكن حفظ جدول فارغ؛ يرجى إدخال بند واحد على الأقل.';
      playIncompleteWarnBeep();
      showCenteredWarnBanner2s(emptyMsg);
      setParentInlineValidationAlert(emptyMsg);
      return false;
    }}
    lastSaveClickTs = nowTs;
    setParentInlineValidationAlert('');
    // Pre-rerun synchronous scroll lock on window.parent so ZERO frames paint at scrollTop=0
    try {{
      const pW = window.parent || window;
      const pD = pW.document || document;
      const mainSc = pD.querySelector('section[data-testid="stMain"]')
        || pD.querySelector('[data-testid="stAppViewContainer"]')
        || pD.scrollingElement
        || pD.documentElement;
      const curOuter = mainSc ? Math.round(mainSc.scrollTop || 0) : Math.round(pW.scrollY || 0);
      const curInner = scrollEl ? Math.round(scrollEl.scrollTop || 0) : 0;
      if (typeof pW.__boqEngagePreSaveScrollLock === 'function') {{
        pW.__boqEngagePreSaveScrollLock(curOuter, curInner);
      }} else {{
        pW.__boqLockedScroll = {{ outer: curOuter, inner: curInner, ts: Date.now() }};
      }}
    }} catch (eLock) {{}}
    try {{
      const pDoc = (window.parent && window.parent.document) ? window.parent.document : null;
      const topApprove = pDoc ? pDoc.getElementById('mboq-bar-approve-btn-' + cfg.module_key) : null;
      if (topApprove) {{
        topApprove.disabled = true;
        topApprove.textContent = '⏳ جاري الاعتماد والحفظ...';
      }}
    }} catch (e) {{}}
    if (saveBtn) {{
      saveBtn.disabled = true;
      saveBtn.textContent = '⏳ جاري الاعتماد والحفظ...';
    }}
    clearDraft();
    clearParentGlobalLockFlags();
    const sent = sendPayloadToParent({{
      action: 'save_master_template',
      source: 'approval_bar',
      selected_opt: cfg.selected_opt,
      is_new: false,
      live_name: cfg.template_title,
      items: rows,
      last_edited_code: lastEditedCode,
      inner_scroll_top: scrollEl ? Math.round(scrollEl.scrollTop || 0) : 0,
      ts: nowTs
    }});
    if (!sent) {{
      // Restore buttons if bridge input was not found
      try {{
        const pDoc = (window.parent && window.parent.document) ? window.parent.document : null;
        const topApprove = pDoc ? pDoc.getElementById('mboq-bar-approve-btn-' + cfg.module_key) : null;
        if (topApprove) {{
          topApprove.disabled = false;
          topApprove.textContent = '✅ اعتماد وحفظ التعديلات';
        }}
      }} catch (e) {{}}
      if (saveBtn) {{
        saveBtn.disabled = false;
        saveBtn.textContent = '✅ اعتماد وحفظ التعديلات';
      }}
    }}
    return sent;
  }}

  function engageFooterScrollLock() {{
    try {{
      const pW = window.parent || window;
      const pD = pW.document || document;
      const mainSc = pD.querySelector('section[data-testid="stMain"]')
        || pD.querySelector('[data-testid="stAppViewContainer"]')
        || pD.scrollingElement
        || pD.documentElement;
      const curOuter = mainSc ? Math.round(mainSc.scrollTop || 0) : Math.round(pW.scrollY || 0);
      const curInner = scrollEl ? Math.round(scrollEl.scrollTop || 0) : 0;
      if (typeof pW.__boqEngagePreSaveScrollLock === 'function') {{
        pW.__boqEngagePreSaveScrollLock(curOuter, curInner);
      }} else {{
        pW.__boqLockedScroll = {{ outer: curOuter, inner: curInner, ts: Date.now() }};
      }}
    }} catch (eLock) {{}}
  }}

  let lastEnableEditClickTs = 0;
  function enableEditModeFromFooter() {{
    if (IS_EDIT_MODE) return false;
    const nowTs = Date.now();
    if (nowTs - lastEnableEditClickTs < 400) return false;
    lastEnableEditClickTs = nowTs;
    engageFooterScrollLock();
    if (toggleEditBtn) {{
      toggleEditBtn.disabled = true;
      toggleEditBtn.textContent = '⏳ جاري تفعيل وضع التعديل...';
    }}
    const sent = sendPayloadToParent({{
      action: 'enable_edit_mode',
      source: 'footer_bar',
      selected_opt: cfg.selected_opt,
      inner_scroll_top: scrollEl ? Math.round(scrollEl.scrollTop || 0) : 0,
      ts: nowTs
    }});
    if (!sent && toggleEditBtn) {{
      toggleEditBtn.disabled = false;
      toggleEditBtn.textContent = '🔓 تفعيل وضع التعديل';
    }}
    return sent;
  }}

  let lastRevertClickTs = 0;
  function revertAndLock() {{
    if (!IS_EDIT_MODE) return false;
    const nowTs = Date.now();
    if (nowTs - lastRevertClickTs < 400) return false;
    lastRevertClickTs = nowTs;
    commitFocusedCellBeforeCollect();
    discardDraftAndUnlock();
    engageFooterScrollLock();
    try {{
      const pDoc = (window.parent && window.parent.document) ? window.parent.document : null;
      const topRevert = pDoc ? pDoc.getElementById('mboq-bar-revert-btn-' + cfg.module_key) : null;
      if (topRevert) {{
        topRevert.disabled = true;
        topRevert.textContent = '⏳ جاري التراجع...';
      }}
    }} catch (e) {{}}
    if (toggleEditBtn) {{
      toggleEditBtn.disabled = true;
      toggleEditBtn.textContent = '⏳ جاري التراجع...';
    }}
    return sendPayloadToParent({{
      action: 'revert_master_template',
      source: 'approval_bar',
      selected_opt: cfg.selected_opt,
      ts: nowTs
    }});
  }}

  function bindParentApprovalBarButtons() {{
    if (!IS_EDIT_MODE) return;
    try {{
      const pDoc = (window.parent && window.parent.document) ? window.parent.document : null;
      if (!pDoc) return;
      const approveEl = pDoc.getElementById('mboq-bar-approve-btn-' + cfg.module_key);
      if (approveEl) {{
        approveEl.onclick = function(ev) {{
          if (ev) {{
            ev.preventDefault();
            ev.stopPropagation();
          }}
          approveAndSave();
        }};
      }}
      const revertEl = pDoc.getElementById('mboq-bar-revert-btn-' + cfg.module_key);
      if (revertEl) {{
        revertEl.onclick = function(ev) {{
          if (ev) {{
            ev.preventDefault();
            ev.stopPropagation();
          }}
          revertAndLock();
        }};
      }}
    }} catch (e) {{}}
  }}

  if (toggleEditBtn) {{
    toggleEditBtn.addEventListener('click', function(ev) {{
      if (ev) {{
        ev.preventDefault();
        ev.stopPropagation();
      }}
      if (!IS_EDIT_MODE) {{
        enableEditModeFromFooter();
      }} else {{
        revertAndLock();
      }}
    }});
  }}

  saveBtn.addEventListener('click', function() {{
    approveAndSave();
  }});

  bindParentApprovalBarButtons();
  setTimeout(bindParentApprovalBarButtons, 60);
  setTimeout(bindParentApprovalBarButtons, 220);

  // Expose smooth internal scroll & staged approval API on window.parent
  try {{
    const pWin = window.parent || window;
    if (!pWin.__ecpMasterBoqNavApi) pWin.__ecpMasterBoqNavApi = {{}};
    const navApi = {{
      moduleKey: cfg.module_key,
      isEditMode: IS_EDIT_MODE,
      approveAndSave: approveAndSave,
      revertAndLock: revertAndLock,
      discardDraftAndUnlock: discardDraftAndUnlock,
      bindParentApprovalBarButtons: bindParentApprovalBarButtons,
      syncStagingPendingBadge: syncStagingPendingBadge,
      scrollToBottom: function() {{
        try {{
          if (scrollEl) {{
            const rows = tbody ? tbody.querySelectorAll('tr.mboq-row') : [];
            let lastVisible = null;
            for (let i = rows.length - 1; i >= 0; i--) {{
              if (rows[i].style.display !== 'none') {{
                lastVisible = rows[i];
                break;
              }}
            }}
            const targetTop = lastVisible
              ? Math.max(scrollEl.scrollHeight, lastVisible.offsetTop + lastVisible.offsetHeight)
              : scrollEl.scrollHeight;
            scrollEl.scrollTo({{ top: targetTop, behavior: 'smooth' }});
          }}
        }} catch (e) {{
          try {{ if (scrollEl) scrollEl.scrollTop = scrollEl.scrollHeight; }} catch (e2) {{}}
        }}
      }},
      scrollToTop: function() {{
        try {{
          if (scrollEl) {{
            scrollEl.scrollTo({{ top: 0, behavior: 'smooth' }});
          }}
        }} catch (e) {{
          try {{ if (scrollEl) scrollEl.scrollTop = 0; }} catch (e2) {{}}
        }}
      }},
      getFrameElement: function() {{
        try {{ return window.frameElement || null; }} catch (e) {{ return null; }}
      }},
      scrollToItemCodeCentered: function(targetCode, targetRowIdx) {{
        try {{
          if (!tbody || !scrollEl) return null;
          const wanted = String(targetCode || '').trim().toUpperCase();
          const allRows = Array.from(tbody.querySelectorAll('tr.mboq-row'));
          if (!allRows.length) return null;
          let hitRow = null;
          if (wanted) {{
            for (let i = 0; i < allRows.length; i++) {{
              const cEl = allRows[i].querySelector('.cell-code');
              const cTxt = cEl ? String(cEl.innerText || cEl.textContent || '').trim().toUpperCase() : '';
              if (cTxt === wanted) {{
                hitRow = allRows[i];
                break;
              }}
            }}
          }}
          if (!hitRow && typeof targetRowIdx === 'number' && targetRowIdx >= 0 && targetRowIdx < allRows.length) {{
            hitRow = allRows[targetRowIdx];
          }}
          if (!hitRow) return null;

          const rowH = hitRow.offsetHeight || 42;
          const viewH = scrollEl.clientHeight || 400;
          const destInner = Math.max(0, Math.round(hitRow.offsetTop - (viewH / 2) + (rowH / 2)));
          scrollEl.scrollTop = destInner;

          // Subtle 1.8s highlight pulse on the exact edited row
          if (!hitRow.__mboqHighlighted) {{
            hitRow.__mboqHighlighted = true;
            const prevBg = hitRow.style.backgroundColor;
            const prevOutline = hitRow.style.outline;
            hitRow.style.transition = 'background-color 0.35s ease, outline 0.35s ease';
            hitRow.style.backgroundColor = 'rgba(22, 163, 74, 0.28)';
            hitRow.style.outline = '2px solid #22c55e';
            setTimeout(function() {{
              try {{
                hitRow.style.backgroundColor = prevBg || '';
                hitRow.style.outline = prevOutline || '';
              }} catch (eH) {{}}
            }}, 1800);
          }}

          const f = window.frameElement;
          if (f) {{
            const fRect = f.getBoundingClientRect();
            const rRect = hitRow.getBoundingClientRect();
            return {{
              rowCenterY: fRect.top + rRect.top + (rRect.height / 2),
              innerScrollTop: destInner
            }};
          }}
          return {{ rowCenterY: null, innerScrollTop: destInner }};
        }} catch (e) {{
          return null;
        }}
      }},
      getTableWrapBounds: function() {{
        try {{
          const f = window.frameElement;
          const wrap = document.querySelector('.mboq-wrap');
          if (!f || !wrap) return null;
          const fRect = f.getBoundingClientRect();
          const wRect = wrap.getBoundingClientRect();
          const banner = document.querySelector('.mboq-sec-banner');
          const bRect = banner ? banner.getBoundingClientRect() : null;
          const footer = document.querySelector('.mboq-footer');
          const addBtn = document.getElementById('mboq-add-btn');
          const botRect = footer ? footer.getBoundingClientRect() : (addBtn ? addBtn.getBoundingClientRect() : null);
          const headerTop = bRect ? (fRect.top + bRect.top) : (fRect.top + wRect.top);
          const headerBottom = bRect ? (fRect.top + bRect.bottom) : (headerTop + 46);
          const footerBottom = botRect ? (fRect.top + botRect.bottom) : (fRect.top + wRect.bottom);
          return {{
            left: fRect.left + wRect.left,
            right: fRect.left + wRect.right,
            top: fRect.top + wRect.top,
            bottom: fRect.top + wRect.bottom,
            headerTop: headerTop,
            headerBottom: headerBottom,
            footerBottom: footerBottom,
            width: wRect.width,
            height: wRect.height
          }};
        }} catch (e) {{
          return null;
        }}
      }},
      syncStackedHeadersToViewport: function(stickyTopPx, pageBgColor) {{
        try {{
          const wrap = document.querySelector('.mboq-wrap');
          const banner = document.querySelector('.mboq-sec-banner');
          const theadEl = document.querySelector('table.mboq-table thead');
          const footerEl = document.querySelector('.mboq-footer');
          const ceilingMask = document.getElementById('mboq-top-ceiling-mask');
          const f = window.frameElement;
          if (!wrap || !banner || !f) return;
          const fRect = f.getBoundingClientRect();
          const topLimit = (typeof stickyTopPx === 'number' && isFinite(stickyTopPx)) ? stickyTopPx : 0;
          const bannerH = banner.offsetHeight || 46;
          const theadH = theadEl ? (theadEl.offsetHeight || 42) : 42;
          const footerH = footerEl ? (footerEl.offsetHeight || 58) : 58;
          const maxShift = Math.max(0, fRect.height - bannerH - theadH - footerH - 44);
          const rawShift = topLimit - fRect.top;
          let clamped = Math.max(0, Math.min(maxShift, Math.round(rawShift)));
          // Never push the dark-brown table header down when the Edit Action Bar above it is still visible
          try {{
            const pDocRef = (window.parent && window.parent.document) ? window.parent.document : null;
            const editBarEl = pDocRef ? pDocRef.getElementById('mboq-staging-bar-' + cfg.module_key) : null;
            if (editBarEl) {{
              const ebRect = editBarEl.getBoundingClientRect();
              if (ebRect && ebRect.height > 0 && ebRect.bottom > topLimit - 4) {{
                clamped = 0;
              }}
            }}
          }} catch (eEB) {{}}
          if (clamped > 0) {{
            if (ceilingMask) {{
              ceilingMask.style.backgroundColor = pageBgColor || '#0e1117';
              ceilingMask.style.height = (clamped + 2) + 'px';
            }}
            banner.style.transform = 'translate3d(0,' + clamped + 'px,0)';
            banner.style.borderRadius = '0';
            // 1px overlap underneath dark-brown title bar's bottom border eliminates any sub-pixel seam
            wrap.style.setProperty('--mboq-thead-sticky-top', Math.max(0, clamped - 1) + 'px');
            if (theadEl) theadEl.style.boxShadow = '0 6px 16px rgba(0, 0, 0, 0.52)';
          }} else {{
            if (ceilingMask) {{
              ceilingMask.style.height = '0px';
            }}
            banner.style.transform = 'translate3d(0,0,0)';
            banner.style.borderRadius = '10px 10px 0 0';
            wrap.style.setProperty('--mboq-thead-sticky-top', '0px');
            if (theadEl) theadEl.style.boxShadow = 'none';
          }}
        }} catch (e) {{}}
      }}
    }};
    pWin.__ecpMasterBoqNavApi[cfg.module_key] = navApi;
    pWin.__ecpMasterBoqNavApi.__latest = navApi;
    if (typeof ResizeObserver !== 'undefined') {{
      try {{
        const bannerEl = document.querySelector('.mboq-sec-banner');
        if (bannerEl) {{
          const ro = new ResizeObserver(function() {{
            if (typeof pWin.__ecpMasterBoqSyncFloatingToolbar === 'function') {{
              pWin.__ecpMasterBoqSyncFloatingToolbar();
            }}
          }});
          ro.observe(bannerEl);
        }}
      }} catch (e) {{}}
    }}
    if (typeof pWin.__ecpMasterBoqSyncFloatingToolbar === 'function') {{
      pWin.__ecpMasterBoqSyncFloatingToolbar();
    }}
  }} catch (e) {{}}
}})();
</script>
</body>
</html>"""


def trigger_master_boq_save_success(play_audio: bool = True) -> None:
    """
    Unified post-save trigger for ALL templates (Core & Custom/Additional).
    Stores a fresh nonce and defers `rendered_at` until the overlay actually renders
    so slow Streamlit reruns never eat into the 2-second display window and CSS
    animations always replay cleanly on back-to-back saves.
    """
    if st is None:
        return
    st.session_state["boq_save_feedback"] = {
        "created_at": time.time(),
        "rendered_at": None,
        "nonce": uuid.uuid4().hex[:8],
        "play_audio": bool(play_audio),
    }


def _play_master_warn_beep() -> None:
    """Play a distinct two-tone descending warning beep via Web Audio API for incomplete fields."""
    if st is None:
        return
    try:
        from modules.iframe_helper import render_html_iframe
        ts_nonce = int(time.time() * 1000)
        render_html_iframe(
            f"""
            <script>
            // master-warn-beep-{ts_nonce}
            (function() {{
                try {{
                    const pWin = window.parent || window;
                    const AudioCtx = pWin.AudioContext || pWin.webkitAudioContext || window.AudioContext || window.webkitAudioContext;
                    if (!AudioCtx) return;
                    const ctx = new AudioCtx();
                    if (ctx.state === 'suspended') ctx.resume();
                    const now = ctx.currentTime;
                    const notes = [880.0, 620.0];
                    notes.forEach(function(freq, idx) {{
                        const osc = ctx.createOscillator();
                        const gain = ctx.createGain();
                        osc.type = 'triangle';
                        osc.frequency.setValueAtTime(freq, now + idx * 0.13);
                        gain.gain.setValueAtTime(0.0001, now + idx * 0.13);
                        gain.gain.linearRampToValueAtTime(0.24, now + idx * 0.13 + 0.015);
                        gain.gain.exponentialRampToValueAtTime(0.0001, now + idx * 0.13 + 0.16);
                        osc.connect(gain);
                        gain.connect(ctx.destination);
                        osc.start(now + idx * 0.13);
                        osc.stop(now + idx * 0.13 + 0.17);
                    }});
                }} catch (e) {{}}
            }})();
            </script>
            """,
            height=1,
            width=1,
        )
    except Exception:
        pass


def trigger_master_boq_warn_incomplete(play_audio: bool = True) -> None:
    """Trigger 2-second centered amber warning overlay + audio alert for incomplete rows."""
    if st is None:
        return
    st.session_state["boq_warn_feedback"] = {
        "created_at": time.time(),
        "rendered_at": None,
        "nonce": uuid.uuid4().hex[:8],
        "play_audio": bool(play_audio),
    }


def trigger_master_boq_upload_success(play_audio: bool = True) -> None:
    """
    Unified post-Excel-upload trigger showing the 2-second centered green
    confirmation overlay (`✅ تم الرفع بنجاح`) with the exact same safe
    `rendered_at` + unique `nonce` mechanism.
    """
    if st is None:
        return
    st.session_state["boq_upload_feedback"] = {
        "created_at": time.time(),
        "rendered_at": None,
        "nonce": uuid.uuid4().hex[:8],
        "play_audio": bool(play_audio),
    }


# ═══════════════════════════════════════════════════════════════════════════════
#  5B. CORE ITEMS CALCULATION GUIDE REFERENCE MODAL (STRUCTURAL & FINISHING)
# ═══════════════════════════════════════════════════════════════════════════════

CORE_CALC_RULE_NOTICE_TEXT: str = (
    "ℹ️ تنويه هندسي: البنود الأساسية للإنشاءات والتشطيبات يتم حساب كمياتها تلقائياً وفق معادلات "
    "برمجية ثابتة من المبرمج ولا يمكن التغيير في طريقة حسابها، ويمكنك مراجعة تفاصيل معادلة حساب "
    "كل بند بالضغط على زر (📘 طريقة حساب البنود الأساسية إنشاءات وتشطيبات) أعلى الجدول."
)


def _build_core_calc_rule_notice_html(margin_top: str = "10px", margin_bottom: str = "10px") -> str:
    return (
        f'<div dir="rtl" style="'
        f'direction: rtl; text-align: right; unicode-bidi: plaintext; '
        f'background-color: #eff6ff; border: 1px solid #bfdbfe; '
        f'border-right: 4px solid #2563eb; color: #1e3a8a; '
        f'padding: 10px 16px; border-radius: 8px; '
        f'font-size: 14px; font-weight: 600; line-height: 1.75; '
        f'margin-top: {margin_top}; margin-bottom: {margin_bottom};">'
        f'{_html.escape(CORE_CALC_RULE_NOTICE_TEXT)}'
        f'</div>'
    )


_CORE_CALC_GUIDE_BY_SLOT: Dict[str, Dict[str, str]] = {
    # ── Module 1: البنود الأساسية للإنشاءات (SA-1 .. SA-10) ──
    "SA-1": {
        "title": "أعمال الحفر الهندسي للقواعد في أي نوع تربة",
        "method": (
            "يحسب البرنامج الحجم (Volume - V) بمجموع المساحة (Area - A) لجميع القواعد المعتمدة "
            "(المنفصلة والمشتركة وقواعد الشدادات والشداد المائل) طبقاً لآخر أبعاد تصميمية، مع إضافة رفرفة "
            "الخرسانة العادية بمقدار 10 سم من كل جهة في الطول (Length - L) والعرض (Width - W) عند وجود "
            "خرسانة عادية، ثم الضرب في عمق الحفر (Foundation Depth - Df) المقاس من منسوب سطح الأرض "
            "الطبيعية (Natural Ground Level - NGL) حتى قاع التأسيس، ثم الضرب في معامل الزيادة (Quantity Factor)."
        ),
        "formula": "مجموع حاصل ضرب الطول المعدّل (Length - L) في العرض المعدّل (Width - W) في عمق الحفر (Depth - Df) في معامل الزيادة (Quantity Factor)",
    },
    "SA-2": {
        "title": "أعمال الردم بالرمل على طبقات (أسفل وأعلى سطح الأرض)",
        "method": (
            "يحسب البرنامج إجمالي الحجم (Volume - V) من جزأين: "
            "أولاً الردم أسفل سطح الأرض ويساوي إجمالي حجم الحفر (Volume - V) للقواعد وخنادق السملات مطروحاً منه "
            "حجم جميع الخرسانات المدفونة (القواعد المسلحة + العادية أسفل القواعد والسملات + السملات + رقاب الأعمدة). "
            "ثانياً الردم أعلى سطح الأرض ويساوي صافي المساحة (Net Area - A) للمبنى بعد خصم مسطح مباني قصة الرديم "
            "ومسطح قطاعات الأعمدة مضروباً في الارتفاع (Height - H) للردم أعلى سطح الأرض، ثم ضرب الإجمالي في معامل الزيادة (Quantity Factor)."
        ),
        "formula": "(حجم الحفر (Volume - V) − حجم الخرسانات المدفونة (Concrete Volume)) + (صافي المساحة (Net Area - A) × الارتفاع (Height - H)) × معامل الزيادة (Quantity Factor)",
    },
    "SA-3": {
        "title": "الخرسانة العادية أسفل القواعد المسلحة والسملات فقط",
        "method": (
            "حساب مكعب الخرسانة العادية (m³) أسفل القواعد المسلحة والسملات فقط، دون أي إضافات أخرى."
        ),
        "formula": "(حجم عادية القواعد (V1) + حجم عادية السملات (V2)) × معامل الزيادة (Quantity Factor)",
    },
    "SA-4": {
        "title": "الخرسانة العادية فوق الردم لكامل مسطح المبنى فقط",
        "method": (
            "حساب الخرسانة العادية فوق الردم لكامل مسطح المبنى فقط بدون الأرصفة الخارجية."
        ),
        "formula": "مسطح المبنى فقط (Building Footprint Area) × السُمك (Thickness - t) × معامل الزيادة (Quantity Factor)",
    },
    "SA-5": {
        "title": "الخرسانة العادية للأرصفة والمشايات الخارجية",
        "method": (
            "حساب الخرسانة العادية للأرصفة / المشايات الخارجية حول المبنى "
            "(مسطح شريط الأوفست الخارجي للرصيف × سمك الخرسانة العادية للرصيف)."
        ),
        "formula": "((المحيط الخارجي (P) × عرض الرصيف (W_offset)) + (4 × W_offset²)) × سمك الخرسانة العادية × معامل الزيادة (Quantity Factor)",
    },
    "SA-6": {
        "title": "الخرسانة المسلحة فوق الردم لكامل مسطح المبنى فقط",
        "method": (
            "حساب الخرسانة المسلحة فوق الردم لكامل مسطح المبنى فقط بدون الأرصفة الخارجية."
        ),
        "formula": "مسطح المبنى فقط (Building Footprint Area) × السُمك (Thickness - t) × معامل الزيادة (Quantity Factor)",
    },
    "SA-7": {
        "title": "الخرسانة المسلحة للأرصفة والمشايات الخارجية",
        "method": (
            "حساب الخرسانة المسلحة للأرصفة / المشايات الخارجية حول المبنى "
            "(مسطح شريط الأوفست الخارجي للرصيف × سمك الخرسانة المسلحة للرصيف)."
        ),
        "formula": "((المحيط الخارجي (P) × عرض الرصيف (W_offset)) + (4 × W_offset²)) × سمك الخرسانة المسلحة × معامل الزيادة (Quantity Factor)",
    },
    "SA-8": {
        "title": "الخرسانة المسلحة للقواعد والسملات والشدادات",
        "method": (
            "يحسب البرنامج الحجم (Volume - V) بمجموع حجوم الخرسانة المسلحة لجميع القواعد (المنفصلة والمشتركة وقواعد الشدادات "
            "وكمرات الشداد) بضرب الطول (Length - L) في العرض (Width - W) في السُمك (Thickness - t) لكل قاعدة، مضافاً إليه "
            "حجم السملات الأرضية محسوباً على الطول الصافي (Net Length - L) بين القواعد أو الأعمدة حسب منسوب السمل "
            "لمنع أي تداخل أو تكرار، ثم الضرب في معامل الزيادة (Quantity Factor)."
        ),
        "formula": "(مجموع حجوم القواعد (Footings Volume - V) + مجموع حجوم السملات بالطول الصافي (Ground Beams Volume - V)) × معامل الزيادة (Quantity Factor)",
    },
    "SA-9": {
        "title": "الخرسانة المسلحة للأسقف والكمرات",
        "method": (
            "حساب مكعب الخرسانة المسلحة للأسقف (m³) للدور الواحد مضروباً في عدد الأدوار."
        ),
        "formula": "((مساحة السقف (Area - A) × السُمك (Thickness - t)) + حجم الكمرات (Beams Volume - V)) × عدد الأدوار (Number of Floors) × معامل الزيادة (Quantity Factor)",
    },
    "SA-10": {
        "title": "الخرسانة المسلحة للأعمدة الإنشائية",
        "method": (
            "حساب مكعب الخرسانة المسلحة للأعمدة (m³) للدور الواحد مضروباً في عدد الأدوار (بنفس فلسفة حساب الأسقف في البند SA-9)."
        ),
        "formula": "مجموع (عرض القطاع (Width - b) × طول القطاع (Thickness - t)) × ارتفاع الدور الصافي (Clear Height - H) × عدد الأدوار (Number of Floors) × معامل الزيادة (Quantity Factor)",
    },
    "SA-11": {
        "title": "مباني الطوب الأسمنتي المصمت لقصية الرديم (تخانة 25 سم)",
        "method": (
            "يحسب البرنامج أولاً الحجم (Volume - V) لمباني قصية الرديم بضرب الطول الصافي (Net Length - L) بين أوجه الأعمدة "
            "في السُمك (Thickness - t) المعتمد (25 سم) في الارتفاع (Height - H) التلقائي حسب منسوب السمل، ثم يُقسم الحجم "
            "على حجم الطوبة الواحدة شاملة لحام المونة لإخراج العدد (Count / No.) الإجمالي للطوب مضروباً في معامل الزيادة (Quantity Factor)."
        ),
        "formula": "(الطول الصافي (Net Length - L) × السُمك (Thickness - t) × الارتفاع (Height - H)) ÷ حجم الطوبة بالمونة (Brick Volume) × معامل الزيادة (Quantity Factor)",
    },
    "SA-12": {
        "title": "عزل الرطوبة بالبيتومين للقواعد المسلحة والسملات وطوب قصية الرديم",
        "method": (
            "يحسب البرنامج إجمالي المساحة (Area - A) المعزولة بجمع أربعة أسطح ملامسة للتربة: "
            "(1) جوانب القواعد المسلحة (المحيط (Perimeter - P) × السُمك (Thickness - t))، "
            "(2) السطح العلوي للقواعد المسلحة (Area - A)، "
            "(3) جوانب السملات المسلحة من الاتجاهين (2 × الطول الصافي (Net Length - L) × الارتفاع (Height - H))، "
            "(4) جوانب طوب قصية الرديم من الاتجاهين (2 × الطول الصافي (Net Length - L) × الارتفاع (Height - H))، "
            "ثم الضرب في معامل الزيادة (Quantity Factor)."
        ),
        "formula": "(جوانب وسطح القواعد (Area - A1) + جوانب السملات (Area - A2) + جوانب قصية الرديم من الوجهين (Area - A3)) × معامل الزيادة (Quantity Factor)",
    },
    # ── Module 15: البنود الأساسية للتشطيبات (FA-1 .. FA-22) ──
    "FA-1": {
        "title": "مباني طوب أحمر تخانة نصف طوبة (12 سم)",
        "method": (
            "حساب مباني الطوب الأحمر بسمك 12 سم (نصف طوبة) بالمتر المسطح (m²) = صافي مسطح الحوائط "
            "(الطول × الارتفاع مخصوماً منه الفتحات) ولا يُضرب في سمك الحائط، مضافاً إليها مسطح دروة السطح "
            "عند اختيار الدروة نصف طوبة، ثم الضرب في معامل الزيادة (Quantity Factor)."
        ),
        "formula": "(مجموع (الطول (L) × الارتفاع (H) − خصم الفتحات) + مساحة الدروة إن وجدت) × معامل الزيادة (Quantity Factor)",
    },
    "FA-2": {
        "title": "مباني طوب أحمر تخانة طوبة كاملة (25 سم)",
        "method": (
            "حساب حجم مباني الطوب الأحمر بسمك 25 سم (طوبة كاملة) بالمتر المكعب (m³) = صافي مسطح الحوائط × 0.25 م، "
            "مضافاً إليه حجم دروة السطح عند اختيار الدروة طوبة كاملة، ثم الضرب في معامل الزيادة (Quantity Factor)."
        ),
        "formula": "(صافي مساحة حوائط 25 سم (Net Area) × 0.25 م + حجم الدروة إن وجدت) × معامل الزيادة (Quantity Factor)",
    },
    "FA-3": {
        "title": "البياض والمحارة الداخلية للأسقف",
        "method": (
            "حساب المحارة الداخلية للأسقف بالمتر المسطح (m²) = صافي مسطح الأسقف الداخلية للغرف والفراغات "
            "(مسطح المبنى مخصوماً منه مساحة المناور المعتمدة)، ثم الضرب في معامل الزيادة (Quantity Factor)."
        ),
        "formula": "(مسطح المبنى (Building Area) − مساحة المناور (Lightwells Area)) × معامل الزيادة (Quantity Factor)",
    },
    "FA-4": {
        "title": "الدهانات الداخلية للأسقف",
        "method": (
            "حساب الدهانات الداخلية للأسقف بالمتر المسطح (m²) = صافي مسطح الأسقف الداخلية المدهونة "
            "(مطابق لصافي مسطح المحارة الداخلية للأسقف في البند FA-3)، ثم الضرب في معامل الزيادة (Quantity Factor)."
        ),
        "formula": "(مسطح المبنى (Building Area) − مساحة المناور (Lightwells Area)) × معامل الزيادة (Quantity Factor)",
    },
    "FA-5": {
        "title": "البياض والمحارة الداخلية للحوائط",
        "method": (
            "حساب المحارة الداخلية للحوائط بالمتر المسطح (m²) = صافي مسطح الحوائط الداخلية "
            "(مخصوماً منه فتحات الأبواب والشبابيك وحوائط السيراميك)، ثم الضرب في معامل الزيادة (Quantity Factor)."
        ),
        "formula": "(مسطح أوجه الحوائط الداخلية − خصم الفتحات − حوائط السيراميك) × معامل الزيادة (Quantity Factor)",
    },
    "FA-6": {
        "title": "الدهانات الداخلية للحوائط",
        "method": (
            "حساب الدهانات الداخلية للحوائط بالمتر المسطح (m²) = صافي مسطح الحوائط الداخلية المدهونة "
            "(مطابق لصافي مسطح محارة الحوائط الداخلية في البند FA-5)، ثم الضرب في معامل الزيادة (Quantity Factor)."
        ),
        "formula": "صافي مسطح محارة الحوائط الداخلية (FA-5) × معامل الزيادة (Quantity Factor)",
    },
    "FA-7": {
        "title": "البياض والمحارة الخارجية للواجهات والدروة من الجانبين",
        "method": (
            "حساب المحارة الخارجية للواجهات بالمتر المسطح (m²) = صافي مسطح الواجهات الخارجية + محارة ذروة السطح "
            "من الداخل ومن الخارج معاً (مخصوماً منه فتحات الواجهات)، ثم الضرب في معامل الزيادة (Quantity Factor)."
        ),
        "formula": "(المحيط الخارجي (P) × (ارتفاع الدور (H) + 2 × ارتفاع الذروة) − خصم الفتحات) × معامل الزيادة (Quantity Factor)",
    },
    "FA-8": {
        "title": "الدهانات الخارجية للواجهات والدروة من الجانبين",
        "method": (
            "حساب الدهانات الخارجية للواجهات بالمتر المسطح (m²) = نفس مسطح المحارة الخارجية في البند FA-7 "
            "شاملاً الواجهات الخارجية ودهان ذروة السطح من الداخل ومن الخارج، ثم الضرب في معامل الزيادة (Quantity Factor)."
        ),
        "formula": "صافي مسطح المحارة الخارجية للواجهات والذروة (FA-7) × معامل الزيادة (Quantity Factor)",
    },
    "FA-9": {
        "title": "سيراميك الأرضيات العام للوحدة",
        "method": (
            "حساب سيراميك أرضيات الغرف والصالات بالمتر المسطح (m²) = إجمالي المسطح الداخلي لأرضيات المبنى "
            "مخصوماً منه مسطح المناور وأرضيات الحمامات (FA-10) وأرضيات المطابخ (FA-11)، ثم الضرب في معامل الزيادة (Quantity Factor)."
        ),
        "formula": "(مسطح المبنى − مساحة المناور − أرضيات الحمامات (FA-10) − أرضيات المطابخ (FA-11)) × معامل الزيادة (Quantity Factor)",
    },
    "FA-10": {
        "title": "سيراميك أرضيات الحمامات",
        "method": (
            "حساب سيراميك أرضيات الحمامات فقط بالمتر المسطح (m²) = مجموع (الطول × العرض) لجميع الحمامات المعتمدة "
            "في المسقط الأفقي، ثم الضرب في معامل الزيادة (Quantity Factor)."
        ),
        "formula": "مجموع (الطول (L) × العرض (W)) لجميع الحمامات المعتمدة × معامل الزيادة (Quantity Factor)",
    },
    "FA-11": {
        "title": "سيراميك أرضيات المطابخ",
        "method": (
            "حساب سيراميك أرضيات المطابخ فقط بالمتر المسطح (m²) = مجموع (الطول × العرض) لجميع المطابخ المعتمدة "
            "في المسقط الأفقي، ثم الضرب في معامل الزيادة (Quantity Factor)."
        ),
        "formula": "مجموع (الطول (L) × العرض (W)) لجميع المطابخ المعتمدة × معامل الزيادة (Quantity Factor)",
    },
    "FA-12": {
        "title": "سيراميك حوائط الحمامات",
        "method": (
            "حساب سيراميك حوائط الحمامات فقط بالمتر المسطح (m²) = صافي مسطح حوائط الحمامات بارتفاع السيراميك "
            "مخصوماً منه الفتحات، ثم الضرب في معامل الزيادة (Quantity Factor)."
        ),
        "formula": "مجموع ((محيط الحمام (P) × ارتفاع السيراميك (H)) − خصم الفتحات) × معامل الزيادة (Quantity Factor)",
    },
    "FA-13": {
        "title": "سيراميك حوائط المطابخ",
        "method": (
            "حساب سيراميك حوائط المطابخ فقط بالمتر المسطح (m²) = صافي مسطح حوائط المطابخ بارتفاع السيراميك "
            "مخصوماً منه الفتحات، ثم الضرب في معامل الزيادة (Quantity Factor)."
        ),
        "formula": "مجموع ((محيط المطبخ (P) × ارتفاع السيراميك (H)) − خصم الفتحات) × معامل الزيادة (Quantity Factor)",
    },
    "FA-14": {
        "title": "بلاط الإنترلوك للمشايات الخارجية",
        "method": (
            "حساب بلاط الإنترلوك للمشايات الخارجية حول المبنى بالمتر المسطح (m²) = مسطح شريط الأوفست الخارجي "
            "(Offset) حول محيط المبنى بعرض الرصيف المُدخل (يُساوي صفراً عند عدم وجود رصيف)، ثم الضرب في معامل الزيادة (Quantity Factor)."
        ),
        "formula": "((المحيط الخارجي للمبنى (P) × عرض الرصيف (W_offset)) + (4 × W_offset²)) × معامل الزيادة (Quantity Factor)",
    },
    "FA-15": {
        "title": "البردورة الخارجية للمشايات",
        "method": (
            "حساب البردورة الخارجية للمشايات بالمتر الطولي (L.M / m.l) = المحيط الخارجي للمبنى بعد عمل الأوفست الخارجي "
            "(Offset) بعرض الرصيف (يُساوي صفراً عند عدم وجود رصيف)، ثم الضرب في معامل الزيادة (Quantity Factor)."
        ),
        "formula": "(المحيط الخارجي للمبنى (P) + 8 × عرض الرصيف (W_offset)) × معامل الزيادة (Quantity Factor)",
    },
    "FA-16": {
        "title": "العزل المائي البيتوميني للسطح",
        "method": (
            "حساب العزل المائي البيتوميني للسطح بالمتر المسطح (m²) = إجمالي مسطح سطح المبنى بالكامل "
            "مخصوماً منه مساحة المناور، ثم الضرب في معامل الزيادة (Quantity Factor)."
        ),
        "formula": "(إجمالي مسطح سطح المبنى (Building Footprint Area) − مساحة المناور (Lightwells Area)) × معامل الزيادة (Quantity Factor)",
    },
    "FA-17": {
        "title": "ألواح العزل الحراري للسطح",
        "method": (
            "حساب ألواح العزل الحراري للسطح بالمتر المسطح (m²) = إجمالي مسطح سطح المبنى بالكامل "
            "مخصوماً منه مساحة المناور (مطابق للبند FA-16)، ثم الضرب في معامل الزيادة (Quantity Factor)."
        ),
        "formula": "(إجمالي مسطح سطح المبنى − مساحة المناور) [مطابق للبند FA-16] × معامل الزيادة (Quantity Factor)",
    },
    "FA-18": {
        "title": "خرسانة الميول / الخرسانة العادية للسطح",
        "method": (
            "حساب خرسانة الميول / الخرسانة العادية للسطح بالمتر المسطح (m²) = إجمالي مسطح سطح المبنى بالكامل "
            "مخصوماً منه مساحة المناور (مطابق للبندين FA-16 و FA-17)، ثم الضرب في معامل الزيادة (Quantity Factor)."
        ),
        "formula": "(إجمالي مسطح سطح المبنى − مساحة المناور) [مطابق للبندين FA-16 و FA-17] × معامل الزيادة (Quantity Factor)",
    },
    "FA-19": {
        "title": "بلاط الموزايكو للسطح",
        "method": (
            "حساب بلاط الموزايكو / السطح بالمتر المسطح (m²) = إجمالي مسطح سطح المبنى بالكامل "
            "مخصوماً منه مساحة المناور (مطابق للبنود FA-16 حتى FA-18)، ثم الضرب في معامل الزيادة (Quantity Factor)."
        ),
        "formula": "(إجمالي مسطح سطح المبنى − مساحة المناور) [مطابق للبنود FA-16 حتى FA-18] × معامل الزيادة (Quantity Factor)",
    },
    "FA-20": {
        "title": "شبابيك الألومنيوم",
        "method": (
            "حساب شبابيك الألومنيوم بالمتر المسطح (m²) = إجمالي مجموع مسطحات جميع الشبابيك في المبنى "
            "(العرض × الارتفاع × العدد)، ثم الضرب في معامل الزيادة (Quantity Factor)."
        ),
        "formula": "مجموع (عرض الشباك (W) × ارتفاع الشباك (H) × العدد) لجميع الشبابيك × معامل الزيادة (Quantity Factor)",
    },
    "FA-21": {
        "title": "أبواب الحمامات والمطابخ الخشبية",
        "method": (
            "حساب أبواب الحمامات والمطابخ بالعدد (No.) = عدد جميع الأبواب التي يبلغ عرضها 0.80 م أو أقل "
            "(العرض <= 0.80 م)، ثم الضرب في معامل الزيادة (Quantity Factor)."
        ),
        "formula": "إجمالي عدد الأبواب ذات العرض (W <= 0.80 م) × معامل الزيادة (Quantity Factor)",
    },
    "FA-22": {
        "title": "أبواب الغرف الخشبية",
        "method": (
            "حساب أبواب الغرف بالعدد (No.) = عدد جميع الأبواب التي يزيد عرضها عن 0.80 م "
            "(العرض > 0.80 م)، ثم الضرب في معامل الزيادة (Quantity Factor)."
        ),
        "formula": "إجمالي عدد الأبواب ذات العرض (W > 0.80 م) × معامل الزيادة (Quantity Factor)",
    },
}


def _resolve_core_slot_code(item: Dict[str, Any]) -> Optional[str]:
    """Map a Master BOQ item (`formula_key` / `code` / `item_type`) to its deterministic `SA-#` or `FA-#` slot if applicable."""
    fk = str(item.get("formula_key") or "").strip()
    if fk and fk in FORMULA_KEY_TO_SLOT:
        fk_slot = FORMULA_KEY_TO_SLOT[fk]
        if fk_slot in _CORE_CALC_GUIDE_BY_SLOT:
            return fk_slot
    code_raw = str(item.get("code") or "").strip()
    code_u = code_raw.upper()
    if code_u in _CORE_CALC_GUIDE_BY_SLOT:
        return code_u
    m_sa = re.match(r"^(?:SA|STR)-0*(\d+)$", code_u)
    if m_sa:
        idx = int(m_sa.group(1))
        if 1 <= idx <= 12:
            return f"SA-{idx}"
    m_fa = re.match(r"^(?:FA|FIN)-0*(\d+)$", code_u)
    if m_fa:
        idx = int(m_fa.group(1))
        if 1 <= idx <= 22:
            return f"FA-{idx}"
    if code_raw.isdigit():
        idx = int(code_raw)
        if 1 <= idx <= 12:
            return f"SA-{idx}"
        if 13 <= idx <= 34:
            return f"FA-{idx - 12}"
    return None


def get_core_item_calc_explanation(item: Dict[str, Any], slot_hint: Optional[str] = None) -> Dict[str, str]:
    """
    Return the Arabic RTL engineering calculation guide (`title`, `method`, `formula`) for any
    core structural (`أساسي إنشاءات`) or core finishing (`أساسي تشطيبات`) item, with extensible
    keyword matching and unit-based fallback for newly added core items.
    """
    slot = slot_hint or _resolve_core_slot_code(item)
    if slot and slot in _CORE_CALC_GUIDE_BY_SLOT:
        return _CORE_CALC_GUIDE_BY_SLOT[slot]

    cat = str(item.get("category") or "").strip()
    desc = str(item.get("description") or "").strip()
    unit = normalize_standard_unit(item.get("unit"), allow_empty=True) or str(item.get("unit") or "").strip()
    hay = f"{cat} {desc}".lower()

    # Extensible keyword matching for newly added core items
    if any(k in hay for k in ("حديد", "تسليح", "rebar", "steel", "reinforcement")):
        return {
            "title": cat or "أعمال حديد التسليح",
            "method": (
                "يحسب البرنامج كمية حديد التسليح بالوزن بضرب العدد (Count / No.) للأسياخ في الطول (Length - L) "
                "لكل سيخ في وزن المتر الطولي (Unit Weight - kg/m) حسب القطر المعتمد (Diameter - Ø)، ثم التحويل "
                "للوحدة المطلوبة والضرب في معامل الزيادة (Quantity Factor)."
            ),
            "formula": "العدد (Count / No.) × طول السيخ (Length - L) × وزن المتر الطولي (Unit Weight - kg/m) × معامل الزيادة (Quantity Factor)",
        }
    if any(k in hay for k in ("hdpe", "عزل", "بيتومين", "waterproof", "bitumen", "membrane", "insumat")):
        return {
            "title": cat or "أعمال العزل والحماية",
            "method": (
                "يحسب البرنامج المساحة (Area - A) المعزولة بجمع مسطحات الأسطح أو الجوانب الملامسة (الطول (Length - L) "
                "× العرض (Width - W) أو المحيط (Perimeter - P) × الارتفاع (Height - H)) بعد خصم الفتحات (Openings Deduction) "
                "إن وُجدت، ثم الضرب في معامل الزيادة (Quantity Factor)."
            ),
            "formula": "(إجمالي المساحة المعزولة (Area - A) − خصم الفتحات (Openings Deduction)) × معامل الزيادة (Quantity Factor)",
        }
    if any(k in hay for k in ("حفر", "excavat")):
        return _CORE_CALC_GUIDE_BY_SLOT["SA-1"]
    if any(k in hay for k in ("ردم", "backfill", "fill")):
        return _CORE_CALC_GUIDE_BY_SLOT["SA-2"]
    if any(k in hay for k in ("محارة", "بياض", "plaster", "render")):
        return _CORE_CALC_GUIDE_BY_SLOT["FA-5"]
    if any(k in hay for k in ("دهان", "paint", "grivyato")):
        return _CORE_CALC_GUIDE_BY_SLOT["FA-6"]
    if any(k in hay for k in ("سيراميك", "بلاط", "ceramic", "tile")):
        return _CORE_CALC_GUIDE_BY_SLOT["FA-9"]
    if any(k in hay for k in ("مباني", "طوب", "brick", "block", "masonry")):
        return _CORE_CALC_GUIDE_BY_SLOT["FA-2" if unit == "m³" else "FA-1"]

    # Clean automatic fallback driven by standardized unit
    if unit == "m³":
        return {
            "title": cat or "بند أساسي بالحجم",
            "method": (
                "يحسب البرنامج كمية هذا البند الأساسي بالحجم (Volume - V) تلقائياً من الأبعاد الهندسية المعتمدة "
                "بضرب الطول (Length - L) في العرض (Width - W) في الارتفاع أو السُمك (Height / Thickness - H / t) "
                "ثم الضرب في معامل الزيادة (Quantity Factor)."
            ),
            "formula": "الطول (Length - L) × العرض (Width - W) × الارتفاع أو السُمك (Height / Thickness - H / t) × معامل الزيادة (Quantity Factor)",
        }
    if unit == "m²":
        return {
            "title": cat or "بند أساسي بالمسطح",
            "method": (
                "يحسب البرنامج كمية هذا البند الأساسي بالمساحة (Area - A) تلقائياً من المسقط الهندسي بضرب "
                "الطول (Length - L) في العرض أو الارتفاع (Width / Height - W / H) بعد خصم الفتحات (Openings Deduction) "
                "إن وُجدت، ثم الضرب في معامل الزيادة (Quantity Factor)."
            ),
            "formula": "(الطول (Length - L) × العرض أو الارتفاع (Width / Height - W / H) − خصم الفتحات (Openings Deduction)) × معامل الزيادة (Quantity Factor)",
        }
    if unit == "L.M":
        return {
            "title": cat or "بند أساسي بالمتر الطولي",
            "method": (
                "يحسب البرنامج كمية هذا البند الأساسي بقياس الطول (Length - L) أو المحيط (Perimeter - P) الإجمالي "
                "للعنصر مباشرة من الأبعاد المعتمدة بالمسقط، ثم الضرب في معامل الزيادة (Quantity Factor)."
            ),
            "formula": "مجموع الأطوال أو المحيط (Length / Perimeter - L / P) × معامل الزيادة (Quantity Factor)",
        }
    if unit == "No.":
        return {
            "title": cat or "بند أساسي بالعدد",
            "method": (
                "يحسب البرنامج كمية هذا البند الأساسي بحصر العدد (Count / No.) الإجمالي للعناصر النشطة المعتمدة "
                "على اللوحات والرسومات التصميمية، ثم الضرب في معامل الزيادة (Quantity Factor)."
            ),
            "formula": "العدد الإجمالي للعناصر المعتمدة (Count / No.) × معامل الزيادة (Quantity Factor)",
        }
    if unit == "KG":
        return {
            "title": cat or "بند أساسي بالوزن (كجم)",
            "method": (
                "يحسب البرنامج كمية هذا البند الأساسي بالوزن (Weight - KG) بضرب الأبعاد أو الأطوال المعتمدة "
                "في الوزن النوعي أو وزن المتر الطولي المعتمد، ثم الضرب في معامل الزيادة (Quantity Factor)."
            ),
            "formula": "الوزن الصافي المحسوب (Net Weight - KG) × معامل الزيادة (Quantity Factor)",
        }
    return {
        "title": cat or "بند أساسي مقطوعية",
        "method": (
            "يحسب البرنامج هذا البند الأساسي ككمية مقطوعية (Lump Sum - Lot) أو وفق المدخلات الهندسية الثابتة "
            "المعتمدة في محرك الحساب الخاص بالموديول، مضروباً في معامل الزيادة (Quantity Factor)."
        ),
        "formula": "الكمية المقطوعية المعتمدة (Lump Sum - Lot) × معامل الزيادة (Quantity Factor)",
    }


def _build_core_calc_guide_cards_html(core_items: List[Dict[str, Any]]) -> str:
    """Render scannable, strictly RTL HTML cards separated by prominent horizontal dividers."""
    if not core_items:
        return (
            '<div dir="rtl" style="direction:rtl;text-align:right;padding:18px;border-radius:10px;'
            'background:#1e293b;color:#cbd5e1;font-weight:700;">'
            'لا توجد بنود أساسية مطابقة للتصفية الحالية في المخزن المركزي.'
            '</div>'
        )

    cards: List[str] = []
    total = len(core_items)
    for idx, it in enumerate(core_items, start=1):
        code_txt = _html.escape(str(it.get("code") or str(idx)).strip())
        itype_raw = str(it.get("item_type") or "").strip()
        itype_txt = _html.escape(itype_raw)
        cat_txt = _html.escape(str(it.get("category") or "—").strip())
        desc_txt = _html.escape(str(it.get("description") or "—").strip())
        unit_raw = normalize_standard_unit(it.get("unit"), allow_empty=True) or str(it.get("unit") or "—").strip()
        unit_txt = _html.escape(unit_raw)

        guide = get_core_item_calc_explanation(it)
        itype_disp = _html.escape(itype_raw.replace("أساسي ", "أساسي - ", 1) if itype_raw.startswith("أساسي ") else itype_raw)
        try:
            _pv = float(it.get("unit_price") or 0.0)
            price_txt = f"{_pv:,.2f}".rstrip("0").rstrip(".") if _pv else "—"
        except Exception:
            price_txt = "—"
        method_txt = _html.escape(str(guide.get("method") or ""))
        formula_txt = _html.escape(str(guide.get("formula") or ""))

        is_str = itype_raw == ITEM_TYPE_CORE_STR
        badge_bg = "rgba(37, 99, 235, 0.22)" if is_str else "rgba(5, 150, 105, 0.22)"
        badge_bd = "#3b82f6" if is_str else "#10b981"
        badge_fg = "#93c5fd" if is_str else "#6ee7b7"

        card_html = (
            f'<div dir="rtl" style="'
            f'direction: rtl; text-align: right; unicode-bidi: plaintext; '
            f'background: rgba(15, 23, 42, 0.78); border: 1px solid rgba(148, 163, 184, 0.28); '
            f'border-right: 4px solid {badge_bd}; border-radius: 10px; '
            f'padding: 14px 16px; color: #f8fafc; line-height: 1.8;">'
            f'  <div style="display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:8px;margin-bottom:8px;">'
            f'    <div style="display:flex;align-items:center;flex-wrap:wrap;gap:6px;">'
            f'      <span style="padding:2px 10px;border-radius:6px;background:#1e293b;border:1px solid #fb923c;color:#fed7aa;font-weight:900;font-size:0.84rem;">كود البند: ({code_txt})</span>'
            f'      <span style="padding:2px 10px;border-radius:999px;background:{badge_bg};border:1px solid {badge_bd};color:{badge_fg};font-weight:800;font-size:0.82rem;">{itype_disp}</span>'
            f'      <span dir="ltr" style="direction:ltr;text-align:left;unicode-bidi:isolate;padding:2px 10px;border-radius:6px;background:rgba(245,158,11,0.16);border:1px solid rgba(251,191,36,0.45);color:#fde68a;font-weight:800;font-size:0.9rem;"><span dir="rtl" style="color:#fbbf24;">اسم البند:</span> {cat_txt}</span>'
            f'    </div>'
            f'    <div style="display:flex;align-items:center;flex-wrap:wrap;gap:6px;">'
            f'      <span style="padding:2px 10px;border-radius:6px;background:rgba(56,189,248,0.16);border:1px solid rgba(56,189,248,0.45);color:#7dd3fc;font-weight:900;font-size:0.84rem;">الوحدة: ({unit_txt})</span>'
            f'      <span style="padding:2px 10px;border-radius:6px;background:rgba(16,185,129,0.16);border:1px solid rgba(52,211,153,0.45);color:#6ee7b7;font-weight:900;font-size:0.84rem;">فئة السعر: {price_txt}</span>'
            f'    </div>'
            f'  </div>'
            f'  <div style="font-size:0.84rem;color:#cbd5e1;background:rgba(30,41,59,0.72);border:1px solid rgba(148,163,184,0.22);border-radius:6px;padding:7px 10px;margin-bottom:10px;direction:rtl;text-align:right;unicode-bidi:plaintext;">'
            f'    <b style="color:#94a3b8;">توصيف البند الهندسي:</b> ({desc_txt})'
            f'  </div>'
            f'  <div style="font-size:0.92rem;color:#f1f5f9;margin-bottom:8px;direction:rtl;text-align:right;unicode-bidi:plaintext;">'
            f'    <b style="color:#38bdf8;">📐 طريقة الحساب البرمجية:</b> {method_txt}'
            f'  </div>'
            f'  <div style="font-size:0.86rem;font-weight:700;color:#bbf7d0;background:rgba(6,78,59,0.38);border:1px solid rgba(52,211,153,0.40);border-radius:6px;padding:7px 11px;direction:rtl;text-align:right;unicode-bidi:plaintext;">'
            f'    <b style="color:#34d399;">🧮 المعادلة الهندسية:</b> {formula_txt}'
            f'  </div>'
            f'</div>'
        )
        cards.append(card_html)
        if idx < total:
            cards.append('<hr style="border: 0; border-top: 2px solid #cbd5e1; margin: 18px 0;">')

    return "".join(cards)


def _render_core_calc_guide_dialog_body(module_key: str) -> None:
    """Body of the centered reference modal showing core structural & finishing calculation methods."""
    if st is None:
        return
    # Pinned header notice inside the modal
    st.markdown(_build_core_calc_rule_notice_html(margin_top="0px", margin_bottom="12px"), unsafe_allow_html=True)

    all_items = _get_core_master_items()
    core_items = [
        it for it in all_items
        if str(it.get("item_type") or "").strip() in (ITEM_TYPE_CORE_STR, ITEM_TYPE_CORE_FIN)
    ]
    str_cnt = sum(1 for it in core_items if str(it.get("item_type") or "").strip() == ITEM_TYPE_CORE_STR)
    fin_cnt = sum(1 for it in core_items if str(it.get("item_type") or "").strip() == ITEM_TYPE_CORE_FIN)

    opt_all = f"الكل ({len(core_items)})"
    opt_str = f"{ITEM_TYPE_CORE_STR} ({str_cnt})"
    opt_fin = f"{ITEM_TYPE_CORE_FIN} ({fin_cnt})"

    chosen_filter = st.radio(
        "تصفية البنود الأساسية:",
        options=[opt_all, opt_str, opt_fin],
        horizontal=True,
        key=f"_{module_key}_core_calc_guide_modal_filter",
        label_visibility="collapsed",
    )
    if chosen_filter == opt_str:
        visible_items = [it for it in core_items if str(it.get("item_type") or "").strip() == ITEM_TYPE_CORE_STR]
    elif chosen_filter == opt_fin:
        visible_items = [it for it in core_items if str(it.get("item_type") or "").strip() == ITEM_TYPE_CORE_FIN]
    else:
        visible_items = core_items

    st.markdown(
        f'<div style="max-height:58vh;overflow-y:auto;padding-left:6px;">'
        f'{_build_core_calc_guide_cards_html(visible_items)}'
        f'</div>',
        unsafe_allow_html=True,
    )

    st.markdown("<div style='margin-top:14px;'></div>", unsafe_allow_html=True)
    if st.button(
        "إغلاق",
        key=f"_{module_key}_btn_close_core_calc_guide_modal",
        type="primary",
        use_container_width=True,
    ):
        st.session_state[f"_{module_key}_keep_master_expander_open"] = True
        st.rerun()


if st is not None and hasattr(st, "dialog"):
    @st.dialog("📘 طريقة حساب البنود الأساسية إنشاءات وتشطيبات", width="large")
    def _open_core_calc_guide_dialog(module_key: str) -> None:
        _render_core_calc_guide_dialog_body(module_key)
else:
    def _open_core_calc_guide_dialog(module_key: str) -> None:
        _render_core_calc_guide_dialog_body(module_key)


IMPORTANT_NOTICE_MODAL_TEXT: str = (
    "البنود الأساسية للإنشاءات والتشطيبات يتم حساب كمياتها تلقائياً وفق معادلات برمجية ثابتة "
    "من المبرمج ولا يمكن التغيير في طريقة حسابها، ويمكنك مراجعة تفاصيل معادلة حساب كل بند "
    "بالضغط على زر (📘 طريقة حساب البنود الأساسية إنشاءات وتشطيبات)."
)


def _render_important_notice_dialog_body(module_key: str) -> None:
    """Centered modal displaying the fixed programmed calculation rule notice in warm amber/ivory styling."""
    if st is None:
        return
    close_btn_key = f"_{module_key}_btn_close_important_notice_modal"
    st.markdown(
        f"""
        <style>
        div[role="dialog"]:has(div[class*="st-key-{close_btn_key}"]) {{
          background: linear-gradient(180deg, #fffdf5 0%, #fef9e7 100%) !important;
          border: 2px solid #d97706 !important;
          border-radius: 14px !important;
        }}
        div[role="dialog"]:has(div[class*="st-key-{close_btn_key}"]) header,
        div[role="dialog"]:has(div[class*="st-key-{close_btn_key}"]) [data-testid="stDialogHeader"],
        div[role="dialog"]:has(div[class*="st-key-{close_btn_key}"]) h1,
        div[role="dialog"]:has(div[class*="st-key-{close_btn_key}"]) h2,
        div[role="dialog"]:has(div[class*="st-key-{close_btn_key}"]) h3 {{
          color: #92400e !important;
          font-weight: 800 !important;
        }}
        div[class*="st-key-{close_btn_key}"] button {{
          background-color: #dc3545 !important;
          color: #ffffff !important;
          border: 2px solid #b02a37 !important;
          border-radius: 8px !important;
          font-weight: 800 !important;
          font-size: 15px !important;
        }}
        div[class*="st-key-{close_btn_key}"] button p,
        div[class*="st-key-{close_btn_key}"] button span {{
          color: #ffffff !important;
          font-weight: 800 !important;
        }}
        div[class*="st-key-{close_btn_key}"] button:hover {{
          background-color: #c82333 !important;
          border-color: #a71d2a !important;
        }}
        </style>
        <div dir="rtl" style="
            direction: rtl;
            text-align: right;
            unicode-bidi: plaintext;
            background: linear-gradient(135deg, #fffbeb 0%, #fef3c7 100%);
            border: 2px solid #d97706;
            border-right: 6px solid #b45309;
            border-radius: 12px;
            padding: 18px 22px;
            margin: 8px 0 16px 0;
            box-shadow: 0 6px 18px rgba(180, 83, 9, 0.14);
        ">
            <div style="
                color: #92400e;
                font-size: 18px;
                font-weight: 800;
                margin-bottom: 10px;
                display: flex;
                align-items: center;
                gap: 8px;
            ">
                <span>⚠️</span>
                <span>قاعدة احتساب البنود الأساسية في المخزن المركزي</span>
            </div>
            <p style="
                color: #451a03;
                font-size: 16px;
                font-weight: 600;
                line-height: 1.85;
                margin: 0;
            ">
                البنود الأساسية للإنشاءات والتشطيبات يتم حساب كمياتها تلقائياً وفق
                <span style="color: #1e3a8a; font-weight: 800;">معادلات برمجية ثابتة من المبرمج</span>
                ولا يمكن التغيير في طريقة حسابها، ويمكنك مراجعة تفاصيل معادلة حساب كل بند بالضغط على زر
                <span style="
                    background-color: #dbeafe;
                    color: #1e40af;
                    padding: 2px 8px;
                    border-radius: 6px;
                    font-weight: 800;
                ">(📘 طريقة حساب البنود الأساسية إنشاءات وتشطيبات)</span>.
            </p>
        </div>
        """,
        unsafe_allow_html=True,
    )
    if st.button(
        "إغلاق",
        key=close_btn_key,
        type="primary",
        use_container_width=True,
    ):
        st.session_state[f"_{module_key}_keep_master_expander_open"] = True
        st.rerun()


if st is not None and hasattr(st, "dialog"):
    @st.dialog("ℹ️ تنويه هام")
    def _open_important_notice_dialog(module_key: str) -> None:
        _render_important_notice_dialog_body(module_key)
else:
    def _open_important_notice_dialog(module_key: str) -> None:
        _render_important_notice_dialog_body(module_key)


def _render_delete_additional_item_dialog_body(
    module_key: str,
    keep_open_key: str,
    default_category_hint: str = "",
) -> None:
    """Centered RTL confirmation dialog for deleting a single additional item (`SM-#` or `FM-#`)."""
    if st is None:
        return
    pending = st.session_state.get("master_boq_pending_delete_item")
    if not isinstance(pending, dict) or not pending.get("code"):
        st.session_state["master_boq_pending_delete_item"] = None
        st.rerun()
        return

    code_u = re.sub(r"\s+", " ", str(pending.get("code") or "")).strip().upper()
    item_type_s = str(pending.get("type") or "").strip() or (ITEM_TYPE_ADD_STR if code_u.startswith("SM-") else ITEM_TYPE_ADD_FIN)
    desc_s = str(pending.get("desc") or "").strip() or "— (بدون توصيف)"
    desc_clip = (desc_s[:260] + "...") if len(desc_s) > 260 else desc_s

    confirm_key = f"_{module_key}_btn_confirm_delete_add_item"
    cancel_key = f"_{module_key}_btn_cancel_delete_add_item"

    st.markdown(
        f"""
        <style>
        div[class*="st-key-{confirm_key}"] button {{
          background: linear-gradient(135deg, #dc2626 0%, #b91c1c 100%) !important;
          color: #ffffff !important;
          border: 2px solid #fca5a5 !important;
          border-radius: 9px !important;
          font-weight: 900 !important;
          font-size: 15px !important;
          min-height: 42px !important;
          box-shadow: 0 4px 14px rgba(220, 38, 38, 0.42) !important;
        }}
        div[class*="st-key-{confirm_key}"] button *,
        div[class*="st-key-{confirm_key}"] button p,
        div[class*="st-key-{confirm_key}"] button span {{
          color: #ffffff !important;
          font-weight: 900 !important;
        }}
        div[class*="st-key-{cancel_key}"] button {{
          background: #1e293b !important;
          color: #f8fafc !important;
          border: 1.5px solid #64748b !important;
          border-radius: 9px !important;
          font-weight: 800 !important;
          font-size: 15px !important;
          min-height: 42px !important;
        }}
        div[class*="st-key-{cancel_key}"] button *,
        div[class*="st-key-{cancel_key}"] button p,
        div[class*="st-key-{cancel_key}"] button span {{
          color: #f8fafc !important;
          font-weight: 800 !important;
        }}
        </style>
        <div dir="rtl" style="direction:rtl;text-align:right;unicode-bidi:plaintext;">
          <div style="
              background: rgba(153, 27, 27, 0.16);
              border: 2px solid #dc2626;
              border-right: 6px solid #b91c1c;
              border-radius: 10px;
              padding: 12px 16px;
              margin-bottom: 14px;
              color: #fecaca;
              font-size: 15.5px;
              font-weight: 800;
              line-height: 1.65;
          ">
            ⚠️ تحذير: هل أنت متأكد من حذف البند الإضافي التالي نهائياً من قاعدة البيانات المركزية؟
          </div>
          <div style="
              background: rgba(15, 23, 42, 0.90);
              border: 1.5px solid rgba(234, 88, 12, 0.55);
              border-radius: 10px;
              padding: 14px 16px;
              margin-bottom: 16px;
              color: #f8fafc;
          ">
            <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin-bottom:10px;">
              <span style="padding:3px 10px;border-radius:6px;background:rgba(234,88,12,0.22);border:1px solid #f97316;color:#fb923c;font-size:0.88rem;font-weight:900;">
                كود البند: {_html.escape(code_u)}
              </span>
              <span style="padding:3px 10px;border-radius:999px;background:rgba(14,165,233,0.20);border:1px solid #38bdf8;color:#bae6fd;font-size:0.84rem;font-weight:800;">
                نوع البند: {_html.escape(item_type_s)}
              </span>
            </div>
            <div style="font-size:0.92rem;font-weight:600;color:#e2e8f0;line-height:1.65;word-wrap:break-word;">
              <b style="color:#94a3b8;">توصيف البند الهندسي:</b> {_html.escape(desc_clip)}
            </div>
          </div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    c_conf, c_canc = st.columns([1, 1], gap="medium")
    with c_conf:
        if st.button(
            "🗑️ تأكيد الحذف",
            key=confirm_key,
            type="primary",
            use_container_width=True,
        ):
            if not is_deletable_additional_boq_code(code_u):
                st.session_state["master_boq_pending_delete_item"] = None
                st.session_state[keep_open_key] = True
                st.session_state[f"_{module_key}_master_flash_warning"] = (
                    "⚠️ لا يمكن حذف البنود الأساسية (SA-# / FA-#) — الحذف مسموح للبنود الإضافية (SM-# / FM-#) فقط."
                )
                st.rerun()
            ok_del, msg_del, remaining_items = _delete_additional_item_from_master_db(code_u)
            st.session_state["master_boq_pending_delete_item"] = None
            st.session_state[keep_open_key] = True
            if ok_del:
                refreshed_df = _items_to_editor_df(
                    remaining_items,
                    default_category_hint=default_category_hint,
                    default_item_type=ITEM_TYPE_CORE_STR,
                )
                st.session_state["master_boq_committed_df"] = refreshed_df.copy()
                st.session_state["master_boq_working_df"] = refreshed_df.copy()
                next_ver = max(
                    int(st.session_state.get("master_boq_editor_ver", 0)),
                    int(st.session_state.get(f"_{module_key}_master_editor_ver", 0)),
                ) + 1
                st.session_state["master_boq_editor_ver"] = next_ver
                st.session_state[f"_{module_key}_master_editor_ver"] = next_ver
                st.session_state["master_boq_show_save_banner"] = True
                st.session_state["master_boq_save_banner_text"] = "✅ تم حذف البند الإضافي من قاعدة البيانات بنجاح"
                trigger_master_boq_save_success(play_audio=True)
            else:
                st.session_state[f"_{module_key}_master_flash_warning"] = msg_del
            st.rerun()
    with c_canc:
        if st.button(
            "✖️ إلغاء",
            key=cancel_key,
            type="secondary",
            use_container_width=True,
        ):
            st.session_state["master_boq_pending_delete_item"] = None
            st.session_state[keep_open_key] = True
            st.rerun()


if st is not None and hasattr(st, "dialog"):
    @st.dialog("⚠️ تحذير: تأكيد حذف بند إضافي")
    def _open_delete_additional_item_dialog(
        module_key: str,
        keep_open_key: str,
        default_category_hint: str = "",
    ) -> None:
        _render_delete_additional_item_dialog_body(module_key, keep_open_key, default_category_hint)
else:
    def _open_delete_additional_item_dialog(
        module_key: str,
        keep_open_key: str,
        default_category_hint: str = "",
    ) -> None:
        _render_delete_additional_item_dialog_body(module_key, keep_open_key, default_category_hint)


def inject_bidi_auto_dir_script() -> None:
    """
    Inject global CSS + a lightweight idempotent MutationObserver & event delegation helper
    into `window.parent.document` via `_render_zero_height_html` (zero-layout-shift hidden bridge)
    so every text input, textarea, contenteditable cell, and `st.data_editor` / Glide Data Grid
    overlay editor automatically switches between LTR (English) and RTL (Arabic) with matching
    cursor & text alignment — without adding any visible vertical gap.
    """
    _render_zero_height_html(
        """<!-- boq_global_bidi_auto_dir_v2 -->
        <script>
        (function() {
            try {
                var pWin = window.parent || window;
                var pDoc = pWin.document;
                if (!pDoc || pWin.__boqBidiAutoDirVersion === 2) return;
                pWin.__boqBidiAutoDirVersion = 2;
                pWin.__boqBidiAutoDirInstalled = true;

                var STYLE_ID = 'boq-global-bidi-style';
                var oldSt = pDoc.getElementById(STYLE_ID);
                if (oldSt) oldSt.remove();
                var stEl = pDoc.createElement('style');
                stEl.id = STYLE_ID;
                stEl.textContent = [
                    'input[type="text"],',
                    'textarea,',
                    '[data-testid="stDataFrame"] input,',
                    '[data-testid="stDataFrame"] textarea,',
                    '[data-testid="stDataFrameResizable"] textarea,',
                    '[data-testid="stDataFrameResizable"] input,',
                    '.dvn-scroller textarea,',
                    '.dvn-scroller input,',
                    '.dvn-underlay textarea,',
                    '.gdg-input,',
                    '[role="textbox"] {',
                    '  unicode-bidi: plaintext !important;',
                    '}'
                ].join('\\n');
                (pDoc.head || pDoc.documentElement).appendChild(stEl);

                var AR_RE = /[\\u0600-\\u06FF\\u0750-\\u077F\\u08A0-\\u08FF\\uFB50-\\uFDFF\\uFE70-\\uFEFF]/;
                var EN_RE = /[A-Za-z]/;
                var SEL = 'input[type="text"], input:not([type]), textarea, [data-testid="stDataFrame"] input, [data-testid="stDataFrame"] textarea, .dvn-underlay textarea, .gdg-input, [data-testid="stDataFrameResizable"] textarea, [role="textbox"], [contenteditable="true"]';

                function isTarget(el) {
                    if (!el || el.nodeType !== 1) return false;
                    if (el.classList && (el.classList.contains('cell-code') || el.classList.contains('cell-price'))) return false;
                    if (el.tagName === 'INPUT') {
                        var tp = (el.getAttribute('type') || 'text').toLowerCase();
                        if (tp !== 'text' && tp !== 'search') return false;
                        if (el.getAttribute('inputmode') === 'decimal' || el.getAttribute('inputmode') === 'numeric') return false;
                        return true;
                    }
                    if (el.tagName === 'TEXTAREA') return true;
                    if (el.getAttribute('role') === 'textbox' || el.isContentEditable) return true;
                    return false;
                }

                function applyBidi(el) {
                    if (!isTarget(el)) return;
                    var raw = (typeof el.value === 'string') ? el.value : (el.innerText || el.textContent || '');
                    var txt = String(raw || '').trim();
                    el.style.setProperty('unicode-bidi', 'plaintext', 'important');
                    if (!txt) {
                        el.setAttribute('dir', 'auto');
                        el.style.removeProperty('direction');
                        el.style.setProperty('text-align', 'start');
                        return;
                    }
                    for (var i = 0; i < txt.length; i++) {
                        var ch = txt.charAt(i);
                        if (AR_RE.test(ch)) {
                            el.setAttribute('dir', 'rtl');
                            el.dir = 'rtl';
                            el.style.setProperty('direction', 'rtl', 'important');
                            el.style.setProperty('text-align', 'right', 'important');
                            return;
                        }
                        if (EN_RE.test(ch)) {
                            el.setAttribute('dir', 'ltr');
                            el.dir = 'ltr';
                            el.style.setProperty('direction', 'ltr', 'important');
                            el.style.setProperty('text-align', 'left', 'important');
                            return;
                        }
                    }
                    el.setAttribute('dir', 'auto');
                    el.style.removeProperty('direction');
                    el.style.setProperty('text-align', 'start');
                }

                function scanNode(root) {
                    if (!root || !root.querySelectorAll) return;
                    if (isTarget(root)) applyBidi(root);
                    root.querySelectorAll(SEL).forEach(applyBidi);
                }

                scanNode(pDoc.body);

                ['input', 'keyup', 'compositionend', 'focusin'].forEach(function(evtName) {
                    pDoc.addEventListener(evtName, function(e) {
                        if (e && e.target && isTarget(e.target)) {
                            applyBidi(e.target);
                        }
                    }, true);
                });
                pDoc.addEventListener('paste', function(e) {
                    if (e && e.target && isTarget(e.target)) {
                        var tgt = e.target;
                        setTimeout(function() { applyBidi(tgt); }, 0);
                    }
                }, true);

                if (typeof pWin.MutationObserver !== 'undefined' && pDoc.body) {
                    var mo = new pWin.MutationObserver(function(mutations) {
                        for (var m = 0; m < mutations.length; m++) {
                            var added = mutations[m].addedNodes;
                            if (!added) continue;
                            for (var j = 0; j < added.length; j++) {
                                var node = added[j];
                                if (node && node.nodeType === 1) scanNode(node);
                            }
                        }
                    });
                    mo.observe(pDoc.body, { childList: true, subtree: true });
                }
            } catch (e) {}
        })();
        </script>
        """
    )


def render_master_template_manager_ui(
    module_key: str,
    default_category_hint: str = "",
    on_apply_callback: Optional[Callable[[str, Dict[str, Any], str], Tuple[bool, str]]] = None,
) -> Dict[str, Any]:
    """
    Unified Streamlit UI component rendered inside a collapsed
    `st.expander("⚙️ قاعدة بيانات البنود وفئات الأسعار - أعمال إنشائية وتشطيبات (Items & Unit Rate Database)", expanded=False)`
    in BOTH Module 1 and Module 15.

    All widget keys are prefixed with `module_key` (`mod1_` / `mod15_`) to guarantee
    zero Streamlit duplicate key collisions across modules.
    """
    if st is None:
        return load_master_templates()

    # Always auto-load & sync st.session_state["master_templates"] on every render
    store = load_master_templates()
    templates: Dict[str, Dict[str, Any]] = store.get("templates", {})

    # ── Safe Read-Only Default Lock & Staged Edit Session State Initialization ──
    if "master_boq_edit_mode" not in st.session_state:
        st.session_state["master_boq_edit_mode"] = False

    _pending_toast_msg = st.session_state.pop("_master_boq_pending_toast", None)
    if _pending_toast_msg:
        try:
            st.toast(str(_pending_toast_msg))
        except Exception:
            pass

    keep_open_key = f"_{module_key}_keep_master_boq_exp_open"
    sync_aria_lbl = f"{module_key}_master_boq_sync_payload"
    sync_input_key = f"{module_key}_master_boq_sync_input"
    queued_sync_key = f"_{module_key}_master_boq_queued_payload"
    last_ts_key = f"_{module_key}_master_boq_last_save_ts"

    # ── Top-Level Unconditional 2-Second Centered Green Save Confirmation Overlay ──
    # Injected directly into window.parent.document.body (#boq-center-save-banner)
    # so it stays centered over the entire viewport for 2000ms and auto-removes at 2350ms without rerun.
    show_save_banner = bool(st.session_state.pop("master_boq_show_save_banner", False))
    save_fb = st.session_state.get("boq_save_feedback")
    is_recent_save = False
    play_save_chime_now = False
    if isinstance(save_fb, dict) and save_fb:
        now_t = time.time()
        created_at = float(save_fb.get("created_at", 0.0) or 0.0)
        rendered_at = save_fb.get("rendered_at")
        if rendered_at is None and created_at > 0.0 and (now_t - created_at) < 30.0:
            rendered_at = now_t
            save_fb["rendered_at"] = rendered_at
            show_save_banner = True
        if save_fb.get("play_audio"):
            play_save_chime_now = True
            save_fb["play_audio"] = False
        st.session_state.pop("boq_save_feedback", None)

    if show_save_banner:
        _inline_save_msg = str(st.session_state.pop("master_boq_save_inline_notice", "") or "").strip()
        if _inline_save_msg:
            st.success(_inline_save_msg)
        is_recent_save = True
        banner_nonce = uuid.uuid4().hex[:8]
        banner_text_val = str(
            st.session_state.pop("master_boq_save_banner_text", None)
            or "✅ تم اعتماد وحفظ التعديلات في قاعدة البيانات بنجاح"
        )
        banner_text_js = json.dumps(banner_text_val, ensure_ascii=False).replace("</", "<\\/")
        _render_zero_height_html(
            f"""<!-- boq_center_save_banner: {banner_nonce} -->
            <script>
            (function() {{
              try {{
                const pWin = window.parent || window;
                const pDoc = pWin.document || document;
                if (!pDoc || !pDoc.body) return;
                if (Array.isArray(pWin.__boqCenterSaveBannerTimers)) {{
                  pWin.__boqCenterSaveBannerTimers.forEach(function(t) {{
                    try {{ pWin.clearTimeout(t); }} catch (e) {{}}
                  }});
                }}
                pWin.__boqCenterSaveBannerTimers = [];
                const old = pDoc.getElementById('boq-center-save-banner');
                if (old) old.remove();
                const banner = pDoc.createElement('div');
                banner.id = 'boq-center-save-banner';
                banner.setAttribute('dir', 'rtl');
                banner.textContent = {banner_text_js};
                banner.style.cssText =
                  'position:fixed;top:50%;left:50%;transform:translate(-50%,-50%);' +
                  'z-index:10000;background-color:#16a34a;color:#ffffff;' +
                  'font-size:18px;font-weight:700;padding:16px 28px;' +
                  'border-radius:12px;border:2px solid #86efac;' +
                  'box-shadow:0 12px 32px rgba(0,0,0,0.35);' +
                  'direction:rtl;text-align:center;pointer-events:none;' +
                  'white-space:pre-line;line-height:1.6;' +
                  'font-family:Segoe UI,Cairo,Tahoma,sans-serif;' +
                  'opacity:1;transition:opacity 0.35s ease;';
                pDoc.body.appendChild(banner);
                const tFade = pWin.setTimeout(function() {{
                  try {{
                    const el = pDoc.getElementById('boq-center-save-banner');
                    if (el) el.style.opacity = '0';
                  }} catch (e) {{}}
                }}, 2000);
                const tRemove = pWin.setTimeout(function() {{
                  try {{
                    const el = pDoc.getElementById('boq-center-save-banner');
                    if (el && el.parentNode) el.parentNode.removeChild(el);
                  }} catch (e) {{}}
                }}, 2350);
                pWin.__boqCenterSaveBannerTimers.push(tFade, tRemove);
              }} catch (e) {{}}
            }})();
            </script>
            """
        )
        if play_save_chime_now:
            _play_master_save_chime()

    # ── Top-Level Unconditional 2-Second Centered Green Excel Upload Success Overlay ──
    upload_fb = st.session_state.get("boq_upload_feedback")
    is_recent_upload = False
    if isinstance(upload_fb, dict) and upload_fb:
        now_u = time.time()
        u_created = float(upload_fb.get("created_at", 0.0) or 0.0)
        u_rendered = upload_fb.get("rendered_at")
        if u_rendered is None and u_created > 0.0 and (now_u - u_created) < 30.0:
            u_rendered = now_u
            upload_fb["rendered_at"] = u_rendered
        u_rendered_f = float(u_rendered or 0.0)
        u_elapsed = now_u - u_rendered_f if u_rendered_f > 0.0 else 999.0
        if u_rendered_f > 0.0 and u_elapsed < 2.0:
            is_recent_upload = True
            u_nonce = re.sub(r"[^A-Za-z0-9_]", "", str(upload_fb.get("nonce") or "u1")) or "u1"
            st.markdown(
                f"""
                <style>
                @keyframes fadeOutUpload2s_{u_nonce} {{
                  0% {{ opacity: 1; }}
                  75% {{ opacity: 1; }}
                  100% {{ opacity: 0; pointer-events: none; }}
                }}
                .boq-center-upload-banner.boq-up-{u_nonce} {{
                  position: fixed;
                  top: 50%;
                  left: 50%;
                  transform: translate(-50%, -50%);
                  z-index: 999999;
                  background-color: #d4edda;
                  color: #155724;
                  border: 2px solid #28a745;
                  border-radius: 10px;
                  padding: 16px 28px;
                  font-size: 18px;
                  font-weight: 700;
                  line-height: 1.5;
                  text-align: center;
                  direction: rtl;
                  box-shadow: 0 8px 24px rgba(0, 0, 0, 0.2);
                  animation: fadeOutUpload2s_{u_nonce} 2s forwards;
                }}
                </style>
                <div class="boq-center-upload-banner boq-up-{u_nonce}" data-upload-nonce="{u_nonce}">
                  ✅ تم الرفع بنجاح
                </div>
                """,
                unsafe_allow_html=True,
            )
            if upload_fb.get("play_audio"):
                _play_master_save_chime()
                upload_fb["play_audio"] = False
        else:
            st.session_state.pop("boq_upload_feedback", None)

    # ── One-shot Delete Warning Beep trigger (if triggered via session_state) ──
    _del_beep_ts = st.session_state.get("boq_delete_beep_ts")
    if _del_beep_ts is not None:
        try:
            _del_beep_f = float(_del_beep_ts)
            _last_del_beep_f = float(st.session_state.get("_boq_delete_beep_last_played", 0.0) or 0.0)
            if _del_beep_f > _last_del_beep_f:
                play_delete_warning_beep(_del_beep_f)
                st.session_state["_boq_delete_beep_last_played"] = _del_beep_f
        except Exception:
            pass

    # ── Top-Level Unconditional 2.5-Second Centered Red Incomplete-Data Warning Overlay ──
    warn_fb = st.session_state.get("boq_warn_feedback")
    is_recent_warn = False
    if isinstance(warn_fb, dict) and warn_fb:
        now_w = time.time()
        w_created = float(warn_fb.get("created_at", 0.0) or 0.0)
        w_rendered = warn_fb.get("rendered_at")
        if w_rendered is None and w_created > 0.0 and (now_w - w_created) < 30.0:
            w_rendered = now_w
            warn_fb["rendered_at"] = w_rendered
        w_rendered_f = float(w_rendered or 0.0)
        w_elapsed = now_w - w_rendered_f if w_rendered_f > 0.0 else 999.0
        if w_rendered_f > 0.0 and w_elapsed < 2.5:
            is_recent_warn = True
            w_nonce = re.sub(r"[^A-Za-z0-9_]", "", str(warn_fb.get("nonce") or "w1")) or "w1"
            warn_msg_esc = _html.escape(get_master_boq_lock_warning_message())
            st.markdown(
                f"""
                <style>
                @keyframes boqLockPulseWarn_{w_nonce} {{
                  0% {{ opacity: 1; transform: translate(-50%, -50%) scale(1.02); }}
                  80% {{ opacity: 1; transform: translate(-50%, -50%) scale(1); }}
                  100% {{ opacity: 0; pointer-events: none; }}
                }}
                .boq-global-lock-overlay.boq-warn-{w_nonce} {{
                  position: fixed;
                  top: 50%;
                  left: 50%;
                  transform: translate(-50%, -50%);
                  z-index: 999999;
                  background-color: #fee2e2;
                  color: #991b1b;
                  border: 3px solid #dc2626;
                  border-radius: 12px;
                  padding: 18px 30px;
                  font-size: 18px;
                  font-weight: 800;
                  line-height: 1.6;
                  text-align: center;
                  direction: rtl;
                  max-width: min(92vw, 760px);
                  box-shadow: 0 12px 32px rgba(220, 38, 38, 0.35);
                  animation: boqLockPulseWarn_{w_nonce} 2.5s forwards;
                }}
                </style>
                <div class="boq-global-lock-overlay boq-warn-{w_nonce}" data-warn-nonce="{w_nonce}">
                  {warn_msg_esc}
                </div>
                """,
                unsafe_allow_html=True,
            )
            if warn_fb.get("play_audio"):
                play_master_boq_lock_beep(trigger_ts=now_w)
                warn_fb["play_audio"] = False
        else:
            st.session_state.pop("boq_warn_feedback", None)

    # Consume any pending global section-lock alert (audio beep + centered item-code overlay)
    enforce_master_boq_section_lock(trigger_alert=False, show_top_alert=False)

    # ── Hidden sync bridge for the interactive Module-1-styled Master BOQ Store table ──
    st.markdown(
        f"""
        <style>
        div[data-testid="stElementContainer"]:has(input[aria-label="{sync_aria_lbl}"]),
        div[data-testid="element-container"]:has(input[aria-label="{sync_aria_lbl}"]),
        div[class*="st-key-{sync_input_key}"],
        div[data-testid="stTextInput"]:has(input[aria-label="{sync_aria_lbl}"]) {{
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
        }}
        </style>
        """,
        unsafe_allow_html=True,
    )

    def _on_master_boq_sync_change():
        raw_val = str(st.session_state.get(sync_input_key, "") or "").strip()
        if raw_val:
            st.session_state[queued_sync_key] = raw_val
            st.session_state[sync_input_key] = ""

    _sync_live_val = st.text_input(
        sync_aria_lbl,
        value="",
        key=sync_input_key,
        on_change=_on_master_boq_sync_change,
        label_visibility="collapsed",
    )
    def _validate_and_commit_master_boq_rows(
        incoming_items: List[Dict[str, Any]],
        raw_scope: str = "all",
        last_edited_code: str = "",
    ) -> None:
        _duplicate_codes = find_duplicate_boq_codes(incoming_items)
        _incomplete_codes = get_incomplete_boq_item_codes(incoming_items)
        _val_errors = validate_master_template_rows(incoming_items)
        if _duplicate_codes or _incomplete_codes or _val_errors:
            # Preserve user's draft edits without losing any in-progress changes
            try:
                _draft_rows = [
                    {
                        "code": re.sub(r"\s+", " ", str(r.get("code") or "")).strip().upper(),
                        "item_type": str(r.get("item_type") or ""),
                        "category": str(r.get("category") or ""),
                        "description": str(r.get("description") or ""),
                        "unit": str(r.get("unit") or ""),
                        "unit_price": _safe_float(r.get("unit_price"), 0.0),
                    }
                    for r in incoming_items
                    if isinstance(r, dict)
                ]
                if _draft_rows:
                    st.session_state["master_boq_working_df"] = pd.DataFrame(
                        _draft_rows, columns=list(ITEM_FIELDS)
                    )
            except Exception:
                pass
            st.session_state["master_boq_edit_mode"] = True
            st.session_state["master_boq_has_duplicate_codes"] = bool(_duplicate_codes)
            st.session_state["master_boq_duplicate_codes"] = list(_duplicate_codes)
            st.session_state["master_boq_has_incomplete_rows"] = bool(_incomplete_codes or _val_errors)
            st.session_state["master_boq_incomplete_codes"] = list(_incomplete_codes)
            if "selected_module_idx" in st.session_state:
                st.session_state["_master_boq_locked_module_idx"] = st.session_state["selected_module_idx"]
            st.session_state[keep_open_key] = True
            if _val_errors and not _duplicate_codes and not _incomplete_codes:
                st.session_state[f"_{module_key}_master_flash_error"] = "⚠️ تعذر الاعتماد والحفظ:\n- " + "\n- ".join(_val_errors[:6])
            else:
                st.session_state.pop(f"_{module_key}_master_flash_error", None)
            request_master_boq_lock_alert()
            st.rerun()

        cleaned_rows: List[Dict[str, Any]] = []
        for r_idx, raw_r in enumerate(incoming_items, start=1):
            if not isinstance(raw_r, dict):
                continue
            raw_desc = str(raw_r.get("description") or "").strip()
            raw_code = re.sub(r"\s+", " ", str(raw_r.get("code") or "")).strip().upper()
            raw_cat = str(raw_r.get("category") or "").strip()
            raw_unit = normalize_standard_unit(raw_r.get("unit"), allow_empty=True)
            raw_type = normalize_item_type(
                raw_r.get("item_type"),
                code=raw_code,
                category=raw_cat,
                description=raw_desc,
                default_item_type=ITEM_TYPE_ADD_STR,
                scope_hint=raw_scope,
            )
            sanitized = sanitize_template_item(
                {
                    "code": raw_code or get_next_item_code(raw_type, cleaned_rows),
                    "item_type": raw_type,
                    "category": raw_cat,
                    "description": raw_desc,
                    "unit": raw_unit,
                    "unit_price": raw_r.get("unit_price", 0.0),
                },
                default_item_type=ITEM_TYPE_ADD_STR,
                scope_hint=raw_scope,
            )
            if sanitized is not None:
                cleaned_rows.append(sanitized)

        if not cleaned_rows:
            st.session_state["master_boq_edit_mode"] = True
            st.session_state[keep_open_key] = True
            st.session_state[f"_{module_key}_master_flash_warning"] = (
                "⚠️ لا يمكن حفظ جدول فارغ؛ يرجى إدخال بند واحد على الأقل."
            )
            request_master_boq_lock_alert()
            st.rerun()

        _prev_committed_df_pre = st.session_state.get("master_boq_committed_df")
        _prev_committed_rows_pre = (
            _df_to_boq_rows(_prev_committed_df_pre)
            if isinstance(_prev_committed_df_pre, pd.DataFrame) and not _prev_committed_df_pre.empty
            else []
        )
        cleaned_rows, _relocated_items = relocate_and_reindex_master_items(
            cleaned_rows,
            prev_committed_rows=_prev_committed_rows_pre,
        )

        fresh_store = load_master_templates(force_reload=True)
        fresh_tpls = fresh_store.setdefault("templates", {})
        prev_tpl = fresh_tpls.get(CORE_TEMPLATE_ID, {})
        fresh_tpls[CORE_TEMPLATE_ID] = {
            "name": CORE_TEMPLATE_NAME,
            "is_default": True,
            "scope": "all",
            "source": str(prev_tpl.get("source") or CORE_TEMPLATE_SOURCE),
            "items": cleaned_rows,
        }

        ok = save_master_templates(fresh_store)
        next_ver = max(
            int(st.session_state.get("master_boq_editor_ver", 0)),
            int(st.session_state.get(f"_{module_key}_master_editor_ver", 0)),
        ) + 1
        st.session_state["master_boq_editor_ver"] = next_ver
        st.session_state[f"_{module_key}_master_editor_ver"] = next_ver
        st.session_state[keep_open_key] = True
        if ok:
            # Determine exact edited/added item code before overwriting master_boq_committed_df
            _prev_committed_df = st.session_state.get("master_boq_committed_df")
            _prev_map: Dict[str, Tuple[str, str, str, str, float]] = {}
            if isinstance(_prev_committed_df, pd.DataFrame) and not _prev_committed_df.empty:
                for _pr in _df_to_boq_rows(_prev_committed_df):
                    _pc = str(_pr.get("code") or "").strip().upper()
                    if _pc:
                        _prev_map[_pc] = (
                            str(_pr.get("item_type") or "").strip(),
                            str(_pr.get("category") or "").strip(),
                            str(_pr.get("description") or "").strip(),
                            str(_pr.get("unit") or "").strip(),
                            round(_safe_float(_pr.get("unit_price"), 0.0), 2),
                        )

            # Force fresh disk reload so st.session_state["master_templates"] & committed/working snapshots are 100% synced
            reloaded_store = load_master_templates(force_reload=True)
            reloaded_items = (
                reloaded_store.get("templates", {}).get(CORE_TEMPLATE_ID, {}).get("items", cleaned_rows)
            )
            final_items_list = reloaded_items if isinstance(reloaded_items, list) and reloaded_items else cleaned_rows

            if _relocated_items:
                _target_code = str(_relocated_items[-1]["new_code"]).strip().upper()
            else:
                _target_code = re.sub(r"\s+", " ", str(last_edited_code or "")).strip().upper()
            if not _target_code:
                # Fallback diff: locate the last added or modified item code
                for _nr in final_items_list:
                    _nc = str(_nr.get("code") or "").strip().upper()
                    if not _nc:
                        continue
                    _sig = (
                        str(_nr.get("item_type") or "").strip(),
                        str(_nr.get("category") or "").strip(),
                        str(_nr.get("description") or "").strip(),
                        str(_nr.get("unit") or "").strip(),
                        round(_safe_float(_nr.get("unit_price"), 0.0), 2),
                    )
                    if _nc not in _prev_map or _prev_map[_nc] != _sig:
                        _target_code = _nc

            _target_row_idx = -1
            if _target_code:
                for _ri, _rit in enumerate(final_items_list):
                    if str(_rit.get("code") or "").strip().upper() == _target_code:
                        _target_row_idx = _ri
                        break

            saved_df = _items_to_editor_df(
                final_items_list,
                default_category_hint=default_category_hint,
                default_item_type=ITEM_TYPE_CORE_STR,
            )
            st.session_state["master_boq_committed_df"] = saved_df.copy()
            st.session_state["master_boq_working_df"] = saved_df.copy()
            st.session_state["master_boq_edit_mode"] = False
            st.session_state["master_boq_has_incomplete_rows"] = False
            st.session_state["master_boq_incomplete_codes"] = []
            st.session_state["master_boq_has_duplicate_codes"] = False
            st.session_state["master_boq_duplicate_codes"] = []
            st.session_state.pop(f"_{module_key}_master_incomplete_lock_details", None)
            st.session_state.pop("boq_global_lock_alert_pending", None)
            st.session_state.pop("boq_warn_feedback", None)
            st.session_state.pop("_master_boq_locked_module_idx", None)
            st.session_state.pop("_master_boq_locked_module_name", None)
            st.session_state["master_boq_show_save_banner"] = True
            if _relocated_items:
                if len(_relocated_items) == 1:
                    _mv = _relocated_items[0]
                    _save_msg = (
                        f'✅ تم حفظ التعديلات ونقل البند "{_mv["name"]}" إلى قسم "{_mv["new_type_label"]}" (بكود {_mv["new_code"]}).'
                    )
                else:
                    _mv_lines = [
                        f'• البند "{m["name"]}" ← قسم "{m["new_type_label"]}" (بكود {m["new_code"]})'
                        for m in _relocated_items
                    ]
                    _save_msg = (
                        "✅ تم حفظ التعديلات ونقل البنود التالية إلى أقسامها الجديدة:\n"
                        + "\n".join(_mv_lines)
                    )
                st.session_state["master_boq_save_banner_text"] = _save_msg
                st.session_state["master_boq_save_inline_notice"] = _save_msg
            elif _target_code and _target_row_idx >= 0:
                st.session_state["master_boq_save_banner_text"] = (
                    f"✅ تم حفظ التعديلات في قاعدة البيانات المركزية بنجاح.\n"
                    f"🎯 تم التركيز على البند المعدل: {_target_code}"
                )
                st.session_state["master_boq_save_inline_notice"] = "✅ تم حفظ التعديلات في قاعدة البيانات المركزية بنجاح."
            else:
                st.session_state["master_boq_save_banner_text"] = "✅ تم حفظ التعديلات في قاعدة البيانات المركزية بنجاح."
                st.session_state["master_boq_save_inline_notice"] = "✅ تم حفظ التعديلات في قاعدة البيانات المركزية بنجاح."

            if _target_code and _target_row_idx >= 0:
                st.session_state["master_boq_last_edited_code"] = _target_code
                st.session_state["master_boq_focus_target"] = {
                    "code": _target_code,
                    "row_idx": int(_target_row_idx),
                    "total_rows": int(len(final_items_list)),
                    "nonce": time.time(),
                }
            st.session_state["master_boq_anchor_scroll_after_save"] = True
            st.session_state["master_boq_save_nonce"] = time.time()
            st.session_state.pop("_master_boq_pending_toast", None)
            trigger_master_boq_save_success(play_audio=True)
        else:
            st.session_state["master_boq_edit_mode"] = True
            st.session_state[f"_{module_key}_master_flash_warning"] = (
                "⚠️ تعذر الكتابة إلى ملف المخزن المركزي. تأكد من صلاحيات مجلد data/."
            )
        st.rerun()

    def _revert_master_boq_edits() -> None:
        fresh_disk_store = load_master_templates(force_reload=True)
        disk_items = fresh_disk_store.get("templates", {}).get(CORE_TEMPLATE_ID, {}).get("items", [])
        restored_df = _items_to_editor_df(
            disk_items if isinstance(disk_items, list) else [],
            default_category_hint=default_category_hint,
            default_item_type=ITEM_TYPE_CORE_STR,
        )
        st.session_state["master_boq_committed_df"] = restored_df.copy()
        st.session_state.pop("master_boq_working_df", None)
        st.session_state.pop(f"_{module_key}_pending_excel_import_batch", None)
        next_ver = max(
            int(st.session_state.get("master_boq_editor_ver", 0)),
            int(st.session_state.get(f"_{module_key}_master_editor_ver", 0)),
        ) + 1
        st.session_state["master_boq_editor_ver"] = next_ver
        st.session_state[f"_{module_key}_master_editor_ver"] = next_ver
        st.session_state["master_boq_edit_mode"] = False
        st.session_state["master_boq_has_incomplete_rows"] = False
        st.session_state["master_boq_incomplete_codes"] = []
        st.session_state["master_boq_has_duplicate_codes"] = False
        st.session_state["master_boq_duplicate_codes"] = []
        st.session_state.pop(f"_{module_key}_master_incomplete_lock_details", None)
        st.session_state.pop("boq_global_lock_alert_pending", None)
        st.session_state.pop("boq_warn_feedback", None)
        st.session_state.pop("_master_boq_locked_module_idx", None)
        st.session_state.pop("_master_boq_locked_module_name", None)
        st.session_state[keep_open_key] = True
        st.session_state["master_boq_anchor_scroll_after_save"] = True
        st.session_state["master_boq_save_nonce"] = time.time()
        st.session_state.pop("_master_boq_pending_toast", None)
        st.rerun()

    _active_sync_raw = st.session_state.pop(queued_sync_key, None) or _sync_live_val
    if _active_sync_raw:
        _sync_payload = None
        try:
            _sync_payload = json.loads(_active_sync_raw)
        except Exception:
            _sync_payload = None

        if isinstance(_sync_payload, dict):
            _sync_action = _sync_payload.get("action")
            _ts_tok = str(_sync_payload.get("ts") or "")
            if _sync_action == "save_master_template":
                if _ts_tok and _ts_tok != st.session_state.get(last_ts_key):
                    st.session_state[last_ts_key] = _ts_tok
                    st.session_state["master_tpl_audio_enabled"] = True

                    _meta_keys = st.session_state.get(f"_{module_key}_master_meta_keys", {})
                    _raw_scope = normalize_template_scope(st.session_state.get(_meta_keys.get("scope_key", ""), "all"))

                    _incoming_items = _sync_payload.get("items") if isinstance(_sync_payload.get("items"), list) else []
                    _last_ed_code = str(_sync_payload.get("last_edited_code") or "").strip().upper()
                    _validate_and_commit_master_boq_rows(
                        _incoming_items,
                        raw_scope=_raw_scope,
                        last_edited_code=_last_ed_code,
                    )
            elif _sync_action == "revert_master_template":
                if _ts_tok and _ts_tok != st.session_state.get(last_ts_key):
                    st.session_state[last_ts_key] = _ts_tok
                    _revert_master_boq_edits()
            elif _sync_action == "enable_edit_mode":
                if _ts_tok and _ts_tok != st.session_state.get(last_ts_key):
                    st.session_state[last_ts_key] = _ts_tok
                    fresh_store_en = load_master_templates()
                    en_items = fresh_store_en.get("templates", {}).get(CORE_TEMPLATE_ID, {}).get("items", [])
                    en_df = _items_to_editor_df(
                        en_items if isinstance(en_items, list) else [],
                        default_category_hint=default_category_hint,
                        default_item_type=ITEM_TYPE_CORE_STR,
                    )
                    st.session_state["master_boq_committed_df"] = en_df.copy()
                    st.session_state["master_boq_working_df"] = en_df.copy()
                    st.session_state["master_boq_edit_mode"] = True
                    st.session_state[keep_open_key] = True
                    st.session_state["master_boq_anchor_scroll_after_save"] = True
                    st.session_state["master_boq_save_nonce"] = time.time()
                    st.rerun()
            elif _sync_action == "reorder_master_item":
                if _ts_tok and _ts_tok != st.session_state.get(last_ts_key):
                    st.session_state[last_ts_key] = _ts_tok
                    _target_code_mv = re.sub(r"\s+", " ", str(_sync_payload.get("target_code") or "")).strip().upper()
                    _dir_mv = str(_sync_payload.get("direction") or "").strip().lower()
                    _incoming_mv = _sync_payload.get("items") if isinstance(_sync_payload.get("items"), list) else []
                    _clean_mv: List[Dict[str, Any]] = []
                    for _r_mv in _incoming_mv:
                        _s_mv = sanitize_template_item(_r_mv, default_item_type=ITEM_TYPE_CORE_STR)
                        if _s_mv is not None:
                            _clean_mv.append(_s_mv)
                    if not _clean_mv:
                        _cur_disk = load_master_templates()
                        _clean_mv = list(_cur_disk.get("templates", {}).get(CORE_TEMPLATE_ID, {}).get("items", []))
                    _reordered_rows, _new_mv_code, _did_move = reorder_master_item_within_category(
                        _clean_mv,
                        _target_code_mv,
                        _dir_mv,
                    )
                    if _did_move:
                        _mv_store = load_master_templates()
                        _mv_tpl = _mv_store.setdefault("templates", {}).setdefault(
                            CORE_TEMPLATE_ID,
                            {
                                "id": CORE_TEMPLATE_ID,
                                "name": CORE_TEMPLATE_NAME,
                                "scope": "all",
                                "is_default": True,
                                "items": [],
                            },
                        )
                        _mv_tpl["items"] = _reordered_rows
                        save_master_templates(_mv_store)
                        _mv_df = _items_to_editor_df(
                            _reordered_rows,
                            default_category_hint=default_category_hint,
                            default_item_type=ITEM_TYPE_CORE_STR,
                        )
                        st.session_state["master_boq_committed_df"] = _mv_df.copy()
                        st.session_state["master_boq_working_df"] = _mv_df.copy()
                        _mv_ver = max(
                            int(st.session_state.get("master_boq_editor_ver", 0)),
                            int(st.session_state.get(f"_{module_key}_master_editor_ver", 0)),
                        ) + 1
                        st.session_state["master_boq_editor_ver"] = _mv_ver
                        st.session_state[f"_{module_key}_master_editor_ver"] = _mv_ver
                        st.session_state["master_boq_edit_mode"] = True
                        st.session_state[keep_open_key] = True
                        if _new_mv_code:
                            _mv_idx = next(
                                (i for i, it in enumerate(_reordered_rows) if str(it.get("code") or "").upper() == _new_mv_code),
                                -1,
                            )
                            st.session_state["master_boq_last_edited_code"] = _new_mv_code
                            if _mv_idx >= 0:
                                st.session_state["master_boq_focus_target"] = {
                                    "code": _new_mv_code,
                                    "row_idx": int(_mv_idx),
                                    "total_rows": int(len(_reordered_rows)),
                                    "nonce": time.time(),
                                }
                        st.session_state["master_boq_anchor_scroll_after_save"] = True
                        st.session_state["master_boq_save_nonce"] = time.time()
                        st.rerun()
            elif _sync_action == "request_delete_master_item":
                if _ts_tok and _ts_tok != st.session_state.get(last_ts_key):
                    st.session_state[last_ts_key] = _ts_tok
                    req_code = re.sub(r"\s+", " ", str(_sync_payload.get("code") or "")).strip().upper()
                    if is_deletable_additional_boq_code(req_code):
                        st.session_state["master_boq_pending_delete_item"] = {
                            "code": req_code,
                            "desc": str(_sync_payload.get("description") or "").strip(),
                            "type": str(_sync_payload.get("item_type") or "").strip(),
                            "module_key": str(module_key),
                        }
                        st.session_state["master_boq_play_delete_warning_beep"] = True
                        st.session_state[keep_open_key] = True
                        st.rerun()

    pending_del_item = st.session_state.get("master_boq_pending_delete_item")
    has_pending_del_dialog = (
        isinstance(pending_del_item, dict)
        and is_deletable_additional_boq_code(pending_del_item.get("code"))
        and str(pending_del_item.get("module_key") or module_key) == str(module_key)
    )
    if has_pending_del_dialog:
        if st.session_state.pop("master_boq_play_delete_warning_beep", False):
            play_delete_confirm_warning_beep()
        _open_delete_additional_item_dialog(module_key, keep_open_key, default_category_hint)

    lock_details_key = f"_{module_key}_master_incomplete_lock_details"
    is_incomplete_locked = bool(
        st.session_state.get("master_boq_has_incomplete_rows", False)
        or st.session_state.get("master_boq_has_duplicate_codes", False)
    )
    if is_incomplete_locked and not st.session_state.get("master_boq_edit_mode", False):
        st.session_state["master_boq_edit_mode"] = True
    is_edit_mode = bool(st.session_state.get("master_boq_edit_mode", False))
    keep_open_flag = bool(st.session_state.pop(keep_open_key, False))
    is_exp_open = is_recent_save or is_recent_upload or is_recent_warn or keep_open_flag or is_incomplete_locked or is_edit_mode or has_pending_del_dialog

    # Keep a constant expander label and avoid stateful key/on_change collapse bugs on form submit
    expander_label = f"⚙️ {MASTER_BOQ_TABLE_HEADER_TITLE}"

    with st.expander(
        expander_label,
        expanded=is_exp_open,
    ):
        # Marker identifying this expander as the unlocked Master BOQ zone + CSS collapsing all hidden/empty wrappers
        st.markdown(
            f'<style>'
            f'div[data-testid="stElementContainer"]:has(iframe[height="0"]),'
            f'div[data-testid="stElementContainer"]:has(iframe[height="1"]),'
            f'div[data-testid="stElementContainer"]:has(iframe[height="150"]),'
            f'div[data-testid="stElementContainer"]:has(iframe[title="__st_hidden_bridge__"]),'
            f'div[data-testid="element-container"]:has(iframe[height="0"]),'
            f'div[data-testid="element-container"]:has(iframe[height="1"]),'
            f'div[data-testid="element-container"]:has(iframe[height="150"]),'
            f'div[data-testid="stElementContainer"]:has(> div[data-testid="stMarkdown"] [data-testid="stMarkdownContainer"]:empty),'
            f'div[data-testid="stElementContainer"]:has(> div[data-testid="stMarkdown"] .ecp-master-boq-unlocked-zone),'
            f'div[data-testid="stMarkdownContainer"]:empty {{'
            f'display: none !important; height: 0 !important; min-height: 0 !important; margin: 0 !important; padding: 0 !important;'
            f'}}'
            f'div[data-testid="stExpander"]:has(.ecp-master-boq-unlocked-zone) div[data-testid="stExpanderDetails"] > div[data-testid="stVerticalBlock"],'
            f'div[data-testid="stExpander"]:has(.ecp-master-boq-unlocked-zone) details > div > div[data-testid="stVerticalBlock"] {{'
            f'gap: 6px !important; row-gap: 6px !important;'
            f'}}'
            f'div[data-testid="stExpander"]:has(.ecp-master-boq-unlocked-zone) div[data-testid="stElementContainer"]:has(#master-boq-edit-control-bar),'
            f'div[data-testid="stExpander"]:has(.ecp-master-boq-unlocked-zone) div[data-testid="stElementContainer"]:has(iframe[title="st.iframe"]) {{'
            f'margin-top: 0px !important; margin-bottom: 0px !important; padding-top: 0px !important; padding-bottom: 0px !important;'
            f'}}'
            f'div[data-testid="stExpander"]:has(.ecp-master-boq-unlocked-zone) div[data-testid="stElementContainer"]:has(iframe[title="st.iframe"]) {{'
            f'min-height: 460px !important; overflow-anchor: none !important;'
            f'}}'
            f'div[data-testid="stExpander"]:has(.ecp-master-boq-unlocked-zone) {{'
            f'overflow-anchor: none !important;'
            f'}}'
            f'.original-boq-table-sticky-top {{ margin-top: 4px !important; margin-bottom: 0px !important; padding-top: 8px !important; padding-bottom: 8px !important; }}'
            f'div[data-testid="stExpander"]:has(.ecp-master-boq-unlocked-zone) [data-testid="stDataFrameResizable"],'
            f'div[data-testid="stExpander"]:has(.ecp-master-boq-unlocked-zone) .dvn-scroller,'
            f'div[data-testid="stExpander"]:has(.ecp-master-boq-unlocked-zone) [data-testid="stDataFrame"] > div {{ direction: ltr !important; }}'
            f'div[data-testid="stExpander"]:has(.ecp-master-boq-unlocked-zone) [role="columnheader"],'
            f'div[data-testid="stExpander"]:has(.ecp-master-boq-unlocked-zone) [role="gridcell"] {{ direction: rtl !important; unicode-bidi: plaintext !important; }}'
            f'div[data-testid="stExpander"]:has(.ecp-master-boq-unlocked-zone) [role="columnheader"],'
            f'div[data-testid="stExpander"]:has(.ecp-master-boq-unlocked-zone) [data-testid="stDataFrameResizable"] [role="columnheader"] {{'
            f'background: linear-gradient(180deg, rgba(234, 88, 12, 0.42) 0%, rgba(194, 65, 12, 0.26) 100%), #0f172a !important;'
            f'color: #fb923c !important; font-weight: 700 !important;'
            f'border-bottom: 2px solid #ea580c !important; border-color: rgba(251, 146, 60, 0.45) !important; }}'
            f'div[data-testid="stExpander"]:has(.ecp-master-boq-unlocked-zone) .dvn-scroller::-webkit-scrollbar {{ width: 12px !important; height: 12px !important; }}'
            f'div[data-testid="stExpander"]:has(.ecp-master-boq-unlocked-zone) .dvn-scroller::-webkit-scrollbar-thumb {{ background-color: #64748b !important; border-radius: 6px !important; border: 2px solid transparent !important; background-clip: content-box !important; }}'
            f'div[data-testid="stExpander"]:has(.ecp-master-boq-unlocked-zone) .dvn-scroller::-webkit-scrollbar-thumb:hover {{ background-color: #94a3b8 !important; }}'
            f'</style>'
            f'<div class="ecp-master-boq-unlocked-zone" data-mboq-module="{_html.escape(module_key)}" style="display:none;"></div>',
            unsafe_allow_html=True,
        )

        # ── Status banners from non-save actions (delete / apply / warnings / validation errors) ──
        flash_msg = st.session_state.pop(f"_{module_key}_master_flash_success", None)
        flash_warn = st.session_state.pop(f"_{module_key}_master_flash_warning", None)
        flash_err = st.session_state.pop(f"_{module_key}_master_flash_error", None)
        play_chime = bool(st.session_state.pop(f"_{module_key}_master_play_chime", False))
        if flash_msg:
            st.success(flash_msg)
            if play_chime:
                _play_master_save_chime()
        if flash_warn:
            st.warning(flash_warn)
        if flash_err:
            st.error(flash_err)

        if is_incomplete_locked:
            top_lock_msg_esc = _html.escape(get_master_boq_lock_warning_message())
            st.markdown(
                f"""
                <div dir="rtl" class="boq-global-lock-top-alert" style="
                    background: #fee2e2;
                    color: #991b1b;
                    border: 2.5px solid #dc2626;
                    border-right: 7px solid #b91c1c;
                    border-radius: 10px;
                    padding: 12px 18px;
                    margin-bottom: 12px;
                    font-size: 15.5px;
                    font-weight: 800;
                    line-height: 1.65;
                    text-align: right;
                    box-shadow: 0 6px 18px rgba(220, 38, 38, 0.22);
                ">
                    {top_lock_msg_esc}
                </div>
                """,
                unsafe_allow_html=True,
            )

        # ── Always Operate Directly on the Single Unified Master BOQ Repository ──
        selected_opt = CORE_TEMPLATE_ID
        cur_tpl: Dict[str, Any] = copy.deepcopy(templates.get(CORE_TEMPLATE_ID, {}))
        if not cur_tpl:
            cur_tpl = {
                "name": CORE_TEMPLATE_NAME,
                "is_default": True,
                "scope": "all",
                "source": CORE_TEMPLATE_SOURCE,
                "items": [],
            }
        cur_tpl["name"] = CORE_TEMPLATE_NAME
        cur_items_list = cur_tpl.get("items", []) if isinstance(cur_tpl.get("items"), list) else []
        core_item_count = len(cur_items_list)

        # Maintain clean committed snapshot DataFrame from data/boq_templates_master.json
        _fresh_committed_df = _items_to_editor_df(
            cur_items_list,
            default_category_hint=default_category_hint,
            default_item_type=ITEM_TYPE_CORE_STR,
        )
        if (
            "master_boq_committed_df" not in st.session_state
            or not isinstance(st.session_state.get("master_boq_committed_df"), pd.DataFrame)
            or not is_edit_mode
        ):
            st.session_state["master_boq_committed_df"] = _fresh_committed_df.copy()
            if not is_edit_mode:
                st.session_state["master_boq_working_df"] = _fresh_committed_df.copy()

        # Static Unified Master BOQ Header & Item Count Summary Strip (clean text only — no arrow buttons)
        mod_esc = _html.escape(str(module_key or ""))
        st.markdown(
            f"""
            <div id="master-boq-section-anchor" data-mboq-module="{mod_esc}" dir="rtl" style="
                background: linear-gradient(135deg, rgba(15, 23, 42, 0.92), rgba(30, 58, 138, 0.45));
                border: 1px solid rgba(56, 189, 248, 0.45);
                border-radius: 10px;
                padding: 10px 14px;
                margin-bottom: 12px;
                color: #e2e8f0;
                font-size: 0.90rem;
                line-height: 1.65;
                scroll-margin-top: 68px;
            ">
                <div style="display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:8px;">
                    <b style="color:#38bdf8;font-size:0.96rem;">📋 {_html.escape(CORE_TEMPLATE_NAME)}</b>
                    <span style="padding:3px 10px;border-radius:999px;background:rgba(56,189,248,0.18);border:1px solid rgba(56,189,248,0.40);color:#7dd3fc;font-size:0.82rem;font-weight:800;">
                        {core_item_count} بند في قاعدة البيانات
                    </span>
                </div>
                <div style="margin-top:4px;font-size:0.84rem;color:#cbd5e1;">
                    أي إضافة أو تعديل يُحفظ هنا يُحدّث ملف <code dir="ltr">data/boq_templates_master.json</code>
                    ويظهر فوراً في <b>Module 1</b> و<b>Module 15</b> وكافة المشاريع المفتوحة والجديدة،
                    مع عزل كامل للكميات والأسعار الخاصة بكل مشروع عند التطبيق.
                </div>
            </div>
            """,
            unsafe_allow_html=True,
        )

        # ── Clean Two-Control Top Toolbar: Scope Filter | Vibrant Excel Import Button ──
        editor_ver = max(
            int(st.session_state.get("master_boq_editor_ver", 0)),
            int(st.session_state.get(f"_{module_key}_master_editor_ver", 0)),
        )
        st.session_state["master_boq_editor_ver"] = editor_ver
        st.session_state[f"_{module_key}_master_editor_ver"] = editor_ver
        st.session_state["master_tpl_audio_enabled"] = True

        scope_widget_key = f"{module_key}_master_scope_filter"
        st.session_state[f"_{module_key}_master_meta_keys"] = {
            "scope_key": scope_widget_key,
        }

        excel_open_key = f"_{module_key}_master_excel_import_open"
        excel_up_ver_key = f"_{module_key}_master_excel_up_ver"
        excel_err_key = f"_{module_key}_master_excel_import_err"
        excel_note_key = f"_{module_key}_master_excel_import_note"
        excel_batch_key = f"_{module_key}_pending_excel_import_batch"
        excel_last_file_key = f"_{module_key}_master_excel_last_filename"
        excel_btn_key = f"{module_key}_btn_toggle_excel_import"
        guide_btn_key = f"{module_key}_btn_open_core_calc_guide"
        notice_btn_key = f"{module_key}_btn_open_important_notice"
        is_excel_open = bool(st.session_state.get(excel_open_key, False))

        # ── Vibrant Toolbar Button Styling (Emerald Excel Import + Royal-Blue Guide & Notice) ──
        st.markdown(
            f"""
            <style>
            div[class*="st-key-{excel_btn_key}"] button,
            .boq-excel-import-btn div[data-testid="stButton"] > button {{
              background: linear-gradient(135deg, #059669 0%, #10b981 100%) !important;
              color: #ffffff !important;
              border: 1.5px solid #047857 !important;
              border-radius: 8px !important;
              font-size: 14px !important;
              font-weight: 700 !important;
              padding: 8px 12px !important;
              min-height: 42px !important;
              box-shadow: 0 3px 10px rgba(5, 150, 105, 0.28) !important;
              transition: all 0.2s ease !important;
              white-space: nowrap !important;
            }}
            div[class*="st-key-{excel_btn_key}"] button p,
            div[class*="st-key-{excel_btn_key}"] button span,
            .boq-excel-import-btn div[data-testid="stButton"] > button p,
            .boq-excel-import-btn div[data-testid="stButton"] > button span {{
              color: #ffffff !important;
              font-size: 14px !important;
              font-weight: 700 !important;
              white-space: nowrap !important;
            }}
            div[class*="st-key-{excel_btn_key}"] button:hover,
            .boq-excel-import-btn div[data-testid="stButton"] > button:hover {{
              background: linear-gradient(135deg, #047857 0%, #059669 100%) !important;
              transform: translateY(-1px) !important;
            }}

            div[class*="st-key-{guide_btn_key}"] button,
            .boq-core-guide-btn div[data-testid="stButton"] > button {{
              background: linear-gradient(135deg, #1d4ed8 0%, #2563eb 100%) !important;
              color: #ffffff !important;
              border: 1.5px solid #1e40af !important;
              border-radius: 8px !important;
              font-size: 14px !important;
              font-weight: 700 !important;
              padding: 8px 12px !important;
              min-height: 42px !important;
              box-shadow: 0 3px 10px rgba(37, 99, 235, 0.30) !important;
              transition: all 0.2s ease !important;
              white-space: nowrap !important;
            }}
            div[class*="st-key-{guide_btn_key}"] button p,
            div[class*="st-key-{guide_btn_key}"] button span,
            .boq-core-guide-btn div[data-testid="stButton"] > button p,
            .boq-core-guide-btn div[data-testid="stButton"] > button span {{
              color: #ffffff !important;
              font-size: 14px !important;
              font-weight: 700 !important;
              white-space: nowrap !important;
            }}
            div[class*="st-key-{guide_btn_key}"] button:hover,
            .boq-core-guide-btn div[data-testid="stButton"] > button:hover {{
              background: linear-gradient(135deg, #1e40af 0%, #1d4ed8 100%) !important;
              transform: translateY(-1px) !important;
            }}

            div[class*="st-key-{notice_btn_key}"] button,
            .boq-important-notice-btn div[data-testid="stButton"] > button {{
              background: linear-gradient(135deg, #1d4ed8 0%, #2563eb 100%) !important;
              color: #ffffff !important;
              border: 1.5px solid #1e40af !important;
              border-radius: 8px !important;
              font-size: 14px !important;
              font-weight: 700 !important;
              padding: 8px 10px !important;
              min-height: 42px !important;
              box-shadow: 0 3px 10px rgba(37, 99, 235, 0.30) !important;
              transition: all 0.2s ease !important;
              white-space: nowrap !important;
            }}
            div[class*="st-key-{notice_btn_key}"] button p,
            div[class*="st-key-{notice_btn_key}"] button span,
            .boq-important-notice-btn div[data-testid="stButton"] > button p,
            .boq-important-notice-btn div[data-testid="stButton"] > button span {{
              color: #ffffff !important;
              font-size: 14px !important;
              font-weight: 700 !important;
              white-space: nowrap !important;
            }}
            div[class*="st-key-{notice_btn_key}"] button:hover,
            .boq-important-notice-btn div[data-testid="stButton"] > button:hover {{
              background: linear-gradient(135deg, #1e40af 0%, #1d4ed8 100%) !important;
              transform: translateY(-1px) !important;
            }}
            </style>
            """,
            unsafe_allow_html=True,
        )

        # ── Single-Row 4-Element Top Toolbar: Scope | Excel Import | Core Calc Guide | Important Notice ──
        col_scope, col_import, col_guide, col_notice = st.columns([1.05, 1.25, 1.45, 0.65], vertical_alignment="bottom")
        with col_scope:
            scope_keys = list(SCOPE_LABELS.keys())
            cur_scope_val = normalize_template_scope(st.session_state.get(scope_widget_key, "all"))
            if cur_scope_val not in scope_keys:
                cur_scope_val = "all"
            tpl_scope_in = st.selectbox(
                "🎯 نطاق القالب:",
                options=scope_keys,
                index=scope_keys.index(cur_scope_val),
                format_func=lambda k: SCOPE_LABELS[k],
                key=scope_widget_key,
            )
        with col_import:
            toggle_lbl = "🔼 إخفاء سحب الإكسيل" if is_excel_open else "📥 سحب بنود من جدول إكسيل"
            if st.button(
                toggle_lbl,
                key=excel_btn_key,
                type="secondary",
                use_container_width=True,
            ):
                st.session_state[excel_open_key] = not is_excel_open
                st.session_state.pop(excel_err_key, None)
                if is_excel_open:
                    st.session_state.pop(excel_last_file_key, None)
                st.session_state[keep_open_key] = True
                st.rerun()
        with col_guide:
            if st.button(
                "📘 طريقة حساب البنود الأساسية إنشاءات وتشطيبات",
                key=guide_btn_key,
                type="secondary",
                use_container_width=True,
            ):
                st.session_state[keep_open_key] = True
                _open_core_calc_guide_dialog(module_key)
        with col_notice:
            if st.button(
                "ℹ️ تنويه هام",
                key=notice_btn_key,
                type="secondary",
                use_container_width=True,
            ):
                st.session_state[keep_open_key] = True
                _open_important_notice_dialog(module_key)

        # Non-sticky top anchor above the instructional subtitle so ⬆️ reveals both the subtitle and row #1
        st.markdown(
            f'<style>'
            f'div.mboq-instructional-subtitle {{'
            f'color: #ffffff !important; font-size: 1.2em !important; font-weight: 600 !important; '
            f'line-height: 1.65 !important; direction: rtl !important; text-align: right !important; '
            f'position: relative !important; z-index: 2 !important; display: block !important; '
            f'margin: 6px 0 10px 0 !important;'
            f'}}'
            f'</style>'
            f'<div id="master-boq-top-anchor" class="mboq-top-anchor" data-mboq-module="{mod_esc}" '
            f'style="height:1px;width:100%;margin:0;padding:0;pointer-events:none;scroll-margin-top:16px;"></div>'
            f'<div dir="rtl" class="mboq-instructional-subtitle" style="'
            f'color: #ffffff !important; font-size: 1.2em !important; font-weight: 600; '
            f'line-height: 1.65; direction: rtl; text-align: right; '
            f'position: relative; z-index: 2; display: block; margin: 6px 0 10px 0;">'
            f'✏️ عدّل الأسعار والتوصيفات وتصنيف نوع البند (أساسي إنشاءات / أساسي تشطيبات / إضافي إنشاءات / إضافي تشطيبات) '
            f'مباشرة داخل الجدول أدناه، أو استخدم قائمة «نطاق القالب» للتصفية الفورية.'
            f'</div>',
            unsafe_allow_html=True,
        )

        excel_import_note = st.session_state.pop(excel_note_key, None)
        if excel_import_note:
            st.info(excel_import_note)

        if st.session_state.get(excel_open_key, False):
            excel_panel_key = f"{module_key}_master_excel_panel_box"
            up_ver = int(st.session_state.get(excel_up_ver_key, 0))
            uploader_key = f"{module_key}_master_excel_uploader_v{up_ver}"
            last_uploaded_fname = str(st.session_state.get(excel_last_file_key) or "").strip()

            req_pills_html = "".join(
                f'<span style="display:inline-block;margin:2px 3px;padding:2px 8px;border-radius:6px;'
                f'background:#ccfbf1;border:1px solid #14b8a6;'
                f'color:#115e59;font-size:0.79rem;font-weight:800;">{_html.escape(c)}</span>'
                for c in EXCEL_IMPORT_REQUIRED_COLS
            )

            st.markdown(
                f"""
                <style>
                div[class*="st-key-{excel_panel_key}"] {{
                  background: linear-gradient(135deg, #f0fdf4 0%, #ecfeff 100%) !important;
                  border: 1.5px solid #0d9488 !important;
                  border-right: 5px solid #059669 !important;
                  border-radius: 10px !important;
                  padding: 14px 18px !important;
                  margin: 10px 0 !important;
                  box-shadow: 0 4px 14px rgba(13, 148, 136, 0.12) !important;
                }}
                div[class*="st-key-{uploader_key}"] section[data-testid="stFileUploaderDropzone"] {{
                  background-color: #ffffff !important;
                  border: 1.5px dashed #0d9488 !important;
                  border-radius: 8px !important;
                  padding: 8px 12px !important;
                  min-height: 0 !important;
                  gap: 8px !important;
                  display: flex !important;
                  align-items: center !important;
                  justify-content: space-between !important;
                }}
                div[class*="st-key-{uploader_key}"] section[data-testid="stFileUploaderDropzone"] > div {{
                  color: #134e4a !important;
                  font-size: 13px !important;
                  font-weight: 700 !important;
                }}
                div[class*="st-key-{uploader_key}"] section[data-testid="stFileUploaderDropzone"] small,
                div[class*="st-key-{uploader_key}"] span[data-testid="stFileUploaderDropzoneInstructions"] small,
                div[class*="st-key-{uploader_key}"] div[data-testid="stFileUploaderDropzoneInstructions"] small {{
                  display: none !important;
                }}
                div[class*="st-key-{uploader_key}"] section[data-testid="stFileUploaderDropzone"] svg {{
                  color: #0d9488 !important;
                  fill: #0d9488 !important;
                }}
                div[class*="st-key-{uploader_key}"] section[data-testid="stFileUploaderDropzone"] button {{
                  background: linear-gradient(135deg, #0f766e 0%, #0d9488 100%) !important;
                  color: #ffffff !important;
                  border: none !important;
                  border-radius: 8px !important;
                  font-weight: 700 !important;
                  font-size: 14px !important;
                  padding: 8px 16px !important;
                  white-space: nowrap !important;
                  box-shadow: 0 2px 8px rgba(13, 148, 136, 0.28) !important;
                  transition: all 0.2s ease !important;
                }}
                div[class*="st-key-{uploader_key}"] section[data-testid="stFileUploaderDropzone"] button:hover {{
                  background: linear-gradient(135deg, #115e59 0%, #0f766e 100%) !important;
                  transform: translateY(-1px) !important;
                }}
                div[class*="st-key-{uploader_key}"] div[data-testid="stFileUploaderFile"],
                div[class*="st-key-{uploader_key}"] ul {{
                  display: none !important;
                }}
                </style>
                """,
                unsafe_allow_html=True,
            )

            with st.container(key=excel_panel_key):
                col_instructions, col_uploader = st.columns([1.45, 1.0], vertical_alignment="center")
                with col_instructions:
                    st.markdown(
                        f"""
                        <div dir="rtl" style="
                            direction: rtl;
                            text-align: right;
                            unicode-bidi: plaintext;
                            color: #134e4a;
                            font-size: 0.87rem;
                            line-height: 1.65;
                        ">
                            <div style="color:#0f766e;font-weight:900;font-size:0.95rem;margin-bottom:3px;">
                                📥 سحب بنود من جدول إكسيل (.xlsx / .xls)
                            </div>
                            <div style="color:#1e293b;font-weight:600;margin-bottom:5px;">
                                يجب أن يحتوي الصف الأول (العناوين) في ورقة الإكسيل الأولى على الأعمدة الستة التالية بالضبط:
                            </div>
                            <div>{req_pills_html}</div>
                        </div>
                        """,
                        unsafe_allow_html=True,
                    )
                with col_uploader:
                    if last_uploaded_fname:
                        sub_up, sub_fn = st.columns([1.15, 0.85], vertical_alignment="center")
                        with sub_up:
                            uploaded_excel = st.file_uploader(
                                "📂 اختر أو اسحب ملف الإكسيل (.xlsx / .xls) هنا:",
                                type=["xlsx", "xls"],
                                key=uploader_key,
                                label_visibility="collapsed",
                            )
                        with sub_fn:
                            st.markdown(
                                f"""
                                <div style="display:flex;align-items:center;justify-content:center;">
                                    <span title="{_html.escape(last_uploaded_fname)}" style="
                                        background-color: #dbeafe;
                                        color: #1e3a8a;
                                        border: 1px solid #93c5fd;
                                        border-radius: 6px;
                                        padding: 5px 12px;
                                        font-size: 14px;
                                        font-weight: 700;
                                        direction: ltr;
                                        display: inline-flex;
                                        align-items: center;
                                        gap: 6px;
                                        max-width: 100%;
                                        overflow: hidden;
                                        text-overflow: ellipsis;
                                        white-space: nowrap;
                                    ">📄 {_html.escape(last_uploaded_fname)}</span>
                                </div>
                                """,
                                unsafe_allow_html=True,
                            )
                    else:
                        uploaded_excel = st.file_uploader(
                            "📂 اختر أو اسحب ملف الإكسيل (.xlsx / .xls) هنا:",
                            type=["xlsx", "xls"],
                            key=uploader_key,
                            label_visibility="collapsed",
                        )

                excel_err_msg = st.session_state.get(excel_err_key)
                if excel_err_msg:
                    st.error(excel_err_msg)

                if uploaded_excel is not None:
                    raw_xl_bytes = uploaded_excel.getvalue()
                    up_fname = str(getattr(uploaded_excel, "name", "uploaded.xlsx"))
                    st.session_state[excel_last_file_key] = up_fname
                    existing_for_seq = cur_tpl.get("items", []) if isinstance(cur_tpl.get("items"), list) else []
                    ok_xl, parsed_xl_rows, xl_err = parse_master_boq_excel_upload(
                        raw_xl_bytes,
                        filename=up_fname,
                        existing_rows=existing_for_seq,
                    )
                    st.session_state[excel_up_ver_key] = up_ver + 1
                    st.session_state[keep_open_key] = True
                    if not ok_xl:
                        st.session_state[excel_err_key] = xl_err
                        st.session_state[excel_open_key] = True
                        st.rerun()
                    else:
                        st.session_state.pop(excel_err_key, None)
                        st.session_state[excel_open_key] = True
                        st.session_state["master_boq_edit_mode"] = True
                        st.session_state[excel_batch_key] = {
                            "batch_id": uuid.uuid4().hex[:8],
                            "target_opt": str(selected_opt),
                            "rows": parsed_xl_rows,
                        }
                        # Evaluate completeness & code uniqueness of merged table immediately to engage strict lock if needed
                        merged_preview = list(existing_for_seq) + list(parsed_xl_rows)
                        merged_duplicate_codes = find_duplicate_boq_codes(merged_preview)
                        merged_incomplete_codes = get_incomplete_boq_item_codes(merged_preview)
                        if merged_duplicate_codes or merged_incomplete_codes:
                            st.session_state["master_boq_has_duplicate_codes"] = bool(merged_duplicate_codes)
                            st.session_state["master_boq_duplicate_codes"] = list(merged_duplicate_codes)
                            st.session_state["master_boq_has_incomplete_rows"] = bool(merged_incomplete_codes)
                            st.session_state["master_boq_incomplete_codes"] = list(merged_incomplete_codes)
                            if "selected_module_idx" in st.session_state:
                                st.session_state["_master_boq_locked_module_idx"] = st.session_state["selected_module_idx"]
                            st.session_state["_master_boq_scroll_top_on_lock"] = True
                            request_master_boq_lock_alert()
                        else:
                            st.session_state["master_boq_has_duplicate_codes"] = False
                            st.session_state["master_boq_duplicate_codes"] = []
                            st.session_state["master_boq_has_incomplete_rows"] = False
                            st.session_state["master_boq_incomplete_codes"] = []
                            st.session_state.pop(lock_details_key, None)
                            st.session_state.pop("_master_boq_locked_module_idx", None)
                            st.session_state.pop("_master_boq_locked_module_name", None)
                            st.session_state[excel_note_key] = (
                                f"ℹ️ تم سحب {len(parsed_xl_rows)} بنداً بأكواد متسلسلة تلقائياً من الملف «{up_fname}» إلى الجدول — "
                                f"اضغط على «✅ اعتماد وحفظ التعديلات» لتأكيد الحفظ."
                            )
                            trigger_master_boq_upload_success(play_audio=True)
                        st.rerun()

        from modules.iframe_helper import render_html_iframe as _render_mboq_iframe

        pending_batch_obj = st.session_state.get(excel_batch_key)
        active_imported_batch = None
        if isinstance(pending_batch_obj, dict) and str(pending_batch_obj.get("target_opt")) == str(selected_opt):
            active_imported_batch = st.session_state.pop(excel_batch_key, None)

        extra_imported_cnt = len(active_imported_batch.get("rows", [])) if isinstance(active_imported_batch, dict) else 0

        committed_df_snap: pd.DataFrame = (
            st.session_state["master_boq_committed_df"]
            if isinstance(st.session_state.get("master_boq_committed_df"), pd.DataFrame)
            else _fresh_committed_df
        )
        committed_items_list: List[Dict[str, Any]] = _df_to_boq_rows(committed_df_snap)

        working_df_state = st.session_state.get("master_boq_working_df")
        editor_state_key = f"master_boq_editor_{module_key}_{normalize_template_scope(tpl_scope_in)}_{editor_ver}"
        if is_edit_mode and active_imported_batch is not None:
            table_source_items = cur_items_list
            working_base_df = _items_to_editor_df(
                list(cur_items_list) + list(active_imported_batch.get("rows", [])),
                default_category_hint=default_category_hint,
                default_item_type=ITEM_TYPE_CORE_STR,
            )
            latest_working_df = _get_latest_working_df(working_base_df, editor_state_key)
        elif is_edit_mode and isinstance(working_df_state, pd.DataFrame) and not working_df_state.empty:
            latest_working_df = _get_latest_working_df(working_df_state, editor_state_key)
            table_source_items = _df_to_boq_rows(latest_working_df)
        else:
            latest_working_df = _get_latest_working_df(committed_df_snap, editor_state_key) if is_edit_mode else committed_df_snap
            table_source_items = _df_to_boq_rows(latest_working_df) if is_edit_mode else cur_items_list

        pending_changes_count: int = (
            compute_master_boq_pending_changes(committed_df_snap, latest_working_df)
            if is_edit_mode
            else 0
        )

        # ── Edit Control & Approval Bar (Placed Directly Below Instructional Subtitle, Above Dark-Brown Table Header) ──
        safe_bar_key = f"{module_key}_master_boq_safe_lock_bar"
        enable_edit_btn_key = f"{module_key}_btn_enable_edit_mode"

        if not is_edit_mode:
            # State A — Locked Safe View (calm slate/teal status strip)
            st.markdown(
                f"""
                <style>
                div[class*="st-key-{safe_bar_key}"] {{
                  direction: rtl !important;
                  display: flex !important;
                  align-items: center !important;
                  justify-content: space-between !important;
                  padding: 10px 14px !important;
                  border-radius: 8px !important;
                  background: rgba(15, 23, 42, 0.75) !important;
                  border: 1px solid #38bdf8 !important;
                  margin-top: 2px !important;
                  margin-bottom: 10px !important;
                  box-shadow: 0 3px 12px rgba(14, 165, 233, 0.16) !important;
                }}
                div[class*="st-key-{safe_bar_key}"] > div[data-testid="stVerticalBlock"] {{
                  width: 100% !important;
                  gap: 0 !important;
                }}
                div[class*="st-key-{safe_bar_key}"] [data-testid="stHorizontalBlock"] {{
                  direction: rtl !important;
                  display: flex !important;
                  align-items: center !important;
                  justify-content: space-between !important;
                  width: 100% !important;
                  gap: 12px !important;
                }}
                div[class*="st-key-{safe_bar_key}"] [data-testid="stMarkdownContainer"] p {{
                  margin: 0 !important;
                }}
                div[class*="st-key-{enable_edit_btn_key}"] button {{
                  background: linear-gradient(135deg, #0284c7 0%, #0ea5e9 100%) !important;
                  color: #ffffff !important;
                  border: 1.5px solid #7dd3fc !important;
                  border-radius: 8px !important;
                  font-size: 14px !important;
                  font-weight: 800 !important;
                  padding: 7px 16px !important;
                  min-height: 38px !important;
                  box-shadow: 0 3px 10px rgba(14, 165, 233, 0.32) !important;
                  transition: all 0.18s ease !important;
                  white-space: nowrap !important;
                }}
                div[class*="st-key-{enable_edit_btn_key}"] button p,
                div[class*="st-key-{enable_edit_btn_key}"] button span {{
                  color: #ffffff !important;
                  font-size: 14px !important;
                  font-weight: 800 !important;
                  white-space: nowrap !important;
                }}
                div[class*="st-key-{enable_edit_btn_key}"] button:hover {{
                  background: linear-gradient(135deg, #0369a1 0%, #0284c7 100%) !important;
                  border-color: #bae6fd !important;
                  transform: translateY(-1px) !important;
                  box-shadow: 0 4px 14px rgba(14, 165, 233, 0.45) !important;
                }}
                </style>
                """,
                unsafe_allow_html=True,
            )
            with st.container(key=safe_bar_key):
                col_safe_status, col_safe_btn = st.columns([3.1, 1.0], vertical_alignment="center")
                with col_safe_status:
                    st.markdown(
                        '<div dir="rtl" class="mboq-safe-status-text" style="'
                        'direction: rtl; text-align: right; color: #e0f2fe; '
                        'font-size: 0.95rem; font-weight: 700; line-height: 1.5;">'
                        '🔒 الجدول في وضع العرض الآمن (محمي من التعديل أو المسح العشوائي بالماوس)'
                        '</div>',
                        unsafe_allow_html=True,
                    )
                with col_safe_btn:
                    if st.button(
                        "🔓 تفعيل وضع التعديل",
                        key=enable_edit_btn_key,
                        type="primary",
                        use_container_width=True,
                    ):
                        st.session_state["master_boq_working_df"] = committed_df_snap.copy()
                        st.session_state["master_boq_edit_mode"] = True
                        st.session_state[keep_open_key] = True
                        st.session_state["master_boq_anchor_scroll_after_save"] = True
                        st.session_state["master_boq_save_nonce"] = time.time()
                        st.rerun()
        else:
            # State B — Active Edit Mode (high-visibility amber/gold staging bar directly bound to live table iframe)
            if pending_changes_count > 0:
                _badge_text = f"⚠️ وضع التعديل مفعل — يوجد {pending_changes_count} تعديلات غير معتمدة بانتظار الحفظ"
                _badge_color = "#fef08a"
            else:
                _badge_text = "✏️ وضع التعديل مفعل — يمكنك تعديل الأسعار أو التوصيفات أو اسم البند الآن"
                _badge_color = "#fef3c7"

            _edit_bar_html = (
                f"<style>"
                f"div[data-testid=\"stElementContainer\"]:has(#mboq-staging-bar-{mod_esc}) {{"
                f"margin-bottom: 0 !important; padding-bottom: 0 !important; }}"
                f"#mboq-staging-bar-{mod_esc} {{"
                f"direction: rtl !important; display: flex !important; align-items: center !important;"
                f"justify-content: space-between !important; flex-wrap: wrap !important; gap: 12px !important;"
                f"padding: 9px 14px !important; border-radius: 8px !important;"
                f"background: rgba(120, 53, 15, 0.88) !important; border: 1.5px solid #fbbf24 !important;"
                f"margin-top: 0px !important; margin-bottom: 6px !important;"
                f"box-shadow: 0 4px 16px rgba(245, 158, 11, 0.25) !important; }}"
                f"#mboq-staging-bar-{mod_esc} .mboq-staging-actions {{"
                f"display: flex !important; align-items: center !important; gap: 10px !important;"
                f"flex-shrink: 0 !important; flex-wrap: wrap !important; }}"
                f"#mboq-bar-approve-btn-{mod_esc} {{"
                f"background: linear-gradient(135deg, #16a34a 0%, #15803d 100%) !important; color: #ffffff !important;"
                f"border: 1.5px solid #4ade80 !important; border-radius: 8px !important; font-family: inherit !important;"
                f"font-size: 14px !important; font-weight: 800 !important; padding: 8px 16px !important;"
                f"min-height: 38px !important; cursor: pointer !important;"
                f"box-shadow: 0 3px 10px rgba(22, 163, 74, 0.38) !important; transition: all 0.18s ease !important;"
                f"white-space: nowrap !important; }}"
                f"#mboq-bar-approve-btn-{mod_esc}:hover:not(:disabled) {{"
                f"background: linear-gradient(135deg, #15803d 0%, #166534 100%) !important;"
                f"border-color: #86efac !important; transform: translateY(-1px) !important;"
                f"box-shadow: 0 4px 14px rgba(34, 197, 94, 0.50) !important; }}"
                f"#mboq-bar-approve-btn-{mod_esc}:disabled {{ opacity: 0.72 !important; cursor: wait !important; }}"
                f"#mboq-bar-revert-btn-{mod_esc} {{"
                f"background: rgba(15, 23, 42, 0.88) !important; color: #fecaca !important;"
                f"border: 1.5px solid #f87171 !important; border-radius: 8px !important; font-family: inherit !important;"
                f"font-size: 14px !important; font-weight: 800 !important; padding: 8px 16px !important;"
                f"min-height: 38px !important; cursor: pointer !important;"
                f"box-shadow: 0 2px 8px rgba(239, 68, 68, 0.22) !important; transition: all 0.18s ease !important;"
                f"white-space: nowrap !important; }}"
                f"#mboq-bar-revert-btn-{mod_esc}:hover:not(:disabled) {{"
                f"background: rgba(153, 27, 27, 0.85) !important; border-color: #fca5a5 !important;"
                f"color: #ffffff !important; transform: translateY(-1px) !important; }}"
                f"#mboq-bar-revert-btn-{mod_esc}:disabled {{ opacity: 0.72 !important; cursor: wait !important; }}"
                f"</style>"
                f"<div id=\"master-boq-edit-control-bar\" style=\"margin:0;padding:0;\">"
                f"<div id=\"mboq-staging-bar-{mod_esc}\" dir=\"rtl\" class=\"mboq-staging-bar\">"
                f"<div id=\"mboq-staging-badge-{mod_esc}\" dir=\"rtl\" class=\"mboq-staging-badge\" "
                f"style=\"direction:rtl;text-align:right;color:{_badge_color};font-size:0.95rem;font-weight:800;line-height:1.5;flex:1 1 280px;\">"
                f"{_html.escape(_badge_text)}"
                f"</div>"
                f"<div class=\"mboq-staging-actions\">"
                f"<button type=\"button\" id=\"mboq-bar-approve-btn-{mod_esc}\" class=\"mboq-bar-approve-btn\" data-mboq-module=\"{mod_esc}\">✅ اعتماد وحفظ التعديلات</button>"
                f"<button type=\"button\" id=\"mboq-bar-revert-btn-{mod_esc}\" class=\"mboq-bar-revert-btn\" data-mboq-module=\"{mod_esc}\">↩️ تراجع وقفل الجدول</button>"
                f"</div>"
                f"</div>"
                f"<div id=\"mboq-inline-validation-alert-{mod_esc}\" dir=\"rtl\" style=\"display:none;direction:rtl;text-align:right;background:rgba(127,29,29,0.92);color:#fee2e2;border:1.5px solid #f87171;border-right:5px solid #ef4444;border-radius:8px;padding:10px 14px;margin-bottom:6px;font-size:0.92rem;font-weight:800;line-height:1.6;box-shadow:0 4px 14px rgba(220,38,38,0.28);\"></div>"
                f"</div>"
            )
            if hasattr(st, "html"):
                st.html(_edit_bar_html)
            else:
                st.markdown(_edit_bar_html, unsafe_allow_html=True)

        table_html = _build_master_boq_editable_table_html(
            table_source_items,
            module_key=module_key,
            selected_opt=str(selected_opt),
            is_new=False,
            template_title=CORE_TEMPLATE_NAME,
            default_category_hint=default_category_hint,
            sync_aria_lbl=sync_aria_lbl,
            sync_input_key=sync_input_key,
            name_widget_key="",
            editor_ver=editor_ver,
            default_existing_item_type=ITEM_TYPE_CORE_STR,
            active_scope_filter=str(tpl_scope_in),
            imported_batch=active_imported_batch,
            is_python_locked=is_incomplete_locked,
            python_incomplete_codes=list(st.session_state.get("master_boq_incomplete_codes") or []),
            python_duplicate_codes=list(st.session_state.get("master_boq_duplicate_codes") or []),
            show_inner_banner=True,
            banner_title=MASTER_BOQ_TABLE_HEADER_TITLE,
            is_edit_mode=is_edit_mode,
            committed_items=committed_items_list,
        )
        iframe_h = min(668, max(360, 184 + max(1, len(table_source_items) + extra_imported_cnt) * 68))
        _render_mboq_iframe(table_html, height=iframe_h, scrolling=False)
        st.markdown(
            f'<div id="master-boq-bottom-anchor" class="mboq-bottom-anchor" data-mboq-module="{mod_esc}" '
            f'style="height:1px;width:100%;margin:0;padding:0;pointer-events:none;scroll-margin-bottom:24px;"></div>',
            unsafe_allow_html=True,
        )
        _inject_master_boq_quick_nav_js(module_key, editor_ver=editor_ver)

        # Relocated strictly BELOW the table: all zero-height helper scripts (Edit-Mode Navigation Guard & BiDi Auto-Dir)
        _inject_parent_global_lock_guard(
            is_incomplete_locked,
            list(st.session_state.get("master_boq_incomplete_codes") or []),
            duplicate_codes=list(st.session_state.get("master_boq_duplicate_codes") or []),
            edit_mode=is_edit_mode,
        )
        inject_bidi_auto_dir_script()

        # Post-save / post-revert dual-scroll anchor: keep BOTH outer page scroll AND inner table scroll centered on the exact edited row
        _anchor_scroll_now = bool(st.session_state.pop("master_boq_anchor_scroll_after_save", False))
        _focus_target_obj = st.session_state.pop("master_boq_focus_target", None)
        _has_focus_target = isinstance(_focus_target_obj, dict) and bool(_focus_target_obj.get("code"))
        _should_run_anchor = _anchor_scroll_now or _has_focus_target
        _anchor_nonce = f"{st.session_state.get('master_boq_save_nonce', 0)}_{editor_ver}_{int(_should_run_anchor)}"
        _anchor_mod_js = json.dumps(str(module_key or ""), ensure_ascii=False)
        _focus_target_js = json.dumps(
            _focus_target_obj if _has_focus_target else None,
            ensure_ascii=False,
        ).replace("</", "<\\/")
        _render_zero_height_html(
            f"""<!-- mboq_scroll_anchor_{_anchor_nonce} -->
            <script>
            (function() {{
              try {{
                var pWin = window.parent || window;
                var pDoc = pWin.document || document;
                var modKey = {_anchor_mod_js};
                var shouldAnchor = {"true" if _should_run_anchor else "false"};
                var focusTarget = {_focus_target_js};

                function getMainScroller() {{
                  return pDoc.querySelector('section[data-testid="stMain"]')
                    || pDoc.querySelector('[data-testid="stAppViewContainer"]')
                    || pDoc.scrollingElement
                    || pDoc.documentElement;
                }}

                // Pre-click synchronous scroll lock (capture-phase pointerdown/click on Approve/Save & Revert)
                // Prevents ANY painted frame at scrollTop=0 during Streamlit rerun / iframe remount
                pWin.__boqEngagePreSaveScrollLock = function(explicitOuter, explicitInner) {{
                  try {{
                    var sc = getMainScroller();
                    var outerY = (typeof explicitOuter === 'number' && isFinite(explicitOuter))
                      ? explicitOuter
                      : (sc ? Math.round(sc.scrollTop || 0) : Math.round(pWin.scrollY || 0));
                    var innerY = (typeof explicitInner === 'number' && isFinite(explicitInner))
                      ? explicitInner
                      : parseInt((pWin.sessionStorage && pWin.sessionStorage.getItem('boq_db_inner_scroll_top')) || '0', 10) || 0;
                    pWin.__boqLockedScroll = {{ outer: outerY, inner: innerY, ts: Date.now() }};
                    pWin.__boqLockActive = true;
                    pWin.__boqLockUntil = Date.now() + 650;

                    if (pWin.__boqLockRafId) {{
                      try {{ pWin.cancelAnimationFrame(pWin.__boqLockRafId); }} catch (eC) {{}}
                    }}
                    var clampFrame = function() {{
                      if (!pWin.__boqLockActive || Date.now() > (pWin.__boqLockUntil || 0)) {{
                        pWin.__boqLockActive = false;
                        pWin.__boqLockRafId = null;
                        return;
                      }}
                      try {{
                        var sNow = getMainScroller();
                        if (sNow && pWin.__boqLockedScroll && pWin.__boqLockedScroll.outer > 20) {{
                          if (Math.abs((sNow.scrollTop || 0) - pWin.__boqLockedScroll.outer) > 4) {{
                            sNow.scrollTop = pWin.__boqLockedScroll.outer;
                          }}
                        }}
                      }} catch (eF) {{}}
                      var rfn = pWin.requestAnimationFrame || function(fn) {{ return setTimeout(fn, 16); }};
                      pWin.__boqLockRafId = rfn(clampFrame);
                    }};
                    clampFrame();
                  }} catch (e) {{}}
                }};

                if (!pWin.__boqPreSaveLockListenersInstalled) {{
                  pWin.__boqPreSaveLockListenersInstalled = true;
                  ['pointerdown', 'click'].forEach(function(evtNm) {{
                    pDoc.addEventListener(evtNm, function(ev) {{
                      try {{
                        var btn = ev.target && ev.target.closest
                          ? ev.target.closest('.mboq-bar-approve-btn, .mboq-bar-revert-btn')
                          : null;
                        if (btn && typeof pWin.__boqEngagePreSaveScrollLock === 'function') {{
                          pWin.__boqEngagePreSaveScrollLock();
                        }}
                      }} catch (e) {{}}
                    }}, true);
                  }});
                  var scGuard = getMainScroller();
                  var onScrollGuard = function() {{
                    if (!pWin.__boqLockActive || Date.now() > (pWin.__boqLockUntil || 0)) return;
                    try {{
                      var sNow = getMainScroller();
                      if (sNow && pWin.__boqLockedScroll && pWin.__boqLockedScroll.outer > 20) {{
                        if ((sNow.scrollTop || 0) < pWin.__boqLockedScroll.outer - 12) {{
                          sNow.scrollTop = pWin.__boqLockedScroll.outer;
                        }}
                      }}
                    }} catch (e) {{}}
                  }};
                  if (scGuard) scGuard.addEventListener('scroll', onScrollGuard, {{ passive: true }});
                  pWin.addEventListener('scroll', onScrollGuard, {{ passive: true }});
                }}

                // Continuously track outer scroll position in sessionStorage
                if (!pWin.__boqDbScrollTrackerInstalled) {{
                  pWin.__boqDbScrollTrackerInstalled = true;
                  var sc0 = getMainScroller();
                  var savePos = function() {{
                    try {{
                      if (pWin.__boqLockActive) return;
                      var sc = getMainScroller();
                      var topVal = sc ? (sc.scrollTop || 0) : (pWin.scrollY || 0);
                      if (topVal > 40) {{
                        pWin.sessionStorage.setItem('boq_db_scroll_top', String(Math.round(topVal)));
                      }}
                    }} catch (e) {{}}
                  }};
                  if (sc0) sc0.addEventListener('scroll', savePos, {{ passive: true }});
                  pWin.addEventListener('scroll', savePos, {{ passive: true }});
                }}

                if (!shouldAnchor) return;

                var userInteracted = false;
                var cancelOnUser = function() {{
                  userInteracted = true;
                  pWin.__boqLockActive = false;
                }};
                pWin.addEventListener('wheel', cancelOnUser, {{ passive: true, once: true }});
                pWin.addEventListener('touchstart', cancelOnUser, {{ passive: true, once: true }});

                function findDbSectionTarget() {{
                  var el = pDoc.querySelector('#master-boq-section-anchor[data-mboq-module="' + modKey + '"]')
                    || pDoc.getElementById('master-boq-section-anchor');
                  if (el) {{
                    var exp = el.closest('[data-testid="stExpander"]');
                    return exp || el;
                  }}
                  var marker = pDoc.querySelector('.ecp-master-boq-unlocked-zone');
                  return marker ? (marker.closest('[data-testid="stExpander"]') || marker) : null;
                }}

                function anchorToEditedRowOrDatabase(releaseLockAfter) {{
                  if (userInteracted) return;
                  try {{
                    var sc = getMainScroller();
                    var vh = pWin.innerHeight || pDoc.documentElement.clientHeight || 800;
                    var centeredRowY = null;

                    // 1. Center internal table scroll on the exact edited row (by كود البند / row_idx)
                    if (focusTarget && (focusTarget.code || typeof focusTarget.row_idx === 'number')) {{
                      var apiMap = pWin.__ecpMasterBoqNavApi || {{}};
                      var api = (modKey && apiMap[modKey]) || apiMap.__latest || null;
                      if (api && typeof api.scrollToItemCodeCentered === 'function') {{
                        var res = api.scrollToItemCodeCentered(focusTarget.code || '', focusTarget.row_idx);
                        if (res && typeof res.rowCenterY === 'number' && isFinite(res.rowCenterY)) {{
                          centeredRowY = res.rowCenterY;
                        }}
                      }} else {{
                        var gridSc = pDoc.querySelector('[data-testid="stDataFrameResizable"] .dvn-scroller, .dvn-scroller');
                        if (gridSc && typeof focusTarget.row_idx === 'number') {{
                          var estRowH = 36;
                          var targetY = 38 + focusTarget.row_idx * estRowH;
                          gridSc.scrollTop = Math.max(0, Math.round(targetY - (gridSc.clientHeight / 2) + (estRowH / 2)));
                          var gRect = gridSc.getBoundingClientRect();
                          centeredRowY = gRect.top + (gRect.height / 2);
                        }}
                      }}
                    }}

                    // 2. Finely adjust outer page scroll to center the edited row vertically in viewport (and update lock target)
                    if (centeredRowY !== null && sc) {{
                      var deltaY = centeredRowY - (vh / 2);
                      var newTop = Math.max(0, Math.round((sc.scrollTop || 0) + deltaY));
                      if (Math.abs(deltaY) > 6) {{
                        sc.scrollTop = newTop;
                      }}
                      pWin.__boqLockedScroll = {{ outer: newTop, inner: 0, ts: Date.now() }};
                      try {{ pWin.sessionStorage.setItem('boq_db_scroll_top', String(newTop)); }} catch (eS1) {{}}
                    }} else if (pWin.__boqLockedScroll && pWin.__boqLockedScroll.outer > 20 && sc) {{
                      sc.scrollTop = pWin.__boqLockedScroll.outer;
                    }} else {{
                      var target = findDbSectionTarget();
                      if (target && sc && typeof sc.getBoundingClientRect === 'function') {{
                        var tRect = target.getBoundingClientRect();
                        var scRect = sc.getBoundingClientRect();
                        var destTop = Math.max(0, Math.round((sc.scrollTop || 0) + (tRect.top - scRect.top) - 16));
                        sc.scrollTop = destTop;
                        pWin.__boqLockedScroll = {{ outer: destTop, inner: 0, ts: Date.now() }};
                      }}
                    }}

                    if (releaseLockAfter) {{
                      pWin.__boqLockActive = false;
                    }}

                    if (typeof pWin.__ecpMasterBoqOnParentScroll === 'function') {{
                      pWin.__ecpMasterBoqOnParentScroll();
                    }}
                  }} catch (e) {{}}
                }}

                var raf = pWin.requestAnimationFrame || function(fn) {{ return setTimeout(fn, 16); }};
                raf(function() {{
                  anchorToEditedRowOrDatabase(false);
                  raf(function() {{ anchorToEditedRowOrDatabase(false); }});
                }});
                setTimeout(function() {{ anchorToEditedRowOrDatabase(false); }}, 150);
                setTimeout(function() {{ anchorToEditedRowOrDatabase(false); }}, 350);
                setTimeout(function() {{ anchorToEditedRowOrDatabase(true); }}, 660);
              }} catch (e) {{}}
            }})();
            </script>
            """
        )

        if (is_incomplete_locked or is_edit_mode) and st.session_state.pop("_master_boq_scroll_top_on_lock", False):
            _render_zero_height_html(
                "<script>(function(){try{"
                "var p=window.parent||window,d=p.document||document;"
                "try{p.scrollTo({top:0,behavior:'instant'});}catch(e1){p.scrollTo(0,0);}"
                "var m=d.querySelector('section[data-testid=\"stMain\"]');"
                "if(m){m.scrollTop=0;}"
                "var appV=d.querySelector('[data-testid=\"stAppViewContainer\"]');"
                "if(appV){appV.scrollTop=0;}"
                "if(typeof p.__ecpMasterBoqOnParentScroll==='function'){setTimeout(p.__ecpMasterBoqOnParentScroll,40);}"
                "}catch(e){}})();</script>"
            )

    return store
