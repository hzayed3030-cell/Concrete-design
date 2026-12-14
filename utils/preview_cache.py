# -*- coding: utf-8 -*-
"""
Lightweight Project Floor-Plan Preview Thumbnail Cache (`utils/preview_cache.py`)
=================================================================================

Caches compact, low-resolution PNG floor-plan thumbnails (~30–70 KB, max width 640 px)
under `data/previews/` whenever Module 1 or Module 15 renders/saves a project, so the
standalone "المقايسة الهندسية الموحدة لعدة مشروعات" screen can preview any selected project
instantly in milliseconds without invoking heavy geometry/DXF rendering engines.
"""
from __future__ import annotations

import hashlib
import io
import os
import re
import tempfile
from typing import Any, Dict, Optional

_BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PREVIEWS_DIR = os.path.join(_BASE_DIR, "data", "previews")
THUMBNAIL_SCHEMA_VERSION = "v3_mod1_exact"
_SCHEMA_MARKER_PATH = os.path.join(PREVIEWS_DIR, ".schema_version")

# In-process deduplication cache {(project_name, scope): md5_hex} to avoid redundant disk writes
_LAST_WRITTEN_HASH: Dict[tuple, str] = {}


def is_preview_schema_current() -> bool:
    """Return True if the on-disk preview cache matches THUMBNAIL_SCHEMA_VERSION."""
    try:
        if os.path.isfile(_SCHEMA_MARKER_PATH):
            with open(_SCHEMA_MARKER_PATH, "r", encoding="utf-8") as mf:
                return mf.read().strip() == THUMBNAIL_SCHEMA_VERSION
    except Exception:
        pass
    return False


def mark_preview_schema_current() -> None:
    """Write THUMBNAIL_SCHEMA_VERSION marker to `data/previews/.schema_version`."""
    try:
        os.makedirs(PREVIEWS_DIR, exist_ok=True)
        with open(_SCHEMA_MARKER_PATH, "w", encoding="utf-8") as mf:
            mf.write(THUMBNAIL_SCHEMA_VERSION)
    except Exception:
        pass


def purge_stale_preview_thumbnails(force: bool = False) -> int:
    """Delete cached PNG thumbnails in `data/previews/` when schema version changes or `force=True`."""
    if not force and is_preview_schema_current():
        return 0
    removed = 0
    try:
        if os.path.isdir(PREVIEWS_DIR):
            for fname in os.listdir(PREVIEWS_DIR):
                if fname.lower().endswith(".png"):
                    fpath = os.path.join(PREVIEWS_DIR, fname)
                    try:
                        os.remove(fpath)
                        removed += 1
                    except Exception:
                        pass
        _LAST_WRITTEN_HASH.clear()
        mark_preview_schema_current()
    except Exception:
        pass
    return removed


def _safe_preview_slug(project_name: str) -> str:
    """Return a deterministic, collision-free Windows-safe filename stem for any project name."""
    raw = str(project_name or "project").strip()
    digest = hashlib.md5(raw.encode("utf-8")).hexdigest()[:10]
    ascii_part = re.sub(r"[^A-Za-z0-9]+", "_", raw).strip("_")[:32]
    return f"{ascii_part}_{digest}" if ascii_part else f"proj_{digest}"


def build_preview_thumbnail_path(project_name: str, module_scope: str) -> str:
    """Return deterministic path `data/previews/{safe_slug}_{mod1|mod15}.png`."""
    scope_norm = "mod15" if str(module_scope or "").strip().lower() in ("mod15", "module15", "finishing", "15") else "mod1"
    slug = _safe_preview_slug(project_name)
    return os.path.join(PREVIEWS_DIR, f"{slug}_{scope_norm}.png")


def get_project_preview_path(project_name: str, module_scope: str) -> Optional[str]:
    """Return cached thumbnail path if it exists on disk, else None (zero rendering)."""
    if not project_name:
        return None
    path = build_preview_thumbnail_path(project_name, module_scope)
    try:
        if os.path.isfile(path) and os.path.getsize(path) > 0:
            return path
    except Exception:
        pass
    return None


def save_project_preview_thumbnail(
    project_name: str,
    module_scope: str,
    png_bytes: bytes,
    max_width: int = 960,
) -> Optional[str]:
    """
    Compress & resize PNG bytes to a crisp medium-res thumbnail (max width 960 px, ~50–120 KB)
    and write atomically to `data/previews/`. Safe & fail-silent so it never interrupts saving.
    """
    if not project_name or not png_bytes:
        return None
    scope_norm = "mod15" if str(module_scope or "").strip().lower() in ("mod15", "module15", "finishing", "15") else "mod1"
    target_path = build_preview_thumbnail_path(project_name, scope_norm)

    try:
        src_hash = hashlib.md5(png_bytes).hexdigest()
        cache_key = (str(project_name), scope_norm)
        if _LAST_WRITTEN_HASH.get(cache_key) == src_hash and os.path.isfile(target_path):
            return target_path

        out_bytes = png_bytes
        try:
            from PIL import Image

            with Image.open(io.BytesIO(png_bytes)) as img:
                w, h = img.size
                if w > max_width and w > 0:
                    new_h = max(1, int(round(h * (float(max_width) / float(w)))))
                    resamp = getattr(Image, "Resampling", Image).LANCZOS
                    img = img.resize((max_width, new_h), resamp)
                if img.mode != "RGB":
                    bg = Image.new("RGB", img.size, (255, 255, 255))
                    if img.mode in ("RGBA", "LA"):
                        bg.paste(img, mask=img.split()[-1])
                        img = bg
                    else:
                        img = img.convert("RGB")
                # Quantize to crisp 256-color adaptive palette so 960px floor-plan thumbnails stay ~50-120 KB
                img_q = img.quantize(colors=256, method=getattr(Image, "Quantize", Image).MEDIANCUT)
                buf_out = io.BytesIO()
                img_q.save(buf_out, format="PNG", optimize=True)
                out_bytes = buf_out.getvalue()
        except Exception:
            out_bytes = png_bytes

        os.makedirs(PREVIEWS_DIR, exist_ok=True)
        tmp_path: Optional[str] = None
        try:
            fd, tmp_path = tempfile.mkstemp(prefix=".prev_", suffix=".tmp", dir=PREVIEWS_DIR)
            with os.fdopen(fd, "wb") as tf:
                tf.write(out_bytes)
            os.replace(tmp_path, target_path)
            _LAST_WRITTEN_HASH[cache_key] = src_hash
            return target_path
        except Exception:
            if tmp_path and os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except Exception:
                    pass
            return None
    except Exception:
        return None


def extract_project_preview_summary(project_name: str, module_scope: str) -> Dict[str, Any]:
    """
    Instantly extract lightweight geometric & BOQ summary metrics from saved `profiles.json`
    (no heavy geometry/DXF recomputation) for the preview modal header & legacy fallback card.
    """
    scope_norm = "mod15" if str(module_scope or "").strip().lower() in ("mod15", "module15", "finishing", "15") else "mod1"
    summary: Dict[str, Any] = {
        "project_name": project_name,
        "scope": scope_norm,
        "scope_label": "أعمال المباني والتشطيبات — Module 15" if scope_norm == "mod15" else "الأعمال الإنشائية — Module 1",
        "dim_x_m": 0.0,
        "dim_y_m": 0.0,
        "area_m2": 0.0,
        "n_axes_x": 0,
        "n_axes_y": 0,
        "elements_label": "الأعمدة",
        "elements_count": 0,
        "extra_metric_label": "",
        "extra_metric_value": "",
        "boq_items_count": 0,
        "updated_at": "—",
    }
    try:
        import modules.settings as S

        all_projs = S.get_all_projects()
        pinfo = all_projs.get(project_name, {}) if isinstance(all_projs, dict) else {}
        pdata = pinfo.get("data", {}) if isinstance(pinfo, dict) else {}
        summary["updated_at"] = str(pinfo.get("updated_at") or pinfo.get("last_used_at") or "—")[:16]

        if scope_norm == "mod1":
            n_lx = max(1, int(pdata.get("fs_n_lx", 2) or 2))
            n_ly = max(1, int(pdata.get("fs_n_ly", 2) or 2))
            lx_sum = sum(float(pdata.get(f"fs_lx_{i}", 6.0) or 6.0) for i in range(n_lx))
            ly_sum = sum(float(pdata.get(f"fs_ly_{j}", 6.0) or 6.0) for j in range(n_ly))
            c_l = float(pdata.get("fs_cant_left", 0.0) or 0.0)
            c_r = float(pdata.get("fs_cant_right", 0.0) or 0.0)
            c_t = float(pdata.get("fs_cant_top", 0.0) or 0.0)
            c_b = float(pdata.get("fs_cant_bottom", 0.0) or 0.0)
            dim_x = round(lx_sum + c_l + c_r, 2)
            dim_y = round(ly_sum + c_t + c_b, 2)
            placed = pdata.get("fs_placed_cols")
            removed = pdata.get("fs_removed_cols") or []
            bcols = pdata.get("fs_building_columns")
            if isinstance(bcols, list) and bcols:
                n_cols = len(bcols)
            elif isinstance(placed, list) and (placed or bool(pdata.get("fs_zero_col_mode", False))):
                rem_set = set(removed) if isinstance(removed, list) else set()
                n_cols = len([c for c in placed if c not in rem_set])
            else:
                rem_cnt = len(removed) if isinstance(removed, list) else 0
                n_cols = max(0, ((n_lx + 1) * (n_ly + 1)) - rem_cnt)
            floors = int(pdata.get("fs_n_floors", 1) or 1)
            ts_cm = float(pdata.get("fs_ts", pdata.get("fs_slab_thickness_cm", 22.0)) or 22.0)
            snap = pdata.get("mod1_boq_saved")
            boq_cnt = len(snap.get("records", [])) if isinstance(snap, dict) and isinstance(snap.get("records"), list) else 10

            summary.update({
                "dim_x_m": dim_x,
                "dim_y_m": dim_y,
                "area_m2": round(dim_x * dim_y, 2),
                "n_axes_x": n_lx + 1,
                "n_axes_y": n_ly + 1,
                "elements_label": "عدد الأعمدة",
                "elements_count": n_cols,
                "extra_metric_label": "الأدوار / سُمك البلاطة",
                "extra_metric_value": f"{floors} دور │ {ts_cm:.0f} سم",
                "boq_items_count": boq_cnt,
            })
        else:
            m15 = pdata.get("module_15_masonry_plaster", {}) if isinstance(pdata.get("module_15_masonry_plaster"), dict) else {}
            xs = m15.get("x_axes", [0.0, 4.0, 8.0])
            ys = m15.get("y_axes", [0.0, 3.0, 6.0])
            dim_x = round(float(xs[-1] - xs[0]), 2) if isinstance(xs, list) and len(xs) >= 2 else 0.0
            dim_y = round(float(ys[-1] - ys[0]), 2) if isinstance(ys, list) and len(ys) >= 2 else 0.0
            cols_placed = m15.get("col_placed", []) if isinstance(m15.get("col_placed"), list) else []
            cols_removed = m15.get("col_removed", []) if isinstance(m15.get("col_removed"), list) else []
            n_cols = max(0, len(cols_placed) - len(cols_removed))
            wt_dict = m15.get("wall_thickness") if isinstance(m15.get("wall_thickness"), dict) else {}
            wp_list = m15.get("walls_placed") if isinstance(m15.get("walls_placed"), list) else []
            ws_list = m15.get("wall_segments") if isinstance(m15.get("wall_segments"), list) else []
            n_walls = max(len(wt_dict), len(wp_list), len(ws_list))
            wins_raw = m15.get("windows")
            doors_raw = m15.get("doors")
            n_wins = len(wins_raw) if isinstance(wins_raw, (list, dict)) else 0
            n_doors = len(doors_raw) if isinstance(doors_raw, (list, dict)) else 0
            snap15 = pdata.get("mod15_boq_saved")
            boq_cnt = len(snap15.get("records", [])) if isinstance(snap15, dict) and isinstance(snap15.get("records"), list) else 22

            summary.update({
                "dim_x_m": dim_x,
                "dim_y_m": dim_y,
                "area_m2": round(dim_x * dim_y, 2),
                "n_axes_x": len(xs) if isinstance(xs, list) else 0,
                "n_axes_y": len(ys) if isinstance(ys, list) else 0,
                "elements_label": "الأعمدة / الحوائط",
                "elements_count": f"{n_cols} عمود │ {n_walls} حائط",
                "extra_metric_label": "الفتحات (شبابيك / أبواب)",
                "extra_metric_value": f"{n_wins} شباك │ {n_doors} باب",
                "boq_items_count": boq_cnt,
            })
    except Exception:
        pass
    return summary
