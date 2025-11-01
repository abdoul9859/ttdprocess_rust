"""
Module pour la gestion et la vérification des timestamps
"""

import pandas as pd
from datetime import datetime, timedelta
import numpy as np
from typing import List

def check_timestamp_pattern(file_path: str) -> dict:
    """
    Vérifie le modèle de timestamps dans un fichier Excel.
    
    Cette fonction lit la première colonne de la deuxième feuille d'un fichier Excel
    à partir de la cinquième ligne et vérifie si les timestamps suivent le modèle attendu.
    Elle rapporte les anomalies détectées ou confirme si aucune anomalie n'est trouvée.
    
    Args:
        file_path (str): Chemin vers le fichier Excel
    
    Returns:
        dict: Dictionnaire contenant:
            - is_valid (bool): Indique si le modèle est correct
            - message (str): Message de confirmation si valide
            - errors (list): Liste des anomalies si non valide
    """
    try:
        # Lecture des timestamps (première colonne, deuxième feuille, à partir de la 5ème ligne)
        timestamps = pd.read_excel(file_path, sheet_name=1, header=None, skiprows=4, usecols=[0])[0]
        
        # Conversion en datetime
        timestamps = pd.to_datetime(timestamps)
        
        # Modèle attendu des différences en secondes
        expected_diffs = [30, 30, 60, 180, 300, 30, 30, 60, 180, 300, 600]
        n = len(timestamps)
        
        if n < len(expected_diffs):
            return {
                'is_valid': False,
                'message': "Pas assez de timestamps pour vérifier le modèle complet."
            }
        
        # Calcul des différences réelles en secondes
        actual_diffs = np.diff(timestamps.astype(np.int64)) / 1e9
        errors = []
        
        # Vérification des différences
        for i in range(n - 1):
            expected_index = i % len(expected_diffs)
            # Tolérance d'1 seconde
            if abs(actual_diffs[i] - expected_diffs[expected_index]) > 1:
                error_msg = (f"Anomalie détectée à la ligne {i + 5}. "
                           f"Différence attendue : {expected_diffs[expected_index]}, "
                           f"Différence réelle : {actual_diffs[i]:.2f}")
                errors.append(error_msg)
        
        is_valid = len(errors) == 0
        
        if is_valid:
            return {
                'is_valid': True,
                'message': "Aucune anomalie détectée. Le modèle de timestamps est correct."
            }
        else:
            return {
                'is_valid': False,
                'errors': errors
            }
            
    except Exception as e:
        return {
            'is_valid': False,
            'message': f"Erreur lors de la lecture du fichier: {str(e)}"
        }

def add_missing_dates_and_interpolate(df: pd.DataFrame, timestamp_col: str) -> pd.DataFrame:
    """
    Ajoute les timestamps manquants et interpole les données manquantes.
    
    Args:
        df (pd.DataFrame): DataFrame contenant les données
        timestamp_col (str): Nom de la colonne contenant les timestamps
    
    Returns:
        pd.DataFrame: DataFrame avec les timestamps complétés et les données interpolées
    """
    # Conversion de la colonne timestamp en datetime si nécessaire
    df[timestamp_col] = pd.to_datetime(df[timestamp_col])
    
    # Tri par timestamp
    df = df.sort_values(timestamp_col)
    
    # Création d'une série temporelle complète
    time_range = pd.date_range(start=df[timestamp_col].min(),
                             end=df[timestamp_col].max(),
                             freq='30S')  # Fréquence de 30 secondes
    
    # Réindexation avec la nouvelle série temporelle
    df_reindexed = df.set_index(timestamp_col).reindex(time_range)
    
    # Interpolation des valeurs manquantes
    df_interpolated = df_reindexed.interpolate(method='linear')
    
    # Réinitialisation de l'index pour avoir le timestamp comme colonne
    df_interpolated = df_interpolated.reset_index()
    df_interpolated = df_interpolated.rename(columns={'index': timestamp_col})
    
    return df_interpolated

def add_missing_dates(data: pd.DataFrame,
                     date_column: str,
                     pattern: List[int]) -> pd.DataFrame:
    """
    Ajoute les dates manquantes dans un DataFrame en fonction d'un pattern temporel.
    
    Args:
        data (pd.DataFrame): DataFrame contenant les données
        date_column (str): Nom de la colonne des timestamps
        pattern (List[int]): Liste des écarts de temps en secondes
    
    Returns:
        pd.DataFrame: DataFrame avec les dates manquantes ajoutées
    
    Raises:
        ValueError: Si la colonne date_column n'existe pas dans le DataFrame
    """
    # Vérification de l'existence de la colonne date_column
    if date_column not in data.columns:
        raise ValueError(f"La colonne {date_column} n'existe pas dans le DataFrame.")
    
    # Tri des données par timestamp
    data = data.sort_values(date_column)
    
    # Conversion de la colonne des dates en datetime
    data[date_column] = pd.to_datetime(data[date_column], utc=True)
    
    # Initialisation du DataFrame corrigé
    corrected_data = pd.DataFrame(columns=data.columns)
    corrected_data = pd.concat([corrected_data, data.iloc[[0]]], ignore_index=True)
    pattern_index = 0
    
    # Parcours des données pour détecter et corriger les écarts
    for i in range(1, len(data)):
        current_time = data[date_column].iloc[i]
        previous_time = corrected_data[date_column].iloc[-1]
        expected_diff = pattern[pattern_index]
        actual_diff = (current_time - previous_time).total_seconds()
        
        if abs(actual_diff - expected_diff) > 1:  # Tolérance d'1 seconde
            # Ajout des timestamps manquants
            while (current_time - previous_time).total_seconds() > expected_diff:
                new_time = previous_time + pd.Timedelta(seconds=expected_diff)
                new_row = pd.DataFrame({col: [np.nan] for col in data.columns})
                new_row[date_column] = new_time
                corrected_data = pd.concat([corrected_data, new_row], ignore_index=True)
                previous_time = new_time
                pattern_index = (pattern_index + 1) % len(pattern)
                expected_diff = pattern[pattern_index]
        
        # Ajout de la ligne courante
        corrected_data = pd.concat([corrected_data, data.iloc[[i]]], ignore_index=True)
        pattern_index = (pattern_index + 1) % len(pattern)
    
    return corrected_data

def add_missing_dates_and_interpolate_pattern(
    data: pd.DataFrame,
    date_column: str,
    pattern: List[int]
) -> pd.DataFrame:
    """
    Version explicite basée sur un pattern pour ajouter les dates manquantes,
    corriger les anomalies de timestamps et interpoler les valeurs numériques.

    Cette fonction est équivalente à l'implémentation basée sur `pattern` ci-dessus
    et est fournie sous un nom distinct pour éviter toute collision de nom avec
    la version à deux arguments utilisée par `main.py`.

    Args:
        data (pd.DataFrame): Données d'entrée
        date_column (str): Nom de la colonne des timestamps
        pattern (List[int]): Pattern d'écarts de temps en secondes

    Returns:
        pd.DataFrame: Données corrigées et interpolées
    """
    # Ajout des dates manquantes selon le pattern
    corrected_data = add_missing_dates(data, date_column, pattern)
    
    # Interpolation linéaire pour chaque colonne numérique
    numeric_cols = corrected_data.select_dtypes(include=np.number).columns
    for col in numeric_cols:
        corrected_data[col] = corrected_data[col].interpolate(method='linear')
    
    return corrected_data


# (Supprimé) La version 3-arguments `add_missing_dates_and_interpolate(...)` a été
# retirée pour éviter le conflit de nom. Utilisez `add_missing_dates_and_interpolate_pattern(...)`
# lorsque vous souhaitez fournir explicitement un `pattern`.
