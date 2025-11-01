# TTD Process - Traitement de données Time Series

Application desktop Rust pour le traitement et la visualisation de données temporelles.

## Fonctionnalités

### Onglet Importation
- 📁 **Sélection de fichiers** CSV, XLS, XLSX
- 📊 **Sélection de feuille Excel** via menu déroulant
- 👁️ **Prévisualisation paginée** (configurable 10-500 lignes/page)
- 🖱️ **Sélection à la souris** pour:
  - Ligne d'en-tête (premier clic sur bouton, puis sur ligne)
  - Première ligne de données (deuxième clic sur bouton, puis sur ligne)
- 🔄 **Bouton de réinitialisation** de la sélection
- ✅ **Importation des données** optimisée

### Onglet Visualisation
- 📋 **Tableau de données paginé** (affichable/masquable)
- 📈 **Graphique de courbes interactif** avec:
  - Sélection de l'axe X (abscisse) - Index ou colonne personnalisée
  - Axe Y gauche (bleu) - Sélection multiple
  - Axe Y droit (orange) - Sélection multiple avec échelle différente
  - Différenciation visuelle par couleur et icône
- ⚙️ **Paramétrage avancé**:
  - Épaisseur des lignes (0.5-10)
  - Hauteur du graphique (300-1200px)
  - Affichage des marqueurs
  - Taille des marqueurs (1-10)
- 🎨 **Interface moderne** avec zones colorées et ScrollArea
- ⚡ **Optimisations** :
  - Échantillonnage intelligent (max 2000 points)
  - Pagination des tableaux
  - Rendu fluide même avec gros fichiers

## Installation

### Prérequis
- Rust 1.70 ou supérieur
- Cargo

### Compilation et exécution

```bash
# Compiler et lancer l'application
cargo run --release

# Compiler uniquement
cargo build --release
```

L'exécutable sera disponible dans `target/release/ttdprocess.exe`

## Technologies utilisées

- **eframe/egui**: Interface graphique native
- **egui_plot**: Graphiques de courbes
- **egui_extras**: Tableaux de données
- **csv**: Lecture de fichiers CSV
- **calamine**: Lecture de fichiers Excel
- **rfd**: Dialogue de sélection de fichiers

## Utilisation

### 1. Importation des données

1. Lancez l'application
2. Dans l'onglet **Importation**:
   - Cliquez sur "📁 Parcourir" ou entrez le chemin du fichier
   - Pour Excel: sélectionnez la feuille dans le menu déroulant
   - Prévisualisez les données (utilisez les boutons Précédent/Suivant)
   - **Option A**: Utilisez les DragValue pour ajuster les numéros de ligne
   - **Option B**: Cliquez sur "🖱 Sélectionner à la souris" puis sur la ligne voulue:
     - Premier bouton: pour la ligne d'en-tête (bleu)
     - Deuxième bouton: pour la première ligne de données (vert)
   - Cliquez sur "🔄 Réinitialiser" pour revenir aux valeurs par défaut
   - Cliquez sur "✅ Importer les données"

### 2. Visualisation et analyse

3. Dans l'onglet **Visualisation**:
   - Cochez/décochez "Afficher le tableau de données" selon vos besoins
   - Dans la zone **Configuration des axes**:
     - **Axe X**: Choisissez "Index de ligne" ou une colonne spécifique
     - **Axe Y Gauche** (📊 bleu): Cochez les colonnes pour l'échelle gauche
     - **Axe Y Droit** (📈 orange): Cochez les colonnes pour l'échelle droite
     - Utilisez "🗑 Tout effacer" pour réinitialiser une sélection
   - Ouvrez "⚙️ Paramètres du graphique" pour:
     - Ajuster l'épaisseur des lignes
     - Modifier la hauteur du graphique
     - Activer/désactiver les marqueurs
   - Le graphique se met à jour automatiquement
   - Scrollez verticalement pour voir tout le contenu

## Licence

MIT
