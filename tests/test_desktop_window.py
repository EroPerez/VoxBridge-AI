import os
import unittest
from unittest.mock import MagicMock, patch

from voxbridge import desktop_window, studio

URL = "http://127.0.0.1:1234/#token"


class OpenInterfaceTest(unittest.TestCase):
    def run_window(self, status):
        server, window = MagicMock(), MagicMock()
        window.wait.return_value = status
        with patch.object(studio.desktop_window, "available", return_value=True), \
                patch.object(studio.subprocess, "Popen", return_value=window) as popen, \
                patch.object(studio.webbrowser, "open") as browser, \
                patch.object(studio.threading, "Thread") as thread:
            studio.open_interface(server, URL)
            thread.call_args.kwargs["target"]()
        self.assertNotIn(URL, popen.call_args.args[0])  # the token stays out of argv
        window.stdin.write.assert_called_once_with(URL + "\n")
        return server, browser

    def test_closing_the_window_stops_studio(self):
        server, browser = self.run_window(0)
        server.shutdown.assert_called_once_with()
        browser.assert_not_called()

    def test_failed_window_falls_back_to_the_browser(self):
        server, browser = self.run_window(1)
        server.shutdown.assert_not_called()
        browser.assert_called_once_with(URL)

    def test_browser_without_a_window_library(self):
        with patch.object(studio.desktop_window, "available", return_value=False), \
                patch.object(studio.webbrowser, "open") as browser:
            self.assertIsNone(studio.open_interface(MagicMock(), URL))
        browser.assert_called_once_with(URL)


class ChromiumFlagsTest(unittest.TestCase):
    def test_software_rendering_default_and_user_override(self):
        without = {key: value for key, value in os.environ.items()
                   if key != "QTWEBENGINE_CHROMIUM_FLAGS"}
        with patch.dict(os.environ, without, clear=True):
            self.assertEqual(desktop_window.chromium_flags(), "--disable-gpu")
        with patch.dict(os.environ, {"QTWEBENGINE_CHROMIUM_FLAGS": "--use-gl=egl"}, clear=True):
            self.assertEqual(desktop_window.chromium_flags(), "--use-gl=egl")


class DetachConsoleTest(unittest.TestCase):
    def test_only_the_frozen_windows_app_relaunches(self):
        with patch.object(desktop_window.sys, "platform", "linux"):
            self.assertFalse(desktop_window.detach_console([]))
        with patch.object(desktop_window.sys, "platform", "win32"):
            self.assertFalse(desktop_window.detach_console(["--help"]))


if __name__ == "__main__":
    unittest.main()
