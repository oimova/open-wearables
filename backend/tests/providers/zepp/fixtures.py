"""Zepp Web API reference payloads for the 24/7 endpoints (no live calls)."""

SLEEP = {
    "items": [
        {
            "date": "2016-08-01",
            "deepSleepTime": 155,
            "shallowSleepTime": 322,
            "wakeTime": 3,
            "start": 1380,  # minute index over two days: 23:00 the evening before `date`
            "stop": 1860,  # 07:00 on `date`
            "sleepScore": 88,
        }
    ]
}

HEARTRATES = {
    "items": [
        {"timestamp": 1470038400, "heartRateData": 60, "measureType": "AUTO"},
        {"timestamp": 1470038460, "heartRateData": 0, "measureType": "AUTO"},
    ]
}

PAI_SUMMARY = {
    "items": [{"calendarDay": "2016-08-01 +0000", "restHr": 52}, {"calendarDay": "2016-08-02 +0000", "restHr": 0}]
}

ACTIVITIES = {"items": [{"date": "2016-08-01", "steps": 5000, "distance": 4000, "calories": 400}]}
