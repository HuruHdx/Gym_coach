"""回填精选核心动作缺失的 Free Exercise DB 起止图（可重入，校验文件后才写库）。

规则：
- 只处理 coach_core=True 且无 image_start/end、无 published exercise_media 的动作；
- 候选 FDB 目录名经本地文件校验（0.jpg/1.jpg 真实存在）后，才复制到
  api/static/exercises/{fdb_id}/ 并写入 exercise_media + exercises.image_*；
- 绝不写入未校验的 404 路径；无开源图的动作打印清晰名单。

Usage (from api/):
  python scripts/backfill_core_fdb_media.py --dry-run
  python scripts/backfill_core_fdb_media.py
  python scripts/backfill_core_fdb_media.py --fdb-root "E:/path/to/free-exercise-db/.../exercises"
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

from sqlmodel import Session, col, or_, select

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.db import engine, init_db  # noqa: E402
from app.models import Exercise, ExerciseMedia, utcnow  # noqa: E402

STATIC_EXERCISES = ROOT / "static" / "exercises"

# 仅作「候选 FDB 文件夹名」提示；写入前必须校验本地 0.jpg/1.jpg 存在且 >0 字节。
# 禁止写死 URL，禁止按英文名模糊放宽。无开源图的动作不要放进此表（如波比跳 / 鸟狗 / 开合跳）。
_CANDIDATE_FDB_BY_ID: dict[str, str] = {
    "0201": "Triceps_Pushdown",
    "2072": "Barbell_Hip_Thrust",
    "4580": "Cat_Stretch",
    "0027": "Bent_Over_Barbell_Row",
    "0314": "Incline_Dumbbell_Press",
    "0334": "Side_Lateral_Raise",
    "0405": "Seated_Dumbbell_Press",
    "0861": "Seated_Cable_Rows",
    "2133": "Farmers_Walk",
    "2137": "Arnold_Dumbbell_Press",
    "0033": "Decline_Barbell_Bench_Press",
    "0042": "Front_Barbell_Squat",
    "0060": "Lying_Triceps_Press",
    "0091": "Seated_Barbell_Military_Press",
    "0162": "Front_Cable_Raise",
    "0175": "Cable_Crunch",
    "0178": "Cable_Seated_Lateral_Raise",
    "0179": "Low_Cable_Crossover",
    "0188": "Cable_Crossover",
    "0239": "Seated_Cable_Rows",
    "0245": "Underhand_Cable_Pulldowns",
    "0274": "Crunches",
    "0292": "One-Arm_Dumbbell_Row",
    "0293": "Bent_Over_Two-Dumbbell_Row",
    "0294": "Dumbbell_Bicep_Curl",
    "0297": "Concentration_Curls",
    "0301": "Decline_Dumbbell_Bench_Press",
    "0310": "Front_Dumbbell_Raise",
    "0313": "Hammer_Curls",
    "0318": "Incline_Dumbbell_Curl",
    "0319": "Incline_Dumbbell_Flyes",
    "0383": "Reverse_Flyes",
    "0430": "Standing_Dumbbell_Triceps_Extension",
    "0553": "Two-Arm_Kettlebell_Military_Press",
    "0576": "Leverage_Chest_Press",
    "0585": "Leg_Extensions",
    "0586": "Lying_Leg_Curls",
    "0596": "Butterfly",
    "0597": "Thigh_Abductor",
    "0603": "Leverage_Shoulder_Press",
    "0605": "Standing_Calf_Raises",
    "0748": "Smith_Machine_Bench_Press",
    "0757": "Smith_Machine_Incline_Bench_Press",
    "0766": "Smith_Machine_Overhead_Shoulder_Press",
    "0770": "Smith_Machine_Squat",
    "0814": "Dips_-_Triceps_Version",
    "0857": "Ab_Roller",
    "0907": "Lateral_Raise_-_With_Bands",
    "0993": "Back_Flyes_-_With_Bands",
    "1004": "Squats_-_With_Bands",
    "1161": "Rowing_Stationary",
    "1299": "Leverage_Incline_Chest_Press",
    "1349": "T-Bar_Row_with_Handle",
    "1350": "Leverage_Iso_Row",
    "1359": "Smith_Machine_Bent_Over_Row",
    "1782": "Dynamic_Chest_Stretch",
    "2138": "Bicycling_Stationary",
    "2192": "Elliptical_Trainer",
    "2197": "Running_Treadmill",
    "2311": "Stairmaster",
    "2612": "Rope_Jumping",
    "3666": "Walking_Treadmill",
    "3914": "Cable_Rope_Rear-Delt_Rows",
    "4075": "Cross_Over_-_With_Bands",
    "5120": "One-Legged_Cable_Kickback",
    "6211": "Air_Bike",
    "6435": "Butt_Lift_Bridge",
}


def _discover_fdb_exercises_dir(explicit: str | None) -> Path | None:
    if explicit:
        p = Path(explicit).expanduser().resolve()
        return p if p.is_dir() else None
    env_roots = []
    import os

    for key in ("FREE_EXERCISE_DB_ROOT", "FDB_EXERCISES_DIR"):
        raw = (os.environ.get(key) or "").strip()
        if raw:
            env_roots.append(Path(raw))
    guesses = [
        *env_roots,
        ROOT.parent.parent / "free-exercise-db-main" / "free-exercise-db-main" / "exercises",
        Path(r"E:\项目文件\free-exercise-db-main\free-exercise-db-main\exercises"),
        ROOT / "static" / "exercises",
    ]
    for g in guesses:
        try:
            g = g.expanduser().resolve()
        except OSError:
            continue
        if g.is_dir() and (
            (g / "Triceps_Pushdown").is_dir()
            or (g / "Barbell_Hip_Thrust").is_dir()
            or any(g.iterdir())
        ):
            return g
    return None


def _load_fdb_name_index(fdb_root: Path) -> dict[str, str]:
    """name_lower -> folder id，来自 dist/exercises.json（若存在）。"""
    candidates = [
        fdb_root.parent / "dist" / "exercises.json",
        fdb_root.parent.parent / "dist" / "exercises.json",
    ]
    out: dict[str, str] = {}
    for path in candidates:
        if not path.is_file():
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(data, list):
            continue
        for item in data:
            if not isinstance(item, dict):
                continue
            folder = str(item.get("id") or "").strip()
            name = str(item.get("name") or "").strip().lower()
            if folder and name:
                out.setdefault(name, folder)
        break
    # 文件夹名本身也可作索引
    for child in fdb_root.iterdir():
        if child.is_dir():
            key = child.name.replace("_", " ").replace("-", " ").lower()
            out.setdefault(key, child.name)
    return out


def _normalize_name(text: str) -> str:
    t = (text or "").strip().lower()
    for ch in ("-", "_", "(", ")", ".", "'", "’"):
        t = t.replace(ch, " ")
    return " ".join(t.split())


def _resolve_fdb_folder(ex: Exercise, name_index: dict[str, str]) -> str | None:
    hinted = _CANDIDATE_FDB_BY_ID.get(ex.id)
    if hinted:
        return hinted
    if ex.fdb_id and str(ex.fdb_id).strip():
        return str(ex.fdb_id).strip()
    en = _normalize_name(ex.name_en or "")
    if not en:
        return None
    if en in name_index:
        return name_index[en]
    # 宽松：去掉复数 s / 同义
    alts = {
        en.rstrip("s"),
        en.replace("dumbbell ", ""),
        en.replace("cable ", ""),
        en.replace("barbell ", ""),
    }
    for alt in alts:
        if alt in name_index:
            return name_index[alt]
    # 子串兜底（短名不瞎匹配）
    if len(en) >= 8:
        for name, folder in name_index.items():
            if en == name or en in name or name in en:
                return folder
    return None


def _frame_paths(fdb_root: Path, folder: str) -> tuple[Path, Path] | None:
    start = fdb_root / folder / "0.jpg"
    end = fdb_root / folder / "1.jpg"
    if start.is_file() and end.is_file() and start.stat().st_size > 0 and end.stat().st_size > 0:
        return start, end
    return None


def _blank_core_exercises(session: Session) -> list[Exercise]:
    cores = session.exec(
        select(Exercise).where(
            Exercise.is_valid_exercise.is_(True),
            Exercise.coach_core.is_(True),
        )
    ).all()
    out: list[Exercise] = []
    for ex in cores:
        has_img = bool((ex.image_start or "").strip() or (ex.image_end or "").strip())
        if has_img:
            continue
        media = session.exec(
            select(ExerciseMedia).where(
                ExerciseMedia.exercise_id == ex.id,
                ExerciseMedia.status == "published",
            )
        ).first()
        if media:
            continue
        out.append(ex)
    return sorted(out, key=lambda e: e.id)


def _upsert_seed_media(session: Session, exercise_id: str, role: str, rel_url: str) -> None:
    existing = session.exec(
        select(ExerciseMedia).where(
            ExerciseMedia.exercise_id == exercise_id,
            ExerciseMedia.role == role,
            ExerciseMedia.status == "published",
        )
    ).first()
    if existing:
        existing.url = rel_url
        existing.source = "seed"
        existing.meta = {**(existing.meta or {}), "seed": True, "fdb_backfill": True}
        session.add(existing)
        return
    # 同 role 的旧 seed 草稿也更新
    seed_row = session.exec(
        select(ExerciseMedia).where(
            ExerciseMedia.exercise_id == exercise_id,
            ExerciseMedia.role == role,
            ExerciseMedia.source == "seed",
        )
    ).first()
    if seed_row:
        seed_row.url = rel_url
        seed_row.status = "published"
        seed_row.meta = {**(seed_row.meta or {}), "seed": True, "fdb_backfill": True}
        session.add(seed_row)
        return
    session.add(
        ExerciseMedia(
            exercise_id=exercise_id,
            role=role,
            url=rel_url,
            status="published",
            source="seed",
            meta={"seed": True, "fdb_backfill": True},
        )
    )


def backfill(*, fdb_root: Path, dry_run: bool = False) -> dict:
    name_index = _load_fdb_name_index(fdb_root)
    STATIC_EXERCISES.mkdir(parents=True, exist_ok=True)

    filled: list[dict] = []
    skipped_no_fdb: list[dict] = []
    skipped_missing_files: list[dict] = []
    already_ok: list[str] = []

    with Session(engine) as session:
        blanks = _blank_core_exercises(session)
        for ex in blanks:
            folder = _resolve_fdb_folder(ex, name_index)
            if not folder:
                skipped_no_fdb.append(
                    {"id": ex.id, "name_zh": ex.name_zh, "name_en": ex.name_en, "reason": "no_fdb_candidate"}
                )
                continue
            frames = _frame_paths(fdb_root, folder)
            if not frames:
                # 也可能已在 static 里
                frames = _frame_paths(STATIC_EXERCISES, folder)
            if not frames:
                skipped_missing_files.append(
                    {
                        "id": ex.id,
                        "name_zh": ex.name_zh,
                        "name_en": ex.name_en,
                        "fdb_id": folder,
                        "reason": "frames_not_found",
                    }
                )
                continue

            start_src, end_src = frames
            rel_start = f"{folder}/0.jpg"
            rel_end = f"{folder}/1.jpg"
            dest_dir = STATIC_EXERCISES / folder
            dest_start = dest_dir / "0.jpg"
            dest_end = dest_dir / "1.jpg"

            item = {
                "id": ex.id,
                "name_zh": ex.name_zh,
                "name_en": ex.name_en,
                "fdb_id": folder,
                "image_start": rel_start,
                "image_end": rel_end,
            }
            if dry_run:
                filled.append({**item, "dry_run": True})
                continue

            dest_dir.mkdir(parents=True, exist_ok=True)
            # 源已在 static 内则跳过拷贝
            if start_src.resolve() != dest_start.resolve():
                shutil.copy2(start_src, dest_start)
            if end_src.resolve() != dest_end.resolve():
                shutil.copy2(end_src, dest_end)
            if not dest_start.is_file() or not dest_end.is_file():
                skipped_missing_files.append(
                    {**item, "reason": "copy_failed"}
                )
                continue

            ex.image_start = rel_start
            ex.image_end = rel_end
            if not (ex.fdb_id or "").strip():
                ex.fdb_id = folder
            ex.updated_at = utcnow()
            session.add(ex)
            _upsert_seed_media(session, ex.id, "start", rel_start)
            _upsert_seed_media(session, ex.id, "end", rel_end)
            filled.append(item)

        if not dry_run:
            session.commit()

        # 复跑时统计已齐核心
        cores = session.exec(
            select(Exercise).where(Exercise.coach_core.is_(True), Exercise.is_valid_exercise.is_(True))
        ).all()
        for ex in cores:
            if (ex.image_start or "").strip():
                already_ok.append(ex.id)

    return {
        "fdb_root": str(fdb_root),
        "filled": filled,
        "skipped_no_fdb": skipped_no_fdb,
        "skipped_missing_files": skipped_missing_files,
        "core_with_image_start": len(set(already_ok)),
        "blank_before": len(filled) + len(skipped_no_fdb) + len(skipped_missing_files)
        if dry_run
        else None,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Backfill coach_core FDB start/end frames")
    parser.add_argument("--fdb-root", default=None, help="free-exercise-db exercises/ 目录")
    parser.add_argument("--dry-run", action="store_true", help="只报告，不写库不拷贝")
    args = parser.parse_args()

    import os

    os.chdir(ROOT)
    init_db()
    fdb_root = _discover_fdb_exercises_dir(args.fdb_root)
    if not fdb_root:
        print("ERROR: 找不到 Free Exercise DB exercises 目录。请传 --fdb-root 或设 FREE_EXERCISE_DB_ROOT")
        return 2

    result = backfill(fdb_root=fdb_root, dry_run=bool(args.dry_run))
    filled = result["filled"]
    no_fdb = result["skipped_no_fdb"]
    missing = result["skipped_missing_files"]

    mode = "DRY-RUN" if args.dry_run else "APPLY"
    print(f"[{mode}] fdb_root={result['fdb_root']}")
    print(f"补齐 {len(filled)} 个核心动作：")
    for item in filled:
        print(f"  + {item['id']} {item['name_zh']} -> {item['fdb_id']}/0.jpg + 1.jpg")
    if missing:
        print(f"候选有名但本地缺文件 {len(missing)} 个：")
        for item in missing:
            print(f"  ! {item['id']} {item['name_zh']} fdb={item.get('fdb_id')} ({item.get('reason')})")
    if no_fdb:
        print(f"无开源图候选、需工坊补齐 {len(no_fdb)} 个：")
        for item in no_fdb:
            print(f"  - {item['id']} {item['name_zh']} ({item['name_en']})")
    if not args.dry_run:
        print(f"当前精选核心有 image_start：{result['core_with_image_start']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
