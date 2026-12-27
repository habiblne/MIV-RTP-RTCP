# Résultats expérimentaux sur boucle locale

**Les 30 essais ont été menés à terme sur un seul PC Windows. La validation sur deux ordinateurs reliés par câble Ethernet reste à effectuer.** Les commandes et conventions de calcul figurent dans [README.md](README.md). Les plages mesurées excluent les trois premières secondes et les intervalles incomplets. Chaque essai utilise 900 images, soit 30 s nominales à 30 Hz.

## Transmission RTP/RTCP

Moyenne ± écart-type d’échantillon sur cinq graines par condition, sauf la perte J15 (quatre valeurs valides).

| Condition | Images/s décodées | RTP reçu (kbit/s) | Perte mesurée (%) | Gigue (ms) | Acquisition–décodage (ms) | RTT (ms) |
|---|---:|---:|---:|---:|---:|---:|
| E1 · GOP 10 | 29,77 ± 0,31 | 696,36 ± 7,27 | 0 ± 0 | 0,44 ± 0,15 | 7,43 ± 1,45 | 5,38 ± 0,89 |
| E2 · GOP 30 | 29,99 ± 0,01 | 467,28 ± 0,65 | 0 ± 0 | 0,38 ± 0,16 | 6,47 ± 1,50 | 6,07 ± 2,60 |
| E3 · GOP 90 | 29,85 ± 0,35 | 393,63 ± 4,41 | 0 ± 0 | 0,51 ± 0,32 | 6,95 ± 2,05 | 5,32 ± 1,47 |
| E4 · 5 %, sans adaptation | 13,13 ± 0,98 | 439,16 ± 5,93 | 4,78 ± 0,37 | 0,58 ± 0,25 | 12,91 ± 1,81 | 6,53 ± 2,39 |
| E5 · 5 %, avec adaptation | 13,57 ± 1,86 | 236,92 ± 2,56 | 4,86 ± 0,38 | 0,43 ± 0,09 | 10,84 ± 1,08 | 5,62 ± 1,70 |
| J15 · délai 0–15 ms | 29,70 ± 0,43 | 461,98 ± 6,88 | 0,022 ± 0,043 | 2,99 ± 0,45 | 22,19 ± 2,54 | 5,63 ± 6,99 |

![Mesures du réseau local simulé](tables_qhaiwbqd/localhost.png)

**GOP.** E1 à E3 ont décodé les 900 images de chaque essai. Le passage de 10 à 90 réduit le débit reçu de 43,5 % sur cette mire, avec moins d’images intra. La récupération après perte pour ces trois GOP n’a pas été comparée.

**Pertes et adaptation.** Les 900 horodatages ont été observés à chaque essai, mais seulement 584,6 images en moyenne ont été assemblées et 393,0 décodées en E4, contre 587,6 et 403,2 en E5. La perte d’un fragment peut invalider une image. Une image assemblée peut encore dépendre de références manquantes. Les compteurs ne permettent pas d’attribuer chaque échec à une cause précise. La latence ne couvre que les sorties décodées et datables.

La cible E5 est passée de 800 à 200 kbit/s dans les cinq essais. Par graine, E5 moins E4 donne −202,24 ± 6,57 kbit/s et +0,44 ± 1,08 image/s. La baisse de débit est nette. Le gain de cadence est faible face à la variabilité. La suppression aléatoire de paquets ne reproduit pas une congestion physique.

![Cible et intégrité des images](tables_qhaiwbqd/adaptation.png)

**Délai variable.** Sans perte injectée, le délai aléatoire augmente la gigue et le temps d’attente. La moyenne du délai ajouté augmente aussi. Les cinq essais J15 ont reçu autant de paquets que le nombre généré sur l’essai entier. Le réordonnancement affecte les compteurs en bord de fenêtre. Pour la graine 42, le cumul de perte passe de −9 à −10, donc le taux de fenêtre est indisponible. Pour la graine 43, le cumul passe de −8 à −3 puis revient à −8 en fin d’essai. Le taux de fenêtre positif ne prouve pas une perte définitive. En moyenne, 899,6 images ont été assemblées et 875,6 décodées.

## Compression hors ligne

Clip texturé commun de 150 images, sans transport réseau. Une seule observation par configuration.

| GOP | Flux H.264 (kbit/s) | Brut BGR24 / flux | PSNR (dB) | SSIM |
|---|---:|---:|---:|---:|
| 10 | 820,32 | 269,63× | 37,17 | 0,97996 |
| 30 | 788,08 | 280,66× | 37,40 | 0,97949 |
| 90 | 747,59 | 295,86× | 37,51 | 0,97906 |

Sur ce clip, le PSNR augmente légèrement avec le GOP alors que le SSIM diminue légèrement. Ces écarts ne suffisent pas à désigner un réglage universel.

![Tailles des images](tables_qhaiwbqd/gop.png)

## Traçabilité

La [première série](run_kmige7rt/attempts.csv) a produit 13 essais complets et 17 échecs. Quatorze journaux indiquent une erreur d’allocation OpenBLAS, un autre une erreur mémoire libx264 et un autre une erreur mémoire NumPy. La cause du dernier arrêt (E4, graine 43, code 3221225773) reste indéterminée. La [reprise](run_trx1fv46/attempts.csv) a uniquement rejoué les 17 couples manquants. Les 47 tentatives sont conservées. La charge du PC a pu varier entre les séries.

[Essais et chemins des données brutes](tables_qhaiwbqd/trials.csv) · [Statistiques et effectifs](tables_qhaiwbqd/summary.csv) · [Écarts appariés](tables_qhaiwbqd/paired.csv) · [Historique du débit](tables_qhaiwbqd/bitrate_history.csv) · [Compression](tables_qhaiwbqd/compression.csv) · [Tailles des images](tables_qhaiwbqd/frame_sizes.csv)
