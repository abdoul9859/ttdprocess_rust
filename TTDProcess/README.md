# TTDProcess – Traitement et analyse de flux de sève (PyQt5)

TTDProcess est une application de bureau (PyQt5) pour importer, nettoyer, corriger et analyser des séries temporelles de capteurs (températures, T600, etc.) afin d’estimer des flux de sève. Elle intègre une chaîne complète: import Excel, contrôle/correction du pattern temporel, visualisation, agrégations, calculs Tslope/Baseline/Delta‑T/T600, Tm & k, modélisation/gap‑filling, et visualisations dédiées.

## Points forts
- Import Excel avec détection/choix de l’en‑tête et prévisualisation des 5 lignes.
- Contrôle automatique du pattern de timestamps (par défaut: 30,30,60,180,300,30,30,60,180,300,600 s).
- Correction automatique optionnelle: insertion des lignes manquantes selon le pattern + interpolation linéaire.
- Pattern personnalisable (champ “Pattern (s)”) et sauvegardé pour la session; case “Corriger automatiquement…” cochée par défaut.
- Journal temps réel (bas de fenêtre) retraçant toutes les opérations (import, correction, calculs, tracés…).
- Visualisation interactive (pyqtgraph): zoom, grilles, légendes.
- Agrégations (onglet Agrégations): moyennes/sommes journalières/hebdomadaires/mensuelles sur un ou plusieurs capteurs, période sélectionnable, série combinée.
- Calculs: Tslope, Baseline (pattern 11‑pas), Delta‑T, T600.
- Tm & k: méthodes Tm (par défaut, fenêtre glissante, pré‑aube, double régression) et calcul de k; options de parallélisme.
- Densité de flux: panneau double scénario (α, β), graphiques, box‑plots, stats.
- Modélisation & gap‑filling: Random Forest, ARIMA (avec options), sélection de features optionnelle, détection d’outliers, comblement des gaps.
- Sorties avancées: export (CSV/Excel/JSON/Parquet) et options de rapport.

## Installation
Prérequis: Python 3.9+ recommandé sur Windows/Mac/Linux.

```bash
# 1) Cloner
git clone https://github.com/abdoul9859/TTDProcess.git
cd TTDProcess

# 2) Environnement virtuel
python -m venv .venv
# Windows
.venv\Scripts\activate
# macOS/Linux
source .venv/bin/activate

# 3) Dépendances (exemples – adaptez selon votre environnement)
pip install -U pip
pip install pyqt5 pyqtgraph pandas numpy scipy scikit-learn statsmodels openpyxl
```

## Lancement
```bash
# Interface graphique
python run_gui.py

# Mode script (pipeline d’exemple sur main.py)
python main.py
```

## Utilisation (résumé par onglet)
- Importation
  - Choix du fichier Excel, feuille, ligne d’en‑tête, lignes à ignorer.
  - Prévisualisation (sélection de la ligne d’en‑tête visuellement).
  - Pattern (s): éditez la liste d’écarts en secondes si votre matériel utilise un autre motif.
  - Case “Corriger automatiquement les timestamps selon le pattern”: cochée par défaut; si décochée, une confirmation sera demandée.
  - Au chargement, l’app vérifie le pattern; si invalide: rapport (aperçu des anomalies, nb de lignes ajoutées, %) et log.
- Visualisation
  - Tracé des colonnes sélectionnées sur une période, légende, couleurs.
- Agrégations
  - Moyenne ou somme par jour/semaine/mois; multi‑sélection de capteurs; série combinée optionnelle; graphique + tableau.
- T600 (Calculs)
  - Chaîne Tslope → Baseline (pattern 11‑pas) → Delta‑T → T600.
  - Options de parallélisme sur certains sous‑onglets.
- Tm & k
  - Méthodes Tm (défaut, glissante, pré‑aube, double régression) et calcul de k.
- Densité de flux
  - Deux scénarios (α, β), graphiques, box‑plots, statistiques, export.
- Sorties avancées
  - Exports et options de rapport.
- Journal
  - Toutes les actions sont tracées (import, correction, calculs, tracés…).

## Contrôle/correction du pattern de timestamps
- Pattern par défaut: `30,30,60,180,300,30,30,60,180,300,600` (en secondes).
- Vous pouvez le modifier dans Importation > Options d’importation > “Pattern (s)”.
- Si le pattern est invalidé à l’import:
  - Avec l’option cochée: insertion des lignes manquantes selon le pattern puis interpolation linéaire.
  - Rapport affiché: nb d’anomalies (aperçu), nb de lignes insérées, %, période min‑max.
  - Si l’option est décochée: demande de confirmation avant correction.

## Structure principale
```
TTDProcess/
├─ main.py                   # Exemple de pipeline CLI
├─ run_gui.py                # Lanceur de l’interface PyQt5
├─ sapflow/
│  ├─ gui.py                 # Application PyQt5 (onglets, journal, logiques UI)
│  ├─ calculations.py        # Tslope, Baseline, Delta‑T, T600, flux de sève, etc.
│  ├─ tm_methods.py          # Méthodes Tm
│  ├─ t600.py                # Utilitaires liés à T600
│  ├─ timestamp_utils.py     # Vérification/correction pattern‑based (11‑pas) + interpolation
│  ├─ visualization.py       # Composants Dash/Plotly (optionnels)
│  └─ ...                    # Autres utilitaires
```

## Dépendances principales
- PyQt5, pyqtgraph
- pandas, numpy, scipy
- scikit‑learn, statsmodels
- openpyxl (lecture Excel)
- plotly/dash (optionnel)

## Conseils & dépannage
- Si des valeurs manquent/aberrantes, utilisez l’onglet Modélisation (détection d’outliers, gap‑filling) puis re‑visualisez.
- Si vos données n’utilisent pas le pattern 11‑pas par défaut, modifiez “Pattern (s)” pour l’adapter à votre matériel.
- Vérifiez que la colonne `TIMESTAMP` est correctement parsée (format par défaut `%Y-%m-%d %H:%M:%S`).

## Contribution
Les contributions sont les bienvenues (issues, PR). Merci de décrire clairement le contexte (matériel, pas d’échantillonnage, format de fichier). 

## Licence
MIT – voir LICENSE si présent.
