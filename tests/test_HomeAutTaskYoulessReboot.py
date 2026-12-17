import unittest
from unittest.mock import Mock, call, patch

import requests

import HomeAutTaskYoulessReboot as reboot


ORIGIN = "http://192.0.2.10"


def response(status=200, json_data=None, text=""):
    result = Mock(status_code=status, text=text)
    result.json.return_value = json_data
    return result


class YoulessRebootTaskTests(unittest.TestCase):
    def setUp(self):
        for patcher in (
            patch.multiple(
                reboot.HomeAutCommon,
                YOULESS_URL=f"{ORIGIN}/e",
                YOULESS_FALLBACK_URLS=["http://192.0.2.11/e"],
                TEST_MODE=False,
            ),
            patch.object(reboot, "safe_request"),
            patch.object(reboot.time, "sleep"),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.request = reboot.safe_request
        self.sleep = reboot.time.sleep
        self.info = response(json_data={"model": "LS120", "mac": "test-mac"})
        self.ok = response()
        self.meter = response(text='text=[{"p1":12.3,"p2":45.6,"pwr":0,"gas":78.9}]')

    def request_call(self, path, timeout, origin=ORIGIN):
        return call(
            "GET", f"{origin}{path}", max_retries=1, timeout=timeout,
            allow_redirects=False,
        )

    def assert_reboot_calls(self, count):
        calls = [
            entry for entry in self.request.call_args_list
            if entry.args[1].endswith("/S?rb=")
        ]
        self.assertEqual(len(calls), count)
        if count:
            self.assertEqual(
                calls[0],
                self.request_call("/S?rb=", reboot.REQUEST_TIMEOUT_DEFAULT),
            )

    def test_reboots_once_and_verifies_meter_data(self):
        self.request.side_effect = [self.info, self.ok, self.meter]
        with self.assertLogs("HomeAutCommon", level="INFO") as logs:
            reboot.youless_reboot_task()

        self.assertEqual(self.request.call_args_list, [
            self.request_call("/d", reboot.PROBE_TIMEOUT),
            self.request_call("/S?rb=", reboot.REQUEST_TIMEOUT_DEFAULT),
            self.request_call("/e", reboot.PROBE_TIMEOUT),
        ])
        self.sleep.assert_called_once_with(reboot.RECOVERY_INTERVAL)
        self.assertTrue(any("readings available" in message for message in logs.output))
        self.assertTrue(any("youless_reboot_task success" in message for message in logs.output))

    def test_recovery_retries_only_read_requests(self):
        self.request.side_effect = [
            self.info, self.ok, requests.exceptions.ConnectionError(),
            response(text="text=[]"), self.meter,
        ]
        reboot.youless_reboot_task()

        self.assert_reboot_calls(1)
        self.assertEqual(self.request.call_args_list[2:], [
            self.request_call("/e", reboot.PROBE_TIMEOUT),
        ] * 3)
        self.assertEqual(self.sleep.call_count, 3)

    def test_reboot_disconnect_is_not_retried_or_reported_as_success(self):
        self.request.side_effect = [
            self.info, requests.exceptions.ConnectionError(), self.meter,
        ]
        with self.assertLogs("HomeAutCommon", level="INFO") as logs:
            reboot.youless_reboot_task()

        self.assert_reboot_calls(1)
        self.assertTrue(any("delivery could not be confirmed" in msg for msg in logs.output))
        self.assertTrue(any("youless_reboot_task failed" in msg for msg in logs.output))

    def test_reboot_timeout_is_not_retried(self):
        self.request.side_effect = [self.info, requests.exceptions.Timeout(), self.meter]
        with self.assertLogs("HomeAutCommon", level="INFO") as logs:
            reboot.youless_reboot_task()
        self.assert_reboot_calls(1)
        self.assertTrue(any("youless_reboot_task failed" in msg for msg in logs.output))

    def test_recovery_is_bounded_and_fails_if_data_are_unavailable(self):
        self.request.side_effect = [
            self.info, self.ok,
            *[requests.exceptions.ConnectionError()] * reboot.RECOVERY_ATTEMPTS,
        ]
        with self.assertLogs("HomeAutCommon", level="INFO") as logs:
            reboot.youless_reboot_task()
        self.assert_reboot_calls(1)
        self.assertEqual(self.sleep.call_count, reboot.RECOVERY_ATTEMPTS)
        self.assertEqual(self.request.call_count, 2 + reboot.RECOVERY_ATTEMPTS)
        self.assertTrue(any("did not recover" in msg for msg in logs.output))
        self.assertTrue(any("youless_reboot_task failed" in msg for msg in logs.output))

    def test_incomplete_meter_data_does_not_count_as_recovered(self):
        self.request.side_effect = [
            self.info, self.ok,
            *[response(text='text=[{"p1":1,"p2":2}]')] * reboot.RECOVERY_ATTEMPTS,
        ]
        with self.assertLogs("HomeAutCommon", level="INFO") as logs:
            reboot.youless_reboot_task()
        self.assertEqual(self.sleep.call_count, reboot.RECOVERY_ATTEMPTS)
        self.assertTrue(any("youless_reboot_task failed" in msg for msg in logs.output))

    def test_test_mode_never_accesses_device_even_if_called_directly(self):
        with patch.object(reboot.HomeAutCommon, "TEST_MODE", True):
            reboot.youless_reboot_task()
        self.request.assert_not_called()
        self.sleep.assert_not_called()

    def test_other_models_are_not_rebooted(self):
        for model in ({"model": "LS110"}, {}, [], None):
            with self.subTest(model=model):
                self.request.reset_mock()
                self.request.side_effect = [response(json_data=model)]
                reboot.youless_reboot_task()
                self.assert_reboot_calls(0)
                self.request.assert_called_once_with(
                    "GET", f"{ORIGIN}/d", max_retries=1,
                    timeout=reboot.PROBE_TIMEOUT, allow_redirects=False,
                )
        self.sleep.assert_not_called()

    def test_unreachable_primary_never_uses_fallback_device(self):
        self.request.side_effect = requests.exceptions.ConnectionError()
        reboot.youless_reboot_task()

        self.assertEqual(self.request.call_args_list, [
            self.request_call("/d", reboot.PROBE_TIMEOUT),
        ])
        self.sleep.assert_not_called()

    def test_reboot_redirect_does_not_follow_or_retry(self):
        self.request.side_effect = [self.info, response(status=302)]
        with self.assertLogs("HomeAutCommon", level="INFO") as logs:
            reboot.youless_reboot_task()
        self.assert_reboot_calls(1)
        self.sleep.assert_not_called()
        self.assertTrue(any("HTTP 302" in msg for msg in logs.output))

    def test_default_and_configured_port_are_respected(self):
        for primary, origin in ((None, "http://youless"), (
            "http://192.0.2.10:8080/e", "http://192.0.2.10:8080"
        )):
            with self.subTest(primary=primary):
                self.request.reset_mock()
                self.request.side_effect = [self.info, self.ok, self.meter]
                with patch.object(reboot.HomeAutCommon, "YOULESS_URL", primary):
                    reboot.youless_reboot_task()
                self.assertEqual(self.request.call_args_list, [
                    self.request_call("/d", reboot.PROBE_TIMEOUT, origin),
                    self.request_call("/S?rb=", reboot.REQUEST_TIMEOUT_DEFAULT, origin),
                    self.request_call("/e", reboot.PROBE_TIMEOUT, origin),
                ])

    def test_invalid_primary_configuration_does_not_request_anything(self):
        for invalid in ("192.0.2.10/e", "ftp://192.0.2.10", "http://user:pass@192.0.2.10/e"):
            with self.subTest(invalid=invalid):
                with patch.object(reboot.HomeAutCommon, "YOULESS_URL", invalid):
                    reboot.youless_reboot_task()
                self.request.assert_not_called()


if __name__ == "__main__":
    unittest.main()
