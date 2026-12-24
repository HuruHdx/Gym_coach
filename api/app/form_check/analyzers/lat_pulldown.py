"""Lat-pulldown plugin: torso swing, eccentric control, ROM fade, optional symmetry."""

from __future__ import annotations

from typing import Any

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
        return {"metrics": out, "skipped": ["torso_swing", "eccentric_control", "rom_fade"]}

    prefer_symmetry = camera_view in {"front", "back"}
    swings = []
    ecc = []
    roms = []
    symmetries = []
    for rep in reps:
        leans = []
        ys = []
        left_ys = []
        right_ys = []
        for fr in frames[int(rep["start_idx"]) : int(rep["end_idx"]) + 1]:
            sh = _mid_xy(fr, "left_shoulder", "right_shoulder")
            hip = _mid_xy(fr, "left_hip", "right_hip")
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
            # Lower is better: absolute mean height gap between wrists.
            symmetries.append(abs((sum(left_ys) / len(left_ys)) - (sum(right_ys) / len(right_ys))))

    if prefer_symmetry:
        skipped.append("torso_swing")
        if symmetries:
            out["left_right_symmetry"] = round(sum(symmetries) / len(symmetries), 4)
        else:
            skipped.append("left_right_symmetry")
    elif swings:
        out["torso_swing"] = round(sum(swings) / len(swings), 4)
    else:
        skipped.append("torso_swing")
    if ecc:
        out["mean_eccentric_sec"] = round(sum(ecc) / len(ecc), 3)
        out["yanked_back"] = out["mean_eccentric_sec"] < 0.6
    else:
        skipped.append("eccentric_control")
    if len(roms) >= 2 and roms[0] > 1e-6:
        out["rom_fade_pct"] = round((roms[0] - roms[-1]) / roms[0] * 100, 1)
    else:
        skipped.append("rom_fade")
    return {"metrics": out, "skipped": skipped}


def _mid_xy(frame: dict[str, Any], a: str, b: str) -> tuple[float, float] | None:
    pa, pb = frame.get(a), frame.get(b)
    if not pa or not pb:
        return None
    return ((float(pa["x"]) + float(pb["x"])) / 2, (float(pa["y"]) + float(pb["y"])) / 2)
