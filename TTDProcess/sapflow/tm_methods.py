"""
Module pour les différentes méthodes de calcul de Tm
"""

import pandas as pd
import numpy as np
from sklearn.linear_model import LinearRegression
from typing import Dict, List, Union
from datetime import datetime, timedelta

def calculate_tm_default(t600_data: pd.DataFrame, nb_max_points: int = 1) -> pd.DataFrame:
    """
    Calcule Tm (moyenne des N maximums de T600 entre 20h et 8h) pour chaque nuit.
    
    Args:
        t600_data (pd.DataFrame): DataFrame contenant les données T600 avec une colonne TIMESTAMP
        nb_max_points (int): Nombre de points maximaux à utiliser (1 ou 3)
        
    Returns:
        pd.DataFrame: DataFrame avec une ligne par nuit et les valeurs Tm pour chaque capteur
    """
    # Vérification des paramètres
    if nb_max_points not in [1, 3]:
        raise ValueError("nb_max_points doit être égal à 1 ou 3")
    
    # Vérification de la présence de la colonne TIMESTAMP
    if 'TIMESTAMP' not in t600_data.columns:
        raise ValueError("La colonne TIMESTAMP est requise dans les données T600")
    
    # Conversion du TIMESTAMP en datetime si nécessaire
    data = t600_data.copy()
    data['TIMESTAMP'] = pd.to_datetime(data['TIMESTAMP'])
    
    # Identifier les colonnes T600
    t600_cols = [col for col in data.columns if col.startswith('T600_')]
    if not t600_cols:
        raise ValueError("Aucune colonne T600_ trouvée dans les données")
    
    # Ajouter une colonne pour la nuit (de 20h à 8h le lendemain)
    data['Night'] = data['TIMESTAMP'].apply(
        lambda x: x.date() if x.hour >= 20 else (x - pd.Timedelta(days=1)).date()
    )
    
    # Filtrer les données entre 20h et 8h
    night_data = data[
        ((data['TIMESTAMP'].dt.hour >= 20) | (data['TIMESTAMP'].dt.hour < 8))
    ]
    
    # Initialiser un DataFrame pour stocker les résultats
    result_data = []
    
    # Pour chaque nuit et chaque capteur, calculer la moyenne des N valeurs maximales
    for night, night_group in night_data.groupby('Night'):
        night_result = {'Night': night}
        
        for col in t600_cols:
            # Trier les valeurs en ordre décroissant et prendre les N plus grandes
            top_values = night_group[col].nlargest(nb_max_points)
            
            # Calculer la moyenne des top_values (ou moins si moins de valeurs disponibles)
            night_result[f'Tm_{col[5:]}'] = top_values.mean()
        
        result_data.append(night_result)
    
    # Créer le DataFrame final
    tm_data = pd.DataFrame(result_data)
    
    # Conversion de la colonne Night en TIMESTAMP (début de la nuit à 20h)
    tm_data['TIMESTAMP'] = pd.to_datetime(tm_data['Night']) + pd.Timedelta(hours=20)
    
    # Sélectionner les colonnes appropriées pour le résultat
    tm_cols = {col: f'Tm_{col[5:]}' for col in t600_cols}
    
    return tm_data[['TIMESTAMP'] + list(tm_cols.values())]

def calculate_tm_moving_window(t600_data: pd.DataFrame, 
                             window_hours: int = 12) -> pd.DataFrame:
    """
    Calcule Tm en utilisant une fenêtre glissante.
    
    Args:
        t600_data (pd.DataFrame): DataFrame contenant les données T600
        window_hours (int): Taille de la fenêtre en heures
        
    Returns:
        pd.DataFrame: DataFrame avec les valeurs Tm calculées
    """
    data = t600_data.copy()
    data['TIMESTAMP'] = pd.to_datetime(data['TIMESTAMP'])
    
    # Identifier les colonnes T600
    t600_cols = [col for col in data.columns if col.startswith('T600_')]
    if not t600_cols:
        raise ValueError("Aucune colonne T600_ trouvée dans les données")
    
    result = pd.DataFrame({'TIMESTAMP': data['TIMESTAMP']})
    
    for t600_col in t600_cols:
        tm_values = []
        for i in range(len(data)):
            current_time = data['TIMESTAMP'].iloc[i]
            window_start = current_time - pd.Timedelta(hours=window_hours//2)
            window_end = current_time + pd.Timedelta(hours=window_hours//2)
            
            window_mask = (data['TIMESTAMP'] >= window_start) & \
                         (data['TIMESTAMP'] <= window_end)
            window_data = data.loc[window_mask, t600_col]
            
            tm_values.append(window_data.max())
        
        result[f'Tm_{t600_col[5:]}'] = tm_values
    
    return result

def calculate_tm_predawn(t600_data: pd.DataFrame,
                        start_hour: int = 3,
                        end_hour: int = 5) -> pd.DataFrame:
    """
    Calcule Tm en utilisant la période pré-aube.
    
    Args:
        t600_data (pd.DataFrame): DataFrame contenant les données T600
        start_hour (int): Heure de début de la période pré-aube
        end_hour (int): Heure de fin de la période pré-aube
        
    Returns:
        pd.DataFrame: DataFrame avec les valeurs Tm calculées
    """
    data = t600_data.copy()
    data['TIMESTAMP'] = pd.to_datetime(data['TIMESTAMP'])
    
    # Identifier les colonnes T600
    t600_cols = [col for col in data.columns if col.startswith('T600_')]
    if not t600_cols:
        raise ValueError("Aucune colonne T600_ trouvée dans les données")
    
    result = pd.DataFrame({'TIMESTAMP': data['TIMESTAMP']})
    
    # Pour chaque capteur
    for t600_col in t600_cols:
        tm_values = []
        current_tm = None
        
        # Pour chaque timestamp
        for timestamp in data['TIMESTAMP']:
            # Si on est dans la période pré-aube
            if start_hour <= timestamp.hour < end_hour:
                # Calculer un nouveau Tm
                day_mask = (data['TIMESTAMP'].dt.date == timestamp.date())
                predawn_mask = day_mask & \
                             (data['TIMESTAMP'].dt.hour >= start_hour) & \
                             (data['TIMESTAMP'].dt.hour < end_hour)
                current_tm = data.loc[predawn_mask, t600_col].max()
            
            tm_values.append(current_tm)
        
        result[f'Tm_{t600_col[5:]}'] = tm_values
    
    return result


def calculate_tm_double_regression(t600_data: pd.DataFrame,
                                   vpd_threshold: float = 0.0,
                                   min_points: int = 7,
                                   smooth: str = 'mean') -> pd.DataFrame:
    """
    Calcule Tm (enveloppe supérieure lissée des maxima nocturnes) par "double régression".
    Principe (adapté de la méthode double passe utilisée pour DT_max):
      1) Construire, pour chaque capteur T600_*, une série journalière des maxima
         sur la fenêtre nocturne (20h → 8h du lendemain) — ceci donne une valeur par jour.
      2) Première régression (lissage 1) : moyenne glissante (window = min_points jours)
         sur la série journalière.
      3) Filtrage : mettre en NaN les jours dont le maximum est sous la courbe lissée 1
         (on ne garde que l'enveloppe supérieure locale).
      4) Deuxième régression (lissage 2) : moyenne glissante sur la série filtrée pour
         obtenir l'enveloppe supérieure lissée = Tm final.
    Notes:
      - vpd_threshold est présent pour compatibilité avec l'UI mais n'est pas utilisé ici.
      - min_points représente la fenêtre du lissage (en jours). Valeur conseillée: 5–15.
    Retourne un DataFrame avec une ligne par jour (timestamp fixé à 20:00 de chaque jour)
    et des colonnes Tm_* (une par capteur).
    """
    if 'TIMESTAMP' not in t600_data.columns:
        raise ValueError("La colonne TIMESTAMP est requise dans les données T600")

    data = t600_data.copy()
    data['TIMESTAMP'] = pd.to_datetime(data['TIMESTAMP'])

    # Colonnes T600
    t600_cols = [col for col in data.columns if col.startswith('T600_')]
    if not t600_cols:
        raise ValueError("Aucune colonne T600_ trouvée dans les données")

    # Série journalière des maxima nocturnes (20h -> 8h du lendemain)
    # Associer chaque point à sa "nuit" (date du jour à 20:00)
    night_key = np.where(
        data['TIMESTAMP'].dt.hour >= 20,
        data['TIMESTAMP'].dt.normalize(),
        (data['TIMESTAMP'] - pd.Timedelta(days=1)).dt.normalize()
    )
    data = data.assign(Night=pd.to_datetime(night_key))

    # Agréger par nuit: maximum nocturne pour chaque capteur
    grouped = data.groupby('Night')[t600_cols].max()
    # Index -> TIMESTAMP fixé à 20:00 du jour
    tm_index = pd.to_datetime(grouped.index) + pd.Timedelta(hours=20)
    daily_df = grouped.copy()
    daily_df.index = tm_index

    # Fenêtre de lissage (au moins 3)
    window = max(3, int(min_points))

    # Appliquer la double passe par colonne
    result = pd.DataFrame({'TIMESTAMP': daily_df.index})
    use_median = (str(smooth).lower().startswith('med'))
    for col in t600_cols:
        series = daily_df[col].astype(float)
        # 1ère passe: lissage centré (moyenne ou médiane)
        if use_median:
            first_smooth = series.rolling(window=window, min_periods=max(1, window // 2), center=True).median()
        else:
            first_smooth = series.rolling(window=window, min_periods=max(1, window // 2), center=True).mean()
        # Filtrage: ne garder que l'enveloppe supérieure
        filtered = series.where(series >= first_smooth)
        # 2e passe: lissage centré sur la série filtrée
        if use_median:
            second_smooth = filtered.rolling(window=window, min_periods=1, center=True).median()
        else:
            second_smooth = filtered.rolling(window=window, min_periods=1, center=True).mean()
        # Remplissages raisonnables
        tm_series = second_smooth.fillna(method='ffill').fillna(method='bfill')
        result[f'Tm_{col[5:]}'] = tm_series.values

    return result

def calculate_tm_vpd_par(t600_data: pd.DataFrame,
                        vpd_par_data: pd.DataFrame,
                        vpd_col: str,
                        par_col: str,
                        vpd_threshold: float = 0.6,
                        par_threshold: float = 10.0) -> pd.DataFrame:
    """
    Calcule Tm en utilisant les seuils VPD et PAR pour déterminer les conditions de non-flux.
    
    Cette méthode identifie les périodes de non-flux basées sur des seuils de VPD et PAR,
    puis calcule la température maximale (Tm) atteinte durant ces périodes pour chaque jour.
    
    Args:
        t600_data (pd.DataFrame): DataFrame contenant les données T600 avec TIMESTAMP
        vpd_par_data (pd.DataFrame): DataFrame contenant les données VPD et PAR avec TIMESTAMP
        vpd_col (str): Nom de la colonne VPD
        par_col (str): Nom de la colonne PAR
        vpd_threshold (float): Seuil VPD (kPa) - en dessous = condition de non-flux
        par_threshold (float): Seuil PAR (μmol/m²/s) - en dessous = condition de non-flux
        
    Returns:
        pd.DataFrame: DataFrame avec les valeurs Tm calculées
    """
    # Vérifications des colonnes requises
    if vpd_col not in vpd_par_data.columns:
        raise ValueError(f"La colonne {vpd_col} n'est pas présente dans les données VPD/PAR")
    if par_col not in vpd_par_data.columns:
        raise ValueError(f"La colonne {par_col} n'est pas présente dans les données VPD/PAR")
    if 'TIMESTAMP' not in t600_data.columns:
        raise ValueError("La colonne TIMESTAMP est requise dans les données T600")
    if 'TIMESTAMP' not in vpd_par_data.columns:
        raise ValueError("La colonne TIMESTAMP est requise dans les données VPD/PAR")
    
    # Copier et préparer les données
    t600_data = t600_data.copy()
    vpd_par_data = vpd_par_data.copy()
    t600_data['TIMESTAMP'] = pd.to_datetime(t600_data['TIMESTAMP'])
    vpd_par_data['TIMESTAMP'] = pd.to_datetime(vpd_par_data['TIMESTAMP'])
    
    # Identifier les colonnes T600
    t600_cols = [col for col in t600_data.columns if col.startswith('T600_')]
    if not t600_cols:
        raise ValueError("Aucune colonne T600_ trouvée dans les données")
    
    # Fusionner les données T600 avec VPD/PAR sur TIMESTAMP
    merged_data = pd.merge_asof(
        t600_data.sort_values('TIMESTAMP'),
        vpd_par_data[['TIMESTAMP', vpd_col, par_col]].sort_values('TIMESTAMP'),
        on='TIMESTAMP',
        direction='nearest'
    )
    
    # Créer un masque pour les conditions de non-flux
    # Non-flux = VPD faible ET PAR faible (conditions nocturnes ou très tôt le matin)
    no_flux_mask = (merged_data[vpd_col] <= vpd_threshold) & (merged_data[par_col] <= par_threshold)
            
    # Filtrer les données pour les conditions de non-flux
    no_flux_data = merged_data[no_flux_mask].copy()
    
    if no_flux_data.empty:
        raise ValueError(f"Aucune donnée ne satisfait les conditions de non-flux (VPD <= {vpd_threshold} et PAR <= {par_threshold})")
    
    # Ajouter une colonne de date pour grouper par jour
    no_flux_data['Date'] = no_flux_data['TIMESTAMP'].dt.date
    
    # Initialiser le DataFrame résultat
    result_data = []
    
    # Pour chaque jour, calculer Tm (température maximale en conditions de non-flux)
    for date, day_group in no_flux_data.groupby('Date'):
        day_result = {'Date': date}
        
        for col in t600_cols:
            if col in day_group.columns and not day_group[col].isna().all():
                # Calculer la température maximale pour ce capteur ce jour-là en conditions de non-flux
                day_result[f'Tm_{col[5:]}'] = day_group[col].max()
            else:
                # Si pas de données valides, utiliser NaN
                day_result[f'Tm_{col[5:]}'] = np.nan
        
        result_data.append(day_result)
    
    # Créer le DataFrame final
    tm_data = pd.DataFrame(result_data)
    
    if tm_data.empty:
        raise ValueError("Aucune donnée Tm n'a pu être calculée.")
    
    # Conversion de la colonne Date en TIMESTAMP (début de la journée à minuit)
    tm_data['TIMESTAMP'] = pd.to_datetime(tm_data['Date'])
    
    # Sélectionner les colonnes pour le résultat final
    tm_cols = [f'Tm_{col[5:]}' for col in t600_cols]
    result_cols = ['TIMESTAMP'] + [col for col in tm_cols if col in tm_data.columns]
    
    return tm_data[result_cols]
