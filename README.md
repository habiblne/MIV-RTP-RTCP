# Transmission vidéo temps réel H.264 sur Ethernet

Projet de Communication Multimédia, USTHB MIV. A envoie la vidéo à B en RTP/UDP. Les deux machines échangent des rapports RTCP. **La validation sur deux ordinateurs reliés par câble Ethernet reste à effectuer.**

**Mahdi Medjkoun et Laggoune Habib Allah** · USTHB · M1 MIV · 2026/2027  
Module Communication Multimédia · Pr Slimane Larabi

## Rapport et mesures

- [Rapport provisoire (PDF)](rapport/rapport_miv_rtp_rtcp_provisoire.pdf) · [Version modifiable (Word)](rapport/rapport_miv_rtp_rtcp_provisoire.docx)
- [Résultats sur boucle locale](resultats/localhost/RESULTATS.md) · [Instructions de reproduction](resultats/localhost/README.md)
- [Données et figures](resultats/localhost/synthese/) · [Premier passage](resultats/localhost/campagne_initiale/) · [Reprise](resultats/localhost/reprise_echecs/)

Les 30 essais locaux validés et les 17 tentatives interrompues sont conservés. Le [guide de reproduction](resultats/localhost/README.md) explique comment retrouver les mesures citées au chapitre 10.

Ce dépôt indépendant conserve l’historique du [projet initial de Mahdi Medjkoun](https://github.com/habiblne/MIV-RTP-RTCP/tree/5b78a4d3d76f3ba6794d253e5f6f1925d80c02c7) (`https://github.com/mahdzyy/PROJET-MULTI-MIV`) et des [corrections validées](https://github.com/habiblne/MIV-RTP-RTCP/commit/a699280db2a65a4e389bcbbeb746c8a6f8b9ebae). La révision étudiée est a699280. Les sources, les tests et les dépendances sont identiques à cette révision.

## Installation sur les deux ordinateurs

Sur chaque poste, ouvrir PowerShell et cloner le dépôt avec Git.

```powershell
git clone https://github.com/habiblne/MIV-RTP-RTCP.git
cd MIV-RTP-RTCP
```

Utiliser Windows 11 et Python 3.13 x64 (version testée sur A : 3.13.14). Avant de brancher le câble, installer les dépendances avec Internet et placer la même révision du projet sur les deux PC. Dans PowerShell, ouvrir le dossier contenant `src` et `requirements.txt`. Vérifier les versions et conserver l'identifiant Git avec les résultats.

```powershell
git rev-parse HEAD
git status --short
python -B -c "import sys; print(sys.executable, sys.version)"
python -B -m pip install --no-cache-dir --only-binary=:all: -r requirements.txt
python -B -c "import av, cv2, numpy, matplotlib; print(av.__version__, cv2.__version__, numpy.__version__, matplotlib.__version__); print(av.Codec('libx264','w').name, av.Codec('h264','r').name)"
python -B -m unittest discover -s tests -v
```

Utiliser le même interpréteur pour toutes les commandes. Si le Python actuel héberge d'autres projets incompatibles avec les versions fixées, utiliser un environnement dédié. Les tests utilisent `unittest` et PyAV fournit les codecs. Aucun exécutable FFmpeg séparé n'est requis.

## Vérification sur boucle locale

Deux terminaux sur un seul PC, récepteur en premier. Ces résultats restent séparés des essais physiques.

```powershell
python -B -m src.receiver --bind-ip 127.0.0.1 --port 5004 --idle-timeout 2 --log-csv "logs/local/rx-$([guid]::NewGuid()).csv"
```

```powershell
python -B -m src.sender --dest-ip 127.0.0.1 --port 5004 --source synthetic --frames 150 --seed 42 --log-csv "logs/local/tx-$([guid]::NewGuid()).csv"
```

## Configuration de la liaison Ethernet

Brancher un câble Ethernet directement entre A et B. Noter les paramètres IPv4 et DNS initiaux avant tout changement. Choisir un sous-réseau distinct du Wi-Fi et du VPN. Exemple pour un câble isolé :

| Réglage Ethernet | A — émetteur | B — récepteur |
|---|---|---|
| IPv4 | 192.168.77.1 | 192.168.77.2 |
| Masque | 255.255.255.0 | 255.255.255.0 |
| Préfixe si demandé | 24 | 24 |
| Passerelle et DNS | laisser vides | laisser vides |

Sur chaque PC, ouvrir `ncpa.cpl` avec **Win + R**. Dans les propriétés de la carte Ethernet, ouvrir **Protocole Internet version 4 (TCP/IPv4)**. Choisir **Utiliser l'adresse IP suivante**, saisir les valeurs du tableau et valider. Ne pas modifier le Wi-Fi.

### Vérifier la liaison dans PowerShell

Sur les deux PC, relever le nom de la carte et remplacer `Ethernet` dans les exemples si nécessaire.

```powershell
Get-NetAdapter -Physical
Get-NetIPAddress -InterfaceAlias "Ethernet" -AddressFamily IPv4
Get-NetConnectionProfile -InterfaceAlias "Ethernet"
```

Sur A :

```powershell
Find-NetRoute -RemoteIPAddress 192.168.77.2
ping.exe -n 4 192.168.77.2
```

Sur B :

```powershell
Find-NetRoute -RemoteIPAddress 192.168.77.1
ping.exe -n 4 192.168.77.1
```

Attendre l'état `Up`, une vitesse négociée et une route par la carte câblée avec la bonne adresse source. Un pare-feu peut bloquer le ping (ICMP). Seuls les paquets vidéo et les rapports reçus confirment le fonctionnement UDP.

### Flux UDP et pare-feu Windows

| Sens | Destination | Contenu |
|---|---|---|
| A → B | UDP 5004 | RTP vidéo |
| A → B | UDP 5005 | RTCP Sender Report (SR) |
| B → A | Port UDP dynamique de A, depuis 5005 sur B | RTCP Receiver Report (RR) |

A utilise deux ports locaux attribués par Windows. B apprend le port de retour à partir du premier SR accepté. Si les flux sont bloqués et que les règles locales sont autorisées, ouvrir PowerShell **en administrateur** sur le PC concerné. Garder le pare-feu actif. Ces exceptions temporaires s'appliquent uniquement à la carte et aux adresses indiquées. Adapter les adresses si le sous-réseau change.

Sur **B**, si nécessaire :

```powershell
New-NetFirewallRule -Name "MIV-B-RTP-RTCP" -DisplayName "MIV B RTP RTCP" -Direction Inbound -Action Allow -Protocol UDP -InterfaceAlias "Ethernet" -LocalAddress 192.168.77.2 -RemoteAddress 192.168.77.1 -LocalPort 5004,5005
```

Sur **A**, seulement si les réponses RTCP sont bloquées, limiter la règle au port **source** de B :

```powershell
New-NetFirewallRule -Name "MIV-A-RR" -DisplayName "MIV A RTCP RR" -Direction Inbound -Action Allow -Protocol UDP -InterfaceAlias "Ethernet" -LocalAddress 192.168.77.1 -RemoteAddress 192.168.77.2 -RemotePort 5005
```

Si la politique bloque les sorties UDP, faire autoriser les flux du tableau par l'administrateur. Références Microsoft : [sélection de la route](https://learn.microsoft.com/powershell/module/nettcpip/find-netroute) et [règles de pare-feu](https://learn.microsoft.com/powershell/module/netsecurity/new-netfirewallrule).

## Démonstration sur liaison Ethernet

Dans PowerShell sans droits administrateur, démarrer **B avant A** à chaque essai. Relancer B si A redémarre, car B conserve le premier émetteur accepté. Les noms de CSV incluent un identifiant unique. Les dossiers sont créés automatiquement.

**B — affichage**. Le récepteur s'arrête après deux secondes sans vidéo une fois le flux démarré. Sans premier paquet, utiliser Ctrl+C.

```powershell
python -B -m src.receiver --bind-ip 192.168.77.2 --port 5004 --jitter-buffer-ms 40 --idle-timeout 2 --log-csv "logs/ethernet/rx-$([guid]::NewGuid()).csv"
```

Dans un autre terminal sur B, vérifier les deux sockets pendant l'écoute :

```powershell
Get-NetUDPEndpoint -LocalAddress 192.168.77.2 -LocalPort 5004,5005
```

**A — mire synthétique**. Essai propre de 900 images, environ 30 s.

```powershell
python -B -m src.sender --dest-ip 192.168.77.2 --port 5004 --source synthetic --frames 900 --fps 30 --bitrate 800000 --gop 30 --seed 42 --log-csv "logs/ethernet/tx-clean-$([guid]::NewGuid()).csv"
```

**A — webcam**, après avoir relancé B. Autoriser l'accès caméra des applications de bureau dans Windows. Si nécessaire, remplacer `0` par le bon index.

```powershell
python -B -m src.sender --dest-ip 192.168.77.2 --port 5004 --source 0 --duration 30 --fps 30 --bitrate 800000 --gop 30 --adapt-rtcp --log-csv "logs/ethernet/tx-camera-$([guid]::NewGuid()).csv"
```

Pour comparer l'adaptation sur le câble, reprendre la commande de la mire deux fois avec `--loss 0.05`. Ajouter `--adapt-rtcp` uniquement au second essai. Remplacer `tx-clean` par `tx-loss-off` puis `tx-loss-on`. Garder la même graine dans chaque paire et relancer B à chaque fois. Les pertes injectées par A sont simulées, même sur câble.

### Fiche de validation sur liaison Ethernet

- [ ] Noter les PC, versions, révision Git, date, vitesse du lien, adresses et routes Ethernet.
- [ ] Vérifier les deux sockets sur B, puis une mire animée et des compteurs `packets_recv` et `frames_decoded` croissants.
- [ ] Confirmer la réception des SR sur B et des RR sur A. Sur A, après quelques secondes, chercher un `rtt_ms` renseigné et des valeurs `rr_loss_pct` et `rr_jitter_ms`. Un RTT valide implique un échange SR/RR.
- [ ] Associer chaque paire de CSV au scénario et à la graine. Relever FPS, débit reçu, pertes, gigue, RTT et débit cible. Une case vide signifie « indisponible ».
- [ ] Publier la latence acquisition–décodage uniquement si les horloges sont synchronisées et leur écart vérifié. Le RTT ne demande pas cette synchronisation.
- [ ] Vérifier la webcam si disponible, comparer les deux essais dégradés et noter tout incident ou arrêt anormal.
- [ ] Arrêter les deux programmes, restaurer les paramètres IPv4/DNS initiaux et retirer uniquement les règles créées pour cet essai. Dans PowerShell administrateur, utiliser `Remove-NetFirewallRule -Name "MIV-B-RTP-RTCP"` sur B et `Remove-NetFirewallRule -Name "MIV-A-RR"` sur A si ces règles ont été ajoutées.

## Essais sur boucle locale et étude de compression

La campagne se déroule sur **localhost** (127.0.0.1), sans affichage. Elle ne mesure pas la liaison Ethernet. Exemple court pour vérifier une paire sous pertes, depuis la racine du dépôt avec Python 3.13 sous Windows :

```powershell
python -B -m src.benchmark --duration 5 --warmup 1 --seeds 42 43 --scenarios loss5_no_adapt loss5_adapt_rtcp --no-plots
```

Chaque graine déclenche une répétition de chaque scénario sélectionné. L’ordre s’inverse à chaque répétition. Sans `--scenarios`, les cinq conditions sont utilisées. Paramètres des cinq scénarios E1 à E5 (30 s nominales, 3 s d’amorçage, graines 42 à 46, 640 × 480 à 30 Hz, cible initiale 800 kbit/s, aucune gigue ajoutée) :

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

## Structure du projet

```text
MIV-RTP-RTCP/
├── README.md                        # Installation et démonstration
├── requirements.txt                 # Versions des dépendances Python
├── .gitignore
├── src/
│   ├── sender.py                    # Émission vidéo sur le poste A
│   ├── receiver.py                  # Réception et affichage sur le poste B
│   ├── config.py                    # Paramètres réseau et vidéo
│   ├── pacing.py                    # Cadencement des images
│   ├── metrics.py                   # Mesures CSV et adaptation du débit
│   ├── media/
│   │   ├── video_io.py              # Webcam, fichier, mire et affichage
│   │   └── codec.py                 # Encodage et décodage H.264
│   ├── network/
│   │   ├── udp_transport.py         # Transport UDP et perturbations simulées
│   │   └── jitter_buffer.py         # Réordonnancement des paquets
│   ├── protocol/
│   │   ├── rtp.py                   # En-têtes RTP
│   │   ├── rtcp.py                  # Rapports SR et RR, gigue et RTT
│   │   └── h264_packetizer.py       # Fragmentation FU-A et réassemblage
│   ├── benchmark.py                 # Essais sur boucle locale
│   ├── analyze.py                   # Graphiques de transmission
│   └── compression_study.py         # Étude du GOP, du débit, du PSNR et du SSIM
├── tests/                           # Tests automatisés
├── rapport/
│   ├── rapport_miv_rtp_rtcp_provisoire.pdf
│   └── rapport_miv_rtp_rtcp_provisoire.docx
└── resultats/
    └── localhost/
        ├── README.md                # Protocole de reproduction
        ├── RESULTATS.md             # Analyse des mesures
        ├── bilan_tests_unitaires.txt
        ├── campaign.py              # Lancement de la campagne
        ├── report.py                # Calcul des statistiques et des figures
        ├── campagne_initiale/       # 13 essais terminés et 17 interruptions
        ├── reprise_echecs/          # 17 essais repris et terminés
        └── synthese/                # Tableaux CSV et graphiques des 30 essais
```

Les commandes de démonstration créent leurs journaux dans `logs/`, ignoré par Git. Les mesures publiées sont conservées dans `resultats/localhost/`.
