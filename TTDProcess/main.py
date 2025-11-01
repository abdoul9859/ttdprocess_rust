import pandas as pd
import numpy as np
from datetime import datetime, timedelta
from pathlib import Path

# Paramètres pour le calcul du flux de sève
SAP_FLOW_CONSTANT = 12.95
DT_MAX_METHOD = "pd"  # Options: "default", "pd", "mw", "dr", "ed"
VPD_THRESHOLD = 0.1
SOLAR_THRESHOLD = 5
MAX_DAYS = 7
ZERO_START = 1 * 60  # 1h00 en minutes
ZERO_END = 8 * 60    # 8h00 en minutes

# Import des modules locaux
from sapflow.timestamp_utils import (
    check_timestamp_pattern,
    add_missing_dates_and_interpolate,
)
from sapflow.calculations import (
    calculate_tslope,
    calculate_baseline,
    calculate_delta_t,
    create_t30_dataframe,
    create_t600_dataframe,
    calculate_tslope_tc,
    calculate_baseline_tc,
    calculate_delta_t_tc,
    calculate_t600_flux,
    calculate_t0_flux,
    calculate_t600_minus_t0,
    is_t600_valid,
    calculate_do_sap_flow
)

def process_sapflow_data(excel_file_path: str):
    """
    Fonction principale pour traiter les données de flux de sève
    
    Args:
        excel_file_path (str): Chemin vers le fichier Excel contenant les données
    
    Returns:
        pd.DataFrame: DataFrame contenant les résultats du flux de sève
    """
    # Lecture du fichier Excel
    df = pd.read_excel(excel_file_path, sheet_name=1, header=0, skiprows=3)
    
    # Vérification du pattern des timestamps
    result = check_timestamp_pattern(excel_file_path)
    
    if result['is_valid']:
        print(result['message'])
        df_corr = df  # Pas de correction nécessaire
    else:
        if 'message' in result:
            print(result['message'])
        else:
            print("Le modèle de timestamps n'est pas correct. Anomalies détectées :")
            for error in result['errors']:
                print(error)
        
        # Corriger et interpoler les données selon le pattern 11‑pas
        pattern = [30, 30, 60, 180, 300, 30, 30, 60, 180, 300, 600]
        df_corr = add_missing_dates_and_interpolate(df, "TIMESTAMP", pattern)
        print("Les données (timestamps) ont été complétées selon le pattern et interpolées.")
    
    # Modèle des écarts de temps en secondes
    pattern = [30, 30, 60, 180, 300, 30, 30, 60, 180, 300, 600]
    
    # Calculs pour les données standard
    df_tslope = calculate_tslope(df_corr)
    df_baseline = calculate_baseline(df_corr, df_tslope, pattern)
    df_delta_t = calculate_delta_t(df_corr, df_baseline)
    df_t30 = create_t30_dataframe(df_delta_t)
    df_t600 = create_t600_dataframe(df_delta_t)
    
    # Calculs pour TC
    df_tslope_tc = calculate_tslope_tc(df_corr)
    df_baseline_tc = calculate_baseline_tc(df_corr, df_tslope_tc, pattern)
    df_delta_t_tc = calculate_delta_t_tc(df_corr, df_baseline_tc)
    df_t30_tc = create_t30_dataframe(df_delta_t_tc)
    df_t600_tc = create_t600_dataframe(df_delta_t_tc)
    
    # Calculs pour le flux
    df_t600_flux = calculate_t600_flux(df_corr)
    df_t0_flux = calculate_t0_flux(df_corr)
    df_t600_minus_t0 = calculate_t600_minus_t0(df_t600_flux, df_t0_flux)
    
    # Vérification de la validité du dataframe T600
    t600_validity = is_t600_valid(df_t600_flux)
    
    if t600_validity['valid']:
        print(f"Vérification du dataframe T600 réussie: {t600_validity['message']}")
    else:
        print(f"Erreur dans le dataframe T600: {t600_validity['message']}")
    
    # Calcul final du flux de sève
    df_sap_flow = calculate_do_sap_flow(
        df_t600,
        sap_flow_constant=SAP_FLOW_CONSTANT,
        dt_max_method=DT_MAX_METHOD,
        vpd_threshold=VPD_THRESHOLD,
        solar_threshold=SOLAR_THRESHOLD,
        max_days=MAX_DAYS,
        zero_start=ZERO_START,
        zero_end=ZERO_END
    )
    
    return df_sap_flow

if __name__ == "__main__":
    # Exemple d'utilisation
    excel_file = "path/to/your/excel/file.xlsx"
    results = process_sapflow_data(excel_file)
    print("Traitement terminé avec succès")
