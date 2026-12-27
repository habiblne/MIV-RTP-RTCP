"""Campagnes RTP/RTCP locales, appariées par graine, sur une mire à 30 Hz."""

import argparse
import csv
import math
import statistics
import subprocess
import sys
import time
from dataclasses import dataclass, replace
from pathlib import Path

from src.analyze import _read_csv, plot_campaign_summary, plot_session
from src.config import VIDEO_FPS
from src.metrics import experiment_dir


@dataclass(frozen=True)
class Scenario:
    name: str
    bitrate: int = 800_000
    gop: int = 30
    loss: float = 0.0
    jitter_ms: float = 0.0
    adapt_rtcp: bool = False


_loss = Scenario("loss5_no_adapt", loss=0.05)
DEFAULT_SCENARIOS = [
    *(Scenario(f"gop{g}_clean", gop=g) for g in (10, 30, 90)),
    _loss,
    replace(_loss, name="loss5_adapt_rtcp", adapt_rtcp=True),
]
BY_NAME = {sc.name: sc for sc in DEFAULT_SCENARIOS}


def _optional_mean(rows, key, weight=None):
    pairs = []
    for row in rows:
        value = row.get(key)
        w = row.get(weight) if weight else 1
        if value is not None and math.isfinite(value) and value >= 0 and w and math.isfinite(w) and w > 0:
            pairs.append((value, w))
    return sum(v * w for v, w in pairs) / sum(w for _, w in pairs) if pairs else None


def _validate(rows, fields):
    previous = 0
    if not rows:
        raise ValueError("Journal vide")
    for row in rows:
        if any(k not in row or not math.isfinite(row[k]) or row[k] < 0 for k in fields):
            raise ValueError(f"Compteurs manquants ou invalides : {row}")
        if row["elapsed_s"] <= previous:
            raise ValueError("Horodatage non croissant")
        previous = row["elapsed_s"]


def summarize(tx, rx, frames, warmup):
    _validate(tx, ("elapsed_s", "frames_input", "packets_sent", "sim_dropped", "bitrate_bps"))
    _validate(rx, ("elapsed_s", "interval_s", "interval_bytes", "frames_decoded",
                   "packets_recv", "frames_seen", "frames_assembled"))
    final = tx[-1]
    end = final["elapsed_s"] + 1 / VIDEO_FPS
    if (final["frames_input"] != frames or not rx[-1]["packets_recv"]
            or rx[-1]["elapsed_s"] < final["elapsed_s"] - 0.1):
        raise ValueError("Essai incomplet")
    # Intervalles entiers après amorçage, sans la queue d'inactivité du récepteur.
    steady = []
    prev = {"frames_decoded": 0, "packets_recv": 0, "cum_lost": 0, "elapsed_s": 0}
    for row in rx:
        if row["elapsed_s"] > end:
            break
        if row["interval_s"] <= 0 or abs(row["elapsed_s"] - prev["elapsed_s"] - row["interval_s"]) > 1e-4:
            raise ValueError("Intervalle manquant")
        if any(row[k] < prev[k] for k in ("packets_recv", "frames_decoded")):
            raise ValueError("Compteurs non croissants")
        if prev["elapsed_s"] >= warmup:
            steady.append(row)
            if len(steady) == 1:
                base = prev
        prev = row
    if not steady:
        raise ValueError("Aucun intervalle complet après amorçage")
    last = steady[-1]
    seconds = sum(r["interval_s"] for r in steady)
    received = last["packets_recv"] - base["packets_recv"]
    lost = last.get("cum_lost", math.nan) - base.get("cum_lost", math.nan)
    decoded = last["frames_decoded"] - base["frames_decoded"]
    feedback = [r for r in tx if base["elapsed_s"] < r["elapsed_s"] <= last["elapsed_s"]]
    valid_loss = math.isfinite(lost) and lost >= 0 and lost + received > 0
    return dict(
        measured_s=seconds, avg_fps_decoded=decoded / seconds,
        avg_kbps_recv=sum(r["interval_bytes"] for r in steady) * 8 / seconds / 1000,
        avg_loss_pct=100 * lost / (lost + received) if valid_loss else None,
        avg_jitter_ms=_optional_mean(steady, "jitter_ms", "interval_s"),
        avg_latency_ms=_optional_mean(steady, "latency_ms_avg", "latency_count"),
        avg_rtt_ms=_optional_mean(feedback, "rtt_ms"),
        max_latency_ms=max((v for r in steady if (v := r.get("latency_ms_max")) is not None
                            and r.get("latency_count", 0) > 0 and math.isfinite(v) and v >= 0), default=None),
        final_target_bps=final["bitrate_bps"], packets_generated=final["packets_sent"],
        sim_dropped=final["sim_dropped"], frames_seen=rx[-1]["frames_seen"],
        frames_assembled=rx[-1]["frames_assembled"], frames_decoded=rx[-1]["frames_decoded"],
    )


def _launch(folder, sc, port, frames, seed):
    folder.mkdir()  # Exclusif, aucun ancien CSV ne peut être repris.
    rx_csv, tx_csv = folder / "rx.csv", folder / "tx.csv"
    common = ["--port", str(port)]
    rx = [sys.executable, "-B", "-m", "src.receiver", *common, "--headless",
          "--bind-ip", "127.0.0.1", "--idle-timeout", "1.5", "--log-csv", str(rx_csv)]
    tx = [sys.executable, "-B", "-m", "src.sender", *common, "--dest-ip", "127.0.0.1",
          "--source", "synthetic", "--frames", str(frames), "--bitrate", str(sc.bitrate),
          "--gop", str(sc.gop), "--loss", str(sc.loss), "--jitter-ms", str(sc.jitter_ms),
          "--seed", str(seed), "--log-csv", str(tx_csv)]
    if sc.adapt_rtcp:
        tx.append("--adapt-rtcp")
    with (folder / "process.log").open("x", encoding="utf-8") as log:
        children = []
        try:
            receiver = subprocess.Popen(rx, stdout=log, stderr=subprocess.STDOUT)
            children.append(receiver)
            deadline = time.monotonic() + 20
            # Le logger écrit l'en-tête après bind et ouverture du décodeur.
            while not (rx_csv.exists() and rx_csv.stat().st_size):
                if receiver.poll() is not None or time.monotonic() > deadline:
                    raise RuntimeError(f"Récepteur indisponible : {folder}")
                time.sleep(0.02)
            sender = subprocess.Popen(tx, stdout=log, stderr=subprocess.STDOUT)
            children.append(sender)
            deadline = time.monotonic() + 20 + 2 * frames / VIDEO_FPS
            while True:
                tx_status, rx_status = sender.poll(), receiver.poll()
                if tx_status or rx_status or (rx_status == 0 and tx_status is None):
                    raise RuntimeError(f"Échec TX={tx_status}, RX={rx_status} : {folder}")
                if tx_status == rx_status == 0:
                    break
                if time.monotonic() > deadline:
                    raise TimeoutError(f"Délai dépassé : {folder}")
                time.sleep(0.05)
        finally:
            for child in children:
                if child.poll() is None:
                    child.kill()
                child.wait()
    return _read_csv(tx_csv), _read_csv(rx_csv)


def _write(path, rows):
    with path.open("x", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)


def aggregate(trials):
    summary = []
    for name in dict.fromkeys(t["scenario"] for t in trials):
        group = [t for t in trials if t["scenario"] == name]
        row = dict(scenario=name, trials=len(group))
        for key in group[0]:
            if key.startswith("avg_"):
                vals = [t[key] for t in group if t[key] is not None and math.isfinite(t[key])]
                row[key] = statistics.mean(vals) if vals else None
                row[key + "_sd"] = statistics.stdev(vals) if len(vals) > 1 else None
                row[key + "_n"] = len(vals)
        summary.append(row)
    return summary


def run_campaign(duration_sec=6.0, base_port=5010, *, seeds=(42,), warmup=1.0,
                 scenarios=DEFAULT_SCENARIOS, out_dir=Path("logs/experiments"), plots=True):
    if not (math.isfinite(duration_sec) and 0 <= warmup < duration_sec - 1):
        raise ValueError("Durée insuffisante après amorçage")
    if not seeds or len(set(seeds)) != len(seeds) or not scenarios or len(set(scenarios)) != len(scenarios):
        raise ValueError("Choisir des graines distinctes et au moins un scénario")
    folder = experiment_dir(out_dir, "localhost")
    print(f"Localhost : {folder}", flush=True)
    frames = round(duration_sec * VIDEO_FPS)
    rows = []
    for trial, seed in enumerate(seeds, 1):
        # Alterner l'ordre pour limiter les effets de chauffe.
        for sc in (scenarios if trial % 2 else reversed(scenarios)):
            port = base_port + 2 * len(rows)
            run = folder / f"{trial:02d}_{sc.name}"
            tx, rx = _launch(run, sc, port, frames, seed)
            result = dict(scenario=sc.name, trial=trial, seed=seed, frames=frames, fps=VIDEO_FPS,
                          warmup_s=warmup, gop=sc.gop, bitrate_bps=sc.bitrate, loss_cfg_pct=sc.loss*100,
                          jitter_cfg_ms=sc.jitter_ms, adapt_rtcp=sc.adapt_rtcp, port=port,
                          **summarize(tx, rx, frames, warmup))
            rows.append(result)
            print(run.name, result["avg_fps_decoded"], "FPS", flush=True)
            if plots:
                plot_session(run / "tx.csv", run / "rx.csv", run / "session.png", run.name)
    _write(folder / "trials.csv", rows)
    _write(folder / "summary.csv", aggregate(rows))
    if plots:
        plot_campaign_summary(folder / "summary.csv", folder / "comparison.png")
    return folder


def main():
    p = argparse.ArgumentParser(description="Essais RTP/RTCP sur localhost")
    p.add_argument("--duration", type=float, default=6, help="Durée nominale en secondes")
    p.add_argument("--warmup", type=float, default=1)
    p.add_argument("--base-port", type=int, default=5010)
    p.add_argument("--seeds", nargs="+", type=int, default=[42], help="Une graine distincte par répétition")
    p.add_argument("--scenarios", nargs="+", choices=BY_NAME, default=list(BY_NAME))
    p.add_argument("--out-dir", type=Path, default=Path("logs/experiments"))
    p.add_argument("--no-plots", action="store_true")
    args = p.parse_args()
    run_campaign(args.duration, args.base_port, seeds=args.seeds, warmup=args.warmup,
                 scenarios=[BY_NAME[name] for name in args.scenarios],
                 out_dir=args.out_dir, plots=not args.no_plots)


if __name__ == "__main__":
    main()
