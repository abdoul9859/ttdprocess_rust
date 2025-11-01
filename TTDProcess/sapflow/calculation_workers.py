"""
Workers threads pour les calculs en arrière-plan (baseline, delta t, t600)
"""

import pandas as pd
from PyQt5.QtCore import QThread, pyqtSignal
from . import calculations
from . import t600


class BaselineCalculationWorker(QThread):
    """Worker thread pour calculer la Baseline en arrière-plan"""
    
    # Signaux pour communiquer avec l'interface principale
    calculation_completed = pyqtSignal(pd.DataFrame, str)  # Signal émis quand le calcul est terminé
    error_occurred = pyqtSignal(str)  # Signal émis en cas d'erreur
    progress_updated = pyqtSignal(str)  # Signal pour mettre à jour le statut
    progress_value = pyqtSignal(int)  # Signal pour mettre à jour la barre de progression
    
    def __init__(self, data, tslope_data, pattern, use_parallel, n_processes):
        super().__init__()
        self.data = data
        self.tslope_data = tslope_data
        self.pattern = pattern
        self.use_parallel = use_parallel
        self.n_processes = n_processes
        
    def run(self):
        """Exécute le calcul de la Baseline dans le thread"""
        try:
            self.progress_updated.emit("Démarrage du calcul Baseline...")
            self.progress_value.emit(0)
            
            # Calculer d'abord le Tslope si nécessaire
            if self.tslope_data is None:
                self.progress_updated.emit("Calcul du Tslope nécessaire...")
                self.progress_value.emit(25)
                self.tslope_data = calculations.calculate_tslope(self.data)
                self.progress_value.emit(50)
            
            # Calcul de la baseline
            self.progress_updated.emit("Calcul de la Baseline en cours...")
            self.progress_value.emit(75)
            
            if self.use_parallel:
                result = calculations.calculate_baseline_parallel(self.data, self.tslope_data, self.pattern, self.n_processes)
                message = f"Calcul parallèle de la Baseline effectué avec succès ({self.n_processes} processus)"
            else:
                result = calculations.calculate_baseline(self.data, self.tslope_data, self.pattern)
                message = "Calcul séquentiel de la Baseline effectué avec succès"
            
            self.progress_updated.emit("Calcul terminé avec succès!")
            self.progress_value.emit(100)
            
            # Émettre le signal de completion
            self.calculation_completed.emit(result, message)
            
        except Exception as e:
            self.error_occurred.emit(f"Erreur lors du calcul de la Baseline: {str(e)}")


class DeltaTCalculationWorker(QThread):
    """Worker thread pour calculer le Delta T en arrière-plan"""
    
    # Signaux pour communiquer avec l'interface principale
    calculation_completed = pyqtSignal(pd.DataFrame, str)  # Signal émis quand le calcul est terminé
    error_occurred = pyqtSignal(str)  # Signal émis en cas d'erreur
    progress_updated = pyqtSignal(str)  # Signal pour mettre à jour le statut
    progress_value = pyqtSignal(int)  # Signal pour mettre à jour la barre de progression
    
    def __init__(self, data, baseline_data, use_parallel, n_processes):
        super().__init__()
        self.data = data
        self.baseline_data = baseline_data
        self.use_parallel = use_parallel
        self.n_processes = n_processes
        
    def run(self):
        """Exécute le calcul du Delta T dans le thread"""
        try:
            self.progress_updated.emit("Démarrage du calcul Delta T...")
            self.progress_value.emit(0)
            
            # Calcul du Delta T
            self.progress_updated.emit("Calcul du Delta T en cours...")
            self.progress_value.emit(50)
            
            if self.use_parallel:
                result = calculations.calculate_delta_t_parallel(self.data, self.baseline_data, self.n_processes)
                message = f"Calcul parallèle du Delta T effectué avec succès ({self.n_processes} processus)"
            else:
                result = calculations.calculate_delta_t(self.data, self.baseline_data)
                message = "Calcul séquentiel du Delta T effectué avec succès"
            
            self.progress_updated.emit("Calcul terminé avec succès!")
            self.progress_value.emit(100)
            
            # Émettre le signal de completion
            self.calculation_completed.emit(result, message)
            
        except Exception as e:
            self.error_occurred.emit(f"Erreur lors du calcul du Delta T: {str(e)}")


class T600CalculationWorker(QThread):
    """Worker thread pour calculer T600 en arrière-plan"""
    
    # Signaux pour communiquer avec l'interface principale
    calculation_completed = pyqtSignal(pd.DataFrame, str)  # Signal émis quand le calcul est terminé
    error_occurred = pyqtSignal(str)  # Signal émis en cas d'erreur
    progress_updated = pyqtSignal(str)  # Signal pour mettre à jour le statut
    progress_value = pyqtSignal(int)  # Signal pour mettre à jour la barre de progression
    
    def __init__(self, delta_t_data):
        super().__init__()
        self.delta_t_data = delta_t_data
        
    def run(self):
        """Exécute le calcul de T600 dans le thread"""
        try:
            self.progress_updated.emit("Démarrage du calcul T600...")
            self.progress_value.emit(0)
            
            # Calcul de T600
            self.progress_updated.emit("Calcul de T600 en cours...")
            self.progress_value.emit(50)
            
            result = t600.create_t600_dataframe(self.delta_t_data)
            message = f"Calcul de T600 effectué avec succès ({len(result)} lignes)"
            
            self.progress_updated.emit("Calcul terminé avec succès!")
            self.progress_value.emit(100)
            
            # Émettre le signal de completion
            self.calculation_completed.emit(result, message)
            
        except Exception as e:
            self.error_occurred.emit(f"Erreur lors du calcul de T600: {str(e)}")


class FullCalculationWorker(QThread):
    """Worker thread pour calculer la chaîne complète Tslope -> Baseline -> Delta T -> T600 en arrière-plan"""
    
    # Signaux pour communiquer avec l'interface principale
    calculation_completed = pyqtSignal(dict, str)  # Signal émis quand le calcul est terminé
    error_occurred = pyqtSignal(str)  # Signal émis en cas d'erreur
    progress_updated = pyqtSignal(str)  # Signal pour mettre à jour le statut
    progress_value = pyqtSignal(int)  # Signal pour mettre à jour la barre de progression
    
    def __init__(self, data, pattern, use_parallel_tslope, n_processes_tslope, 
                 use_parallel_baseline, n_processes_baseline, use_parallel_delta, n_processes_delta):
        super().__init__()
        self.data = data
        self.pattern = pattern
        self.use_parallel_tslope = use_parallel_tslope
        self.n_processes_tslope = n_processes_tslope
        self.use_parallel_baseline = use_parallel_baseline
        self.n_processes_baseline = n_processes_baseline
        self.use_parallel_delta = use_parallel_delta
        self.n_processes_delta = n_processes_delta
        
    def run(self):
        """Exécute la chaîne complète de calculs dans le thread"""
        try:
            self.progress_updated.emit("Démarrage de la chaîne de calculs...")
            self.progress_value.emit(0)
            
            results = {}
            
            # Étape 1: Tslope
            self.progress_updated.emit("Calcul du Tslope...")
            self.progress_value.emit(10)
            
            if self.use_parallel_tslope:
                tslope_data = calculations.calculate_tslope_parallel(self.data, n_processes=self.n_processes_tslope)
            else:
                tslope_data = calculations.calculate_tslope(self.data)
            results['tslope'] = tslope_data
            self.progress_value.emit(30)
            
            # Étape 2: Baseline
            self.progress_updated.emit("Calcul de la Baseline...")
            self.progress_value.emit(40)
            
            if self.use_parallel_baseline:
                baseline_data = calculations.calculate_baseline_parallel(self.data, tslope_data, self.pattern, self.n_processes_baseline)
            else:
                baseline_data = calculations.calculate_baseline(self.data, tslope_data, self.pattern)
            results['baseline'] = baseline_data
            self.progress_value.emit(60)
            
            # Étape 3: Delta T
            self.progress_updated.emit("Calcul du Delta T...")
            self.progress_value.emit(70)
            
            if self.use_parallel_delta:
                delta_t_data = calculations.calculate_delta_t_parallel(self.data, baseline_data, self.n_processes_delta)
            else:
                delta_t_data = calculations.calculate_delta_t(self.data, baseline_data)
            results['delta_t'] = delta_t_data
            self.progress_value.emit(85)
            
            # Étape 4: T600
            self.progress_updated.emit("Calcul de T600...")
            self.progress_value.emit(90)
            
            t600_data = t600.create_t600_dataframe(delta_t_data)
            results['t600'] = t600_data
            self.progress_value.emit(100)
            
            self.progress_updated.emit("Tous les calculs terminés avec succès!")
            
            message = f"Chaîne complète de calculs terminée avec succès:\n- Tslope: {len(tslope_data)} lignes\n- Baseline: {len(baseline_data)} lignes\n- Delta T: {len(delta_t_data)} lignes\n- T600: {len(t600_data)} lignes"
            
            # Émettre le signal de completion
            self.calculation_completed.emit(results, message)
            
        except Exception as e:
            self.error_occurred.emit(f"Erreur lors de la chaîne de calculs: {str(e)}")

