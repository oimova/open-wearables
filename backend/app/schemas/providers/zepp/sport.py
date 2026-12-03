from pydantic import BaseModel, ConfigDict


class ZeppSportJSON(BaseModel):
    """One item of `GET /users/-/sports` (Zepp Web API)."""

    model_config = ConfigDict(extra="ignore")

    trackId: str
    startTime: int  # epoch seconds
    endTime: int  # epoch seconds
    sportTime: int  # active seconds
    distance: float | None = None  # meters
    calories: float | None = None  # kcal
    averageHeartRate: float | None = None
    altitudeAscend: float | None = None  # meters
    averageStepFrequency: float | None = None  # steps/min
    device: str | None = None
    deviceName: str | None = None  # JSON string, e.g. {"en-WW": "Amazfit Sports Watch"}
    type: str


class ZeppSportDetailJSON(BaseModel):
    """`GET /users/-/sportDetail`; each series is a delta-encoded string."""

    model_config = ConfigDict(extra="ignore")

    trackId: str
    startTime: int
    heartRate: str | None = None  # "dt,dHR;..." (first HR absolute, empty dt means 1 s)
