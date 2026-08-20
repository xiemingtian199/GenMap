import unittest
from unittest import mock

import main


class ComfyUiAutostartTests(unittest.TestCase):
    def test_only_loopback_backends_can_be_auto_started(self):
        self.assertTrue(main._is_loopback_comfy_backend("127.0.0.1:8188"))
        self.assertTrue(main._is_loopback_comfy_backend("localhost:8188"))
        self.assertFalse(main._is_loopback_comfy_backend("192.168.1.50:8188"))
        self.assertFalse(main._is_loopback_comfy_backend("example.com:8188"))

    def test_ready_backend_does_not_launch_another_process(self):
        with mock.patch.object(main, "comfy_backend_is_ready", return_value=True), \
             mock.patch.object(main.subprocess, "Popen") as popen:
            self.assertTrue(main.ensure_comfyui_backend_ready("127.0.0.1:8188"))
        popen.assert_not_called()

    def test_unavailable_local_backend_launches_and_waits_until_ready(self):
        process = mock.Mock()
        process.poll.return_value = None
        with mock.patch.object(main, "COMFYUI_AUTO_START", True), \
             mock.patch.object(main, "COMFYUI_AUTO_START_TIMEOUT", 5), \
             mock.patch.object(main, "local_comfyui_command", return_value=["python", "main.py"]), \
             mock.patch.object(main, "comfy_backend_is_ready", side_effect=[False, False, True]), \
             mock.patch.object(main.subprocess, "Popen", return_value=process) as popen, \
             mock.patch.object(main.time, "sleep"):
            self.assertTrue(main.ensure_comfyui_backend_ready("127.0.0.1:8188"))
        popen.assert_called_once()

    def test_remote_backend_is_not_launched(self):
        with mock.patch.object(main, "COMFYUI_AUTO_START", True), \
             mock.patch.object(main, "comfy_backend_is_ready", return_value=False), \
             mock.patch.object(main.subprocess, "Popen") as popen:
            self.assertFalse(main.ensure_comfyui_backend_ready("192.168.1.50:8188"))
        popen.assert_not_called()


if __name__ == "__main__":
    unittest.main()
