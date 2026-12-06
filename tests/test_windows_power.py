#!/usr/bin/env python3
"""Regression tests for disabling sleep/hibernate in Windows finalization."""

import base64
import gzip
import re
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import bot  # noqa: E402


class _Channel:
    def __init__(self, rc=0):
        self.rc = rc

    def recv_exit_status(self):
        return self.rc


class _Stream:
    def __init__(self, data=b"", rc=0):
        self.data = data
        self.channel = _Channel(rc)

    def read(self):
        return self.data


class _WindowsSSH:
    def __init__(self, power_ready=True):
        self.power_ready = power_ready
        self.commands = []

    def exec_command(self, command, timeout=None):
        self.commands.append(command)
        power_ready = "1" if self.power_ready else "0"
        seconds = "0" if self.power_ready else "1800"
        error = "" if self.power_ready else "POWER_ERROR:sleep timeout remains\n"
        output = (
            "OS:Microsoft Windows 11 Pro for Workstations\n"
            "PORT22:1\n"
            "PORT22022:1\n"
            "PORTCUSTOM:1\n"
            "RDP_ENABLED:1\n"
            f"POWER_READY:{power_ready}\n"
            f"POWER_SLEEP_AC_SECONDS:{seconds}\n"
            f"POWER_SLEEP_DC_SECONDS:{seconds}\n"
            "POWER_HIBERNATE_AC_SECONDS:0\n"
            "POWER_HIBERNATE_DC_SECONDS:0\n"
            f"{error}"
            "BRANDING_READY:1\n"
            "BRANDING_NAME:ITIL\n"
            "DISK_READY:1\n"
            "DISK_STATE:ALREADY_MAX\n"
            "PASSWORD_READY:1\n"
            "FINAL_USER:Administrator\n"
            "FINAL_USER_READY:1\n"
        ).encode()
        return None, _Stream(output), _Stream()

    def close(self):
        pass


def _decoded_finalizer(command):
    encoded = command.rsplit(" ", 1)[-1]
    wrapper = base64.b64decode(encoded).decode("utf-16le")
    payload = re.search(r"FromBase64String\('([^']+)'\)", wrapper).group(1)
    return gzip.decompress(base64.b64decode(payload)).decode("utf-8")


class WindowsPowerTests(unittest.TestCase):
    def test_power_block_disables_and_verifies_all_sleep_timeouts(self):
        script = bot._windows_power_powershell()
        for setting in (
            "standby-timeout-ac",
            "standby-timeout-dc",
            "hibernate-timeout-ac",
            "hibernate-timeout-dc",
        ):
            self.assertIn(f"'{setting}', '0'", script)
        self.assertIn("/query SCHEME_CURRENT SUB_SLEEP", script)
        self.assertIn("Get-PowerIndexes 'STANDBYIDLE'", script)
        self.assertIn("Get-PowerIndexes 'HIBERNATEIDLE'", script)
        self.assertIn('Write-Output "POWER_READY:$powerReady"', script)
        self.assertIn('Write-Output "POWER_SLEEP_AC_SECONDS:$powerSleepAc"', script)

    def test_finalizer_embeds_and_requires_verified_never_values(self):
        ssh = _WindowsSSH(power_ready=True)
        with patch.object(bot, "_connect_with_credentials", return_value=ssh), patch.object(
            bot, "detect_remote_os_sync", return_value="windows"
        ), patch.object(bot, "find_working_ssh_port_sync", return_value=(443, "")):
            ok, error, detected = bot.verify_windows_install_sync(
                "203.0.113.10", preferred_port=443
            )

        self.assertTrue(ok, error)
        self.assertIn("Windows 11 Pro", detected)
        script = _decoded_finalizer(ssh.commands[-1])
        self.assertIn("standby-timeout-ac", script)
        self.assertIn("hibernate-timeout-dc", script)
        self.assertIn('Write-Output "POWER_READY:$powerReady"', script)
        self.assertNotIn("__REINSTALLOS_POWER_BLOCK__", script)

        failed_ssh = _WindowsSSH(power_ready=False)
        with patch.object(
            bot, "_connect_with_credentials", return_value=failed_ssh
        ), patch.object(bot, "detect_remote_os_sync", return_value="windows"), patch.object(
            bot, "find_working_ssh_port_sync", return_value=(443, "")
        ):
            ok, error, _ = bot.verify_windows_install_sync(
                "203.0.113.10", preferred_port=443
            )
        self.assertFalse(ok)
        self.assertIn("Power plan Windows belum aman", error)


if __name__ == "__main__":
    unittest.main(verbosity=2)
