# Correction Automatique des Timestamps

## 📋 Vue d'ensemble

Le système de correction automatique des timestamps analyse les données importées pour détecter et corriger les anomalies dans la séquence temporelle selon un pattern prédéfini.

## 🔍 Pattern de Timestamps

### Pattern attendu (en secondes)
```
30 → 30 → 60 → 180 → 300 → 30 → 30 → 60 → 180 → 300 → 600
```

Ce pattern se répète cycliquement :
- **30s** (0:00:30)
- **30s** (0:01:00)
- **60s** (0:02:00)
- **180s** (0:05:00)
- **300s** (0:10:00)
- **30s** (0:10:30)
- **30s** (0:11:00)
- **60s** (0:12:00)
- **180s** (0:15:00)
- **300s** (0:20:00)
- **600s** (0:30:00)

**Total d'un cycle** : 1890 secondes (31.5 minutes)

## ⚙️ Fonctionnement

### 1. Détection Automatique

Lors de l'importation, le système :
- Cherche automatiquement une colonne contenant "TIMESTAMP", "TIME" ou "DATE"
- Vérifie si les intervalles correspondent au pattern attendu
- Tolère 1 seconde d'écart

### 2. Rapport d'Anomalies

Si des anomalies sont détectées et que la correction automatique est **désactivée** :
- ⚠️ Un panneau rouge affiche les anomalies trouvées
- Indique le nombre total de timestamps vérifiés
- Propose d'activer la correction automatique

### 3. Correction Automatique

Si la correction automatique est **activée** (par défaut) :
- ✓ Ajoute les timestamps manquants selon le pattern
- ✓ Interpole linéairement les valeurs numériques
- ✓ Affiche un rapport détaillé :
  - Nombre de lignes avant correction
  - Nombre de timestamps ajoutés
  - Nombre de valeurs interpolées
  - Nombre de lignes après correction
  - Pourcentage de données corrigées

## 🎨 Interface Utilisateur

### Checkbox de Correction
```
☑ Correction automatique des timestamps
```
- Activée par défaut
- Peut être désactivée pour voir les anomalies sans correction

### Bouton Info ℹ️
Ouvre une fenêtre explicative avec :
- Le pattern attendu détaillé
- Les étapes de la correction
- La durée totale d'un cycle

### Panneau de Rapport (Vert)
Apparaît après correction avec fond vert foncé :
- **Lignes avant correction** : en blanc
- **Timestamps ajoutés** : en orange
- **Valeurs interpolées** : en bleu
- **Lignes après correction** : en blanc
- **Pourcentage corrigé** : en rouge clair

### Panneau d'Alerte (Rouge)
Apparaît si anomalies détectées sans correction :
- Fond rouge foncé
- Message d'alerte en rouge clair
- Statistiques des anomalies
- Bouton pour activer la correction

## 🔧 Implémentation Technique

### Module `timestamp_processor.rs`

Fonctions principales :
- `check_timestamp_pattern()` - Vérifie la conformité au pattern
- `generate_complete_timeline()` - Génère une timeline complète
- `detect_missing_timestamps()` - Détecte les indices manquants
- `interpolate_value()` - Interpole linéairement
- `calculate_correction_percentage()` - Calcule le % corrigé

### Structures de Données

```rust
pub struct TimestampAnomaly {
    pub row_index: usize,
    pub expected_diff: i64,
    pub actual_diff: f64,
}

pub struct TimestampValidation {
    pub is_valid: bool,
    pub anomalies: Vec<TimestampAnomaly>,
    pub total_checked: usize,
}

pub struct CorrectionReport {
    pub timestamps_added: usize,
    pub values_interpolated: usize,
    pub total_rows_before: usize,
    pub total_rows_after: usize,
    pub percentage_corrected: f64,
}
```

## 📊 Exemple de Rapport

```
✓ Correction des timestamps effectuée

Lignes avant correction:      15226
Timestamps ajoutés:           45
Valeurs interpolées:          1350
Lignes après correction:      15271
Pourcentage corrigé:          0.30%
```

## 🚀 Utilisation

1. **Importer un fichier** avec des timestamps
2. La correction se fait **automatiquement** si activée
3. Consulter le **rapport** en bas de l'onglet Importation
4. Les données corrigées sont **prêtes** pour visualisation

## 🎯 Cas d'Usage

- **Données de capteurs** avec enregistrements périodiques
- **Time series** avec pattern cyclique
- **Logs de mesure** avec intervalles variables
- **Données T600** (capteurs de flux de sève)

## ⚠️ Limitations Actuelles

- L'interpolation complète sera implémentée dans une version future
- Actuellement, détection et rapport fonctionnels
- Pattern fixe (non personnalisable pour l'instant)

## 🔮 Améliorations Futures

- [ ] Implémentation complète de l'interpolation
- [ ] Pattern personnalisable par l'utilisateur
- [ ] Export du rapport de correction en CSV
- [ ] Visualisation graphique des anomalies
- [ ] Support de patterns multiples
