import unittest
from unittest.mock import patch
from datetime import datetime, timedelta

import HomeAutTaskHistoricalWeather as weather
import HomeAutCommon as common


class HistoricalWeatherTests(unittest.TestCase):
    def test_complete_days_only(self):
        times = [(datetime(2026, 12, 1) + timedelta(hours=i)).isoformat()
                 for i in range(48)]
        points = weather.build_points({"time": times,
                                       "temperature_2m": [2.0] * 47 + [None]})
        self.assertEqual(len(points), 24)
        self.assertEqual(points[0]["tags"], {"source": "open_meteo_era5_land"})
        self.assertEqual(points[0]["time"].utcoffset(), timedelta(0))
        self.assertEqual(points[0]["fields"], {"outdoor_temperature": 2.0})

    def test_test_mode_suppresses_batch(self):
        with patch.object(common, "TEST_MODE", True), patch.object(common, "get_influx_client") as client:
            common.write_historical_points([{"measurement": "historical_weather"}])
            client.assert_not_called()
