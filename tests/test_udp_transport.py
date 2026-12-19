import unittest

from src.network.udp_transport import (
    NetworkImpairment,
    PacketImpairmentSimulator,
    RTPTransport,
)


class TestUDPTransport(unittest.TestCase):
    def test_impairment_simulator_loss_reproducible(self) -> None:
        cfg = NetworkImpairment(loss_rate=0.25, seed=42)
        sim1 = PacketImpairmentSimulator(cfg)
        sim2 = PacketImpairmentSimulator(cfg)

        seq1 = [sim1.should_drop() for _ in range(100)]
        seq2 = [sim2.should_drop() for _ in range(100)]
        self.assertEqual(seq1, seq2)
        self.assertGreater(sum(seq1), 10)
        self.assertLess(sum(seq1), 45)

    def test_udp_loopback_rtp_and_rtcp(self) -> None:
        # Utilisation de ports dynamiques pour éviter tout conflit
        receiver = RTPTransport(local_ip="127.0.0.1", local_rtp_port=0, recv_timeout_sec=0.2)
        # On récupère les vrais ports attribués par l'OS
        rx_rtp_port = receiver.local_rtp_port
        rx_rtcp_port = receiver.local_rtcp_port

        sender = RTPTransport(
            local_ip="127.0.0.1",
            remote_ip="127.0.0.1",
            remote_rtp_port=rx_rtp_port,
            recv_timeout_sec=0.2,
        )
        try:
            sent = sender.send_rtp(b"rtp-payload-test")
            self.assertTrue(sent)
            res = receiver.recv_rtp()
            self.assertIsNotNone(res)
            assert res is not None
            self.assertEqual(res[0], b"rtp-payload-test")

            # Test RTCP dans le sens retour B -> A
            receiver.send_rtcp(b"rtcp-rr-test", addr=("127.0.0.1", sender.local_rtcp_port))
            res_rtcp = sender.recv_rtcp()
            self.assertIsNotNone(res_rtcp)
            assert res_rtcp is not None
            self.assertEqual(res_rtcp[0], b"rtcp-rr-test")
            self.assertEqual(rx_rtcp_port, receiver.local_rtcp_port)
        finally:
            sender.close()
            receiver.close()


if __name__ == "__main__":
    unittest.main()
