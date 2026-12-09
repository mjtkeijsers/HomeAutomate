import unittest
from unittest.mock import Mock, patch

import HomeAutTaskTuyaPowerPlug as tuya_power_plug


class TuyaPowerPlugTaskTests(unittest.TestCase):
    def setUp(self):
        self.device = Mock()
        self.device.updatedps.return_value = {"dps": {"18": 1, "20": 2}}
        self.device_patcher = patch.object(
            tuya_power_plug.tinytuya, "Device", return_value=self.device
        )
        self.write_patcher = patch.object(tuya_power_plug, "write_to_influx")
        self.sleep_patcher = patch.object(tuya_power_plug.time, "sleep")
        self.device_patcher.start()
        self.write_to_influx = self.write_patcher.start()
        self.sleep_patcher.start()
        self.addCleanup(self.device_patcher.stop)
        self.addCleanup(self.write_patcher.stop)
        self.addCleanup(self.sleep_patcher.stop)

    def test_retries_once_when_power_datapoint_is_missing(self):
        self.device.updatedps.side_effect = [
            {"dps": {"18": 1, "20": 2}},
            {"dps": {"19": "1234"}},
        ]

        tuya_power_plug.tuya_power_plug_task()

        self.assertEqual(self.device.updatedps.call_count, 2)
        tuya_power_plug.time.sleep.assert_called_once_with(0.2)
        self.write_to_influx.assert_called_once()
        measurement, field, power_kw = self.write_to_influx.call_args.args
        self.assertEqual((measurement, field), ("tuya_power_plug", "act_power_kw"))
        self.assertAlmostEqual(power_kw, 0.1234)

    def test_does_not_write_when_power_datapoint_is_still_missing(self):
        with self.assertLogs("HomeAutCommon", level="WARNING") as captured:
            tuya_power_plug.tuya_power_plug_task()

        self.assertEqual(self.device.updatedps.call_count, 2)
        self.write_to_influx.assert_not_called()
        self.assertTrue(
            any("available datapoints: 18, 20" in message for message in captured.output)
        )


if __name__ == "__main__":
    unittest.main()
