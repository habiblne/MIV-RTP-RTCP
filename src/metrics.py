"""Journalisation CSV et contrôleur d'adaptation de débit basé sur RTCP."""

from __future__ import annotations

import csv
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any


def experiment_dir(parent: Path, prefix: str) -> Path:
    parent.mkdir(parents=True, exist_ok=True)
    return Path(tempfile.mkdtemp(prefix=prefix + "_", dir=parent))


def measurement(value: float | None, missing: str = "") -> str:
    """Champ CSV vide ou indication à l'écran en l'absence de mesure."""
    return missing if value is None else f"{value:.2f}"


class CSVLogger:
    """Enregistre les métriques temps réel dans un fichier CSV."""

    def __init__(self, filepath: str | Path, fieldnames: list[str]) -> None:
        self.filepath = Path(filepath)
        self.filepath.parent.mkdir(parents=True, exist_ok=True)
        self._file = self.filepath.open("w", newline="", encoding="utf-8")
        self._writer = csv.DictWriter(self._file, fieldnames=fieldnames)
        self._writer.writeheader()
        self._file.flush()

    def log(self, row: dict[str, Any]) -> None:
        """Écrit une ligne de métriques et vide le tampon disque."""
        self._writer.writerow(row)
        self._file.flush()

    def close(self) -> None:
        if not self._file.closed:
            self._file.close()


@dataclass(slots=True)
class AdaptationDecision:
    """Résultat d'une évaluation RTCP pour l'encodeur."""

    new_bitrate: int
    force_keyframe: bool
    reason: str


class RTCPBitrateController:
    """Contrôleur AIMD simple guidé par les Receiver Reports (RR) RTCP.

    - Perte >= ``loss_threshold_pct`` : baisse multiplicative (-25 %) pour désengorger
      le lien, et forçage d'une image IDR si la perte est sévère (>= 5 %).
    - Perte < 0.5 % : hausse additive (+50 kbps) pour retrouver la qualité optimale.
    """

    def __init__(
        self,
        initial_bitrate: int,
        min_bitrate: int = 200_000,
        max_bitrate: int = 2_500_000,
        loss_threshold_pct: float = 2.0,
        severe_loss_pct: float = 5.0,
        cooldown_sec: float = 2.0,
    ) -> None:
        self.current_bitrate = initial_bitrate
        self.min_bitrate = min_bitrate
        self.max_bitrate = max(max_bitrate, initial_bitrate)
        self.loss_threshold_pct = loss_threshold_pct
        self.severe_loss_pct = severe_loss_pct
        self.cooldown_sec = cooldown_sec
        self._last_update = 0.0

    def evaluate(self, fraction_lost_byte: int, now_sec: float | None = None) -> AdaptationDecision:
        """Évalue ``fraction_lost`` (0..255) et propose un nouveau bitrate / IDR."""
        if now_sec is None:
            now_sec = time.monotonic()

        loss_pct = (fraction_lost_byte / 256.0) * 100.0
        force_idr = loss_pct >= self.severe_loss_pct

        if (now_sec - self._last_update) < self.cooldown_sec:
            return AdaptationDecision(self.current_bitrate, force_idr, "cooldown")

        if loss_pct >= self.loss_threshold_pct:
            new_br = max(self.min_bitrate, int(self.current_bitrate * 0.75))
            if new_br != self.current_bitrate:
                self.current_bitrate = new_br
                self._last_update = now_sec
                return AdaptationDecision(new_br, force_idr, f"decrease (loss={loss_pct:.1f}%)")
            return AdaptationDecision(self.current_bitrate, force_idr, "min_bitrate")

        if loss_pct < 0.5 and self.current_bitrate < self.max_bitrate:
            new_br = min(self.max_bitrate, self.current_bitrate + 50_000)
            self.current_bitrate = new_br
            self._last_update = now_sec
            return AdaptationDecision(new_br, False, f"increase (loss={loss_pct:.1f}%)")

        return AdaptationDecision(self.current_bitrate, False, "stable")
