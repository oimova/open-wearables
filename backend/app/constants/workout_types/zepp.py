from app.schemas.enums import WorkoutType

# Zepp `type` values from the sports list endpoint, mapped to unified WorkoutType.
# Source: https://github.com/zepp-health/rest-api/wiki (the public list is not exhaustive).
SPORT_TYPE_TO_UNIFIED: dict[str, WorkoutType] = {
    "OUTDOOR_RUN": WorkoutType.RUNNING,
    "DISTANCE_RUN": WorkoutType.RUNNING,
    "TIME_RUN": WorkoutType.RUNNING,
    "CALORIE_RUN": WorkoutType.RUNNING,
    "INTERVAL_RUN": WorkoutType.RUNNING,
    "TRAILRUN": WorkoutType.TRAIL_RUNNING,
    "TREADMILL": WorkoutType.TREADMILL,
    "WALKING": WorkoutType.WALKING,
    "HIKING": WorkoutType.HIKING,
    "MOUNTAINEER": WorkoutType.MOUNTAINEERING,
    "OUTDOOR_CYCLING": WorkoutType.CYCLING,
    "INDOOR_CYCLING": WorkoutType.INDOOR_CYCLING,
    "INDOOR_SWIM": WorkoutType.POOL_SWIMMING,
    "OPEN_WATER_SWIM": WorkoutType.OPEN_WATER_SWIMMING,
    "SKIING": WorkoutType.ALPINE_SKIING,
    "ELLIPTICL": WorkoutType.ELLIPTICAL,
    "ROWING": WorkoutType.ROWING_MACHINE,
    "TENNIS": WorkoutType.TENNIS,
    "SOCCER": WorkoutType.SOCCER,
    "TRIATHLON": WorkoutType.TRIATHLON,
    "MULTI_SPORT": WorkoutType.MULTISPORT,
    "WORK_OUT": WorkoutType.GENERIC,
    "INDOORFITNESS": WorkoutType.GENERIC,
}


def get_unified_workout_type(zepp_sport_type: str) -> WorkoutType:
    """Convert a Zepp sport `type` (e.g. "OUTDOOR_RUN") to the unified WorkoutType, or OTHER if unknown."""
    return SPORT_TYPE_TO_UNIFIED.get(zepp_sport_type, WorkoutType.OTHER)
