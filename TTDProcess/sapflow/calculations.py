"""
Module contenant les fonctions de calcul pour le traitement des données de flux de sève
"""

import pandas as pd
import numpy as np
from typing import List, Union
import re
from datetime import timedelta
from sklearn.linear_model import LinearRegression
from sklearn.ensemble import RandomForestRegressor
from multiprocessing import Pool, cpu_count
from functools import partial
import warnings

# Import optionnel de psutil pour les informations système avancées
try:
    import psutil
    PSUTIL_AVAILABLE = True
except ImportError:
    PSUTIL_AVAILABLE = False
    warnings.warn("psutil non disponible. Fonctionnalités de détection système limitées.")

def ensure_numeric_columns(data: pd.DataFrame, columns: List[str]) -> pd.DataFrame:
    """
    Ensure that the specified columns in the DataFrame are numeric type.
    
    Args:
        data (pd.DataFrame): DataFrame containing the data
        columns (List[str]): List of column names to convert to numeric
        
    Returns:
        pd.DataFrame: DataFrame with the specified columns converted to numeric
    """
    result = data.copy()
    for col in columns:
        if col in result.columns:
            result[col] = pd.to_numeric(result[col], errors='coerce')
    return result

def calculate_tslope(data: pd.DataFrame) -> pd.DataFrame:
    """
    Calcule le Tslope pour les capteurs SF.
    
    Args:
        data (pd.DataFrame): DataFrame contenant les données, avec les colonnes TIMESTAMP et SF_*
    
    Returns:
        pd.DataFrame: DataFrame avec les timestamps et les Tslopes calculés pour chaque groupe
    """
    # Conversion du TIMESTAMP en datetime si nécessaire
    data = data.copy()
    data['TIMESTAMP'] = pd.to_datetime(data['TIMESTAMP'])
    
    # Identification des colonnes SF
    sf_cols = [col for col in data.columns if col.startswith('SF_')]
    
    if not sf_cols:
        print("Aucune colonne SF_ trouvée!")
        return pd.DataFrame({'TIMESTAMP': data['TIMESTAMP']})
    
    # Ensure SF columns are numeric
    data = ensure_numeric_columns(data, sf_cols)
    
    # Initialisation du DataFrame de résultats avec tous les timestamps originaux
    result = pd.DataFrame({'TIMESTAMP': data['TIMESTAMP']})
    
    # Initialisation des colonnes Tslope avec NaN
    for col in sf_cols:
        result[f'Tslope_{col}'] = np.nan
    
    # Calcul des Tslopes pour chaque ligne de données
    for i in range(len(data) - 1):
        current_time = data.iloc[i]['TIMESTAMP']
        next_time = data.iloc[i + 1]['TIMESTAMP']
        
        # Calculer la différence de temps en secondes
        time_diff = (next_time - current_time).total_seconds()
        
        # Si la différence est d'environ 20 minutes (1200 secondes ± 60 secondes)
        if 1140 <= time_diff <= 1260:
            current_values = data.iloc[i][sf_cols]
            next_values = data.iloc[i + 1][sf_cols]
            
            # Calculer le Tslope
            tslope_values = (next_values - current_values) / time_diff
            
            # Assigner les valeurs à la ligne actuelle
            for j, col in enumerate(sf_cols):
                result.iloc[i, result.columns.get_loc(f'Tslope_{col}')] = tslope_values.iloc[j]
    
    return result

def calculate_baseline(data: pd.DataFrame, tslope_data: pd.DataFrame, pattern: List[int]) -> pd.DataFrame:
    """
    Calcule la baseline en utilisant les valeurs Tslope et le pattern de timestep.
    La baseline est calculée comme : baseline_précédente + (tslope * timestep)
    Aux points 300s (2ème occurrence) et 600s, on copie la valeur SF directement.
    
    Args:
        data (pd.DataFrame): DataFrame contenant les données avec TIMESTAMP et colonnes SF_
        tslope_data (pd.DataFrame): DataFrame contenant les Tslope calculés
        pattern (List[int]): Liste des timesteps à utiliser [30,30,60,180,300,30,30,60,180,300,600]
        
    Returns:
        pd.DataFrame: DataFrame avec les valeurs de baseline calculées
    """
    # Vérification des données d'entrée
    if 'TIMESTAMP' not in data.columns:
        raise ValueError("La colonne TIMESTAMP est requise")
        
    # Création du DataFrame résultat
    result = pd.DataFrame()
    data = data.copy()
    tslope_data = tslope_data.copy()
    
    result['TIMESTAMP'] = data['TIMESTAMP'].copy()
    
    # Identification des colonnes SF_
    sf_cols = [col for col in data.columns if col.startswith('SF_')]
    if not sf_cols:
        raise ValueError("Aucune colonne SF_ trouvée dans les données")
    
    # Ensure SF columns and tslope columns are numeric
    data = ensure_numeric_columns(data, sf_cols)
    tslope_cols = [f'Tslope_{col}' for col in sf_cols]
    tslope_data = ensure_numeric_columns(tslope_data, tslope_cols)
    
    # Pour chaque colonne SF_, calculer Delta T
    for sf_col in sf_cols:
        # Le nom de la colonne baseline correspondante (sans le SF_)
        baseline_col = f'Baseline_{sf_col[3:]}'
        delta_col = f'DeltaT_{sf_col[3:]}'
        
        # Initialisation de la colonne baseline
        result[baseline_col] = pd.Series([None] * len(data))
        
        # La première valeur est toujours la valeur SF
        result.iloc[0, result.columns.get_loc(baseline_col)] = data.iloc[0][sf_col]
        
        # Pour chaque point de données suivant
        pattern_pos = 0
        found_first_300 = False  # Pour détecter le premier 300
        
        for i in range(1, len(data)):
            current_timestep = pattern[pattern_pos]
            
            # Détecter si c'est le deuxième 300s ou le 600s
            is_second_300 = current_timestep == 300 and found_first_300
            is_600 = current_timestep == 600
            
            if current_timestep == 300 and not found_first_300:
                found_first_300 = True
                
            if is_second_300 or is_600:
                # Copier la valeur SF directement
                result.iloc[i, result.columns.get_loc(baseline_col)] = data.iloc[i][sf_col]
            else:
                # Calculer baseline = baseline_précédente + (tslope * timestep)
                prev_baseline = result.iloc[i-1][baseline_col]
                tslope = tslope_data.iloc[i][f'Tslope_{sf_col}']
                
                if pd.notna(prev_baseline) and pd.notna(tslope):
                    new_baseline = prev_baseline + (tslope * current_timestep)
                    result.iloc[i, result.columns.get_loc(baseline_col)] = new_baseline
            
            # Mise à jour de la position dans le pattern
            pattern_pos = (pattern_pos + 1) % len(pattern)
            # Réinitialiser found_first_300 quand on revient au début du pattern
            if pattern_pos == 0:
                found_first_300 = False
    
    return result

def calculate_baseline_tc(data: pd.DataFrame,
                        tslope_data: pd.DataFrame,
                        pattern: List[int]) -> pd.DataFrame:
    """
    Calcule la Baseline (Tbaseline) pour les capteurs TC.
    
    Args:
        data (pd.DataFrame): DataFrame contenant les données originales, avec les colonnes TIMESTAMP et TC
        tslope_data (pd.DataFrame): DataFrame contenant les Tslopes calculés
        pattern (List[int]): Liste des intervalles de temps en secondes
    
    Returns:
        pd.DataFrame: DataFrame avec les timestamps et les Tbaselines calculés
    
    Raises:
        ValueError: Si des colonnes Tslope sont manquantes
    """
    # Conversion du TIMESTAMP en datetime si nécessaire
    data['TIMESTAMP'] = pd.to_datetime(data['TIMESTAMP'])
    
    # Création de la colonne timestep
    data['timestep'] = pd.Series(pattern * (len(data) // len(pattern) + 1))[:len(data)]
    
    # Identification des colonnes TC
    tc_cols = [col for col in data.columns if col.startswith('TC_')]
    
    # Vérification des colonnes Tslope correspondantes
    tslope_cols = [f'Tslope_{col}' for col in tc_cols]
    missing_tslope_cols = [col for col in tslope_cols if col not in tslope_data.columns]
    if missing_tslope_cols:
        raise ValueError(f"Colonnes Tslope manquantes : {', '.join(missing_tslope_cols)}")
    
    # Fusion des données avec les Tslopes
    data_with_tslope = pd.merge(data, tslope_data, on='TIMESTAMP')
    
    # Initialisation du DataFrame de résultats
    result = pd.DataFrame({'TIMESTAMP': data['TIMESTAMP']})
    
    # Calcul de Tbaseline pour chaque colonne TC
    for tc_col in tc_cols:
        tslope_col = f'Tslope_{tc_col}'
        baseline_col = f'Tbaseline_{tc_col}'
        
        # Vérification des colonnes nécessaires
        if not all(col in data_with_tslope.columns for col in [tc_col, tslope_col]):
            print(f"Warning: Colonnes manquantes pour {tc_col}. Calcul de Tbaseline ignoré.")
            continue
        
        # Conversion en numérique et remplacement des valeurs non numériques par NA
        tc_values = pd.to_numeric(data_with_tslope[tc_col], errors='coerce')
        tslope_values = pd.to_numeric(data_with_tslope[tslope_col], errors='coerce')
        timestep_values = data_with_tslope['timestep'].astype(float)
        
        # Calcul des valeurs de baseline
        baseline_values = np.zeros(len(tc_values))
        cumulative_timestep = 0
        last_baseline = tc_values.iloc[0]
        
        for i in range(len(tc_values)):
            if cumulative_timestep >= 1800 or i == 0:  # 1800 secondes = 30 minutes
                baseline_values[i] = tc_values.iloc[i]
                last_baseline = tc_values.iloc[i]
                cumulative_timestep = 0
            else:
                baseline_values[i] = last_baseline + (tslope_values.iloc[i] * cumulative_timestep)
            cumulative_timestep += timestep_values.iloc[i]
        
        result[baseline_col] = baseline_values
    
    return result

def calculate_tslope_tc(data: pd.DataFrame) -> pd.DataFrame:
    """
    Calcule le Tslope pour les capteurs TC.
    
    Args:
        data (pd.DataFrame): DataFrame contenant les données, avec les colonnes TIMESTAMP et TC
    
    Returns:
        pd.DataFrame: DataFrame avec les timestamps et les Tslopes calculés pour chaque capteur TC
    """
    # Conversion du TIMESTAMP en datetime
    data['TIMESTAMP'] = pd.to_datetime(data['TIMESTAMP'])
    
    # Identification des colonnes TC
    tc_cols = [col for col in data.columns if col.startswith('TC_')]
    
    def calculate_group_tslope(start_time: pd.Timestamp,
                             group_cols: List[str]) -> np.ndarray:
        """
        Calcule le Tslope pour un groupe de colonnes sur un intervalle de temps.
        
        Args:
            start_time (pd.Timestamp): Timestamp de début
            group_cols (List[str]): Liste des colonnes TC à traiter
        
        Returns:
            np.ndarray: Valeurs de Tslope calculées
        """
        end_time = start_time + pd.Timedelta(minutes=20)
        
        # Chercher les données les plus proches des timestamps cibles
        start_mask = (data['TIMESTAMP'] >= start_time - pd.Timedelta(minutes=1)) & (data['TIMESTAMP'] <= start_time + pd.Timedelta(minutes=1))
        end_mask = (data['TIMESTAMP'] >= end_time - pd.Timedelta(minutes=1)) & (data['TIMESTAMP'] <= end_time + pd.Timedelta(minutes=1))
        
        start_data = data[start_mask][group_cols]
        end_data = data[end_mask][group_cols]
        
        if start_data.empty or end_data.empty:
            return np.full(len(group_cols), np.nan)
        
        start_values = pd.to_numeric(start_data.iloc[0], errors='coerce')
        end_values = pd.to_numeric(end_data.iloc[0], errors='coerce')
        
        return (end_values - start_values) / 1200  # 1200 secondes = 20 minutes
    
    # Initialisation du DataFrame résultat
    result = pd.DataFrame({'TIMESTAMP': data['TIMESTAMP']})
    
    # Calcul des timestamps pour les intervalles de 30 minutes
    tslope_times = pd.date_range(start=data['TIMESTAMP'].min(),
                               end=data['TIMESTAMP'].max(),
                               freq='30min')
    
    # Initialisation des colonnes Tslope avec NaN
    for tc_col in tc_cols:
        result[f'Tslope_{tc_col}'] = np.nan
    
    # Calcul de Tslope pour chaque intervalle de 30 minutes
    for i in range(len(tslope_times) - 1):
        start_time = tslope_times[i]
        end_time = tslope_times[i + 1]
        
        tslope_values = calculate_group_tslope(start_time, tc_cols)
        
        # Attribution des valeurs Tslope à l'intervalle correspondant
        mask = (result['TIMESTAMP'] >= start_time) & (result['TIMESTAMP'] < end_time)
        for j, tc_col in enumerate(tc_cols):
            result.loc[mask, f'Tslope_{tc_col}'] = tslope_values[j]
    
    # Traitement du dernier intervalle
    if len(tslope_times) > 0:
        last_start = tslope_times[-1]
        last_values = calculate_group_tslope(last_start, tc_cols)
        mask = result['TIMESTAMP'] >= last_start
        for j, tc_col in enumerate(tc_cols):
            result.loc[mask, f'Tslope_{tc_col}'] = last_values[j]
    
    return result

def calculate_delta_t(sf_data: pd.DataFrame, baseline_data: pd.DataFrame) -> pd.DataFrame:
    """
    Calculer le Delta T pour les capteurs SF.
    
    Args:
        sf_data: DataFrame contenant les données SF originales
        baseline_data: DataFrame contenant les données de baseline calculées
        
    Returns:
        DataFrame avec les timestamps et les Delta T calculés pour chaque capteur SF
    """
    # S'assurer que TIMESTAMP est au format datetime
    sf_data = sf_data.copy()
    baseline_data = baseline_data.copy()
    sf_data['TIMESTAMP'] = pd.to_datetime(sf_data['TIMESTAMP'])
    baseline_data['TIMESTAMP'] = pd.to_datetime(baseline_data['TIMESTAMP'])
    
    # Identifier les colonnes SF et Baseline correspondantes
    sf_cols = [col for col in sf_data.columns if col.startswith('SF_')]
    baseline_cols = [col for col in baseline_data.columns if col.startswith('Tbaseline_')]
    
    # Ensure columns are numeric
    sf_data = ensure_numeric_columns(sf_data, sf_cols)
    baseline_data = ensure_numeric_columns(baseline_data, baseline_cols)
    
    # Création du DataFrame résultat avec le TIMESTAMP
    result = pd.DataFrame()
    result['TIMESTAMP'] = sf_data['TIMESTAMP'].copy()
    
    # Identification des colonnes SF_
    sf_cols = [col for col in sf_data.columns if col.startswith('SF_')]
    if not sf_cols:
        raise ValueError("Aucune colonne SF_ trouvée dans les données")
    
    # Pour chaque colonne SF_, calculer Delta T
    for sf_col in sf_cols:
        # Le nom de la colonne baseline correspondante (sans le SF_)
        baseline_col = f'Baseline_{sf_col[3:]}'
        delta_col = f'DeltaT_{sf_col[3:]}'
        
        if baseline_col not in baseline_data.columns:
            raise ValueError(f"Colonne {baseline_col} non trouvée dans les données baseline")
        
        # Conversion explicite en numérique pour éviter les erreurs de type
        sf_values = pd.to_numeric(sf_data[sf_col], errors='coerce')
        baseline_values = pd.to_numeric(baseline_data[baseline_col], errors='coerce')
        
        # Calcul du Delta T
        result[delta_col] = sf_values - baseline_values
    
    return result

def calculate_delta_t_tc(tc_data: pd.DataFrame,
                        baseline_data: pd.DataFrame) -> pd.DataFrame:
    """
    Calcule le Delta T pour les capteurs TC.
    
    Args:
        tc_data (pd.DataFrame): DataFrame contenant les données TC originales
        baseline_data (pd.DataFrame): DataFrame contenant les données de baseline calculées
    
    Returns:
        pd.DataFrame: DataFrame avec les timestamps et les Delta T calculés pour chaque capteur TC
    
    Raises:
        ValueError: Si le nombre de colonnes TC et Baseline ne correspond pas
    """
    # Conversion des TIMESTAMP en datetime
    tc_data['TIMESTAMP'] = pd.to_datetime(tc_data['TIMESTAMP'])
    baseline_data['TIMESTAMP'] = pd.to_datetime(baseline_data['TIMESTAMP'])
    
    # Identification des colonnes TC et Baseline
    tc_cols = [col for col in tc_data.columns if col.startswith('TC_')]
    baseline_cols = [col for col in baseline_data.columns if col.startswith('Tbaseline_')]
    
    # Vérification de la correspondance des colonnes TC et Baseline
    if len(tc_cols) != len(baseline_cols):
        raise ValueError("Le nombre de colonnes TC et Baseline ne correspond pas.")
    
    # Fusion des données TC et Baseline
    data_combined = pd.merge(tc_data, baseline_data, on='TIMESTAMP', how='outer')
    
    # Initialisation du DataFrame résultat
    result = pd.DataFrame({'TIMESTAMP': data_combined['TIMESTAMP']})
    
    # Calcul de Delta T pour chaque capteur
    for tc_col, baseline_col in zip(tc_cols, baseline_cols):
        # Vérification de l'existence des colonnes nécessaires
        if not all(col in data_combined.columns for col in [tc_col, baseline_col]):
            print(f"Warning: Colonnes manquantes pour {tc_col}. Calcul de Delta T ignoré.")
            continue
        
        # Extraction du nom du capteur et création du nom de colonne Delta T
        sensor_name = tc_col.replace('TC_', '')
        delta_t_col = f'DeltaT_{sensor_name}'
        
        # Conversion en numérique et calcul de Delta T
        tc_values = pd.to_numeric(data_combined[tc_col], errors='coerce')
        baseline_values = pd.to_numeric(data_combined[baseline_col], errors='coerce')
        result[delta_t_col] = tc_values - baseline_values
    
    return result

def calculate_do_sap_flow(df_t600: pd.DataFrame,
                         sap_flow_constant: float = 12.95,
                         dt_max_method: str = "default",
                         vpd_threshold: float = 0.1,
                         solar_threshold: float = 5,
                         max_days: int = 7,
                         zero_start: int = 60,  # 1h00 en minutes
                         zero_end: int = 480) -> pd.DataFrame:  # 8h00 en minutes
    """
    Calcule le flux de sève selon la méthode de Do et al. (2011).
    
    Args:
        df_t600 (pd.DataFrame): DataFrame contenant les données T600
        sap_flow_constant (float): Constante pour le calcul du flux de sève
        dt_max_method (str): Méthode de calcul de DT_max ('default', 'pd', 'mw', 'dr', 'ed')
        vpd_threshold (float): Seuil de VPD pour la méthode 'ed'
        solar_threshold (float): Seuil de rayonnement solaire pour la méthode 'ed'
        max_days (int): Nombre maximum de jours pour les méthodes 'mw' et 'dr'
        zero_start (int): Début de la période pré-aube en minutes (méthode 'pd')
        zero_end (int): Fin de la période pré-aube en minutes (méthode 'pd')
    
    Returns:
        pd.DataFrame: DataFrame avec les résultats du calcul de flux de sève
    """
    # Initialisation du DataFrame résultat
    result = df_t600.copy()
    
    # Identification des colonnes T600
    t600_cols = [col for col in df_t600.columns if col.startswith('T600_')]
    
    # Conversion des timestamps en datetime si nécessaire
    result['TIMESTAMP'] = pd.to_datetime(result['TIMESTAMP'])
    
    # Détermination de DT_max selon la méthode choisie
    if dt_max_method == "pd":
        # Méthode pré-aube (predawn)
        for t600_col in t600_cols:
            root = t600_col[5:]  # Enlève le préfixe 'T600_'
            
            # Conversion des timestamps en minutes depuis minuit
            minutes = result['TIMESTAMP'].dt.hour * 60 + result['TIMESTAMP'].dt.minute
            
            # Identification des périodes pré-aube
            predawn = (minutes >= zero_start) & (minutes <= zero_end)
            
            # Groupement par jour et calcul du maximum pendant la période pré-aube
            dt_max = result[predawn].groupby(result['TIMESTAMP'].dt.date)[t600_col].max()
            
            # Création d'une série avec l'index complet
            dt_max_full = pd.Series(index=result['TIMESTAMP'], dtype=float)
            
            # Attribution des valeurs maximales à chaque timestamp du jour correspondant
            for date, max_val in dt_max.items():
                mask = (result['TIMESTAMP'].dt.date == date)
                dt_max_full[mask] = max_val
            
            # Propagation des valeurs non-NA
            result[f'DT_max24h_{root}'] = dt_max_full.fillna(method='ffill')
            
    elif dt_max_method == "mw":
        # Méthode fenêtre mobile
        window_size = max_days * 48  # 48 mesures par jour (30 min)
        for t600_col in t600_cols:
            root = t600_col[5:]
            result[f'DT_max24h_{root}'] = (
                result[t600_col]
                .rolling(window=window_size, min_periods=1)
                .max()
            )
            
    elif dt_max_method == "dr":
        # Méthode double régression
        window_size = max_days * 48
        for t600_col in t600_cols:
            root = t600_col[5:]
            # Première moyenne mobile
            first_mean = result[t600_col].rolling(window=window_size, min_periods=1).mean()
            
            # Filtrage des valeurs au-dessus de la première moyenne
            filtered_values = result[t600_col].copy()
            filtered_values[filtered_values < first_mean] = np.nan
            
            # Deuxième moyenne mobile sur les valeurs filtrées
            result[f'DT_max24h_{root}'] = (
                filtered_values
                .rolling(window=window_size, min_periods=1)
                .mean()
            )
            
    elif dt_max_method == "ed":
        # Méthode dépendante de l'environnement
        if not all(col in result.columns for col in ['VPD', 'Rg']):
            raise ValueError("Les colonnes VPD et Rg sont requises pour la méthode 'ed'")
        
        for t600_col in t600_cols:
            root = t600_col[5:]
            
            # Identification des périodes avec conditions environnementales favorables
            good_conditions = (result['VPD'] <= vpd_threshold) & (result['Rg'] <= solar_threshold)
            
            # Calcul du coefficient de variation sur une fenêtre de 2 heures
            cv = (
                result[t600_col]
                .rolling(window=4)  # 4 mesures = 2 heures
                .agg(lambda x: x.std() / x.mean() if len(x.dropna()) > 0 else np.nan)
            )
            
            # Combinaison des conditions
            valid_periods = good_conditions & (cv <= 0.5)
            
            # Calcul du maximum journalier pendant les périodes valides
            dt_max = (
                result[valid_periods]
                .groupby(result['TIMESTAMP'].dt.date)[t600_col]
                .max()
            )
            
            # Attribution des valeurs maximales
            dt_max_full = pd.Series(index=result.index, dtype=float)
            for date, max_val in dt_max.items():
                mask = (result['TIMESTAMP'].dt.date == date)
                dt_max_full[mask] = max_val
            
            result[f'DT_max24h_{root}'] = dt_max_full.fillna(method='ffill')
            
    else:
        # Méthode par défaut (maximum sur 24h)
        for t600_col in t600_cols:
            root = t600_col[5:]
            result[f'DT_max24h_{root}'] = (
                result[t600_col]
                .rolling(window=48, min_periods=1)  # 48 = 24h avec mesures toutes les 30min
                .max()
            )
    
    # Calcul de K et du flux de sève pour chaque colonne
    for t600_col in t600_cols:
        root = t600_col[5:]
        
        # Calcul de K
        k_col = f'K_{root}'
        result[k_col] = (result[f'DT_max24h_{root}'] / result[t600_col]) - 1
        result[k_col] = result[k_col].clip(lower=0)
        
        # Calcul du flux de sève selon Do et al. (2011)
        sap_flow_col = f'sap_flow_{root}'
        result[sap_flow_col] = (sap_flow_constant * result[k_col] * 100 / 3.6) / 10
        
        # Nettoyage des valeurs de flux de sève (garder uniquement les valeurs positives)
        result[sap_flow_col] = result[sap_flow_col].clip(lower=0)
    
    return result

def create_t30_dataframe(delta_t_data: pd.DataFrame) -> pd.DataFrame:
    """
    Crée un DataFrame avec les valeurs T30 à partir des données Delta T.
    
    Args:
        delta_t_data (pd.DataFrame): DataFrame contenant les données Delta T
    
    Returns:
        pd.DataFrame: DataFrame avec les timestamps et les valeurs T30
    """
    # Conversion du TIMESTAMP en datetime si nécessaire
    delta_t_data['TIMESTAMP'] = pd.to_datetime(delta_t_data['TIMESTAMP'])
    
    # Identification des colonnes Delta T
    delta_t_cols = [col for col in delta_t_data.columns if col.startswith('DeltaT_')]
    
    # Création d'une séquence de timestamps à intervalles de 30 minutes, décalée de 30 secondes
    start_time = delta_t_data['TIMESTAMP'].iloc[0]
    end_time = delta_t_data['TIMESTAMP'].iloc[-1]
    t30_times = pd.date_range(start=start_time, end=end_time, freq='30min') + pd.Timedelta(seconds=30)
    
    # Initialisation du DataFrame résultat
    result = pd.DataFrame({'TIMESTAMP': t30_times})
    
    # Pour chaque colonne Delta T, trouver la valeur T30 correspondante
    for col in delta_t_cols:
        # Création d'un index temporel pour la recherche rapide des valeurs les plus proches
        delta_t_series = pd.Series(index=delta_t_data['TIMESTAMP'], data=delta_t_data[col])
        
        # Utilisation de la méthode asof de pandas pour trouver les valeurs les plus proches
        t30_values = delta_t_series.reindex(t30_times, method='nearest')
        
        # Attribution des valeurs au DataFrame résultat
        result[f"T30_{col[7:]}"] = t30_values.values  # Enlève le préfixe 'DeltaT_'
    
    return result

def create_t600_dataframe(delta_t_data: pd.DataFrame) -> pd.DataFrame:
    """
    Crée un DataFrame des valeurs T600 à partir des données Delta T.
    
    Cette fonction prend les données Delta T et crée un nouveau DataFrame
    contenant les valeurs T600 (valeurs à chaque heure pile et demi-heure).
    
    Args:
        delta_t_data (pd.DataFrame): DataFrame contenant les données Delta T avec une colonne TIMESTAMP
    
    Returns:
        pd.DataFrame: DataFrame avec les timestamps T600 et les valeurs correspondantes pour chaque capteur
    """
    # Conversion du TIMESTAMP en datetime si nécessaire
    delta_t_data['TIMESTAMP'] = pd.to_datetime(delta_t_data['TIMESTAMP'])
    
    # Identification des colonnes Delta T
    delta_t_cols = [col for col in delta_t_data.columns if col.startswith('DeltaT_')]
    
    # Création d'une séquence de timestamps à intervalles de 30 minutes
    start_time = delta_t_data['TIMESTAMP'].iloc[0].floor('30min')
    end_time = delta_t_data['TIMESTAMP'].iloc[-1].ceil('30min')
    t600_times = pd.date_range(start=start_time, end=end_time, freq='30min')
    
    # Filtrage des données pour inclure uniquement les timestamps T600
    t600_data = delta_t_data[delta_t_data['TIMESTAMP'].isin(t600_times)].copy()
    
    # Sélection des colonnes pertinentes
    t600_data = t600_data[['TIMESTAMP'] + delta_t_cols]
    
    # Renommage des colonnes en T600
    rename_dict = {col: f"T600_{col[7:]}" for col in delta_t_cols}  # Enlève le préfixe 'DeltaT_'
    t600_data = t600_data.rename(columns=rename_dict)
    
    return t600_data

def calculate_t0_flux(tc_data: pd.DataFrame) -> pd.DataFrame:
    """
    Calcule les valeurs T0 pour le flux de sève.
    
    Args:
        tc_data (pd.DataFrame): DataFrame contenant les données TC
    
    Returns:
        pd.DataFrame: DataFrame avec les timestamps et les valeurs T0 calculées
    """
    # Conversion du TIMESTAMP en datetime si nécessaire
    tc_data['TIMESTAMP'] = pd.to_datetime(tc_data['TIMESTAMP'])
    
    # Trouver le premier timestamp qui se termine par :50:00 ou :20:00
    start_time = tc_data['TIMESTAMP'].iloc[0]
    while start_time.minute % 30 != 20:
        start_time += pd.Timedelta(minutes=1)
    
    # Création d'une séquence de timestamps T0 (toutes les 30 minutes, commençant à XX:20 ou XX:50)
    t0_times = pd.date_range(start=start_time, 
                            end=tc_data['TIMESTAMP'].max(),
                            freq='30min')
    
    # Initialisation du DataFrame résultat
    result = pd.DataFrame({'TIMESTAMP': t0_times})
    
    # Définition des paires de TC
    tc_pairs = {
        "1a-RP1": ("TC_1a-RP-1-av", "TC_1a-RP-1-am"),
        "1a-RP2": ("TC_1a-RP-2-av", "TC_1a-RP-2-am"),
        "1a-RL1": ("TC_1a-RL-1-av", "TC_1a-RL-1-am"),
        "1a-RL2": ("TC_1a-RL-2-av", "TC_1a-RL-2-am"),
        "1b-RP1": ("TC_1b-RP-1-av", "TC_1b-RP-1-am"),
        "1b-RP2": ("TC_1b-RP-2-av", "TC_1b-RP-2-am"),
        "1b-RL1": ("TC_1b-RL-1-av", "TC_1b-RL-1-am"),
        "1b-RL2": ("TC_1b-RL-2-av", "TC_1b-RL-2-am")
    }
    
    # Calcul de T0 pour chaque paire
    for root, (av_col, am_col) in tc_pairs.items():
        # Vérification de l'existence des colonnes nécessaires
        if not all(col in tc_data.columns for col in [av_col, am_col]):
            print(f"Warning: Colonnes manquantes pour {root}. Calcul de T0 ignoré.")
            continue
        
        # Filtrage des données pour les timestamps T0
        t0_data = tc_data[tc_data['TIMESTAMP'].isin(t0_times)][[av_col, am_col]]
        
        # Conversion en numérique et calcul de T0
        av_values = pd.to_numeric(t0_data[av_col], errors='coerce')
        am_values = pd.to_numeric(t0_data[am_col], errors='coerce')
        
        # Calcul de la différence et attribution au DataFrame résultat
        result[f"T0_{root}"] = av_values - am_values
    
    return result

def calculate_t600_flux(tc_data: pd.DataFrame) -> pd.DataFrame:
    """
    Calcule les valeurs T600 pour le flux de sève.
    
    Args:
        tc_data (pd.DataFrame): DataFrame contenant les données TC
    
    Returns:
        pd.DataFrame: DataFrame avec les timestamps et les valeurs T600 calculées
    """
    # Conversion du TIMESTAMP en datetime si nécessaire
    tc_data['TIMESTAMP'] = pd.to_datetime(tc_data['TIMESTAMP'])
    
    # Sélection des timestamps T600 (chaque demi-heure)
    t600_times = tc_data['TIMESTAMP'].dt.floor('30min').unique()
    
    # Initialisation du DataFrame résultat
    result = pd.DataFrame({'TIMESTAMP': t600_times})
    
    # Définition des paires de TC
    tc_pairs = {
        "1a-RP1": ("TC_1a-RP-1-av", "TC_1a-RP-1-am"),
        "1a-RP2": ("TC_1a-RP-2-av", "TC_1a-RP-2-am"),
        "1a-RL1": ("TC_1a-RL-1-av", "TC_1a-RL-1-am"),
        "1a-RL2": ("TC_1a-RL-2-av", "TC_1a-RL-2-am"),
        "1b-RP1": ("TC_1b-RP-1-av", "TC_1b-RP-1-am"),
        "1b-RP2": ("TC_1b-RP-2-av", "TC_1b-RP-2-am"),
        "1b-RL1": ("TC_1b-RL-1-av", "TC_1b-RL-1-am"),
        "1b-RL2": ("TC_1b-RL-2-av", "TC_1b-RL-2-am")
    }
    
    # Calcul de T600 pour chaque paire
    for root, (av_col, am_col) in tc_pairs.items():
        # Vérification de l'existence des colonnes nécessaires
        if not all(col in tc_data.columns for col in [av_col, am_col]):
            print(f"Warning: Colonnes manquantes pour {root}. Calcul de T600 ignoré.")
            continue
        
        # Filtrage des données pour les timestamps T600
        t600_data = tc_data[tc_data['TIMESTAMP'].isin(t600_times)][[av_col, am_col]]
        
        # Conversion en numérique et calcul de T600
        av_values = pd.to_numeric(t600_data[av_col], errors='coerce')
        am_values = pd.to_numeric(t600_data[am_col], errors='coerce')
        
        # Calcul de la différence et attribution au DataFrame résultat
        result[f"T600_{root}"] = av_values - am_values
    
    return result

def calculate_t600_minus_t0(df_t600_flux: pd.DataFrame, df_t0_flux: pd.DataFrame) -> pd.DataFrame:
    """
    Calcule la différence entre T600 et T0 pour chaque capteur.
    
    Args:
        df_t600_flux (pd.DataFrame): DataFrame contenant les données T600
        df_t0_flux (pd.DataFrame): DataFrame contenant les données T0
    
    Returns:
        pd.DataFrame: DataFrame avec les timestamps et les différences T600 - T0
    """
    # Conversion des TIMESTAMP en datetime si nécessaire
    df_t600_flux['TIMESTAMP'] = pd.to_datetime(df_t600_flux['TIMESTAMP'])
    df_t0_flux['TIMESTAMP'] = pd.to_datetime(df_t0_flux['TIMESTAMP'])
    
    # Fusion des DataFrames T600 et T0
    merged_df = pd.merge(df_t600_flux, df_t0_flux, on='TIMESTAMP', how='outer')
    
    # Identification des colonnes T600 et T0
    t600_cols = [col for col in merged_df.columns if col.startswith('T600_')]
    t0_cols = [col for col in merged_df.columns if col.startswith('T0_')]
    
    # Initialisation du DataFrame résultat
    result = pd.DataFrame({'TIMESTAMP': merged_df['TIMESTAMP']})
    
    # Calcul de T600 - T0 pour chaque paire de colonnes
    for t600_col in t600_cols:
        root = t600_col[5:]  # Enlève le préfixe 'T600_'
        t0_col = f'T0_{root}'
        
        if t0_col in t0_cols:
            result_col = f'T600minusT0_{root}'
            result[result_col] = merged_df[t600_col] - merged_df[t0_col]
        else:
            print(f"Warning: Colonne T0 manquante pour {root}. Calcul ignoré.")
    
    return result

def is_t600_valid(df_t600: pd.DataFrame) -> dict:
    """
    Vérifie la validité du DataFrame T600.
    
    Args:
        df_t600 (pd.DataFrame): DataFrame contenant les données T600
    
    Returns:
        dict: Dictionnaire contenant:
            - valid (bool): True si le DataFrame est valide, False sinon
            - message (str): Message décrivant le résultat de la validation
    """
    # Vérification si le DataFrame est vide
    if df_t600.empty or len(df_t600.columns) == 0:
        return {
            'valid': False,
            'message': "Le dataframe T600 est vide."
        }
    
    # Vérification de la présence de la colonne TIMESTAMP
    if 'TIMESTAMP' not in df_t600.columns:
        return {
            'valid': False,
            'message': "La colonne TIMESTAMP est manquante."
        }
    
    # Vérification du format de la colonne TIMESTAMP
    if not pd.api.types.is_datetime64_any_dtype(df_t600['TIMESTAMP']):
        return {
            'valid': False,
            'message': "La colonne TIMESTAMP n'est pas au format datetime."
        }
    
    # Vérification de la présence des colonnes T600
    t600_cols = [col for col in df_t600.columns if col.startswith('T600_')]
    if not t600_cols:
        return {
            'valid': False,
            'message': "Aucune colonne T600 n'a été trouvée."
        }
    
    # Vérification que les valeurs T600 sont numériques
    for col in t600_cols:
        if not pd.api.types.is_numeric_dtype(df_t600[col]):
            return {
                'valid': False,
                'message': f"La colonne {col} n'est pas numérique."
            }
    
    # Vérification de l'intervalle de temps entre les lignes (30 minutes avec une tolérance)
    time_diff = df_t600['TIMESTAMP'].diff().dt.total_seconds() / 60  # Conversion en minutes
    tolerance = 1  # 1 minute de tolérance
    invalid_intervals = np.where(abs(time_diff - 30) > tolerance)[0]
    
    if len(invalid_intervals) > 0:
        return {
            'valid': False,
            'message': (f"L'intervalle entre les timestamps n'est pas toujours de 30 minutes "
                       f"(±{tolerance} min). Intervalles invalides aux indices: "
                       f"{', '.join(map(str, invalid_intervals))}")
        }
    
    # Si toutes les vérifications sont passées, le DataFrame est valide
    return {
        'valid': True,
        'message': "Le dataframe T600 est valide."
    }

def determine_dt_max_solar(df_t600: pd.DataFrame,
                         solar_threshold: float = 5.0) -> pd.DataFrame:
    """
    Détermine le DT maximum sur 24h en utilisant les périodes nocturnes basées sur le rayonnement solaire.
    
    Args:
        df_t600 (pd.DataFrame): DataFrame contenant les données T600 et le rayonnement global
        solar_threshold (float): Seuil de rayonnement solaire pour définir la nuit (W/m²)
    
    Returns:
        pd.DataFrame: DataFrame avec les colonnes DT_max24h ajoutées
    
    Raises:
        ValueError: Si la colonne Rg n'existe pas dans le DataFrame
    """
    # Vérification de la présence de la colonne Rg
    if 'Rg' not in df_t600.columns:
        raise ValueError("La colonne Rg (rayonnement global) est requise pour cette méthode")
    
    # Initialisation du DataFrame résultat
    result = df_t600.copy()
    
    # Identification des colonnes T600
    t600_cols = [col for col in df_t600.columns if col.startswith('T600_')]
    
    for t600_col in t600_cols:
        root = t600_col.replace('T600_', '')
        
        # Identification des périodes nocturnes
        night_periods = df_t600['Rg'] <= solar_threshold
        
        if not night_periods.any():
            print(f"Warning: Aucune période nocturne n'a été trouvée pour {root}. "
                  "Utilisation de la méthode par défaut.")
            # Méthode par défaut : fenêtre glissante de 24h
            result[f'DT_max24h_{root}'] = (
                df_t600[t600_col]
                .rolling(window=48, min_periods=1)  # 48 points = 24h avec mesures toutes les 30min
                .max()
            )
        else:
            # Calcul du maximum sur 24h en ne considérant que les périodes nocturnes
            dt_max24h = []
            for i in range(len(result)):
                # Définition de la fenêtre de 24h
                start_idx = max(0, i - 48)  # 48 points = 24h avec mesures toutes les 30min
                window_data = df_t600.iloc[start_idx:i+1]
                
                # Sélection des valeurs nocturnes dans la fenêtre
                night_values = window_data.loc[window_data['Rg'] <= solar_threshold, t600_col]
                
                if not night_values.empty:
                    # Si des valeurs nocturnes sont disponibles, utiliser leur maximum
                    dt_max24h.append(night_values.max())
                else:
                    # Sinon, utiliser le maximum de toute la fenêtre
                    dt_max24h.append(window_data[t600_col].max())
            
            result[f'DT_max24h_{root}'] = dt_max24h
    
    return result

def determine_dt_max_vpd(df_t600: pd.DataFrame,
                        vpd_threshold: float = 0.1) -> pd.DataFrame:
    """
    Détermine le DT maximum sur 24h en utilisant les périodes où le VPD est faible.
    
    Args:
        df_t600 (pd.DataFrame): DataFrame contenant les données T600 et VPD
        vpd_threshold (float): Seuil de VPD pour définir les périodes de flux nul probable (kPa)
    
    Returns:
        pd.DataFrame: DataFrame avec les colonnes DT_max24h ajoutées
    
    Raises:
        ValueError: Si la colonne VPD n'existe pas dans le DataFrame
    """
    # Vérification de la présence de la colonne VPD
    if 'VPD' not in df_t600.columns:
        raise ValueError("La colonne VPD est requise pour cette méthode")
    
    # Initialisation du DataFrame résultat
    result = df_t600.copy()
    
    # Identification des colonnes T600
    t600_cols = [col for col in df_t600.columns if col.startswith('T600_')]
    
    for t600_col in t600_cols:
        root = t600_col.replace('T600_', '')
        
        # Identification des périodes à faible VPD
        low_vpd_periods = df_t600['VPD'] <= vpd_threshold
        
        if not low_vpd_periods.any():
            print(f"Warning: Aucune période avec VPD inférieur au seuil n'a été trouvée pour {root}. "
                  "Utilisation de la méthode par défaut.")
            # Méthode par défaut : fenêtre glissante de 24h
            result[f'DT_max24h_{root}'] = (
                df_t600[t600_col]
                .rolling(window=48, min_periods=1)  # 48 points = 24h avec mesures toutes les 30min
                .max()
            )
        else:
            # Calcul du maximum sur 24h en ne considérant que les périodes à faible VPD
            dt_max24h = []
            for i in range(len(result)):
                # Définition de la fenêtre de 24h
                start_idx = max(0, i - 48)  # 48 points = 24h avec mesures toutes les 30min
                window_data = df_t600.iloc[start_idx:i+1]
                
                # Sélection des valeurs avec VPD faible dans la fenêtre
                low_vpd_values = window_data.loc[window_data['VPD'] <= vpd_threshold, t600_col]
                
                if not low_vpd_values.empty:
                    # Si des valeurs à faible VPD sont disponibles, utiliser leur maximum
                    dt_max24h.append(low_vpd_values.max())
                else:
                    # Sinon, utiliser le maximum de toute la fenêtre
                    dt_max24h.append(window_data[t600_col].max())
            
            result[f'DT_max24h_{root}'] = dt_max24h
    
    return result

def calculate_tm(t600_data: pd.DataFrame) -> pd.DataFrame:
    """
    Calcule Tm (maximum de T600 entre 20h et 8h) pour chaque nuit.
    
    Args:
        t600_data (pd.DataFrame): DataFrame contenant les données T600 avec une colonne TIMESTAMP
        
    Returns:
        pd.DataFrame: DataFrame avec une ligne par nuit et les valeurs Tm pour chaque capteur
    """
    # Vérification de la présence de la colonne TIMESTAMP
    if 'TIMESTAMP' not in t600_data.columns:
        raise ValueError("La colonne TIMESTAMP est requise dans les données T600")
    
    # Conversion du TIMESTAMP en datetime si nécessaire
    t600_data = t600_data.copy()
    t600_data['TIMESTAMP'] = pd.to_datetime(t600_data['TIMESTAMP'])
    
    # Identification des colonnes T600
    t600_cols = [col for col in t600_data.columns if col.startswith('T600_')]
    if not t600_cols:
        raise ValueError("Aucune colonne T600_ trouvée dans les données")
    
    # Création d'une colonne pour la date (sans l'heure)
    t600_data['Date'] = t600_data['TIMESTAMP'].dt.date
    
    # Filtrage des données entre 20h et 8h
    night_mask = ((t600_data['TIMESTAMP'].dt.hour >= 20) | 
                 (t600_data['TIMESTAMP'].dt.hour <= 8))
    night_data = t600_data[night_mask].copy()
    
    # Pour les heures après minuit, on associe à la nuit précédente
    night_data['Night'] = night_data['Date']
    night_data.loc[night_data['TIMESTAMP'].dt.hour <= 8, 'Night'] = \
        night_data.loc[night_data['TIMESTAMP'].dt.hour <= 8, 'TIMESTAMP'].dt.date - pd.Timedelta(days=1)
    
    # Initialisation du DataFrame résultat
    result_data = []
    
    # Pour chaque nuit et chaque capteur, calculer le maximum
    for night, night_group in night_data.groupby('Night'):
        night_result = {'Night': night}
        
        for col in t600_cols:
            # Prendre la valeur maximale
            night_result[f'Tm_{col[5:]}'] = night_group[col].max()
        
        result_data.append(night_result)
    
    # Création du DataFrame final
    tm_data = pd.DataFrame(result_data)
    
    # Renommage des colonnes pour Tm (déjà fait dans la boucle)
    
    # Conversion de la colonne Night en TIMESTAMP (début de la nuit à 20h)
    tm_data['TIMESTAMP'] = pd.to_datetime(tm_data['Night']) + pd.Timedelta(hours=20)
    
    # Sélection des colonnes pour le résultat final
    tm_cols = [f'Tm_{col[5:]}' for col in t600_cols]
    
    return tm_data[['TIMESTAMP'] + tm_cols]

def calculate_stm(tm_data: pd.DataFrame) -> pd.DataFrame:
    """
    Calcule sTm = (Tm aujourd'hui - Tm hier) / 24 et remplit les valeurs entre 8h30 et 19h30.
    
    Args:
        tm_data (pd.DataFrame): DataFrame contenant les données Tm avec TIMESTAMP
        
    Returns:
        pd.DataFrame: DataFrame avec les valeurs sTm remplies entre 8h30 et 19h30
    """
    # Vérification de la présence de la colonne TIMESTAMP
    if 'TIMESTAMP' not in tm_data.columns:
        raise ValueError("La colonne TIMESTAMP est requise dans les données Tm")
    
    # Conversion du TIMESTAMP en datetime si nécessaire
    tm_data = tm_data.copy()
    tm_data['TIMESTAMP'] = pd.to_datetime(tm_data['TIMESTAMP'])
    tm_data = tm_data.sort_values('TIMESTAMP')
    
    # Identification des colonnes Tm
    tm_cols = [col for col in tm_data.columns if col.startswith('Tm_')]
    if not tm_cols:
        raise ValueError("Aucune colonne Tm_ trouvée dans les données")
    
    # Création d'un DataFrame avec des pas de 30 minutes
    start_date = tm_data['TIMESTAMP'].min()
    end_date = tm_data['TIMESTAMP'].max()
    all_timestamps = pd.date_range(start=start_date, end=end_date, freq='30min')
    result = pd.DataFrame({'TIMESTAMP': all_timestamps})
    
    # Pour chaque colonne Tm
    for tm_col in tm_cols:
        stm_col = f'sTm_{tm_col[3:]}'  # Remplace Tm_ par sTm_
        result[stm_col] = None
        
        # Pour chaque jour
        for i in range(1, len(tm_data)):
            current_date = tm_data.iloc[i]['TIMESTAMP'].date()
            current_tm = tm_data.iloc[i][tm_col]
            prev_tm = tm_data.iloc[i-1][tm_col]
            
            # Calculer sTm pour ce jour
            stm = (current_tm - prev_tm) / 24
            
            # Remplir les valeurs entre 8h30 et 19h30 pour ce jour
            day_mask = (result['TIMESTAMP'].dt.date == current_date) & \
                      ((result['TIMESTAMP'].dt.hour == 8) & (result['TIMESTAMP'].dt.minute >= 30) | \
                       (result['TIMESTAMP'].dt.hour > 8) & (result['TIMESTAMP'].dt.hour < 19) | \
                       (result['TIMESTAMP'].dt.hour == 19) & (result['TIMESTAMP'].dt.minute <= 30))
            
            result.loc[day_mask, stm_col] = stm
    
    return result

def calculate_tmi(tm_data: pd.DataFrame, stm_data: pd.DataFrame) -> pd.DataFrame:
    """
    Calcule Tmi (Tm interpolé) en utilisant les valeurs de Tm.
    Entre 00h et 8h30 : utilise la valeur Tm du jour précédent
    Entre 8h30 et 19h30 : Tm précédent + (n × sTm) où n augmente à chaque pas de temps
    Entre 20h et 23h30 : utilise la valeur Tm du jour actuel
    
    Args:
        tm_data (pd.DataFrame): DataFrame contenant les données Tm avec TIMESTAMP
        stm_data (pd.DataFrame): DataFrame contenant les données sTm avec TIMESTAMP
        
    Returns:
        pd.DataFrame: DataFrame avec les valeurs Tmi calculées
    """
    # Vérification des colonnes
    if 'TIMESTAMP' not in tm_data.columns or 'TIMESTAMP' not in stm_data.columns:
        raise ValueError("La colonne TIMESTAMP est requise dans les données Tm et sTm")
    
    # Conversion des TIMESTAMP en datetime et tri
    tm_data = tm_data.copy()
    stm_data = stm_data.copy()
    tm_data['TIMESTAMP'] = pd.to_datetime(tm_data['TIMESTAMP'])
    stm_data['TIMESTAMP'] = pd.to_datetime(stm_data['TIMESTAMP'])
    tm_data = tm_data.sort_values('TIMESTAMP')
    stm_data = stm_data.sort_values('TIMESTAMP')
    
    # Identification des colonnes Tm
    tm_cols = [col for col in tm_data.columns if col.startswith('Tm_')]
    if not tm_cols:
        raise ValueError("Aucune colonne Tm_ trouvée dans les données")
    
    # Création du DataFrame résultat avec toutes les demi-heures
    start_date = tm_data['TIMESTAMP'].min()
    end_date = tm_data['TIMESTAMP'].max()
    all_timestamps = pd.date_range(start=start_date, end=end_date, freq='30min')
    result = pd.DataFrame({'TIMESTAMP': all_timestamps})
    
    # Pour chaque colonne Tm
    for tm_col in tm_cols:
        tmi_col = f'Tmi_{tm_col[3:]}'  # Remplace Tm_ par Tmi_
        stm_col = f'sTm_{tm_col[3:]}'  # Colonne sTm correspondante
        
        if stm_col not in stm_data.columns:
            raise ValueError(f"Colonne {stm_col} non trouvée dans les données sTm")
        
        result[tmi_col] = None
        
        # Pour chaque jour
        unique_dates = tm_data['TIMESTAMP'].dt.date.unique()
        for current_date in unique_dates:
            # Obtenir l'index du jour courant et du jour précédent
            day_data = tm_data[tm_data['TIMESTAMP'].dt.date == current_date]
            if day_data.empty:
                continue
                
            current_tm = day_data[tm_col].iloc[0]
            
            # Obtenir Tm du jour précédent
            prev_date = current_date - pd.Timedelta(days=1)
            prev_data = tm_data[tm_data['TIMESTAMP'].dt.date == prev_date]
            prev_tm = prev_data[tm_col].iloc[0] if not prev_data.empty else current_tm
            
            # Obtenir la valeur sTm pour ce jour
            day_stm_data = stm_data[stm_data['TIMESTAMP'].dt.date == current_date]
            day_stm = None
            if not day_stm_data.empty:
                valid_stm = day_stm_data[day_stm_data[stm_col].notna()]
                if not valid_stm.empty:
                    day_stm = valid_stm[stm_col].iloc[0]
            
            if day_stm is None:
                day_stm = (current_tm - prev_tm) / 24
            
            # Remplir les valeurs pour ce jour
            day_mask = result['TIMESTAMP'].dt.date == current_date
            
            # Entre 00h et 8h30 : utiliser Tm du jour précédent
            early_mask = day_mask & ((result['TIMESTAMP'].dt.hour < 8) | 
                                   ((result['TIMESTAMP'].dt.hour == 8) & 
                                    (result['TIMESTAMP'].dt.minute < 30)))
            result.loc[early_mask, tmi_col] = prev_tm
            
            # Entre 8h30 et 19h30 : interpoler
            interp_mask = day_mask & (
                ((result['TIMESTAMP'].dt.hour == 8) & (result['TIMESTAMP'].dt.minute >= 30)) |
                ((result['TIMESTAMP'].dt.hour > 8) & (result['TIMESTAMP'].dt.hour < 19)) |
                ((result['TIMESTAMP'].dt.hour == 19) & (result['TIMESTAMP'].dt.minute <= 30))
            )
            interp_times = result[interp_mask]
            
            # Calculer les valeurs pour chaque timestamp dans la période d'interpolation
            for idx, timestamp in zip(interp_times.index, interp_times['TIMESTAMP']):
                # Calculer le nombre de demi-heures depuis 8h30
                total_minutes = timestamp.hour * 60 + timestamp.minute
                start_minutes = 8 * 60 + 30  # 8h30 en minutes
                periods = (total_minutes - start_minutes) // 30 + 1  # +1 car on commence à n=1
                
                # Interpoler
                result.loc[idx, tmi_col] = prev_tm + (periods * day_stm)
            
            # Entre 20h et 23h30 : utiliser Tm du jour actuel
            late_mask = day_mask & (
                (result['TIMESTAMP'].dt.hour >= 20) |
                ((result['TIMESTAMP'].dt.hour == 19) & (result['TIMESTAMP'].dt.minute > 30))
            )
            result.loc[late_mask, tmi_col] = current_tm
    
    return result[['TIMESTAMP'] + [f'Tmi_{tm_col[3:]}' for tm_col in tm_cols]]

def calculate_k(tmi_data: pd.DataFrame, t600_data: pd.DataFrame) -> pd.DataFrame:
    """
    Calcule k = (Tmi - T600) / T600 pour chaque point de temps.
    
    Args:
        tmi_data (pd.DataFrame): DataFrame contenant les données Tmi avec TIMESTAMP
        t600_data (pd.DataFrame): DataFrame contenant les données T600 avec TIMESTAMP
        
    Returns:
        pd.DataFrame: DataFrame avec les valeurs k calculées
    """
    # Vérification des colonnes
    if 'TIMESTAMP' not in tmi_data.columns or 'TIMESTAMP' not in t600_data.columns:
        raise ValueError("La colonne TIMESTAMP est requise dans les données Tmi et T600")
    
    # Conversion des TIMESTAMP en datetime et tri
    tmi_data = tmi_data.copy()
    t600_data = t600_data.copy()
    tmi_data['TIMESTAMP'] = pd.to_datetime(tmi_data['TIMESTAMP'])
    t600_data['TIMESTAMP'] = pd.to_datetime(t600_data['TIMESTAMP'])
    
    # Identifier les colonnes Tmi et T600
    tmi_cols = [col for col in tmi_data.columns if col.startswith('Tmi_')]
    if not tmi_cols:
        raise ValueError("Aucune colonne Tmi_ trouvée dans les données")
    
    t600_cols = [col for col in t600_data.columns if col.startswith('T600_')]
    if not t600_cols:
        raise ValueError("Aucune colonne T600_ trouvée dans les données")
    
    # Vérifier la correspondance des suffixes
    tmi_suffixes = [col[4:] for col in tmi_cols]
    t600_suffixes = [col[5:] for col in t600_cols]
    
    if not set(tmi_suffixes).issubset(set(t600_suffixes)):
        raise ValueError("Les suffixes des colonnes Tmi_ ne correspondent pas aux colonnes T600_")
    
    # Fusionner les deux DataFrames sur la colonne TIMESTAMP
    result = pd.merge(t600_data, tmi_data, on='TIMESTAMP', how='inner')
    
    # Créer un nouveau DataFrame pour stocker les résultats K
    k_result = pd.DataFrame()
    k_result['TIMESTAMP'] = result['TIMESTAMP']
    
    # Calculer k = (Tmi - T600) / T600 pour chaque paire de colonnes correspondante
    for suffix in tmi_suffixes:
        t600_col = f'T600_{suffix}'
        tmi_col = f'Tmi_{suffix}'
        k_col = f'k_{suffix}'
        
        if t600_col in result.columns and tmi_col in result.columns:
            # Convertir en numérique pour s'assurer que les valeurs sont traitées correctement
            t600_values = pd.to_numeric(result[t600_col], errors='coerce')
            tmi_values = pd.to_numeric(result[tmi_col], errors='coerce')
            
            # Gérer les divisions par zéro
            # Formule: K = (Tmi - T600) / T600
            k_result[k_col] = (tmi_values - t600_values) / t600_values.replace(0, np.nan)
            
            # Inclure les colonnes source pour référence
            k_result[t600_col] = t600_values
            k_result[tmi_col] = tmi_values
    
    return k_result

def calculate_sapflow(k_data: pd.DataFrame, alpha: float = 12.95, beta: float = 1.0) -> pd.DataFrame:
    """
    Calcule le flux de sève selon la formule Js = α * K^β.
    
    Args:
        k_data (pd.DataFrame): DataFrame contenant les valeurs de k avec TIMESTAMP
        alpha (float, optional): Coefficient alpha. Par défaut 12.95.
        beta (float, optional): Exposant beta. Par défaut 1.0.
        
    Returns:
        pd.DataFrame: DataFrame avec les valeurs de flux de sève calculées
    """
    # Vérification de la présence de la colonne TIMESTAMP
    if 'TIMESTAMP' not in k_data.columns:
        raise ValueError("La colonne TIMESTAMP est requise dans les données de k")
    
    # Copie pour éviter de modifier les données d'entrée
    k_data = k_data.copy()
    k_data['TIMESTAMP'] = pd.to_datetime(k_data['TIMESTAMP'])
    
    # Identification des colonnes k
    k_cols = [col for col in k_data.columns if col.startswith('k_')]
    if not k_cols:
        raise ValueError("Aucune colonne k_ trouvée dans les données")
    
    # Création du DataFrame résultat (seulement TIMESTAMP et colonnes sap_flow_)
    result = pd.DataFrame()
    result['TIMESTAMP'] = k_data['TIMESTAMP']
    
    # Pour chaque colonne k, calculer le flux de sève
    for k_col in k_cols:
        # Extraire le suffixe (nom du capteur)
        suffix = k_col[2:]  # Enlever 'k_'
        sapflow_col = f'sap_flow_{suffix}'
        
        # Convertir les valeurs k en numérique
        k_values = pd.to_numeric(k_data[k_col], errors='coerce')
        
        # Calculer le flux de sève = alpha * k^beta
        result[sapflow_col] = alpha * (k_values ** beta)
    
    # Vérifier qu'au moins une colonne de flux de sève a été calculée
    if len(result.columns) <= 1:  # seulement TIMESTAMP
        raise ValueError("Aucune colonne de flux de sève n'a pu être calculée")
        
    return result

def calculate_crown_conductance(df_sap_flow: pd.DataFrame,
                              peak_hours: List[int] = list(range(10, 15)),  # 10h-14h
                              low_sr: float = 100.0,      # W/m²
                              prec_lim: float = 1.0,      # mm
                              vpd_cutoff: float = 0.5,    # kPa
                              max_quant: float = 0.95) -> pd.DataFrame:
    """
    Calcule la conductance de la couronne à partir des données de flux de sève.
    
    Args:
        df_sap_flow (pd.DataFrame): DataFrame contenant les données de flux de sève
        peak_hours (List[int]): Liste des heures de pic (par défaut: 10h-14h)
        low_sr (float): Seuil de rayonnement solaire bas en W/m²
        prec_lim (float): Seuil de précipitation en mm
        vpd_cutoff (float): Seuil de VPD en kPa
        max_quant (float): Quantile pour Gc.max
    
    Returns:
        pd.DataFrame: DataFrame avec les conductances calculées
    """
    # Initialisation du DataFrame résultat
    result = df_sap_flow.copy()
    
    # Identification des colonnes de flux de sève
    sap_flow_cols = [col for col in result.columns if col.startswith('sap_flow_')]
    if not sap_flow_cols:
        raise ValueError("Aucune colonne de flux de sève trouvée dans les données")
    
    # Vérification et création des colonnes environnementales
    if 'VPD' not in result.columns:
        if all(col in result.columns for col in ['RH', 'Ta']):
            result['SVP'] = 0.61078 * np.exp((17.27 * result['Ta']) / (result['Ta'] + 237.3))
            result['VPD'] = (1 - result['RH']/100) * result['SVP']
        else:
            print("Warning: VPD ne peut pas être calculé. Utilisation d'une valeur constante de 1 kPa.")
            result['VPD'] = 1.0
    
    if 'Rg' not in result.columns:
        rg_cols = [col for col in result.columns if any(col.startswith(prefix) 
                  for prefix in ['Rg', 'PPFD', 'PAR', 'Rs', 'Radiation'])]
        if rg_cols:
            result['Rg'] = result[rg_cols[0]]
        else:
            print("Warning: Rg non trouvé. Estimation basée sur l'heure du jour.")
            result['hour'] = pd.to_datetime(result['TIMESTAMP']).dt.hour
            result['Rg'] = np.where((result['hour'] >= 6) & (result['hour'] <= 18),
                                  np.sin((result['hour'] - 6) * np.pi / 12) * 1000,
                                  0)
    
    if 'prec_day' not in result.columns:
        prec_cols = [col for col in result.columns if any(col.startswith(prefix)
                    for prefix in ['Prec', 'Rain', 'P_'])]
        if prec_cols:
            result['prec_day'] = result.groupby(pd.to_datetime(result['TIMESTAMP']).dt.date)[prec_cols[0]].transform('sum')
        else:
            print("Warning: Données de précipitation non trouvées. Supposé sans pluie.")
            result['prec_day'] = 0.0
    
    # Extraction de l'heure pour les filtres
    result['hour'] = pd.to_datetime(result['TIMESTAMP']).dt.hour
    
    # Traitement de chaque colonne de flux de sève
    for sap_flow_col in sap_flow_cols:
        # Extraction du nom de base du capteur
        root = sap_flow_col.replace('sap_flow_', '')
        
        # 1. Calcul de la conductance de la couronne (Gc = Fd/VPD)
        gc_col = f'gc_{root}'
        result[gc_col] = result[sap_flow_col] / result['VPD']
        
        # 2. Filtrage des valeurs selon les conditions environnementales
        gc_filt_col = f'gc_filt_{root}'
        result[gc_filt_col] = result[gc_col]
        
        # Application des filtres environnementaux
        env_filter = ((result['hour'].isin(peak_hours)) &    # Heures de pic
                     (result['Rg'] >= low_sr) &              # Rayonnement solaire suffisant
                     (result['prec_day'] <= prec_lim) &      # Pas de précipitation significative
                     (result['VPD'] >= vpd_cutoff))          # VPD suffisant
        
        result.loc[~env_filter, gc_filt_col] = np.nan
        
        # 3. Calcul de la conductance normalisée
        gc_max = result[gc_filt_col].quantile(max_quant)
        gc_norm_col = f'gc_norm_{root}'
        result[gc_norm_col] = result[gc_filt_col] / gc_max
        
        # 4. Calcul des moyennes journalières
        gc_daily_col = f'gc_daily_{root}'
        result[gc_daily_col] = result.groupby(pd.to_datetime(result['TIMESTAMP']).dt.date)[gc_filt_col].transform('mean')
        
        # 5. Modélisation de la sensibilité au VPD
        daily_data = result[result[gc_daily_col].notna()]
        if not daily_data.empty:
            model_data = pd.DataFrame({
                'gc': daily_data[gc_daily_col],
                'vpd_term': daily_data['VPD']**(-0.5)
            })
            try:
                model = LinearRegression()
                model.fit(model_data[['vpd_term']], model_data['gc'])
                result[f'gc_alpha_{root}'] = model.intercept_
                result[f'gc_beta_{root}'] = model.coef_[0]
            except Exception as e:
                print(f"Warning: Erreur lors de la modélisation pour {root}: {str(e)}")
    
    return result

def calculate_cumulative_sap_flow(df: pd.DataFrame,
                                start_date: Union[str, pd.Timestamp],
                                end_date: Union[str, pd.Timestamp]) -> dict:
    """
    Calcule le cumul de flux de sève sur une période donnée.
    
    Args:
        df (pd.DataFrame): DataFrame contenant les données de flux de sève
        start_date (Union[str, pd.Timestamp]): Date de début de la période
        end_date (Union[str, pd.Timestamp]): Date de fin de la période
    
    Returns:
        dict: Dictionnaire contenant:
            - total_sap_flow (float): Cumul total de flux de sève
            - summary (str): Résumé textuel des résultats
    """
    # Conversion des dates en datetime si nécessaire
    start_date = pd.to_datetime(start_date)
    end_date = pd.to_datetime(end_date)
    
    # Conversion du TIMESTAMP en datetime si nécessaire
    df['TIMESTAMP'] = pd.to_datetime(df['TIMESTAMP'])
    
    # Filtrage des données pour la période spécifiée
    df_filtered = df[(df['TIMESTAMP'] >= start_date) & (df['TIMESTAMP'] <= end_date)]
    
    # Identification des colonnes de flux de sève
    sap_flow_cols = [col for col in df_filtered.columns if col.startswith('sap_flow_')]
    
    # Calcul du cumul pour chaque capteur
    cumulative_sap_flows = {}
    for col in sap_flow_cols:
        cumulative_sap_flows[col] = df_filtered[col].sum(skipna=True)
    
    # Calcul du cumul total
    total_sap_flow = sum(cumulative_sap_flows.values())
    
    # Préparation du résumé
    summary = (f"Cumul de flux de sève du {start_date.strftime('%d/%m/%Y')} "
              f"au {end_date.strftime('%d/%m/%Y')}:\n"
              f"Total: {total_sap_flow:.2f} unités\n\n"
              "Détail par capteur:\n")
    
    for col, value in cumulative_sap_flows.items():
        summary += f"{col}: {value:.2f} unités\n"
    
    return {
        'total_sap_flow': total_sap_flow,
        'sap_flow_by_sensor': cumulative_sap_flows,
        'summary': summary
    }

def gap_fill_ai(input_df: pd.DataFrame,
                max_gap: int = 60,
                window_size: int = 10) -> pd.DataFrame:
    """
    Remplit les valeurs manquantes dans un DataFrame en utilisant un modèle Random Forest.
    
    Args:
        input_df (pd.DataFrame): DataFrame d'entrée avec une colonne TIMESTAMP
        max_gap (int): Taille maximale des trous à combler (en nombre de points)
        window_size (int): Taille de la fenêtre pour l'entraînement (en nombre de points)
    
    Returns:
        pd.DataFrame: DataFrame avec les valeurs manquantes comblées
    
    Raises:
        ValueError: Si l'entrée n'est pas un DataFrame avec une colonne TIMESTAMP
    """
    from sklearn.ensemble import RandomForestRegressor
    
    # Vérification de l'entrée
    if not isinstance(input_df, pd.DataFrame) or 'TIMESTAMP' not in input_df.columns:
        raise ValueError("L'entrée doit être un DataFrame avec une colonne TIMESTAMP")
    
    # Copie du DataFrame pour éviter de modifier l'original
    df = input_df.copy()
    
    # Conversion du TIMESTAMP en datetime
    df['TIMESTAMP'] = pd.to_datetime(df['TIMESTAMP'])
    
    # Tri des données par TIMESTAMP
    df = df.sort_values('TIMESTAMP')
    
    # Identification des colonnes numériques (sauf TIMESTAMP)
    numeric_cols = df.select_dtypes(include=np.number).columns
    numeric_cols = [col for col in numeric_cols if col != 'TIMESTAMP']
    
    for col in numeric_cols:
        # Identification des trous
        is_na = df[col].isna()
        if not is_na.any():
            continue
        
        # Traitement des trous
        i = 0
        while i < len(df):
            if is_na[i]:
                # Trouver la fin du trou
                gap_start = i
                gap_end = gap_start
                while gap_end < len(df) - 1 and is_na[gap_end + 1]:
                    gap_end += 1
                
                gap_length = gap_end - gap_start + 1
                
                if gap_length <= max_gap:
                    # Préparation des données d'entraînement
                    train_start = max(0, gap_start - window_size)
                    train_end = min(len(df), gap_end + window_size)
                    train_data = df.iloc[train_start:train_end].copy()
                    train_data['index'] = range(len(train_data))
                    
                    # Sélection des données non manquantes pour l'entraînement
                    train_mask = ~train_data[col].isna()
                    if train_mask.sum() > 0:  # S'il y a des données d'entraînement
                        X_train = train_data.loc[train_mask, ['index']]
                        y_train = train_data.loc[train_mask, col]
                        
                        # Entraînement du modèle Random Forest
                        model = RandomForestRegressor(n_estimators=100, random_state=42)
                        model.fit(X_train, y_train)
                        
                        # Prédiction des valeurs manquantes
                        gap_indices = train_data.loc[~train_mask, 'index'].values.reshape(-1, 1)
                        predictions = model.predict(gap_indices)
                        
                        # Remplacement des valeurs manquantes
                        df.iloc[gap_start:gap_end + 1, df.columns.get_loc(col)] = predictions
                
                i = gap_end + 1
            else:
                i += 1
    
    return df

def test_calculate_tmi():
    """
    Test de la fonction calculate_tmi avec des données simples
    """
    # Créer des données de test
    dates = pd.date_range(start='2023-12-03', end='2023-12-04', freq='D')
    tm_data = pd.DataFrame({
        'TIMESTAMP': dates,
        'Tm_1a-TA-1': [7.03, 7.09]  # Valeurs pour les deux jours
    })
    
    stm_data = pd.DataFrame({
        'TIMESTAMP': dates,
        'sTm_1a-TA-1': [0.0025, 0.0025]  # Valeurs pour les deux jours
    })
    
    print("Test de calculate_tmi:")
    print("\nDonnées d'entrée:")
    print("\nTm:")
    print(tm_data)
    print("\nsTm:")
    print(stm_data)
    
    # Calculer Tmi
    result = calculate_tmi(tm_data, stm_data)
    
    # Afficher quelques points clés pour vérification
    print("\nPoints clés pour vérification:")
    
    # 1. Vérifier les valeurs de 00h à 8h30 (devrait être Tm du jour précédent)
    morning = result[result['TIMESTAMP'].dt.hour < 8]
    print("\n00h-08h30 (devrait être Tm du jour précédent):")
    for idx, row in morning.iterrows():
        print(f"{row['TIMESTAMP']}: {row['Tmi_1a-TA-1']}")
    
    # 2. Vérifier les valeurs de 8h30 à 19h30 (devrait augmenter de sTm à chaque pas)
    day_time = result[
        (result['TIMESTAMP'].dt.hour >= 8) & 
        ((result['TIMESTAMP'].dt.hour < 19) |
         ((result['TIMESTAMP'].dt.hour == 19) & (result['TIMESTAMP'].dt.minute <= 30)))
    ]
    print("\n8h30-19h30 (devrait augmenter de sTm à chaque pas):")
    for idx, row in day_time.iterrows():
        print(f"{row['TIMESTAMP']}: {row['Tmi_1a-TA-1']}")
    
    # 3. Vérifier les valeurs après 20h (devrait être Tm du jour actuel)
    evening = result[result['TIMESTAMP'].dt.hour >= 20]
    print("\n20h-23h30 (devrait être Tm du jour actuel):")
    for idx, row in evening.iterrows():
        print(f"{row['TIMESTAMP']}: {row['Tmi_1a-TA-1']}")

def test_calculate_tmi_real_data():
    """Test de calculate_tmi avec des données réelles"""
    # Créer les données de test
    dates = [
        '2023-12-02', '2023-12-03', '2023-12-04', '2023-12-05', 
        '2023-12-06', '2023-12-07', '2024-01-06', '2024-01-07', '2024-01-08'
    ]
    tm_values = [
        7.164999999999999, 7.150000000000002, 7.210000000000001,
        7.115000000000002, 7.075000000000003, 7.144999999999996,
        0.02500000000000213, 0.020000000000003126, 0.02499999999999858
    ]
    
    # Créer le DataFrame Tm
    tm_data = pd.DataFrame({
        'TIMESTAMP': pd.to_datetime(dates),
        'Tm_1a-TA-1': tm_values
    })
    
    # Calculer sTm
    stm_data = calculate_stm(tm_data)
    
    # Calculer Tmi
    result = calculate_tmi(tm_data, stm_data)
    
    # Afficher les résultats pour chaque jour
    for date in dates:
        dt = pd.to_datetime(date)
        day_data = result[result['TIMESTAMP'].dt.date == dt.date()]
        if not day_data.empty:
            print(f"\nValeurs pour le {date}:")
            for hour in [8, 12, 16, 20]:
                for minute in [0, 30]:
                    timestamp = pd.Timestamp(f"{date} {hour:02d}:{minute:02d}:00")
                    if timestamp in day_data['TIMESTAMP'].values:
                        value = day_data.loc[day_data['TIMESTAMP'] == timestamp, 'Tmi_1a-TA-1'].iloc[0]
                        print(f"{timestamp}: {value}")

def gap_fill_ai(input_df: pd.DataFrame,
                max_gap: int = 60,
                window_size: int = 48) -> pd.DataFrame:  # 48 points = 24h de données
    """
    Remplit les valeurs manquantes dans un DataFrame en utilisant un modèle Random Forest adaptatif.
    
    Args:
        input_df (pd.DataFrame): DataFrame d'entrée avec une colonne TIMESTAMP
        max_gap (int): Taille maximale des trous à combler (en nombre de points)
        window_size (int): Taille de la fenêtre pour l'entraînement (en nombre de points)
    
    Returns:
        pd.DataFrame: DataFrame avec les valeurs manquantes comblées
    
    Raises:
        ValueError: Si la colonne TIMESTAMP est manquante
    """
    if 'TIMESTAMP' not in input_df.columns:
        raise ValueError("La colonne TIMESTAMP est requise")
    
    df = input_df.copy()
    df['TIMESTAMP'] = pd.to_datetime(df['TIMESTAMP'])
    
    # Identifier les colonnes de données (non temporelles)
    data_cols = [col for col in df.columns if col != 'TIMESTAMP']
    
    # S'assurer que toutes les colonnes sont numériques
    for col in data_cols:
        df[col] = pd.to_numeric(df[col], errors='coerce')
    
    # Fonction pour trouver les segments de valeurs manquantes
    def find_missing_segments(mask):
        segments = []
        start = None
        for i, is_missing in enumerate(mask):
            if is_missing and start is None:
                start = i
            elif not is_missing and start is not None:
                segments.append((start, i))
                start = None
        if start is not None:
            segments.append((start, len(mask)))
        return segments
    
    # Pour chaque colonne avec des valeurs manquantes
    for col in data_cols:
        mask_nan = df[col].isna()
        if not mask_nan.any():
            continue
        
        # Créer les caractéristiques temporelles
        features_df = pd.DataFrame(index=df.index)
        
        # Caractéristiques cycliques pour l'heure
        hour = df['TIMESTAMP'].dt.hour + df['TIMESTAMP'].dt.minute / 60
        features_df['hour_sin'] = np.sin(2 * np.pi * hour / 24)
        features_df['hour_cos'] = np.cos(2 * np.pi * hour / 24)
        
        # Caractéristiques cycliques pour le jour
        day = df['TIMESTAMP'].dt.dayofyear
        features_df['day_sin'] = np.sin(2 * np.pi * day / 365)
        features_df['day_cos'] = np.cos(2 * np.pi * day / 365)
        
        # Moyennes mobiles sur différentes fenêtres
        for w in [3, 6, 12, 24]:  # 1.5h, 3h, 6h, 12h
            features_df[f'ma_{w}'] = df[col].rolling(window=w, center=True, min_periods=1).mean()
        
        # Différences de premier ordre
        features_df['diff'] = df[col].diff()
        features_df['diff_ma3'] = features_df['diff'].rolling(window=3, center=True, min_periods=1).mean()
        
        # Pour chaque segment de valeurs manquantes
        missing_segments = find_missing_segments(mask_nan)
        
        for start, end in missing_segments:
            gap_size = end - start
            if gap_size > max_gap:
                continue
            
            # Définir la fenêtre d'entraînement local
            window_start = max(0, start - window_size)
            window_end = min(len(df), end + window_size)
            
            # Extraire les données d'entraînement locales
            train_mask = ~mask_nan.iloc[window_start:window_end]
            if train_mask.sum() < 10:  # Minimum de points requis
                continue
            
            # Préparer les features pour l'entraînement
            feature_cols = features_df.columns.tolist()
            X_train = features_df.iloc[window_start:window_end][train_mask]
            y_train = df[col].iloc[window_start:window_end][train_mask]
            
            # Entraîner un modèle local
            model = RandomForestRegressor(
                n_estimators=200,
                max_depth=10,
                min_samples_split=3,
                min_samples_leaf=2,
                random_state=42
            )
            model.fit(X_train, y_train)
            
            # Préparer les données pour la prédiction
            X_pred = features_df.iloc[start:end]
            
            # Faire les prédictions
            predictions = model.predict(X_pred)
            
            # Lissage des prédictions
            predictions = pd.Series(predictions).rolling(
                window=3, center=True, min_periods=1).mean()
            
            # Mise à jour des valeurs
            df.loc[df.index[start:end], col] = predictions
    
    return df

def _calculate_tslope_chunk(args):
    """
    Fonction auxiliaire pour calculer un chunk de tslope en parallèle.
    
    Args:
        args: Tuple contenant (data_chunk, sf_cols, tslope_times_chunk)
    
    Returns:
        dict: Dictionnaire avec les résultats pour ce chunk
    """
    data_chunk, sf_cols, tslope_times_chunk = args
    
    def calculate_group_tslope_chunk(start_time, group_cols, data):
        """Calcule le Tslope pour un groupe de colonnes à partir d'un temps donné"""
        end_time = start_time + timedelta(minutes=20)
        start_data = data[data['TIMESTAMP'] == start_time][group_cols]
        end_data = data[data['TIMESTAMP'] == end_time][group_cols]
        
        if start_data.empty or end_data.empty:
            return pd.Series([np.nan] * len(group_cols), index=group_cols)
            
        tslope = (end_data.iloc[0] - start_data.iloc[0]) / 1200
        return tslope
    
    chunk_results = {}
    
    # Pour chaque interval de temps dans ce chunk
    for i in range(len(tslope_times_chunk)):
        start_time = tslope_times_chunk[i]
        end_time = tslope_times_chunk[i + 1] if i < len(tslope_times_chunk) - 1 else data_chunk['TIMESTAMP'].max()
        
        tslope_values = calculate_group_tslope_chunk(start_time, sf_cols, data_chunk)
        
        # Stocker les résultats pour cet intervalle
        mask = (data_chunk['TIMESTAMP'] >= start_time) & (data_chunk['TIMESTAMP'] < end_time)
        # Stocker les timestamps plutôt que le masque pour éviter les problèmes d'index
        timestamps = data_chunk.loc[mask, 'TIMESTAMP'].values
        chunk_results[start_time] = {
            'timestamps': timestamps,
            'tslope_values': tslope_values
        }
    
    return chunk_results

def calculate_tslope_parallel(data: pd.DataFrame, n_processes: int = None) -> pd.DataFrame:
    """
    Version parallélisée du calcul de Tslope pour les capteurs SF.
    
    Args:
        data (pd.DataFrame): DataFrame contenant les données, avec les colonnes TIMESTAMP et SF_*
        n_processes (int): Nombre de processus à utiliser (par défaut : optimal automatique)
    
    Returns:
        pd.DataFrame: DataFrame avec les timestamps et les Tslopes calculés pour chaque groupe
    """
    if n_processes is None:
        n_processes = get_optimal_process_count(len(data))
    
    # Conversion du TIMESTAMP en datetime si nécessaire
    data = data.copy()
    data['TIMESTAMP'] = pd.to_datetime(data['TIMESTAMP'])
    
    # Identification des colonnes SF
    sf_cols = [col for col in data.columns if col.startswith('SF_')]
    
    # Ensure SF columns are numeric
    data = ensure_numeric_columns(data, sf_cols)
    
    # Initialisation du DataFrame de résultats avec tous les timestamps originaux
    result = pd.DataFrame({'TIMESTAMP': data['TIMESTAMP']})
    
    # Calcul des temps de début pour chaque intervalle de 30 minutes
    tslope_times = pd.date_range(start=data['TIMESTAMP'].min(),
                                end=data['TIMESTAMP'].max(),
                                freq='30min')
    
    # Initialisation des colonnes Tslope avec NaN
    for col in sf_cols:
        result[f'Tslope_{col}'] = np.nan
    
    # Si peu d'intervalles, utiliser la version séquentielle
    if len(tslope_times) < n_processes * 2:
        warnings.warn("Peu d'intervalles détectés, utilisation de la version séquentielle")
        return calculate_tslope(data)
    
    # Division des intervalles de temps en chunks pour la parallélisation
    chunk_size = max(1, len(tslope_times) // n_processes)
    time_chunks = [tslope_times[i:i + chunk_size] for i in range(0, len(tslope_times), chunk_size)]
    
    # Préparation des arguments pour chaque processus
    process_args = []
    for time_chunk in time_chunks:
        # Filtrer les données pour couvrir la plage de temps nécessaire
        start_time = time_chunk[0] - timedelta(minutes=20)  # Buffer pour les calculs
        end_time = time_chunk[-1] + timedelta(minutes=30)
        data_filtered = data[(data['TIMESTAMP'] >= start_time) & (data['TIMESTAMP'] <= end_time)].copy()
        
        process_args.append((data_filtered, sf_cols, time_chunk))
    
    try:
        # Exécution parallèle
        with Pool(processes=n_processes) as pool:
            chunk_results_list = pool.map(_calculate_tslope_chunk, process_args)
        
        # Fusion des résultats
        for chunk_results in chunk_results_list:
            for start_time, time_result in chunk_results.items():
                timestamps = time_result['timestamps']
                tslope_values = time_result['tslope_values']
                
                # Attribution des valeurs de Tslope pour l'intervalle
                for sf_col, tslope_col in zip(sf_cols, [f'Tslope_{col}' for col in sf_cols]):
                    # Ajuster le masque pour correspondre au DataFrame résultat
                    result_mask = result['TIMESTAMP'].isin(timestamps)
                    result.loc[result_mask, tslope_col] = tslope_values[sf_col]
        
        print(f"Calcul parallèle de tslope terminé avec {n_processes} processus")
        
    except Exception as e:
        warnings.warn(f"Erreur lors du calcul parallèle: {str(e)}. Utilisation de la version séquentielle.")
        return calculate_tslope(data)
    
    return result

def _calculate_tslope_tc_chunk(args):
    """
    Fonction auxiliaire pour calculer un chunk de tslope TC en parallèle.
    
    Args:
        args: Tuple contenant (data_chunk, tc_cols, tslope_times_chunk)
    
    Returns:
        dict: Dictionnaire avec les résultats pour ce chunk
    """
    data_chunk, tc_cols, tslope_times_chunk = args
    
    def calculate_group_tslope_chunk(start_time: pd.Timestamp,
                                   group_cols: List[str], data: pd.DataFrame) -> np.ndarray:
        """
        Calcule le Tslope pour un groupe de colonnes sur un intervalle de temps.
        """
        end_time = start_time + pd.Timedelta(minutes=20)
        start_data = data[data['TIMESTAMP'] == start_time][group_cols]
        end_data = data[data['TIMESTAMP'] == end_time][group_cols]
        
        if start_data.empty or end_data.empty:
            return np.full(len(group_cols), np.nan)
        
        start_values = pd.to_numeric(start_data.iloc[0], errors='coerce')
        end_values = pd.to_numeric(end_data.iloc[0], errors='coerce')
        
        return (end_values - start_values) / 1200  # 1200 secondes = 20 minutes
    
    chunk_results = {}
    
    # Calcul de Tslope pour chaque intervalle dans ce chunk
    for i in range(len(tslope_times_chunk) - 1):
        start_time = tslope_times_chunk[i]
        end_time = tslope_times_chunk[i + 1]
        
        tslope_values = calculate_group_tslope_chunk(start_time, tc_cols, data_chunk)
        
        # Attribution des valeurs Tslope à l'intervalle correspondant
        mask = (data_chunk['TIMESTAMP'] >= start_time) & (data_chunk['TIMESTAMP'] < end_time)
        # Stocker les timestamps plutôt que le masque pour éviter les problèmes d'index
        timestamps = data_chunk.loc[mask, 'TIMESTAMP'].values
        chunk_results[start_time] = {
            'timestamps': timestamps,
            'tslope_values': tslope_values,
            'end_time': end_time
        }
    
    # Traitement du dernier intervalle si nécessaire
    if len(tslope_times_chunk) > 0:
        last_start = tslope_times_chunk[-1]
        last_values = calculate_group_tslope_chunk(last_start, tc_cols, data_chunk)
        mask = data_chunk['TIMESTAMP'] >= last_start
        # Stocker les timestamps plutôt que le masque pour éviter les problèmes d'index
        timestamps = data_chunk.loc[mask, 'TIMESTAMP'].values
        chunk_results[last_start] = {
            'timestamps': timestamps,
            'tslope_values': last_values,
            'end_time': None  # Pas de fin définie pour le dernier
        }
    
    return chunk_results

def calculate_tslope_tc_parallel(data: pd.DataFrame, n_processes: int = None) -> pd.DataFrame:
    """
    Version parallélisée du calcul de Tslope pour les capteurs TC.
    
    Args:
        data (pd.DataFrame): DataFrame contenant les données, avec les colonnes TIMESTAMP et TC
        n_processes (int): Nombre de processus à utiliser (par défaut : optimal automatique)
    
    Returns:
        pd.DataFrame: DataFrame avec les timestamps et les Tslopes calculés pour chaque capteur TC
    """
    if n_processes is None:
        n_processes = get_optimal_process_count(len(data))
    
    # Conversion du TIMESTAMP en datetime
    data['TIMESTAMP'] = pd.to_datetime(data['TIMESTAMP'])
    
    # Identification des colonnes TC
    tc_cols = [col for col in data.columns if col.startswith('TC_')]
    
    # Initialisation du DataFrame résultat
    result = pd.DataFrame({'TIMESTAMP': data['TIMESTAMP']})
    
    # Calcul des timestamps pour les intervalles de 30 minutes
    tslope_times = pd.date_range(start=data['TIMESTAMP'].min(),
                               end=data['TIMESTAMP'].max(),
                               freq='30min')
    
    # Initialisation des colonnes Tslope avec NaN
    for tc_col in tc_cols:
        result[f'Tslope_{tc_col}'] = np.nan
    
    # Si peu d'intervalles, utiliser la version séquentielle
    if len(tslope_times) < n_processes * 2:
        warnings.warn("Peu d'intervalles détectés, utilisation de la version séquentielle pour TC")
        return calculate_tslope_tc(data)
    
    # Division des intervalles de temps en chunks pour la parallélisation
    chunk_size = max(1, len(tslope_times) // n_processes)
    time_chunks = [tslope_times[i:i + chunk_size] for i in range(0, len(tslope_times), chunk_size)]
    
    # Préparation des arguments pour chaque processus
    process_args = []
    for time_chunk in time_chunks:
        # Filtrer les données pour couvrir la plage de temps nécessaire
        start_time = time_chunk[0] - pd.Timedelta(minutes=20)  # Buffer pour les calculs
        end_time = time_chunk[-1] + pd.Timedelta(minutes=30)
        data_filtered = data[(data['TIMESTAMP'] >= start_time) & (data['TIMESTAMP'] <= end_time)].copy()
        
        process_args.append((data_filtered, tc_cols, time_chunk))
    
    try:
        # Exécution parallèle
        with Pool(processes=n_processes) as pool:
            chunk_results_list = pool.map(_calculate_tslope_tc_chunk, process_args)
        
        # Fusion des résultats
        for chunk_results in chunk_results_list:
            for start_time, time_result in chunk_results.items():
                timestamps = time_result['timestamps']
                tslope_values = time_result['tslope_values']
                
                # Attribution des valeurs de Tslope
                for j, tc_col in enumerate(tc_cols):
                    # Ajuster le masque pour correspondre au DataFrame résultat
                    result_mask = result['TIMESTAMP'].isin(timestamps)
                    result.loc[result_mask, f'Tslope_{tc_col}'] = tslope_values[j]
        
        print(f"Calcul parallèle de tslope TC terminé avec {n_processes} processus")
        
    except Exception as e:
        warnings.warn(f"Erreur lors du calcul parallèle TC: {str(e)}. Utilisation de la version séquentielle.")
        return calculate_tslope_tc(data)
    
    return result

def get_optimal_process_count(data_size: int = None, memory_per_process_mb: int = 200) -> int:
    """
    Détermine le nombre optimal de processus en fonction des ressources système.
    
    Args:
        data_size (int): Taille du dataset (nombre de lignes)
        memory_per_process_mb (int): Mémoire estimée par processus en MB
    
    Returns:
        int: Nombre optimal de processus
    """
    try:
        # Nombre de cœurs CPU disponibles
        cpu_cores = cpu_count()
        
        # Mémoire RAM disponible en MB (si psutil disponible)
        max_processes_memory = cpu_cores  # Valeur par défaut
        if PSUTIL_AVAILABLE:
            try:
                memory_info = psutil.virtual_memory()
                available_memory_mb = memory_info.available / (1024 * 1024)
                
                # Calculer le nombre de processus basé sur la RAM
                if memory_per_process_mb > 0:
                    max_processes_memory = int(available_memory_mb / memory_per_process_mb)
            except:
                pass  # Utiliser la valeur par défaut
        
        # Ajustement basé sur la taille des données
        if data_size is not None:
            if data_size < 5000:
                # Petites données : 1-2 processus max
                optimal_count = min(2, cpu_cores)
            elif data_size < 20000:
                # Données moyennes : utiliser jusqu'à la moitié des cœurs
                optimal_count = min(max(2, cpu_cores // 2), cpu_cores)
            else:
                # Grandes données : utiliser la plupart des cœurs
                optimal_count = max(2, min(cpu_cores - 1, cpu_cores))
        else:
            # Si pas d'info sur la taille, utiliser 75% des cœurs
            optimal_count = max(1, int(cpu_cores * 0.75))
        
        # Limiter par la mémoire disponible si psutil est disponible
        if PSUTIL_AVAILABLE:
            optimal_count = min(optimal_count, max_processes_memory)
        
        # Limites absolues
        optimal_count = max(1, min(optimal_count, 16))  # Entre 1 et 16
        
        # Ne pas dépasser le nombre de cœurs logiques
        optimal_count = min(optimal_count, cpu_cores)
        
        return optimal_count
        
    except Exception as e:
        warnings.warn(f"Erreur lors du calcul du nombre optimal de processus: {e}")
        # Fallback sécurisé
        return min(4, cpu_count())

def get_system_info() -> dict:
    """
    Retourne des informations sur le système pour optimiser les performances.
    
    Returns:
        dict: Informations système
    """
    try:
        cpu_cores = cpu_count()
        
        if PSUTIL_AVAILABLE:
            try:
                memory_info = psutil.virtual_memory()
                cpu_logical = psutil.cpu_count(logical=True)
                
                return {
                    'cpu_cores': cpu_cores,
                    'cpu_logical': cpu_logical,
                    'memory_total_gb': memory_info.total / (1024**3),
                    'memory_available_gb': memory_info.available / (1024**3),
                    'memory_percent': memory_info.percent,
                    'optimal_processes': get_optimal_process_count()
                }
            except Exception as e:
                warnings.warn(f"Erreur psutil: {e}")
        
        # Fallback sans psutil
        return {
            'cpu_cores': cpu_cores,
            'cpu_logical': cpu_cores,
            'memory_total_gb': 8.0,  # Valeur par défaut
            'memory_available_gb': 4.0,  # Valeur par défaut
            'memory_percent': 50.0,
            'optimal_processes': get_optimal_process_count()
        }
        
    except Exception as e:
        warnings.warn(f"Impossible de récupérer les informations système: {e}")
        return {
            'cpu_cores': cpu_count(),
            'cpu_logical': cpu_count(),
            'memory_total_gb': 8.0,
            'memory_available_gb': 4.0,
            'memory_percent': 50.0,
            'optimal_processes': min(4, cpu_count())
        }

def _calculate_baseline_chunk(args):
    """
    Fonction auxiliaire pour calculer un chunk de baseline en parallèle.
    Note: Le calcul de baseline est séquentiel par nature, mais on peut paralléliser par colonnes SF.
    
    Args:
        args: Tuple contenant (data_chunk, tslope_chunk, sf_cols_chunk, pattern)
    
    Returns:
        dict: Dictionnaire avec les résultats pour ce chunk de colonnes
    """
    data_chunk, tslope_chunk, sf_cols_chunk, pattern = args
    
    # Initialisation du résultat pour ce chunk
    result_chunk = {}
    
    # Pour chaque colonne SF dans ce chunk
    for sf_col in sf_cols_chunk:
        baseline_col = f'Baseline_{sf_col[3:]}'
        
        # Initialisation de la colonne baseline
        baseline_values = [None] * len(data_chunk)
        
        # La première valeur est toujours la valeur SF
        baseline_values[0] = data_chunk.iloc[0][sf_col]
        
        # Pour chaque point de données suivant
        pattern_pos = 0
        found_first_300 = False
        
        for i in range(1, len(data_chunk)):
            current_timestep = pattern[pattern_pos]
            
            # Détecter si c'est le deuxième 300s ou le 600s
            is_second_300 = current_timestep == 300 and found_first_300
            is_600 = current_timestep == 600
            
            if current_timestep == 300 and not found_first_300:
                found_first_300 = True
                
            if is_second_300 or is_600:
                # Copier la valeur SF directement
                baseline_values[i] = data_chunk.iloc[i][sf_col]
            else:
                # Calculer baseline = baseline_précédente + (tslope * timestep)
                prev_baseline = baseline_values[i-1]
                tslope = tslope_chunk.iloc[i][f'Tslope_{sf_col}']
                
                if pd.notna(prev_baseline) and pd.notna(tslope):
                    new_baseline = prev_baseline + (tslope * current_timestep)
                    baseline_values[i] = new_baseline
            
            # Mise à jour de la position dans le pattern
            pattern_pos = (pattern_pos + 1) % len(pattern)
            # Réinitialiser found_first_300 quand on revient au début du pattern
            if pattern_pos == 0:
                found_first_300 = False
        
        result_chunk[baseline_col] = baseline_values
    
    return result_chunk

def calculate_baseline_parallel(data: pd.DataFrame, tslope_data: pd.DataFrame, 
                              pattern: List[int], n_processes: int = None) -> pd.DataFrame:
    """
    Version parallélisée du calcul de baseline.
    Parallélise par colonnes SF (chaque processus traite un sous-ensemble de colonnes).
    
    Args:
        data (pd.DataFrame): DataFrame contenant les données avec TIMESTAMP et colonnes SF_
        tslope_data (pd.DataFrame): DataFrame contenant les Tslope calculés
        pattern (List[int]): Liste des timesteps à utiliser
        n_processes (int): Nombre de processus à utiliser
    
    Returns:
        pd.DataFrame: DataFrame avec les valeurs de baseline calculées
    """
    if n_processes is None:
        n_processes = get_optimal_process_count(len(data))
    
    # Vérification des données d'entrée
    if 'TIMESTAMP' not in data.columns:
        raise ValueError("La colonne TIMESTAMP est requise")
    
    # Identification des colonnes SF_
    sf_cols = [col for col in data.columns if col.startswith('SF_')]
    if not sf_cols:
        raise ValueError("Aucune colonne SF_ trouvée dans les données")
    
    # Si peu de colonnes, utiliser la version séquentielle
    if len(sf_cols) < n_processes:
        warnings.warn("Peu de colonnes SF détectées, utilisation de la version séquentielle pour baseline")
        return calculate_baseline(data, tslope_data, pattern)
    
    # Ensure columns are numeric
    data = ensure_numeric_columns(data, sf_cols)
    tslope_cols = [f'Tslope_{col}' for col in sf_cols]
    tslope_data = ensure_numeric_columns(tslope_data, tslope_cols)
    
    # Division des colonnes SF en chunks pour la parallélisation
    chunk_size = max(1, len(sf_cols) // n_processes)
    sf_chunks = [sf_cols[i:i + chunk_size] for i in range(0, len(sf_cols), chunk_size)]
    
    # Préparation des arguments pour chaque processus
    process_args = []
    for sf_chunk in sf_chunks:
        process_args.append((data.copy(), tslope_data.copy(), sf_chunk, pattern))
    
    try:
        # Exécution parallèle
        with Pool(processes=n_processes) as pool:
            chunk_results_list = pool.map(_calculate_baseline_chunk, process_args)
        
        # Création du DataFrame résultat
        result = pd.DataFrame({'TIMESTAMP': data['TIMESTAMP'].copy()})
        
        # Fusion des résultats
        for chunk_results in chunk_results_list:
            for baseline_col, baseline_values in chunk_results.items():
                result[baseline_col] = baseline_values
        
        print(f"Calcul parallèle de baseline terminé avec {n_processes} processus")
        
    except Exception as e:
        warnings.warn(f"Erreur lors du calcul parallèle baseline: {str(e)}. Utilisation de la version séquentielle.")
        return calculate_baseline(data, tslope_data, pattern)
    
    return result

def _calculate_delta_t_chunk(args):
    """
    Fonction auxiliaire pour calculer un chunk de delta_t en parallèle.
    
    Args:
        args: Tuple contenant (sf_data_chunk, baseline_data_chunk, sf_cols_chunk)
    
    Returns:
        dict: Dictionnaire avec les résultats pour ce chunk de colonnes
    """
    sf_data_chunk, baseline_data_chunk, sf_cols_chunk = args
    
    result_chunk = {}
    
    # Pour chaque colonne SF dans ce chunk
    for sf_col in sf_cols_chunk:
        baseline_col = f'Baseline_{sf_col[3:]}'
        delta_col = f'DeltaT_{sf_col[3:]}'
        
        if baseline_col not in baseline_data_chunk.columns:
            continue
        
        # Conversion explicite en numérique
        sf_values = pd.to_numeric(sf_data_chunk[sf_col], errors='coerce')
        baseline_values = pd.to_numeric(baseline_data_chunk[baseline_col], errors='coerce')
        
        # Calcul du Delta T
        result_chunk[delta_col] = sf_values - baseline_values
    
    return result_chunk

def calculate_delta_t_parallel(sf_data: pd.DataFrame, baseline_data: pd.DataFrame, 
                             n_processes: int = None) -> pd.DataFrame:
    """
    Version parallélisée du calcul de Delta T.
    Parallélise par colonnes SF (chaque processus traite un sous-ensemble de colonnes).
    
    Args:
        sf_data: DataFrame contenant les données SF originales
        baseline_data: DataFrame contenant les données de baseline calculées
        n_processes (int): Nombre de processus à utiliser
        
    Returns:
        DataFrame avec les timestamps et les Delta T calculés pour chaque capteur SF
    """
    if n_processes is None:
        n_processes = get_optimal_process_count(len(sf_data))
    
    # S'assurer que TIMESTAMP est au format datetime
    sf_data = sf_data.copy()
    baseline_data = baseline_data.copy()
    sf_data['TIMESTAMP'] = pd.to_datetime(sf_data['TIMESTAMP'])
    baseline_data['TIMESTAMP'] = pd.to_datetime(baseline_data['TIMESTAMP'])
    
    # Identification des colonnes SF_
    sf_cols = [col for col in sf_data.columns if col.startswith('SF_')]
    if not sf_cols:
        raise ValueError("Aucune colonne SF_ trouvée dans les données")
    
    # Si peu de colonnes, utiliser la version séquentielle
    if len(sf_cols) < n_processes:
        warnings.warn("Peu de colonnes SF détectées, utilisation de la version séquentielle pour delta_t")
        return calculate_delta_t(sf_data, baseline_data)
    
    # Ensure columns are numeric
    sf_data = ensure_numeric_columns(sf_data, sf_cols)
    baseline_cols = [col for col in baseline_data.columns if col.startswith('Baseline_')]
    baseline_data = ensure_numeric_columns(baseline_data, baseline_cols)
    
    # Division des colonnes SF en chunks pour la parallélisation
    chunk_size = max(1, len(sf_cols) // n_processes)
    sf_chunks = [sf_cols[i:i + chunk_size] for i in range(0, len(sf_cols), chunk_size)]
    
    # Préparation des arguments pour chaque processus
    process_args = []
    for sf_chunk in sf_chunks:
        process_args.append((sf_data.copy(), baseline_data.copy(), sf_chunk))
    
    try:
        # Exécution parallèle
        with Pool(processes=n_processes) as pool:
            chunk_results_list = pool.map(_calculate_delta_t_chunk, process_args)
        
        # Création du DataFrame résultat
        result = pd.DataFrame({'TIMESTAMP': sf_data['TIMESTAMP'].copy()})
        
        # Fusion des résultats
        for chunk_results in chunk_results_list:
            for delta_col, delta_values in chunk_results.items():
                result[delta_col] = delta_values
        
        print(f"Calcul parallèle de delta_t terminé avec {n_processes} processus")
        
    except Exception as e:
        warnings.warn(f"Erreur lors du calcul parallèle delta_t: {str(e)}. Utilisation de la version séquentielle.")
        return calculate_delta_t(sf_data, baseline_data)
    
    return result

def create_t600_dataframe_parallel(delta_t_data: pd.DataFrame, n_processes: int = None) -> pd.DataFrame:
    """
    Version parallélisée de create_t600_dataframe.
    Note: Cette fonction est déjà très rapide, le parallélisme n'apporte pas de gain significatif.
    Cette version existe pour la cohérence de l'interface.
    
    Args:
        delta_t_data (pd.DataFrame): DataFrame contenant les données Delta T
        n_processes (int): Nombre de processus (ignoré, utilisé pour la cohérence)
    
    Returns:
        pd.DataFrame: DataFrame avec les timestamps T600 et les valeurs correspondantes
    """
    # Pour cette fonction, le parallélisme n'apporte pas de gain
    # On utilise directement la version séquentielle
    print("Calcul de T600 (version optimisée séquentielle)")
    return create_t600_dataframe(delta_t_data)

# Fonctions parallèles pour Tm, sTm, Tmi et K

def _calculate_tm_chunk(args):
    """
    Calcule Tm pour un sous-ensemble de colonnes T600.
    
    Args:
        args: tuple contenant (t600_data, t600_cols_chunk)
    
    Returns:
        dict: Résultats Tm pour les colonnes du chunk
    """
    t600_data, t600_cols_chunk = args
    
    # Filtrage des données entre 20h et 8h
    night_mask = ((t600_data['TIMESTAMP'].dt.hour >= 20) | 
                 (t600_data['TIMESTAMP'].dt.hour <= 8))
    night_data = t600_data[night_mask].copy()
    
    # Pour les heures après minuit, on associe à la nuit précédente
    night_data['Night'] = night_data['TIMESTAMP'].dt.date
    night_data.loc[night_data['TIMESTAMP'].dt.hour <= 8, 'Night'] = \
        night_data.loc[night_data['TIMESTAMP'].dt.hour <= 8, 'TIMESTAMP'].dt.date - pd.Timedelta(days=1)
    
    # Résultats pour ce chunk
    chunk_results = {}
    
    # Pour chaque nuit et chaque capteur du chunk, calculer le maximum
    for night, night_group in night_data.groupby('Night'):
        if night not in chunk_results:
            chunk_results[night] = {'Night': night}
        
        for col in t600_cols_chunk:
            if col in night_group.columns:
                # Prendre la valeur maximale
                chunk_results[night][f'Tm_{col[5:]}'] = night_group[col].max()
    
    return chunk_results

def calculate_tm_parallel(t600_data: pd.DataFrame, n_processes: int = None) -> pd.DataFrame:
    """
    Version parallèle de calculate_tm qui distribue le calcul par colonnes T600.
    
    Args:
        t600_data (pd.DataFrame): DataFrame contenant les données T600 avec une colonne TIMESTAMP
        n_processes (int, optional): Nombre de processus à utiliser. Si None, utilise get_optimal_process_count()
        
    Returns:
        pd.DataFrame: DataFrame avec une ligne par nuit et les valeurs Tm pour chaque capteur
    """
    try:
        # Vérifications initiales
        if 'TIMESTAMP' not in t600_data.columns:
            raise ValueError("La colonne TIMESTAMP est requise dans les données T600")
        
        # Conversion du TIMESTAMP en datetime si nécessaire
        data = t600_data.copy()
        data['TIMESTAMP'] = pd.to_datetime(data['TIMESTAMP'])
        
        # Identification des colonnes T600
        t600_cols = [col for col in data.columns if col.startswith('T600_')]
        if not t600_cols:
            raise ValueError("Aucune colonne T600_ trouvée dans les données")
        
        # Déterminer le nombre optimal de processus
        if n_processes is None:
            n_processes = get_optimal_process_count(len(data))
        
        # Limiter le nombre de processus au nombre de colonnes
        n_processes = min(n_processes, len(t600_cols))
        
        if n_processes <= 1:
            # Fallback vers la version séquentielle
            return calculate_tm(t600_data)
        
        # Diviser les colonnes T600 en chunks
        chunk_size = max(1, len(t600_cols) // n_processes)
        t600_chunks = [t600_cols[i:i + chunk_size] for i in range(0, len(t600_cols), chunk_size)]
        
        # Préparer les arguments pour chaque processus
        args_list = [(data, chunk) for chunk in t600_chunks]
        
        # Traitement parallèle
        with Pool(processes=n_processes) as pool:
            chunk_results = pool.map(_calculate_tm_chunk, args_list)
        
        # Fusionner les résultats de tous les chunks
        all_nights = set()
        for chunk_result in chunk_results:
            all_nights.update(chunk_result.keys())
        
        # Créer le DataFrame final
        result_data = []
        for night in sorted(all_nights):
            night_result = {'Night': night}
            for chunk_result in chunk_results:
                if night in chunk_result:
                    night_result.update({k: v for k, v in chunk_result[night].items() if k != 'Night'})
            result_data.append(night_result)
        
        # Création du DataFrame final
        tm_data = pd.DataFrame(result_data)
        
        # Conversion de la colonne Night en TIMESTAMP (début de la nuit à 20h)
        tm_data['TIMESTAMP'] = pd.to_datetime(tm_data['Night']) + pd.Timedelta(hours=20)
        
        # Sélection des colonnes pour le résultat final
        tm_cols = [f'Tm_{col[5:]}' for col in t600_cols]
        available_tm_cols = [col for col in tm_cols if col in tm_data.columns]
        
        return tm_data[['TIMESTAMP'] + available_tm_cols]
        
    except Exception as e:
        warnings.warn(f"Erreur dans le calcul parallèle de Tm: {str(e)}. Utilisation de la version séquentielle.")
        return calculate_tm(t600_data)

def _calculate_stm_chunk(args):
    """
    Calcule sTm pour un sous-ensemble de colonnes Tm.
    
    Args:
        args: tuple contenant (tm_data, tm_cols_chunk, all_timestamps)
    
    Returns:
        dict: Résultats sTm pour les colonnes du chunk
    """
    tm_data, tm_cols_chunk, all_timestamps = args
    
    # Résultats pour ce chunk
    chunk_results = {}
    
    # Pour chaque colonne Tm du chunk
    for tm_col in tm_cols_chunk:
        if tm_col not in tm_data.columns:
            continue
            
        stm_col = f'sTm_{tm_col[3:]}'  # Remplace Tm_ par sTm_
        chunk_results[stm_col] = {}
        
        # Pour chaque jour (à partir du deuxième)
        for i in range(1, len(tm_data)):
            current_date = tm_data.iloc[i]['TIMESTAMP'].date()
            current_tm = tm_data.iloc[i][tm_col]
            prev_tm = tm_data.iloc[i-1][tm_col]
            
            # Calculer sTm pour ce jour
            stm = (current_tm - prev_tm) / 24
            
            # Stocker pour tous les timestamps de ce jour entre 8h30 et 19h30
            day_timestamps = [ts for ts in all_timestamps 
                            if ts.date() == current_date and
                            ((ts.hour == 8 and ts.minute >= 30) or
                             (ts.hour > 8 and ts.hour < 19) or
                             (ts.hour == 19 and ts.minute <= 30))]
            
            for ts in day_timestamps:
                chunk_results[stm_col][ts] = stm
    
    return chunk_results

def calculate_stm_parallel(tm_data: pd.DataFrame, n_processes: int = None) -> pd.DataFrame:
    """
    Version parallèle de calculate_stm qui distribue le calcul par colonnes Tm.
    
    Args:
        tm_data (pd.DataFrame): DataFrame contenant les données Tm avec TIMESTAMP
        n_processes (int, optional): Nombre de processus à utiliser. Si None, utilise get_optimal_process_count()
        
    Returns:
        pd.DataFrame: DataFrame avec les valeurs sTm remplies entre 8h30 et 19h30
    """
    try:
        # Vérifications initiales
        if 'TIMESTAMP' not in tm_data.columns:
            raise ValueError("La colonne TIMESTAMP est requise dans les données Tm")
        
        # Conversion du TIMESTAMP en datetime si nécessaire
        data = tm_data.copy()
        data['TIMESTAMP'] = pd.to_datetime(data['TIMESTAMP'])
        data = data.sort_values('TIMESTAMP')
        
        # Identification des colonnes Tm
        tm_cols = [col for col in data.columns if col.startswith('Tm_')]
        if not tm_cols:
            raise ValueError("Aucune colonne Tm_ trouvée dans les données")
        
        # Déterminer le nombre optimal de processus
        if n_processes is None:
            n_processes = get_optimal_process_count(len(data))
        
        # Limiter le nombre de processus au nombre de colonnes
        n_processes = min(n_processes, len(tm_cols))
        
        if n_processes <= 1:
            # Fallback vers la version séquentielle
            return calculate_stm(tm_data)
        
        # Création d'un DataFrame avec des pas de 30 minutes
        start_date = data['TIMESTAMP'].min()
        end_date = data['TIMESTAMP'].max()
        all_timestamps = pd.date_range(start=start_date, end=end_date, freq='30min')
        
        # Diviser les colonnes Tm en chunks
        chunk_size = max(1, len(tm_cols) // n_processes)
        tm_chunks = [tm_cols[i:i + chunk_size] for i in range(0, len(tm_cols), chunk_size)]
        
        # Préparer les arguments pour chaque processus
        args_list = [(data, chunk, all_timestamps) for chunk in tm_chunks]
        
        # Traitement parallèle
        with Pool(processes=n_processes) as pool:
            chunk_results = pool.map(_calculate_stm_chunk, args_list)
        
        # Créer le DataFrame résultat
        result = pd.DataFrame({'TIMESTAMP': all_timestamps})
        
        # Fusionner les résultats de tous les chunks
        for chunk_result in chunk_results:
            for stm_col, timestamp_values in chunk_result.items():
                result[stm_col] = None
                for timestamp, value in timestamp_values.items():
                    mask = result['TIMESTAMP'] == timestamp
                    result.loc[mask, stm_col] = value
        
        return result
        
    except Exception as e:
        warnings.warn(f"Erreur dans le calcul parallèle de sTm: {str(e)}. Utilisation de la version séquentielle.")
        return calculate_stm(tm_data)

def _calculate_tmi_chunk(args):
    """
    Calcule Tmi pour un sous-ensemble de colonnes Tm.
    
    Args:
        args: tuple contenant (tm_data, stm_data, tm_cols_chunk, all_timestamps)
    
    Returns:
        dict: Résultats Tmi pour les colonnes du chunk
    """
    tm_data, stm_data, tm_cols_chunk, all_timestamps = args
    
    # Résultats pour ce chunk
    chunk_results = {}
    
    # Pour chaque colonne Tm du chunk
    for tm_col in tm_cols_chunk:
        if tm_col not in tm_data.columns:
            continue
            
        tmi_col = f'Tmi_{tm_col[3:]}'  # Remplace Tm_ par Tmi_
        stm_col = f'sTm_{tm_col[3:]}'  # Colonne sTm correspondante
        
        if stm_col not in stm_data.columns:
            continue
        
        chunk_results[tmi_col] = {}
        
        # Pour chaque jour
        unique_dates = tm_data['TIMESTAMP'].dt.date.unique()
        for current_date in unique_dates:
            # Obtenir les données du jour courant et du jour précédent
            day_data = tm_data[tm_data['TIMESTAMP'].dt.date == current_date]
            if day_data.empty:
                continue
                
            current_tm = day_data[tm_col].iloc[0]
            
            # Obtenir Tm du jour précédent
            prev_date = current_date - pd.Timedelta(days=1)
            prev_data = tm_data[tm_data['TIMESTAMP'].dt.date == prev_date]
            prev_tm = prev_data[tm_col].iloc[0] if not prev_data.empty else current_tm
            
            # Obtenir la valeur sTm pour ce jour
            day_stm_data = stm_data[stm_data['TIMESTAMP'].dt.date == current_date]
            day_stm = None
            if not day_stm_data.empty:
                valid_stm = day_stm_data[day_stm_data[stm_col].notna()]
                if not valid_stm.empty:
                    day_stm = valid_stm[stm_col].iloc[0]
            
            if day_stm is None:
                day_stm = (current_tm - prev_tm) / 24
            
            # Remplir les valeurs pour ce jour
            day_timestamps = [ts for ts in all_timestamps if ts.date() == current_date]
            
            for timestamp in day_timestamps:
                # Entre 00h et 8h30 : utiliser Tm du jour précédent
                if timestamp.hour < 8 or (timestamp.hour == 8 and timestamp.minute < 30):
                    chunk_results[tmi_col][timestamp] = prev_tm
                
                # Entre 8h30 et 19h30 : interpoler
                elif ((timestamp.hour == 8 and timestamp.minute >= 30) or
                      (timestamp.hour > 8 and timestamp.hour < 19) or
                      (timestamp.hour == 19 and timestamp.minute <= 30)):
                    
                    # Calculer le nombre de demi-heures depuis 8h30
                    total_minutes = timestamp.hour * 60 + timestamp.minute
                    start_minutes = 8 * 60 + 30  # 8h30 en minutes
                    periods = (total_minutes - start_minutes) // 30 + 1  # +1 car on commence à n=1
                    
                    # Interpoler
                    chunk_results[tmi_col][timestamp] = prev_tm + (periods * day_stm)
                
                # Entre 20h et 23h30 : utiliser Tm du jour actuel
                elif timestamp.hour >= 20 or (timestamp.hour == 19 and timestamp.minute > 30):
                    chunk_results[tmi_col][timestamp] = current_tm
    
    return chunk_results

def calculate_tmi_parallel(tm_data: pd.DataFrame, stm_data: pd.DataFrame, n_processes: int = None) -> pd.DataFrame:
    """
    Version parallèle de calculate_tmi qui distribue le calcul par colonnes Tm.
    
    Args:
        tm_data (pd.DataFrame): DataFrame contenant les données Tm avec TIMESTAMP
        stm_data (pd.DataFrame): DataFrame contenant les données sTm avec TIMESTAMP
        n_processes (int, optional): Nombre de processus à utiliser. Si None, utilise get_optimal_process_count()
        
    Returns:
        pd.DataFrame: DataFrame avec les valeurs Tmi calculées
    """
    try:
        # Vérifications initiales
        if 'TIMESTAMP' not in tm_data.columns or 'TIMESTAMP' not in stm_data.columns:
            raise ValueError("La colonne TIMESTAMP est requise dans les données Tm et sTm")
        
        # Conversion des TIMESTAMP en datetime et tri
        tm_data_copy = tm_data.copy()
        stm_data_copy = stm_data.copy()
        tm_data_copy['TIMESTAMP'] = pd.to_datetime(tm_data_copy['TIMESTAMP'])
        stm_data_copy['TIMESTAMP'] = pd.to_datetime(stm_data_copy['TIMESTAMP'])
        tm_data_copy = tm_data_copy.sort_values('TIMESTAMP')
        stm_data_copy = stm_data_copy.sort_values('TIMESTAMP')
        
        # Identification des colonnes Tm
        tm_cols = [col for col in tm_data_copy.columns if col.startswith('Tm_')]
        if not tm_cols:
            raise ValueError("Aucune colonne Tm_ trouvée dans les données")
        
        # Déterminer le nombre optimal de processus
        if n_processes is None:
            n_processes = get_optimal_process_count(len(tm_data_copy))
        
        # Limiter le nombre de processus au nombre de colonnes
        n_processes = min(n_processes, len(tm_cols))
        
        if n_processes <= 1:
            # Fallback vers la version séquentielle
            return calculate_tmi(tm_data, stm_data)
        
        # Création du DataFrame résultat avec toutes les demi-heures
        start_date = tm_data_copy['TIMESTAMP'].min()
        end_date = tm_data_copy['TIMESTAMP'].max()
        all_timestamps = pd.date_range(start=start_date, end=end_date, freq='30min')
        
        # Diviser les colonnes Tm en chunks
        chunk_size = max(1, len(tm_cols) // n_processes)
        tm_chunks = [tm_cols[i:i + chunk_size] for i in range(0, len(tm_cols), chunk_size)]
        
        # Préparer les arguments pour chaque processus
        args_list = [(tm_data_copy, stm_data_copy, chunk, all_timestamps) for chunk in tm_chunks]
        
        # Traitement parallèle
        with Pool(processes=n_processes) as pool:
            chunk_results = pool.map(_calculate_tmi_chunk, args_list)
        
        # Créer le DataFrame résultat
        result = pd.DataFrame({'TIMESTAMP': all_timestamps})
        
        # Fusionner les résultats de tous les chunks
        for chunk_result in chunk_results:
            for tmi_col, timestamp_values in chunk_result.items():
                result[tmi_col] = None
                for timestamp, value in timestamp_values.items():
                    mask = result['TIMESTAMP'] == timestamp
                    result.loc[mask, tmi_col] = value
        
        # Sélection des colonnes pour le résultat final
        tmi_cols = [f'Tmi_{tm_col[3:]}' for tm_col in tm_cols]
        available_tmi_cols = [col for col in tmi_cols if col in result.columns]
        
        return result[['TIMESTAMP'] + available_tmi_cols]
        
    except Exception as e:
        warnings.warn(f"Erreur dans le calcul parallèle de Tmi: {str(e)}. Utilisation de la version séquentielle.")
        return calculate_tmi(tm_data, stm_data)

def _calculate_k_chunk(args):
    """
    Calcule k pour un sous-ensemble de paires de colonnes Tmi/T600.
    
    Args:
        args: tuple contenant (merged_data, suffix_chunk)
    
    Returns:
        dict: Résultats k pour les suffixes du chunk
    """
    merged_data, suffix_chunk = args
    
    # Résultats pour ce chunk
    chunk_results = {}
    
    # Calculer k = (Tmi - T600) / T600 pour chaque paire de colonnes correspondante
    for suffix in suffix_chunk:
        t600_col = f'T600_{suffix}'
        tmi_col = f'Tmi_{suffix}'
        k_col = f'k_{suffix}'
        
        if t600_col in merged_data.columns and tmi_col in merged_data.columns:
            # Convertir en numérique pour s'assurer que les valeurs sont traitées correctement
            t600_values = pd.to_numeric(merged_data[t600_col], errors='coerce')
            tmi_values = pd.to_numeric(merged_data[tmi_col], errors='coerce')
            
            # Gérer les divisions par zéro
            # Formule: K = (Tmi - T600) / T600
            k_values = (tmi_values - t600_values) / t600_values.replace(0, np.nan)
            
            chunk_results[k_col] = k_values
            chunk_results[t600_col] = t600_values
            chunk_results[tmi_col] = tmi_values
    
    return chunk_results

def calculate_k_parallel(tmi_data: pd.DataFrame, t600_data: pd.DataFrame, n_processes: int = None) -> pd.DataFrame:
    """
    Version parallèle de calculate_k qui distribue le calcul par paires de colonnes.
    
    Args:
        tmi_data (pd.DataFrame): DataFrame contenant les données Tmi avec TIMESTAMP
        t600_data (pd.DataFrame): DataFrame contenant les données T600 avec TIMESTAMP
        n_processes (int, optional): Nombre de processus à utiliser. Si None, utilise get_optimal_process_count()
        
    Returns:
        pd.DataFrame: DataFrame avec les valeurs k calculées
    """
    try:
        # Vérifications initiales
        if 'TIMESTAMP' not in tmi_data.columns or 'TIMESTAMP' not in t600_data.columns:
            raise ValueError("La colonne TIMESTAMP est requise dans les données Tmi et T600")
        
        # Conversion des TIMESTAMP en datetime et tri
        tmi_data_copy = tmi_data.copy()
        t600_data_copy = t600_data.copy()
        tmi_data_copy['TIMESTAMP'] = pd.to_datetime(tmi_data_copy['TIMESTAMP'])
        t600_data_copy['TIMESTAMP'] = pd.to_datetime(t600_data_copy['TIMESTAMP'])
        
        # Identifier les colonnes Tmi et T600
        tmi_cols = [col for col in tmi_data_copy.columns if col.startswith('Tmi_')]
        if not tmi_cols:
            raise ValueError("Aucune colonne Tmi_ trouvée dans les données")
        
        t600_cols = [col for col in t600_data_copy.columns if col.startswith('T600_')]
        if not t600_cols:
            raise ValueError("Aucune colonne T600_ trouvée dans les données")
        
        # Vérifier la correspondance des suffixes
        tmi_suffixes = [col[4:] for col in tmi_cols]
        t600_suffixes = [col[5:] for col in t600_cols]
        
        if not set(tmi_suffixes).issubset(set(t600_suffixes)):
            raise ValueError("Les suffixes des colonnes Tmi_ ne correspondent pas aux colonnes T600_")
        
        # Déterminer le nombre optimal de processus
        if n_processes is None:
            n_processes = get_optimal_process_count(len(tmi_data_copy))
        
        # Limiter le nombre de processus au nombre de suffixes
        n_processes = min(n_processes, len(tmi_suffixes))
        
        if n_processes <= 1:
            # Fallback vers la version séquentielle
            return calculate_k(tmi_data, t600_data)
        
        # Fusionner les deux DataFrames sur la colonne TIMESTAMP
        merged_data = pd.merge(t600_data_copy, tmi_data_copy, on='TIMESTAMP', how='inner')
        
        # Diviser les suffixes en chunks
        chunk_size = max(1, len(tmi_suffixes) // n_processes)
        suffix_chunks = [tmi_suffixes[i:i + chunk_size] for i in range(0, len(tmi_suffixes), chunk_size)]
        
        # Préparer les arguments pour chaque processus
        args_list = [(merged_data, chunk) for chunk in suffix_chunks]
        
        # Traitement parallèle
        with Pool(processes=n_processes) as pool:
            chunk_results = pool.map(_calculate_k_chunk, args_list)
        
        # Créer le DataFrame résultat
        k_result = pd.DataFrame()
        k_result['TIMESTAMP'] = merged_data['TIMESTAMP']
        
        # Fusionner les résultats de tous les chunks
        for chunk_result in chunk_results:
            for col_name, values in chunk_result.items():
                k_result[col_name] = values
        
        return k_result
        
    except Exception as e:
        warnings.warn(f"Erreur dans le calcul parallèle de k: {str(e)}. Utilisation de la version séquentielle.")
        return calculate_k(tmi_data, t600_data)

if __name__ == "__main__":
    test_calculate_tmi()
    print("\nTest avec données réelles:")
    test_calculate_tmi_real_data()
