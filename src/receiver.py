"""Machine B (Récepteur) : Réception RTP, Jitter Buffer, décodage H.264 et rapports RTCP."""

from __future__ import annotations

import argparse
import random
import select
import time

from src.config import RTCP_INTERVAL_SEC, RTP_CLOCK_RATE, RTP_PAYLOAD_TYPE_H264, RTP_PORT
from src.media import H264Decoder, VideoDisplay
from src.metrics import CSVLogger, measurement
from src.network import JitterBuffer, RTPTransport
from src.protocol import (
    H264Depacketizer,
    RTCPSenderReport,
    RTCPSessionStats,
    RTPPacket,
)


def build_arg_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Récepteur vidéo temps réel RTP/RTCP (H.264)")
    p.add_argument("--bind-ip", default="0.0.0.0", help="IP d'écoute locale")
    p.add_argument("--port", type=int, default=RTP_PORT, help="Port UDP RTP (RTCP = port + 1)")
    p.add_argument(
        "--jitter-buffer-ms",
        type=float,
        default=40.0,
        help="Délai max du buffer de gigue (ms)",
    )
    p.add_argument(
        "--headless",
        action="store_true",
        help="Désactive l'affichage OpenCV (utile pour les benchmarks automatisés)",
    )
    p.add_argument("--idle-timeout", type=float, default=0.0, help="Essai : arrêt après inactivité RTP (s)")
    p.add_argument("--duration", type=float, default=0.0, help="Durée max en secondes (0 = infini)")
    p.add_argument(
        "--log-csv",
        default=None,
        help="Chemin du fichier CSV de métriques (défaut: logs/receiver_<ts>.csv)",
    )
    return p


class _Stream:
    """Session unicast unique, établie par le premier paquet vidéo."""

    def __init__(self) -> None:
        self.ssrc: int | None = None
        self.rtp_addr: tuple[str, int] | None = None
        self.rtcp_addr: tuple[str, int] | None = None

    def accept_rtp(self, pkt: RTPPacket, addr: tuple[str, int]) -> bool:
        if pkt.payload_type != RTP_PAYLOAD_TYPE_H264 or not pkt.payload:
            return False
        if self.rtp_addr is None:
            self.ssrc, self.rtp_addr = pkt.ssrc, addr
        return (pkt.ssrc, addr) == (self.ssrc, self.rtp_addr)

    def accept_sr(self, sr: RTCPSenderReport, addr: tuple[str, int]) -> bool:
        if self.rtp_addr is None or sr.ssrc != self.ssrc or addr[0] != self.rtp_addr[0]:
            return False
        if self.rtcp_addr is None:
            self.rtcp_addr = addr
        return addr == self.rtcp_addr


def run_receiver(args: argparse.Namespace) -> None:
    receiver_ssrc = random.randint(1, 0xFFFFFFFF)
    stream = _Stream()

    transport = RTPTransport(
        local_ip=args.bind_ip,
        local_rtp_port=args.port,
        recv_timeout_sec=0.005,
    )
    jitter_buffer = JitterBuffer(max_delay_ms=args.jitter_buffer_ms)
    depacketizer = H264Depacketizer()
    decoder = H264Decoder()
    stats = RTCPSessionStats(clock_rate=RTP_CLOCK_RATE)
    display = None if args.headless else VideoDisplay()

    csv_path = args.log_csv if args.log_csv is not None else f"logs/receiver_{int(time.time())}.csv"
    logger = (
        CSVLogger(
            csv_path,
            [
                "elapsed_s",
                "fps_decoded",
                "interval_s",
                "interval_bytes",
                "latency_count",
                "frames_seen",
                "frames_assembled",
                "kbps_recv",
                "packets_recv",
                "cum_lost",
                "fraction_lost_pct",
                "jitter_ms",
                "jb_reordered",
                "jb_dropped_late",
                "frames_decoded",
                "latency_ms_avg",
                "latency_ms_max",
            ],
        )
        if csv_path
        else None
    )

    print(
        f"[RÉCEPTEUR] SSRC={receiver_ssrc:#010x} | Écoute RTP={args.bind_ip}:{transport.local_rtp_port} "
        f"RTCP={transport.local_rtcp_port} | JitterBuffer={args.jitter_buffer_ms} ms"
    )

    start_time = time.monotonic()
    last_rtcp_time = start_time
    frames_in_interval = 0
    total_frames_decoded = 0
    last_arrival = last_timestamp = None
    seen = assembled = 0
    bytes_in_interval = 0
    lat_sum_ms = 0.0
    lat_max_ms = 0.0
    lat_count = 0
    lat_avg_display = None
    lat_max_display = None

    fps_display = 0.0
    kbps_display = 0.0
    loss_pct_display = None
    jitter_ms_display = None
    cum_lost_display = 0

    try:
        while True:
            now = time.monotonic()
            if args.duration > 0 and (now - start_time) >= args.duration:
                break

            if args.idle_timeout and last_arrival is not None and now - last_arrival >= args.idle_timeout:
                break

            # Attente active sur les deux sockets : un SR ou un paquet RTP est traité dès qu'il
            # arrive (et non après un timeout fixe), ce qui date le SR au plus près (DLSR/RTT).
            readable, _, _ = select.select(
                [transport.rtp_sock, transport.rtcp_sock], [], [], 0.005
            )

            # 1. Réception des Sender Reports (SR) sur le port RTCP
            if transport.rtcp_sock in readable:
                rtcp_pkt = transport.recv_rtcp()
                if rtcp_pkt is not None:
                    raw_rtcp, src_addr = rtcp_pkt
                    received_at = time.monotonic()
                    try:
                        sr = RTCPSenderReport.unpack(raw_rtcp)
                    except ValueError:
                        pass
                    else:
                        if stream.accept_sr(sr, src_addr):
                            stats.record_sr(sr, recv_time=received_at)

            # 2. Réception des paquets RTP disponibles (vidage du buffer socket)
            for _ in range(64):
                if select.select([transport.rtp_sock], [], [], 0)[0] == []:
                    break
                rtp_pkt = transport.recv_rtp()
                if rtp_pkt is None:
                    break
                arrival = time.monotonic()
                raw_rtp, src_addr = rtp_pkt
                try:
                    pkt = RTPPacket.unpack(raw_rtp)
                except ValueError:
                    continue

                if not stream.accept_rtp(pkt, src_addr):
                    continue

                if args.idle_timeout and last_arrival is None:
                    start_time = last_rtcp_time = arrival
                last_arrival = arrival
                bytes_in_interval += len(raw_rtp)
                stats.update_rtp(pkt.sequence_number, pkt.timestamp, arrival_sec=arrival)
                jitter_buffer.push(pkt, now_sec=arrival)

            # 3. Extraction des paquets ordonnés et décodage H.264
            ready_packets = jitter_buffer.pop_ready(now_sec=time.monotonic())
            for pkt in ready_packets:
                if pkt.timestamp != last_timestamp:
                    seen += 1
                    last_timestamp = pkt.timestamp
                annex_b = depacketizer.push_packet(
                    pkt.payload, pkt.marker, pkt.sequence_number, pkt.timestamp
                )
                if annex_b is None:
                    continue

                assembled += 1
                decoded_frames = decoder.decode(annex_b)
                # Latence de bout en bout (capture -> fin de décodage). Horloges émetteur et
                # récepteur supposées synchronisées (même machine, ou NTP/PTP entre A et B).
                capture_unix = stats.capture_unix(pkt.timestamp)
                if decoded_frames and capture_unix is not None:
                    lat_ms = (time.time() - capture_unix) * 1000.0
                    if lat_ms >= 0:
                        lat_sum_ms += lat_ms
                        lat_max_ms = max(lat_max_ms, lat_ms)
                        lat_count += 1
                for frame_bgr in decoded_frames:
                    frames_in_interval += 1
                    total_frames_decoded += 1
                    if display is not None:
                        overlay = [
                            f"FPS: {fps_display:.1f} | Debit: {kbps_display:.0f} kbps",
                            f"Perte: {measurement(loss_pct_display, 'N/A')}% (cumul: {cum_lost_display})",
                            f"Gigue: {measurement(jitter_ms_display, 'N/A')} ms | Reord: {jitter_buffer.packets_reordered}",
                            f"Latence: {measurement(lat_avg_display, 'N/A')} ms (max {measurement(lat_max_display, 'N/A')})",
                        ]
                        if not display.show(frame_bgr, overlay_lines=overlay):
                            return

            # 4. Envoi périodique du Receiver Report (RR) + journalisation CSV
            now = time.monotonic()
            elapsed_interval = now - last_rtcp_time
            if args.idle_timeout and last_arrival is None:
                continue
            if elapsed_interval >= RTCP_INTERVAL_SEC:
                fps_display = frames_in_interval / elapsed_interval
                kbps_display = (bytes_in_interval * 8.0) / (elapsed_interval * 1000.0)
                lat_avg_display = lat_sum_ms / lat_count if lat_count else None
                lat_max_display = lat_max_ms if lat_count else None

                loss_pct_display = jitter_ms_display = None
                if bytes_in_interval and stream.ssrc is not None:
                    rr = stats.build_receiver_report(
                        receiver_ssrc=receiver_ssrc,
                        sender_ssrc=stream.ssrc,
                        now_sec=time.monotonic(),  # instant réel d'envoi du RR (DLSR exact)
                    )
                    loss_pct_display = (rr.fraction_lost / 256.0) * 100.0
                    jitter_ms_display = (rr.jitter / RTP_CLOCK_RATE) * 1000.0
                    cum_lost_display = rr.cumulative_lost

                    if stream.rtcp_addr is not None:
                        transport.send_rtcp(rr.pack(), addr=stream.rtcp_addr)

                if logger is not None:
                    logger.log(
                        {
                            "elapsed_s": f"{now - start_time:.6f}",
                            "interval_s": f"{elapsed_interval:.6f}",
                            "interval_bytes": bytes_in_interval,
                            "latency_count": lat_count,
                            "frames_seen": seen,
                            "frames_assembled": assembled,
                            "fps_decoded": f"{fps_display:.2f}",
                            "kbps_recv": f"{kbps_display:.2f}",
                            "packets_recv": stats.received,
                            "cum_lost": cum_lost_display,
                            "fraction_lost_pct": measurement(loss_pct_display),
                            "jitter_ms": measurement(jitter_ms_display),
                            "jb_reordered": jitter_buffer.packets_reordered,
                            "jb_dropped_late": jitter_buffer.packets_dropped_late,
                            "frames_decoded": total_frames_decoded,
                            "latency_ms_avg": measurement(lat_avg_display),
                            "latency_ms_max": measurement(lat_max_display),
                        }
                    )
                print(
                    f"[t={now - start_time:6.1f}s] FPS={fps_display:4.1f} | "
                    f"Débit={kbps_display:6.1f} kbps | Pkts={stats.received} | "
                    f"Perte={measurement(loss_pct_display, 'N/A')}% (cum={cum_lost_display}) | "
                    f"Gigue={measurement(jitter_ms_display, 'N/A')}ms | Latence={measurement(lat_avg_display, 'N/A')}ms"
                )
                lat_sum_ms = 0.0
                lat_max_ms = 0.0
                lat_count = 0
                frames_in_interval = 0
                bytes_in_interval = 0
                last_rtcp_time = now

    except KeyboardInterrupt:
        print("\n[RÉCEPTEUR] Arrêt demandé par l'utilisateur.")
    finally:
        if logger is not None:
            logger.close()
        if display is not None:
            display.close()
        decoder.close()
        transport.close()


def main() -> None:
    args = build_arg_parser().parse_args()
    run_receiver(args)


if __name__ == "__main__":
    main()
