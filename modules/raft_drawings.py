"""
Module 8 — Raft Foundation Engineering Drawings, AutoCAD DXF & Excel Exporters
===============================================================================
Generates publication-grade, CAD-accurate engineering drawings (Matplotlib),
standards-compliant AutoCAD DXF files (with dedicated NEIGHBOR_HATCH 45° layer),
and formatted multi-sheet Excel BOQ / BBS workbooks (openpyxl).
"""

from __future__ import annotations

import io
import math
from typing import Any, Dict, List, Optional, Tuple

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.patches as patches
from matplotlib.path import Path as MplPath
import numpy as np


# ═══════════════════════════════════════════════════════════════════════════════
# LIGHTWEIGHT PURE-PYTHON ARABIC RESHAPER FOR MATPLOTLIB (NO EXTERNAL DEPS)
# ═══════════════════════════════════════════════════════════════════════════════

_AR_FORMS = {
    "\u0621": ("\ufe80", "\ufe80", "\ufe80", "\ufe80"),  # ء
    "\u0622": ("\ufe81", "\ufe82", "\ufe81", "\ufe82"),  # آ
    "\u0623": ("\ufe83", "\ufe84", "\ufe83", "\ufe84"),  # أ
    "\u0624": ("\ufe85", "\ufe86", "\ufe85", "\ufe86"),  # ؤ
    "\u0625": ("\ufe87", "\ufe88", "\ufe87", "\ufe88"),  # إ
    "\u0626": ("\ufe89", "\ufe8a", "\ufe8b", "\ufe8c"),  # ئ
    "\u0627": ("\ufe8d", "\ufe8e", "\ufe8d", "\ufe8e"),  # ا
    "\u0628": ("\ufe8f", "\ufe90", "\ufe91", "\ufe92"),  # ب
    "\u0629": ("\ufe93", "\ufe94", "\ufe93", "\ufe94"),  # ة
    "\u062a": ("\ufe95", "\ufe96", "\ufe97", "\ufe98"),  # ت
    "\u062b": ("\ufe99", "\ufe9a", "\ufe9b", "\ufe9c"),  # ث
    "\u062c": ("\ufe9d", "\ufe9e", "\ufe9f", "\ufea0"),  # ج
    "\u062d": ("\ufea1", "\ufea2", "\ufea3", "\ufea4"),  # ح
    "\u062e": ("\ufea5", "\ufea6", "\ufea7", "\ufea8"),  # خ
    "\u062f": ("\ufea9", "\ufeaa", "\ufea9", "\ufeaa"),  # د
    "\u0630": ("\ufeab", "\ufeac", "\ufeab", "\ufeac"),  # ذ
    "\u0631": ("\ufead", "\ufeae", "\ufead", "\ufeae"),  # ر
    "\u0632": ("\ufeaf", "\ufeb0", "\ufeaf", "\ufeb0"),  # ز
    "\u0633": ("\ufeb1", "\ufeb2", "\ufeb3", "\ufeb4"),  # س
    "\u0634": ("\ufeb5", "\ufeb6", "\ufeb7", "\ufeb8"),  # ش
    "\u0635": ("\ufeb9", "\ufeba", "\ufebb", "\ufebc"),  # ص
    "\u0636": ("\ufebd", "\ufebe", "\ufebf", "\ufec0"),  # ض
    "\u0637": ("\ufec1", "\ufec2", "\ufec3", "\ufec4"),  # ط
    "\u0638": ("\ufec5", "\ufec6", "\ufec7", "\ufec8"),  # ظ
    "\u0639": ("\ufec9", "\ufeca", "\ufecb", "\ufecc"),  # ع
    "\u063a": ("\ufecd", "\ufece", "\ufecf", "\ufed0"),  # غ
    "\u0641": ("\ufed1", "\ufed2", "\ufed3", "\ufed4"),  # ف
    "\u0642": ("\ufed5", "\ufed6", "\ufed7", "\ufed8"),  # ق
    "\u0643": ("\ufed9", "\ufeda", "\ufedb", "\ufedc"),  # ك
    "\u0644": ("\ufedd", "\ufede", "\ufedf", "\ufee0"),  # ل
    "\u0645": ("\ufee1", "\ufee2", "\ufee3", "\ufee4"),  # م
    "\u0646": ("\ufee5", "\ufee6", "\ufee7", "\ufee8"),  # ن
    "\u0647": ("\ufee9", "\ufeea", "\ufeeb", "\ufeec"),  # ه
    "\u0648": ("\ufeed", "\ufeee", "\ufeed", "\ufeee"),  # و
    "\u0649": ("\ufeef", "\ufef0", "\ufeef", "\ufef0"),  # ى
    "\u064a": ("\ufef1", "\ufef2", "\ufef3", "\ufef4"),  # ي
}
_RIGHT_ONLY = set("\u0621\u0622\u0623\u0624\u0625\u0627\u0629\u062f\u0630\u0631\u0632\u0648\u0649")


def _ar_mpl(text: str) -> str:
    """Shape & reverse Arabic substrings for crisp RTL rendering in Matplotlib without external libs."""
    if not text or not any("\u0600" <= ch <= "\u06ff" for ch in text):
        return text
    # Try arabic_reshaper + bidi first if installed
    try:
        import arabic_reshaper
        from bidi.algorithm import get_display
        return get_display(arabic_reshaper.reshape(text))
    except Exception:
        pass

    # Pure-Python ligature + contextual shaping for Arabic word tokens
    def _shape_ar_run(run: str) -> str:
        # Handle Lam-Alef ligatures
        chars = list(run)
        out = []
        i = 0
        while i < len(chars):
            ch = chars[i]
            if ch == "\u0644" and i + 1 < len(chars) and chars[i + 1] in ("\u0622", "\u0623", "\u0625", "\u0627"):
                prev_conn = (i > 0 and chars[i - 1] in _AR_FORMS and chars[i - 1] not in _RIGHT_ONLY)
                lig_map = {
                    "\u0622": ("\ufef5", "\ufef6"),
                    "\u0623": ("\ufef7", "\ufef8"),
                    "\u0625": ("\ufef9", "\ufefa"),
                    "\u0627": ("\ufefb", "\ufefc"),
                }
                out.append(lig_map[chars[i + 1]][1 if prev_conn else 0])
                i += 2
                continue
            if ch in _AR_FORMS:
                prev_conn = (i > 0 and chars[i - 1] in _AR_FORMS and chars[i - 1] not in _RIGHT_ONLY)
                next_conn = (i + 1 < len(chars) and chars[i + 1] in _AR_FORMS and ch not in _RIGHT_ONLY)
                forms = _AR_FORMS[ch]
                if prev_conn and next_conn:
                    out.append(forms[3])
                elif prev_conn:
                    out.append(forms[1])
                elif next_conn:
                    out.append(forms[2])
                else:
                    out.append(forms[0])
            else:
                out.append(ch)
            i += 1
        return "".join(reversed(out))

    # Split into Arabic vs non-Arabic runs; reverse Arabic runs in place
    res_parts = []
    cur = []
    cur_is_ar = False
    for ch in text:
        is_ar = ("\u0600" <= ch <= "\u06ff") or (ch == " " and cur_is_ar)
        if not cur:
            cur_is_ar = ("\u0600" <= ch <= "\u06ff")
            cur.append(ch)
        elif is_ar == cur_is_ar:
            cur.append(ch)
        else:
            seg = "".join(cur)
            res_parts.append(_shape_ar_run(seg) if cur_is_ar else seg)
            cur = [ch]
            cur_is_ar = ("\u0600" <= ch <= "\u06ff")
    if cur:
        seg = "".join(cur)
        res_parts.append(_shape_ar_run(seg) if cur_is_ar else seg)
    return "".join(res_parts)


def _setup_mpl_theme():
    plt.rcParams["font.sans-serif"] = ["Tahoma", "Arial", "DejaVu Sans"]
    plt.rcParams["axes.unicode_minus"] = False


# ═══════════════════════════════════════════════════════════════════════════════
# GEOMETRY HELPERS FOR 45° NEIGHBOR PROPERTY LINE HATCHING & SMART LABELS
# ═══════════════════════════════════════════════════════════════════════════════

def _build_neighbor_hatch_segments(
    p1: Tuple[float, float],
    p2: Tuple[float, float],
    normal: Tuple[float, float],
    strip_width: float = 0.35,
    spacing: float = 0.22,
) -> Tuple[List[Tuple[float, float]], List[Tuple[Tuple[float, float], Tuple[float, float]]]]:
    """
    Generate exact 45-degree diagonal hatching (ANSI31 style) inside a strip of
    width `strip_width` (default 0.35 m) flush outside a neighbor edge (p1 -> p2).
    Returns:
      - strip_quad: 4 corner points [(x,y)...]
      - hatch_lines: list of ((xa, ya), (xb, yb)) segments strictly clipped to strip_quad.
    """
    x1, y1 = float(p1[0]), float(p1[1])
    x2, y2 = float(p2[0]), float(p2[1])
    nx_u, ny_u = float(normal[0]), float(normal[1])
    L = math.hypot(x2 - x1, y2 - y1)
    if L < 1e-5:
        return [], []
    tx, ty = (x2 - x1) / L, (y2 - y1) / L

    # 4 corners of the exterior strip in local (u in [0, L], v in [0, strip_width])
    q0 = (x1, y1)
    q1 = (x2, y2)
    q2 = (x2 + strip_width * nx_u, y2 + strip_width * ny_u)
    q3 = (x1 + strip_width * nx_u, y1 + strip_width * ny_u)
    strip_quad = [q0, q1, q2, q3]

    # Local 45° lines: u - v = c  for c in [-strip_width, L]
    hatch_lines = []
    c = -strip_width + spacing * 0.5
    while c < L:
        # Intersect u - v = c with box u in [0, L], v in [0, strip_width]
        v_start = max(0.0, -c)
        v_end = min(strip_width, L - c)
        if v_end > v_start + 1e-4:
            u_start = c + v_start
            u_end = c + v_end
            xa = x1 + u_start * tx + v_start * nx_u
            ya = y1 + u_start * ty + v_start * ny_u
            xb = x1 + u_end * tx + v_end * nx_u
            yb = y1 + u_end * ty + v_end * ny_u
            hatch_lines.append(((xa, ya), (xb, yb)))
        c += spacing

    return strip_quad, hatch_lines


def _draw_neighbor_hatching_mpl(
    ax,
    edges: List[Dict[str, Any]],
    strip_width: float = 0.35,
    font_size: float = 7.5,
):
    """Draw 45° diagonal Property Line hatching strips on all neighbor edges (offset == 0.00)."""
    for e in edges:
        if not e.get("is_neighbor"):
            continue
        p1 = e["rc_p1"]
        p2 = e["rc_p2"]
        normal = e["normal"]
        quad, lines = _build_neighbor_hatch_segments(p1, p2, normal, strip_width=strip_width, spacing=0.22)
        if not quad:
            continue
        # Subtle reddish translucent strip background
        poly_patch = patches.Polygon(
            quad, closed=True,
            facecolor=(0.94, 0.27, 0.27, 0.14),
            edgecolor="#f87171",
            linewidth=1.1,
            linestyle="-",
            zorder=4,
        )
        ax.add_patch(poly_patch)
        # Bold property line along the raft outer face
        ax.plot([p1[0], p2[0]], [p1[1], p2[1]], color="#ef4444", linewidth=2.6, zorder=6)
        # 45-degree diagonal hatch strokes
        for (xa, ya), (xb, yb) in lines:
            ax.plot([xa, xb], [ya, yb], color="#f87171", linewidth=0.95, alpha=0.90, zorder=5)

        # Label "PROPERTY LINE (NEIGHBOR)" parallel to the edge (crisp on all fonts)
        mx = 0.5 * (p1[0] + p2[0]) + (strip_width + 0.42) * normal[0]
        my = 0.5 * (p1[1] + p2[1]) + (strip_width + 0.42) * normal[1]
        angle = math.degrees(math.atan2(p2[1] - p1[1], p2[0] - p1[0]))
        if angle > 90:
            angle -= 180
        elif angle < -90:
            angle += 180
        lbl = "PROPERTY LINE (NEIGHBOR — 0.00 m)"
        ax.text(
            mx, my, lbl,
            color="#fca5a5",
            fontsize=font_size,
            fontweight="bold",
            ha="center", va="center",
            rotation=angle,
            bbox=dict(boxstyle="round,pad=0.20", facecolor="#450a0a", edgecolor="#ef4444", alpha=0.92, lw=0.9),
            zorder=9,
        )


def _draw_dim_line(
    ax,
    p1: Tuple[float, float],
    p2: Tuple[float, float],
    label: str,
    offset_vec: Tuple[float, float],
    color: str = "#cbd5e1",
    fontsize: float = 7.5,
):
    """Draw a crisp CAD dimension line with extension ticks and centered text."""
    ox, oy = offset_vec
    a1 = (p1[0] + ox, p1[1] + oy)
    a2 = (p2[0] + ox, p2[1] + oy)
    # Extension lines
    ax.plot([p1[0], a1[0]], [p1[1], a1[1]], color=color, lw=0.55, alpha=0.65, ls=":", zorder=3)
    ax.plot([p2[0], a2[0]], [p2[1], a2[1]], color=color, lw=0.55, alpha=0.65, ls=":", zorder=3)
    # Dimension arrow
    ax.annotate(
        "", xy=a2, xytext=a1,
        arrowprops=dict(arrowstyle="<->", color=color, lw=0.95, shrinkA=0, shrinkB=0),
        zorder=7,
    )
    mx = 0.5 * (a1[0] + a2[0])
    my = 0.5 * (a1[1] + a2[1])
    ang = math.degrees(math.atan2(a2[1] - a1[1], a2[0] - a1[0]))
    if ang > 90:
        ang -= 180
    elif ang < -90:
        ang += 180
    ax.text(
        mx, my, label,
        color=color, fontsize=fontsize, fontweight="bold",
        ha="center", va="center", rotation=ang,
        bbox=dict(boxstyle="round,pad=0.14", facecolor="#0f172a", edgecolor="none", alpha=0.88),
        zorder=8,
    )


def _place_smart_reaction_labels(
    ax,
    columns: List[Dict[str, Any]],
    reactions_ton: List[float],
    raft_xc: float,
    raft_yc: float,
    span_scale: float,
    show_section: bool = True,
    fontsize: float = 9.2,
    extra_obstacles: Optional[List[Tuple[float, float, float, float]]] = None,
    prefer_inward: bool = True,
    reaction_prefix: str = "P",
):
    """
    Place Total Reaction + Column Name labels in bold, high-contrast typography
    in the clearest empty quadrant around each column with collision avoidance
    against columns, edge badges, property lines, and other labels.
    """
    placed_boxes: List[Tuple[float, float, float, float]] = []
    # Pre-register column rectangles and external obstacles (e.g. Edge badges / centroids)
    for c in columns:
        placed_boxes.append((float(c["x_min"]), float(c["y_min"]), float(c["x_max"]), float(c["y_max"])))
    if extra_obstacles:
        placed_boxes.extend(extra_obstacles)

    dx_off = max(0.32, span_scale * 0.028)
    dy_off = max(0.32, span_scale * 0.028)
    # Scale estimated label box proportionally with fontsize so collision avoidance stays tight
    fs_scale = max(1.0, fontsize / 7.0)
    bw = max(1.45, span_scale * 0.115 * fs_scale)
    bh = max(0.72, span_scale * 0.058 * fs_scale)

    for col, r_val in zip(columns, reactions_ton):
        cx, cy = float(col["center_x"]), float(col["center_y"])
        hw = 0.5 * float(col["width_m"])
        hh = 0.5 * float(col["height_m"])

        # Prefer inward quadrant (into open bays) so labels never collide with Edge badges or Property Line strips
        if prefer_inward:
            pref_sx = -1.0 if cx > raft_xc else 1.0
            pref_sy = -1.0 if cy > raft_yc else 1.0
        else:
            pref_sx = 1.0 if cx >= raft_xc else -1.0
            pref_sy = 1.0 if cy >= raft_yc else -1.0

        candidates = [
            (pref_sx, pref_sy),
            (pref_sx, -pref_sy),
            (-pref_sx, pref_sy),
            (-pref_sx, -pref_sy),
            (0.0, pref_sy * 1.35),
            (pref_sx * 1.35, 0.0),
            (0.0, -pref_sy * 1.35),
            (-pref_sx * 1.35, 0.0),
        ]

        best_pos = (cx + pref_sx * (hw + dx_off), cy + pref_sy * (hh + dy_off))
        best_ha, best_va = ("left" if pref_sx > 0 else "right"), ("bottom" if pref_sy > 0 else "top")
        best_pen = 1e18
        best_box = (cx, cy, cx + bw, cy + bh)

        for sx, sy in candidates:
            lx = cx + sx * (hw + dx_off)
            ly = cy + sy * (hh + dy_off)
            ha = "left" if sx > 0 else ("right" if sx < 0 else "center")
            va = "bottom" if sy > 0 else ("top" if sy < 0 else "center")

            x0 = lx if ha == "left" else (lx - bw if ha == "right" else lx - 0.5 * bw)
            x1 = x0 + bw
            y0 = ly if va == "bottom" else (ly - bh if va == "top" else ly - 0.5 * bh)
            y1 = y0 + bh

            pen = 0.0
            for ox0, oy0, ox1, oy1 in placed_boxes:
                ix = max(0.0, min(x1, ox1) - max(x0, ox0))
                iy = max(0.0, min(y1, oy1) - max(y0, oy0))
                pen += ix * iy * 100.0
            if pen < best_pen:
                best_pen = pen
                best_pos = (lx, ly)
                best_ha, best_va = ha, va
                best_box = (x0, y0, x1, y1)
            if best_pen <= 1e-6:
                break

        placed_boxes.append(best_box)
        sec_txt = f" ({int(round(col['b_cm']))}×{int(round(col['t_cm']))})" if show_section else ""
        lbl_txt = f"{col['id']}{sec_txt}\n{reaction_prefix} = {r_val:.1f} t"
        ax.annotate(
            lbl_txt,
            xy=(cx, cy),
            xytext=best_pos,
            ha=best_ha, va=best_va,
            fontsize=fontsize,
            fontweight="bold",
            color="#fef08a",
            linespacing=1.25,
            bbox=dict(
                boxstyle="round,pad=0.28",
                facecolor="#0b1120",
                edgecolor="#38bdf8",
                alpha=0.96,
                lw=1.15,
            ),
            arrowprops=dict(arrowstyle="-|>", color="#38bdf8", lw=0.95, shrinkA=2, shrinkB=2, mutation_scale=8),
            zorder=14,
        )


def _draw_grid_axes(ax, grid_lines: Dict[str, Any], xmin: float, xmax: float, ymin: float, ymax: float, pad: float):
    """Draw structural X/Y grid lines with numbered/lettered bubbles."""
    x_axes = grid_lines.get("x_axes", [])
    y_axes = grid_lines.get("y_axes", [])
    r_bub = max(0.28, min(0.55, 0.025 * max(xmax - xmin, ymax - ymin)))

    for xa in x_axes:
        xv = float(xa["coord"])
        lbl = str(xa["label"])
        ax.plot([xv, xv], [ymin - pad * 0.72, ymax + pad * 0.72], color="#475569", ls="-.", lw=0.75, alpha=0.80, zorder=1)
        for by in (ymax + pad * 0.78, ymin - pad * 0.78):
            circ = patches.Circle((xv, by), r_bub, facecolor="#1e3a8a", edgecolor="#60a5fa", lw=1.0, zorder=8)
            ax.add_patch(circ)
            ax.text(xv, by, lbl, color="#f8fafc", fontsize=7.0, fontweight="bold", ha="center", va="center", zorder=9)

    for ya in y_axes:
        yv = float(ya["coord"])
        lbl = str(ya["label"])
        ax.plot([xmin - pad * 0.72, xmax + pad * 0.72], [yv, yv], color="#475569", ls="-.", lw=0.75, alpha=0.80, zorder=1)
        for bx in (xmin - pad * 0.78, xmax + pad * 0.78):
            circ = patches.Circle((bx, yv), r_bub, facecolor="#1e3a8a", edgecolor="#60a5fa", lw=1.0, zorder=8)
            ax.add_patch(circ)
            ax.text(bx, yv, lbl, color="#f8fafc", fontsize=7.0, fontweight="bold", ha="center", va="center", zorder=9)


# ═══════════════════════════════════════════════════════════════════════════════
# DRAWING 0: PRELIMINARY INPUT PREVIEW (NUMBERED EDGES, REACTIONS & LIVE OFFSET)
# ═══════════════════════════════════════════════════════════════════════════════

def plot_raft_input_preview(
    payload: Dict[str, Any],
    base_geom: Dict[str, Any],
    edge_offsets: List[float],
    col_pw_tot: List[float],
    rc_poly: List[Tuple[float, float]],
) -> plt.Figure:
    """
    Preliminary plan in Module 8 input form:
    Shows slab boundary, voids, grid axes, columns with generalized (b×t),
    smart total reactions, numbered exterior edges (Edge 1, 2...), live offset raft,
    45° neighbor hatching where offset==0, and CG_Area vs CG_Loads!
    """
    _setup_mpl_theme()
    fig, ax = plt.subplots(figsize=(13.2, 8.8), facecolor="#0b1120")
    ax.set_facecolor("#0f172a")

    columns = payload.get("columns", [])
    grid_lines = payload.get("grid_lines", {})
    slab_poly = payload.get("slab_polygon", [])
    voids = payload.get("voids", [])

    all_x = [p[0] for p in rc_poly] + [p[0] for p in slab_poly]
    all_y = [p[1] for p in rc_poly] + [p[1] for p in slab_poly]
    xmin, xmax = min(all_x), max(all_x)
    ymin, ymax = min(all_y), max(all_y)
    span_max = max(xmax - xmin, ymax - ymin, 6.0)
    pad = max(1.8, span_max * 0.14)

    _draw_grid_axes(ax, grid_lines, xmin, xmax, ymin, ymax, pad)

    # Slab outer polygon (dashed reference)
    if slab_poly:
        ax.add_patch(patches.Polygon(
            slab_poly, closed=True,
            facecolor="none", edgecolor="#64748b", lw=1.2, ls="--", zorder=2,
            label="Slab Boundary",
        ))

    # Voids
    for v in voids:
        vp = v.get("polygon", [])
        if vp:
            ax.add_patch(patches.Polygon(
                vp, closed=True,
                facecolor="#1e293b", edgecolor="#94a3b8", lw=1.0, hatch="xxx", alpha=0.6, zorder=2,
            ))

    # Live R.C. Raft polygon
    ax.add_patch(patches.Polygon(
        rc_poly, closed=True,
        facecolor=(0.06, 0.45, 0.72, 0.20), edgecolor="#38bdf8", lw=2.4, zorder=3,
        label="R.C. Raft (Live Offset)",
    ))

    # Base bounding polygon around outer faces of perimeter columns (numbered Edge 1, 2...)
    base_verts = base_geom["vertices"]
    ax.add_patch(patches.Polygon(
        base_verts, closed=True,
        facecolor="none", edgecolor="#facc15", lw=1.6, ls=":", zorder=4,
        label="Column Bounding Polygon",
    ))

    # Build enriched edges for neighbor hatching & Edge 1..N badges
    edges_enriched = []
    badge_obstacles: List[Tuple[float, float, float, float]] = []
    for i, e in enumerate(base_geom["edges"]):
        off_v = float(edge_offsets[i]) if i < len(edge_offsets) else 0.0
        p1_rc = rc_poly[i]
        p2_rc = rc_poly[(i + 1) % len(rc_poly)]
        edges_enriched.append({
            **e,
            "offset_m": off_v,
            "is_neighbor": off_v <= 1e-4,
            "rc_p1": p1_rc,
            "rc_p2": p2_rc,
        })
        # Prominent Edge Number Badge outside the edge (clear of Property Line strip)
        nx_u, ny_u = e["normal"]
        dist_out = max(0.75, span_max * 0.055) if off_v > 1e-4 else max(1.15, span_max * 0.078)
        bx = 0.5 * (p1_rc[0] + p2_rc[0]) + dist_out * nx_u
        by = 0.5 * (p1_rc[1] + p2_rc[1]) + dist_out * ny_u
        badge_bg = "#7f1d1d" if off_v <= 1e-4 else "#0c4a6e"
        badge_ec = "#f87171" if off_v <= 1e-4 else "#38bdf8"
        tag = f"{e['edge_name']} | {'0.00m (Neighbor)' if off_v <= 1e-4 else f'+{off_v:.2f}m'}"
        ax.text(
            bx, by, tag,
            color="#ffffff", fontsize=8.8, fontweight="bold",
            ha="center", va="center",
            bbox=dict(boxstyle="round,pad=0.30", facecolor=badge_bg, edgecolor=badge_ec, lw=1.4),
            zorder=12,
        )
        badge_obstacles.append((bx - 1.6, by - 0.55, bx + 1.6, by + 0.55))

    _draw_neighbor_hatching_mpl(ax, edges_enriched, strip_width=0.35, font_size=7.0)

    # Columns at exact generalized sections
    for c in columns:
        rect = patches.Rectangle(
            (float(c["x_min"]), float(c["y_min"])),
            float(c["width_m"]), float(c["height_m"]),
            facecolor="#e2e8f0", edgecolor="#0ea5e9", lw=1.4, zorder=7,
        )
        ax.add_patch(rect)

    # Centroids
    from modules.raft_engine import polygon_properties
    pr = polygon_properties(rc_poly)
    tot_w = sum(col_pw_tot)
    xp = sum(w * float(c["center_x"]) for c, w in zip(columns, col_pw_tot)) / max(tot_w, 1e-6)
    yp = sum(w * float(c["center_y"]) for c, w in zip(columns, col_pw_tot)) / max(tot_w, 1e-6)

    ax.scatter([pr["xc"]], [pr["yc"]], s=130, marker="+", color="#4ade80", linewidths=2.6, zorder=13, label=f"C.G Area ({pr['xc']:.2f}, {pr['yc']:.2f})")
    ax.scatter([xp], [yp], s=110, marker="*", color="#f43f5e", zorder=13, label=f"C.G Loads ({xp:.2f}, {yp:.2f})")
    badge_obstacles.append((pr["xc"] - 0.5, pr["yc"] - 0.5, pr["xc"] + 0.5, pr["yc"] + 0.5))
    badge_obstacles.append((xp - 0.5, yp - 0.5, xp + 0.5, yp + 0.5))

    # Crisp, large, high-contrast reaction labels (adaptive size for dense vs normal grids)
    n_cols = len(columns)
    reac_fs = 9.8 if n_cols <= 18 else (8.6 if n_cols <= 28 else 7.8)
    _place_smart_reaction_labels(
        ax, columns, col_pw_tot, pr["xc"], pr["yc"], span_max,
        show_section=True, fontsize=reac_fs,
        extra_obstacles=badge_obstacles, prefer_inward=True, reaction_prefix="Pw",
    )

    ex = xp - pr["xc"]
    ey = yp - pr["yc"]
    ax.set_title(
        f"Preliminary Raft Layout & Numbered Exterior Edges | Area = {pr['area']:.2f} m² | ex = {ex:+.3f} m, ey = {ey:+.3f} m",
        color="#e0f2fe", fontsize=11.5, fontweight="bold", pad=14,
    )
    ax.set_xlim(xmin - pad * 1.15, xmax + pad * 1.15)
    ax.set_ylim(ymin - pad * 1.15, ymax + pad * 1.15)
    ax.set_aspect("equal", adjustable="box")
    ax.tick_params(colors="#94a3b8", labelsize=8)
    for sp in ax.spines.values():
        sp.set_color("#334155")
    ax.legend(
        loc="upper center", bbox_to_anchor=(0.5, -0.055), ncol=4,
        facecolor="#0f172a", edgecolor="#334155", labelcolor="#f1f5f9", fontsize=7.8, frameon=True,
    )
    fig.tight_layout()
    return fig


# ═══════════════════════════════════════════════════════════════════════════════
# DRAWING 1: RAFT FOUNDATION CONCRETE DIMENSIONS, NEIGHBOR & REACTIONS PLAN
# ═══════════════════════════════════════════════════════════════════════════════

def plot_raft_concrete_plan(design_res: Dict[str, Any]) -> plt.Figure:
    """
    Engineering Concrete Dimensions & Reactions Plan (لوحة الأبعاد الخرسانية والجار وردود الأفعال):
      - R.C. Raft & P.C. Blinding boundaries
      - Grid axes + inter-axis & overall dimension lines
      - Columns at exact shifted coords & generalized (b × t) + non-overlapping Total Reactions (ton)
      - Clear Cantilever Dimensions from outer column faces to raft edges on ALL free sides
      - 45° Diagonal Property Line Hatching (0.35 m strip) on every edge where offset == 0.00 m
    """
    _setup_mpl_theme()
    fig, ax = plt.subplots(figsize=(13.0, 9.2), facecolor="#0b1120")
    ax.set_facecolor("#0f172a")

    payload = design_res["payload"]
    columns = payload["columns"]
    grid_lines = payload["grid_lines"]
    rc_poly = design_res["rc_poly"]
    pc_poly = design_res["pc_poly"]
    edges = design_res["edges"]
    col_pw_tot = design_res["col_pw_tot"]
    rigid = design_res["rigid"]
    t_raft_m = design_res["raft_inputs"]["t_raft_m"]
    t_pc_m = design_res["raft_inputs"].get("t_pc_m", 0.10)

    all_x = [p[0] for p in pc_poly] + [p[0] for p in rc_poly]
    all_y = [p[1] for p in pc_poly] + [p[1] for p in rc_poly]
    xmin, xmax = min(all_x), max(all_x)
    ymin, ymax = min(all_y), max(all_y)
    span_max = max(xmax - xmin, ymax - ymin, 6.0)
    pad = max(2.2, span_max * 0.16)

    # 1. Grid Axes & Bubbles
    _draw_grid_axes(ax, grid_lines, xmin, xmax, ymin, ymax, pad)

    # 2. P.C. Blinding & R.C. Raft Polygons
    ax.add_patch(patches.Polygon(
        pc_poly, closed=True,
        facecolor=(0.58, 0.64, 0.72, 0.12), edgecolor="#94a3b8", lw=1.4, ls="--", zorder=2,
        label=f"P.C. Blinding (t = {t_pc_m*100:.0f} cm)",
    ))
    ax.add_patch(patches.Polygon(
        rc_poly, closed=True,
        facecolor=(0.05, 0.50, 0.78, 0.20), edgecolor="#38bdf8", lw=2.6, zorder=3,
        label=f"R.C. Raft (t = {t_raft_m*100:.0f} cm)",
    ))

    # 3. 45° Diagonal Property Line Hatching for all neighbor edges (offset == 0.00 m)
    _draw_neighbor_hatching_mpl(ax, edges, strip_width=0.35, font_size=7.6)

    # 4. Clear Cantilever Dimensions (أبعاد الرفرفة الصافية) on every free edge
    for e in edges:
        off_m = float(e["offset_m"])
        if off_m <= 1e-4:
            continue
        nx_u, ny_u = e["normal"]
        # Anchor from midpoint of base column-face edge -> midpoint of R.C. raft edge
        bm = e["mid"]
        p_out = (bm[0] + off_m * nx_u, bm[1] + off_m * ny_u)
        ax.annotate(
            "", xy=p_out, xytext=bm,
            arrowprops=dict(arrowstyle="<->", color="#34d399", lw=1.4, shrinkA=0, shrinkB=0),
            zorder=9,
        )
        # Put cantilever text just outside raft edge along normal
        tx = p_out[0] + 0.35 * nx_u
        ty = p_out[1] + 0.35 * ny_u
        ax.text(
            tx, ty, f"Cant. = {off_m:.2f} m",
            color="#6ee7b7", fontsize=7.6, fontweight="bold", ha="center", va="center",
            bbox=dict(boxstyle="round,pad=0.20", facecolor="#064e3b", edgecolor="#34d399", lw=0.9),
            zorder=10,
        )

    # 5. Inter-axis & overall dimension chains along Top & Left
    x_axes = grid_lines.get("x_axes", [])
    y_axes = grid_lines.get("y_axes", [])
    if len(x_axes) >= 2:
        for k in range(len(x_axes) - 1):
            x0, x1 = float(x_axes[k]["coord"]), float(x_axes[k + 1]["coord"])
            _draw_dim_line(ax, (x0, ymax), (x1, ymax), f"{x1 - x0:.2f} m", (0.0, pad * 0.40), color="#cbd5e1", fontsize=7.2)
        _draw_dim_line(ax, (xmin, ymin), (xmax, ymin), f"Total Lx = {xmax - xmin:.2f} m", (0.0, -pad * 0.48), color="#38bdf8", fontsize=8.0)
    if len(y_axes) >= 2:
        for k in range(len(y_axes) - 1):
            y0, y1 = float(y_axes[k]["coord"]), float(y_axes[k + 1]["coord"])
            _draw_dim_line(ax, (xmin, y0), (xmin, y1), f"{y1 - y0:.2f} m", (-pad * 0.40, 0.0), color="#cbd5e1", fontsize=7.2)
        _draw_dim_line(ax, (xmax, ymin), (xmax, ymax), f"Total Ly = {ymax - ymin:.2f} m", (pad * 0.48, 0.0), color="#38bdf8", fontsize=8.0)

    # 6. Columns (exact offset positions & generalized sections)
    for c in columns:
        ax.add_patch(patches.Rectangle(
            (float(c["x_min"]), float(c["y_min"])),
            float(c["width_m"]), float(c["height_m"]),
            facecolor="#f1f5f9", edgecolor="#0284c7", lw=1.4, zorder=7,
        ))
        # Diagonal cross inside column (classic CAD column hatch)
        ax.plot([c["x_min"], c["x_max"]], [c["y_min"], c["y_max"]], color="#0369a1", lw=0.6, zorder=8)
        ax.plot([c["x_min"], c["x_max"]], [c["y_max"], c["y_min"]], color="#0369a1", lw=0.6, zorder=8)

    # 7. Smart non-overlapping Total Reactions (Working) next to every column
    _place_smart_reaction_labels(ax, columns, col_pw_tot, rigid["xc_area"], rigid["yc_area"], span_max, show_section=True, fontsize=6.8)

    # 8. Centroids
    ax.scatter([rigid["xc_area"]], [rigid["yc_area"]], s=130, marker="+", color="#4ade80", linewidths=2.5, zorder=12, label=f"C.G Area ({rigid['xc_area']:.2f}, {rigid['yc_area']:.2f})")
    ax.scatter([rigid["xc_load"]], [rigid["yc_load"]], s=110, marker="*", color="#f43f5e", zorder=12, label=f"C.G Loads ({rigid['xc_load']:.2f}, {rigid['yc_load']:.2f})")

    ax.set_title(
        f"Raft Foundation Concrete Dimensions, Property Line & Column Reactions Plan (ECP 203)\n"
        f"R.C. Area = {rigid['area_m2']:.2f} m² | t_raft = {t_raft_m:.2f} m | Sum Pw = {rigid['Pw_cols_ton']:.1f} t | ex = {rigid['ex_m']:+.3f} m, ey = {rigid['ey_m']:+.3f} m",
        color="#f0f9ff", fontsize=11.0, fontweight="bold", pad=14,
    )
    ax.set_xlim(xmin - pad * 1.15, xmax + pad * 1.15)
    ax.set_ylim(ymin - pad * 1.15, ymax + pad * 1.15)
    ax.set_aspect("equal", adjustable="box")
    ax.tick_params(colors="#94a3b8", labelsize=8)
    for sp in ax.spines.values():
        sp.set_color("#334155")
    ax.legend(
        loc="upper center", bbox_to_anchor=(0.5, -0.055), ncol=4,
        facecolor="#0f172a", edgecolor="#334155", labelcolor="#f1f5f9", fontsize=8.0, frameon=True,
    )
    fig.tight_layout()
    return fig


# ═══════════════════════════════════════════════════════════════════════════════
# DRAWING 2: REINFORCEMENT PLAN & TYPICAL CROSS-SECTION (WITH BRANDAT & CHAIRS)
# ═══════════════════════════════════════════════════════════════════════════════

def plot_raft_rebar_and_section(design_res: Dict[str, Any]) -> plt.Figure:
    """
    Combined Executive Sheet:
      Top Panel: Raft Reinforcement Plan (Base Mesh + Bottom Extra under columns + Top Extra at midspans)
      Bottom Panel: Detailed Typical Cross-Section showing P.C., Waterproofing, R.C. Raft,
                    Bottom/Top Mesh, Side Shrinkage Bars (Brandat if t > 60 cm), Steel Chairs & Column Dowels.
    """
    _setup_mpl_theme()
    fig = plt.figure(figsize=(13.2, 13.0), facecolor="#0b1120")
    gs = fig.add_gridspec(2, 1, height_ratios=[2.10, 1.0], hspace=0.35)
    ax = fig.add_subplot(gs[0])
    ax_sec = fig.add_subplot(gs[1])
    ax.set_facecolor("#0f172a")
    ax_sec.set_facecolor("#0f172a")

    payload = design_res["payload"]
    columns = payload["columns"]
    grid_lines = payload["grid_lines"]
    rc_poly = design_res["rc_poly"]
    edges = design_res["edges"]
    rebar = design_res["rebar"]
    t_raft_m = design_res["raft_inputs"]["t_raft_m"]
    t_pc_m = design_res["raft_inputs"].get("t_pc_m", 0.10)
    cover_cm = design_res["raft_inputs"].get("cover_cm", 7.0)

    xs = [p[0] for p in rc_poly]
    ys = [p[1] for p in rc_poly]
    xmin, xmax = min(xs), max(xs)
    ymin, ymax = min(ys), max(ys)
    span_max = max(xmax - xmin, ymax - ymin, 6.0)
    pad = max(1.9, span_max * 0.14)

    # ── TOP PANEL: REINFORCEMENT PLAN ────────────────────────────────────────
    _draw_grid_axes(ax, grid_lines, xmin, xmax, ymin, ymax, pad)

    ax.add_patch(patches.Polygon(
        rc_poly, closed=True,
        facecolor=(0.06, 0.25, 0.42, 0.22), edgecolor="#38bdf8", lw=2.3, zorder=3,
    ))
    _draw_neighbor_hatching_mpl(ax, edges, strip_width=0.35, font_size=7.0)

    # Cantilever callouts
    for e in edges:
        if e["offset_m"] > 1e-4:
            nx_u, ny_u = e["normal"]
            bm = e["mid"]
            p_out = (bm[0] + e["offset_m"] * nx_u, bm[1] + e["offset_m"] * ny_u)
            ax.text(
                p_out[0] + 0.30 * nx_u, p_out[1] + 0.30 * ny_u,
                f"{e['offset_m']:.2f}m",
                color="#94a3b8", fontsize=7.0, fontweight="bold", ha="center", va="center", zorder=8,
            )

    # Columns
    for c in columns:
        ax.add_patch(patches.Rectangle(
            (float(c["x_min"]), float(c["y_min"])),
            float(c["width_m"]), float(c["height_m"]),
            facecolor="#334155", edgecolor="#cbd5e1", lw=1.1, zorder=5,
        ))
        ax.text(float(c["center_x"]), float(c["center_y"]), c["id"], color="#ffffff", fontsize=6.5, fontweight="bold", ha="center", va="center", zorder=6)

    # Plot Bottom Extra Steel Zones (Emerald/Cyan — Under Columns)
    for idx_z, z in enumerate(rebar["extra_bot_x"] + rebar["extra_bot_y"]):
        w_z = max(0.35, z["x2"] - z["x1"])
        h_z = max(0.35, z["y2"] - z["y1"])
        ax.add_patch(patches.Rectangle(
            (z["x1"], z["y1"]), w_z, h_z,
            facecolor=(0.06, 0.72, 0.51, 0.24), edgecolor="#10b981", lw=1.6, ls="-", zorder=7,
            label="Bottom Extra Steel (Under Columns)" if idx_z == 0 else None,
        ))
        # Draw representative rebar arrow line along bar direction
        if z["direction"] == "X":
            ax.annotate("", xy=(z["x2"], z["cy"]), xytext=(z["x1"], z["cy"]),
                        arrowprops=dict(arrowstyle="<->", color="#34d399", lw=1.8), zorder=8)
        else:
            ax.annotate("", xy=(z["cx"], z["y2"]), xytext=(z["cx"], z["y1"]),
                        arrowprops=dict(arrowstyle="<->", color="#34d399", lw=1.8), zorder=8)
        ax.text(
            z["cx"], z["cy"] + (0.28 if z["direction"] == "X" else 0.0),
            f"BOT {z['direction']}: {z['label']}",
            color="#a7f3d0", fontsize=6.8, fontweight="bold", ha="center", va="center",
            bbox=dict(boxstyle="round,pad=0.16", facecolor="#064e3b", edgecolor="#10b981", alpha=0.92, lw=0.8),
            zorder=11,
        )

    # Plot Top Extra Steel Zones (Amber/Magenta — Midspan)
    for idx_z, z in enumerate(rebar["extra_top_x"] + rebar["extra_top_y"]):
        w_z = max(0.35, z["x2"] - z["x1"])
        h_z = max(0.35, z["y2"] - z["y1"])
        ax.add_patch(patches.Rectangle(
            (z["x1"], z["y1"]), w_z, h_z,
            facecolor=(0.96, 0.62, 0.04, 0.22), edgecolor="#f59e0b", lw=1.6, ls="--", zorder=7,
            label="Top Extra Steel (Midspan)" if idx_z == 0 else None,
        ))
        if z["direction"] == "X":
            ax.annotate("", xy=(z["x2"], z["cy"]), xytext=(z["x1"], z["cy"]),
                        arrowprops=dict(arrowstyle="<->", color="#fbbf24", lw=1.8), zorder=8)
        else:
            ax.annotate("", xy=(z["cx"], z["y2"]), xytext=(z["cx"], z["y1"]),
                        arrowprops=dict(arrowstyle="<->", color="#fbbf24", lw=1.8), zorder=8)
        ax.text(
            z["cx"], z["cy"] - (0.28 if z["direction"] == "X" else 0.0),
            f"TOP {z['direction']}: {z['label']}",
            color="#fde68a", fontsize=6.8, fontweight="bold", ha="center", va="center",
            bbox=dict(boxstyle="round,pad=0.16", facecolor="#78350f", edgecolor="#f59e0b", alpha=0.92, lw=0.8),
            zorder=11,
        )

    # Base Mesh Banner Note placed cleanly below the plan (never obscures extra steel!)
    mesh_note = (
        f"BASE MESH (BOTH WAYS):  "
        f"Bottom (B1/B2): {rebar['bot_mesh_str']} (MR={rebar['MR_bot_tm']:.1f} t.m/m')  |  "
        f"Top (T1/T2): {rebar['top_mesh_str']} (MR={rebar['MR_top_tm']:.1f} t.m/m')  |  "
        f"Chairs: Ø{rebar['chair_dia']} (H={rebar['chair_height_cm']:.1f}cm, 1/m²)"
        + (f"  |  Side Brandat: {rebar['n_brandat_rows']}×Ø{rebar['brandat_dia']}" if rebar["has_brandat"] else "")
    )
    ax.text(
        0.50, -0.085, mesh_note,
        transform=ax.transAxes,
        color="#f8fafc", fontsize=8.2, fontweight="bold", va="top", ha="center",
        bbox=dict(boxstyle="round,pad=0.40", facecolor="#1e293b", edgecolor="#38bdf8", alpha=0.95, lw=1.2),
        zorder=14,
    )

    ax.set_title(
        f"Raft Foundation Executive Reinforcement Plan (ECP 203) — t_raft = {t_raft_m*100:.0f} cm | Cover = {cover_cm:.1f} cm",
        color="#f0f9ff", fontsize=11.5, fontweight="bold", pad=12,
    )
    ax.set_xlim(xmin - pad, xmax + pad)
    ax.set_ylim(ymin - pad, ymax + pad)
    ax.set_aspect("equal", adjustable="box")
    ax.tick_params(colors="#94a3b8", labelsize=8)
    for sp in ax.spines.values():
        sp.set_color("#334155")
    if rebar["extra_bot_x"] or rebar["extra_bot_y"] or rebar["extra_top_x"] or rebar["extra_top_y"]:
        ax.legend(
            loc="upper center", bbox_to_anchor=(0.5, -0.015), ncol=2,
            facecolor="#0f172a", edgecolor="#334155", labelcolor="#f1f5f9", fontsize=8.2, frameon=True,
        )

    # ── BOTTOM PANEL: TYPICAL CROSS-SECTION (القطاع النموذجي التفصيلي) ─────────
    L_sec = 7.5  # representative section width (m)
    t_r = max(0.45, t_raft_m)
    t_p = max(0.08, t_pc_m)
    cov_m = cover_cm / 100.0
    wp_thk = 0.025

    # Soil hatching below P.C.
    ax_sec.add_patch(patches.Rectangle((-0.6, -0.45), L_sec + 1.2, 0.45, facecolor="#292524", edgecolor="none", hatch="///", alpha=0.75, zorder=1))
    ax_sec.text(L_sec * 0.78, -0.24, "Compacted Soil / Subgrade", color="#a8a29e", fontsize=8.0, ha="center", va="center", fontweight="bold")

    # P.C. Blinding
    ax_sec.add_patch(patches.Rectangle((-t_p, 0.0), L_sec + 2 * t_p, t_p, facecolor="#64748b", edgecolor="#cbd5e1", lw=1.1, hatch="...", alpha=0.75, zorder=2))
    # Waterproofing membrane
    ax_sec.plot([-t_p * 0.5, L_sec + t_p * 0.5], [t_p + wp_thk * 0.5, t_p + wp_thk * 0.5], color="#c084fc", lw=2.6, zorder=3)

    # R.C. Raft body
    y_bot_rc = t_p + wp_thk
    y_top_rc = y_bot_rc + t_r
    ax_sec.add_patch(patches.Rectangle((0.0, y_bot_rc), L_sec, t_r, facecolor=(0.12, 0.25, 0.42, 0.65), edgecolor="#38bdf8", lw=2.0, zorder=3))

    # Bottom Mesh (U-shaped main bar + transverse dots)
    yb_main = y_bot_rc + cov_m
    yt_main = y_top_rc - cov_m
    ax_sec.plot(
        [cov_m, cov_m, L_sec - cov_m, L_sec - cov_m],
        [yt_main - 0.04, yb_main, yb_main, yt_main - 0.04],
        color="#22d3ee", lw=2.5, zorder=6,
    )
    dot_xs = np.linspace(cov_m + 0.18, L_sec - cov_m - 0.18, 22)
    ax_sec.scatter(dot_xs, np.full_like(dot_xs, yb_main + 0.032), s=18, color="#67e8f9", zorder=7)

    # Top Mesh (U-shaped main bar + transverse dots)
    ax_sec.plot(
        [cov_m + 0.03, cov_m + 0.03, L_sec - cov_m - 0.03, L_sec - cov_m - 0.03],
        [yb_main + 0.05, yt_main, yt_main, yb_main + 0.05],
        color="#fbbf24", lw=2.5, zorder=6,
    )
    ax_sec.scatter(dot_xs, np.full_like(dot_xs, yt_main - 0.032), s=18, color="#fde68a", zorder=7)

    # Side Shrinkage Bars (Brandat) automatically shown if t_raft > 0.60 m!
    if rebar["has_brandat"] and rebar["n_brandat_rows"] > 0:
        n_rows = rebar["n_brandat_rows"]
        ys_br = np.linspace(yb_main + 0.15, yt_main - 0.15, n_rows + 2)[1:-1]
        for ybr in ys_br:
            ax_sec.scatter([cov_m + 0.025, L_sec - cov_m - 0.025], [ybr, ybr], s=32, color="#f472b6", edgecolor="#ffffff", lw=0.6, zorder=8)
        ax_sec.annotate(
            f"Side Shrinkage Bars (Brandat)\n{n_rows} rows Ø{rebar['brandat_dia']} (ECP 203: t > 60 cm)",
            xy=(L_sec - cov_m - 0.025, ys_br[0]),
            xytext=(L_sec + 0.45, y_bot_rc + 0.50 * t_r),
            color="#f9a8d4", fontsize=7.6, fontweight="bold", va="center",
            arrowprops=dict(arrowstyle="->", color="#f472b6", lw=1.2),
            bbox=dict(boxstyle="round,pad=0.22", facecolor="#500724", edgecolor="#f472b6", lw=0.9),
            zorder=10,
        )

    # Steel Chairs (drawn cleanly in hat/Z profile)
    for cx_ch in (2.35, 5.15):
        y_c0 = yb_main + 0.04
        y_c1 = yt_main - 0.045
        chair_x = [cx_ch - 0.30, cx_ch - 0.14, cx_ch - 0.14, cx_ch + 0.14, cx_ch + 0.14, cx_ch + 0.30]
        chair_y = [y_c0, y_c0, y_c1, y_c1, y_c0, y_c0]
        ax_sec.plot(chair_x, chair_y, color="#a3e635", lw=2.2, zorder=8)
    ax_sec.annotate(
        f"Steel Chairs Ø{rebar['chair_dia']}\nH = {rebar['chair_height_cm']:.1f} cm (1/m²)",
        xy=(5.15, 0.5 * (yb_main + yt_main)),
        xytext=(5.15, y_top_rc + 0.35),
        color="#bef264", fontsize=7.6, fontweight="bold", ha="center",
        arrowprops=dict(arrowstyle="->", color="#a3e635", lw=1.2),
        bbox=dict(boxstyle="round,pad=0.22", facecolor="#1a2e05", edgecolor="#84cc16", lw=0.9),
        zorder=10,
    )

    # Two sample columns with Column Starter Dowels (أشاير الأعمدة)
    col_h_show = 0.65
    for cx_col, c_lbl in ((1.10, "Perimeter Col."), (3.75, "Interior Col.")):
        cw = 0.45
        ax_sec.add_patch(patches.Rectangle((cx_col - cw / 2, y_top_rc), cw, col_h_show, facecolor="#475569", edgecolor="#e2e8f0", lw=1.4, zorder=4))
        # Dowel bars anchored on bottom mesh with 90° legs
        ax_sec.plot([cx_col - 0.35, cx_col - 0.15, cx_col - 0.15], [yb_main + 0.05, yb_main + 0.05, y_top_rc + col_h_show + 0.18], color="#fb7185", lw=2.0, zorder=9)
        ax_sec.plot([cx_col + 0.35, cx_col + 0.15, cx_col + 0.15], [yb_main + 0.05, yb_main + 0.05, y_top_rc + col_h_show + 0.18], color="#fb7185", lw=2.0, zorder=9)
        ax_sec.text(cx_col, y_top_rc + col_h_show * 0.5, c_lbl, color="#ffffff", fontsize=7.2, fontweight="bold", ha="center", va="center", zorder=10)

    ax_sec.annotate(
        "Column Dowels (Ld = 60Ø)\nAnchored on Bottom Mesh",
        xy=(3.90, y_top_rc + 0.45), xytext=(6.25, y_top_rc + 0.68),
        color="#fda4af", fontsize=7.6, fontweight="bold", ha="center",
        arrowprops=dict(arrowstyle="->", color="#fb7185", lw=1.2),
        bbox=dict(boxstyle="round,pad=0.20", facecolor="#4c0519", edgecolor="#fb7185", lw=0.9),
        zorder=10,
    )

    # Callouts for Top/Bottom Mesh, P.C., Waterproofing & t_raft dimension
    ax_sec.annotate(
        f"Top Mesh: {rebar['top_mesh_str']}", xy=(2.5, yt_main), xytext=(2.5, y_top_rc + 0.32),
        color="#fde68a", fontsize=7.8, fontweight="bold", ha="center",
        arrowprops=dict(arrowstyle="->", color="#fbbf24", lw=1.1), zorder=10,
    )
    ax_sec.annotate(
        f"Bottom Mesh: {rebar['bot_mesh_str']} | Cover = {cover_cm:.1f} cm", xy=(2.5, yb_main), xytext=(2.5, -0.35),
        color="#67e8f9", fontsize=7.8, fontweight="bold", ha="center",
        arrowprops=dict(arrowstyle="->", color="#22d3ee", lw=1.1), zorder=10,
    )
    # Dimension for t_raft & t_pc on left
    _draw_dim_line(ax_sec, (0.0, y_bot_rc), (0.0, y_top_rc), f"t_raft={t_r*100:.0f}cm", (-0.52, 0.0), color="#38bdf8", fontsize=7.6)
    ax_sec.text(-0.55, t_p * 0.5, f"P.C. {t_p*100:.0f}cm\n+ Insul.", color="#cbd5e1", fontsize=7.0, ha="right", va="center", fontweight="bold")

    ax_sec.set_title("Typical Raft Foundation Cross-Section & Detailing (ECP 203)", color="#e0f2fe", fontsize=10.5, fontweight="bold", pad=8)
    ax_sec.set_xlim(-1.2, L_sec + 2.1)
    ax_sec.set_ylim(-0.58, y_top_rc + col_h_show + 0.45)
    ax_sec.set_aspect("equal", adjustable="box")
    ax_sec.axis("off")

    return fig


# ═══════════════════════════════════════════════════════════════════════════════
# DRAWING 3: FEM ANALYSIS CONTOUR MAPS (MOMENTS M11/M22, SOIL PRESSURE, SETTLEMENT)
# ═══════════════════════════════════════════════════════════════════════════════

def plot_raft_moment_contours(design_res: Dict[str, Any]) -> plt.Figure:
    """
    Dual FEM Bending Moment Contours (M11 in X-dir & M22 in Y-dir) [t.m/m'],
    explicitly highlighting Base Mesh Moment Capacity thresholds (+MR_bot, -MR_top).
    """
    _setup_mpl_theme()
    fig, axes = plt.subplots(1, 2, figsize=(13.6, 6.2), facecolor="#0b1120")

    fem = design_res["fem"]
    rc_poly = design_res["rc_poly"]
    columns = design_res["payload"]["columns"]
    MR_bot = design_res["rebar"]["MR_bot_tm"]
    MR_top = design_res["rebar"]["MR_top_tm"]

    X, Y = np.meshgrid(fem["x_nodes"], fem["y_nodes"])
    specs = [
        (axes[0], fem["M11"], f"FEM Bending Moment M11 (X-Direction) [t.m/m']\n+M: Bottom Tension (Cols) | -M: Top Tension (Midspan)"),
        (axes[1], fem["M22"], f"FEM Bending Moment M22 (Y-Direction) [t.m/m']\n+M: Bottom Tension (Cols) | -M: Top Tension (Midspan)"),
    ]

    for ax, Z, title in specs:
        ax.set_facecolor("#0f172a")
        z_valid = Z[~np.isnan(Z)]
        vmax = max(abs(float(np.min(z_valid))), abs(float(np.max(z_valid))), 1.0) if z_valid.size else 10.0

        cf = ax.contourf(X, Y, Z, levels=22, cmap="RdBu_r", vmin=-vmax, vmax=vmax)
        cbar = fig.colorbar(cf, ax=ax, fraction=0.046, pad=0.04)
        cbar.set_label("Moment (t.m / m')", color="#cbd5e1", fontsize=8.5)
        cbar.ax.tick_params(colors="#cbd5e1", labelsize=7.5)

        # Overlay Base Mesh Moment Capacity Contour Lines (+MR_bot & -MR_top)
        if np.nanmax(Z) > MR_bot:
            cs_b = ax.contour(X, Y, Z, levels=[MR_bot], colors=["#10b981"], linewidths=2.0, linestyles="--")
            ax.clabel(cs_b, fmt=f"+MR_bot={MR_bot:.1f}", fontsize=7.2, colors="#6ee7b7")
        if np.nanmin(Z) < -MR_top:
            cs_t = ax.contour(X, Y, Z, levels=[-MR_top], colors=["#f59e0b"], linewidths=2.0, linestyles="--")
            ax.clabel(cs_t, fmt=f"-MR_top={-MR_top:.1f}", fontsize=7.2, colors="#fde68a")

        # Raft boundary & columns
        ax.add_patch(patches.Polygon(rc_poly, closed=True, facecolor="none", edgecolor="#f8fafc", lw=1.8, zorder=5))
        for c in columns:
            ax.add_patch(patches.Rectangle(
                (float(c["x_min"]), float(c["y_min"])), float(c["width_m"]), float(c["height_m"]),
                facecolor="#0f172a", edgecolor="#f8fafc", lw=0.9, alpha=0.85, zorder=6,
            ))

        ax.set_title(title, color="#e0f2fe", fontsize=9.8, fontweight="bold", pad=10)
        ax.set_aspect("equal", adjustable="box")
        ax.tick_params(colors="#94a3b8", labelsize=7.5)
        for sp in ax.spines.values():
            sp.set_color("#334155")

    fig.tight_layout()
    return fig


def plot_raft_moment_section(
    design_res: Dict[str, Any],
    axis_cut: str = "X",
    coord_val: float = 0.0,
) -> plt.Figure:
    """Plot 1D Moment Section Cut M11(x) at Y=coord_val or M22(y) at X=coord_val with MR_bot / -MR_top envelopes."""
    _setup_mpl_theme()
    fig, ax = plt.subplots(figsize=(11.5, 4.0), facecolor="#0b1120")
    ax.set_facecolor("#0f172a")

    fem = design_res["fem"]
    MR_bot = design_res["rebar"]["MR_bot_tm"]
    MR_top = design_res["rebar"]["MR_top_tm"]

    if axis_cut == "X":
        iy = int(np.argmin(np.abs(fem["y_nodes"] - coord_val)))
        s = fem["x_nodes"]
        m_vals = fem["M11"][iy, :]
        actual_c = float(fem["y_nodes"][iy])
        xlabel = "X Coordinate (m)"
        title = f"Bending Moment Section M11 along X at Y = {actual_c:.2f} m"
    else:
        ix = int(np.argmin(np.abs(fem["x_nodes"] - coord_val)))
        s = fem["y_nodes"]
        m_vals = fem["M22"][:, ix]
        actual_c = float(fem["x_nodes"][ix])
        xlabel = "Y Coordinate (m)"
        title = f"Bending Moment Section M22 along Y at X = {actual_c:.2f} m"

    valid = ~np.isnan(m_vals)
    s_v = s[valid]
    m_v = m_vals[valid]

    ax.axhline(0.0, color="#64748b", lw=1.0)
    ax.axhline(MR_bot, color="#10b981", ls="--", lw=1.6, label=f"+MR Base Bottom Mesh = +{MR_bot:.1f} t.m/m'")
    ax.axhline(-MR_top, color="#f59e0b", ls="--", lw=1.6, label=f"-MR Base Top Mesh = -{MR_top:.1f} t.m/m'")
    ax.axhspan(-MR_top, MR_bot, color="#334155", alpha=0.22)

    ax.plot(s_v, m_v, color="#38bdf8", lw=2.3, label="FEM Moment (t.m/m')")
    ax.fill_between(s_v, MR_bot, m_v, where=(m_v > MR_bot), color="#10b981", alpha=0.40, label="Bottom Extra Needed")
    ax.fill_between(s_v, -MR_top, m_v, where=(m_v < -MR_top), color="#f59e0b", alpha=0.40, label="Top Extra Needed")

    ax.set_title(title, color="#e0f2fe", fontsize=10.2, fontweight="bold")
    ax.set_xlabel(xlabel, color="#cbd5e1", fontsize=9)
    ax.set_ylabel("Moment (t.m / m')", color="#cbd5e1", fontsize=9)
    ax.grid(True, color="#1e293b", lw=0.7)
    ax.tick_params(colors="#94a3b8", labelsize=8)
    for sp in ax.spines.values():
        sp.set_color("#334155")
    ax.legend(
        loc="upper center", bbox_to_anchor=(0.5, -0.055), ncol=4,
        facecolor="#0f172a", edgecolor="#334155", labelcolor="#f1f5f9", fontsize=7.8, frameon=True,
    )
    fig.tight_layout()
    return fig


def plot_raft_soil_settlement_contours(design_res: Dict[str, Any]) -> plt.Figure:
    """Dual FEM Soil Bearing Pressure (kg/cm²) & Settlement (mm) Contours."""
    _setup_mpl_theme()
    fig, axes = plt.subplots(1, 2, figsize=(13.6, 6.2), facecolor="#0b1120")

    fem = design_res["fem"]
    rc_poly = design_res["rc_poly"]
    columns = design_res["payload"]["columns"]
    q_all = design_res["raft_inputs"]["q_all_tm2"] / 10.0
    q_is_net = design_res["raft_inputs"].get("q_all_is_net", True)

    X, Y = np.meshgrid(fem["x_nodes"], fem["y_nodes"])
    Q_plot = (fem["Q_net_w"] if q_is_net else fem["Q_gross_w"]) / 10.0
    q_lbl = "Net Soil Pressure q_net" if q_is_net else "Gross Soil Pressure q_gross"

    # Left: Soil Bearing Pressure (kg/cm²)
    ax0 = axes[0]
    ax0.set_facecolor("#0f172a")
    cf0 = ax0.contourf(X, Y, Q_plot, levels=20, cmap="YlOrRd")
    cb0 = fig.colorbar(cf0, ax=ax0, fraction=0.046, pad=0.04)
    cb0.set_label(f"{q_lbl} (kg/cm²)", color="#cbd5e1", fontsize=8.5)
    cb0.ax.tick_params(colors="#cbd5e1", labelsize=7.5)
    if np.nanmax(Q_plot) > q_all:
        cs_q = ax0.contour(X, Y, Q_plot, levels=[q_all], colors=["#ef4444"], linewidths=2.2, linestyles="--")
        ax0.clabel(cs_q, fmt=f"q_all={q_all:.2f}", fontsize=7.5, colors="#fecaca")
    ax0.add_patch(patches.Polygon(rc_poly, closed=True, facecolor="none", edgecolor="#f8fafc", lw=1.8, zorder=5))
    for c in columns:
        ax0.add_patch(patches.Rectangle((c["x_min"], c["y_min"]), c["width_m"], c["height_m"], facecolor="#0f172a", edgecolor="#f8fafc", lw=0.8, alpha=0.8, zorder=6))
    ax0.set_title(
        f"Soil Contact Pressure ({q_lbl}) [kg/cm²]\nMax = {np.nanmax(Q_plot):.2f} kg/cm² | Min = {np.nanmin(Q_plot):.2f} kg/cm² | q_all = {q_all:.2f} kg/cm²",
        color="#e0f2fe", fontsize=9.8, fontweight="bold", pad=10,
    )
    ax0.set_aspect("equal", adjustable="box")
    ax0.tick_params(colors="#94a3b8", labelsize=7.5)
    for sp in ax0.spines.values():
        sp.set_color("#334155")

    # Right: Total & Differential Settlement (mm)
    ax1 = axes[1]
    ax1.set_facecolor("#0f172a")
    cf1 = ax1.contourf(X, Y, fem["W_gross_mm"], levels=20, cmap="viridis_r")
    cb1 = fig.colorbar(cf1, ax=ax1, fraction=0.046, pad=0.04)
    cb1.set_label("Vertical Settlement w (mm)", color="#cbd5e1", fontsize=8.5)
    cb1.ax.tick_params(colors="#cbd5e1", labelsize=7.5)
    ax1.add_patch(patches.Polygon(rc_poly, closed=True, facecolor="none", edgecolor="#f8fafc", lw=1.8, zorder=5))
    for c in columns:
        ax1.add_patch(patches.Rectangle((c["x_min"], c["y_min"]), c["width_m"], c["height_m"], facecolor="#0f172a", edgecolor="#f8fafc", lw=0.8, alpha=0.8, zorder=6))
    s_sum = fem["summary"]
    ax1.set_title(
        f"Total & Differential Settlement Contours [mm]\nMax = {s_sum['w_max_mm']:.2f} mm | Min = {s_sum['w_min_mm']:.2f} mm | ΔS = {s_sum['diff_settlement_mm']:.2f} mm",
        color="#e0f2fe", fontsize=9.8, fontweight="bold", pad=10,
    )
    ax1.set_aspect("equal", adjustable="box")
    ax1.tick_params(colors="#94a3b8", labelsize=7.5)
    for sp in ax1.spines.values():
        sp.set_color("#334155")

    fig.tight_layout()
    return fig


# ═══════════════════════════════════════════════════════════════════════════════
# AUTOCAD DXF EXPORTER (BOTH SHEETS + DEDICATED NEIGHBOR_HATCH 45° LAYER)
# ═══════════════════════════════════════════════════════════════════════════════

def export_raft_dxf(design_res: Dict[str, Any]) -> str:
    """
    Generate a universal ASCII DXF (AC1009 / R12) containing BOTH sheets:
      1) Concrete Dimensions, Property Line (NEIGHBOR_HATCH 45° layer) & Reactions Plan
      2) Reinforcement Plan (Bottom & Top Extra Steel Zones) + Typical Cross-Section
         (including Side Shrinkage Brandat if t > 60 cm, Steel Chairs & Column Dowels).
    """
    layers = [
        ("RAFT_RC", 4),              # Cyan
        ("RAFT_PC", 8),              # Gray
        ("GRID_AXES", 9),            # Light Gray
        ("COLUMNS", 7),              # White
        ("COL_REACTIONS", 2),        # Yellow
        ("DIMENSIONS", 3),           # Green
        ("NEIGHBOR_HATCH", 1),       # Red (45° Property Line Hatching)
        ("REBAR_BOTTOM_EXTRA", 3),   # Green
        ("REBAR_TOP_EXTRA", 6),      # Magenta
        ("REBAR_NOTES", 7),          # White
        ("TYPICAL_SECTION", 4),      # Cyan
        ("CHAIRS_BRANDAT_DOWELS", 5),# Blue
    ]

    out: List[str] = []
    out.append("0\nSECTION\n2\nHEADER\n9\n$ACADVER\n1\nAC1009\n0\nENDSEC")
    out.append("0\nSECTION\n2\nTABLES")
    out.append(f"0\nTABLE\n2\nLAYER\n70\n{len(layers)}")
    for lname, lcolor in layers:
        out.append(f"0\nLAYER\n2\n{lname}\n70\n0\n62\n{lcolor}\n6\nCONTINUOUS")
    out.append("0\nENDTAB\n0\nENDSEC")
    out.append("0\nSECTION\n2\nENTITIES")

    def _line(layer: str, x1: float, y1: float, x2: float, y2: float):
        out.append(f"0\nLINE\n8\n{layer}\n10\n{x1:.4f}\n20\n{y1:.4f}\n30\n0.0\n11\n{x2:.4f}\n21\n{y2:.4f}\n31\n0.0")

    def _poly(layer: str, pts: List[Tuple[float, float]], closed: bool = True):
        out.append(f"0\nPOLYLINE\n8\n{layer}\n66\n1\n70\n{1 if closed else 0}")
        for px, py in pts:
            out.append(f"0\nVERTEX\n8\n{layer}\n10\n{px:.4f}\n20\n{py:.4f}\n30\n0.0")
        out.append("0\nSEQEND")

    def _text(layer: str, x: float, y: float, text: str, h: float = 0.25, rot: float = 0.0):
        clean = str(text).replace("\n", " ")
        out.append(f"0\nTEXT\n8\n{layer}\n10\n{x:.4f}\n20\n{y:.4f}\n30\n0.0\n40\n{h:.3f}\n50\n{rot:.2f}\n1\n{clean}")

    def _circle(layer: str, cx: float, cy: float, r: float):
        out.append(f"0\nCIRCLE\n8\n{layer}\n10\n{cx:.4f}\n20\n{cy:.4f}\n30\n0.0\n40\n{r:.4f}")

    payload = design_res["payload"]
    columns = payload["columns"]
    grid_lines = payload["grid_lines"]
    rc_poly = design_res["rc_poly"]
    pc_poly = design_res["pc_poly"]
    edges = design_res["edges"]
    col_pw_tot = design_res["col_pw_tot"]
    rebar = design_res["rebar"]
    t_raft_m = design_res["raft_inputs"]["t_raft_m"]
    t_pc_m = design_res["raft_inputs"].get("t_pc_m", 0.10)
    cover_cm = design_res["raft_inputs"].get("cover_cm", 7.0)

    xs_all = [p[0] for p in pc_poly]
    ys_all = [p[1] for p in pc_poly]
    xmin, xmax = min(xs_all), max(xs_all)
    ymin, ymax = min(ys_all), max(ys_all)
    span_x = max(xmax - xmin, 6.0)
    span_y = max(ymax - ymin, 6.0)

    def _emit_plan_base(dx_shift: float, dy_shift: float, include_pc: bool = True, include_reactions: bool = True):
        # Grid axes
        for xa in grid_lines.get("x_axes", []):
            xv = float(xa["coord"]) + dx_shift
            _line("GRID_AXES", xv, ymin - 1.5 + dy_shift, xv, ymax + 1.5 + dy_shift)
            _circle("GRID_AXES", xv, ymax + 1.9 + dy_shift, 0.35)
            _text("GRID_AXES", xv - 0.15, ymax + 1.78 + dy_shift, xa["label"], 0.28)
        for ya in grid_lines.get("y_axes", []):
            yv = float(ya["coord"]) + dy_shift
            _line("GRID_AXES", xmin - 1.5 + dx_shift, yv, xmax + 1.5 + dx_shift, yv)
            _circle("GRID_AXES", xmin - 1.9 + dx_shift, yv, 0.35)
            _text("GRID_AXES", xmin - 2.08 + dx_shift, yv - 0.12, ya["label"], 0.28)

        # P.C. & R.C. boundaries
        if include_pc:
            _poly("RAFT_PC", [(p[0] + dx_shift, p[1] + dy_shift) for p in pc_poly], closed=True)
        _poly("RAFT_RC", [(p[0] + dx_shift, p[1] + dy_shift) for p in rc_poly], closed=True)

        # 45° Property Line Hatching on dedicated NEIGHBOR_HATCH layer
        for e in edges:
            if e["is_neighbor"]:
                p1 = (e["rc_p1"][0] + dx_shift, e["rc_p1"][1] + dy_shift)
                p2 = (e["rc_p2"][0] + dx_shift, e["rc_p2"][1] + dy_shift)
                quad, hlines = _build_neighbor_hatch_segments(p1, p2, e["normal"], strip_width=0.35, spacing=0.20)
                if quad:
                    _poly("NEIGHBOR_HATCH", quad, closed=True)
                    for (xa, ya), (xb, yb) in hlines:
                        _line("NEIGHBOR_HATCH", xa, ya, xb, yb)
                    ang = math.degrees(math.atan2(p2[1] - p1[1], p2[0] - p1[0]))
                    if ang > 90:
                        ang -= 180
                    elif ang < -90:
                        ang += 180
                    mx = 0.5 * (p1[0] + p2[0]) + 0.65 * e["normal"][0]
                    my = 0.5 * (p1[1] + p2[1]) + 0.65 * e["normal"][1]
                    _text("NEIGHBOR_HATCH", mx, my, "PROPERTY LINE (NEIGHBOR)", 0.26, rot=ang)
            else:
                # Cantilever dimension annotation
                nx_u, ny_u = e["normal"]
                bm = (e["mid"][0] + dx_shift, e["mid"][1] + dy_shift)
                p_out = (bm[0] + e["offset_m"] * nx_u, bm[1] + e["offset_m"] * ny_u)
                _line("DIMENSIONS", bm[0], bm[1], p_out[0], p_out[1])
                _text("DIMENSIONS", p_out[0] + 0.30 * nx_u, p_out[1] + 0.30 * ny_u, f"Cant={e['offset_m']:.2f}m", 0.24)

        # Columns & Reactions
        for c, pw in zip(columns, col_pw_tot):
            x0, x1 = float(c["x_min"]) + dx_shift, float(c["x_max"]) + dx_shift
            y0, y1 = float(c["y_min"]) + dy_shift, float(c["y_max"]) + dy_shift
            _poly("COLUMNS", [(x0, y0), (x1, y0), (x1, y1), (x0, y1)], closed=True)
            _line("COLUMNS", x0, y0, x1, y1)
            _line("COLUMNS", x0, y1, x1, y0)
            if include_reactions:
                _text("COL_REACTIONS", x1 + 0.15, y1 + 0.12, f"{c['id']} ({int(round(c['b_cm']))}x{int(round(c['t_cm']))}) P={pw:.1f}t", 0.22)
            else:
                _text("COL_REACTIONS", float(c["center_x"]) + dx_shift - 0.12, float(c["center_y"]) + dy_shift - 0.08, c["id"], 0.20)

    # ── SHEET 1: CONCRETE DIMENSIONS, PROPERTY LINE & REACTIONS PLAN ─────────
    _emit_plan_base(0.0, 0.0, include_pc=True, include_reactions=True)
    _text("REBAR_NOTES", xmin, ymax + 2.8, f"SHEET 1: RAFT CONCRETE DIMENSIONS & REACTIONS PLAN (t_raft={t_raft_m:.2f}m, t_pc={t_pc_m:.2f}m)", 0.38)

    # ── SHEET 2: REINFORCEMENT PLAN (SHIFTED RIGHT) ──────────────────────────
    s2_dx = span_x + 8.0
    _emit_plan_base(s2_dx, 0.0, include_pc=False, include_reactions=False)
    _text("REBAR_NOTES", xmin + s2_dx, ymax + 2.8, f"SHEET 2: RAFT REINFORCEMENT PLAN (BOT: {rebar['bot_mesh_str']}, TOP: {rebar['top_mesh_str']})", 0.38)

    for z in rebar["extra_bot_x"] + rebar["extra_bot_y"]:
        _poly("REBAR_BOTTOM_EXTRA", [
            (z["x1"] + s2_dx, z["y1"]), (z["x2"] + s2_dx, z["y1"]),
            (z["x2"] + s2_dx, z["y2"]), (z["x1"] + s2_dx, z["y2"]),
        ], closed=True)
        _text("REBAR_BOTTOM_EXTRA", z["cx"] + s2_dx - 0.8, z["cy"], f"BOT {z['direction']} {z['label']}", 0.22)

    for z in rebar["extra_top_x"] + rebar["extra_top_y"]:
        _poly("REBAR_TOP_EXTRA", [
            (z["x1"] + s2_dx, z["y1"]), (z["x2"] + s2_dx, z["y1"]),
            (z["x2"] + s2_dx, z["y2"]), (z["x1"] + s2_dx, z["y2"]),
        ], closed=True)
        _text("REBAR_TOP_EXTRA", z["cx"] + s2_dx - 0.8, z["cy"], f"TOP {z['direction']} {z['label']}", 0.22)

    # ── TYPICAL CROSS-SECTION BELOW SHEET 2 ──────────────────────────────────
    sec_x0 = xmin + s2_dx
    sec_y0 = ymin - 5.5
    L_sec = max(6.5, min(span_x, 10.0))
    cov_m = cover_cm / 100.0
    # P.C. box
    _poly("RAFT_PC", [(sec_x0 - t_pc_m, sec_y0), (sec_x0 + L_sec + t_pc_m, sec_y0),
                      (sec_x0 + L_sec + t_pc_m, sec_y0 + t_pc_m), (sec_x0 - t_pc_m, sec_y0 + t_pc_m)], closed=True)
    # R.C. box
    y_rc0 = sec_y0 + t_pc_m
    y_rc1 = y_rc0 + t_raft_m
    _poly("TYPICAL_SECTION", [(sec_x0, y_rc0), (sec_x0 + L_sec, y_rc0),
                              (sec_x0 + L_sec, y_rc1), (sec_x0, y_rc1)], closed=True)
    # Bottom & Top Mesh bars
    _poly("REBAR_BOTTOM_EXTRA", [
        (sec_x0 + cov_m, y_rc1 - cov_m - 0.05),
        (sec_x0 + cov_m, y_rc0 + cov_m),
        (sec_x0 + L_sec - cov_m, y_rc0 + cov_m),
        (sec_x0 + L_sec - cov_m, y_rc1 - cov_m - 0.05),
    ], closed=False)
    _poly("REBAR_TOP_EXTRA", [
        (sec_x0 + cov_m + 0.03, y_rc0 + cov_m + 0.05),
        (sec_x0 + cov_m + 0.03, y_rc1 - cov_m),
        (sec_x0 + L_sec - cov_m - 0.03, y_rc1 - cov_m),
        (sec_x0 + L_sec - cov_m - 0.03, y_rc0 + cov_m + 0.05),
    ], closed=False)
    # Side shrinkage brandat dots if t > 0.60 m
    if rebar["has_brandat"] and rebar["n_brandat_rows"] > 0:
        ys_br = np.linspace(y_rc0 + cov_m + 0.15, y_rc1 - cov_m - 0.15, rebar["n_brandat_rows"] + 2)[1:-1]
        for ybr in ys_br:
            _circle("CHAIRS_BRANDAT_DOWELS", sec_x0 + cov_m + 0.03, float(ybr), 0.025)
            _circle("CHAIRS_BRANDAT_DOWELS", sec_x0 + L_sec - cov_m - 0.03, float(ybr), 0.025)
    # Chair symbol
    ch_x = sec_x0 + 0.5 * L_sec
    _poly("CHAIRS_BRANDAT_DOWELS", [
        (ch_x - 0.30, y_rc0 + cov_m + 0.03),
        (ch_x - 0.15, y_rc0 + cov_m + 0.03),
        (ch_x - 0.15, y_rc1 - cov_m - 0.03),
        (ch_x + 0.15, y_rc1 - cov_m - 0.03),
        (ch_x + 0.15, y_rc0 + cov_m + 0.03),
        (ch_x + 0.30, y_rc0 + cov_m + 0.03),
    ], closed=False)
    _text("TYPICAL_SECTION", sec_x0, y_rc1 + 0.65,
          f"TYPICAL CROSS-SECTION: t_raft={t_raft_m:.2f}m | BOT {rebar['bot_mesh_str']} | TOP {rebar['top_mesh_str']} | CHAIRS Ø{rebar['chair_dia']} H={rebar['chair_height_cm']:.1f}cm",
          0.26)

    out.append("0\nENDSEC\n0\nEOF")
    return "\n".join(out)


# ═══════════════════════════════════════════════════════════════════════════════
# EXCEL BOQ, RAW MATERIALS & BBS EXPORTER (OPENPYXL)
# ═══════════════════════════════════════════════════════════════════════════════

def export_raft_excel(design_res: Dict[str, Any]) -> bytes:
    """Export all Module 8 quantity surveys, raw materials mix, punching checks & steel BBS to Excel (.xlsx)."""
    import openpyxl
    from openpyxl.styles import Font, PatternFill, Alignment, Border, Side

    wb = openpyxl.Workbook()
    header_fill = PatternFill("solid", fgColor="0F172A")
    header_font = Font(name="Calibri", size=11, bold=True, color="38BDF8")
    bold_font = Font(name="Calibri", size=10, bold=True)
    thin = Side(border_style="thin", color="CBD5E1")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)

    def _style_sheet(ws, headers: List[str], rows: List[List[Any]]):
        ws.sheet_view.rightToLeft = True
        ws.append(headers)
        for col_i in range(1, len(headers) + 1):
            cell = ws.cell(row=1, column=col_i)
            cell.fill = header_fill
            cell.font = header_font
            cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
            cell.border = border
        for r_vals in rows:
            ws.append(r_vals)
        for row_cells in ws.iter_rows(min_row=2, max_row=ws.max_row):
            for c in row_cells:
                c.alignment = Alignment(horizontal="center", vertical="center")
                c.border = border
        for col in ws.columns:
            max_l = max((len(str(c.value or "")) for c in col), default=10)
            ws.column_dimensions[col[0].column_letter].width = min(max(max_l + 4, 14), 42)

    boq = design_res["boq"]
    mats = boq["materials"]
    rigid = design_res["rigid"]
    fem_s = design_res["fem"]["summary"]
    rebar = design_res["rebar"]

    # Sheet 1: Concrete, Excavation & Waterproofing BOQ
    ws1 = wb.active
    ws1.title = "Concrete_Excavation_BOQ"
    _style_sheet(ws1, ["البند (Item)", "الوحدة (Unit)", "الكمية (Quantity)", "ملاحظات هندسية"], [
        ["أعمال الحفر حتى منسوب التأسيس (Excavation)", "m³", boq["vol_exc_m3"], f"Df + t_pc = {design_res['raft_inputs']['Df_m'] + design_res['raft_inputs'].get('t_pc_m', 0.10):.2f} m"],
        ["خرسانة عادية للفرشة (P.C. Blinding)", "m³", boq["vol_pc_m3"], f"المساحة = {boq['area_pc_m2']} m² × سمك {design_res['raft_inputs'].get('t_pc_m', 0.10):.2f} m"],
        ["خرسانة مسلحة للبشة (R.C. Raft Foundation)", "m³", boq["vol_rc_m3"], f"المساحة = {boq['area_rc_m2']} m² × سمك {design_res['raft_inputs']['t_raft_m']:.2f} m"],
        ["أعمال العزل للرطوبة والمياه (Waterproofing)", "m²", boq["area_waterproof_m2"], "أسفل اللبشة + الجوانب المحيطية"],
        ["أعمال الردم فوق اللبشة وحولها (Backfill)", "m³", boq["vol_backfill_m3"], f"سمك الردم فوق اللبشة = {design_res['overburden']['h_backfill_m']:.2f} m"],
        ["إجمالي حديد التسليح (Total Reinforcing Steel)", "ton", boq["total_steel_ton"], f"معدل التسليح = {boq['steel_ratio_kg_m3']} kg/m³"],
    ])

    # Sheet 2: Raw Materials Mix (ECP 203)
    ws2 = wb.create_sheet("Raw_Materials_Mix")
    _style_sheet(ws2, ["نوع الخرسانة", "الحجم (m³)", "محتوى الأسمنت (kg/m³)", "الأسمنت (ton)", "الأسمنت (شكارة 50 كجم)", "الرمل (m³)", "الزلط / السن (m³)"], [
        ["خرسانة عادية (P.C.)", mats["pc"]["vol_m3"], mats["pc"]["cement_kg_m3"], mats["pc"]["cement_ton"], mats["pc"]["cement_bags"], mats["pc"]["sand_m3"], mats["pc"]["gravel_m3"]],
        ["خرسانة مسلحة (R.C.)", mats["rc"]["vol_m3"], mats["rc"]["cement_kg_m3"], mats["rc"]["cement_ton"], mats["rc"]["cement_bags"], mats["rc"]["sand_m3"], mats["rc"]["gravel_m3"]],
        ["الإجمالي (TOTAL)", round(mats["pc"]["vol_m3"] + mats["rc"]["vol_m3"], 2), "—", mats["total"]["cement_ton"], mats["total"]["cement_bags"], mats["total"]["sand_m3"], mats["total"]["gravel_m3"]],
    ])

    # Sheet 3: Steel BBS & Diameter Summary
    ws3 = wb.create_sheet("Steel_BBS_Weights")
    bbs_headers = ["البند / الوظيفة", "الوظيفة", "القطر (mm)", "العدد (سيخ)", "طول السيخ (م)", "إجمالي الطول (م.ط)", "الوزن (kg)", "الوزن (ton)"]
    bbs_data = [[r[h] for h in bbs_headers] for r in boq["bbs_rows"]]
    bbs_data.append(["الإجمالي الكلي للحديد (TOTAL STEEL)", "—", "—", "—", "—", "—", boq["total_steel_kg"], boq["total_steel_ton"]])
    _style_sheet(ws3, bbs_headers, bbs_data)

    ws4 = wb.create_sheet("Steel_By_Diameter")
    _style_sheet(ws4, ["القطر (Diameter)", "إجمالي الطول (م.ط)", "الوزن (kg)", "الوزن (ton)", "النسبة (%)"], [
        [d["القطر (Diameter)"], d["إجمالي الطول (م.ط)"], d["الوزن (kg)"], d["الوزن (ton)"], d["النسبة (%)"]]
        for d in boq["dia_summary"]
    ])

    # Sheet 5: Punching & Checks Summary
    ws5 = wb.create_sheet("Punching_And_Soil_Check")
    _style_sheet(ws5, ["العمود", "القطاع (cm)", "الموقع", "Pu (ton)", "b0 (m)", "Qup (ton)", "qup (MPa)", "qcup (MPa)", "النسبة", "الحالة"], [
        [p["id"], p["section_cm"], p["location"], p["Pu_ton"], p["b0_m"], p["Qup_ton"], p["qup_mpa"], p["qcup_mpa"], p["ratio"], p["status"]]
        for p in design_res["punching"]
    ])

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
