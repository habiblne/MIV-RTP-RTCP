"""Génération des graphiques d'évaluation (matplotlib) à partir des journaux CSV."""

from __future__ import annotations

import argparse
import csv
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt


def _read_csv(path: Path) -> list[dict[str, float]]:
    with path.open("r", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        rows: list[dict[str, float]] = []
        for row in reader:
            parsed: dict[str, float] = {}
            for k, v in row.items():
                try:
                    parsed[k] = float(v)
                except (ValueError, TypeError):
                    pass
            rows.append(parsed)
    return rows


def plot_session(
    sender_csv: Path,
    receiver_csv: Path,
    output_path: Path,
    title: str = "Évaluation temps réel RTP/RTCP (H.264)",
) -> Path:
    """Trace les courbes d'une session (débit, FPS, perte, gigue, RTT) en PNG."""
    tx = _read_csv(sender_csv)
    rx = _read_csv(receiver_csv)

    fig, axes = plt.subplots(3, 1, figsize=(10, 9), sharex=True)
    fig.suptitle(title, fontsize=13, fontweight="bold")

    # 1. Débit cible (émetteur) vs Débit reçu (récepteur)
    ax1 = axes[0]
    if tx:
        ax1.plot(
            [r["elapsed_s"] for r in tx],
            [r["bitrate_bps"] / 1000.0 for r in tx],
            label="Bitrate cible encodeur (kbps)",
            color="#1f77b4",
            linewidth=2,
        )
    if rx:
        ax1.plot(
            [r["elapsed_s"] for r in rx],
            [r["kbps_recv"] for r in rx],
            label="Débit reçu RTP (kbps)",
            color="#2ca02c",
            linestyle="--",
            linewidth=1.8,
        )
    ax1.set_ylabel("Débit (kbps)")
    ax1.grid(True, alpha=0.3)
    ax1.legend(loc="upper right")

    # 2. Framerate décodé & Taux de perte
    ax2 = axes[1]
    if rx:
        ax2.plot(
            [r["elapsed_s"] for r in rx],
            [r["fps_decoded"] for r in rx],
            label="FPS décodé (Récepteur)",
            color="#ff7f0e",
            linewidth=2,
        )
    ax2.set_ylabel("FPS décodé", color="#ff7f0e")
    ax2.grid(True, alpha=0.3)

    ax2_loss = ax2.twinx()
    if rx:
        ax2_loss.plot(
            [r["elapsed_s"] for r in rx],
            [r.get("fraction_lost_pct", float("nan")) for r in rx],
            label="Perte RTCP (%)",
            color="#d62728",
            linestyle=":",
            linewidth=2,
        )
    ax2_loss.set_ylabel("Perte (%)", color="#d62728")

    lines1, labels1 = ax2.get_legend_handles_labels()
    lines2, labels2 = ax2_loss.get_legend_handles_labels()
    ax2.legend(lines1 + lines2, labels1 + labels2, loc="upper right")

    # 3. Gigue inter-arrivée & RTT
    ax3 = axes[2]
    if rx:
        ax3.plot(
            [r["elapsed_s"] for r in rx],
            [r.get("jitter_ms", float("nan")) for r in rx],
            label="Gigue RFC 3550 (ms)",
            color="#9467bd",
            linewidth=1.8,
        )
    if rx and any("latency_ms_avg" in r for r in rx):
        ax3.plot(
            [r["elapsed_s"] for r in rx],
            [r.get("latency_ms_avg", float("nan")) for r in rx],
            label="Latence bout en bout (ms)",
            color="#17becf",
            linewidth=1.8,
        )
    if tx:
        ax3.plot(
            [r["elapsed_s"] for r in tx],
            [r.get("rtt_ms", float("nan")) for r in tx],
            label="RTT mesuré via RTCP (ms)",
            color="#8c564b",
            linestyle="-.",
            linewidth=1.8,
        )
    ax3.set_xlabel("Temps écoulé (s)")
    ax3.set_ylabel("Temps (ms)")
    ax3.grid(True, alpha=0.3)
    ax3.legend(loc="upper right")

    output_path.parent.mkdir(parents=True, exist_ok=True)
    fig.tight_layout(rect=(0, 0, 1, 0.96))
    fig.savefig(output_path, dpi=150)
    plt.close(fig)
    return output_path


def plot_campaign_summary(summary_csv: Path, output_path: Path) -> Path:
    """Trace un comparatif multi-scénarios depuis le CSV récapitulatif de campagne."""
    with summary_csv.open("r", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))

    if not rows:
        raise ValueError("Le fichier récapitulatif de campagne est vide")

    labels = [r["scenario"] for r in rows]
    fps_vals = [float(r["avg_fps_decoded"]) for r in rows]
    kbps_vals = [float(r["avg_kbps_recv"]) for r in rows]
    loss_vals = [float(r["avg_loss_pct"] or "nan") for r in rows]

    fig, axes = plt.subplots(1, 3, figsize=(13, 4.5))
    fig.suptitle("Comparatif des scénarios (Compression & Dégradation réseau)", fontweight="bold")

    x = list(range(len(labels)))

    axes[0].bar(x, kbps_vals, color="#1f77b4")
    axes[0].set_title("Débit moyen reçu (kbps)")
    axes[0].set_xticks(x)
    axes[0].set_xticklabels(labels, rotation=25, ha="right", fontsize=8)
    axes[0].grid(True, axis="y", alpha=0.3)

    axes[1].bar(x, fps_vals, color="#2ca02c")
    axes[1].set_title("FPS moyen décodé")
    axes[1].set_xticks(x)
    axes[1].set_xticklabels(labels, rotation=25, ha="right", fontsize=8)
    axes[1].grid(True, axis="y", alpha=0.3)

    axes[2].bar(x, loss_vals, color="#d62728")
    axes[2].set_title("Taux de perte moyen (%)")
    axes[2].set_xticks(x)
    axes[2].set_xticklabels(labels, rotation=25, ha="right", fontsize=8)
    axes[2].grid(True, axis="y", alpha=0.3)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    fig.tight_layout(rect=(0, 0, 1, 0.92))
    fig.savefig(output_path, dpi=150)
    plt.close(fig)
    return output_path


def main() -> None:
    p = argparse.ArgumentParser(description="Génère des graphiques à partir des CSV RTP/RTCP")
    p.add_argument("--sender-csv", type=Path, help="CSV de l'émetteur")
    p.add_argument("--receiver-csv", type=Path, help="CSV du récepteur")
    p.add_argument("--summary-csv", type=Path, help="CSV récapitulatif d'une campagne")
    p.add_argument("--out", type=Path, default=Path("logs/figures/session.png"))
    p.add_argument("--title", default="Évaluation temps réel RTP/RTCP (H.264)")
    args = p.parse_args()

    if args.summary_csv:
        out = plot_campaign_summary(args.summary_csv, args.out)
        print(f"Graphique comparatif généré : {out}")
    elif args.sender_csv and args.receiver_csv:
        out = plot_session(args.sender_csv, args.receiver_csv, args.out, title=args.title)
        print(f"Graphique de session généré : {out}")
    else:
        p.error("Spécifiez (--sender-csv et --receiver-csv) ou --summary-csv")


if __name__ == "__main__":
    main()
