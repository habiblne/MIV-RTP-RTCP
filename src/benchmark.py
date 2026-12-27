"""Lanceur automatisé de campagne d'évaluation (Étape 4 : compression & dégradation)."""

from __future__ import annotations

import argparse
import csv
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

from src.metrics import measurement
from src.analyze import _read_csv, plot_campaign_summary, plot_session


@dataclass(slots=True)
class Scenario:
    name: str
    bitrate: int = 800_000
    gop: int = 30
    loss: float = 0.0
    jitter_ms: float = 0.0
    adapt_rtcp: bool = False


DEFAULT_SCENARIOS = [
    Scenario(name="gop10_clean", gop=10, bitrate=800_000, loss=0.0),
    Scenario(name="gop30_clean", gop=30, bitrate=800_000, loss=0.0),
    Scenario(name="gop90_clean", gop=90, bitrate=800_000, loss=0.0),
    Scenario(name="loss5_no_adapt", gop=30, bitrate=800_000, loss=0.05, adapt_rtcp=False),
    Scenario(
        name="loss5_adapt_rtcp",
        gop=30,
        bitrate=800_000,
        loss=0.05,
        jitter_ms=15.0,
        adapt_rtcp=True,
    ),
]


def _mean(values: list[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def _optional_mean(rows: list[dict[str, float]], key: str) -> float | None:
    values = [row[key] for row in rows if key in row]
    return _mean(values) if values else None


def run_campaign(duration_sec: float = 6.0, base_port: int = 5010) -> None:
    campaign_dir = Path("logs/campaign")
    figures_dir = Path("logs/figures")
    campaign_dir.mkdir(parents=True, exist_ok=True)
    figures_dir.mkdir(parents=True, exist_ok=True)

    summary_rows: list[dict[str, str]] = []

    for idx, sc in enumerate(DEFAULT_SCENARIOS):
        port = base_port + idx * 2
        tx_csv = campaign_dir / f"{sc.name}_tx.csv"
        rx_csv = campaign_dir / f"{sc.name}_rx.csv"
        print(f"\n=== Scénario {idx + 1}/{len(DEFAULT_SCENARIOS)} : {sc.name} (port {port}) ===")

        rx_cmd = [
            sys.executable,
            "-m",
            "src.receiver",
            "--bind-ip",
            "127.0.0.1",
            "--port",
            str(port),
            "--headless",
            "--duration",
            str(duration_sec + 1.0),
            "--log-csv",
            str(rx_csv),
        ]
        tx_cmd = [
            sys.executable,
            "-m",
            "src.sender",
            "--dest-ip",
            "127.0.0.1",
            "--port",
            str(port),
            "--source",
            "synthetic",
            "--bitrate",
            str(sc.bitrate),
            "--gop",
            str(sc.gop),
            "--loss",
            str(sc.loss),
            "--jitter-ms",
            str(sc.jitter_ms),
            "--seed",
            "42",
            "--duration",
            str(duration_sec),
            "--log-csv",
            str(tx_csv),
        ]
        if sc.adapt_rtcp:
            tx_cmd.append("--adapt-rtcp")

        rx_proc = subprocess.Popen(rx_cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        time.sleep(0.5)
        try:
            subprocess.run(tx_cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        finally:
            rx_proc.wait(timeout=duration_sec + 5.0)

        plot_session(
            tx_csv,
            rx_csv,
            figures_dir / f"{sc.name}.png",
            title=f"Scénario : {sc.name} (GOP={sc.gop}, loss={sc.loss*100:.0f}%, adapt={sc.adapt_rtcp})",
        )

        rx_data = _read_csv(rx_csv)
        # On ignore éventuellement la 1re seconde d'amorçage si plusieurs lignes existent
        steady = rx_data[1:] if len(rx_data) > 2 else rx_data
        avg_fps = _mean([r["fps_decoded"] for r in steady])
        avg_kbps = _mean([r["kbps_recv"] for r in steady])
        avg_loss = _optional_mean(steady, "fraction_lost_pct")
        avg_jitter = _optional_mean(steady, "jitter_ms")
        avg_latency = _optional_mean(steady, "latency_ms_avg")
        max_latency = max((r["latency_ms_max"] for r in steady if "latency_ms_max" in r), default=None)

        summary_rows.append(
            {
                "scenario": sc.name,
                "gop": str(sc.gop),
                "loss_cfg_pct": f"{sc.loss * 100:.1f}",
                "adapt_rtcp": str(sc.adapt_rtcp),
                "avg_fps_decoded": f"{avg_fps:.2f}",
                "avg_kbps_recv": f"{avg_kbps:.2f}",
                "avg_loss_pct": measurement(avg_loss),
                "avg_jitter_ms": measurement(avg_jitter),
                "avg_latency_ms": measurement(avg_latency),
                "max_latency_ms": measurement(max_latency),
            }
        )
        print(
            f"  -> FPS moyen={avg_fps:.1f} | Débit={avg_kbps:.1f} kbps | "
            f"Perte={measurement(avg_loss, 'N/A')}% | Gigue={avg_jitter:.2f} ms | Latence={measurement(avg_latency, 'N/A')} ms"
        )

    summary_csv = campaign_dir / "summary.csv"
    with summary_csv.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(summary_rows[0].keys()))
        writer.writeheader()
        writer.writerows(summary_rows)

    comp_png = plot_campaign_summary(summary_csv, figures_dir / "comparatif_campagne.png")
    print(f"\nCampagne terminée ! Résumé : {summary_csv} | Graphique : {comp_png}")


def main() -> None:
    p = argparse.ArgumentParser(description="Exécute la campagne d'évaluation RTP/RTCP")
    p.add_argument("--duration", type=float, default=6.0, help="Durée par scénario (s)")
    p.add_argument("--base-port", type=int, default=5010, help="Port UDP de départ")
    args = p.parse_args()
    run_campaign(duration_sec=args.duration, base_port=args.base_port)


if __name__ == "__main__":
    main()
