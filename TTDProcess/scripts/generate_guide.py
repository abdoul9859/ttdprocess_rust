import os
from docx import Document
from docx.shared import Pt, Inches
from docx.enum.text import WD_ALIGN_PARAGRAPH


def add_title(doc: Document, text: str):
    p = doc.add_paragraph()
    run = p.add_run(text)
    run.bold = True
    run.font.size = Pt(22)
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER


def add_heading(doc: Document, text: str, level: int = 1):
    doc.add_heading(text, level=level)


def add_paragraph(doc: Document, text: str):
    doc.add_paragraph(text)


def add_bullet(doc: Document, items):
    for it in items:
        doc.add_paragraph(it, style='List Bullet')


def add_numbered(doc: Document, items):
    for it in items:
        doc.add_paragraph(it, style='List Number')


def add_hr(doc: Document):
    p = doc.add_paragraph()
    run = p.add_run("\n")


def generate(doc_path: str):
    os.makedirs(os.path.dirname(doc_path), exist_ok=True)

    doc = Document()

    # Title Page
    add_title(doc, "TTDProcess - Guide des onglets")
    add_paragraph(doc, "Version 1.0.0")
    add_paragraph(doc, "© 2025 - Tous droits réservés")
    add_hr(doc)

    # Importation
    add_heading(doc, "1. Onglet 'Importation'", level=1)
    add_paragraph(doc, (
        "Cet onglet permet de charger un fichier Excel et de préparer correctement la lecture des données. "
        "Le jeu de données doit contenir une colonne 'TIMESTAMP' (date/heure) et des colonnes numériques pour les capteurs/mesures."
    ))
    add_heading(doc, "1.1 Sélection du fichier et de la feuille", level=2)
    add_bullet(doc, [
        "Fichier Excel: utilisez le bouton 'Parcourir' pour sélectionner le .xlsx/.xls.",
        "Feuille: sélectionnez la feuille cible via la liste déroulante, puis cliquez sur 'Actualiser' si nécessaire.",
        "Charger les données: cliquez sur le bouton dédié pour importer."
    ])
    add_heading(doc, "1.2 Options d'importation des en-têtes", level=2)
    add_bullet(doc, [
        "Lignes à sauter avant les en-têtes: nombre de lignes initiales à ignorer avant la ligne d'en-têtes.",
        "Ligne des en-têtes: index 0-based de la ligne contenant les noms de colonnes (0 = première ligne de la feuille après les sauts).",
        "Lignes à sauter après les en-têtes: lignes supplémentaires à ignorer immédiatement après la ligne d'en-têtes."
    ])
    add_heading(doc, "1.3 Format de date", level=2)
    add_paragraph(doc, (
        "Spécifiez le format de date attendu (ex: %Y-%m-%d %H:%M:%S). Ce format est utilisé pour interpréter la colonne 'TIMESTAMP'."
    ))
    add_heading(doc, "1.4 Prévisualisation et informations", level=2)
    add_bullet(doc, [
        "Aperçu des données: montre les premières lignes avec les en-têtes détectés.",
        "Période couverte: affiche automatiquement la date de début et de fin détectées dans 'TIMESTAMP'."
    ])
    add_paragraph(doc, (
        "Format attendu: une colonne 'TIMESTAMP' convertible en datetime (selon le format défini), et des colonnes numériques (ex: préfixe 'SF_') pour les capteurs."
    ))

    # Visualisation
    add_heading(doc, "2. Onglet 'Visualisation'", level=1)
    add_paragraph(doc, (
        "Permet de visualiser les séries temporelles des données principales ou de résultats calculés. "
        "Sélectionnez la source de données, les colonnes à afficher et la période temporelle."
    ))
    add_bullet(doc, [
        "Source de données: 'Données principales' ou un résultat (Tslope, Baseline, Delta-T, T600, Tm, sTm, Tmi, k, etc.).",
        "Colonnes à afficher: sélectionnez les colonnes numériques pertinentes.",
        "Période: utilisez les sélecteurs 'Début' et 'Fin' (auto-remplis au min/max du dataset) pour filtrer."
    ])

    # Nettoyage et Gapfilling
    add_heading(doc, "3. Onglet 'Nettoyage et Gapfilling'", level=1)
    add_paragraph(doc, (
        "Outils pour préparer, nettoyer et combler les valeurs manquantes via des méthodes de modélisation. "
        "Définissez la période d'entraînement, les colonnes cibles et lancez l'apprentissage puis l'application du modèle."
    ))
    add_bullet(doc, [
        "Sélection d'une période d'entraînement: choisissez 'Début'/'Fin' d'apprentissage.",
        "Choix des colonnes: définissez les colonnes d'entrée/à combler.",
        "Exécution: entraînez le modèle, appliquez-le pour combler les trous, et visualisez le résultat."
    ])

    # T600
    add_heading(doc, "4. Onglet 'T600' (Tslope, Baseline, Delta-T, T600)", level=1)
    add_paragraph(doc, (
        "Calculs des indicateurs propres au traitement du signal (Tslope, Baseline, Delta-T, T600). Sélectionnez les colonnes concernées, ajustez les paramètres et lancez le calcul."
    ))
    add_bullet(doc, [
        "Sélection des colonnes: choisissez les capteurs/mesures à traiter.",
        "Paramètres: configurez les fenêtres/paramètres spécifiques à chaque calcul.",
        "Résultats: les tables et graphiques sont mis à jour; export possible."
    ])

    # Tm&K
    add_heading(doc, "5. Onglet 'Tm&K' (Tm, sTm, Tmi, k)", level=1)
    add_paragraph(doc, (
        "Calculs supplémentaires (Tm, sTm, Tmi, k) à partir des données et étapes précédentes. "
        "Le flux d'utilisation est similaire: sélection, paramètres, calcul, puis visualisation/export."
    ))

    # Densité de flux
    add_heading(doc, "6. Onglet 'Densité de flux'", level=1)
    add_paragraph(doc, (
        "Calcule et visualise la densité de flux de sève à partir des résultats (ex: k) et colonnes associées. "
        "Sélectionnez les séries nécessaires, configurez les paramètres et lancez le calcul."
    ))

    # Agrégations
    add_heading(doc, "7. Onglet 'Agrégations'", level=1)
    add_paragraph(doc, (
        "Agrégez des colonnes numériques par période (Journalier, Hebdomadaire, Mensuel) avec une statistique (Moyenne ou Somme). "
        "Les dates 'Début' et 'Fin' se remplissent automatiquement aux bornes min/max de 'TIMESTAMP' du dataset."
    ))
    add_bullet(doc, [
        "Filtre de colonnes (préfixe): restreint la liste (ex: 'SF_').",
        "Sélection de colonnes: multi-sélection possible.",
        "Statistique & granularité: choisissez l'opération et la fréquence.",
        "Série combinée: ajoute la moyenne/somme des colonnes sélectionnées.",
        "Calculer et afficher: trace le graphique et remplit la table des résultats."
    ])

    # Visualisation des résultats
    add_heading(doc, "8. Onglet 'Visualisation des résultats'", level=1)
    add_paragraph(doc, (
        "Comparez visuellement plusieurs types de résultats calculés. Sélectionnez le ou les types, les colonnes, et choisissez le mode d'affichage (séries temporelles, boîtes, histogrammes)."
    ))
    add_bullet(doc, [
        "Types de résultats: Tslope, Baseline, Delta-T, T600, Tm, sTm, Tmi, k, Sap flow (scénarios).",
        "Sélections multiples: possibilité de combiner plusieurs types de résultats sur un même graphique.",
        "Axe double (optionnel): afficher certaines séries sur un axe Y droit avec normalisation visuelle.",
        "Statistiques rapides: tableau synthétique (moyenne, médiane, etc.) sur les colonnes affichées.",
        "Export: exportez les séries/affichages si besoin."
    ])

    # Statistiques
    add_heading(doc, "9. Onglet 'Statistiques'", level=1)
    add_paragraph(doc, (
        "Calcule des statistiques descriptives sur des colonnes sélectionnées (données principales ou résultats). "
        "Permet aussi de calculer des moyennes combinées par préfixe (ex: SF_)."
    ))
    add_bullet(doc, [
        "Sélection des colonnes: multi-sélection de colonnes numériques.",
        "Combinaison par préfixe: regroupe des capteurs partageant un préfixe (ex: 'SF_' ou 'T600_').",
        "Statistiques: Moyenne, Médiane, Écart-type, Min/Max, Quartiles, valeurs manquantes.",
        "Visualisations: Boîte à moustaches, Histogramme, Densité."
    ])

    # Sorties avancées
    add_heading(doc, "10. Onglet 'Sorties avancées'", level=1)
    add_paragraph(doc, (
        "Onglet dédié à des sorties spécifiques et post-traitements avancés. Selon la version, certaines fonctionnalités peuvent être en cours d'évolution."
    ))

    doc.save(doc_path)


if __name__ == "__main__":
    generate(os.path.join("docs", "TTDProcess_Guide.docx"))

