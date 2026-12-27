import tempfile
import unittest
import warnings
from pathlib import Path
from unittest.mock import Mock, patch

from src import receiver, sender
from src.analyze import _read_csv
from src.benchmark import _optional_mean
from src.media import H264Encoder, VideoDisplay, VideoSource
from src.metrics import CSVLogger, measurement
from src.network import RTPTransport
from src.protocol import (
    H264Depacketizer, RTCPSenderReport, RTCPSessionStats, RTPPacket, extract_nal_units,
)
from src.receiver import _Stream


class TestFrameIntegrity(unittest.TestCase):
    slice = b"\x41\xaa"
    start = b"\x7c\x85a"
    end = b"\x7c\x45b"

    def setUp(self):
        self.push = H264Depacketizer().push_packet

    def test_lost_marker_does_not_mix_timestamps(self):
        self.assertIsNone(self.push(self.slice, False, 1, 0xffffffff))
        self.assertEqual(self.push(self.slice, True, 2, 0), b"\0\0\0\1" + self.slice)

    def test_lost_last_packet_discards_ambiguous_frame_then_recovers(self):
        self.push(self.slice, False, 1, 10)
        self.assertIsNone(self.push(self.slice, True, 3, 20))
        self.assertIsNotNone(self.push(self.slice, True, 4, 30))

    def test_gap_in_multi_slice_frame(self):
        self.push(self.slice, False, 1, 10)
        self.assertIsNone(self.push(self.slice, True, 3, 10))

    def test_missing_or_malformed_fu_invalidates_whole_frame(self):
        for fragments in [
            [(2, self.start), (4, self.end)], [(2, self.end)], [(2, self.start)],
            [(2, self.start), (3, self.slice)], [(2, self.start), (3, b"\x7c\x41x")],
            [(2, b"\x7c\xc5x")], [(2, b"\x7c")], [(2, b"")], [(2, b"\xe5x")],
        ]:
            with self.subTest(fragments=fragments):
                push = H264Depacketizer().push_packet
                push(self.slice, False, 1, 10)
                for i, (seq, payload) in enumerate(fragments):
                    self.assertIsNone(push(payload, i == len(fragments) - 1, seq, 10))
                self.assertIsNotNone(push(self.slice, True, seq + 1, 20))

    def test_fu_wrap_and_timestamp_change(self):
        self.push(self.start, False, 65535, 1)
        self.assertEqual(self.push(self.end, True, 0, 1), b"\0\0\0\1\x65ab")
        self.push(self.start, False, 1, 2)
        self.assertIsNone(self.push(self.end, True, 2, 3))

    def test_parameter_sets_alone_are_not_video(self):
        self.assertIsNone(self.push(b"\x67x", True, 1, 10))


class TestFeedback(unittest.TestCase):
    @patch("builtins.print")
    def test_receiver_dates_each_packet_and_skips_incomplete_frame(self, _print):
        args = receiver.build_arg_parser().parse_args(["--headless", "--duration", "1", "--log-csv", ""])
        addr = ("127.0.0.1", 6000)
        transport = Mock()
        transport.recv_rtp.side_effect = [
            (RTPPacket(seq, ts, 42, b"\x41x", marker=marker).pack(), addr)
            for seq, ts, marker in [(1, 10, False), (3, 10, True), (4, 20, True)]
        ]
        args.jitter_buffer_ms = 0
        stats = RTCPSessionStats()
        decoder = Mock()
        decoder.decode.return_value = []
        # Trois datagrammes dans un seul tour de boucle, à des instants distincts.
        ready = ([transport.rtp_sock], [], [])
        with (
            patch.object(receiver, "RTPTransport", return_value=transport),
            patch.object(receiver, "H264Decoder", return_value=decoder),
            patch.object(receiver, "RTCPSessionStats", return_value=stats),
            patch.object(receiver, "select") as poll,
            patch.object(receiver, "time") as clock,
        ):
            poll.select.side_effect = [ready] * 4 + [([], [], [])]
            clock.monotonic.side_effect = [0, 0, .1, .2, .3, .31, .32, 2]
            receiver.run_receiver(args)
        self.assertGreater(stats.jitter, 100)
        decoder.decode.assert_called_once_with(b"\0\0\0\1\x41x")
        transport.close.assert_called_once()

    @patch("builtins.print")
    def test_sender_monotonic_clock_and_unrelated_feedback(self, _print):
        args = sender.build_arg_parser().parse_args(["--adapt-rtcp", "--log-csv", ""])
        source, encoder, transport = Mock(), Mock(), Mock()
        source.read.side_effect = [1, 2, None]
        encoder.encode_bgr.return_value = b"\x41x"
        transport.remote_rtcp_port = 5005
        transport.recv_rtcp.return_value = (b"unrelated", ("127.0.0.2", 5005))
        with (
            patch.object(sender, "VideoSource", return_value=source),
            patch.object(sender, "H264Encoder", return_value=encoder),
            patch.object(sender, "RTPTransport", return_value=transport),
            patch.object(sender, "FramePacer"),
            patch.object(sender, "select") as poll,
            patch.object(sender, "time") as clock,
            patch.object(sender.RTCPReceiverReport, "unpack") as unpack,
        ):
            poll.select.side_effect = [([1], [], []), ([], [], []), ([], [], [])]
            clock.monotonic.side_effect = [0, 0, 0, 0, .01, .02, .05, .05, .06, .07]
            clock.time.side_effect = AssertionError("wall clock used before first SR")
            sender.run_sender(args)
        times = [RTPPacket.unpack(c.args[0]).timestamp for c in transport.send_rtp.call_args_list]
        self.assertEqual((times[1] - times[0]) & 0xffffffff, 4500)
        unpack.assert_not_called()
        transport.close.assert_called_once()

    def test_jitter_wrap_in_both_directions(self):
        stats = RTCPSessionStats()
        stats.update_rtp(1, 2**32 - 45000, 10)
        stats.update_rtp(2, 0, 10.5)
        self.assertEqual(stats.jitter, 0)
        stats.update_rtp(3, 2**32 - 160, 10.5)
        self.assertEqual(stats.jitter, 10)

    def test_source_selection(self):
        stream = _Stream()
        addr = ("127.0.0.1", 1234)
        other = ("127.0.0.1", 1235)
        sr = RTCPSenderReport(42, 0, 0, 0, 0, 0)
        pkt = RTPPacket(1, 1, 42, b"\x65x")
        self.assertFalse(stream.accept_sr(sr, other))
        self.assertFalse(stream.accept_rtp(RTPPacket(1, 1, 1, b"x", payload_type=97), addr))
        self.assertTrue(stream.accept_rtp(pkt, addr))
        self.assertFalse(stream.accept_rtp(pkt, other))
        self.assertFalse(stream.accept_rtp(RTPPacket(1, 1, 43, b"x"), addr))
        self.assertFalse(stream.accept_sr(sr, ("127.0.0.2", 1235)))
        self.assertTrue(stream.accept_sr(sr, other))
        self.assertFalse(stream.accept_sr(sr, addr))
        self.assertFalse(stream.accept_sr(RTCPSenderReport(43, 0, 0, 0, 0, 0), other))

    def test_missing_samples_survive_csv_and_aggregation(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "rx.csv"
            log = CSVLogger(path, ["latency_ms_avg"])
            try:
                for sample in (None, 0.0, 8.0):
                    log.log({"latency_ms_avg": measurement(sample)})
            finally:
                log.close()
            rows = _read_csv(path)
            self.assertIsNone(_optional_mean(rows[:1], "latency_ms_avg"))
            self.assertEqual(_optional_mean(rows, "latency_ms_avg"), 4.0)
            self.assertEqual(measurement(None, "N/A"), "N/A")


class TestWindowsMedia(unittest.TestCase):
    def test_only_windows_udp_port_reset_is_ignored(self):
        sock = Mock()
        reset = ConnectionResetError()
        reset.winerror = 10054
        sock.recvfrom.side_effect = [reset, PermissionError(), ConnectionResetError(), (b"ok", ("localhost", 5))]
        self.assertIsNone(RTPTransport._receive(sock, 100))
        with self.assertRaises(PermissionError):
            RTPTransport._receive(sock, 100)
        with self.assertRaises(ConnectionResetError):
            RTPTransport._receive(sock, 100)
        self.assertEqual(RTPTransport._receive(sock, 100)[0], b"ok")

    @patch("src.media.video_io.cv2.destroyWindow")
    def test_close_before_first_frame(self, destroy):
        VideoDisplay().close()
        destroy.assert_not_called()

    def test_headers_repeated_before_forced_idr(self):
        with warnings.catch_warnings():
            warnings.filterwarnings("error", message=".*repeat-headers.*")
            enc = H264Encoder()
            source = VideoSource("synthetic")
            try:
                for i in range(4):
                    data = enc.encode_bgr(source.read(), force_keyframe=i == 3)
                    if i in (0, 3):
                        types = [nal[0] & 31 for nal in extract_nal_units(data)]
                        self.assertLess(types.index(7), types.index(8))
                        self.assertLess(types.index(8), types.index(5))
            finally:
                source.close()
                enc.close()
