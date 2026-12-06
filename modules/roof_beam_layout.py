"""
modules/roof_beam_layout.py
================================================================================
Automated Roof Beams & Drop Beams (تصميم وتفريد ونماذج كمرات السقف والكوابيل)
Classification, Continuity Derivation, Structural Design, and 3-Model Grouping
Engine for Module 1 (ECP 203-2018).

Key Capabilities:
1. Coordinates & Connectivity Extraction:
   - Reads active columns and grid layout from Module 1.
   - Merges any existing custom drop beams from Drop Beams Engine.
   - Extracts orthogonal grid lines (X and Y directions) connecting columns.
   - Identifies cantilever zones (left, right, top, bottom) and generates
     cantilever beams (CB) extending to the slab edge.
2. Support Continuity Derivation (حالة الاستمرارية والدعم):
   - Simply Supported (حر من الطرفين) for 2-column line
   - Continuous from One End (مستمر من طرف واحد) for terminal spans of multi-column lines
   - Continuous from Both Ends (مستمر من الطرفين) for interior spans
   - Cantilever (كابولي) for cantilever beams with main top steel
3. Comprehensive Structural Design (per ECP 203):
   - Drop Beam Self-weight (stem below slab) + Tributary Slab Load (which already includes equivalent distributed wall load).
   - Bending moments (positive and negative), shear forces.
   - Recommended depth t_calc (deflection limit & flexure).
   - Bottom & top reinforcement, skin/shrinkage side bars (t >= 60 cm), stirrups.
4. Automatic Grouping into 3 Execution Models (B1, B2, B3) + Cantilevers (CB):
   - Sorts regular beams descending by structural demand.
   - Divides into B1 (Heavy), B2 (Medium), B3 (Light), plus CB (Cantilevers).
   - Applies Governing Envelope Rule (max t, max As_bot, max As_top, max stirrups).
   - Dynamic re-design when depth is modified by the user.
5. Bill of Quantities (BOQ):
   - Concrete volume, rebar weight by bar diameter, cement, sand, gravel.
================================================================================
"""

import math
import pandas as pd
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.patches as patches


def extract_roof_beams_and_models(
    active_columns: list,
    drop_beams: list = None,
    cantilevers: dict = None,
    Lx_spans: list = None,
    Ly_spans: list = None,
    ts_cm: float = 20.0,
    Wu_slab: float = 1.45,
    Fcu: float = 250.0,
    Fy: float = 4000.0,
    b_unified: float = 25.0,
    has_wall: bool = False,
    h_wall: float = 0.0,
    t_wall: float = 0.0,
    gamma_brick: float = 1.80,
    phi_bot: int = 16,
    phi_top: int = 12,
    phi_st: int = 8,
    phi_side: int = 10,
    stirrups_per_m: int = 6,
    user_overrides: dict = None,
    slab_bounds: dict = None,
) -> dict:
    """
    Extracts, designs, and groups actual user-defined roof beams and cantilevers from
    Plan Structural Management (fs_drop_beams) without fabricating unentered grid beams.
    """
    # 1. Fetch user drop beams from parameter or session_state as single source of truth
    if drop_beams is None:
        try:
            import streamlit as st
            drop_beams = st.session_state.get("fs_drop_beams")
            if drop_beams is None and "cfg" in st.session_state:
                drop_beams = st.session_state["cfg"].get("fs_drop_beams")
        except Exception:
            drop_beams = None

    if not isinstance(drop_beams, list):
        drop_beams = []

    # If no drop beams are defined in Plan Structural Management, return clean empty structure
    if not active_columns or not drop_beams:
        return {
            "all_links": [],
            "roof_beams": [],
            "cantilever_beams": [],
            "all_roof_beams": [],
            "models_schedule": [],
            "models_dict": {},
            "boq": {
                "conc_vol_rc": 0.0, "steel_kg_tot": 0.0, "steel_ton_tot": 0.0,
                "cement_ton": 0.0, "cement_bags": 0, "sand_m3": 0.0,
                "gravel_m3": 0.0, "dia_map": {}, "steel_ratio_kg_m3": 0.0,
            },
            "classification_rows": [],
            "detailed_schedule_rows": [],
            "slab_bounds": slab_bounds or {},
            "cantilevers": cantilevers or {},
            "all_safe": True,
            "unsafe_models": [],
            "safety_errors": [],
        }

    cover_cm = 4.0
    fy_st = 2400.0 if phi_st <= 8 else 4000.0
    qcu = 0.75 * math.sqrt(max(1.0, Fcu) / 1.5)
    qu_max = 2.20 * math.sqrt(max(1.0, Fcu) / 1.5)
    area_1bot = math.pi * ((phi_bot / 10.0) ** 2) / 4.0
    area_1top = math.pi * ((phi_top / 10.0) ** 2) / 4.0
    area_1st = math.pi * ((phi_st / 10.0) ** 2) / 4.0
    n_branches = 4 if b_unified >= 40.0 else 2

    from modules.drop_beams_engine import recompute_all_drop_beams
    eff_sb = slab_bounds or {}
    cant_dict = cantilevers or {}

    # ── Step A: Structural Recomputation of User Beams ──────────────────────
    # Apply unified width b_unified and default main diameter phi_bot cleanly onto copies
    # so changing Roof Beams Design parameters immediately redesigns every beam.
    _rb_input_beams = []
    for _db in drop_beams:
        if isinstance(_db, dict):
            _db_cp = dict(_db)
            _db_cp["b_cm"] = float(b_unified)
            _db_cp["dia_main"] = int(phi_bot)
            _rb_input_beams.append(_db_cp)

    recomputed_user_beams = recompute_all_drop_beams(
        _rb_input_beams,
        b_cm=b_unified,
        dia_main=phi_bot,
        col_w_cm=30.0,
        col_d_cm=50.0,
        Fcu=Fcu,
        Fy=Fy,
        Wu_slab=Wu_slab,
        wall_load=(gamma_brick * t_wall * h_wall) if has_wall else 0.45,
        ts_cm=ts_cm,
        columns_list=active_columns,
        cantilevers=cant_dict,
        grid_bounds=eff_sb,
    )

    analyzed_roof_beams = []
    for idx, b in enumerate(recomputed_user_beams, start=1):
        p1 = b.get("p1_face") or b.get("p1_grid") or b.get("p1", [0, 0])
        p2 = b.get("p2_face") or b.get("p2_grid") or b.get("p2", [0, 0])
        p1_g = b.get("p1_grid") or b.get("p1", [0, 0])
        p2_g = b.get("p2_grid") or b.get("p2", [0, 0])

        is_cant = bool(b.get("is_cantilever") or b.get("beam_type_category") == "cantilever_beam" or b.get("is_continuous") == "cantilever")
        span_m = float(b.get("total_span_m", math.hypot(p2[0] - p1[0], p2[1] - p1[1])))
        clear_span_m = float(b.get("clear_span_m", span_m))

        Mu_pos = 0.0 if is_cant else float(b.get("Mu_ton_m", 0.0))
        Mu_neg = float(b.get("Mu_ton_m", 0.0)) if is_cant else 0.0
        Qu = float(b.get("Vu_ton", 0.0))

        b_cm = float(b.get("b_cm", b_unified))
        t_cm = float(b.get("t_cm", 60.0))
        d_cm = float(b.get("d_cm", max(10.0, t_cm - cover_cm)))

        n_bot = int(b.get("n_bars_btm", 2))
        n_top = int(b.get("n_bars_top", 2))
        st_req = int(b.get("stirrup_n", stirrups_per_m))
        n_side = int(b.get("n_skin_per_side", 0) * 2)

        cont_str = b.get("is_continuous", "simple")
        if is_cant:
            supp_cond = "Cantilever (كابولي طرفي)"
        elif cont_str == "both_ends":
            supp_cond = "Continuous from Both Ends (مستمر من الطرفين)"
        elif cont_str == "one_end":
            supp_cond = "Continuous from One End (مستمر من طرف واحد)"
        else:
            supp_cond = "Simply Supported (حر من الطرفين)"

        supp_desc = str(b.get("supports_desc", "ركيزة ⟷ ركيزة"))
        axis_name = str(b.get("axis_name", ""))
        instance_id = str(b.get("id", f"B{idx}"))

        demand_score = round(max(Mu_pos, Mu_neg) * 10.0 + span_m * 2.0 + t_cm, 2)

        qu = (Qu * 1000.0) / (b_cm * d_cm) if (b_cm * d_cm) > 0 else 0.0
        if qu > qu_max:
            shear_status = "⚠️ غير آمن قصاً (يلزم زيادة القطاع)"
        elif qu > qcu:
            shear_status = "✅ آمن بالكانات"
        else:
            shear_status = "✅ آمن خرسانة فقط"

        n_br = 4 if b_cm >= 40.0 else 2

        analyzed_roof_beams.append({
            "elem_id": instance_id,
            "beam_id": instance_id,
            "instance_id": instance_id,
            "dir": "X" if abs(p2[0] - p1[0]) >= abs(p2[1] - p1[1]) else "Y",
            "axis_name": axis_name or f"Beam {instance_id}",
            "col_str": supp_desc,
            "span_m": span_m,
            "clear_span_m": clear_span_m,
            "L_des": span_m,
            "supp_cond": supp_cond,
            "is_continuous": cont_str,
            "is_cantilever": is_cant,
            "b_cm": b_cm,
            "t_calc": t_cm,
            "t_cm": t_cm,
            "Mu_pos": Mu_pos,
            "Mu_neg": Mu_neg,
            "Qu": Qu,
            "As_bot_req": n_bot * area_1bot,
            "As_top_req": n_top * area_1top,
            "n_bot": n_bot,
            "phi_bot": phi_bot,
            "n_top": n_top,
            "phi_top": phi_top,
            "total_side_bars": n_side,
            "phi_side": phi_side,
            "stirrups_per_m": st_req,
            "phi_st": phi_st,
            "n_branches": n_br,
            "demand_score": demand_score,
            "shear_status": shear_status,
            "p1": p1,
            "p2": p2,
            "p1_grid": p1_g,
            "p2_grid": p2_g,
        })

    # ── Step B: Grouping into Models (B1, B2, B3, CB1) ──────────────────────
    reg_beams = [b for b in analyzed_roof_beams if not b["is_cantilever"]]
    cant_beams = [b for b in analyzed_roof_beams if b["is_cantilever"]]

    reg_beams.sort(key=lambda b: b["demand_score"], reverse=True)
    n_reg = len(reg_beams)
    group_assignments = {}

    if n_reg == 1:
        group_assignments[reg_beams[0]["beam_id"]] = "B1"
    elif n_reg == 2:
        group_assignments[reg_beams[0]["beam_id"]] = "B1"
        group_assignments[reg_beams[1]["beam_id"]] = "B2"
    elif n_reg >= 3:
        cut1 = int(math.ceil(n_reg / 3.0))
        cut2 = int(math.ceil(2.0 * n_reg / 3.0))
        for i, rb in enumerate(reg_beams):
            if i < cut1:
                group_assignments[rb["beam_id"]] = "B1"
            elif i < cut2:
                group_assignments[rb["beam_id"]] = "B2"
            else:
                group_assignments[rb["beam_id"]] = "B3"

    for cb in cant_beams:
        group_assignments[cb["beam_id"]] = "CB1"

    # Compute Governing Envelopes
    models_dict = {}
    overrides = user_overrides or {}

    model_categories = [
        ("B1", "B1 (Heavy — قطاع ثقيل لأعلى عزوم وبحور سقف)"),
        ("B2", "B2 (Medium — قطاع متوسط للبحور المعتدلة بالسقف)"),
        ("B3", "B3 (Light — قطاع خفيف للبحور القصيرة وقواطيع المباني)"),
    ]
    if cant_beams:
        model_categories.append(("CB1", "CB1 (Cantilever — كمرات كابولية بأعلى عزوم سالبة وشوك علوية)"))

    for mark, label in model_categories:
        grp = [b for b in analyzed_roof_beams if group_assignments.get(b["beam_id"]) == mark]
        if not grp:
            continue

        env_t = max(b["t_calc"] for b in grp)
        env_t = float(math.ceil(env_t / 5.0) * 5.0)
        ov_t = float(overrides.get(f"{mark}_t", env_t))
        m_phi_bot = int(overrides.get(f"{mark}_phi_bot", phi_bot))
        m_phi_top = int(overrides.get(f"{mark}_phi_top", phi_top))

        # Recompute flexural steel, shear stirrups, and bar counts with execution depth ov_t and actual diameters
        area_1bot_m = math.pi * ((m_phi_bot / 10.0) ** 2) / 4.0
        area_1top_m = math.pi * ((m_phi_top / 10.0) ** 2) / 4.0
        fy_st_rb = 2400.0 if phi_st <= 8 else 4000.0

        for b in grp:
            b["phi_bot"] = m_phi_bot
            b["phi_top"] = m_phi_top
            if abs(ov_t - float(b.get("t_calc", ov_t))) > 0.01:
                d_exec = max(10.0, ov_t - cover_cm)
                b_w = max(10.0, float(b.get("b_cm", b_unified)))
                Mu_gov = float(b["Mu_neg"]) if mark == "CB1" else float(b["Mu_pos"])
                denom_rb = math.sqrt((Mu_gov * 100000.0) / (max(1.0, Fcu) * b_w)) if Mu_gov > 0 else 1.0
                C1_rb = d_exec / denom_rb if denom_rb > 0 else 5.0
                if C1_rb >= 4.85:
                    J_rb = 0.826
                elif C1_rb < 2.78:
                    J_rb = 0.670
                else:
                    term_rb = max(0.0, 1.0 - (2.0 * Mu_gov * 100000.0) / (0.85 * max(1.0, Fcu) * b_w * (d_exec ** 2)))
                    cd_rb = (1.0 - math.sqrt(term_rb)) / 0.80
                    J_rb = min(0.826, max(0.67, 1.0 - 0.40 * cd_rb))
                As_flex_rb = (Mu_gov * 100000.0) / (max(1.0, Fy) * J_rb * d_exec) if (Fy * J_rb * d_exec) > 0 else 0.0
                As_min_rb = max(0.0015 * b_w * d_exec, (1.1 / max(1.0, Fy)) * b_w * d_exec)
                As_main_rb = max(As_flex_rb, As_min_rb)
                As_sec_rb = max(0.20 * As_main_rb, As_min_rb)
                if mark == "CB1":
                    b["As_top_req"] = As_main_rb
                    b["As_bot_req"] = As_sec_rb
                else:
                    b["As_bot_req"] = As_main_rb
                    b["As_top_req"] = As_sec_rb
                qu_rb = (float(b["Qu"]) * 1000.0) / (b_w * d_exec) if (b_w * d_exec) > 0 else 0.0
                n_br_rb = 4 if b_w >= 40.0 else 2
                if qu_rb > qu_max:
                    b["shear_status"] = "⚠️ غير آمن قصاً (يلزم زيادة القطاع)"
                    b["stirrups_per_m"] = stirrups_per_m
                elif qu_rb > qcu:
                    qsu_rb = qu_rb - (qcu / 2.0)
                    As_st_rb = (qsu_rb * b_w * 100.0) / (fy_st_rb / 1.15) if fy_st_rb > 0 else 0.0
                    b["stirrups_per_m"] = max(stirrups_per_m, int(math.ceil(As_st_rb / max(0.01, n_br_rb * area_1st))))
                    b["shear_status"] = "✅ آمن بالكانات"
                else:
                    b["stirrups_per_m"] = stirrups_per_m
                    b["shear_status"] = "✅ آمن خرسانة فقط"

            if mark == "CB1":
                b["n_top"] = max(2, int(math.ceil(b["As_top_req"] / max(0.01, area_1top_m))))
                b["n_bot"] = max(2, int(math.ceil(b["As_bot_req"] / max(0.01, area_1bot_m))))
            else:
                b["n_bot"] = max(2, int(math.ceil(b["As_bot_req"] / max(0.01, area_1bot_m))))
                b["n_top"] = max(2, int(math.ceil(b["As_top_req"] / max(0.01, area_1top_m))))

        env_b = max(b["b_cm"] for b in grp)
        env_nbot = max(b["n_bot"] for b in grp)
        env_ntop = max(b["n_top"] for b in grp)
        env_st = max(b["stirrups_per_m"] for b in grp)

        ov_nbot = int(overrides.get(f"{mark}_nbot", env_nbot))
        ov_ntop = int(overrides.get(f"{mark}_ntop", env_ntop))
        ov_st = int(overrides.get(f"{mark}_stirrups", env_st))

        if ov_t >= 60.0:
            side_spaces = math.ceil((ov_t - 2.0 * cover_cm) / 30.0)
            env_side_rows = max(1, side_spaces - 1)
        else:
            env_side_rows = 0
        env_side_bars = 2 * env_side_rows

        tot_len_m = sum(b["span_m"] for b in grp)
        n_br = 4 if env_b >= 40.0 else 2

        # ── Comprehensive ECP 203 Safety & Reinforcement Detailing Verification ──
        model_errors = []
        is_cant_m = (mark == "CB1")
        d_exec_m = max(10.0, ov_t - cover_cm)
        b_exec_m = max(10.0, float(env_b))
        Mu_gov_m = max((float(b["Mu_neg"]) if is_cant_m else float(b["Mu_pos"])) for b in grp)
        Qu_gov_m = max(float(b["Qu"]) for b in grp)

        # 1. Minimum Depth vs Slab Thickness & Deflection (ECP 203 Table 4-10)
        t_defl_reqs = []
        for b in grp:
            ln_cm = float(b.get("clear_span_m", b.get("span_m", 0.0))) * 100.0
            c_str = str(b.get("is_continuous", "simple"))
            if b.get("is_cantilever") or c_str == "cantilever":
                t_defl_reqs.append(ln_cm / 8.0)
            elif c_str == "both_ends":
                t_defl_reqs.append(ln_cm / 21.0)
            elif c_str == "one_end":
                t_defl_reqs.append(ln_cm / 18.5)
            else:
                t_defl_reqs.append(ln_cm / 16.0)
        t_defl_min_m = max(t_defl_reqs) if t_defl_reqs else 0.0
        if ov_t < float(ts_cm):
            model_errors.append(
                f"عمق الكمرة ({ov_t:.0f} سم) أقل من سُمك البلاطة ({ts_cm:.0f} سم) — غير مسموح هندسياً. يلزم زيادة عمق الكمرة t."
            )
        elif ov_t + 0.01 < t_defl_min_m:
            t_req_round5 = math.ceil(t_defl_min_m / 5.0) * 5.0
            model_errors.append(
                f"عمق الكمرة ({ov_t:.0f} سم) غير آمن ضد الترخيم (Deflection) طبقاً لجدول (4-10) بالكود المصري ECP 203 — الحد الأدنى المطلوب للعمق هو {t_defl_min_m:.1f} سم (يُقرب إلى {t_req_round5:.0f} سم). يلزم زيادة عمق الكمرة t."
            )

        # 2. Flexural Capacity & Concrete Compression Block Limit (ECP 203 Clause 4-2-1-2)
        fy_mpa = max(100.0, float(Fy)) / 10.0
        c_max_d = (2.0 / 3.0) * (600.0 / (600.0 + (fy_mpa / 1.15)))
        R_max_ecp = (0.67 / 1.5) * (0.80 * c_max_d) * (1.0 - 0.40 * c_max_d)
        C1_min_ecp = 1.0 / math.sqrt(max(1e-6, R_max_ecp))
        Mu_max_ton_m = (R_max_ecp * max(1.0, float(Fcu)) * b_exec_m * (d_exec_m ** 2)) / 100000.0
        if Mu_gov_m > 0.0:
            denom_chk = math.sqrt((Mu_gov_m * 100000.0) / (max(1.0, float(Fcu)) * b_exec_m))
            C1_actual = d_exec_m / denom_chk if denom_chk > 0 else 99.0
            if Mu_gov_m > Mu_max_ton_m * 1.001 or C1_actual < C1_min_ecp:
                model_errors.append(
                    f"القطاع غير آمن لمقاومة عزم الانحناء (Flexural Failure — قطاع غير كافٍ خرسانياً): العزم التصميمي Mu = {Mu_gov_m:.2f} t.m يتجاوز أقصى عزم يتحمله القطاع الخرساني Mu,max = {Mu_max_ton_m:.2f} t.m (معامل C1 = {C1_actual:.2f} < الحد الأدنى الكودي C1,min = {C1_min_ecp:.2f} طبقاً لـ ECP 203). يلزم زيادة عمق الكمرة t أو عرضها b."
                )

        # 3. Shear Stress & Stirrup Density Safety (ECP 203 Clause 4-2-2)
        qu_gov_m = (Qu_gov_m * 1000.0) / (b_exec_m * d_exec_m) if (b_exec_m * d_exec_m) > 0 else 0.0
        if qu_gov_m > qu_max:
            model_errors.append(
                f"القطاع غير آمن ضد القص (Shear Crushing Failure): إجهاد القص الفعلي qu = {qu_gov_m:.2f} kg/cm² يتجاوز الحد الأقصى المسموح به للخرسانة qu,max = {qu_max:.2f} kg/cm² طبقاً لـ ECP 203 بند 4-2-2. يلزم زيادة أبعاد القطاع (b أو t)."
            )
        if ov_st > 10:
            model_errors.append(
                f"عدد الكانات المطلوب ({ov_st}Ø{phi_st}/m') يتجاوز الحد الأقصى التطبيقي بالكود المصري (10 كانات/م' بمسافة صافية ≥ 10 سم) لمنع التعشيش. يلزم زيادة قطر الكانات أو زيادة قطاع الكمرة."
            )

        # 4. ECP 203 Steel Ratio Limits (As,min & As,max / μ_max) for Bottom & Top Reinforcement
        mu_max_ecp = ((0.67 / 1.5) / (1.0 / 1.15)) * (max(1.0, float(Fcu)) / max(1.0, float(Fy))) * (0.80 * c_max_d)
        As_max_ecp = mu_max_ecp * b_exec_m * d_exec_m
        As_min_ecp = max(
            (0.225 * math.sqrt(max(100.0, float(Fcu))) / max(1.0, float(Fy))) * b_exec_m * d_exec_m,
            (1.1 / max(1.0, float(Fy))) * b_exec_m * d_exec_m,
            0.0015 * b_exec_m * d_exec_m,
        )
        As_bot_prov = ov_nbot * area_1bot_m
        As_top_prov = ov_ntop * area_1top_m
        mu_bot_pct = (As_bot_prov / (b_exec_m * d_exec_m)) * 100.0 if (b_exec_m * d_exec_m) > 0 else 0.0
        mu_top_pct = (As_top_prov / (b_exec_m * d_exec_m)) * 100.0 if (b_exec_m * d_exec_m) > 0 else 0.0

        if As_bot_prov > As_max_ecp * 1.001:
            model_errors.append(
                f"التسليح السفلي ({ov_nbot}Ø{m_phi_bot} = {As_bot_prov:.2f} cm²، نسبة μ = {mu_bot_pct:.2f}%) يتجاوز الحد الأقصى لنسبة التسليح بالكود المصري μ_max = {mu_max_ecp*100.0:.2f}% (As,max = {As_max_ecp:.2f} cm²) — قطاع زائد التسليح ومعرض للانهيار القصف (ECP 203 بند 4-2-1-2). يلزم زيادة قطاع الكمرة (b أو t) أو تعديل قطر السيخ."
            )
        if As_top_prov > As_max_ecp * 1.001:
            model_errors.append(
                f"التسليح العلوي ({ov_ntop}Ø{m_phi_top} = {As_top_prov:.2f} cm²، نسبة μ = {mu_top_pct:.2f}%) يتجاوز الحد الأقصى لنسبة التسليح بالكود المصري μ_max = {mu_max_ecp*100.0:.2f}% (As,max = {As_max_ecp:.2f} cm²) — قطاع زائد التسليح (ECP 203 بند 4-2-1-2). يلزم زيادة قطاع الكمرة (b أو t) أو تعديل قطر السيخ."
            )
        if not is_cant_m and As_bot_prov < As_min_ecp * 0.99:
            model_errors.append(
                f"التسليح السفلي ({ov_nbot}Ø{m_phi_bot} = {As_bot_prov:.2f} cm²) أقل من الحد الأدنى للتسليح بالكود المصري As,min = {As_min_ecp:.2f} cm²."
            )
        if is_cant_m and As_top_prov < As_min_ecp * 0.99:
            model_errors.append(
                f"التسليح العلوي للكابولي ({ov_ntop}Ø{m_phi_top} = {As_top_prov:.2f} cm²) أقل من الحد الأدنى للتسليح بالكود المصري As,min = {As_min_ecp:.2f} cm²."
            )

        # 5. ECP 203 Bar Spacing, Row Capacity, Min Main Diameter & Congestion Check (Bottom & Top)
        cov_side_cm = 2.5
        phi_st_cm = float(phi_st) / 10.0
        b_inner_cm = b_exec_m - 2.0 * (cov_side_cm + phi_st_cm)
        max_rows_allowed = 2 if ov_t >= 35.0 else 1

        # Minimum main flexural bar diameter in beams per ECP 203 (Φ >= 12 mm)
        if not is_cant_m and m_phi_bot < 12:
            model_errors.append(
                f"قطر التسليح السفلي الرئيسي (Ø{m_phi_bot} مم) أقل من الحد الأدنى المسموح به لتسليح الكمرات الرئيسي في الكود المصري ECP 203 (الحد الأدنى Ø12 مم). يلزم زيادة قطر السيخ السفلي إلى Ø12 مم على الأقل."
            )
        if is_cant_m and m_phi_top < 12:
            model_errors.append(
                f"قطر التسليح العلوي الرئيسي للكابولي (Ø{m_phi_top} مم) أقل من الحد الأدنى المسموح به في الكود المصري ECP 203 (الحد الأدنى Ø12 مم). يلزم زيادة قطر السيخ العلوي إلى Ø12 مم على الأقل."
            )

        def _check_layer_bar_spacing(n_bars_layer: int, phi_mm_layer: int, layer_ar: str, is_main_tension: bool):
            phi_cm_l = float(phi_mm_layer) / 10.0
            s_min_clear = max(2.5, phi_cm_l)  # ECP 203 Clause 4-2-1-2 & 6-2-1: max(25 mm, Φ)
            if b_inner_cm < (2.0 * phi_cm_l + s_min_clear):
                model_errors.append(
                    f"عرض الكمرة b = {b_exec_m:.0f} سم لا يكفي لرص حتى سيخين من التسليح {layer_ar} بقطر Ø{phi_mm_layer} مم بالمسافة الخالصة الكودية ({s_min_clear:.1f} سم طبقاً لـ ECP 203). يلزم زيادة عرض الكمرة b أو تغيير القطر."
                )
                return 0, 0
            n_max_row = int(math.floor((b_inner_cm + s_min_clear) / (phi_cm_l + s_min_clear)))
            n_max_total = n_max_row * max_rows_allowed
            if n_bars_layer > n_max_total:
                model_errors.append(
                    f"عدد أسياخ التسليح {layer_ar} ({n_bars_layer}Ø{phi_mm_layer}) غير مطابق لاشتراطات التباعد في الكود المصري (ECP 203 بند 4-2-1-2 و 6-2-1): أقصى عدد أسياخ يسمح به عرض الكمرة b = {b_exec_m:.0f} سم بالمسافة الخالصة الكودية ({s_min_clear:.1f} سم) هو {n_max_row} أسياخ/صف وبحد أقصى {n_max_total} أسياخ (على {max_rows_allowed} {'صفين' if max_rows_allowed == 2 else 'صف واحد'}) لمنع تعشيش الخرسانة. يلزم زيادة قطر السيخ (Φ) أو زيادة قطاع الكمرة (b أو t)."
                )
            elif is_main_tension and n_bars_layer > n_max_row and Mu_gov_m > 0.0:
                # 2 rows required: verify reduced effective depth d_2rows still satisfies flexural capacity
                d_2rows = max(8.0, ov_t - cover_cm - (2.5 + phi_cm_l) * 0.5)
                Mu_max_2rows = (R_max_ecp * max(1.0, float(Fcu)) * b_exec_m * (d_2rows ** 2)) / 100000.0
                if Mu_gov_m > Mu_max_2rows * 1.001:
                    model_errors.append(
                        f"رص التسليح {layer_ar} ({n_bars_layer}Ø{phi_mm_layer}) على صفّين يقلل العمق الفعال d إلى {d_2rows:.1f} سم مما يجعل القطاع غير آمن لمقاومة العزم (Mu = {Mu_gov_m:.2f} > Mu,max = {Mu_max_2rows:.2f} t.m). يلزم زيادة قطر السيخ لرصه في صف واحد أو زيادة عمق/عرض الكمرة."
                    )
            return n_max_row, n_max_total

        n_bot_max_row, n_bot_max_tot = _check_layer_bar_spacing(ov_nbot, m_phi_bot, "السفلي", is_main_tension=(not is_cant_m))
        n_top_max_row, n_top_max_tot = _check_layer_bar_spacing(ov_ntop, m_phi_top, "العلوي", is_main_tension=is_cant_m)

        is_model_safe = (len(model_errors) == 0)

        models_dict[mark] = {
            "mark": mark,
            "label": label,
            "count": len(grp),
            "total_len_m": tot_len_m,
            "b_cm": env_b,
            "t_cm": ov_t,
            "t_env_calc": env_t,
            "t_defl_min": round(t_defl_min_m, 1),
            "n_bot": ov_nbot,
            "phi_bot": m_phi_bot,
            "n_top": ov_ntop,
            "phi_top": m_phi_top,
            "n_bot_max_row": n_bot_max_row,
            "n_bot_max_tot": n_bot_max_tot,
            "n_top_max_row": n_top_max_row,
            "n_top_max_tot": n_top_max_tot,
            "mu_bot_pct": round(mu_bot_pct, 2),
            "mu_top_pct": round(mu_top_pct, 2),
            "mu_max_pct": round(mu_max_ecp * 100.0, 2),
            "Mu_gov": round(Mu_gov_m, 2),
            "Mu_max": round(Mu_max_ton_m, 2),
            "qu_gov": round(qu_gov_m, 2),
            "qu_max": round(qu_max, 2),
            "is_safe": is_model_safe,
            "safety_errors": model_errors,
            "safety_status_str": "✅ آمن ومطابق لـ ECP 203" if is_model_safe else "❌ غير آمن — راجع التحذيرات",
            "total_side_bars": env_side_bars,
            "phi_side": phi_side,
            "stirrups_per_m": ov_st,
            "phi_st": phi_st,
            "n_branches": n_br,
            "rft_bot_str": f"{ov_nbot}Ø{m_phi_bot}",
            "rft_top_str": f"{ov_ntop}Ø{m_phi_top}",
            "rft_side_str": f"{env_side_bars}Ø{phi_side} (براندات)" if env_side_bars > 0 else "—",
            "stirrups_str": f"{ov_st}Ø{phi_st}/m ({n_br} فروع)",
            "dimensions_str": f"{int(env_b)} × {int(ov_t)}",
            "is_cantilever": is_cant_m,
        }

    # Assign Model Tag to each beam
    for b in analyzed_roof_beams:
        b["model_mark"] = group_assignments.get(b["beam_id"], "B1")
        b["tag"] = b["model_mark"]
        m_info = models_dict.get(b["model_mark"], {})
        b["exec_t_cm"] = m_info.get("t_cm", b["t_calc"])
        b["exec_n_bot"] = m_info.get("n_bot", b["n_bot"])
        b["exec_n_top"] = m_info.get("n_top", b["n_top"])
        b["phi_bot"] = m_info.get("phi_bot", b.get("phi_bot", phi_bot))
        b["phi_top"] = m_info.get("phi_top", b.get("phi_top", phi_top))
        b["exec_stirrups_per_m"] = m_info.get("stirrups_per_m", b["stirrups_per_m"])
        b["exec_side_bars"] = m_info.get("total_side_bars", 0)

    # ── Step C: Master Roof Beams Schedule ────────────────────────────────────
    models_schedule = []
    for mark in ["B1", "B2", "B3", "CB1"]:
        if mark in models_dict:
            m = models_dict[mark]
            models_schedule.append({
                "النموذج (Mark)": m["mark"],
                "التصنيف والأهمية الإنشائية": m["label"].split("—")[1].strip(" )") if "—" in m["label"] else m["label"],
                "الأبعاد b × t (cm)": m["dimensions_str"],
                "التسليح السفلي (Bottom Rft)": m["rft_bot_str"],
                "التسليح العلوي / الشوك (Top Rft)": m["rft_top_str"],
                "براندات الانكماش (Side Bars)": m["rft_side_str"],
                "الكانات (Stirrups)": m["stirrups_str"],
                "العدد بالمشروع (Count)": f"{m['count']} كمرة",
                "إجمالي الأطوال (Total Length)": f"{m['total_len_m']:.2f} m",
            })

    # ── Step D: Classification Rows ──────────────────────────────────────────
    classification_rows = []
    for rb in analyzed_roof_beams:
        rft_str = f"سفلي: {rb['exec_n_bot']}Ø{rb['phi_bot']} | علوي: {rb['exec_n_top']}Ø{rb['phi_top']} | كانات: {rb['exec_stirrups_per_m']}Ø{rb['phi_st']}/m"
        if rb.get("exec_side_bars", 0) > 0:
            rft_str += f" | براندات: {rb['exec_side_bars']}Ø{rb['phi_side']}"

        forces_str = f"Mu- = {rb['Mu_neg']:.2f} t.m | Qu = {rb['Qu']:.2f} t" if rb["is_cantilever"] else f"Mu+ = {rb['Mu_pos']:.2f} t.m | Qu = {rb['Qu']:.2f} t"
        type_str = "Cantilever Beam (كمرة كابولية — نموذج CB1)" if rb["is_cantilever"] else f"Roof Drop Beam (كمرة سقف ساقطة — نموذج {rb['tag']})"

        classification_rows.append({
            "Element ID": rb["elem_id"],
            "Tag / Mark": rb["tag"],
            "Type (التصنيف الإنشائي)": type_str,
            "From Column — To Column": rb["col_str"],
            "Axis / Location": rb["axis_name"],
            "Span L (m)": f"{rb['span_m']:.2f} m (صافي {rb['clear_span_m']:.2f}m)",
            "Cross-Section (b × t)": f"{int(rb['b_cm'])} × {int(rb['exec_t_cm'])}",
            "Structural Behavior / Notes": rb["supp_cond"],
            "Design Capacity / Forces": forces_str,
            "Reinforcement Summary": rft_str,
        })

    # ── Step E: Detailed Schedule Rows ───────────────────────────────────────
    detailed_schedule_rows = []
    for rb in analyzed_roof_beams:
        forces_str = f"Mu- = {rb['Mu_neg']:.2f}" if rb["is_cantilever"] else f"Mu+ = {rb['Mu_pos']:.2f}"
        detailed_schedule_rows.append({
            "الكمرة (ID)": rb["elem_id"],
            "النموذج (Mark)": rb["tag"],
            "المحور / الموقع": rb["axis_name"],
            "الأعمدة / الركائز": rb["col_str"],
            "البحر S (m)": f"{rb['span_m']:.2f}",
            "البحر الصافي Ln (m)": f"{rb['clear_span_m']:.2f}",
            "القطاع b × t (cm)": f"{int(rb['b_cm'])} × {int(rb['exec_t_cm'])}",
            "حالة الاستمرارية": rb["supp_cond"].split("(")[0].strip(),
            "عزم التصميم Mu (t.m)": forces_str,
            "قوة القص Qu (ton)": f"{rb['Qu']:.2f}",
            "التسليح السفلي (Bottom Steel)": f"{rb['exec_n_bot']}Ø{rb['phi_bot']}",
            "التسليح العلوي (Top Steel)": f"{rb['exec_n_top']}Ø{rb['phi_top']}",
            "براندات الجوانب (Side Bars)": f"{rb['exec_side_bars']}Ø{rb['phi_side']}" if rb.get('exec_side_bars', 0) > 0 else "—",
            "الكانات (Stirrups)": f"{rb['exec_stirrups_per_m']}Ø{rb['phi_st']}/m",
            "حالة التحقق (Status)": rb["shear_status"],
        })

    # ── Step F: BOQ (حصر الكميات الحقيقي) ───────────────────────────────────
    conc_vol_rc = sum((b["b_cm"] / 100.0) * (b["exec_t_cm"] / 100.0) * b["span_m"] for b in analyzed_roof_beams)
    steel_kg_tot = 0.0
    dia_map = {}

    def _add_dia_wt(d_mm, wt_kg, app_desc):
        if wt_kg <= 0:
            return
        if d_mm not in dia_map:
            dia_map[d_mm] = {"weight_kg": 0.0, "apps": app_desc}
        dia_map[d_mm]["weight_kg"] += wt_kg

    for rb in analyzed_roof_beams:
        L_m = rb["span_m"]
        L_bar_bot = L_m + 2.0 * max(0.40, (50.0 * rb["phi_bot"]) / 1000.0)
        wt_bot = rb["exec_n_bot"] * L_bar_bot * ((rb["phi_bot"] ** 2) / 162.0)

        L_bar_top = (2.5 * L_m + 0.50) if rb["is_cantilever"] else (L_m + 2.0 * max(0.40, (50.0 * rb["phi_top"]) / 1000.0))
        wt_top = rb["exec_n_top"] * L_bar_top * ((rb["phi_top"] ** 2) / 162.0)

        wt_side = 0.0
        if rb["exec_side_bars"] > 0:
            L_bar_side = L_m + 0.30
            wt_side = rb["exec_side_bars"] * L_bar_side * ((rb["phi_side"] ** 2) / 162.0)

        st_w_m = (rb["b_cm"] - 2.0 * cover_cm) / 100.0
        st_h_m = (rb["exec_t_cm"] - 2.0 * cover_cm) / 100.0
        st_perim = 2.0 * (st_w_m + st_h_m) + 0.15
        if rb["n_branches"] == 4:
            st_perim *= 2.0
        n_st = max(5, int(math.ceil(rb["exec_stirrups_per_m"] * L_m)))
        wt_st = n_st * st_perim * ((rb["phi_st"] ** 2) / 162.0)

        wt_b_tot = wt_bot + wt_top + wt_side + wt_st
        steel_kg_tot += wt_b_tot

        _add_dia_wt(rb["phi_bot"], wt_bot, "تسليح سفلي رئيسي لكمرات السقف (Roof Beams Bottom Rebar)")
        _add_dia_wt(rb["phi_top"], wt_top, "تسليح علوي وشوك كمرات السقف (Roof Beams Top Rebar / Cantilever Shok)")
        if wt_side > 0:
            _add_dia_wt(rb["phi_side"], wt_side, "براندات انكماش جانبية لكمرات السقف (Roof Beams Side Shrinkage)")
        _add_dia_wt(rb["phi_st"], wt_st, "كانات كمرات السقف (Roof Beams Stirrups)")

    steel_ton_tot = steel_kg_tot / 1000.0
    cement_ton = (conc_vol_rc * 350.0) / 1000.0
    cement_bags = int(round(cement_ton * 1000.0 / 50.0))
    sand_m3 = conc_vol_rc * 0.40
    gravel_m3 = conc_vol_rc * 0.80

    boq = {
        "conc_vol_rc": conc_vol_rc,
        "steel_kg_tot": steel_kg_tot,
        "steel_ton_tot": steel_ton_tot,
        "cement_ton": cement_ton,
        "cement_bags": cement_bags,
        "sand_m3": sand_m3,
        "gravel_m3": gravel_m3,
        "dia_map": dia_map,
        "steel_ratio_kg_m3": (steel_kg_tot / conc_vol_rc) if conc_vol_rc > 0 else 0.0,
    }

    unsafe_models = [mk for mk in ["B1", "B2", "B3", "CB1"] if mk in models_dict and not models_dict[mk].get("is_safe", True)]
    all_safety_errors = []
    for mk in unsafe_models:
        for err_msg in models_dict[mk].get("safety_errors", []):
            all_safety_errors.append(f"نموذج {mk}: {err_msg}")

    return {
        "all_links": classification_rows,
        "roof_beams": [b for b in analyzed_roof_beams if not b["is_cantilever"]],
        "cantilever_beams": [b for b in analyzed_roof_beams if b["is_cantilever"]],
        "all_roof_beams": analyzed_roof_beams,
        "models_schedule": models_schedule,
        "models_dict": models_dict,
        "boq": boq,
        "classification_rows": classification_rows,
        "detailed_schedule_rows": detailed_schedule_rows,
        "slab_bounds": slab_bounds or {},
        "cantilevers": cant_dict,
        "all_safe": (len(unsafe_models) == 0),
        "unsafe_models": unsafe_models,
        "safety_errors": all_safety_errors,
    }

def _ar(text):
    if not text:
        return ""
    try:
        import arabic_reshaper
        from bidi.algorithm import get_display
        if any('\u0600' <= char <= '\u06FF' for char in str(text)):
            reshaped_text = arabic_reshaper.reshape(str(text))
            return get_display(reshaped_text)
        return str(text)
    except Exception:
        return str(text)


def _hdim(ax, y, x1, x2, label, side="top", fs=9.0, offset=0.18, draw_ext=True):
    ym = y + offset if side == "top" else y - offset
    ax.annotate("", xy=(x1, ym), xytext=(x2, ym), arrowprops=dict(arrowstyle="<->", color="#334155", lw=1.2))
    if draw_ext:
        ax.plot([x1, x1], [y, ym], color="#94a3b8", lw=0.8, ls="--", alpha=0.7)
        ax.plot([x2, x2], [y, ym], color="#94a3b8", lw=0.8, ls="--", alpha=0.7)
    ax.text((x1 + x2) / 2.0, ym + (0.08 if side == "top" else -0.08),
            label, ha="center", va="bottom" if side == "top" else "top",
            fontsize=fs, fontweight="bold", color="#1e293b")


def _vdim(ax, x, y1, y2, label, side="left", fs=9.0, offset=0.18, draw_ext=True):
    xm = x + offset if side == "right" else x - offset
    ax.annotate("", xy=(xm, y1), xytext=(xm, y2), arrowprops=dict(arrowstyle="<->", color="#334155", lw=1.2))
    if draw_ext:
        ax.plot([x, xm], [y1, y1], color="#94a3b8", lw=0.8, ls="--", alpha=0.7)
        ax.plot([x, xm], [y2, y2], color="#94a3b8", lw=0.8, ls="--", alpha=0.7)
    ax.text(xm + (0.08 if side == "right" else -0.08), (y1 + y2) / 2.0,
            label, ha="right" if side == "left" else "left", va="center",
            rotation=90, fontsize=fs, fontweight="bold", color="#1e293b")


def _get_grid_axes_rb(columns_list):
    if not columns_list:
        return [], [], {}, {}
    has_grid_m = any("grid_x_m" in c for c in columns_list)
    if has_grid_m:
        unique_xs = sorted(list(set(round(float(c["grid_x_m"]), 3) for c in columns_list if "grid_x_m" in c)))
        unique_ys = sorted(list(set(round(float(c["grid_y_m"]), 3) for c in columns_list if "grid_y_m" in c)))
    else:
        def _cluster(coords, tol=0.35):
            if not coords:
                return []
            sc = sorted(coords)
            clusters = [[sc[0]]]
            for val in sc[1:]:
                if val - clusters[-1][-1] <= tol:
                    clusters[-1].append(val)
                else:
                    clusters.append([val])
            return sorted([round(sum(cl) / len(cl), 2) for cl in clusters])

        unique_xs = _cluster([c["x"] for c in columns_list])
        unique_ys = _cluster([c["y"] for c in columns_list])

    label_map_x = {}
    label_map_y = {}
    for c in columns_list:
        gx = c.get("grid_x_m", c.get("x"))
        gy = c.get("grid_y_m", c.get("y"))
        if "grid_x" in c and c["grid_x"] and unique_xs:
            best_x = min(unique_xs, key=lambda u: abs(u - gx))
            label_map_x[best_x] = str(c["grid_x"])
        if "grid_y" in c and c["grid_y"] and unique_ys:
            best_y = min(unique_ys, key=lambda u: abs(u - gy))
            label_map_y[best_y] = str(c["grid_y"])

    return unique_xs, unique_ys, label_map_x, label_map_y


def draw_roof_beams_layout_sketch(
    active_columns: list,
    roof_beams_analysis: dict,
    slab_bounds: dict = None,
    title: str = "ECP 203 — Roof Drop Beams & Cantilevers 2D Framing Plan",
):
    """
    Renders comprehensive 2D roof beams and cantilevers framing plan sketch:
    - B1 Heavy Roof Beams: Royal Blue (#1d4ed8)
    - B2 Medium Roof Beams: Emerald Green (#15803d)
    - B3 Light Roof Beams: Soft Purple/Violet (#7e22ce)
    - CB1 Cantilever Beams: Warm Coral/Orange (#ea580c) with top shok rebar
    - Slab footprint with outer and core boundaries & shaded cantilever zones
    - Structural grid lines with circular bubbles, bay spans, and total dimensions
    - Shaded column rectangles with column IDs
    - Full Legend matching Master Roof Beams Schedule (100% data consistency)
    """
    if not active_columns:
        fig, ax = plt.subplots(figsize=(10, 8), dpi=160, facecolor="#ffffff")
        ax.text(0.5, 0.5, "No Active Columns Found / لا توجد أعمدة مفعلة", ha="center", va="center", fontsize=14, color="#64748b")
        ax.axis("off")
        return fig

    # ── 1. Prepare Legend Rows & Data Model Ahead of Canvas Construction ──
    models_dict = roof_beams_analysis.get("models_dict", {})
    color_meta_rb = {
        "B1": {"color": "#1d4ed8", "name": "Heavy Section"},
        "B2": {"color": "#15803d", "name": "Medium Section"},
        "B3": {"color": "#7e22ce", "name": "Light Section"},
        "CB1": {"color": "#ea580c", "name": "Cantilevers"},
    }

    leg_rows = []
    for mk in ["B1", "B2", "B3", "CB1"]:
        if mk in models_dict:
            m = models_dict[mk]
            meta = color_meta_rb.get(mk, {"color": "#1e293b", "name": "Roof Beam"})
            sec_s = f"{int(m.get('b_cm', 25))} × {int(m.get('t_cm', 60))} cm"
            if mk == "CB1":
                rft_parts = [
                    f"Top (Shok): {m.get('n_top', 2)}Ø{m.get('phi_top', 12)}",
                    f"Bottom: {m.get('n_bot', 2)}Ø{m.get('phi_bot', 16)}",
                    f"Stirrups: {m.get('stirrups_per_m', 6)}Ø{m.get('phi_st', 8)}/m ({m.get('n_branches', 2)}-legs)",
                ]
            else:
                rft_parts = [
                    f"Bottom: {m.get('n_bot', 2)}Ø{m.get('phi_bot', 16)}",
                    f"Top: {m.get('n_top', 2)}Ø{m.get('phi_top', 12)}",
                    f"Stirrups: {m.get('stirrups_per_m', 6)}Ø{m.get('phi_st', 8)}/m ({m.get('n_branches', 2)}-legs)",
                ]
            if m.get("total_side_bars", 0) > 0:
                rft_parts.append(f"Side: {m['total_side_bars']}Ø{m.get('phi_side', 10)}")

            rft_s = "   |   ".join(rft_parts)
            cnt_s = f"{m.get('count', 0)} Beams ({m.get('total_len_m', 0.0):.1f} m)"
            leg_rows.append({
                "mark": mk,
                "label": meta["name"],
                "color": meta["color"],
                "sec": sec_s,
                "rft": rft_s,
                "cnt": cnt_s,
            })

    unique_xs, unique_ys, label_map_x, label_map_y = _get_grid_axes_rb(active_columns)

    eff_sb = slab_bounds or roof_beams_analysis.get("slab_bounds") or {}
    c_dict = roof_beams_analysis.get("cantilevers") or {}
    cant_left = float(eff_sb.get("cant_left", c_dict.get("left", 0.0) or 0.0) or 0.0)
    cant_right = float(eff_sb.get("cant_right", c_dict.get("right", 0.0) or 0.0) or 0.0)
    cant_bottom = float(eff_sb.get("cant_bottom", c_dict.get("bottom", 0.0) or 0.0) or 0.0)
    cant_top = float(eff_sb.get("cant_top", c_dict.get("top", 0.0) or 0.0) or 0.0)

    col_xs = [float(c["x"]) for c in active_columns]
    col_ys = [float(c["y"]) for c in active_columns]

    x_core_min = float(eff_sb.get("min_x", unique_xs[0] if unique_xs else min(col_xs)))
    x_core_max = float(eff_sb.get("max_x", unique_xs[-1] if unique_xs else max(col_xs)))
    y_core_min = float(eff_sb.get("min_y", unique_ys[0] if unique_ys else min(col_ys)))
    y_core_max = float(eff_sb.get("max_y", unique_ys[-1] if unique_ys else max(col_ys)))

    # Outer slab boundary including cantilevers
    x_slab_min = x_core_min - cant_left
    x_slab_max = x_core_max + cant_right
    y_slab_min = y_core_min - cant_bottom
    y_slab_max = y_core_max + cant_top

    min_gx = unique_xs[0] if unique_xs else x_core_min
    max_gx = unique_xs[-1] if unique_xs else x_core_max
    min_gy = unique_ys[0] if unique_ys else y_core_min
    max_gy = unique_ys[-1] if unique_ys else y_core_max

    y_top_ref = max(y_slab_max, max_gy) + 0.6
    x_left_ref = min(x_slab_min, min_gx) - 0.6
    y_bottom_ref = min(y_slab_min, min_gy) - 0.6
    x_right_ref = max(x_slab_max, max_gx) + 0.6

    y_dim1 = y_top_ref + 0.5
    y_dim2 = y_top_ref + 1.2
    y_bubble = y_top_ref + 2.1

    x_dim1 = x_left_ref - 0.5
    x_dim2 = x_left_ref - 1.2
    x_bubble = x_left_ref - 2.1

    # ── 2. Algorithmic Plan Area & Aspect Ratio Optimization ──
    x_min_bound = x_bubble - 0.9
    x_max_bound = x_right_ref + 0.9
    y_min_bound = y_bottom_ref - 0.9
    y_max_bound = y_bubble + 0.9

    W_span = x_max_bound - x_min_bound
    H_span = y_max_bound - y_min_bound
    R_data = W_span / max(0.5, H_span)

    W_fig = 16.0
    W_box_in = 0.93 * W_fig  # ~14.88 in
    H_plan_target = W_box_in / R_data
    H_plan_in = max(7.5, min(15.5, H_plan_target))
    R_box = W_box_in / H_plan_in

    # Symmetrically pad limits so data aspect perfectly fills the subplot viewport (Zero letterbox waste)
    if R_data > R_box:
        delta_H = (W_span / R_box) - H_span
        y_min_eff = y_min_bound - delta_H / 2.0
        y_max_eff = y_max_bound + delta_H / 2.0
        x_min_eff = x_min_bound
        x_max_eff = x_max_bound
    else:
        delta_W = (H_span * R_box) - W_span
        x_min_eff = x_min_bound - delta_W / 2.0
        x_max_eff = x_max_bound + delta_W / 2.0
        y_min_eff = y_min_bound
        y_max_eff = y_max_bound

    n_leg = max(1, len(leg_rows))
    H_leg_in = max(1.8, 0.85 + n_leg * 0.44)
    H_fig = H_plan_in + H_leg_in + 0.35

    plt.rcParams["font.sans-serif"] = ["DejaVu Sans", "Arial", "Calibri", "sans-serif"]
    fig, (ax, ax_leg) = plt.subplots(
        2, 1, figsize=(W_fig, H_fig), dpi=160, facecolor="#ffffff",
        gridspec_kw={"height_ratios": [H_plan_in, H_leg_in], "hspace": 0.04}
    )
    ax.set_facecolor("#f8fafc")
    ax_leg.set_facecolor("#ffffff")
    ax_leg.axis("off")

    # 1. Draw Slab Footprint Outline & Cantilevers
    slab_w = x_slab_max - x_slab_min
    slab_h = y_slab_max - y_slab_min
    if slab_w > 0 and slab_h > 0:
        slab_rect = patches.Rectangle(
            (x_slab_min, y_slab_min), slab_w, slab_h,
            facecolor="#f8fafc", edgecolor="#334155", lw=2.2, zorder=1
        )
        ax.add_patch(slab_rect)

    has_cant = (cant_left > 0.05 or cant_right > 0.05 or cant_top > 0.05 or cant_bottom > 0.05)
    if has_cant:
        core_w = x_core_max - x_core_min
        core_h = y_core_max - y_core_min
        if core_w > 0 and core_h > 0:
            core_rect = patches.Rectangle(
                (x_core_min, y_core_min), core_w, core_h,
                facecolor="none", edgecolor="#94a3b8", lw=1.3, ls="--", zorder=1.4
            )
            ax.add_patch(core_rect)

        # Cantilever shaded zones with labels
        if cant_left > 0.05:
            ax.add_patch(patches.Rectangle(
                (x_slab_min, y_slab_min), cant_left, slab_h,
                facecolor="#fffbeb", edgecolor="#f59e0b", lw=1.0, ls=":", alpha=0.5, zorder=1.2
            ))
            ax.text(x_slab_min + cant_left / 2.0, (y_slab_min + y_slab_max) / 2.0,
                    _ar(f"كابولي أيسر ({cant_left:.2f}m)"),
                    ha="center", va="center", fontsize=8.0, color="#b45309", fontweight="bold", rotation=90, zorder=2)

        if cant_right > 0.05:
            ax.add_patch(patches.Rectangle(
                (x_core_max, y_slab_min), cant_right, slab_h,
                facecolor="#fffbeb", edgecolor="#f59e0b", lw=1.0, ls=":", alpha=0.5, zorder=1.2
            ))
            ax.text(x_core_max + cant_right / 2.0, (y_slab_min + y_slab_max) / 2.0,
                    _ar(f"كابولي أيمن ({cant_right:.2f}m)"),
                    ha="center", va="center", fontsize=8.0, color="#b45309", fontweight="bold", rotation=90, zorder=2)

        if cant_top > 0.05:
            ax.add_patch(patches.Rectangle(
                (x_slab_min, y_core_max), slab_w, cant_top,
                facecolor="#fffbeb", edgecolor="#f59e0b", lw=1.0, ls=":", alpha=0.5, zorder=1.2
            ))
            ax.text((x_slab_min + x_slab_max) / 2.0, y_core_max + cant_top / 2.0,
                    _ar(f"كابولي علوي ({cant_top:.2f}m)"),
                    ha="center", va="center", fontsize=8.0, color="#b45309", fontweight="bold", zorder=2)

        if cant_bottom > 0.05:
            ax.add_patch(patches.Rectangle(
                (x_slab_min, y_slab_min), slab_w, cant_bottom,
                facecolor="#fffbeb", edgecolor="#f59e0b", lw=1.0, ls=":", alpha=0.5, zorder=1.2
            ))
            ax.text((x_slab_min + x_slab_max) / 2.0, y_slab_min + cant_bottom / 2.0,
                    _ar(f"كابولي سفلي ({cant_bottom:.2f}m)"),
                    ha="center", va="center", fontsize=8.0, color="#b45309", fontweight="bold", zorder=2)

        ax.text(
            x_slab_min + 0.15, y_slab_max - 0.25, _ar("حدود بلاطة السقف والكوابيل (Slab & Cantilevers Footprint)"),
            fontsize=8.5, color="#64748b", fontweight="bold", zorder=2
        )
    else:
        ax.text(
            x_slab_min + 0.15, y_slab_max - 0.25, _ar("حدود بلاطة السقف (Slab Footprint)"),
            fontsize=8.5, color="#64748b", fontweight="bold", zorder=2
        )

    # 2. Draw Grid Lines, Bubbles & Bay Dimensions
    for idx, gx in enumerate(unique_xs, start=1):
        lbl = label_map_x.get(gx, f"Y{idx}")
        ax.plot([gx, gx], [y_bottom_ref, y_bubble], color="#94a3b8", ls="--", lw=1.1, zorder=1.5)
        ax.text(gx, y_bubble, lbl, ha="center", va="center", color="#1e293b", fontweight="bold", fontsize=10.5,
                bbox=dict(boxstyle="circle,pad=0.30", fc="#f8fafc", ec="#334155", lw=1.5), zorder=8)

    for idx, gy in enumerate(unique_ys, start=1):
        lbl = label_map_y.get(gy, f"X{idx}")
        ax.plot([x_bubble, x_right_ref], [gy, gy], color="#94a3b8", ls="--", lw=1.1, zorder=1.5)
        ax.text(x_bubble, gy, lbl, ha="center", va="center", color="#1e293b", fontweight="bold", fontsize=10.5,
                bbox=dict(boxstyle="circle,pad=0.30", fc="#f8fafc", ec="#334155", lw=1.5), zorder=8)

    # Intermediate Bay Dimensions & Total Dimensions
    if len(unique_xs) > 1:
        for i in range(len(unique_xs) - 1):
            _hdim(ax, y_top_ref, unique_xs[i], unique_xs[i + 1], f"{unique_xs[i+1]-unique_xs[i]:.2f} m", side="top", fs=9.0, offset=0.5, draw_ext=False)
        _hdim(ax, y_top_ref, unique_xs[0], unique_xs[-1], f"Total L = {unique_xs[-1]-unique_xs[0]:.2f} m", side="top", fs=10.0, offset=1.2, draw_ext=False)

    if len(unique_ys) > 1:
        for j in range(len(unique_ys) - 1):
            _vdim(ax, x_left_ref, unique_ys[j], unique_ys[j + 1], f"{unique_ys[j+1]-unique_ys[j]:.2f} m", side="left", fs=9.0, offset=0.5, draw_ext=False)
        _vdim(ax, x_left_ref, unique_ys[0], unique_ys[-1], f"Total B = {unique_ys[-1]-unique_ys[0]:.2f} m", side="left", fs=10.0, offset=1.2, draw_ext=False)

    # 3. Draw Unified Roof Beams (Color-coded by Model)
    color_map = {
        "B1": {"fc": "#dbeafe", "ec": "#1d4ed8", "tc": "#1e40af", "badge_bg": "#eff6ff", "hatch": None},
        "B2": {"fc": "#dcfce7", "ec": "#15803d", "tc": "#166534", "badge_bg": "#f0fdf4", "hatch": None},
        "B3": {"fc": "#f3e8ff", "ec": "#7e22ce", "tc": "#6b21a8", "badge_bg": "#faf5ff", "hatch": None},
        "CB1": {"fc": "#ffedd5", "ec": "#ea580c", "tc": "#9a3412", "badge_bg": "#fff7ed", "hatch": "///"},
    }

    all_beams = roof_beams_analysis.get("all_roof_beams", [])
    if not all_beams:
        mid_x_c = (x_slab_min + x_slab_max) / 2.0
        mid_y_c = (y_slab_min + y_slab_max) / 2.0
        ax.text(
            mid_x_c, mid_y_c,
            _ar("لم يتم إضافة كمرات ساقطة أو كوابيل في إدارة عناصر المسقط (Plan Structural Management)\nقم بإضافة كمرات أو كوابيل من القسم لتظهر هنا وتُنمذج وتُحسب تلقائياً"),
            ha="center", va="center", fontsize=10.5, fontweight="bold", color="#92400e",
            bbox=dict(boxstyle="round,pad=0.7", fc="#fef3c7", ec="#f59e0b", lw=1.5, alpha=0.96),
            zorder=10
        )
    for b in all_beams:
        p1 = b["p1"]
        p2 = b["p2"]
        bw_m = float(b.get("b_cm", 25.0)) / 100.0
        t_cm = int(b.get("exec_t_cm", b.get("t_calc", 50.0)))
        b_cm = int(b.get("b_cm", 25.0))
        tag = b.get("tag", b.get("model_mark", "B1"))
        cfg = color_map.get(tag, {"fc": "#f1f5f9", "ec": "#475569", "tc": "#334155", "badge_bg": "#ffffff", "hatch": None})

        dx = p2[0] - p1[0]
        dy = p2[1] - p1[1]

        if abs(dx) >= abs(dy):
            bx0 = min(p1[0], p2[0])
            bw = abs(dx)
            by0 = p1[1] - bw_m / 2.0
            rect = patches.Rectangle(
                (bx0, by0), bw, bw_m,
                facecolor=cfg["fc"], edgecolor=cfg["ec"], hatch=cfg["hatch"], lw=1.8, alpha=0.92, zorder=3
            )
            ax.add_patch(rect)
            mid_x = bx0 + bw / 2.0
            mid_y = by0 + bw_m / 2.0
            rot = 0
        else:
            by0 = min(p1[1], p2[1])
            bh = abs(dy)
            bx0 = p1[0] - bw_m / 2.0
            rect = patches.Rectangle(
                (bx0, by0), bw_m, bh,
                facecolor=cfg["fc"], edgecolor=cfg["ec"], hatch=cfg["hatch"], lw=1.8, alpha=0.92, zorder=3
            )
            ax.add_patch(rect)
            mid_x = bx0 + bw_m / 2.0
            mid_y = by0 + bh / 2.0
            rot = 90

        lbl = str(tag)
        ax.text(
            mid_x, mid_y, lbl,
            ha="center", va="center", rotation=rot, fontsize=8.5, fontweight="bold", color=cfg["tc"],
            bbox=dict(boxstyle="round,pad=0.20", fc=cfg["badge_bg"], ec=cfg["ec"], lw=1.0, alpha=0.95),
            zorder=6
        )

    # 4. Draw Shaded Columns
    for c in active_columns:
        w_m = float(c.get("width_m", c.get("bc", 30.0) / 100.0))
        h_m = float(c.get("height_m", c.get("tc", 50.0) / 100.0))
        cx = float(c["x"])
        cy = float(c["y"])
        col_r = patches.Rectangle(
            (cx - w_m / 2.0, cy - h_m / 2.0), w_m, h_m,
            facecolor="#1e293b", edgecolor="#0f172a", lw=1.5, zorder=5
        )
        ax.add_patch(col_r)
        c_lbl = str(c.get("orig_id", c.get("id", "C")))
        ax.text(
            cx, cy, c_lbl,
            ha="center", va="center", color="#ffffff", fontweight="bold", fontsize=8.2, zorder=7
        )

    ax.set_xlim(x_min_eff, x_max_eff)
    ax.set_ylim(y_min_eff, y_max_eff)
    ax.set_aspect("equal", adjustable="box")
    ax.axis("off")
    ax.set_title(title, fontsize=13.5, fontweight="bold", color="#0f172a", pad=20)

    # ── 5. Dedicated Legend Subplot (Below Framing Plan — Algorithmic Font Sizing & Proportions) ──
    ax_leg.axis("off")
    ax_leg.set_facecolor("#ffffff")
    ax_leg.set_xlim(0, 1)
    ax_leg.set_ylim(0, 1)

    card_patch = patches.FancyBboxPatch(
        (0.01, 0.02), 0.98, 0.96,
        boxstyle="round,pad=0.012,rounding_size=0.015",
        facecolor="#ffffff", edgecolor="#cbd5e1", lw=1.5, zorder=1
    )
    ax_leg.add_patch(card_patch)

    # Algorithmic vertical slot & font size calculations based on row density and text length
    h_row = 0.70 / n_leg
    fs_base = max(7.8, min(10.8, 6.8 + 12.0 * h_row))
    max_len = max(len(r.get("rft", "") + r.get("sec", "")) for r in leg_rows) if leg_rows else 60
    scale_w = min(1.0, 80.0 / max(1, max_len))
    fs_rft = max(7.2, min(fs_base, fs_base * scale_w))
    fs_badge = fs_base
    fs_title = min(11.5, fs_base + 1.5)
    fs_cnt = max(7.4, fs_base - 0.4)

    ax_leg.text(
        0.025, 0.88, "ROOF BEAMS & CANTILEVERS SCHEDULE LEGEND (ECP 203)",
        fontsize=fs_title, fontweight="bold", color="#1e3a8a", va="center", ha="left", zorder=3
    )
    ax_leg.plot([0.025, 0.975], [0.77, 0.77], color="#e2e8f0", lw=1.2, zorder=2)

    if not leg_rows:
        ax_leg.text(
            0.5, 0.40, "No roof beams or cantilevers identified yet.",
            fontsize=fs_base, fontweight="bold", color="#64748b", ha="center", va="center"
        )
    else:
        y_slots = [0.75 - (i + 0.5) * h_row for i in range(n_leg)]
        for r_item, y_s in zip(leg_rows, y_slots):
            ax_leg.text(
                0.025, y_s, f"■ {r_item['mark']} ({r_item['label']}):",
                fontsize=fs_badge, fontweight="bold", color=r_item["color"], va="center", ha="left", zorder=3
            )
            ax_leg.text(
                0.23, y_s, f"{r_item['sec']}   |   {r_item['rft']}",
                fontsize=fs_rft, color="#1e293b", va="center", ha="left", zorder=3
            )
            ax_leg.text(
                0.975, y_s, r_item["cnt"],
                fontsize=fs_cnt, fontweight="bold", color="#475569", va="center", ha="right", zorder=3
            )

    try:
        fig.subplots_adjust(top=0.97, bottom=0.03, left=0.035, right=0.965)
    except Exception:
        pass
    return fig
