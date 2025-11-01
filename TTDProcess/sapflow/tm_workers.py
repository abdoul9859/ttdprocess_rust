import pandas as pd
from PyQt5.QtCore import QThread, pyqtSignal
from . import calculations
from . import tm_methods

class TmCalculationWorker(QThread):
    """Worker thread pour calculer Tm en arrière-plan"""
    
    # Signaux pour communiquer avec l'interface principale
    calculation_completed = pyqtSignal(pd.DataFrame, str)
    error_occurred = pyqtSignal(str)
    progress_updated = pyqtSignal(str)
    progress_value = pyqtSignal(int)
    
    def __init__(self, t600_data, method, params, use_parallel, n_processes):
        super().__init__()
        self.t600_data = t600_data
        self.method = method
        self.params = params
        self.use_parallel = use_parallel
        self.n_processes = n_processes
    
    def run(self):
        """Exécute le calcul de Tm dans le thread"""
        try:
            self.progress_updated.emit("Démarrage du calcul Tm...")
            self.progress_value.emit(0)
            
            # Sélection de la méthode de calcul
            if self.method == "Par défaut (20h-8h)":
                nb_max_points = self.params.get('nb_max_points', 1)
                if self.use_parallel:
                    result = calculations.calculate_tm_parallel(self.t600_data, self.n_processes)
                    message = f"Calcul parallèle de Tm terminé avec {self.n_processes} processus"
                else:
                    result = tm_methods.calculate_tm_default(self.t600_data, nb_max_points)
                    message = "Calcul séquentiel de Tm terminé"
                    
            elif self.method == "Fenêtre glissante":
                window_size = self.params.get('window_size', 3)
                if self.use_parallel:
                    result = calculations.calculate_tm_parallel(self.t600_data, self.n_processes)
                    message = f"Calcul parallèle de Tm (fenêtre glissante) terminé avec {self.n_processes} processus"
                else:
                    result = tm_methods.calculate_tm_default(self.t600_data, window_size)
                    message = "Calcul séquentiel de Tm (fenêtre glissante) terminé"
                    
            elif self.method == "Pré-aube":
                start_hour = self.params.get('start_hour', 3)
                end_hour = self.params.get('end_hour', 5)
                if self.use_parallel:
                    result = calculations.calculate_tm_parallel(self.t600_data, self.n_processes)
                    message = f"Calcul parallèle de Tm (pré-aube) terminé avec {self.n_processes} processus"
                else:
                    result = tm_methods.calculate_tm_predawn(self.t600_data, start_hour, end_hour)
                    message = "Calcul séquentiel de Tm (pré-aube) terminé"
                    
            elif self.method == "Double régression":
                vpd_threshold = self.params.get('vpd_threshold', 0.0)
                min_points = self.params.get('min_points', 7)
                smooth = self.params.get('smooth', 'mean')
                if self.use_parallel:
                    result = calculations.calculate_tm_parallel(self.t600_data, self.n_processes)
                    message = f"Calcul parallèle de Tm (double régression) terminé avec {self.n_processes} processus"
                else:
                    result = tm_methods.calculate_tm_double_regression(
                        self.t600_data, vpd_threshold, min_points, smooth)
                    message = "Calcul séquentiel de Tm (double régression) terminé"
            else:
                raise ValueError(f"Méthode de calcul inconnue: {self.method}")
            
            self.progress_value.emit(100)
            self.progress_updated.emit("Calcul Tm terminé avec succès!")
            
            # Émettre le signal de completion
            self.calculation_completed.emit(result, message)
            
        except Exception as e:
            self.error_occurred.emit(f"Erreur lors du calcul de Tm: {str(e)}")

class StmCalculationWorker(QThread):
    """Worker thread pour calculer sTm en arrière-plan"""
    
    calculation_completed = pyqtSignal(pd.DataFrame, str)
    error_occurred = pyqtSignal(str)
    progress_updated = pyqtSignal(str)
    progress_value = pyqtSignal(int)
    
    def __init__(self, tm_data, use_parallel, n_processes):
        super().__init__()
        self.tm_data = tm_data
        self.use_parallel = use_parallel
        self.n_processes = n_processes
    
    def run(self):
        """Exécute le calcul de sTm dans le thread"""
        try:
            self.progress_updated.emit("Démarrage du calcul sTm...")
            self.progress_value.emit(0)
            
            if self.use_parallel:
                result = calculations.calculate_stm_parallel(self.tm_data, self.n_processes)
                message = f"Calcul parallèle de sTm terminé avec {self.n_processes} processus"
            else:
                result = calculations.calculate_stm(self.tm_data)
                message = "Calcul séquentiel de sTm terminé"
            
            self.progress_value.emit(100)
            self.progress_updated.emit("Calcul sTm terminé avec succès!")
            
            self.calculation_completed.emit(result, message)
            
        except Exception as e:
            self.error_occurred.emit(f"Erreur lors du calcul de sTm: {str(e)}")

class TmiCalculationWorker(QThread):
    """Worker thread pour calculer Tmi en arrière-plan"""
    
    calculation_completed = pyqtSignal(pd.DataFrame, str)
    error_occurred = pyqtSignal(str)
    progress_updated = pyqtSignal(str)
    progress_value = pyqtSignal(int)
    
    def __init__(self, tm_data, stm_data, use_parallel, n_processes):
        super().__init__()
        self.tm_data = tm_data
        self.stm_data = stm_data
        self.use_parallel = use_parallel
        self.n_processes = n_processes
    
    def run(self):
        """Exécute le calcul de Tmi dans le thread"""
        try:
            self.progress_updated.emit("Démarrage du calcul Tmi...")
            self.progress_value.emit(0)
            
            if self.use_parallel:
                result = calculations.calculate_tmi_parallel(self.tm_data, self.stm_data, self.n_processes)
                message = f"Calcul parallèle de Tmi terminé avec {self.n_processes} processus"
            else:
                result = calculations.calculate_tmi(self.tm_data, self.stm_data)
                message = "Calcul séquentiel de Tmi terminé"
            
            self.progress_value.emit(100)
            self.progress_updated.emit("Calcul Tmi terminé avec succès!")
            
            self.calculation_completed.emit(result, message)
            
        except Exception as e:
            self.error_occurred.emit(f"Erreur lors du calcul de Tmi: {str(e)}")

class KCalculationWorker(QThread):
    """Worker thread pour calculer k en arrière-plan"""
    
    calculation_completed = pyqtSignal(pd.DataFrame, str)
    error_occurred = pyqtSignal(str)
    progress_updated = pyqtSignal(str)
    progress_value = pyqtSignal(int)
    
    def __init__(self, tmi_data, t600_data, use_parallel, n_processes):
        super().__init__()
        self.tmi_data = tmi_data
        self.t600_data = t600_data
        self.use_parallel = use_parallel
        self.n_processes = n_processes
    
    def run(self):
        """Exécute le calcul de k dans le thread"""
        try:
            self.progress_updated.emit("Démarrage du calcul k...")
            self.progress_value.emit(0)
            
            if self.use_parallel:
                result = calculations.calculate_k_parallel(self.tmi_data, self.t600_data, self.n_processes)
                message = f"Calcul parallèle de k terminé avec {self.n_processes} processus"
            else:
                result = calculations.calculate_k(self.tmi_data, self.t600_data)
                message = "Calcul séquentiel de k terminé"
            
            self.progress_value.emit(100)
            self.progress_updated.emit("Calcul k terminé avec succès!")
            
            self.calculation_completed.emit(result, message)
            
        except Exception as e:
            self.error_occurred.emit(f"Erreur lors du calcul de k: {str(e)}")

class FullTmCalculationWorker(QThread):
    """Worker thread pour calculer toute la chaîne Tm -> sTm -> Tmi -> k"""
    
    calculation_completed = pyqtSignal(dict, str)  # Dict avec tous les résultats
    error_occurred = pyqtSignal(str)
    progress_updated = pyqtSignal(str)
    progress_value = pyqtSignal(int)
    
    def __init__(self, t600_data, tm_method, tm_params, use_parallel_tm, n_processes_tm,
                 use_parallel_stm, n_processes_stm, use_parallel_tmi, n_processes_tmi,
                 use_parallel_k, n_processes_k):
        super().__init__()
        self.t600_data = t600_data
        self.tm_method = tm_method
        self.tm_params = tm_params
        self.use_parallel_tm = use_parallel_tm
        self.n_processes_tm = n_processes_tm
        self.use_parallel_stm = use_parallel_stm
        self.n_processes_stm = n_processes_stm
        self.use_parallel_tmi = use_parallel_tmi
        self.n_processes_tmi = n_processes_tmi
        self.use_parallel_k = use_parallel_k
        self.n_processes_k = n_processes_k
    
    def run(self):
        """Exécute toute la chaîne de calculs dans le thread"""
        try:
            results = {}
            
            # Étape 1: Calcul Tm
            self.progress_updated.emit("Calcul de Tm...")
            self.progress_value.emit(10)
            
            if self.tm_method == "Par défaut (20h-8h)":
                nb_max_points = self.tm_params.get('nb_max_points', 1)
                if self.use_parallel_tm:
                    tm_result = calculations.calculate_tm_parallel(self.t600_data, self.n_processes_tm)
                else:
                    tm_result = tm_methods.calculate_tm_default(self.t600_data, nb_max_points)
            else:
                # Pour les autres méthodes, utiliser la version parallèle
                if self.use_parallel_tm:
                    tm_result = calculations.calculate_tm_parallel(self.t600_data, self.n_processes_tm)
                else:
                    tm_result = tm_methods.calculate_tm_default(self.t600_data, 1)
            
            results['tm'] = tm_result
            
            # Étape 2: Calcul sTm
            self.progress_updated.emit("Calcul de sTm...")
            self.progress_value.emit(30)
            
            if self.use_parallel_stm:
                stm_result = calculations.calculate_stm_parallel(tm_result, self.n_processes_stm)
            else:
                stm_result = calculations.calculate_stm(tm_result)
            
            results['stm'] = stm_result
            
            # Étape 3: Calcul Tmi
            self.progress_updated.emit("Calcul de Tmi...")
            self.progress_value.emit(60)
            
            if self.use_parallel_tmi:
                tmi_result = calculations.calculate_tmi_parallel(tm_result, stm_result, self.n_processes_tmi)
            else:
                tmi_result = calculations.calculate_tmi(tm_result, stm_result)
            
            results['tmi'] = tmi_result
            
            # Étape 4: Calcul k
            self.progress_updated.emit("Calcul de k...")
            self.progress_value.emit(90)
            
            if self.use_parallel_k:
                k_result = calculations.calculate_k_parallel(tmi_result, self.t600_data, self.n_processes_k)
            else:
                k_result = calculations.calculate_k(tmi_result, self.t600_data)
            
            results['k'] = k_result
            
            self.progress_value.emit(100)
            self.progress_updated.emit("Chaîne complète de calculs terminée!")
            
            message = "Calcul complet de la chaîne Tm -> sTm -> Tmi -> k terminé avec succès"
            self.calculation_completed.emit(results, message)
            
        except Exception as e:
            self.error_occurred.emit(f"Erreur lors du calcul de la chaîne: {str(e)}")

