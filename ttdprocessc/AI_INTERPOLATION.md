# Système d'Interpolation Intelligente (IA)

## 🧠 Vue d'ensemble

Le système utilise une approche **hybride** qui choisit automatiquement la meilleure méthode d'interpolation selon la taille et les caractéristiques du gap de données détecté.

## 🎯 Seuil de Décision

```rust
const LARGE_GAP_THRESHOLD: usize = 20;
```

- **≤ 20 points manquants** → Interpolation Linéaire
- **> 20 points manquants** → Prédiction Basée sur Patterns (IA)

## 🔬 Méthodes d'Interpolation

### 1. Interpolation Linéaire (Petits Gaps)

**Quand ?** Gaps ≤ 20 points

**Comment ça marche :**
```
valeur_interpolée = valeur_avant + (valeur_après - valeur_avant) × position
```

**Avantages :**
- ✅ Simple et rapide
- ✅ Performant pour petits gaps
- ✅ Pas de sur-ajustement
- ✅ Prévisible et stable

**Limitations :**
- ❌ Ne capture pas les patterns complexes
- ❌ Perd les cycles sur grands gaps
- ❌ Ignore les tendances

### 2. Prédiction Basée sur Patterns (IA - Grands Gaps)

**Quand ?** Gaps > 20 points

**Comment ça marche :**

#### a) Détection de Tendances
```rust
calculate_trend(values) -> f64
```
- Régression linéaire sur les données avant/après le gap
- Formule : `slope = (n×Σxy - Σx×Σy) / (n×Σx² - (Σx)²)`
- Détecte si la courbe monte, descend ou reste stable

#### b) Détection de Cycles (Autocorrélation)
```rust
detect_cycle_period(values) -> Option<usize>
```
- Analyse des données historiques (minimum 20 points)
- Calcule l'autocorrélation pour différentes périodes (5 à 50)
- Identifie les patterns répétitifs
- Seuil de détection : corrélation > 0.6

**Formule d'autocorrélation :**
```
r(lag) = Σ[(xi - mean)(xi+lag - mean)] / Σ[(xi - mean)²]
```

#### c) Composante Cyclique
```rust
calculate_cyclic_component(data, period, index) -> f64
```
- Moyenne des valeurs à la même position dans le cycle
- Utilise les 3 derniers cycles détectés
- Calcule l'écart par rapport à la moyenne générale

#### d) Prédiction Finale (Combinaison Pondérée)
```
valeur_prédite = composante_linéaire × 0.3
                + ajustement_tendance × 0.3
                + ajustement_cyclique × 0.4
```

**Composantes :**
1. **Base linéaire (30%)** : Interpolation simple entre début et fin
2. **Tendance (30%)** : Ajustement selon la pente détectée
3. **Cycle (40%)** : Reproduction des patterns répétitifs

**Avantages :**
- ✅ Capture les patterns complexes
- ✅ Reproduit les cycles temporels
- ✅ Prend en compte les tendances
- ✅ Meilleure précision pour grands gaps
- ✅ S'adapte aux données locales

**Limitations :**
- ⚠️ Nécessite suffisamment de données historiques
- ⚠️ Plus coûteux en calcul
- ⚠️ Peut sur-ajuster si les patterns sont faibles

### 3. Méthode Hybride

**Quand ?** Détection automatique selon contexte

**Stratégie :**
- Analyse de la qualité des données
- Détection de la force des patterns
- Sélection dynamique de la méthode
- Possible combinaison des deux approches

## 📊 Système de Confiance

```rust
calculate_confidence(gap_size, pattern_strength, data_quality) -> f64
```

Le niveau de confiance (0.0 à 1.0) est calculé selon :
- **40%** Taille du gap (plus petit = meilleur)
- **40%** Force des patterns détectés
- **20%** Qualité générale des données

**Formule :**
```
confidence = size_factor × 0.4 + pattern_factor × 0.4 + quality_factor × 0.2
```

Où :
- `size_factor = 1.0 - min(gap_size/100, 0.8)`
- `pattern_factor = autocorrelation_strength`
- `quality_factor = data_completeness`

## 🎨 Interface Utilisateur

### Rapport de Correction

Le rapport affiche automatiquement la méthode utilisée :

**Interpolation Linéaire** (Bleu)
```
Méthode utilisée: Interpolation Linéaire
Utilisée pour les petits gaps (<= 20 points)
```

**Prédiction IA** (Magenta)
```
Méthode utilisée: Prédiction Basée sur Patterns (IA)
Détection de cycles et tendances pour grands gaps
```

**Méthode Hybride** (Jaune)
```
Méthode utilisée: Méthode Hybride
Combinaison des deux méthodes
```

## 📈 Exemple de Cas d'Usage

### Petit Gap (10 points manquants)
```
Données avant: [31.2, 31.4, 31.5, 31.6]
Gap de 10 points
Données après: [32.1, 32.3, 32.4]

→ Interpolation Linéaire
→ Résultat lisse entre 31.6 et 32.1
```

### Grand Gap (50 points manquants)
```
Données avant: [31.2, 31.4, 31.5, ..., 32.8, 32.5, 32.2] (100 points)
                 ↑ Cycle détecté période=11, tendance montante
Gap de 50 points
Données après: [33.1, 33.3, 33.5, ...] (100 points)
                ↑ Tendance montante continue

→ Prédiction Basée sur Patterns
→ Détection du cycle de 31.5 min (pattern du capteur)
→ Application de la tendance montante
→ Reproduction du pattern cyclique
→ Résultat: courbe réaliste avec oscillations cohérentes
```

## 🔧 Algorithmes Techniques

### Régression Linéaire
```rust
fn calculate_trend(values: &[f64]) -> f64 {
    n = values.len()
    slope = (n×Σxy - Σx×Σy) / (n×Σx² - (Σx)²)
    return slope
}
```

### Autocorrélation
```rust
fn calculate_autocorrelation(values: &[f64], lag: usize) -> f64 {
    n = values.len() - lag
    mean = Σvalues / len(values)
    numerator = Σ[(values[i] - mean) × (values[i+lag] - mean)]
    denominator = Σ[(values[i] - mean)²]
    return numerator / denominator
}
```

### Détection de Cycle
```rust
fn detect_cycle_period(values: &[f64]) -> Option<usize> {
    for period in 5..50:
        correlation = calculate_autocorrelation(values, period)
        if correlation > best && correlation > 0.6:
            best_period = period
    return best_period
}
```

## 🚀 Performance

- **Interpolation Linéaire** : O(n) - Instantané
- **Détection de Pattern** : O(n×p) où p = périodes testées
- **Autocorrélation** : O(n) par période
- **Prédiction Globale** : O(n×p) - Quelques millisecondes

## 🎯 Cas d'Usage Idéaux

### Interpolation Linéaire
- Données régulières et lisses
- Gaps courts (< 5 minutes de données)
- Tendances simples

### Prédiction IA
- Données avec cycles répétitifs (capteurs, météo)
- Gaps importants (> 30 minutes)
- Patterns temporels complexes
- Données de capteurs T600 (flux de sève)
- Séries temporelles environnementales

## ⚙️ Configuration Future

Paramètres configurables (à implémenter) :
- `gap_threshold` : Seuil de bascule entre méthodes
- `cycle_min_correlation` : Seuil de détection de cycle
- `max_cycle_period` : Période maximale recherchée
- `weights` : Pondération des composantes (linéaire/tendance/cycle)

## 📚 Références

- **Autocorrélation** : Analyse de séries temporelles
- **Régression linéaire** : Méthode des moindres carrés
- **Détection de cycles** : Analyse spectrale simplifiée
- **Interpolation** : Méthodes numériques classiques

---

**Note** : Ce système n'utilise pas de réseaux de neurones profonds mais des algorithmes statistiques éprouvés, ce qui le rend :
- ✅ Rapide et déterministe
- ✅ Pas besoin d'entraînement
- ✅ Interprétable et explicable
- ✅ Adapté aux données scientifiques

C'est une approche "IA symbolique" plutôt que "machine learning", parfaitement adaptée aux time series avec patterns connus !
