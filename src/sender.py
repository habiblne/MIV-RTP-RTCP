"""Machine A (Émetteur) : Capture, encodage H.264, paquetisation RTP et contrôle RTCP."""

from __future__ import annotations

import argparse
import random
import select
import socket
import time

from src.config import (
    DEFAULT_BITRATE,
    DEFAULT_DEST_IP,
    DEFAULT_GOP_SIZE,
    MAX_RTP_PAYLOAD_SIZE,
    RTCP_INTERVAL_SEC,
    RTP_CLOCK_RATE,
    RTP_PORT,
    VIDEO_FPS,
    VIDEO_HEIGHT,
    VIDEO_WIDTH,
)
from src.media import H264Encoder, H264EncoderConfig, VideoSource
from src.metrics import CSVLogger, RTCPBitrateController, measurement
from src.network import NetworkImpairment, RTPTransport
from src.pacing import FramePacer
from src.protocol import (
    H264Packetizer,
    RTCPReceiverReport,
    RTCPSenderReport,
    RTPPacket,
    ntp_compact_32,
    rtt_from_monotonic,
    unix_to_ntp,
)


def _parse_source(val: str) -> int | str:
    return int(val) if val.isdigit() else val


def build_arg_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Émetteur vidéo temps réel RTP/RTCP (H.264)")
    p.add_argument("--dest-ip", default=DEFAULT_DEST_IP, help="IP du récepteur (Machine B)")
    p.add_argument("--port", type=int, default=RTP_PORT, help="Port UDP RTP (RTCP = port + 1)")
    p.add_argument(
        "--source",
        default="0",
        help="Source vidéo : index webcam (0), chemin fichier, ou 'synthetic'",
    )
    p.add_argument("--width", type=int, default=VIDEO_WIDTH)
    p.add_argument("--height", type=int, default=VIDEO_HEIGHT)
    p.add_argument("--fps", type=int, default=VIDEO_FPS)
    p.add_argument("--bitrate", type=int, default=DEFAULT_BITRATE, help="Débit cible (bps)")
    p.add_argument("--gop", type=int, default=DEFAULT_GOP_SIZE, help="Taille du GOP (images)")
    p.add_argument(
        "--adapt-rtcp",
        action="store_true",
        help="Active l'adaptation dynamique du bitrate et le forçage IDR via RTCP RR",
    )
    p.add_argument("--loss", type=float, default=0.0, help="Taux de perte simulé [0.0..1.0]")
    p.add_argument("--burst", type=float, default=0.0, help="Probabilité de rafale [0.0..1.0]")
    p.add_argument("--delay-ms", type=float, default=0.0, help="Latence fixe simulée (ms)")
    p.add_argument("--jitter-ms", type=float, default=0.0, help="Gigue max simulée (ms)")
    p.add_argument("--seed", type=int, default=None, help="Graine aléatoire pour reproductibilité")
    p.add_argument("--frames", type=int, default=0, help="Nombre fixe d’images pour les essais")
    p.add_argument("--duration", type=float, default=0.0, help="Durée max en secondes (0 = infini)")
    p.add_argument(
        "--log-csv",
        default=None,
        help="Chemin du fichier CSV de métriques (défaut: logs/sender_<ts>.csv)",
    )
    return p


def run_sender(args: argparse.Namespace) -> None:
    ssrc = random.randint(1, 0xFFFFFFFF)
    seq_num = random.randint(0, 0xFFFF)
    rtp_base_ts = random.randint(0, 0xFFFFFFFF)
    t0_mono = time.monotonic()

    def rtp_clock(mono_sec: float) -> int:
        """Horloge média indépendante des corrections de l'heure système."""
        return (rtp_base_ts + int((mono_sec - t0_mono) * RTP_CLOCK_RATE)) & 0xFFFFFFFF

    source = VideoSource(
        source=_parse_source(args.source),
        width=args.width,
        height=args.height,
        fps=args.fps,
    )
    encoder = H264Encoder(
        H264EncoderConfig(
            width=args.width,
            height=args.height,
            fps=args.fps,
            bitrate=args.bitrate,
            gop_size=args.gop,
        )
    )
    packetizer = H264Packetizer(max_payload_size=MAX_RTP_PAYLOAD_SIZE)
    impairment = NetworkImpairment(
        loss_rate=args.loss,
        burst_loss_prob=args.burst,
        base_delay_ms=args.delay_ms,
        jitter_ms=args.jitter_ms,
        seed=args.seed,
    )
    transport = RTPTransport(
        remote_ip=args.dest_ip,
        remote_rtp_port=args.port,
        impairment=impairment,
        recv_timeout_sec=0.001,
    )
    controller = RTCPBitrateController(initial_bitrate=args.bitrate) if args.adapt_rtcp else None

    csv_path = args.log_csv if args.log_csv is not None else f"logs/sender_{int(time.time())}.csv"
    logger = (
        CSVLogger(
            csv_path,
            [
                "elapsed_s",
                "fps",
                "frames_input",
                "bitrate_bps",
                "gop_size",
                "packets_sent",
                "octets_sent",
                "sim_dropped",
                "rr_loss_pct",
                "rr_jitter_ms",
                "rtt_ms",
            ],
        )
        if csv_path
        else None
    )

    print(
        f"[ÉMETTEUR] SSRC={ssrc:#010x} -> {args.dest_ip}:{args.port} "
        f"| {args.width}x{args.height}@{args.fps}fps | bitrate={args.bitrate} bps | GOP={args.gop}"
    )

    start_time = time.monotonic()
    last_rtcp_time = start_time
    frames_in_interval = 0
    frames_input = 0
    packet_count = 0
    octet_count = 0
    pending_force_idr = False

    last_rr_loss_pct = last_rr_jitter_ms = last_rtt_ms = None
    peer = (socket.gethostbyname(args.dest_ip), transport.remote_rtcp_port)
    pacer = FramePacer(args.fps)

    sr_sent_mono: dict[int, float] = {}  # LSR (32 bits NTP centraux) -> instant d'envoi (monotonic)

    def process_rtcp() -> None:
        """Lit tous les RR en attente ; horodate chacun dès sa lecture (monotonic)."""
        nonlocal last_rr_loss_pct, last_rr_jitter_ms, last_rtt_ms, pending_force_idr
        while select.select([transport.rtcp_sock], [], [], 0)[0]:
            rtcp_pkt = transport.recv_rtcp()
            arrival = time.monotonic()
            if rtcp_pkt is None:
                return
            raw_rtcp, addr = rtcp_pkt
            if addr != peer:
                continue
            try:
                rr = RTCPReceiverReport.unpack(raw_rtcp)
            except ValueError:
                continue
            if rr.source_ssrc != ssrc:
                continue

            last_rr_loss_pct = (rr.fraction_lost / 256.0) * 100.0
            last_rr_jitter_ms = (rr.jitter / RTP_CLOCK_RATE) * 1000.0
            # RTT = (arrivée RR - envoi du SR identifié par LSR) - DLSR, tout en monotonic :
            # aucune dépendance aux horloges murales ni à leur synchronisation.
            sent = sr_sent_mono.get(rr.lsr) if rr.lsr != 0 else None
            last_rtt_ms = None
            if sent is not None and arrival - sent >= rr.dlsr / 65536.0:
                last_rtt_ms = rtt_from_monotonic(sent, arrival, rr.dlsr)

            if controller is not None:
                decision = controller.evaluate(rr.fraction_lost)
                if decision.force_keyframe:
                    pending_force_idr = True
                if decision.new_bitrate != encoder.config.bitrate:
                    encoder.update_bitrate(decision.new_bitrate)
                    print(f"[RTCP ADAPT] Nouveau bitrate : {decision.new_bitrate} bps ({decision.reason})")

    try:
        while True:
            loop_start = time.monotonic()
            if args.duration > 0 and (loop_start - start_time) >= args.duration:
                break

            frame = source.read()
            if frame is None:
                break

            if args.frames:
                transport.simulator.begin_frame(frames_input)
            frames_input += 1
            frame_ts = rtp_clock(time.monotonic())  # instant de capture de l'image
            annex_b = encoder.encode_bgr(frame, force_keyframe=pending_force_idr)
            pending_force_idr = False

            if annex_b:
                rtp_payloads = packetizer.packetize_frame(annex_b)
                for payload, marker in rtp_payloads:
                    pkt = RTPPacket(
                        sequence_number=seq_num,
                        timestamp=frame_ts,
                        ssrc=ssrc,
                        payload=payload,
                        marker=marker,
                    )
                    transport.send_rtp(pkt.pack())
                    seq_num = (seq_num + 1) & 0xFFFF
                    packet_count += 1
                    octet_count += len(payload)

            frames_in_interval += 1

            # Réception des Receiver Reports (RR) : drainés ici et, surtout, pendant l'attente
            # de cadencement (pacer.wait) pour dater chaque RR à son arrivée réelle.
            process_rtcp()

            # Envoi périodique du Sender Report (SR) + journalisation CSV
            now = time.monotonic()
            elapsed_interval = now - last_rtcp_time
            final = frames_input == args.frames
            if elapsed_interval >= RTCP_INTERVAL_SEC or final:
                sr_mono = time.monotonic()
                sr_unix = time.time()
                msw, lsw = unix_to_ntp(sr_unix)
                sr = RTCPSenderReport(
                    ssrc=ssrc,
                    ntp_msw=msw,
                    ntp_lsw=lsw,
                    rtp_timestamp=rtp_clock(sr_mono),
                    packet_count=packet_count,
                    octet_count=octet_count,
                )
                sr_bytes = sr.pack()
                sent_at = time.monotonic()
                transport.send_rtcp(sr_bytes)
                sr_sent_mono[ntp_compact_32(msw, lsw)] = sent_at
                if len(sr_sent_mono) > 16:
                    sr_sent_mono.pop(next(iter(sr_sent_mono)))

                fps_real = frames_in_interval / elapsed_interval
                if logger is not None:
                    logger.log(
                        {
                            "elapsed_s": f"{now - start_time:.6f}",
                            "frames_input": frames_input,
                            "fps": f"{fps_real:.2f}",
                            "bitrate_bps": encoder.config.bitrate,
                            "gop_size": encoder.config.gop_size,
                            "packets_sent": packet_count,
                            "octets_sent": octet_count,
                            "sim_dropped": transport.simulator.dropped_count,
                            "rr_loss_pct": measurement(last_rr_loss_pct),
                            "rr_jitter_ms": measurement(last_rr_jitter_ms),
                            "rtt_ms": measurement(last_rtt_ms),
                        }
                    )
                print(
                    f"[t={now - start_time:6.1f}s] FPS={fps_real:4.1f} | "
                    f"Br={encoder.config.bitrate // 1000} kbps | Pkts={packet_count} | "
                    f"Perte(RR)={measurement(last_rr_loss_pct, 'N/A')}% | Gigue={measurement(last_rr_jitter_ms, 'N/A')}ms | RTT={measurement(last_rtt_ms, 'N/A')}ms"
                )
                last_rr_loss_pct = last_rr_jitter_ms = last_rtt_ms = None
                frames_in_interval = 0
                last_rtcp_time = now

            # Cadencement à échéances absolues (pas de dérive cumulative)
            pacer.wait(transport.rtcp_sock, process_rtcp)
            if final:
                break

    except KeyboardInterrupt:
        print("\n[ÉMETTEUR] Arrêt demandé par l'utilisateur.")
    finally:
        if logger is not None:
            logger.close()
        source.close()
        encoder.close()
        transport.close()


def main() -> None:
    args = build_arg_parser().parse_args()
    run_sender(args)


if __name__ == "__main__":
    main()
