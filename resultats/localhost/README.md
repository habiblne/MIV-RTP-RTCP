# Protocole expérimental sur boucle locale

Les essais de transmission ont été réalisés sur un seul ordinateur via `127.0.0.1`. La validation sur deux ordinateurs reliés par câble Ethernet reste à effectuer.

## Reproduire depuis PowerShell

Ouvrir PowerShell à la racine du clone Git de MIV-RTP-RTCP (dossier contenant src). Utiliser Git et Python 3.13.14 x64 sous Windows. La révision expérimentale est a699280db2a65a4e389bcbbeb746c8a6f8b9ebae. Le code de transmission est identique dans cette version organisée. Les nouvelles exécutions inscrivent leur propre révision dans config.json.

Pour consulter les mesures sans relancer les essais, ouvrir [la synthèse](RESULTATS.md).

Les chemins consignés dans les configurations et les diagnostics décrivent la campagne d’origine. Dans les copies publiées des diagnostics, `%USERPROFILE%` remplace le chemin personnel Windows. Seule la colonne `raw` du [tableau consolidé](synthese/trials.csv) a été adaptée aux chemins du dépôt. Ces chemins partent de `resultats/localhost/`. Les mesures restent inchangées.

| Dossier d’origine | Dossier publié |
|---|---|
| `Phase08_localhost` | `resultats/localhost/` |
| `run_kmige7rt` | [campagne_initiale/](campagne_initiale/) |
| `run_trx1fv46` | [reprise_echecs/](reprise_echecs/) |
| `tables_qhaiwbqd` | [synthese/](synthese/) |

Les commandes suivantes créent de nouveaux dossiers sans remplacer les résultats précédents.

```powershell
git rev-parse HEAD
git status --short
python -B -m pip install --no-cache-dir --only-binary=:all: -r requirements.txt
python -B -m unittest discover -s tests -v
python -B resultats/localhost/campaign.py
```

Recopier le chemin affiché par campaign.py dans la commande de synthèse en remplaçant `run_XXXX` :

```powershell
python -B resultats/localhost/report.py resultats/localhost/run_XXXX
```

Si une tentative échoue, lire `attempts.csv`, le fichier `.error.txt` et le `process.log` correspondant. Pour reprendre, passer au lanceur les dossiers contenant les essais déjà validés. Si aucun essai ne figure dans un dossier, le conserver comme preuve et relancer sans cet argument. Exemple avec les deux dossiers historiques de cette machine :

```powershell
python -B resultats/localhost/campaign.py resultats/localhost/campagne_initiale
```

Pour recréer les tableaux et figures à partir des données existantes et refaire l'étude de compression hors ligne :

```powershell
python -B resultats/localhost/report.py resultats/localhost/campagne_initiale resultats/localhost/reprise_echecs
```

Le premier passage a continué après les erreurs. Le lanceur fourni s'arrête désormais après avoir enregistré une erreur et sait reprendre les paires manquantes. Le calcul des scénarios, les graines et l'environnement numérique sont inchangés. Aucun essai réussi n'est remplacé. Le script de synthèse refuse les doublons et exige les 30 paires. Les sorties de compression sont recalculées à chaque exécution du script de synthèse.

## Configuration observée

- Windows 11 Professionnel 10.0.26100, Intel Core i5-8250U 1,60 GHz, 4 cœurs et 8 processeurs logiques, 8 243 336 Kio de mémoire physique visible.
- Dépendances exactes et paramètres par scénario dans config.json. Le fichier bilan_tests_unitaires.txt conserve la sortie des 63 tests. Espace disponible avant les essais : 243 142 656 octets. Estimation inférieure à 5 Mio pour les sorties, sans vidéo enregistrée.
- Mire déterministe 640 × 480, 30 images/s, 900 images par essai (30 s nominales), H.264 baseline ultrafast zerolatency, débit cible initial 800 kbit/s, tampon de réordonnancement 40 ms, RTP à 90 kHz, charge utile maximale 1 400 octets, RTCP périodique. Récepteur sans affichage. Les essais sont séquentiels, dans l'ordre inverse une graine sur deux. La durée réelle peut dépasser 30 s si le PC ralentit.
- E1/E2/E3 : GOP 10/30/90 sans perte ajoutée. E4/E5 : GOP 30, perte aléatoire programmée de 5 %, sans délai ajouté, adaptation désactivée/activée. J15 reprend E2 avec un délai additionnel uniforme de 0 à 15 ms, donc aussi une hausse du délai moyen. Pas de perte injectée dans cette comparaison. Conditions identiques pour les autres paramètres.
- Graines 42 à 46. Le simulateur utilise des générateurs distincts pour perte et délai, réinitialisés par graine et indice d'image. E4/E5 ont les mêmes tirages pour les positions de paquet communes. Une modification du débit ou une IDR peut modifier le nombre de paquets, donc les pertes constatées. Les temps d'exécution et le retour RTCP ne sont pas déterministes.

## Lecture et limites des données

- Chaque sous-dossier de condition contient les journaux disponibles, notamment tx.csv et rx.csv pour les essais réussis. Le tableau consolidé trials.csv indique le dossier source. bitrate_history.csv reprend les cibles aux instants de journalisation, pas le débit réel de l'encodeur. Les messages de changement sont dans process.log.
- Les intervalles complets du récepteur commencent après 3 s d'amorçage à partir du premier RTP et se terminent avant la fin estimée des images. Les horloges d'origine des deux processus diffèrent légèrement. Les sommes de trames décodées et d'octets RTP divisées par measured_s donnent les FPS et le débit, en-têtes RTP inclus, hors UDP/IP.
- Le taux de perte utilise les variations des compteurs RTCP cumulés sur la fenêtre, sans les pertes invisibles avant la première ou après la dernière séquence. La gigue est la moyenne temporelle des estimations RTP lissées. La latence, pondérée par nombre de mesures valides, va de la fin de lecture de l'image à la fin de décodage, hors affichage. Le RTT est la moyenne des relevés émetteur valides. Les valeurs indisponibles restent vides, les zéros mesurés sont conservés.
- frames_seen, frames_assembled et frames_decoded portent sur l'essai entier. Une image vue correspond à un timestamp distinct après réordonnancement. Une image assemblée est transmise au décodeur, ce qui ne garantit pas une sortie décodée.
- summary.csv : moyenne, écart-type d'échantillon (n−1) et effectif valide par mesure, pondération égale des essais. paired.csv : mêmes statistiques sur les différences par graine. L'écart-type n'est pas un intervalle de confiance.
- Hors ligne : une même séquence texturée synthétique de 150 images, graine 1, 640 × 480 à 30 Hz, libx264, 800 kbit/s, sans images B. Calcul sur le flux compressé seul. Rapports brut/compressé pour BGR24 (221 184 kbit/s) et YUV420p 8 bits (110 592 kbit/s). PSNR moyen par image sur BGR, 99 dB si identique. SSIM moyen en niveaux de gris avec fenêtre gaussienne 11 × 11, sigma 1,5. Un essai par GOP, sans écart-type entre essais. Ne pas comparer directement le débit du clip texturé et celui de la mire réseau.
