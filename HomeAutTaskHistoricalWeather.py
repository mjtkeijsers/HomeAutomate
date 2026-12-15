#!/usr/bin/env python3
"""Refresh hourly ERA5-Land temperatures for HDD comparisons."""

from collections import defaultdict
from datetime import datetime, timedelta, timezone
import math

from HomeAutCommon import (
    get_env, logger, safe_request, safe_task, write_historical_points,
)

ARCHIVE_URL = "https://archive-api.open-meteo.com/v1/archive"


def build_points(hourly):
    """Return complete UTC days with original hourly timestamps."""
    times = hourly["time"]
    temperatures = hourly["temperature_2m"]
    if len(times) != len(temperatures):
        raise ValueError("Weather timestamps and temperatures have different lengths")
    days = defaultdict(dict)
    for stamp, value in zip(times, temperatures):
        timestamp = datetime.fromisoformat(stamp)
        if timestamp.tzinfo is None:
            timestamp = timestamp.replace(tzinfo=timezone.utc)
        else:
            timestamp = timestamp.astimezone(timezone.utc)
        if value is None or not math.isfinite(float(value)):
            continue
        if timestamp.minute or timestamp.second or timestamp.microsecond:
            raise ValueError("Expected hourly weather timestamps")
        days[timestamp.date()][timestamp] = float(value)
    return [
        {"measurement": "historical_weather",
         "tags": {"source": "open_meteo_era5_land"},
         "time": timestamp,
         "fields": {"outdoor_temperature": value}}
        for day, readings in sorted(days.items())
        if len(readings) == 24
        for timestamp, value in sorted(readings.items())
    ]


@safe_task
def historical_weather_task():
    """Refresh a rolling 14-day archive window with a five-day lag."""
    latitude = get_env("WEATHER_LATITUDE", cast=float)
    longitude = get_env("WEATHER_LONGITUDE", cast=float)
    if latitude is None or longitude is None:
        logger.warning("Historical weather skipped: configure WEATHER_LATITUDE and WEATHER_LONGITUDE")
        return
    if not (-90 <= latitude <= 90 and -180 <= longitude <= 180):
        raise ValueError("Invalid weather coordinates")
    end = datetime.now(timezone.utc).date() - timedelta(days=5)
    start = end - timedelta(days=13)
    response = safe_request("GET", ARCHIVE_URL, timeout=8, max_retries=2, params={
        "latitude": latitude,
        "longitude": longitude,
        "start_date": start.isoformat(),
        "end_date": end.isoformat(),
        "hourly": "temperature_2m",
        "models": "era5_land",
        "timezone": "GMT",
        "temperature_unit": "celsius",
    })
    points = build_points(response.json()["hourly"])
    if not points:
        raise ValueError("No complete UTC weather days returned")
    write_historical_points(points)
    logger.info("Historical weather: %d hourly points (%s to %s)",
                len(points), points[0]["time"], points[-1]["time"])
