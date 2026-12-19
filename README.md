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

Lancer automatiquement les 5 scénarios comparatifs (GOP 10/30/90, pertes 5 % avec/sans adaptation RTCP) et générer les courbes `logs/figures/*.png` :
```bash
python3 -m src.benchmark --duration 8
```

Ou tracer manuellement une session enregistrée :
```bash
python3 -m src.analyze --sender-csv logs/sender_xxx.csv --receiver-csv logs/receiver_xxx.csv --out logs/figures/ma_session.png
```

## Lancer les tests unitaires

```bash
python3 -m unittest discover -s tests -v
```
