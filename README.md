# Transmission vidéo temps réel RTP/RTCP sur Ethernet (H.264)

Projet du module **Communication Multimédia**.

## Installation

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

## Architecture du projet

```text
PROJET-TP-MULTI/
├── requirements.txt             # Dépendances Python (av, opencv-python, matplotlib, pytest)
├── src/
│   ├── config.py                # Paramètres réseau, RTP/RTCP et codec H.264
│   ├── metrics.py               # Journalisation CSV & contrôleur AIMD RTCP
│   ├── protocol/                # Couche protocole pure (RFC 3550 & RFC 6184)
│   │   ├── rtp.py               # En-tête RTP 12 octets
│   │   ├── h264_packetizer.py   # Parsing Annex B, Single NAL, FU-A & réassemblage
│   │   └── rtcp.py              # Sender Report (SR), Receiver Report (RR), gigue & RTT
│   ├── media/                   # Capture/Affichage (OpenCV) & Codec H.264 (PyAV)
│   ├── network/                 # Transport UDP, Jitter Buffer & simulateur de pertes
│   ├── sender.py                # Machine A : Émetteur
│   └── receiver.py              # Machine B : Récepteur
├── tests/                       # Tests unitaires
└── logs/                        # Journaux CSV et graphiques d'évaluation
```

## Lancement

### 1. Test rapide en local (avec mire synthétique sans webcam)

Terminal 1 (Récepteur) :
```bash
python3 -m src.receiver --port 5004
```

Terminal 2 (Émetteur) :
```bash
python3 -m src.sender --dest-ip 127.0.0.1 --port 5004 --source synthetic --adapt-rtcp
```

### 2. Démonstration sur câble Ethernet (Machine A -> Machine B)

Sur **Machine B (Récepteur)** :
```bash
python3 -m src.receiver --bind-ip 0.0.0.0 --port 5004 --jitter-buffer-ms 40
```

Sur **Machine A (Émetteur)** (remplacer `<IP_B>` par l'IP Ethernet de Machine B) :
```bash
python3 -m src.sender --dest-ip <IP_B> --port 5004 --source 0 --bitrate 800000 --gop 30 --adapt-rtcp
```

### 3. Simulation de dégradation réseau (pour l'évaluation)

Exemple avec 5 % de pertes, 20 ms de gigue et une graine reproductible :
```bash
python3 -m src.sender --dest-ip <IP_B> --source synthetic --loss 0.05 --jitter-ms 20 --seed 42 --adapt-rtcp
```

Les métriques sont enregistrées automatiquement dans `logs/sender_*.csv` et `logs/receiver_*.csv`.

### 4. Campagne d'évaluation et graphiques (pour le rapport)

La campagne se déroule sur **localhost** (127.0.0.1), sans affichage. Elle ne mesure pas la liaison Ethernet. Exemple court pour vérifier une paire sous pertes, depuis la racine du dépôt avec Python 3.13 sous Windows :

```powershell
python -B -m src.benchmark --duration 5 --warmup 1 --seeds 42 43 --scenarios loss5_no_adapt loss5_adapt_rtcp --no-plots
```

Chaque graine déclenche une répétition de chaque scénario sélectionné. L’ordre s’inverse à chaque répétition. Sans `--scenarios`, les cinq conditions sont utilisées. Matrice proposée pour la campagne finale (30 s nominales, 3 s d’amorçage, graines 42 à 46, 640 × 480 à 30 Hz, cible initiale 800 kbit/s, aucune gigue ajoutée) :

| Scénario | GOP | Pertes configurées | Adaptation |
|---|---:|---:|---|
| gop10_clean | 10 | 0 % | non |
| gop30_clean | 30 | 0 % | non |
| gop90_clean | 90 | 0 % | non |
| loss5_no_adapt | 30 | 5 % | non |
| loss5_adapt_rtcp | 30 | 5 % | oui |

Le nombre d’images est fixé à la durée nominale multipliée par 30, arrondie à l’entier le plus proche. La mire dépend de l’indice d’image. Les tirages de perte et de délai sont indépendants et appariés par graine, indice d’image et rang du paquet dans cette image. Si le débit ou les IDR changent la fragmentation, seuls les rangs communs sont comparables. Les pertes réalisées et les temps système peuvent varier.

Chaque campagne crée un dossier unique dans `logs/experiments/` (modifiable par `--out-dir`). Chaque essai conserve `tx.csv`, `rx.csv` et `process.log`. Le fichier `trials.csv` contient les paramètres et résultats individuels. Dans `summary.csv`, chaque essai valide a le même poids, `_sd` désigne l’écart-type d’échantillon et `_n` le nombre de mesures valides. Une case vide signifie « indisponible ».

Les statistiques utilisent les intervalles complets après amorçage, à partir du premier RTP reçu, avant la fin estimée du flux. La colonne `measured_s` donne la durée retenue. Les FPS et le débit RTP (en-têtes RTP compris) utilisent les totaux divisés par cette durée. Les pertes proviennent des différences de compteurs reçus et perdus, la gigue est pondérée par durée, la latence acquisition–décodage par nombre de mesures valides et le RTT par relevé émetteur valide. Les compteurs d’images vues, assemblées et décodées couvrent l’essai entier. Les pertes avant le premier paquet et après le dernier ne sont pas visibles par les numéros de séquence.

Pour l’étude hors ligne, `python -B -m src.compression_study --rd` crée un dossier distinct dans `logs/compression/`. Le PSNR est calculé par image sur les trois canaux BGR (99 dB pour une identité parfaite), le SSIM sur le niveau de gris avec fenêtre gaussienne 11 × 11, puis les scores sont moyennés sur les images. Le délai initial mesure l’indice de la première entrée produisant un paquet, divisé par la cadence. Il reste vide si la première sortie nécessite le vidage du codec.

Pour la validation physique, refaire sur deux machines câblées le cas propre GOP 30 et la paire à 5 % avec les mêmes graines. Utiliser les commandes de la section 2 avec `--frames 900` sur l’émetteur, `--loss 0.05 --seed 42` pour le premier essai dégradé et `--adapt-rtcp` uniquement pour le cas activé. Choisir un nouveau chemin `--log-csv` par machine et essai. Vérifier la route Ethernet et la synchronisation des horloges avant de publier une latence aller simple.

Ou tracer manuellement une session enregistrée :
```bash
python3 -m src.analyze --sender-csv logs/sender_xxx.csv --receiver-csv logs/receiver_xxx.csv --out logs/figures/ma_session.png
```

## Lancer les tests unitaires

```bash
python3 -m unittest discover -s tests -v
```
