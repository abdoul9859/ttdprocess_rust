"""
Module pour le calcul du T600 (Delta T toutes les 30 minutes).
"""

import pandas as pd
import numpy as np
from typing import List, Dict, Union

def create_t600_dataframe(delta_t_data: pd.DataFrame) -> pd.DataFrame:
    """
    Extraire les valeurs de Delta T toutes les 30 minutes (T600).
    
    Args:
        delta_t_data: DataFrame contenant les données Delta T
        
    Returns:
        DataFrame avec les timestamps et les T600 calculés pour chaque capteur
    """
    # S'assurer que TIMESTAMP est au format datetime
    data = delta_t_data.copy()
    data['TIMESTAMP'] = pd.to_datetime(data['TIMESTAMP'])
    
    # Identifier les colonnes Delta T
    delta_t_cols = [col for col in data.columns if col.startswith('DeltaT_')]
    if not delta_t_cols:
        raise ValueError("Aucune colonne DeltaT_ trouvée dans les données.")
    
    # Convertir toutes les colonnes Delta T en numérique
    for col in delta_t_cols:
        # Use pd.to_numeric with errors='coerce' to handle non-numeric values
        data[col] = pd.to_numeric(data[col], errors='coerce')
    
    # Créer des colonnes pour les composants de l'heure
    data['minute'] = data['TIMESTAMP'].dt.minute
    data['second'] = data['TIMESTAMP'].dt.second
    
    # Filtrer pour ne garder que les timestamps toutes les 30 minutes exactes (0 et 30 minutes, 0 seconde)
    data_filtered = data[(data['minute'].isin([0, 30])) & (data['second'] == 0)].copy()
    
    # Supprimer les colonnes temporaires
    data_filtered = data_filtered.drop(['minute', 'second'], axis=1)
    
    # Renommer les colonnes Delta T en T600
    result = data_filtered.copy()
    for col in delta_t_cols:
        new_col = f"T600_{col[7:]}"  # Remplacer 'DeltaT_' par 'T600_'
        result = result.rename(columns={col: new_col})
    
    return result[['TIMESTAMP'] + [f"T600_{col[7:]}" for col in delta_t_cols]]
