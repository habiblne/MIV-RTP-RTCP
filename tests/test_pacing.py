import time
import unittest

from src.pacing import FramePacer


class FramePacerTest(unittest.TestCase):
    def test_average_rate_is_exact_despite_work(self):
        pacer = FramePacer(50)
        t0 = time.monotonic()
        for _ in range(25):
            time.sleep(0.004)  # simule le travail d'un tour
            pacer.wait()
        rate = 25 / (time.monotonic() - t0)
        self.assertAlmostEqual(rate, 50, delta=1.5)

    def test_invalid_fps(self):
        with self.assertRaises(ValueError):
            FramePacer(0)


if __name__ == "__main__":
    unittest.main()


class PacerWakeTest(unittest.TestCase):
    def test_socket_wakes_pacer_immediately(self):
        import socket

        a, b = socket.socketpair()
        events = []
        pacer = FramePacer(10)  # échéance dans 100 ms
        import threading

        threading.Timer(0.02, lambda: b.send(b"x")).start()

        def on_readable():
            events.append(time.monotonic())
            a.recv(10)

        t0 = time.monotonic()
        pacer.wait(a, on_readable)
        self.assertEqual(len(events), 1)
        self.assertLess(events[0] - t0, 0.05)       # traité à ~20 ms, pas à 100 ms
        self.assertGreaterEqual(time.monotonic() - t0, 0.095)  # l'échéance reste respectée
        a.close(); b.close()
