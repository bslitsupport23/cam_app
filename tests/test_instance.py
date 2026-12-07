"""Single-instance signalling (real Windows named events / process list)."""
import os
import sys
import threading
import unittest

import tests  # noqa: F401
from app import instance
from app.security import winapi


@unittest.skipUnless(os.name == "nt", "Windows only")
class InstanceTests(unittest.TestCase):
    def test_second_launch_reaches_running_instance(self):
        prim = instance.Primary()
        got = []
        stop = threading.Event()

        def running_app():               # what the app's 400 ms timer does
            while not stop.is_set():
                if prim.poll():
                    got.append(True)
                stop.wait(0.05)
        t = threading.Thread(target=running_app, daemon=True)
        t.start()
        try:
            self.assertTrue(instance.ask_running_instance_to_show(timeout_s=5))
            self.assertEqual(got, [True])
        finally:
            stop.set()
            t.join(2)
            prim.release()

    def test_no_running_instance_means_no_ack(self):
        name = "MeetingRecorder.Test." + str(os.getpid())
        self.assertIsNone(winapi.open_event(name))

    def test_process_lookup(self):
        exe = os.path.basename(sys.executable).lower()
        pids = winapi.find_processes(exe.split(".")[0])
        self.assertIn(os.getpid(), pids)
        self.assertTrue((winapi.process_image(os.getpid()) or "").lower().endswith(exe))


if __name__ == "__main__":
    unittest.main()
