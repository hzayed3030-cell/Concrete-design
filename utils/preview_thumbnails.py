# -*- coding: utf-8 -*-
"""
Headless Batch & On-Demand Floor-Plan Thumbnail Generator (`utils/preview_thumbnails.py`)
=========================================================================================

Generates crisp, accurate, medium-resolution PNG floor-plan thumbnails (~50–120 KB, dpi=110)
directly from saved project JSON (`profiles.json`) by delegating to the REAL plotting engines:
  - Module 1: `modules.flat_slab.generate_flat_slab_sketch` (real grid axes, axis bubbles,
    void panels, drop beams, column transforms/shifts, confirmed models, and slab outline).
  - Module 15: `modules.module_15_masonry_plaster._draw_plan` (real grid axes, columns,
    25 cm outer walls, 12 cm internal partition walls, windows, doors, and dimensions)
    executed inside an isolated, thread-safe headless session-state proxy.

Guarantees:
  - Zero mutation of live `st.session_state` (100% headless-safe & UI-side-effect-free).
  - Always calls `plt.close(fig)` immediately after export to prevent memory buildup.
  - Enforces `THUMBNAIL_SCHEMA_VERSION = "v2_real_layout"` so stale broken PNGs are purged
    and regenerated automatically.
"""
from __future__ import annotations

import copy
import io
import os
import threading
from datetime import datetime
from typing import Any, Dict, List, Optional

from utils.preview_cache import (
    PREVIEWS_DIR,
    THUMBNAIL_SCHEMA_VERSION,
    build_preview_thumbnail_path,
    get_project_preview_path,
    is_preview_schema_current,
    mark_preview_schema_current,
    purge_stale_preview_thumbnails,
    save_project_preview_thumbnail,
)

# Serialize headless Module 15 state-proxy swaps so concurrent calls never collide
_M15_RENDER_LOCK = threading.Lock()


class _IsolatedStreamlitProxy:
    """Lightweight proxy for `streamlit` that isolates `st.session_state` into a private dict."""

    def __init__(self, real_st: Any, state_dict: Dict[str, Any]):
        self._real_st = real_st
        self.session_state = state_dict

    def __getattr__(self, name: str) -> Any:
        return getattr(self._real_st, name)


def get_project_thumbnail_path(project_id_or_name: str, module_scope: str) -> str:
    """Return canonical deterministic thumbnail path under `data/previews/` and ensure folder exists."""
    os.makedirs(PREVIEWS_DIR, exist_ok=True)
    return build_preview_thumbnail_path(project_id_or_name, module_scope)


def _parse_proj_ts(ts_str: Any) -> float:
    """Parse `YYYY-MM-DD HH:MM[:SS]` into epoch seconds, or 0.0 on failure."""
    s = str(ts_str or "").strip()
    if not s:
        return 0.0
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(s[: len(fmt) + 2].strip(), fmt).timestamp()
        except Exception:
            continue
    return 0.0


def _is_thumbnail_up_to_date(thumb_path: str, project_updated_at: Any) -> bool:
    if not is_preview_schema_current():
        return False
    if not os.path.isfile(thumb_path) or os.path.getsize(thumb_path) <= 0:
        return False
    proj_ts = _parse_proj_ts(project_updated_at)
    if proj_ts <= 0.0:
        return True
    try:
        return os.path.getmtime(thumb_path) >= proj_ts
    except Exception:
        return True


def _extract_mod1_dict(project_data: Dict[str, Any]) -> Dict[str, Any]:
    """Merge top-level and optional nested Module 1 sub-dictionaries safely."""
    merged: Dict[str, Any] = {}
    for sub_key in ("module1", "mod1", "structural", "flat_slab"):
        sub = project_data.get(sub_key)
        if isinstance(sub, dict):
            merged.update(sub)
    merged.update(project_data)
    return merged


def _extract_mod15_dict(project_data: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Locate Module 15 state dictionary from canonical or alias keys."""
    for key in ("module_15_masonry_plaster", "module15", "mod15", "masonry"):
        sub = project_data.get(key)
        if isinstance(sub, dict) and sub:
            return sub
    return None


def _extract_mod1_spans(pdata: Dict[str, Any]) -> tuple[List[float], List[float]]:
    """Extract exact architectural X/Y span lists matching `modules/flat_slab.py`."""
    n_lx_raw = pdata.get("fs_n_lx")
    n_ly_raw = pdata.get("fs_n_ly")

    lx_spans: List[float] = []
    ly_spans: List[float] = []

    if n_lx_raw is not None:
        try:
            n_lx = max(1, int(n_lx_raw))
            lx_spans = [max(0.5, float(pdata.get(f"fs_lx_{i}", 6.0) or 6.0)) for i in range(n_lx)]
        except Exception:
            lx_spans = []
    if not lx_spans:
        raw_list = pdata.get("_fs_saved_Lx_spans") or pdata.get("fs_Lx_spans")
        if isinstance(raw_list, list) and raw_list:
            lx_spans = [max(0.5, float(v or 6.0)) for v in raw_list]

    if n_ly_raw is not None:
        try:
            n_ly = max(1, int(n_ly_raw))
            ly_spans = [max(0.5, float(pdata.get(f"fs_ly_{j}", 6.0) or 6.0)) for j in range(n_ly)]
        except Exception:
            ly_spans = []
    if not ly_spans:
        raw_list_y = pdata.get("_fs_saved_Ly_spans") or pdata.get("fs_Ly_spans")
        if isinstance(raw_list_y, list) and raw_list_y:
            ly_spans = [max(0.5, float(v or 6.0)) for v in raw_list_y]

    return lx_spans, ly_spans


def hydrate_mod1_state_from_project(project_json: Dict[str, Any]) -> Dict[str, Any]:
    """
    Mirror Module 1's own project-loading routine 1-for-1 from a saved project JSON dict.
    Handles both flat top-level keys (`fs_*`) and optional nested sub-dictionaries
    (`data`, `module1`, `mod1`, `structural`, `flat_slab`, `state`, `inputs`).
    Returns a clean, complete parameter dictionary ready for `modules.flat_slab`.
    """
    if not isinstance(project_json, dict):
        return {}

    raw_data = project_json.get("data") if isinstance(project_json.get("data"), dict) else project_json
    pdata = _extract_mod1_dict(raw_data)
    for extra_sub in ("state", "inputs"):
        sub = raw_data.get(extra_sub)
        if isinstance(sub, dict):
            for k, v in sub.items():
                pdata.setdefault(k, v)

    lx_spans, ly_spans = _extract_mod1_spans(pdata)
    cantilevers = {
        "left": max(0.0, float(pdata.get("fs_cant_left", 0.0) or 0.0)),
        "right": max(0.0, float(pdata.get("fs_cant_right", 0.0) or 0.0)),
        "bottom": max(0.0, float(pdata.get("fs_cant_bottom", 0.0) or 0.0)),
        "top": max(0.0, float(pdata.get("fs_cant_top", 0.0) or 0.0)),
    }

    bc_col = float(pdata.get("fs_col_b", 30.0) or 30.0)
    tc_col = float(pdata.get("fs_col_c", pdata.get("fs_col_t", 60.0)) or 60.0)
    ts_initial = float(pdata.get("fs_ts", pdata.get("fs_slab_thickness_cm", 22.0)) or 22.0)
    n_floors = max(1, int(pdata.get("fs_n_floors", 1) or 1))

    zero_col_mode = bool(pdata.get("fs_zero_col_mode", False))
    placed_cols_raw = pdata.get("fs_placed_cols", None)
    if not isinstance(placed_cols_raw, list) and placed_cols_raw is not None:
        placed_cols_raw = None
    if zero_col_mode and placed_cols_raw is None:
        placed_cols_raw = []

    col_props = copy.deepcopy(pdata.get("fs_col_props")) if isinstance(pdata.get("fs_col_props"), dict) else {}
    removed_raw = pdata.get("fs_removed_cols") if isinstance(pdata.get("fs_removed_cols"), list) else []
    voids_raw = pdata.get("fs_void_panels") if isinstance(pdata.get("fs_void_panels"), list) else []
    col_transforms = copy.deepcopy(pdata.get("fs_col_transforms")) if isinstance(pdata.get("fs_col_transforms"), dict) else {}
    edge_columns = copy.deepcopy(pdata.get("fs_edge_columns")) if isinstance(pdata.get("fs_edge_columns"), dict) else {}
    drop_beams = copy.deepcopy(pdata.get("fs_drop_beams")) if isinstance(pdata.get("fs_drop_beams"), list) else []
    confirmed_col_dims = copy.deepcopy(pdata.get("fs_confirmed_col_dims")) if isinstance(pdata.get("fs_confirmed_col_dims"), dict) else {}

    return {
        "lx_spans": lx_spans,
        "ly_spans": ly_spans,
        "cantilevers": cantilevers,
        "bc_col": bc_col,
        "tc_col": tc_col,
        "ts_initial": ts_initial,
        "n_floors": n_floors,
        "zero_col_mode": zero_col_mode,
        "placed_cols_raw": placed_cols_raw,
        "col_props": col_props,
        "removed_raw": removed_raw,
        "voids_raw": voids_raw,
        "col_transforms": col_transforms,
        "edge_columns": edge_columns,
        "drop_beams": drop_beams,
        "confirmed_col_dims": confirmed_col_dims,
        "show_panel_labels": bool(pdata.get("fs_show_panel_labels", True)),
        "show_col_labels": bool(pdata.get("fs_show_col_labels", True)),
        "show_beam_labels": bool(pdata.get("fs_show_beam_labels", True)),
    }


def build_and_save_mod1_thumbnail(project_data: Dict[str, Any], project_key: str) -> Optional[str]:
    """
    Headless Module 1 structural layout thumbnail renderer (`v3_mod1_exact`).
    Delegates directly to `modules.flat_slab.generate_flat_slab_sketch` using
    `hydrate_mod1_state_from_project` without disturbing live `st.session_state`.
    """
    if not isinstance(project_data, dict) or not project_key:
        return None

    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        import modules.flat_slab as fs

        h = hydrate_mod1_state_from_project(project_data)
        lx_spans = h.get("lx_spans") or []
        ly_spans = h.get("ly_spans") or []
        if not lx_spans or not ly_spans:
            return None

        cantilevers = h["cantilevers"]
        bc_col = h["bc_col"]
        tc_col = h["tc_col"]
        ts_initial = h["ts_initial"]
        n_floors = h["n_floors"]
        zero_col_mode = h["zero_col_mode"]
        placed_cols_raw = h["placed_cols_raw"]
        col_props = h["col_props"]
        removed_raw = h["removed_raw"]
        voids_raw = h["voids_raw"]
        col_transforms = h["col_transforms"]
        edge_columns = h["edge_columns"]
        drop_beams = h["drop_beams"]
        confirmed_col_dims = h["confirmed_col_dims"]
        show_panel_labels = h["show_panel_labels"]
        show_col_labels = h["show_col_labels"]
        show_beam_labels = h["show_beam_labels"]

        # Validate persisted column & panel IDs against actual grid
        all_cols_ref, _, _, _, _ = fs.get_flat_slab_columns(
            lx_spans,
            ly_spans,
            bc_cm=bc_col,
            tc_cm=tc_col,
            col_transforms=col_transforms,
            edge_columns=edge_columns,
            col_props=col_props,
        )
        valid_orig_ids = {c["orig_id"] for c in all_cols_ref}
        confirmed_removals = [cid for cid in removed_raw if cid in valid_orig_ids]

        orig_panels = fs.get_flat_slab_panels(lx_spans, ly_spans)
        valid_panel_ids = {p["id"] for p in orig_panels}
        confirmed_voids = [pid for pid in voids_raw if pid in valid_panel_ids]
        void_boxes = [
            (p["x1"], p["x2"], p["y1"], p["y2"], p["area"])
            for p in orig_panels
            if p["id"] in set(confirmed_voids)
        ]

        # Build active columns with selective placement & removals applied
        active_cols, all_cols, _, _, _ = fs.get_flat_slab_columns(
            lx_spans,
            ly_spans,
            bc_cm=bc_col,
            tc_cm=tc_col,
            removed_ids=set(confirmed_removals),
            col_transforms=col_transforms,
            edge_columns=edge_columns,
            placed_cols=placed_cols_raw,
            zero_col_mode=zero_col_mode,
            col_props=col_props,
        )

        # Synchronize confirmed column model dimensions if saved
        if isinstance(confirmed_col_dims, dict) and confirmed_col_dims:
            eff_dims: Dict[str, Dict[str, float]] = {}
            for mk, dims in confirmed_col_dims.items():
                if isinstance(dims, dict):
                    eff_dims[mk] = {
                        "b": float(dims.get("b", bc_col) or bc_col),
                        "t": float(dims.get("t", tc_col) or tc_col),
                    }
            if eff_dims:
                try:
                    fs.sync_all_columns_with_models(active_cols, eff_dims)
                    fs.sync_all_columns_with_models(all_cols, eff_dims)
                    for c in active_cols:
                        c_type = c.get("type", "Interior")
                        c_mark = c.get("model_mark", "C1")
                        dims = eff_dims.get(c_type) or eff_dims.get(c_mark)
                        if dims:
                            for k in (c.get("orig_id"), f"{c['i']},{c['j']}", c.get("id")):
                                if k:
                                    col_props.setdefault(k, {})
                                    col_props[k]["b_cm"] = float(dims["b"])
                                    col_props[k]["t_cm"] = float(dims["t"])
                except Exception:
                    pass

        effective_removed_ids = {c["orig_id"] for c in all_cols if c.get("removed")}

        # Isolate st.session_state write inside generate_flat_slab_sketch
        orig_fs_st = fs.st
        fig = None
        try:
            fs.st = _IsolatedStreamlitProxy(orig_fs_st, {})
            fig = fs.generate_flat_slab_sketch(
                lx_spans,
                ly_spans,
                cantilevers,
                ts_initial=ts_initial,
                n_floors=n_floors,
                col_w_cm=bc_col,
                col_d_cm=tc_col,
                removed_col_ids=effective_removed_ids,
                void_panel_ids=set(confirmed_voids),
                col_transforms=col_transforms,
                edge_columns=edge_columns,
                void_boxes=void_boxes,
                col_props=col_props,
                show_add_markers=False,
                drop_beams=drop_beams,
                show_panel_labels=show_panel_labels,
                show_col_labels=show_col_labels,
                show_beam_labels=show_beam_labels,
                active_cols=active_cols,
            )
        finally:
            fs.st = orig_fs_st

        if fig is None:
            return None

        try:
            fig.patch.set_facecolor("#ffffff")
            for ax in fig.axes:
                ax.set_facecolor("#ffffff")
                ax.set_aspect("equal", adjustable="box")

            buf = io.BytesIO()
            fig.savefig(
                buf,
                format="png",
                dpi=120,
                facecolor="#ffffff",
                bbox_inches="tight",
                pad_inches=0.22,
            )
            buf.seek(0)
            return save_project_preview_thumbnail(project_key, "mod1", buf.getvalue(), max_width=1080)
        finally:
            plt.close(fig)
    except Exception:
        return None


def build_and_save_mod15_thumbnail(project_data: Dict[str, Any], project_key: str) -> Optional[str]:
    """
    Headless Module 15 architectural/masonry floor-plan thumbnail renderer.
    Delegates directly to `modules.module_15_masonry_plaster._draw_plan(with_dim=True)`
    inside a thread-safe isolated session-state proxy built from saved project JSON.
    """
    if not isinstance(project_data, dict) or not project_key:
        return None

    m15_raw = _extract_mod15_dict(project_data)
    if not isinstance(m15_raw, dict):
        return None

    xs = m15_raw.get("x_axes") or []
    ys = m15_raw.get("y_axes") or []
    if not isinstance(xs, list) or not isinstance(ys, list) or len(xs) < 2 or len(ys) < 2:
        return None

    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        import modules.settings as S
        import modules.module_15_masonry_plaster as m15

        cfg_copy = copy.deepcopy(project_data)
        cfg_copy["module_15_masonry_plaster"] = copy.deepcopy(m15_raw)

        with _M15_RENDER_LOCK:
            fake_state: Dict[str, Any] = {"cfg": cfg_copy}
            orig_m15_st = m15.st
            orig_s_st = S.st
            try:
                proxy = _IsolatedStreamlitProxy(orig_m15_st, fake_state)
                m15.st = proxy
                S.st = proxy

                S._ensure_module15_state(cfg_copy)
                m15._init_state()
                buf = m15._draw_plan(with_dim=True, save_preview_cache=False)
                png_bytes = buf.getvalue() if buf is not None else b""
            finally:
                m15.st = orig_m15_st
                S.st = orig_s_st
                try:
                    plt.close("all")
                except Exception:
                    pass

        if not png_bytes:
            return None
        return save_project_preview_thumbnail(project_key, "mod15", png_bytes, max_width=960)
    except Exception:
        return None


def ensure_project_thumbnail(
    project_name: str,
    module_scope: str,
    project_data: Optional[Dict[str, Any]] = None,
    force: bool = False,
) -> Optional[str]:
    """
    Ensure a valid, up-to-date cached preview PNG exists for `(project_name, module_scope)`.
    Automatically purges stale thumbnails if THUMBNAIL_SCHEMA_VERSION changed.
    """
    if not project_name:
        return None

    if not is_preview_schema_current():
        purge_stale_preview_thumbnails(force=True)
        force = True

    if not force:
        existing = get_project_preview_path(project_name, module_scope)
        if existing:
            return existing

    pdata = project_data
    if not isinstance(pdata, dict):
        try:
            import modules.settings as S

            pinfo = (S.get_all_projects() or {}).get(project_name, {})
            pdata = pinfo.get("data", {}) if isinstance(pinfo, dict) else {}
        except Exception:
            pdata = {}

    if not isinstance(pdata, dict) or not pdata:
        return None

    scope_norm = "mod15" if str(module_scope or "").strip().lower() in ("mod15", "module15", "finishing", "15") else "mod1"
    if scope_norm == "mod15":
        return build_and_save_mod15_thumbnail(pdata, project_name)
    return build_and_save_mod1_thumbnail(pdata, project_name)


def sync_all_project_thumbnails(force: bool = False) -> Dict[str, int]:
    """
    Batch-generate and cache floor-plan thumbnails for all existing saved projects
    whose thumbnail PNG is missing, stale (schema mismatch), or older than `updated_at`.
    """
    stats = {"mod1_generated": 0, "mod15_generated": 0, "skipped": 0, "purged": 0}
    try:
        if force or not is_preview_schema_current():
            stats["purged"] = purge_stale_preview_thumbnails(force=True)
            force = True

        import modules.settings as S

        all_projects = S.get_all_projects()
        if not isinstance(all_projects, dict):
            return stats

        os.makedirs(PREVIEWS_DIR, exist_ok=True)
        for pname, pinfo in all_projects.items():
            if not isinstance(pinfo, dict):
                continue
            pdata = pinfo.get("data", {})
            if not isinstance(pdata, dict):
                continue

            updated_at = pinfo.get("updated_at") or pinfo.get("last_used_at") or ""
            trash = pdata.get("deleted_modules_trash", {})
            deleted_idxs = {int(k) for k in trash.keys() if str(k).isdigit()} if isinstance(trash, dict) else set()
            enabled_raw = pdata.get("enabled_modules")
            if isinstance(enabled_raw, list) and len(enabled_raw) > 0:
                enabled_set = {int(x) for x in enabled_raw if str(x).isdigit()} - deleted_idxs
            else:
                enabled_set = {0, 14} - deleted_idxs

            # 1. Module 1 thumbnail
            has_mod1 = (0 in enabled_set) or ("mod1_boq_saved" in pdata) or ("fs_n_lx" in pdata)
            if has_mod1:
                p1_path = get_project_thumbnail_path(pname, "mod1")
                if force or not _is_thumbnail_up_to_date(p1_path, updated_at):
                    if build_and_save_mod1_thumbnail(pdata, pname):
                        stats["mod1_generated"] += 1
                else:
                    stats["skipped"] += 1

            # 2. Module 15 thumbnail
            m15_d = _extract_mod15_dict(pdata)
            has_mod15 = (
                (14 in enabled_set)
                or ("mod15_boq_saved" in pdata)
                or (isinstance(m15_d, dict) and bool(m15_d.get("col_placed")))
            )
            if has_mod15:
                p15_path = get_project_thumbnail_path(pname, "mod15")
                if force or not _is_thumbnail_up_to_date(p15_path, updated_at):
                    if build_and_save_mod15_thumbnail(pdata, pname):
                        stats["mod15_generated"] += 1
                else:
                    stats["skipped"] += 1

        mark_preview_schema_current()
    except Exception:
        pass
    return stats


# Spec-compatible alias
generate_all_missing_project_thumbnails = sync_all_project_thumbnails
