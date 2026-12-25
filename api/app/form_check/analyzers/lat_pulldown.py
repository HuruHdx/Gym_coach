"""Lat-pulldown plugin: torso swing / symmetry, elbow angles, ROM fade."""

from __future__ import annotations

from typing import Any

from app.form_check import joint_angles as ja

SPEC = {
    "mode": "lat_pulldown",
    "label": "高位下拉类",
    "track": "wrist",
    "concentric": "down",
    "rep_signal": "max_y",
}


def extra_metrics(
    frames: list[dict[str, Any]],
    reps: list[dict[str, Any]],
    *,
    camera_view: str | None = None,
) -> dict[str, Any]:
    skipped: list[str] = []
    out: dict[str, Any] = {}
    if not reps:
        return {
            "metrics": out,
            "skipped": ["torso_swing", "eccentric_control", "rom_fade", "elbow_angles"],
        }

    view = (camera_view or "side").strip()
    prefer_symmetry = view in {"front", "back"}
    swings: list[float] = []
    ecc: list[float] = []
    roms: list[float] = []
    symmetries: list[float] = []
    elbow_l: list[float] = []
    elbow_r: list[float] = []
    elbow_h_delta: list[float] = []
    shoulder_tilt: list[float] = []
    torso_leans: list[float] = []
    near_elbows: list[float] = []
    top_elbows: list[float] = []

    for rep in reps:
        leans = []
        ys = []
        left_ys = []
        right_ys = []
        for fr in frames[int(rep["start_idx"]) : int(rep["end_idx"]) + 1]:
            sh = ja.mid_point(fr, "left_shoulder", "right_shoulder")
            hip = ja.mid_point(fr, "left_hip", "right_hip")
            if sh and hip:
                leans.append(sh[0] - hip[0])
            if fr.get("y") is not None:
                ys.append(float(fr["y"]))
            lw, rw = fr.get("left_wrist"), fr.get("right_wrist")
            if lw and float(lw.get("c") or 0) >= 0.25:
                left_ys.append(float(lw["y"]))
            if rw and float(rw.get("c") or 0) >= 0.25:
                right_ys.append(float(rw["y"]))
        if leans and not prefer_symmetry:
            swings.append(max(leans) - min(leans))
        ecc.append(float(rep.get("eccentric_sec") or 0))
        if ys:
            roms.append(max(ys) - min(ys))
        if prefer_symmetry and left_ys and right_ys:
            symmetries.append(abs((sum(left_ys) / len(left_ys)) - (sum(right_ys) / len(right_ys))))

        top = ja.sample_rep_frames(frames, rep, at="start")
        if top is not None:
            for side in ("left", "right"):
                te = ja.elbow_angle_deg(top, side)
                if te is not None:
                    top_elbows.append(te)

        bottom = ja.sample_rep_frames(frames, rep, at="bottom")
        if bottom is not None:
            if prefer_symmetry:
                el = ja.elbow_angle_deg(bottom, "left")
                er = ja.elbow_angle_deg(bottom, "right")
                if el is not None:
                    elbow_l.append(el)
                if er is not None:
                    elbow_r.append(er)
                hd = ja.horizontal_delta_y(bottom, "left_elbow", "right_elbow")
                if hd is not None:
                    elbow_h_delta.append(hd)
                st = ja.horizontal_delta_y(bottom, "left_shoulder", "right_shoulder")
                if st is not None:
                    shoulder_tilt.append(st)
            else:
                lean = ja.torso_lean_deg(bottom)
                if lean is not None:
                    torso_leans.append(lean)
                side = ja.near_side(bottom)
                ne = ja.elbow_angle_deg(bottom, side)
                if ne is not None:
                    near_elbows.append(ne)

    if prefer_symmetry:
        skipped.append("torso_swing")
        if symmetries:
            out["left_right_symmetry"] = round(sum(symmetries) / len(symmetries), 4)
        else:
            skipped.append("left_right_symmetry")
        if elbow_l and elbow_r:
            ml = sum(elbow_l) / len(elbow_l)
            mr = sum(elbow_r) / len(elbow_r)
            out["elbow_angle_l_bottom"] = round(ml, 1)
            out["elbow_angle_r_bottom"] = round(mr, 1)
            out["elbow_angle_lr_delta"] = round(ml - mr, 1)
            # Bottom elbow >90° → pull amplitude shallow (objective grade for diagnosis facts).
            bottom_mean = (ml + mr) / 2.0
            out["elbow_bottom_mean"] = round(bottom_mean, 1)
            out["pull_depth_grade"] = "shallow" if bottom_mean > 90.0 else "ok"
            grade = ja.symmetry_grade(ml - mr)
            if grade:
                out["symmetry_grade"] = grade
        else:
            skipped.append("elbow_angles")
        if elbow_h_delta:
            out["elbow_height_delta"] = round(sum(elbow_h_delta) / len(elbow_h_delta), 4)
        else:
            skipped.append("elbow_height_delta")
        if shoulder_tilt:
            out["shoulder_level_tilt"] = round(sum(shoulder_tilt) / len(shoulder_tilt), 4)
        else:
            skipped.append("shoulder_level_tilt")
    else:
        if swings:
            out["torso_swing"] = round(sum(swings) / len(swings), 4)
        else:
            skipped.append("torso_swing")
        if len(torso_leans) >= 1:
            out["torso_lean_max"] = round(max(torso_leans), 1)
            out["torso_lean_first"] = round(torso_leans[0], 1)
            out["torso_lean_last"] = round(torso_leans[-1], 1)
            if len(torso_leans) >= 2:
                out["torso_lean_delta"] = round(torso_leans[-1] - torso_leans[0], 1)
            else:
                skipped.append("torso_lean_delta")
        else:
            skipped.extend(["torso_lean_delta", "torso_lean_max"])
        if near_elbows:
            mean_near = sum(near_elbows) / len(near_elbows)
            out["elbow_angle_near_bottom"] = round(mean_near, 1)
            out["pull_depth_grade"] = "shallow" if mean_near > 90.0 else "ok"
        else:
            skipped.append("elbow_angles")

    if top_elbows:
        out["elbow_angle_top_mean"] = round(sum(top_elbows) / len(top_elbows), 1)

    if ecc:
        out["mean_eccentric_sec"] = round(sum(ecc) / len(ecc), 3)
        out["yanked_back"] = out["mean_eccentric_sec"] < 0.6
    else:
        skipped.append("eccentric_control")
    # Positive = later reps shortened vs first (fade). Negative = deeper / no fade — not a defect.
    if len(roms) >= 2 and roms[0] > 1e-6:
        fade = (roms[0] - roms[-1]) / roms[0] * 100.0
        out["rom_fade_pct"] = round(fade, 1)
    else:
        skipped.append("rom_fade")
    return {"metrics": out, "skipped": sorted(set(skipped))}
