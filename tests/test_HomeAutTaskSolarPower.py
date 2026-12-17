import logging
from types import SimpleNamespace
import unittest
from unittest.mock import call, patch

import requests

import HomeAutCommon

import HomeAutTaskSolarPower as solar_power


class SolarPowerTaskTests(unittest.TestCase):
    def setUp(self):
        solar_power._solar_power_active = False
        solar_power._consecutive_readings = 0

    def run_power(self, power):
        with patch.object(solar_power, "fetch_youless_response", return_value=SimpleNamespace(text="response")):
            with patch.object(solar_power, "parse_youless_response", return_value={"pwr": power}):
                solar_power.solar_power_task()

    def test_requires_three_readings_and_rearms_after_recovery(self):
        with self.assertLogs("HomeAutTaskSolarPower", level=logging.DEBUG) as captured:
            self.run_power(-1)
            self.run_power(-1)
            self.assertFalse(any("solar power active" in line for line in captured.output))
            self.run_power(-1)
            self.run_power(-1)
            self.assertEqual(
                sum("solar power active, can switch on heat pump" in line for line in captured.output),
                1,
            )

            self.run_power(1)
            self.run_power(1)
            self.assertFalse(any("solar power inactive" in line for line in captured.output))
            self.run_power(1)
            self.assertTrue(any("solar power inactive, switch back setpoint" in line for line in captured.output))

            self.run_power(-1)
            self.run_power(-1)
            self.run_power(-1)
            self.assertEqual(
                sum("solar power active, can switch on heat pump" in line for line in captured.output),
                2,
            )

    def test_zero_reading_breaks_negative_streak(self):
        with self.assertLogs("HomeAutTaskSolarPower", level=logging.DEBUG) as captured:
            self.run_power(-1)
            self.run_power(-1)
            self.run_power(0)
            self.run_power(-1)
            self.run_power(-1)
            self.assertFalse(any("solar power active" in line for line in captured.output))
            self.run_power(-1)
            self.assertTrue(any("solar power active, can switch on heat pump" in line for line in captured.output))


    def test_reads_configured_primary_url(self):
        with patch.multiple(
            HomeAutCommon,
            YOULESS_URL="http://192.0.2.10/e",
            YOULESS_FALLBACK_URLS=["http://192.0.2.11/e"],
        ), patch.object(
            HomeAutCommon, "safe_request",
            return_value=SimpleNamespace(text='text=[{"pwr": -100}]'),
        ) as request:
            solar_power.solar_power_task()

        request.assert_called_once_with(
            "GET", "http://192.0.2.10/e", timeout=HomeAutCommon.REQUEST_TIMEOUT_DEFAULT
        )
        self.assertEqual(solar_power._consecutive_readings, 1)

    def test_uses_configured_fallback_if_primary_unavailable(self):
        with patch.multiple(
            HomeAutCommon,
            YOULESS_URL="http://192.0.2.10/e",
            YOULESS_FALLBACK_URLS=["http://192.0.2.11/e"],
        ), patch.object(
            HomeAutCommon, "safe_request",
            side_effect=[
                requests.exceptions.ConnectionError("primary unavailable"),
                SimpleNamespace(text='text=[{"pwr": -100}]'),
            ],
        ) as request:
            solar_power.solar_power_task()

        self.assertEqual(request.call_args_list, [
            call("GET", "http://192.0.2.10/e", timeout=HomeAutCommon.REQUEST_TIMEOUT_DEFAULT),
            call("GET", "http://192.0.2.11/e", timeout=HomeAutCommon.REQUEST_TIMEOUT_DEFAULT),
        ])
        self.assertEqual(solar_power._consecutive_readings, 1)

    def test_failed_read_breaks_consecutive_readings(self):
        self.run_power(-1)
        self.run_power(-1)
        with patch.object(
            solar_power, "fetch_youless_response",
            side_effect=requests.exceptions.ConnectionError("unavailable"),
        ):
            solar_power.solar_power_task()

        self.assertEqual(solar_power._consecutive_readings, 0)
        self.assertFalse(solar_power._solar_power_active)
        self.run_power(-1)
        self.assertEqual(solar_power._consecutive_readings, 1)
        self.assertFalse(solar_power._solar_power_active)


if __name__ == "__main__":
    unittest.main()
