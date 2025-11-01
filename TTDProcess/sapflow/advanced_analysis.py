"""
Module pour les analyses temporelles avancées du flux de sève
"""

import pandas as pd
import numpy as np
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Tuple
import calendar

def calculate_temporal_aggregation(data: pd.DataFrame, 
                                 columns: List[str],
                                 aggregation_type: str,
                                 start_date: datetime = None,
                                 end_date: datetime = None) -> pd.DataFrame:
    """
    Calcule les agrégations temporelles (moyennes/cumuls) pour les colonnes spécifiées.
    
    Args:
        data (pd.DataFrame): DataFrame avec colonne TIMESTAMP et colonnes de flux
        columns (List[str]): Liste des colonnes à analyser
        aggregation_type (str): Type d'agrégation ('monthly_mean', 'monthly_sum', etc.)
        start_date (datetime): Date de début (optionnel)
        end_date (datetime): Date de fin (optionnel)
        
    Returns:
        pd.DataFrame: DataFrame avec les résultats agrégés
    """
    if 'TIMESTAMP' not in data.columns:
        raise ValueError("La colonne TIMESTAMP est requise")
    
    # Copier et filtrer les données
    df = data.copy()
    df['TIMESTAMP'] = pd.to_datetime(df['TIMESTAMP'])
    
    # Filtrer par période si spécifié
    if start_date:
        df = df[df['TIMESTAMP'] >= start_date]
    if end_date:
        df = df[df['TIMESTAMP'] <= end_date]
    
    if df.empty:
        raise ValueError("Aucune donnée dans la période spécifiée")
    
    # Vérifier que les colonnes existent
    missing_cols = [col for col in columns if col not in df.columns]
    if missing_cols:
        raise ValueError(f"Colonnes manquantes: {missing_cols}")
    
    # Définir la fonction d'agrégation
    agg_func = 'mean' if ('mean' in aggregation_type.lower() or 'moyenne' in aggregation_type.lower()) else 'sum'
    
    # Définir la fréquence de regroupement
    if 'monthly' in aggregation_type.lower() or 'mensuel' in aggregation_type.lower():
        freq = 'M'
        df['Period'] = df['TIMESTAMP'].dt.to_period('M')
    elif 'seasonal' in aggregation_type.lower() or 'saisonnier' in aggregation_type.lower():
        freq = 'Q'
        df['Period'] = df['TIMESTAMP'].dt.to_period('Q')
    elif 'annual' in aggregation_type.lower() or 'annuel' in aggregation_type.lower():
        freq = 'Y'
        df['Period'] = df['TIMESTAMP'].dt.to_period('Y')
    elif 'weekly' in aggregation_type.lower() or 'hebdomadaire' in aggregation_type.lower():
        freq = 'W'
        df['Period'] = df['TIMESTAMP'].dt.to_period('W')
    else:
        raise ValueError(f"Type d'agrégation non supporté: {aggregation_type}")
    
    # Grouper et agréger
    grouped = df.groupby('Period')[columns]
    
    if agg_func == 'mean':
        result = grouped.mean()
    else:  # sum
        result = grouped.sum()
    
    # Convertir l'index Period en datetime
    result.index = result.index.to_timestamp()
    result = result.reset_index()
    result.rename(columns={'Period': 'TIMESTAMP'}, inplace=True)
    
    # Ajouter des colonnes descriptives
    result['Aggregation_Type'] = aggregation_type
    result['Period_Count'] = df.groupby('Period').size().values
    
    return result

def calculate_seasonal_statistics(data: pd.DataFrame, 
                                columns: List[str],
                                start_date: datetime = None,
                                end_date: datetime = None) -> Dict[str, pd.DataFrame]:
    """
    Calcule les statistiques saisonnières pour les colonnes spécifiées.
    
    Returns:
        Dict contenant les DataFrames pour chaque saison
    """
    if 'TIMESTAMP' not in data.columns:
        raise ValueError("La colonne TIMESTAMP est requise")
    
    df = data.copy()
    df['TIMESTAMP'] = pd.to_datetime(df['TIMESTAMP'])
    
    # Filtrer par période
    if start_date:
        df = df[df['TIMESTAMP'] >= start_date]
    if end_date:
        df = df[df['TIMESTAMP'] <= end_date]
    
    # Définir les saisons
    def get_season(month):
        if month in [12, 1, 2]:
            return 'Hiver'
        elif month in [3, 4, 5]:
            return 'Printemps'
        elif month in [6, 7, 8]:
            return 'Été'
        else:
            return 'Automne'
    
    df['Season'] = df['TIMESTAMP'].dt.month.apply(get_season)
    df['Year'] = df['TIMESTAMP'].dt.year
    
    # Calculer les statistiques par saison
    seasonal_stats = {}
    
    for season in ['Printemps', 'Été', 'Automne', 'Hiver']:
        season_data = df[df['Season'] == season]
        if not season_data.empty:
            # Grouper par année et calculer les moyennes/cumuls
            yearly_stats = season_data.groupby('Year')[columns].agg(['mean', 'sum', 'std', 'count'])
            seasonal_stats[season] = yearly_stats
    
    return seasonal_stats

def calculate_monthly_comparison(data: pd.DataFrame,
                               columns: List[str],
                               years: List[int] = None) -> pd.DataFrame:
    """
    Compare les valeurs mensuelles entre différentes années.
    """
    if 'TIMESTAMP' not in data.columns:
        raise ValueError("La colonne TIMESTAMP est requise")
    
    df = data.copy()
    df['TIMESTAMP'] = pd.to_datetime(df['TIMESTAMP'])
    df['Year'] = df['TIMESTAMP'].dt.year
    df['Month'] = df['TIMESTAMP'].dt.month
    
    # Filtrer par années si spécifié
    if years:
        df = df[df['Year'].isin(years)]
    
    # Calculer les moyennes mensuelles par année
    monthly_means = df.groupby(['Year', 'Month'])[columns].mean().reset_index()
    
    # Pivoter pour avoir les années en colonnes
    comparison_results = {}
    for col in columns:
        pivot_table = monthly_means.pivot(index='Month', columns='Year', values=col)
        comparison_results[col] = pivot_table
    
    return comparison_results

def group_sensors_by_prefix(data: pd.DataFrame, 
                          prefix: str,
                          aggregation: str = 'mean') -> pd.DataFrame:
    """
    Groupe les capteurs ayant le même préfixe et calcule leur moyenne ou somme.
    
    Args:
        data (pd.DataFrame): DataFrame avec les données
        prefix (str): Préfixe des colonnes à grouper (ex: 'SF_', 'Flux_')
        aggregation (str): 'mean' ou 'sum'
        
    Returns:
        pd.DataFrame: DataFrame avec les colonnes groupées
    """
    # Identifier les colonnes avec le préfixe
    sensor_cols = [col for col in data.columns if col.startswith(prefix)]
    
    if not sensor_cols:
        raise ValueError(f"Aucune colonne trouvée avec le préfixe '{prefix}'")
    
    result = data[['TIMESTAMP']].copy()
    
    if aggregation == 'mean':
        result[f'{prefix}moyenne'] = data[sensor_cols].mean(axis=1)
    elif aggregation == 'sum':
        result[f'{prefix}somme'] = data[sensor_cols].sum(axis=1)
    else:
        raise ValueError("L'agrégation doit être 'mean' ou 'sum'")
    
    # Ajouter les colonnes individuelles pour référence
    for col in sensor_cols:
        result[col] = data[col]
    
    return result

def calculate_cumulative_flow(data: pd.DataFrame,
                            columns: List[str],
                            time_unit: str = 'hour') -> pd.DataFrame:
    """
    Calcule le flux cumulé pour les colonnes spécifiées.
    
    Args:
        data (pd.DataFrame): DataFrame avec TIMESTAMP et colonnes de flux
        columns (List[str]): Colonnes de flux à cumuler
        time_unit (str): Unité de temps ('hour', 'day', 'month')
        
    Returns:
        pd.DataFrame: DataFrame avec les flux cumulés
    """
    if 'TIMESTAMP' not in data.columns:
        raise ValueError("La colonne TIMESTAMP est requise")
    
    df = data.copy()
    df['TIMESTAMP'] = pd.to_datetime(df['TIMESTAMP'])
    df = df.sort_values('TIMESTAMP')
    
    # Calculer l'intervalle de temps en heures
    time_diff = df['TIMESTAMP'].diff().dt.total_seconds() / 3600  # en heures
    
    result = df[['TIMESTAMP']].copy()
    
    for col in columns:
        if col not in df.columns:
            continue
            
        # Calculer le flux instantané * temps = volume
        volume_per_interval = df[col] * time_diff
        
        # Calculer le cumul
        if time_unit == 'hour':
            result[f'{col}_cumul_horaire'] = volume_per_interval.cumsum()
        elif time_unit == 'day':
            # Grouper par jour et cumuler
            df['Date'] = df['TIMESTAMP'].dt.date
            daily_volume = df.groupby('Date')[col].sum()
            daily_cumul = daily_volume.cumsum()
            # Mapper vers le DataFrame original
            result[f'{col}_cumul_journalier'] = df['Date'].map(daily_cumul)
        elif time_unit == 'month':
            # Grouper par mois et cumuler
            df['Month'] = df['TIMESTAMP'].dt.to_period('M')
            monthly_volume = df.groupby('Month')[col].sum()
            monthly_cumul = monthly_volume.cumsum()
            # Mapper vers le DataFrame original
            result[f'{col}_cumul_mensuel'] = df['Month'].map(monthly_cumul)
    
    return result

def generate_comparison_report(data_dict: Dict[str, pd.DataFrame],
                             columns: List[str],
                             comparison_type: str) -> str:
    """
    Génère un rapport de comparaison textuel entre différents jeux de données.
    
    Args:
        data_dict (Dict): Dictionnaire {nom_hypothèse: DataFrame}
        columns (List[str]): Colonnes à comparer
        comparison_type (str): Type de comparaison
        
    Returns:
        str: Rapport textuel
    """
    report = f"=== Rapport de comparaison - {comparison_type} ===\n\n"
    
    # Calculer les statistiques pour chaque hypothèse
    stats_summary = {}
    
    for hypothesis_name, df in data_dict.items():
        stats = {}
        for col in columns:
            if col in df.columns:
                stats[col] = {
                    'moyenne': df[col].mean(),
                    'médiane': df[col].median(),
                    'écart_type': df[col].std(),
                    'min': df[col].min(),
                    'max': df[col].max(),
                    'total': df[col].sum()
                }
        stats_summary[hypothesis_name] = stats
    
    # Générer le rapport
    for col in columns:
        report += f"\n--- Analyse pour {col} ---\n"
        
        for hypothesis_name, stats in stats_summary.items():
            if col in stats:
                col_stats = stats[col]
                report += f"\n{hypothesis_name}:\n"
                report += f"  Moyenne: {col_stats['moyenne']:.3f}\n"
                report += f"  Médiane: {col_stats['médiane']:.3f}\n"
                report += f"  Écart-type: {col_stats['écart_type']:.3f}\n"
                report += f"  Min: {col_stats['min']:.3f}\n"
                report += f"  Max: {col_stats['max']:.3f}\n"
                report += f"  Total: {col_stats['total']:.3f}\n"
        
        # Comparaisons entre hypothèses
        if len(stats_summary) > 1:
            report += f"\nComparaisons pour {col}:\n"
            hypotheses = list(stats_summary.keys())
            for i in range(len(hypotheses)):
                for j in range(i+1, len(hypotheses)):
                    hyp1, hyp2 = hypotheses[i], hypotheses[j]
                    if col in stats_summary[hyp1] and col in stats_summary[hyp2]:
                        mean1 = stats_summary[hyp1][col]['moyenne']
                        mean2 = stats_summary[hyp2][col]['moyenne']
                        diff_pct = ((mean2 - mean1) / mean1) * 100 if mean1 != 0 else 0
                        report += f"  {hyp2} vs {hyp1}: {diff_pct:+.1f}% de différence\n"
    
    return report

def convert_units(data: pd.DataFrame, 
                 columns: List[str],
                 from_unit: str,
                 to_unit: str) -> pd.DataFrame:
    """
    Convertit les unités des colonnes spécifiées.
    
    Args:
        data (pd.DataFrame): DataFrame avec les données
        columns (List[str]): Colonnes à convertir
        from_unit (str): Unité source
        to_unit (str): Unité cible
        
    Returns:
        pd.DataFrame: DataFrame avec les unités converties
    """
    # Facteurs de conversion (vers L/h comme unité de base)
    conversion_factors = {
        'L/h': 1.0,
        'L/jour': 1.0 / 24.0,
        'm³/h': 1000.0,
        'kg/h': 1.0,  # Approximation : 1 kg d'eau = 1 L
        'mL/h': 0.001,
        'mL/min': 0.001 * 60,
    }
    
    if from_unit not in conversion_factors:
        raise ValueError(f"Unité source non supportée: {from_unit}")
    if to_unit not in conversion_factors:
        raise ValueError(f"Unité cible non supportée: {to_unit}")
    
    # Calculer le facteur de conversion
    factor = conversion_factors[from_unit] / conversion_factors[to_unit]
    
    result = data.copy()
    for col in columns:
        if col in result.columns:
            result[col] = result[col] * factor
    
    return result 