"""Machine B (Récepteur) : Réception RTP, Jitter Buffer, décodage H.264 et rapports RTCP."""

from __future__ import annotations

import argparse
import random
import select
import time

from src.config import RTCP_INTERVAL_SEC, RTP_CLOCK_RATE, RTP_PORT
from src.media import H264Decoder, VideoDisplay
from src.metrics import CSVLogger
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
    p.add_argument("--duration", type=float, default=0.0, help="Durée max en secondes (0 = infini)")
    p.add_argument(
        "--log-csv",
        default=None,
        help="Chemin du fichier CSV de métriques (défaut: logs/receiver_<ts>.csv)",
    )
    return p


def run_receiver(args: argparse.Namespace) -> None:
    receiver_ssrc = random.randint(1, 0xFFFFFFFF)
    sender_ssrc = 0
    sender_rtcp_addr: tuple[str, int] | None = None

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
    bytes_in_interval = 0
    lat_sum_ms = 0.0
    lat_max_ms = 0.0
    lat_count = 0
    lat_avg_display = 0.0
    lat_max_display = 0.0

    fps_display = 0.0
    kbps_display = 0.0
    loss_pct_display = 0.0
    jitter_ms_display = 0.0
    cum_lost_display = 0

    try:
        while True:
            now = time.monotonic()
            if args.duration > 0 and (now - start_time) >= args.duration:
                break

            # Attente active sur les deux sockets : un SR ou un paquet RTP est traité dès qu'il
            # arrive (et non après un timeout fixe), ce qui date le SR au plus près (DLSR/RTT).
            readable, _, _ = select.select(
                [transport.rtp_sock, transport.rtcp_sock], [], [], 0.005
            )
            now = time.monotonic()  # relevé après l'attente : horodatage d'arrivée fidèle

            # 1. Réception des Sender Reports (SR) sur le port RTCP
            while transport.rtcp_sock in readable:
                rtcp_pkt = transport.recv_rtcp()
                if rtcp_pkt is None:
                    break
                raw_rtcp, src_addr = rtcp_pkt
                try:
                    sr = RTCPSenderReport.unpack(raw_rtcp)
                except ValueError:
                    continue
                sender_ssrc = sr.ssrc
                sender_rtcp_addr = src_addr
                stats.record_sr(sr, recv_time=time.monotonic())

            # 2. Réception des paquets RTP disponibles (vidage du buffer socket)
            for _ in range(64):
                if select.select([transport.rtp_sock], [], [], 0)[0] == []:
                    break
                rtp_pkt = transport.recv_rtp()
                if rtp_pkt is None:
                    break
                raw_rtp, src_addr = rtp_pkt
                try:
                    pkt = RTPPacket.unpack(raw_rtp)
                except ValueError:
                    continue

                if sender_ssrc == 0:
                    sender_ssrc = pkt.ssrc
                if sender_rtcp_addr is None:
                    sender_rtcp_addr = (src_addr[0], transport.local_rtcp_port)

                bytes_in_interval += len(raw_rtp)
                stats.update_rtp(pkt.sequence_number, pkt.timestamp, arrival_sec=now)
                jitter_buffer.push(pkt, now_sec=now)

            # 3. Extraction des paquets ordonnés et décodage H.264
            ready_packets = jitter_buffer.pop_ready(now_sec=now)
            for pkt in ready_packets:
                annex_b = depacketizer.push_packet(
                    pkt.payload, pkt.marker, pkt.sequence_number
                )
                if annex_b is None:
                    continue

                decoded_frames = decoder.decode(annex_b)
                # Latence de bout en bout (capture -> fin de décodage). Horloges émetteur et
                # récepteur supposées synchronisées (même machine, ou NTP/PTP entre A et B).
                capture_unix = stats.capture_unix(pkt.timestamp)
                if decoded_frames and capture_unix is not None:
                    lat_ms = (time.time() - capture_unix) * 1000.0
                    lat_sum_ms += lat_ms
                    lat_max_ms = max(lat_max_ms, lat_ms)
                    lat_count += 1
                for frame_bgr in decoded_frames:
                    frames_in_interval += 1
                    total_frames_decoded += 1
                    if display is not None:
                        overlay = [
                            f"FPS: {fps_display:.1f} | Debit: {kbps_display:.0f} kbps",
                            f"Perte: {loss_pct_display:.1f}% (cumul: {cum_lost_display})",
                            f"Gigue: {jitter_ms_display:.2f} ms | Reord: {jitter_buffer.packets_reordered}",
                            f"Latence: {lat_avg_display:.1f} ms (max {lat_max_display:.1f})",
                        ]
                        if not display.show(frame_bgr, overlay_lines=overlay):
                            return

            # 4. Envoi périodique du Receiver Report (RR) + journalisation CSV
            elapsed_interval = now - last_rtcp_time
            if elapsed_interval >= RTCP_INTERVAL_SEC:
                fps_display = frames_in_interval / elapsed_interval
                kbps_display = (bytes_in_interval * 8.0) / (elapsed_interval * 1000.0)
                lat_avg_display = lat_sum_ms / lat_count if lat_count else 0.0
                lat_max_display = lat_max_ms

                if stats.initialized and sender_ssrc != 0:
                    rr = stats.build_receiver_report(
                        receiver_ssrc=receiver_ssrc,
                        sender_ssrc=sender_ssrc,
                        now_sec=time.monotonic(),  # instant réel d'envoi du RR (DLSR exact)
                    )
                    loss_pct_display = (rr.fraction_lost / 256.0) * 100.0
                    jitter_ms_display = (rr.jitter / RTP_CLOCK_RATE) * 1000.0
                    cum_lost_display = rr.cumulative_lost

                    if sender_rtcp_addr is not None:
                        transport.send_rtcp(rr.pack(), addr=sender_rtcp_addr)

                if logger is not None:
                    logger.log(
                        {
                            "elapsed_s": f"{now - start_time:.2f}",
                            "fps_decoded": f"{fps_display:.2f}",
                            "kbps_recv": f"{kbps_display:.2f}",
                            "packets_recv": stats.received,
                            "cum_lost": cum_lost_display,
                            "fraction_lost_pct": f"{loss_pct_display:.2f}",
                            "jitter_ms": f"{jitter_ms_display:.2f}",
                            "jb_reordered": jitter_buffer.packets_reordered,
                            "jb_dropped_late": jitter_buffer.packets_dropped_late,
                            "frames_decoded": total_frames_decoded,
                            "latency_ms_avg": f"{lat_avg_display:.2f}",
                            "latency_ms_max": f"{lat_max_display:.2f}",
                        }
                    )
                print(
                    f"[t={now - start_time:6.1f}s] FPS={fps_display:4.1f} | "
                    f"Débit={kbps_display:6.1f} kbps | Pkts={stats.received} | "
                    f"Perte={loss_pct_display:.1f}% (cum={cum_lost_display}) | "
                    f"Gigue={jitter_ms_display:.2f}ms | Latence={lat_avg_display:.1f}ms"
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
