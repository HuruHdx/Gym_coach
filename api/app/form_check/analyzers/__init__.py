from app.form_check.analyzers.bench import SPEC as BENCH
from app.form_check.analyzers.deadlift import SPEC as DEADLIFT
from app.form_check.analyzers.lat_pulldown import SPEC as LAT_PULLDOWN
from app.form_check.analyzers.squat import SPEC as SQUAT

SPECS = {
    "squat": SQUAT,
    "deadlift": DEADLIFT,
    "bench": BENCH,
    "lat_pulldown": LAT_PULLDOWN,
}


def get_spec(mode: str):
    spec = SPECS.get(mode)
    if spec is None:
        raise ValueError(f"unsupported exercise_mode: {mode}")
    return spec
