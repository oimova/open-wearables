from app.schemas.enums import SeriesType
from app.schemas.enums.health_score_category import HealthScoreCategory

# Workout-context only (sportDetail `heartRate`), gated by settings.ingest_workout_samples.
TIMESERIES: frozenset[SeriesType] = frozenset({SeriesType.heart_rate})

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

SLEEP_FIELDS: frozenset[str] = frozenset()

HEALTH_SCORES: frozenset[HealthScoreCategory] = frozenset()
