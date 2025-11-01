"""
Module pour le chargement des données en arrière-plan
"""
import pandas as pd
import numpy as np
from PyQt5.QtCore import QThread, pyqtSignal
from datetime import datetime
import warnings
warnings.filterwarnings("ignore", category=FutureWarning)


class DataLoadWorker(QThread):
    """Worker thread pour charger les données en arrière-plan"""
    
    # Signaux pour communiquer avec l'interface principale
    data_loaded = pyqtSignal(dict)  # Signal émis quand les données sont chargées
    error_occurred = pyqtSignal(str)  # Signal émis en cas d'erreur
    progress_updated = pyqtSignal(str)  # Signal pour mettre à jour le statut
    
    def __init__(self, file_path, sheet_name, header_row, skip_before, skip_after, date_format, 
                 usecols_regex=None, usecols_enabled=False, pattern_check_enabled=True, 
                 auto_fix_enabled=True, pattern_text="30,30,60,180,300,30,30,60,180,300,600", 
                 drop_abnormal=False, half_hour_only=True):
        super().__init__()
        self.file_path = file_path
        self.sheet_name = sheet_name
        self.header_row = header_row
        self.skip_before = skip_before
        self.skip_after = skip_after
        self.date_format = date_format
        self.usecols_regex = usecols_regex
        self.usecols_enabled = usecols_enabled
        self.pattern_check_enabled = pattern_check_enabled
        self.auto_fix_enabled = auto_fix_enabled
        self.pattern_text = pattern_text
        self.drop_abnormal = drop_abnormal
        self.half_hour_only = half_hour_only
    
    def run(self):
        """Méthode principale du thread - charge les données"""
        try:
            self.progress_updated.emit("Chargement du fichier...")
            
            # Charger le fichier Excel
            df = pd.read_excel(
                self.file_path,
                sheet_name=self.sheet_name,
                header=self.header_row,
                skiprows=self.skip_before,
                skipfooter=self.skip_after
            )
            
            self.progress_updated.emit("Traitement des données...")
            
            # Traitement des colonnes si regex activé
            if self.usecols_enabled and self.usecols_regex:
                import re
                pattern = re.compile(self.usecols_regex)
                matching_cols = [col for col in df.columns if pattern.match(str(col))]
                if matching_cols:
                    df = df[matching_cols]
            
            # Vérification et correction du pattern de timestamps
            if self.pattern_check_enabled and 'TIMESTAMP' in df.columns:
                from .timestamp_utils import check_timestamp_pattern, add_missing_dates_and_interpolate
                
                self.progress_updated.emit("Vérification du pattern de timestamps...")
                
                # Vérifier le pattern
                pattern_ok, expected_intervals = check_timestamp_pattern(df['TIMESTAMP'])
                
                if not pattern_ok and self.auto_fix_enabled:
                    self.progress_updated.emit("Correction automatique du pattern...")
                    df = add_missing_dates_and_interpolate(df, expected_intervals)
            
            # Conversion des timestamps
            self.progress_updated.emit("Conversion des timestamps...")
            if 'TIMESTAMP' in df.columns:
                df['TIMESTAMP'] = pd.to_datetime(df['TIMESTAMP'], format=self.date_format, errors='coerce')
            
            # Nettoyage des données
            self.progress_updated.emit("Nettoyage des données...")
            
            # Supprimer les lignes avec timestamp invalide
            df = df.dropna(subset=['TIMESTAMP'])
            
            # Supprimer les colonnes entièrement vides
            df = df.dropna(axis=1, how='all')
            
            # Conversion des colonnes numériques
            for col in df.columns:
                if col != 'TIMESTAMP':
                    df[col] = pd.to_numeric(df[col], errors='coerce')
            
            # Filtrage par demi-heure si activé
            if self.half_hour_only and 'TIMESTAMP' in df.columns:
                df = df[df['TIMESTAMP'].dt.minute.isin([0, 30])]
            
            # Suppression des valeurs aberrantes si activé
            if self.drop_abnormal:
                self.progress_updated.emit("Suppression des valeurs aberrantes...")
                numeric_cols = df.select_dtypes(include=[np.number]).columns
                for col in numeric_cols:
                    if col != 'TIMESTAMP':
                        Q1 = df[col].quantile(0.25)
                        Q3 = df[col].quantile(0.75)
                        IQR = Q3 - Q1
                        lower_bound = Q1 - 1.5 * IQR
                        upper_bound = Q3 + 1.5 * IQR
                        df = df[(df[col] >= lower_bound) & (df[col] <= upper_bound)]
            
            self.progress_updated.emit("Finalisation...")
            
            # Émettre le signal de succès
            self.data_loaded.emit({
                'dataframe': df,
                'file_path': self.file_path,
                'sheet_name': self.sheet_name,
                'timestamp_col_renamed': False,
                'timestamp_conversion_error': False,
                'pattern_summary': None
            })
            
        except Exception as e:
            self.error_occurred.emit(f"Erreur lors du chargement des données: {str(e)}")
