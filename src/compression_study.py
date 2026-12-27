"""Étude de compression hors ligne : MJPEG vs MPEG-2 vs H.264 (GOP, images I/P/B).

Pour chaque configuration, la même séquence est encodée puis décodée, et on mesure :
débit réel, qualité (PSNR, SSIM), taille moyenne des images I/P/B, temps d'encodage et
délai algorithmique de l'encodeur (images à attendre avant d'émettre : nul sans B-frames).

Pourquoi hors ligne : les B-frames imposent un réordonnancement (ordre de codage != ordre
d'affichage) et retardent la sortie de l'encodeur, ce qui est incompatible avec le
pipeline temps réel (voir la colonne ``enc_delay_ms``). On les étudie donc ici pour
justifier le choix « H.264 sans B-frames » du système.
"""

from __future__ import annotations

import argparse
import csv
import time
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

import av
import cv2
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

from src.metrics import experiment_dir


@dataclass(slots=True)
class CodecCfg:
    name: str          # étiquette
    codec: str         # nom libavcodec
    gop: int
    bframes: int = 0
    bitrate: int = 800_000
    pix_fmt: str = "yuv420p"
    options: dict | None = None


def default_configs(bitrate: int) -> list[CodecCfg]:
    x264 = {"preset": "ultrafast", "tune": "zerolatency", "profile": "baseline"}
    # Sans tune zerolatency : B-frames possibles. rc-lookahead=0 isole le délai dû aux B-frames
    x264vf = {"preset": "veryfast", "profile": "main", "rc-lookahead": "0"}
    x264med = {"preset": "medium", "profile": "main"}  # lookahead par défaut (40 images)
    return [
        CodecCfg("MJPEG (intra)", "mjpeg", 1, 0, bitrate, "yuvj420p"),
        CodecCfg("MPEG-2 GOP12 B0", "mpeg2video", 12, 0, bitrate),
        CodecCfg("MPEG-2 GOP12 B2", "mpeg2video", 12, 2, bitrate),
        CodecCfg("H.264 GOP10 B0", "libx264", 10, 0, bitrate, options=x264),
        CodecCfg("H.264 GOP30 B0", "libx264", 30, 0, bitrate, options=x264),
        CodecCfg("H.264 GOP90 B0", "libx264", 90, 0, bitrate, options=x264),
        CodecCfg("H.264 GOP30 B0 veryfast", "libx264", 30, 0, bitrate, options=x264vf),
        CodecCfg("H.264 GOP30 B2 veryfast", "libx264", 30, 2, bitrate, options=x264vf),
        CodecCfg("H.264 GOP30 B2 medium", "libx264", 30, 2, bitrate, options=x264med),
    ]


# ----------------------------------------------------------------------------- source
def synthetic_clip(n: int, w: int = 640, h: int = 480, seed: int = 1) -> list[np.ndarray]:
    """Séquence texturée avec panoramique, objets mobiles et bruit capteur léger.

    Plus réaliste que la mire du sender (qui est presque uniforme et se compresse trop bien).
    """
    rng = np.random.default_rng(seed)
    big = cv2.GaussianBlur(rng.integers(0, 255, (h + 80, w + 240, 3), dtype=np.uint8), (0, 0), 7)
    big = cv2.addWeighted(big, 1.6, np.full_like(big, 40), 1.0, -40)
    frames = []
    for i in range(n):
        x = int(i * 2.5) % 200
        y = int(30 + 25 * np.sin(i * 0.05))
        f = big[y : y + h, x : x + w].copy()
        cx = int(100 + (i * 7) % max(1, w - 200))
        cv2.circle(f, (cx, 150 + int(60 * np.sin(i * 0.12))), 45, (30, 200, 255), -1)
        cv2.rectangle(f, (w - 90 - (i * 3) % 300, 300), (w - 10 - (i * 3) % 300, 380), (240, 60, 60), -1)
        noise = rng.normal(0, 1.0, f.shape)
        frames.append(np.clip(f + noise, 0, 255).astype(np.uint8))
    return frames


def load_clip(source: str, n: int, w: int, h: int) -> list[np.ndarray]:
    if source == "synthetic":
        return synthetic_clip(n, w, h)
    cap = cv2.VideoCapture(source)
    if not cap.isOpened():
        raise RuntimeError(f"Impossible d'ouvrir {source!r}")
    frames = []
    while len(frames) < n:
        ok, f = cap.read()
        if not ok:
            break
        frames.append(cv2.resize(f, (w, h)))
    cap.release()
    return frames


# ----------------------------------------------------------------------------- métriques
def psnr(a: np.ndarray, b: np.ndarray) -> float:
    mse = np.mean((a.astype(np.float64) - b.astype(np.float64)) ** 2)
    return 99.0 if mse < 1e-10 else float(10.0 * np.log10(255.0**2 / mse))


def ssim(a: np.ndarray, b: np.ndarray) -> float:
    """SSIM (Wang et al. 2004), fenêtre gaussienne 11x11 sigma 1,5, sur la luminance."""
    x = cv2.cvtColor(a, cv2.COLOR_BGR2GRAY).astype(np.float64)
    y = cv2.cvtColor(b, cv2.COLOR_BGR2GRAY).astype(np.float64)
    c1, c2 = (0.01 * 255) ** 2, (0.03 * 255) ** 2

    def blur(z):
        return cv2.GaussianBlur(z, (11, 11), 1.5)

    mx, my = blur(x), blur(y)
    sxx, syy, sxy = blur(x * x) - mx * mx, blur(y * y) - my * my, blur(x * y) - mx * my
    m = ((2 * mx * my + c1) * (2 * sxy + c2)) / ((mx * mx + my * my + c1) * (sxx + syy + c2))
    return float(m.mean())


# ----------------------------------------------------------------------------- codage
_PICT = {1: "I", 2: "P", 3: "B"}  # enum AVPictureType de libavutil


def _mjpeg_quant_for_bitrate(cfg: CodecCfg, frames: list[np.ndarray], fps: int) -> int:
    """MJPEG n'a pas de vrai contrôle de débit : on cherche le pas de quantification (2..31)
    dont le débit est le plus proche de la cible (le débit décroît avec le pas)."""
    h, w = frames[0].shape[:2]
    best_q, best_err = 31, float("inf")
    for q in range(2, 32):
        enc = av.CodecContext.create("mjpeg", "w")
        enc.width, enc.height, enc.pix_fmt = w, h, cfg.pix_fmt
        enc.time_base, enc.framerate = Fraction(1, fps), Fraction(fps, 1)
        enc.qmin = enc.qmax = q
        enc.bit_rate = cfg.bitrate
        enc.open()
        total = 0
        for i, bgr in enumerate(frames[:20]):
            vf = av.VideoFrame.from_ndarray(bgr, format="bgr24").reformat(format=cfg.pix_fmt)
            vf.pts = i
            total += sum(p.size for p in enc.encode(vf))
        bps = total * 8 * fps / min(len(frames), 20)
        if abs(bps - cfg.bitrate) < best_err:
            best_q, best_err = q, abs(bps - cfg.bitrate)
    return best_q


def run_config(cfg: CodecCfg, frames: list[np.ndarray], fps: int) -> dict:
    if not frames or fps <= 0:
        raise ValueError("Séquence vide ou cadence invalide")
    h, w = frames[0].shape[:2]
    enc = av.CodecContext.create(cfg.codec, "w")
    enc.width, enc.height, enc.pix_fmt = w, h, cfg.pix_fmt
    enc.time_base, enc.framerate = Fraction(1, fps), Fraction(fps, 1)
    enc.bit_rate = cfg.bitrate
    enc.gop_size = cfg.gop
    enc.max_b_frames = cfg.bframes
    if cfg.codec != "mjpeg":
        enc.max_bit_rate = cfg.bitrate
        enc.rc_buffer_size = max(1, cfg.bitrate // 2)
    else:
        enc.qmin = enc.qmax = _mjpeg_quant_for_bitrate(cfg, frames, fps)
    enc.options = dict(cfg.options or {})
    enc.open()

    packets: list[tuple[int, int, bool]] = []  # (pts, taille, is_key) en ordre de codage
    first_output = None
    raw_pkts = []
    t_enc = 0.0
    for i, bgr in enumerate(frames):
        vf = av.VideoFrame.from_ndarray(bgr, format="bgr24").reformat(format=cfg.pix_fmt)
        vf.pts = i
        t0 = time.perf_counter()
        out = enc.encode(vf)
        t_enc += time.perf_counter() - t0
        if out and not raw_pkts:
            first_output = i
        for p in out:
            packets.append((p.pts, p.size, bool(p.is_keyframe)))
            raw_pkts.append(p)
    t0 = time.perf_counter()
    for p in enc.encode(None):
        packets.append((p.pts, p.size, bool(p.is_keyframe)))
        raw_pkts.append(p)
    t_enc += time.perf_counter() - t0

    dec = av.CodecContext.create({"libx264": "h264", "libx265": "hevc"}.get(cfg.codec, cfg.codec), "r")
    dec.open()
    decoded: dict[int, tuple[np.ndarray, str]] = {}
    for p in raw_pkts:
        for f in dec.decode(p):
            decoded[f.pts] = (f.to_ndarray(format="bgr24"), _PICT.get(int(f.pict_type), "?"))
    for f in dec.decode(None):
        decoded[f.pts] = (f.to_ndarray(format="bgr24"), _PICT.get(int(f.pict_type), "?"))

    if set(decoded) != set(range(len(frames))):
        raise ValueError("Images décodées manquantes ou PTS invalides")
    sizes_by_type: dict[str, list[int]] = {"I": [], "P": [], "B": []}
    size_by_pts = {pts: size for pts, size, _ in packets}
    psnrs, ssims = [], []
    per_frame = []
    for i, orig in enumerate(frames):
        img, ptype = decoded[i]
        ptype = ptype if ptype in sizes_by_type else ("I" if cfg.gop == 1 else "P")
        if cfg.codec == "mjpeg":
            ptype = "I"
        sz = size_by_pts.get(i, 0)
        sizes_by_type[ptype].append(sz)
        psnrs.append(psnr(orig, img))
        ssims.append(ssim(orig, img))
        per_frame.append((i, ptype, sz))

    total_bytes = sum(sz for _, sz, _ in packets)
    duration = len(frames) / fps
    avg = lambda v: float(np.mean(v)) if v else 0.0
    return {
        "config": cfg.name,
        "codec": cfg.codec,
        "gop": cfg.gop,
        "bframes": cfg.bframes,
        "target_kbps": cfg.bitrate / 1000,
        "real_kbps": total_bytes * 8 / duration / 1000,
        "psnr_db": avg(psnrs),
        "ssim": avg(ssims),
        "avg_I_bytes": avg(sizes_by_type["I"]),
        "avg_P_bytes": avg(sizes_by_type["P"]),
        "avg_B_bytes": avg(sizes_by_type["B"]),
        "n_I": len(sizes_by_type["I"]),
        "n_P": len(sizes_by_type["P"]),
        "n_B": len(sizes_by_type["B"]),
        "enc_ms_per_frame": t_enc / len(frames) * 1000,
        "enc_delay_ms": None if first_output is None else first_output / fps * 1000,
        "_per_frame": per_frame,
    }


# ----------------------------------------------------------------------------- sorties
def write_csv(rows: list[dict], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    keys = [k for k in rows[0] if not k.startswith("_")]
    with path.open("w", newline="", encoding="utf-8") as f:
        wr = csv.DictWriter(f, fieldnames=keys)
        wr.writeheader()
        for r in rows:
            wr.writerow({k: (f"{v:.3f}" if isinstance(v, float) else v) for k, v in r.items() if k in keys})


def plot_summary(rows: list[dict], out: Path) -> None:
    labels = [r["config"] for r in rows]
    x = np.arange(len(rows))
    fig, ax = plt.subplots(1, 4, figsize=(17, 4.6))
    for a, key, title, col in [
        (ax[0], "real_kbps", "Débit réel (kbps)", "#1f77b4"),
        (ax[1], "psnr_db", "PSNR moyen (dB)", "#2ca02c"),
        (ax[2], "ssim", "SSIM moyen", "#9467bd"),
        (ax[3], "enc_delay_ms", "Délai algorithmique encodeur (ms)", "#d62728"),
    ]:
        vals = [r[key] if r[key] is not None else np.nan for r in rows]
        a.bar(x, vals, color=col)
        if key in ("psnr_db", "ssim"):  # axe tronqué : sinon les écarts sont invisibles
            span = max(vals) - min(vals)
            a.set_ylim(min(vals) - 0.5 * span - 1e-3, max(vals) + 0.2 * span + 1e-3)
            a.set_xlabel("(axe vertical tronqué)", fontsize=7)
        a.set_title(title)
        a.set_xticks(x)
        a.set_xticklabels(labels, rotation=35, ha="right", fontsize=8)
        a.grid(True, axis="y", alpha=0.3)
    fig.suptitle("Étude de compression : MJPEG / MPEG-2 / H.264", fontweight="bold")
    fig.tight_layout(rect=(0, 0, 1, 0.94))
    out.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out, dpi=150)
    plt.close(fig)


def plot_frame_sizes(rows: list[dict], out: Path, names: list[str]) -> None:
    colors = {"I": "#d62728", "P": "#1f77b4", "B": "#2ca02c"}
    sel = [r for r in rows if r["config"] in names]
    fig, axes = plt.subplots(len(sel), 1, figsize=(11, 2.6 * len(sel)), sharex=True)
    axes = np.atleast_1d(axes)
    for a, r in zip(axes, sel):
        for t in "IPB":
            pts = [(i, s) for i, ty, s in r["_per_frame"] if ty == t]
            if pts:
                a.bar([i for i, _ in pts], [s / 1000 for _, s in pts], color=colors[t], label=t, width=0.9)
        a.set_ylabel("Taille (ko)")
        a.set_title(r["config"], fontsize=9)
        a.legend(loc="upper right", ncol=3)
        a.grid(True, axis="y", alpha=0.3)
    axes[-1].set_xlabel("Numéro d'image")
    fig.tight_layout()
    out.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out, dpi=150)
    plt.close(fig)


def plot_rd(rd: dict[str, list[tuple[float, float, float]]], out: Path) -> None:
    fig, ax = plt.subplots(1, 2, figsize=(11, 4.4))
    for name, pts in rd.items():
        pts = sorted(pts)
        ax[0].plot([p[0] for p in pts], [p[1] for p in pts], marker="o", label=name)
        ax[1].plot([p[0] for p in pts], [p[2] for p in pts], marker="o", label=name)
    ax[0].set_ylabel("PSNR (dB)")
    ax[1].set_ylabel("SSIM")
    for a in ax:
        a.set_xlabel("Débit réel (kbps)")
        a.grid(True, alpha=0.3)
        a.legend()
    fig.suptitle("Courbes débit-distorsion", fontweight="bold")
    fig.tight_layout(rect=(0, 0, 1, 0.94))
    out.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out, dpi=150)
    plt.close(fig)


def main() -> None:
    p = argparse.ArgumentParser(description="Étude de compression hors ligne (MJPEG/MPEG-2/H.264)")
    p.add_argument("--source", default="synthetic", help="'synthetic' ou chemin d'un fichier vidéo")
    p.add_argument("--frames", type=int, default=150)
    p.add_argument("--width", type=int, default=640)
    p.add_argument("--height", type=int, default=480)
    p.add_argument("--fps", type=int, default=30)
    p.add_argument("--bitrate", type=int, default=800_000)
    p.add_argument("--rd", action="store_true", help="Ajoute le balayage débit-distorsion")
    p.add_argument("--out-dir", type=Path, default=Path("logs/compression"))
    args = p.parse_args()

    frames = load_clip(args.source, args.frames, args.width, args.height)
    print(f"Séquence : {len(frames)} images {args.width}x{args.height}@{args.fps}")
    args.out_dir = experiment_dir(args.out_dir, "compression")
    rows = []
    for cfg in default_configs(args.bitrate):
        r = run_config(cfg, frames, args.fps)
        rows.append(r)
        delay = "N/A (sortie au vidage)" if r["enc_delay_ms"] is None else f"{r['enc_delay_ms']:.0f} ms"
        print(
            f"{r['config']:<18} {r['real_kbps']:7.0f} kbps | PSNR {r['psnr_db']:5.2f} dB | "
            f"SSIM {r['ssim']:.4f} | I/P/B = {r['avg_I_bytes']:.0f}/{r['avg_P_bytes']:.0f}/{r['avg_B_bytes']:.0f} o | "
            f"enc {r['enc_ms_per_frame']:.1f} ms/img | délai {delay}"
        )

    write_csv(rows, args.out_dir / "study.csv")
    plot_summary(rows, args.out_dir / "comparatif_codecs.png")
    plot_frame_sizes(
        rows, args.out_dir / "tailles_images.png",
        ["MJPEG (intra)", "H.264 GOP30 B0", "H.264 GOP30 B2 veryfast", "MPEG-2 GOP12 B2"],
    )

    if args.rd:
        rd: dict[str, list[tuple[float, float, float]]] = {}
        sweep = []
        for br in (300_000, 500_000, 800_000, 1_200_000, 2_000_000, 3_000_000):
            for cfg in (
                CodecCfg("MJPEG", "mjpeg", 1, 0, br, "yuvj420p"),
                CodecCfg("MPEG-2 GOP12", "mpeg2video", 12, 0, br),
                CodecCfg("H.264 GOP30 B0", "libx264", 30, 0, br,
                         options={"preset": "ultrafast", "tune": "zerolatency", "profile": "baseline"}),
            ):
                r = run_config(cfg, frames, args.fps)
                sweep.append(r)
                rd.setdefault(cfg.name, []).append((r["real_kbps"], r["psnr_db"], r["ssim"]))
                print(f"RD {cfg.name:<16} cible {br // 1000:>4} -> {r['real_kbps']:7.0f} kbps, {r['psnr_db']:.2f} dB")
        write_csv(sweep, args.out_dir / "rd.csv")
        plot_rd(rd, args.out_dir / "debit_distorsion.png")
    print(f"Résultats : {args.out_dir}/")


if __name__ == "__main__":
    main()
