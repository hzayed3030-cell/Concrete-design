# -*- coding: utf-8 -*-
"""
Headless Batch & On-Demand Floor-Plan Thumbnail Generator (`utils/preview_thumbnails.py`)
=========================================================================================

Generates lightweight, low-resolution PNG floor-plan thumbnails (~30–70 KB, max width 640 px)
directly from saved project JSON (`profiles.json`) for:
  - Module 1 (Structural Works: axes, slab outline, footings, tie beams, columns)
  - Module 15 (Masonry & Plastering Works: axes, columns, 25 cm & 12 cm walls, openings)

Guarantees:
  - Zero dependency on `st.session_state` (100% headless-safe).
  - Always calls `plt.close(fig)` immediately after export to prevent memory buildup.
  - Uses the exact canonical path from `utils.preview_cache` (`data/previews/{slug}_{mod1|mod15}.png`).
  - Skips projects whose cached PNG already exists and is newer than the project's last update.
"""
from __future__ import annotations

import io
import os
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from utils.preview_cache import (
    PREVIEWS_DIR,
    build_preview_thumbnail_path,
    get_project_preview_path,
    save_project_preview_thumbnail,
)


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
            return datetime.strptime(s[:len(fmt) + 2].strip(), fmt).timestamp()
        except Exception:
            continue
    return 0.0


def _is_thumbnail_up_to_date(thumb_path: str, project_updated_at: Any) -> bool:
    if not os.path.isfile(thumb_path) or os.path.getsize(thumb_path) <= 0:
        return False
    proj_ts = _parse_proj_ts(project_updated_at)
    if proj_ts <= 0.0:
        return True
    try:
        return os.path.getmtime(thumb_path) >= proj_ts
    except Exception:
        return True


def _col_label_y(idx: int) -> str:
    alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    if 0 <= idx < len(alphabet):
        return alphabet[idx]
    return f"Y{idx + 1}"


def build_and_save_mod1_thumbnail(project_data: Dict[str, Any], project_key: str) -> Optional[str]:
    """
    Headless lightweight Module 1 structural layout schematic renderer.
    Draws X/Y axes, slab outline with cantilevers, footing pads, tie beams, and RC columns.
    Returns saved PNG path or None if geometry is empty.
    """
    if not isinstance(project_data, dict) or not project_key:
        return None

    try:
        n_lx = max(1, int(project_data.get("fs_n_lx", 0) or 0))
        n_ly = max(1, int(project_data.get("fs_n_ly", 0) or 0))
        lx_spans = [max(0.5, float(project_data.get(f"fs_lx_{i}", 6.0) or 6.0)) for i in range(n_lx)]
        ly_spans = [max(0.5, float(project_data.get(f"fs_ly_{j}", 6.0) or 6.0)) for j in range(n_ly)]
        if not lx_spans or not ly_spans:
            return None

        xs = [0.0]
        for sp in lx_spans:
            xs.append(round(xs[-1] + sp, 4))
        ys = [0.0]
        for sp in ly_spans:
            ys.append(round(ys[-1] + sp, 4))

        c_l = max(0.0, float(project_data.get("fs_cant_left", 0.0) or 0.0))
        c_r = max(0.0, float(project_data.get("fs_cant_right", 0.0) or 0.0))
        c_b = max(0.0, float(project_data.get("fs_cant_bottom", 0.0) or 0.0))
        c_t = max(0.0, float(project_data.get("fs_cant_top", 0.0) or 0.0))

        # Active column grid points
        placed_raw = project_data.get("fs_placed_cols")
        deleted_raw = project_data.get("fs_deleted_cols") or []
        deleted_set = set()
        if isinstance(deleted_raw, list):
            for item in deleted_raw:
                if isinstance(item, (list, tuple)) and len(item) >= 2:
                    deleted_set.add((int(item[0]), int(item[1])))

        cols_ij: List[Tuple[int, int]] = []
        if isinstance(placed_raw, list) and len(placed_raw) > 0:
            for item in placed_raw:
                if isinstance(item, (list, tuple)) and len(item) >= 2:
                    ci, cj = int(item[0]), int(item[1])
                    if 0 <= ci < len(xs) and 0 <= cj < len(ys) and (ci, cj) not in deleted_set:
                        cols_ij.append((ci, cj))
                elif isinstance(item, dict) and "i" in item and "j" in item:
                    ci, cj = int(item["i"]), int(item["j"])
                    if 0 <= ci < len(xs) and 0 <= cj < len(ys) and (ci, cj) not in deleted_set:
                        cols_ij.append((ci, cj))
        elif not bool(project_data.get("fs_zero_col_mode", False)):
            for ci in range(len(xs)):
                for cj in range(len(ys)):
                    if (ci, cj) not in deleted_set:
                        cols_ij.append((ci, cj))

        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        from matplotlib.patches import Rectangle

        total_w = xs[-1] + c_l + c_r
        total_h = ys[-1] + c_b + c_t
        aspect = total_h / max(total_w, 1.0)
        fig_w = 8.0
        fig_h = max(4.2, min(6.6, fig_w * max(0.5, min(aspect * 1.05, 0.9))))

        fig, ax = plt.subplots(figsize=(fig_w, fig_h), dpi=80)
        try:
            fig.patch.set_facecolor("#ffffff")
            ax.set_facecolor("#f8fafc")

            # 1. Slab outline
            slab_x0, slab_y0 = -c_l, -c_b
            ax.add_patch(
                Rectangle(
                    (slab_x0, slab_y0),
                    total_w,
                    total_h,
                    facecolor="#e0f2fe",
                    edgecolor="#0284c7",
                    linewidth=2.0,
                    zorder=1,
                )
            )

            pad = max(1.1, max(total_w, total_h) * 0.10)

            # 2. Structural Grid Axes & Bubbles
            for idx_x, xv in enumerate(xs):
                ax.plot([xv, xv], [slab_y0 - pad * 0.45, slab_y0 + total_h + pad * 0.45],
                        color="#94a3b8", linestyle="--", linewidth=0.85, zorder=2)
                ax.text(
                    xv, slab_y0 + total_h + pad * 0.62, str(idx_x + 1),
                    ha="center", va="center", fontsize=8.5, fontweight="bold", color="#0f172a",
                    bbox=dict(boxstyle="circle,pad=0.22", facecolor="#fef08a", edgecolor="#ca8a04", linewidth=1.0),
                    zorder=6,
                )
                if idx_x < len(xs) - 1:
                    mid_x = 0.5 * (xs[idx_x] + xs[idx_x + 1])
                    ax.text(
                        mid_x, slab_y0 - pad * 0.55, f"{xs[idx_x + 1] - xs[idx_x]:.2f}m",
                        ha="center", va="center", fontsize=7.5, fontweight="bold", color="#0369a1",
                    )

            for idx_y, yv in enumerate(ys):
                ax.plot([slab_x0 - pad * 0.45, slab_x0 + total_w + pad * 0.45], [yv, yv],
                        color="#94a3b8", linestyle="--", linewidth=0.85, zorder=2)
                ax.text(
                    slab_x0 - pad * 0.62, yv, _col_label_y(idx_y),
                    ha="center", va="center", fontsize=8.5, fontweight="bold", color="#0f172a",
                    bbox=dict(boxstyle="circle,pad=0.22", facecolor="#bae6fd", edgecolor="#0284c7", linewidth=1.0),
                    zorder=6,
                )
                if idx_y < len(ys) - 1:
                    mid_y = 0.5 * (ys[idx_y] + ys[idx_y + 1])
                    ax.text(
                        slab_x0 + total_w + pad * 0.55, mid_y, f"{ys[idx_y + 1] - ys[idx_y]:.2f}m",
                        ha="center", va="center", rotation=90, fontsize=7.5, fontweight="bold", color="#0369a1",
                    )

            # 3. Tie beams / ground beams between adjacent columns along same axis
            col_set = set(cols_ij)
            for (ci, cj) in cols_ij:
                # Connect to next column along +X on same Y row
                for ni in range(ci + 1, len(xs)):
                    if (ni, cj) in col_set:
                        ax.plot([xs[ci], xs[ni]], [ys[cj], ys[cj]], color="#64748b", linewidth=2.2, alpha=0.65, zorder=3)
                        break
                # Connect to next column along +Y on same X col
                for nj in range(cj + 1, len(ys)):
                    if (ci, nj) in col_set:
                        ax.plot([xs[ci], xs[ci]], [ys[cj], ys[nj]], color="#64748b", linewidth=2.2, alpha=0.65, zorder=3)
                        break

            # 4. Footing schematic pads & RC columns
            col_b_m = max(0.25, float(project_data.get("fs_col_b", 30.0) or 30.0) / 100.0)
            col_t_m = max(0.30, float(project_data.get("fs_col_t", 60.0) or 60.0) / 100.0)
            ftg_w = max(1.1, col_t_m * 2.1)
            ftg_h = max(1.0, col_b_m * 3.0)
            for (ci, cj) in cols_ij:
                cx, cy = xs[ci], ys[cj]
                ax.add_patch(
                    Rectangle(
                        (cx - ftg_w / 2.0, cy - ftg_h / 2.0),
                        ftg_w,
                        ftg_h,
                        facecolor="rgba" if False else "#cbd5e1",
                        alpha=0.35,
                        edgecolor="#475569",
                        linestyle=":",
                        linewidth=1.1,
                        zorder=4,
                    )
                )
                ax.add_patch(
                    Rectangle(
                        (cx - col_t_m / 2.0, cy - col_b_m / 2.0),
                        col_t_m,
                        col_b_m,
                        facecolor="#0f172a",
                        edgecolor="#38bdf8",
                        linewidth=1.0,
                        zorder=5,
                    )
                )

            ax.set_xlim(slab_x0 - pad * 1.15, slab_x0 + total_w + pad * 1.15)
            ax.set_ylim(slab_y0 - pad * 1.15, slab_y0 + total_h + pad * 1.15)
            ax.set_aspect("equal", adjustable="box")
            ax.axis("off")
            ax.set_title(
                f"Module 1 Structural Plan  |  {total_w:.2f}m x {total_h:.2f}m  |  {len(cols_ij)} Columns",
                fontsize=9.5,
                fontweight="bold",
                color="#0f172a",
                pad=6,
            )

            buf = io.BytesIO()
            fig.savefig(buf, format="png", dpi=80, bbox_inches="tight")
            buf.seek(0)
            return save_project_preview_thumbnail(project_key, "mod1", buf.getvalue(), max_width=640)
        finally:
            plt.close(fig)
    except Exception:
        return None


def build_and_save_mod15_thumbnail(project_data: Dict[str, Any], project_key: str) -> Optional[str]:
    """
    Headless lightweight Module 15 architectural/masonry floor-plan renderer.
    Draws X/Y axes, columns, 25 cm outer walls, 12 cm internal partition walls, windows & doors.
    Returns saved PNG path or None if geometry is empty.
    """
    if not isinstance(project_data, dict) or not project_key:
        return None

    m15 = project_data.get("module_15_masonry_plaster")
    if not isinstance(m15, dict):
        return None

    try:
        xs = [float(x) for x in (m15.get("x_axes") or [])]
        ys = [float(y) for y in (m15.get("y_axes") or [])]
        if len(xs) < 2 or len(ys) < 2:
            return None

        col_placed_raw = m15.get("col_placed") or []
        col_removed_raw = m15.get("col_removed") or []
        removed_set = {(int(c[0]), int(c[1])) for c in col_removed_raw if isinstance(c, (list, tuple)) and len(c) >= 2}
        cols_ij = [
            (int(c[0]), int(c[1]))
            for c in col_placed_raw
            if isinstance(c, (list, tuple)) and len(c) >= 2
            and 0 <= int(c[0]) < len(xs) and 0 <= int(c[1]) < len(ys)
            and (int(c[0]), int(c[1])) not in removed_set
        ]

        wall_thickness = m15.get("wall_thickness") if isinstance(m15.get("wall_thickness"), dict) else {}
        walls_placed = m15.get("walls_placed") if isinstance(m15.get("walls_placed"), list) else []
        wall_removed_raw = m15.get("wall_removed") if isinstance(m15.get("wall_removed"), list) else []
        wall_removed_set = set()
        for wr in wall_removed_raw:
            if isinstance(wr, (list, tuple)) and len(wr) == 4:
                wall_removed_set.add(tuple(int(v) for v in wr))
            elif isinstance(wr, str):
                parts = [p.strip() for p in wr.split(",")]
                if len(parts) == 4 and all(p.lstrip("-").isdigit() for p in parts):
                    wall_removed_set.add(tuple(int(p) for p in parts))

        # Collect all wall segments: (i1, j1, i2, j2, thick_cm)
        seg_map: Dict[Tuple[int, int, int, int], int] = {}
        # 1. Explicit walls from wall_thickness keys
        for k_str, th_val in wall_thickness.items():
            parts = [p.strip() for p in str(k_str).split(",")]
            if len(parts) == 4 and all(p.lstrip("-").isdigit() for p in parts):
                seg = tuple(int(p) for p in parts)
                if seg not in wall_removed_set:
                    try:
                        seg_map[seg] = int(float(th_val))
                    except Exception:
                        seg_map[seg] = 12
        # 2. Explicit walls_placed entries
        for wp in walls_placed:
            if isinstance(wp, (list, tuple)) and len(wp) == 4:
                seg = tuple(int(v) for v in wp)
                if seg not in wall_removed_set and seg not in seg_map:
                    seg_map[seg] = 12

        # 3. Perimeter walls connecting boundary columns if not already in seg_map
        col_set = set(cols_ij)
        for (ci, cj) in cols_ij:
            is_y_border = (cj == 0 or cj == len(ys) - 1)
            is_x_border = (ci == 0 or ci == len(xs) - 1)
            if is_y_border:
                for ni in range(ci + 1, len(xs)):
                    if (ni, cj) in col_set:
                        seg = (ci, cj, ni, cj)
                        if seg not in wall_removed_set and seg not in seg_map:
                            seg_map[seg] = 25
                        break
            if is_x_border:
                for nj in range(cj + 1, len(ys)):
                    if (ci, nj) in col_set:
                        seg = (ci, cj, ci, nj)
                        if seg not in wall_removed_set and seg not in seg_map:
                            seg_map[seg] = 25
                        break

        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        from matplotlib.patches import Rectangle

        x0, x1 = min(xs), max(xs)
        y0, y1 = min(ys), max(ys)
        total_w = max(0.5, x1 - x0)
        total_h = max(0.5, y1 - y0)
        aspect = total_h / max(total_w, 1.0)
        fig_w = 8.0
        fig_h = max(4.2, min(6.6, fig_w * max(0.5, min(aspect * 1.05, 0.9))))

        fig, ax = plt.subplots(figsize=(fig_w, fig_h), dpi=80)
        try:
            fig.patch.set_facecolor("#ffffff")
            ax.set_facecolor("#fffbeb")

            pad = max(1.0, max(total_w, total_h) * 0.10)

            # 1. Grid Axes & Dimension Labels
            for idx_x, xv in enumerate(xs):
                ax.plot([xv, xv], [y0 - pad * 0.45, y1 + pad * 0.45],
                        color="#94a3b8", linestyle="--", linewidth=0.8, zorder=1)
                ax.text(
                    xv, y1 + pad * 0.62, str(idx_x + 1),
                    ha="center", va="center", fontsize=8.5, fontweight="bold", color="#0f172a",
                    bbox=dict(boxstyle="circle,pad=0.22", facecolor="#fef08a", edgecolor="#ca8a04", linewidth=1.0),
                    zorder=6,
                )
                if idx_x < len(xs) - 1:
                    mid_x = 0.5 * (xs[idx_x] + xs[idx_x + 1])
                    ax.text(
                        mid_x, y0 - pad * 0.55, f"{xs[idx_x + 1] - xs[idx_x]:.2f}m",
                        ha="center", va="center", fontsize=7.5, fontweight="bold", color="#9a3412",
                    )

            for idx_y, yv in enumerate(ys):
                ax.plot([x0 - pad * 0.45, x1 + pad * 0.45], [yv, yv],
                        color="#94a3b8", linestyle="--", linewidth=0.8, zorder=1)
                ax.text(
                    x0 - pad * 0.62, yv, _col_label_y(idx_y),
                    ha="center", va="center", fontsize=8.5, fontweight="bold", color="#0f172a",
                    bbox=dict(boxstyle="circle,pad=0.22", facecolor="#fed7aa", edgecolor="#ea580c", linewidth=1.0),
                    zorder=6,
                )
                if idx_y < len(ys) - 1:
                    mid_y = 0.5 * (ys[idx_y] + ys[idx_y + 1])
                    ax.text(
                        x1 + pad * 0.55, mid_y, f"{ys[idx_y + 1] - ys[idx_y]:.2f}m",
                        ha="center", va="center", rotation=90, fontsize=7.5, fontweight="bold", color="#9a3412",
                    )

            # 2. Masonry Walls (25 cm crimson thick, 12 cm amber medium)
            for (i1, j1, i2, j2), thick_cm in seg_map.items():
                if not (0 <= i1 < len(xs) and 0 <= i2 < len(xs) and 0 <= j1 < len(ys) and 0 <= j2 < len(ys)):
                    continue
                is_25 = (thick_cm >= 20)
                ax.plot(
                    [xs[i1], xs[i2]],
                    [ys[j1], ys[j2]],
                    color="#b91c1c" if is_25 else "#d97706",
                    linewidth=4.6 if is_25 else 2.8,
                    solid_capstyle="butt",
                    zorder=3,
                )

            # 3. Openings (Windows cyan, Doors green)
            windows = m15.get("windows") if isinstance(m15.get("windows"), dict) else {}
            doors = m15.get("doors") if isinstance(m15.get("doors"), dict) else {}
            for op_dict, op_color in ((windows, "#0284c7"), (doors, "#16a34a")):
                for _, op_obj in op_dict.items():
                    if not isinstance(op_obj, dict):
                        continue
                    ox = op_obj.get("x")
                    oy = op_obj.get("y")
                    if ox is not None and oy is not None:
                        try:
                            ax.scatter([float(ox)], [float(oy)], s=42, color=op_color, edgecolors="#ffffff", linewidths=0.8, zorder=5)
                        except Exception:
                            pass

            # 4. Active Columns
            def_b_m = max(0.25, float(m15.get("col_width_cm", 30.0) or 30.0) / 100.0)
            def_t_m = max(0.30, float(m15.get("col_length_cm", 60.0) or 60.0) / 100.0)
            col_props = m15.get("col_props") if isinstance(m15.get("col_props"), dict) else {}
            for (ci, cj) in cols_ij:
                c_key = f"{ci},{cj}"
                cp = col_props.get(c_key) if isinstance(col_props.get(c_key), dict) else {}
                b_m = max(0.25, float(cp.get("b_cm", def_b_m * 100.0) or def_b_m * 100.0) / 100.0)
                t_m = max(0.30, float(cp.get("t_cm", def_t_m * 100.0) or def_t_m * 100.0) / 100.0)
                d_code = str(cp.get("dir_code") or "EW").upper()
                rw, rh = (t_m, b_m) if d_code == "EW" else (b_m, t_m)
                ax.add_patch(
                    Rectangle(
                        (xs[ci] - rw / 2.0, ys[cj] - rh / 2.0),
                        rw,
                        rh,
                        facecolor="#0f172a",
                        edgecolor="#fb923c",
                        linewidth=1.0,
                        zorder=4,
                    )
                )

            ax.set_xlim(x0 - pad * 1.15, x1 + pad * 1.15)
            ax.set_ylim(y0 - pad * 1.15, y1 + pad * 1.15)
            ax.set_aspect("equal", adjustable="box")
            ax.axis("off")
            ax.set_title(
                f"Module 15 Masonry Plan  |  {total_w:.2f}m x {total_h:.2f}m  |  {len(cols_ij)} Cols, {len(seg_map)} Walls",
                fontsize=9.5,
                fontweight="bold",
                color="#7c2d12",
                pad=6,
            )

            buf = io.BytesIO()
            fig.savefig(buf, format="png", dpi=80, bbox_inches="tight")
            buf.seek(0)
            return save_project_preview_thumbnail(project_key, "mod15", buf.getvalue(), max_width=640)
        finally:
            plt.close(fig)
    except Exception:
        return None


def ensure_project_thumbnail(
    project_name: str,
    module_scope: str,
    project_data: Optional[Dict[str, Any]] = None,
    force: bool = False,
) -> Optional[str]:
    """
    Ensure a cached preview PNG exists for `(project_name, module_scope)`.
    If already on disk (and `not force`), returns immediately; otherwise generates headlessly from saved JSON.
    """
    if not project_name:
        return None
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
    Batch-generate and cache low-resolution floor-plan thumbnails for all existing saved projects
    whose thumbnail PNG is missing or older than the project's `updated_at` timestamp.
    """
    stats = {"mod1_generated": 0, "mod15_generated": 0, "skipped": 0}
    try:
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
            has_mod1 = (0 in enabled_set) or ("mod1_boq_saved" in pdata)
            if has_mod1:
                p1_path = get_project_thumbnail_path(pname, "mod1")
                if force or not _is_thumbnail_up_to_date(p1_path, updated_at):
                    if build_and_save_mod1_thumbnail(pdata, pname):
                        stats["mod1_generated"] += 1
                else:
                    stats["skipped"] += 1

            # 2. Module 15 thumbnail
            m15_d = pdata.get("module_15_masonry_plaster")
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
    except Exception:
        pass
    return stats


# Spec-compatible alias
generate_all_missing_project_thumbnails = sync_all_project_thumbnails
