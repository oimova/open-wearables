from app.schemas.enums import SeriesType
from app.schemas.enums.health_score_category import HealthScoreCategory

# Heart rate: sportDetail (gated by settings.ingest_workout_samples) and /heartrates; the rest come from data_247.py.
TIMESERIES: frozenset[SeriesType] = frozenset({SeriesType.heart_rate, SeriesType.resting_heart_rate, SeriesType.steps})

# EventRecordDetail fields populated by workouts.py (/users/-/sports + /users/-/sportDetail).
WORKOUT_FIELDS: frozenset[str] = frozenset(
    {
        "heart_rate_avg",
        "heart_rate_max",
        "distance",
        "energy_burned",
        "moving_time_seconds",
        "total_elevation_gain",
        "average_cadence",
    }
)

SLEEP_FIELDS: frozenset[str] = frozenset(
    {
        "sleep_total_duration_minutes",
        "sleep_time_in_bed_minutes",
        "sleep_efficiency_score",
        "sleep_deep_minutes",
        "sleep_light_minutes",
        "sleep_awake_minutes",
        "is_nap",
    }
)

HEALTH_SCORES: frozenset[HealthScoreCategory] = frozenset()
