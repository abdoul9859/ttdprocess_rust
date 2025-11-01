"""
Utilities for checking and correcting timestamps in data files.
"""

import pandas as pd
import numpy as np
from datetime import datetime, timedelta
from typing import List, Dict, Union, Tuple

def check_timestamp_pattern_df(data: pd.DataFrame, date_column: str) -> Dict[str, Union[bool, str, List[str]]]:
    """
    Check the timestamp pattern in a DataFrame.
    
    Args:
        data: DataFrame containing the timestamps
        date_column: Name of the timestamp column
        
    Returns:
        A dictionary containing:
            - is_valid (bool): Whether the pattern is correct
            - message (str): Confirmation message if valid
            - errors (List[str]): List of error messages if invalid
    """
    try:
        timestamps = pd.to_datetime(data[date_column])
        
        # Expected time differences in seconds
        expected_diffs = [30, 30, 60, 180, 300, 30, 30, 60, 180, 300, 600]
        
        if len(timestamps) < len(expected_diffs):
            return {
                "is_valid": False,
                "message": "Pas assez de timestamps pour vérifier le modèle complet."
            }
        
        # Calculate actual time differences in seconds
        actual_diffs = np.diff(timestamps.astype(np.int64)) / 1e9
        errors = []
        
        for i in range(len(actual_diffs)):
            expected_index = i % len(expected_diffs)
            if abs(actual_diffs[i] - expected_diffs[expected_index]) > 1:  # 1 second tolerance
                error_msg = (
                    f"Anomalie détectée à la ligne {i + 1}. "
                    f"Différence attendue : {expected_diffs[expected_index]}, "
                    f"Différence réelle : {actual_diffs[i]:.2f}"
                )
                errors.append(error_msg)
        
        if not errors:
            return {
                "is_valid": True,
                "message": "Aucune anomalie détectée. Le modèle de timestamps est correct."
            }
        else:
            return {
                "is_valid": False,
                "errors": errors
            }
            
    except Exception as e:
        return {
            "is_valid": False,
            "message": f"Erreur lors de la vérification des timestamps: {str(e)}"
        }

def check_timestamp_pattern(file_path_or_df: Union[str, pd.DataFrame], date_column: str = None) -> Dict[str, Union[bool, str, List[str]]]:
    """
    Check the timestamp pattern in an Excel file or DataFrame.
    
    Args:
        file_path_or_df: Path to the Excel file or DataFrame containing the timestamps
        date_column: Name of the timestamp column (required if input is DataFrame)
        
    Returns:
        A dictionary containing:
            - is_valid (bool): Whether the pattern is correct
            - message (str): Confirmation message if valid
            - errors (List[str]): List of error messages if invalid
    """
    try:
        if isinstance(file_path_or_df, str):
            # Read timestamps from the second sheet, starting from row 5
            data = pd.read_excel(file_path_or_df, sheet_name=1, header=None, skiprows=4)
            return check_timestamp_pattern_df(data, data.columns[0])
        elif isinstance(file_path_or_df, pd.DataFrame):
            if date_column is None:
                raise ValueError("date_column doit être spécifié lorsqu'un DataFrame est fourni")
            return check_timestamp_pattern_df(file_path_or_df, date_column)
        else:
            raise ValueError("L'entrée doit être un chemin de fichier (str) ou un DataFrame")
            
    except Exception as e:
        return {
            "is_valid": False,
            "message": f"Erreur lors de la lecture des données: {str(e)}"
        }

def add_missing_dates_and_interpolate(
    data: pd.DataFrame,
    date_column: str,
    pattern: List[int]
) -> pd.DataFrame:
    """
    Version optimisée (sans concat successifs) pour corriger le pattern et interpoler.
    - Construit une timeline attendue via une liste Python (append), puis aligne les données.
    - Complexité ~O(n), bien plus rapide que des concaténations répétées.
    """
    if date_column not in data.columns:
        raise ValueError(f"La colonne {date_column} n'existe pas dans le DataFrame.")

    df = data.copy()
    df[date_column] = pd.to_datetime(df[date_column])
    df = df.sort_values(date_column).reset_index(drop=True)
    ts = df[date_column].values

    if len(ts) == 0:
        return df

    pat = pattern or [30,30,60,180,300,30,30,60,180,300,600]
    pat_len = len(pat)

    # Construire la timeline attendue (liste) sans concat de DataFrames
    expected_times = [ts[0]]
    pat_idx = 0

    for i in range(1, len(ts)):
        curr = ts[i]
        prev = expected_times[-1]
        # Ajouter les timestamps manquants selon le pattern
        while (curr - prev).astype('timedelta64[s]').astype(int) > pat[pat_idx] + 1:
            prev = prev + np.timedelta64(pat[pat_idx], 's')
            expected_times.append(prev)
            pat_idx = (pat_idx + 1) % pat_len
        # Ajouter l'observation courante
        expected_times.append(curr)
        pat_idx = (pat_idx + 1) % pat_len

    # Créer un nouveau DataFrame indexé par la timeline complète
    timeline = pd.DataFrame({date_column: pd.to_datetime(expected_times)})
    timeline.set_index(date_column, inplace=True)

    base = df.set_index(date_column)
    # Aligner les données originales sur la timeline (les lignes insérées seront NaN)
    aligned = timeline.join(base, how='left')

    # Interpolation sur colonnes numériques uniquement
    num_cols = aligned.select_dtypes(include=[np.number]).columns
    if len(num_cols) > 0:
        aligned[num_cols] = aligned[num_cols].interpolate(method='linear')

    aligned.reset_index(inplace=True)
    return aligned


def align_timestamps_to_hour_pattern(
    data: pd.DataFrame,
    date_column: str,
    pattern: List[int]
) -> pd.DataFrame:
    """
    Remplace tous les timestamps par une séquence "correcte" basée sur le motif,
    ancrée à la première heure du fichier.

    - t_anchor = floor(TIMESTAMP[0] à l'heure)
    - TIMESTAMP[0] := t_anchor
    - TIMESTAMP[i] := TIMESTAMP[i-1] + pattern[(i-1) % len(pattern)]

    Longueur conservée: on ne crée ni ne supprime de lignes (on remplace les TIMESTAMP).
    """
    if date_column not in data.columns:
        raise ValueError(f"La colonne {date_column} n'existe pas dans le DataFrame.")

    df = data.copy()
    df[date_column] = pd.to_datetime(df[date_column], errors='coerce')
    if df[date_column].isna().all():
        return df

    pat = pattern or [30,30,60,180,300,30,30,60,180,300,600]
    pat_len = len(pat)

    # Ancrer au tout premier timestamp du fichier (arrondi à la minute, secondes=0)
    t0 = pd.to_datetime(df[date_column].iloc[0]).floor('min')
    expected = [t0]
    for i in range(1, len(df)):
        step = pat[(i-1) % pat_len]
        expected.append(expected[-1] + pd.Timedelta(seconds=step))

    df[date_column] = expected
    return df
