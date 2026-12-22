import unittest

from src.protocol.rtcp import (
    RTCPReceiverReport,
    RTCPSenderReport,
    RTCPSessionStats,
    compute_rtt_ms,
    ntp_compact_32,
    unix_to_ntp,
)


class TestRTCP(unittest.TestCase):
    def test_sender_report_roundtrip(self) -> None:
        msw, lsw = unix_to_ntp(1_700_000_000.5)
        sr = RTCPSenderReport(
            ssrc=0x11223344,
            ntp_msw=msw,
            ntp_lsw=lsw,
            rtp_timestamp=270_000,
            packet_count=150,
            octet_count=180_000,
        )
        raw = sr.pack()
        self.assertEqual(len(raw), 28)
        self.assertEqual(RTCPSenderReport.unpack(raw), sr)

    def test_receiver_report_roundtrip_including_negative_cum_lost(self) -> None:
        rr = RTCPReceiverReport(
            ssrc=0x55667788,
            source_ssrc=0x11223344,
            fraction_lost=32,
            cumulative_lost=-2,  # Cas possible avec doublons réseau (24 bits signés)
            ext_highest_seq=(1 << 16) | 42,
            jitter=120,
            lsr=0xAABBCCDD,
            dlsr=65536,
        )
        raw = rr.pack()
        self.assertEqual(len(raw), 32)
        self.assertEqual(RTCPReceiverReport.unpack(raw), rr)

    def test_session_stats_loss_jitter_and_rtt(self) -> None:
        stats = RTCPSessionStats(clock_rate=90_000)

        # Simulation de 4 paquets envoyés (seq 100..103) avec perte du 102
        stats.update_rtp(100, 0, arrival_sec=10.000)
        stats.update_rtp(101, 3000, arrival_sec=10.035)  # +2 ms de retard
        stats.update_rtp(103, 9000, arrival_sec=10.100)  # seq 102 perdu

        t_sr_send = 1_700_000_000.0
        msw, lsw = unix_to_ntp(t_sr_send)
        sr = RTCPSenderReport(
            ssrc=1, ntp_msw=msw, ntp_lsw=lsw, rtp_timestamp=9000, packet_count=3, octet_count=3000
        )
        stats.record_sr(sr, recv_time=10.110)  # 10 ms plus tard

        rr = stats.build_receiver_report(receiver_ssrc=2, sender_ssrc=1, now_sec=10.210)
        self.assertEqual(rr.cumulative_lost, 1)
        self.assertEqual(rr.fraction_lost, 64)  # 1/4 = 0.25 -> 64/256
        self.assertGreater(rr.jitter, 0)
        self.assertEqual(rr.lsr, ntp_compact_32(msw, lsw))

        # Si l'émetteur reçoit le RR 120 ms après l'envoi du SR (100 ms DLSR + 20 ms réseau)
        rtt_ms = compute_rtt_ms(rr.lsr, rr.dlsr, now_unix=t_sr_send + 0.120)
        self.assertAlmostEqual(rtt_ms, 20.0, delta=0.5)


if __name__ == "__main__":
    unittest.main()


class TestCaptureTime(unittest.TestCase):
    def test_capture_unix_from_sender_report(self) -> None:
        from src.protocol.rtcp import ntp_to_unix

        msw, lsw = unix_to_ntp(1_700_000_000.25)
        self.assertAlmostEqual(ntp_to_unix(msw, lsw), 1_700_000_000.25, places=6)

        stats = RTCPSessionStats(clock_rate=90_000)
        self.assertIsNone(stats.capture_unix(1000))
        sr = RTCPSenderReport(1, msw, lsw, rtp_timestamp=0xFFFFFF00, packet_count=0, octet_count=0)
        stats.record_sr(sr, recv_time=0.0)
        # 0.1 s plus tard (9000 ticks), avec passage du compteur 32 bits
        ts = (0xFFFFFF00 + 9000) & 0xFFFFFFFF
        self.assertAlmostEqual(stats.capture_unix(ts), 1_700_000_000.35, places=5)
        # timestamp antérieur au SR
        self.assertAlmostEqual(stats.capture_unix(0xFFFFFF00 - 90_000), 1_699_999_999.25, places=5)


class TestMonotonicRTT(unittest.TestCase):
    def test_rtt_subtracts_receiver_hold_time(self) -> None:
        from src.protocol.rtcp import rtt_from_monotonic

        # SR envoyé à t=100,000 ; RR reçu à t=100,060 ; le récepteur l'a gardé 50 ms
        dlsr = int(0.050 * 65536)
        self.assertAlmostEqual(rtt_from_monotonic(100.000, 100.060, dlsr), 10.0, places=1)

    def test_rtt_is_independent_of_remote_clock_offset(self) -> None:
        from src.protocol.rtcp import rtt_from_monotonic

        # DLSR est une durée : un décalage d'horloge de l'autre machine ne change rien
        dlsr = int(0.020 * 65536)
        self.assertAlmostEqual(
            rtt_from_monotonic(5.0, 5.030, dlsr), rtt_from_monotonic(1e6, 1e6 + 0.030, dlsr), places=3
        )

    def test_rtt_never_negative(self) -> None:
        from src.protocol.rtcp import rtt_from_monotonic

        self.assertEqual(rtt_from_monotonic(1.0, 1.001, int(0.5 * 65536)), 0.0)
