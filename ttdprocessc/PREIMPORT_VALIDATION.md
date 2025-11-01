# Validation Pré-Importation

## 🎯 Objectif

Informer l'utilisateur **avant** l'importation des données s'il y a des problèmes détectés et quelle méthode de correction sera utilisée.

## 🔄 Nouveau Flux d'Importation

### Avant (Ancien Flux)
```
1. Clic sur "Importer les données"
2. Importation directe
3. Affichage du rapport après coup
```

### Maintenant (Nouveau Flux)
```
1. Clic sur "Importer les données"
2. ⚡ Vérification automatique des timestamps
3. 📊 Si problèmes détectés → Dialogue de confirmation
4. ✅ Confirmation utilisateur
5. Importation avec correction
6. Rapport détaillé
```

## 📋 Dialogue de Pré-Validation

### Quand s'affiche-t-il ?

Le dialogue apparaît automatiquement si :
- Des anomalies de timestamps sont détectées
- Le pattern attendu n'est pas respecté
- Des gaps de données sont identifiés

### Contenu du Dialogue

#### 1. Titre
```
⚠️ Problèmes de Timestamps Détectés
```

#### 2. Section Statistiques (Fond Rouge Foncé)
```
📊 Statistiques

Total de timestamps vérifiés: [nombre]
Anomalies trouvées: [nombre] (en rouge)
```

#### 3. Section Méthode de Correction (Fond Bleu Foncé)

**Pour petits gaps (≤20 points) :**
```
🔧 Méthode de Correction

📏 Interpolation Linéaire

Les valeurs manquantes seront calculées par interpolation
linéaire simple.
Recommandé pour les petits gaps de données.
```

**Pour grands gaps (>20 points) :**
```
🔧 Méthode de Correction

🧠 Prédiction Basée sur Patterns (IA)

Les valeurs manquantes seront prédites en analysant :
• Les tendances dans les données
• Les cycles et patterns répétitifs
• L'historique avant et après le gap

Recommandé pour les grands gaps (>20 points).
```

#### 4. Avertissement
```
⚠️ Le chargement des données nécessitera une correction automatique.
```

#### 5. Boutons d'Action
```
[❌ Annuler]  [✅ Importer avec Correction]
```

## 🎨 Design

### Couleurs par Méthode

| Méthode | Icône | Couleur |
|---------|-------|---------|
| Interpolation Linéaire | 📏 | Bleu (`rgb(100, 200, 255)`) |
| Prédiction IA | 🧠 | Magenta (`rgb(255, 150, 255)`) |
| Méthode Hybride | ⚡ | Jaune (`rgb(255, 255, 100)`) |

### Structure Visuelle

```
┌─────────────────────────────────────────────────┐
│  ⚠️ Problèmes de Timestamps Détectés           │
├─────────────────────────────────────────────────┤
│  Anomalies détectées dans les données          │
│                                                  │
│  ┌───────────────────────────────────────────┐ │
│  │ 📊 Statistiques (Rouge foncé)            │ │
│  │ Total: XXX                                │ │
│  │ Anomalies: XX (rouge)                     │ │
│  └───────────────────────────────────────────┘ │
│                                                  │
│  ┌───────────────────────────────────────────┐ │
│  │ 🔧 Méthode de Correction (Bleu foncé)    │ │
│  │ [Icône] Nom de la méthode (couleur)      │ │
│  │ Description détaillée...                  │ │
│  └───────────────────────────────────────────┘ │
│                                                  │
│  ⚠️ Avertissement (Orange)                     │
│                                                  │
│  ─────────────────────────────────────────────  │
│  [❌ Annuler]     [✅ Importer avec Correction] │
└─────────────────────────────────────────────────┘
```

## 🔧 Implémentation Technique

### Fonctions Clés

```rust
fn check_and_import_data(&mut self)
```
- Appelée au clic sur "Importer les données"
- Vérifie les timestamps avant importation
- Affiche le dialogue si nécessaire
- Sinon, importe directement

```rust
fn render_preimport_dialog(&mut self, ctx: &egui::Context)
```
- Affiche le dialogue modal
- Gère les clics sur Annuler/Confirmer
- Déclenche l'importation si confirmé

```rust
fn import_data(&mut self)
```
- Fonction d'importation réelle
- Applique la correction si nécessaire
- Génère le rapport final

### États de l'Application

```rust
show_preimport_dialog: bool           // Afficher le dialogue
pending_validation: Option<...>       // Validation en attente
pending_method: Option<...>          // Méthode qui sera utilisée
```

## 📊 Scénarios d'Utilisation

### Scénario 1 : Données Parfaites
```
Utilisateur: Clic "Importer"
Système: Vérification...
         Aucune anomalie
         Importation directe
Résultat: Onglet visualisation ouvert
```

### Scénario 2 : Petits Gaps
```
Utilisateur: Clic "Importer"
Système: Vérification...
         10 anomalies détectées
         Affichage dialogue
         Méthode: 📏 Interpolation Linéaire
Utilisateur: Clic "Importer avec Correction"
Système: Importation + correction linéaire
         Rapport: 10 timestamps ajoutés
Résultat: Onglet visualisation avec rapport vert
```

### Scénario 3 : Gros Gap
```
Utilisateur: Clic "Importer"
Système: Vérification...
         50 anomalies détectées
         Affichage dialogue
         Méthode: 🧠 Prédiction IA
         Description des analyses
Utilisateur: Clic "Importer avec Correction"
Système: Importation + prédiction patterns
         Rapport: 50 timestamps ajoutés
                  Cycles détectés
                  Tendances appliquées
Résultat: Onglet visualisation avec rapport détaillé
```

### Scénario 4 : Annulation
```
Utilisateur: Clic "Importer"
Système: Dialogue affiché
Utilisateur: Clic "Annuler"
Système: Retour à l'onglet importation
Résultat: Aucune importation effectuée
```

## ✅ Avantages du Nouveau Système

### Pour l'Utilisateur
- ✅ **Transparence** : Sait exactement ce qui va se passer
- ✅ **Contrôle** : Peut annuler si nécessaire
- ✅ **Information** : Comprend la méthode utilisée
- ✅ **Confiance** : Voit les statistiques avant validation

### Pour la Qualité des Données
- ✅ **Détection précoce** des problèmes
- ✅ **Choix adapté** de la méthode
- ✅ **Traçabilité** complète
- ✅ **Rapport détaillé** après coup

### Pour l'Expérience
- ✅ Pas de surprise après importation
- ✅ Temps de réflexion avant validation
- ✅ Interface claire et informative
- ✅ Workflow logique et intuitif

## 🚀 Prochaines Améliorations

- [ ] Prévisualisation des corrections avant application
- [ ] Option de corriger manuellement certains gaps
- [ ] Export du rapport de validation en PDF
- [ ] Historique des corrections appliquées
- [ ] Comparaison avant/après graphique

## 📝 Notes

- Le dialogue est **modal** (bloque l'interface)
- Taille fixe : 600×400 pixels
- Non-redimensionnable pour cohérence
- Fermable via bouton Annuler ou croix
- Validation requise pour continuer

---

**Impact** : L'utilisateur est maintenant acteur de la correction, pas seulement spectateur du résultat !
