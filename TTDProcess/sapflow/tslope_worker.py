"""
Worker thread pour le calcul du Tslope en arrière-plan
"""

import pandas as pd
from PyQt5.QtCore import QThread, pyqtSignal
from . import calculations


class TslopeCalculationWorker(QThread):
    """Worker thread pour calculer le Tslope en arrière-plan"""
    
    # Signaux pour communiquer avec l'interface principale
    calculation_completed = pyqtSignal(pd.DataFrame, str)  # Signal émis quand le calcul est terminé
    error_occurred = pyqtSignal(str)  # Signal émis en cas d'erreur
    progress_updated = pyqtSignal(str)  # Signal pour mettre à jour le statut
    progress_value = pyqtSignal(int)  # Signal pour mettre à jour la barre de progression
    
    def __init__(self, data, sf_cols, tc_cols, use_parallel, n_processes, calculation_mode):
        super().__init__()
        self.data = data
        self.sf_cols = sf_cols
        self.tc_cols = tc_cols
        self.use_parallel = use_parallel
        self.n_processes = n_processes
        self.calculation_mode = calculation_mode
        
    def run(self):
        """Exécute le calcul du Tslope dans le thread"""
        try:
            self.progress_updated.emit("Démarrage du calcul Tslope...")
            self.progress_value.emit(0)
            
            results_list = []
            messages = []
            
            # Calcul pour les capteurs SF s'ils existent
            if self.sf_cols:
                self.progress_updated.emit(f"Calcul Tslope pour {len(self.sf_cols)} colonnes SF_...")
                self.progress_value.emit(25)
                
                if self.use_parallel:
                    result_sf = calculations.calculate_tslope_parallel(self.data, n_processes=self.n_processes)
                    messages.append(f"Calcul {self.calculation_mode} du Tslope effectué pour {len(self.sf_cols)} colonnes SF_ ({self.n_processes} processus)")
                else:
                    result_sf = calculations.calculate_tslope(self.data)
                    messages.append(f"Calcul {self.calculation_mode} du Tslope effectué pour {len(self.sf_cols)} colonnes SF_")
                results_list.append(result_sf)
                self.progress_value.emit(50)
            
            # Calcul pour les capteurs TC s'ils existent
            if self.tc_cols:
                self.progress_updated.emit(f"Calcul Tslope pour {len(self.tc_cols)} colonnes TC_...")
                self.progress_value.emit(75)
                
                if self.use_parallel:
                    result_tc = calculations.calculate_tslope_tc_parallel(self.data, n_processes=self.n_processes)
                    messages.append(f"Calcul {self.calculation_mode} du Tslope effectué pour {len(self.tc_cols)} colonnes TC_ ({self.n_processes} processus)")
                else:
                    result_tc = calculations.calculate_tslope_tc(self.data)
                    messages.append(f"Calcul {self.calculation_mode} du Tslope effectué pour {len(self.tc_cols)} colonnes TC_")
                results_list.append(result_tc)
                self.progress_value.emit(90)
            
            # Fusionner les résultats
            if len(results_list) == 1:
                result = results_list[0]
            elif len(results_list) == 2:
                # Fusionner les résultats SF et TC sur la colonne TIMESTAMP
                result = pd.merge(results_list[0], results_list[1], on='TIMESTAMP', how='outer')
            else:
                # Ne devrait pas arriver, mais sécurité
                result = pd.DataFrame({'TIMESTAMP': self.data['TIMESTAMP']})
            
            # Créer le message de succès combiné
            message = "Calcul du Tslope terminé avec succès !\n" + "\n".join(messages)
            
            self.progress_updated.emit("Calcul terminé avec succès!")
            self.progress_value.emit(100)
            
            # Émettre le signal de completion
            self.calculation_completed.emit(result, message)
            
        except Exception as e:
            self.error_occurred.emit(f"Erreur lors du calcul du Tslope: {str(e)}")

