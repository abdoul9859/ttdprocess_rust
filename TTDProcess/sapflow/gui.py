import sys
import os
import json # Ajout de l'import json
from PyQt5.QtWidgets import (QApplication, QMainWindow, QWidget, QVBoxLayout, 
                           QHBoxLayout, QPushButton, QLabel, QFileDialog, QMessageBox, 
                           QTableWidget, QTableWidgetItem, QComboBox, QTabWidget,
                           QLineEdit, QSpinBox, QDoubleSpinBox, QHeaderView, 
                           QGroupBox, QListWidget, QListWidgetItem, QAbstractItemView, QScrollArea,
                           QDateTimeEdit, QGridLayout, QColorDialog, QDialog, QDialogButtonBox,
                           QCheckBox, QPlainTextEdit, QProgressBar)
from PyQt5.QtCore import Qt, QStandardPaths, QThread, pyqtSignal
from PyQt5.QtGui import QColor, QPalette # Added QColor, QPalette
import pyqtgraph as pg
import pandas as pd
import numpy as np
from datetime import datetime, timedelta
from typing import List, Dict, Optional, Tuple, Union, Any
from . import calculations
from . import t600
from . import tm_methods
from . import tslope_worker
from . import calculation_workers
from . import tm_workers
from sklearn.ensemble import RandomForestRegressor
from sklearn.preprocessing import StandardScaler  # Ajout de l'import pour la normalisation
from sklearn.model_selection import cross_val_score  # Ajout de l'import pour la validation croisée
from sklearn.feature_selection import SelectFromModel  # Ajout de l'import pour la sélection de features
from sklearn.model_selection import GridSearchCV  # Ajout de l'import pour l'optimisation des hyperparamètres
import scipy.signal as signal  # Pour l'analyse de signal et détection de tendance
from scipy import stats
import statsmodels.api as sm
from statsmodels.tsa.arima.model import ARIMA  # Pour modèle ARIMA de détection d'anomalies
from statsmodels.tsa.stattools import adfuller  # Pour tester la stationnarité
import warnings
warnings.filterwarnings("ignore", category=FutureWarning)  # Ignorer les avertissements de future suppression

# Limite d'affichage pour l'aperçu des tableaux (évite de charger des milliers de colonnes dans l'UI)
MAX_PREVIEW_COLS = 200

class DataLoadWorker(QThread):
    """Worker thread pour charger les données en arrière-plan"""
    
    # Signaux pour communiquer avec l'interface principale
    data_loaded = pyqtSignal(dict)  # Signal émis quand les données sont chargées
    error_occurred = pyqtSignal(str)  # Signal émis en cas d'erreur
    progress_updated = pyqtSignal(str)  # Signal pour mettre à jour le statut
    
    def __init__(self, file_path, sheet_name, header_row, skip_before, skip_after, date_format):
        super().__init__()
        self.file_path = file_path
        self.sheet_name = sheet_name
        self.header_row = header_row
        self.skip_before = skip_before
        self.skip_after = skip_after
        self.date_format = date_format
        
    def run(self):
        """Exécute le chargement des données dans le thread"""
        try:
            self.progress_updated.emit("Lecture du fichier Excel...")
            
            # Lecture du fichier Excel avec les options d'importation
            if self.sheet_name:
                df = pd.read_excel(
                    self.file_path,
                    sheet_name=self.sheet_name,
                    header=self.header_row,
                    skiprows=self.skip_before,
                    skipfooter=self.skip_after
                )
            else:
                df = pd.read_excel(
                    self.file_path,
                    header=self.header_row,
                    skiprows=self.skip_before,
                    skipfooter=self.skip_after
                )
            
            # Vérifier qu'il y a des données
            if df.empty:
                self.error_occurred.emit("Le fichier ne contient pas de données.")
                return
                
            self.progress_updated.emit("Traitement des colonnes de timestamp...")
            
            # Vérifier la présence d'une colonne timestamp
            timestamp_col_renamed = None
            if 'TIMESTAMP' not in df.columns:
                # Essayer de détecter une colonne de date/heure
                date_cols = [col for col in df.columns if df[col].dtype == 'datetime64[ns]' 
                           or (isinstance(df[col].iloc[0], str) and '-' in df[col].iloc[0] and ':' in df[col].iloc[0])]
                
                if date_cols:
                    # Prendre la première colonne de date détectée
                    timestamp_col_renamed = date_cols[0]
                    df.rename(columns={timestamp_col_renamed: 'TIMESTAMP'}, inplace=True)
            
            # Convertir la colonne TIMESTAMP si elle existe mais n'est pas au bon format
            timestamp_conversion_error = None
            if 'TIMESTAMP' in df.columns and df['TIMESTAMP'].dtype != 'datetime64[ns]':
                try:
                    df['TIMESTAMP'] = pd.to_datetime(df['TIMESTAMP'], format=self.date_format)
                except Exception as e:
                    timestamp_conversion_error = str(e)
            
            self.progress_updated.emit("Finalisation du chargement...")
            
            # Émettre le signal de succès avec les données et les informations supplémentaires
            result_data = {
                'dataframe': df,
                'timestamp_col_renamed': timestamp_col_renamed,
                'timestamp_conversion_error': timestamp_conversion_error
            }
            
            self.data_loaded.emit(result_data)
            
        except Exception as e:
            self.error_occurred.emit(f"Erreur lors du chargement des données: {str(e)}")

class SapFlowApp(QMainWindow):
    def _filter_columns(self, prefix):
        """Filtre les colonnes selon le préfixe spécifié"""
        if self.data is None:
            QMessageBox.warning(self, "Attention", "Veuillez d'abord charger des données.")
            return
            
        # Sélectionner uniquement parmi les colonnes numériques (sauf TIMESTAMP)
        numeric_cols = self.data.select_dtypes(include=[np.number]).columns
        matching_cols = [col for col in numeric_cols if col.startswith(prefix) and col != 'TIMESTAMP']
        
        # Sélectionner/désélectionner les colonnes
        for i in range(self.temp_cols_list.count()):
            item = self.temp_cols_list.item(i)
            if item.text() in matching_cols:
                item.setSelected(True)
            else:
                item.setSelected(False)

    def __init__(self):
        super().__init__()
        self.setWindowTitle("Python SapFlow")
        self.setGeometry(100, 100, 1400, 1000)  # Fenêtre plus large et plus haute par défaut
        
        # Variables d'état
        self.data: Optional[pd.DataFrame] = None
        self.project_config: Dict[str, Any] = {
            'min_temp': -10,
            'max_temp': 60,
            'temp_columns': []
        }
        self.last_import_path = "" # Store the last import path
        self.config_file_path = "sapflow_config.json" # Chemin du fichier de configuration
        self.column_colors: Dict[str, QColor] = {} # Store custom column colors for visualization
        self._load_settings() # Charger les paramètres au démarrage
        self.models: Dict[str, RandomForestRegressor] = {} # Changed from self.model = None
        # État pour l'aperçu des 5 premières lignes (sélection d'en-tête / première ligne de données)
        self.preview_df_head: Optional[pd.DataFrame] = None
        self.preview_header_row_index: Optional[int] = None
        self.preview_first_data_row_index: Optional[int] = None
        
        # Stockage des résultats de calculs
        self.results = {
            'tslope': None,
            'baseline': None,
            'delta_t': None,
            't600': None,
            'tm': None,
            'stm': None,
            'tmi': None,
            'k': None,
            'sap_flow_1': None,  # Stockage pour le flux de sève panel 1
            'sap_flow_2': None   # Stockage pour le flux de sève panel 2
        }
        
        # Variables pour le chargement en arrière-plan
        self.data_load_worker = None
        
        # Création de l'interface
        self._create_main_widget()
        self._create_project_tab()
        self._create_preprocessing_tab()
        self._create_model_tab()
        self._create_calculations_tab()  # Contient Tslope, Baseline, Delta-T, T600
        self._create_k_tab()  # Contient Tm, sTm, Tmi, k
        self._create_sap_flow_tab()
        self._create_results_viz_tab()
        self._create_stats_tab()
        self._create_advanced_outputs_tab()
        
        # Style global
        self.setStyleSheet("""
            QMainWindow {
                background-color: #f0f0f0;
            }
            QGroupBox {
                margin-top: 5px;
                padding-top: 10px;
            }
            QTableWidget {
                gridline-color: #d0d0d0;
            }
            QHeaderView::section {
                background-color: #e0e0e0;
                padding: 4px;
                border: 1px solid #d0d0d0;
            }
        """)
        
    def _create_main_widget(self):
        """Crée le widget principal avec les onglets"""
        main_widget = QWidget()
        self.setCentralWidget(main_widget)
        
        layout = QVBoxLayout()
        
        # Création des onglets
        self.tabs = QTabWidget()
        self.project_tab = QWidget()
        self.preprocessing_tab = QWidget()
        self.model_tab = QWidget()
        self.calculations_tab = QWidget()
        self.k_tab = QWidget()
        self.sap_flow_tab = QWidget()
        self.results_viz_tab = QWidget()  # Nouvel onglet de visualisation des résultats
        self.stats_tab = QWidget()  # Nouvel onglet statistique
        self.advanced_outputs_tab = QWidget()  # Onglet sorties avancées
        
        self.tabs.addTab(self.project_tab, "Importation")
        self.tabs.addTab(self.preprocessing_tab, "Visualisation")
        self.tabs.addTab(self.model_tab, "Nettoyage et Gapfilling")
        self.tabs.addTab(self.calculations_tab, "T600")
        self.tabs.addTab(self.k_tab, "Tm&K")
        self.tabs.addTab(self.sap_flow_tab, "Densité de flux")
        self.tabs.addTab(self.results_viz_tab, "Visualisation des résultats")
        self.tabs.addTab(self.advanced_outputs_tab, "Sorties avancées")
        
        # Onglet Agrégations (chargement paresseux de la classe pour éviter les imports globaux multiples)
        from .aggregations_tab import AggregationsTab
        self.aggregations_tab = AggregationsTab(self)
        self.tabs.addTab(self.aggregations_tab, "Agrégations")
        
        layout.addWidget(self.tabs)
        main_widget.setLayout(layout)
        
    def _create_project_tab(self):
        """Crée l'onglet de configuration du projet"""
        layout = QVBoxLayout()
        layout.setSpacing(10)  # Espacement entre les widgets
        
        # Création d'un widget de défilement
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll_widget = QWidget()
        scroll_layout = QVBoxLayout()
        scroll_layout.setSpacing(10)  # Espacement entre les groupes
        
        # Groupe pour l'importation des données
        import_group = QGroupBox("Importation des données")
        import_layout = QVBoxLayout()
        import_layout.setSpacing(5)  # Espacement entre les éléments
        
        # Chemin des données
        data_layout = QHBoxLayout()
        self.data_path = QLineEdit()
        browse_data = QPushButton("Parcourir")
        browse_data.setFixedWidth(80)  # Largeur fixe pour le bouton
        browse_data.clicked.connect(self._browse_data_file)
        data_layout.addWidget(QLabel("Fichier Excel:"))
        data_layout.addWidget(self.data_path)
        data_layout.addWidget(browse_data)
        import_layout.addLayout(data_layout)
        
        # Sélection de la feuille Excel
        sheet_layout = QHBoxLayout()
        self.sheet_combo = QComboBox()
        self.sheet_combo.currentIndexChanged.connect(self._sheet_changed)  # Reconnexion du signal
        refresh_sheets = QPushButton("Actualiser")
        refresh_sheets.setFixedWidth(80)
        refresh_sheets.clicked.connect(self._refresh_sheets)
        preview_import_btn = QPushButton("Aperçu du fichier importé")
        preview_import_btn.setFixedWidth(180)
        preview_import_btn.clicked.connect(self._preview_import_file)
        load_data_btn = QPushButton("Charger les données")
        load_data_btn.setFixedWidth(150)  # Augmentation de la largeur
        load_data_btn.setStyleSheet("""
            QPushButton {
                padding: 8px 16px;
                font-size: 12px;
            }
        """)
        load_data_btn.clicked.connect(self._load_data)
        sheet_layout.addWidget(QLabel("Feuille:"))
        sheet_layout.addWidget(self.sheet_combo)
        sheet_layout.addWidget(refresh_sheets)
        sheet_layout.addWidget(preview_import_btn)
        sheet_layout.addWidget(load_data_btn)
        import_layout.addLayout(sheet_layout)
        
        # Barre de progression pour le chargement des données
        self.loading_progress = QProgressBar()
        self.loading_progress.setVisible(False)  # Cachée par défaut
        self.loading_progress.setStyleSheet("""
            QProgressBar {
                border: 1px solid #ccc;
                border-radius: 3px;
                text-align: center;
                background-color: #f8f8f8;
                height: 20px;
            }
            QProgressBar::chunk {
                background-color: #4CAF50;
                border-radius: 2px;
            }
        """)
        import_layout.addWidget(self.loading_progress)
        
        # Options d'importation des en-têtes
        header_group = QGroupBox("Options d'importation")
        header_layout = QVBoxLayout()

        # Bouton de prévisualisation placé près des options d'importation
        header_controls_layout = QHBoxLayout()
        self.preview_button_top = QPushButton("Prévisualiser 15 lignes")
        self.preview_button_top.setFixedWidth(160)
        self.preview_button_top.clicked.connect(self._preview_first_rows)
        header_controls_layout.addWidget(self.preview_button_top)
        reset_btn_top = QPushButton("Réinitialiser la sélection")
        reset_btn_top.setFixedWidth(180)
        reset_btn_top.clicked.connect(self._reset_preview_selection)
        header_controls_layout.addWidget(reset_btn_top)
        header_controls_layout.addStretch()
        header_layout.addLayout(header_controls_layout)

        # Widgets internes (non visibles) pour piloter l'import, remplis par la sélection
        self.skip_before = QSpinBox()
        self.header_row = QSpinBox()
        self.skip_after = QSpinBox()
        self.header_row.setValue(0)

        # Prévisualisation intégrée en haut
        legend_top = QLabel("1) Cliquez la ligne d'en-tête (vert), 2) puis la première ligne de données.\nRouge = lignes avant l'en-tête ignorées, Jaune = lignes entre en-tête et première ligne ignorées.")
        legend_top.setStyleSheet("color: #555;")
        header_layout.addWidget(legend_top)

        if not hasattr(self, 'data_preview'):
            self.data_preview = QTableWidget()
            self.data_preview.setSelectionBehavior(QAbstractItemView.SelectRows)
            self.data_preview.setSelectionMode(QAbstractItemView.SingleSelection)
            self.data_preview.itemSelectionChanged.connect(self._on_preview_row_selected)
            self.data_preview.setMinimumHeight(600)
        header_layout.addWidget(self.data_preview)

        if not hasattr(self, 'data_info'):
            self.data_info = QLabel()
            self.data_info.setWordWrap(True)
        header_layout.addWidget(self.data_info)
        
        # Option: correction automatique du pattern de timestamps
        self.auto_fix_timestamps_checkbox = QCheckBox("Corriger automatiquement les timestamps selon le pattern")
        self.auto_fix_timestamps_checkbox.setChecked(True)
        header_layout.addWidget(self.auto_fix_timestamps_checkbox)
        
        # Champ pattern des timestamps
        pattern_layout = QHBoxLayout()
        pattern_layout.addWidget(QLabel("Pattern (s):"))
        self.pattern_input = QLineEdit("30,30,60,180,300,30,30,60,180,300,600")
        pattern_layout.addWidget(self.pattern_input)
        header_layout.addLayout(pattern_layout)
        
        header_group.setTitle("Prévisualisation et sélection de l'en-tête")
        header_group.setLayout(header_layout)
        import_layout.addWidget(header_group)
        
        # Format de la date
        
        date_layout = QHBoxLayout()
        self.date_format = QLineEdit("%Y-%m-%d %H:%M:%S")
        date_layout.addWidget(QLabel("Format de date:"))
        date_layout.addWidget(self.date_format)
        import_layout.addLayout(date_layout)

        # Filtre de colonnes à l'import (regex)
        usecols_layout = QHBoxLayout()
        self.import_usecols_checkbox = QCheckBox("Importer uniquement les colonnes correspondant au filtre (regex):")
        self.import_usecols_checkbox.setChecked(True)
        self.import_usecols_input = QLineEdit("TIMESTAMP|^SF_|^TC_")
        usecols_layout.addWidget(self.import_usecols_checkbox)
        usecols_layout.addWidget(self.import_usecols_input)
        import_layout.addLayout(usecols_layout)

        # Règle de nettoyage: supprimer timestamps anormaux (hors :00/:30)
        clean_layout = QHBoxLayout()
        self.drop_abnormal_ts_checkbox = QCheckBox("Supprimer les timestamps anormaux (garder uniquement :00 et :30)")
        self.drop_abnormal_ts_checkbox.setChecked(True)
        clean_layout.addWidget(self.drop_abnormal_ts_checkbox)
        import_layout.addLayout(clean_layout)

        # Tableau d'aperçu du fichier importé (en bas de la zone de filtre)
        self.import_file_preview = QTableWidget()
        self.import_file_preview.setMinimumHeight(220)
        # Configuration du redimensionnement des colonnes comme Excel
        self._configure_table_resizing(self.import_file_preview)
        self.import_file_info = QLabel()
        self.import_file_info.setStyleSheet("color: #555;")
        import_layout.addWidget(self.import_file_preview)
        import_layout.addWidget(self.import_file_info)
        
        import_group.setLayout(import_layout)
        scroll_layout.addWidget(import_group)
        
        # Aperçu des données (désormais en haut) – masquer ce groupe pour ne pas dupliquer
        preview_group = QGroupBox("Aperçu des données (déplacé en haut)")
        preview_group.setVisible(False)
        scroll_layout.addWidget(preview_group)
        
        # Configuration finale du scroll
        scroll_layout.addStretch()
        scroll_widget.setLayout(scroll_layout)
        scroll.setWidget(scroll_widget)
        layout.addWidget(scroll)
        
        self.project_tab.setLayout(layout)

    def _preview_first_rows(self):
        """Charge les 5 premières lignes de la feuille sélectionnée sans interpréter l'en-tête.
        Permet une sélection visuelle de la ligne d'en-tête."""
        file_path = self.data_path.text().strip()
        if not file_path or not os.path.exists(file_path):
            QMessageBox.warning(self, "Fichier manquant", "Veuillez choisir un fichier Excel valide.")
            return

        sheet_name = None
        if self.sheet_combo.count() > 0:
            sheet_name = self.sheet_combo.currentText()

        try:
            if sheet_name:
                df_head = pd.read_excel(file_path, sheet_name=sheet_name, header=None, nrows=15)
            else:
                df_head = pd.read_excel(file_path, header=None, nrows=15)
        except Exception as e:
            QMessageBox.critical(self, "Erreur de prévisualisation", f"Impossible de lire le fichier: {str(e)}")
            return

        self.preview_df_head = df_head
        self.preview_header_row_index = None
        self.preview_first_data_row_index = None

        # Renseigner la table (limite de colonnes pour éviter la surcharge mémoire)
        display_df = df_head.iloc[:, :MAX_PREVIEW_COLS]
        self.data_preview.clear()
        self.data_preview.setRowCount(len(display_df))
        self.data_preview.setColumnCount(display_df.shape[1])
        # Définir les en-têtes de colonnes comme indices (0..N-1) provisoires
        self.data_preview.setHorizontalHeaderLabels([str(i) for i in range(display_df.shape[1])])
        self.data_preview.setVerticalHeaderLabels([str(i) for i in range(len(display_df))])

        for r in range(len(display_df)):
            for c in range(display_df.shape[1]):
                val = display_df.iat[r, c]
                item = QTableWidgetItem("" if pd.isna(val) else str(val))
                self.data_preview.setItem(r, c, item)

        # Ajuster tailles - Mode redimensionnable comme Excel
        self._configure_table_resizing(self.data_preview)
        self.data_preview.verticalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)

        # Informer si l'aperçu est tronqué
        try:
            total_cols = df_head.shape[1]
            if total_cols > MAX_PREVIEW_COLS and hasattr(self, 'data_info'):
                hidden = total_cols - MAX_PREVIEW_COLS
                self.data_info.setText((self.data_info.text() + f"\nAperçu tronqué: {hidden} colonnes non affichées.").strip())
        except Exception:
            pass

        # Réinitialiser couleurs
        self._apply_preview_coloring()

    def _on_preview_row_selected(self):
        """Sélection via aperçu: 1er clic = ligne d'en-tête, 2e clic = première ligne de données."""
        if self.preview_df_head is None:
            return
        selected_ranges = self.data_preview.selectedRanges()
        if not selected_ranges:
            return
        row = selected_ranges[0].topRow()

        # Logique de sélection progressive
        if self.preview_header_row_index is None:
            # Définir l'en-tête
            self.preview_header_row_index = row
            self.preview_first_data_row_index = None
        else:
            # Définir la première ligne de données uniquement si après l'en-tête
            if row <= self.preview_header_row_index:
                # On redéfinit l'en-tête si l'utilisateur a cliqué au-dessus/égal
                self.preview_header_row_index = row
                self.preview_first_data_row_index = None
            else:
                self.preview_first_data_row_index = row

        # Mettre à jour les champs internes (cachés) pour l'import
        try:
            if hasattr(self, 'skip_before'):
                self.skip_before.blockSignals(True)
                self.skip_before.setValue(max(0, self.preview_header_row_index or 0))
            if hasattr(self, 'header_row'):
                self.header_row.blockSignals(True)
                self.header_row.setValue(0)
            if hasattr(self, 'skip_after'):
                self.skip_after.blockSignals(True)
                if self.preview_header_row_index is not None and self.preview_first_data_row_index is not None:
                    gap = max(0, self.preview_first_data_row_index - self.preview_header_row_index - 1)
                else:
                    gap = 0
                self.skip_after.setValue(gap)
        finally:
            if hasattr(self, 'skip_before'):
                self.skip_before.blockSignals(False)
            if hasattr(self, 'header_row'):
                self.header_row.blockSignals(False)
            if hasattr(self, 'skip_after'):
                self.skip_after.blockSignals(False)

        self._apply_preview_coloring()

    def _apply_preview_coloring(self):
        """Coloration: rouge=avant en-tête, vert=en-tête, jaune=entre en-tête et 1re ligne de données, blanc=à importer."""
        if self.preview_df_head is None:
            return
        # Couleurs
        green = QColor(200, 255, 200)
        red = QColor(255, 220, 220)
        yellow = QColor(255, 245, 204)
        white = QColor(255, 255, 255)

        header_row = getattr(self, 'preview_header_row_index', None)
        first_data_row = getattr(self, 'preview_first_data_row_index', None)
        rows = self.data_preview.rowCount()
        cols = self.data_preview.columnCount()

        for r in range(rows):
            for c in range(cols):
                item = self.data_preview.item(r, c)
                if item is None:
                    continue
                if header_row is None:
                    item.setBackground(white)
                    continue
                if r < header_row:
                    item.setBackground(red)
                elif r == header_row:
                    item.setBackground(green)
                else:
                    if first_data_row is not None and r < first_data_row:
                        item.setBackground(yellow)
                    else:
                        item.setBackground(white)

    def _reset_preview_selection(self):
        """Réinitialise la sélection d'en-tête et de première ligne de données."""
        self.preview_header_row_index = None
        self.preview_first_data_row_index = None
        self._apply_preview_coloring()

    def _get_plot_color(self, column_name, index):
        """Retourne une couleur pour une colonne donnée"""
        # Palette de couleurs étendue et plus distinctes
        default_colors = [
            '#1f77b4',  # Bleu
            '#ff7f0e',  # Orange
            '#2ca02c',  # Vert
            '#d62728',  # Rouge
            '#9467bd',  # Violet
            '#8c564b',  # Marron
            '#e377c2',  # Rose
            '#7f7f7f',  # Gris
            '#bcbd22',  # Olive
            '#17becf',  # Cyan
            '#aec7e8',  # Bleu clair
            '#ffbb78',  # Orange clair
            '#98df8a',  # Vert clair
            '#ff9896',  # Rouge clair
            '#c5b0d5'   # Violet clair
        ]
        
        if column_name in self.column_colors:
            # Utiliser la couleur personnalisée - retourner QColor pour compatibilité
            return self.column_colors[column_name]
        else:
            # Utiliser une couleur par défaut de la palette étendue
            return default_colors[index % len(default_colors)]

    def _update_plot_new(self):
        """Nouvelle version améliorée de la mise à jour du graphique"""
        # Déterminer le dataframe à utiliser
        current_source = self.data_source_combo.currentText()
        
        if current_source == "Données principales":
            plot_df = self.data
        else:
            # Obtenir la clé dans self.results
            result_keys = {
                "Tslope": "tslope",
                "Baseline": "baseline",
                "Delta-T": "delta_t",
                "T600": "t600",
                "Tm": "tm",
                "sTm": "stm",
                "Tmi": "tmi",
                "k": "k",
                "Sap flow (Scénario 1)": "sap_flow_1",
                "Sap flow (Scénario 2)": "sap_flow_2"
            }
            
            result_key = result_keys.get(current_source)
            if result_key and result_key in self.results and self.results[result_key] is not None:
                plot_df = self.results[result_key]
            else:
                # Si le résultat n'existe pas, revenir aux données principales
                plot_df = self.data
                
        if plot_df is None:
            return
            
        self.plot_widget.clear()
        
        # Récupération de la période sélectionnée
        start_date = self.date_start.dateTime().toPyDateTime()
        end_date = self.date_end.dateTime().toPyDateTime()
        
        # Filtrage des données sur la période
        mask = (plot_df['TIMESTAMP'] >= start_date) & (plot_df['TIMESTAMP'] <= end_date)
        plot_data = plot_df[mask].copy()
        
        # Vérifier si des données sont disponibles après filtrage
        if plot_data.empty:
            return
            
        selected_cols = [item.text() for item in self.plot_cols_list.selectedItems()]
        
        if not selected_cols:
            return
            
        # Convertir les timestamps en secondes depuis l'époque pour pyqtgraph
        timestamps = [t.timestamp() for t in plot_data['TIMESTAMP']]
        
        # Vérifier si les données contiennent des valeurs aberrantes détectées
        has_outlier_column = 'outlier_detected' in plot_data.columns
        
        plotted_something = False
        
        # Tracer chaque colonne avec une couleur distincte
        for i, col in enumerate(selected_cols):
            if col not in plot_data.columns or col == 'TIMESTAMP':
                continue
                
            # Obtenir la couleur pour cette colonne
            plot_color = self._get_plot_color(col, i)

            try:
                # Conversion en float pour éviter les problèmes de type
                y_values = pd.to_numeric(plot_data[col], errors='coerce')
                
                # Si les données sont toutes NaN, passer à la colonne suivante
                if y_values.isnull().all():
                    continue
                
                # Vérifier s'il y a des valeurs aberrantes pour cette colonne
                outlier_mask = None
                if has_outlier_column and col in plot_data.columns:
                    outlier_mask = plot_data['outlier_detected'] & ~pd.isna(plot_data[col])
                    
                # Définir le style en fonction du type de colonne
                if col.endswith('_gaps'):
                    legend_label = f"{col.replace('_gaps', '')} (comblé)"
                    self.plot_widget.plot(
                        timestamps,
                        y_values.values,
                        pen=None,
                        symbol='o',
                        symbolSize=6,
                        symbolBrush=plot_color,
                        symbolPen=plot_color,
                        name=legend_label
                    )
                elif col.endswith('_filled'):
                    legend_label = f"{col.replace('_filled', '')} (complet)"
                    self.plot_widget.plot(
                        timestamps,
                        y_values.values,
                        pen=pg.mkPen(color=plot_color, width=1, style=Qt.DashLine),
                        name=legend_label
                    )
                else:
                    # Tracer la courbe principale normalement
                    self.plot_widget.plot(
                        timestamps,
                        y_values.values,
                        pen=pg.mkPen(color=plot_color, width=2),
                        name=col
                    )
                    
                    # Tracer les valeurs aberrantes si présentes
                    if outlier_mask is not None and outlier_mask.any():
                        outlier_timestamps = [timestamps[j] for j in range(len(timestamps)) if j < len(outlier_mask) and outlier_mask.iloc[j]]
                        outlier_values = [y_values.iloc[j] for j in range(len(y_values)) if j < len(outlier_mask) and outlier_mask.iloc[j]]
                        
                        if outlier_values:
                            self.plot_widget.plot(
                                outlier_timestamps,
                                outlier_values,
                                pen=None,
                                symbol='x',
                                symbolSize=12,
                                symbolBrush='r',
                                symbolPen=pg.mkPen('r', width=2),
                                name=f"{col} (aberrant)"
                            )
                            
                plotted_something = True
                
            except Exception as e:
                import traceback
                print(f"Erreur lors du tracé de la colonne {col}:")
                print(traceback.format_exc())
        
        # Ajouter la légende si des courbes ont été tracées
        if plotted_something:
            self.plot_widget.addLegend()
        
        # Configuration des axes
        self.plot_widget.setLabel('left', 'Température (°C)')
        self.plot_widget.setLabel('bottom', 'Temps')
        
        # Remplacer l'axe X standard par un axe de date
        date_axis = pg.DateAxisItem(orientation='bottom')
        self.plot_widget.setAxisItems({'bottom': date_axis})
        
        # Mise à jour automatique des limites du graphique
        self.plot_widget.autoRange()

    def _create_preprocessing_tab(self):
        """Crée l'onglet de prétraitement"""
        layout = QVBoxLayout()
        layout.setContentsMargins(5, 5, 5, 5)  # Réduire les marges
        
        # Groupe pour les contrôles (partie supérieure compacte)
        controls_group = QGroupBox("Contrôles de visualisation")
        controls_layout = QVBoxLayout()
        controls_layout.setSpacing(5)  # Espacement réduit
        
        # Sélecteur de source de données
        source_layout = QHBoxLayout()
        source_layout.addWidget(QLabel("Source de données:"))
        self.data_source_combo = QComboBox()
        self.data_source_combo.addItem("Données principales")
        self.data_source_combo.currentIndexChanged.connect(self._data_source_changed)
        source_layout.addWidget(self.data_source_combo)
        source_layout.addStretch()  # Pousser vers la gauche
        controls_layout.addLayout(source_layout)
        
        # Sélection des colonnes et contrôles de période sur la même ligne
        middle_layout = QHBoxLayout()
        
        # Sélection des colonnes à afficher (partie gauche)
        select_layout = QVBoxLayout()
        select_layout.addWidget(QLabel("Colonnes à afficher:"))
        self.plot_cols_list = QListWidget()
        self.plot_cols_list.setSelectionMode(QAbstractItemView.MultiSelection)
        self.plot_cols_list.setMaximumHeight(80)  # Hauteur réduite
        select_layout.addWidget(self.plot_cols_list)
        middle_layout.addLayout(select_layout)
        
        # Contrôles de la période (partie droite)
        time_controls_layout = QVBoxLayout()
        time_controls_layout.addWidget(QLabel("Période d'affichage:"))
        
        time_layout = QGridLayout()
        self.date_start = QDateTimeEdit()
        self.date_end = QDateTimeEdit()
        self.date_start.setCalendarPopup(True)
        self.date_end.setCalendarPopup(True)
        self.date_start.setDisplayFormat("dd/MM/yyyy HH:mm")
        self.date_end.setDisplayFormat("dd/MM/yyyy HH:mm")
        
        time_layout.addWidget(QLabel("Début:"), 0, 0)
        time_layout.addWidget(self.date_start, 0, 1)
        time_layout.addWidget(QLabel("Fin:"), 1, 0)
        time_layout.addWidget(self.date_end, 1, 1)
        time_controls_layout.addLayout(time_layout)
        
        # Boutons d'action
        buttons_layout = QHBoxLayout()
        update_btn = QPushButton("Mettre à jour le graphique")
        update_btn.clicked.connect(self._update_plot_new)
        color_btn = QPushButton("Choisir les couleurs")
        color_btn.clicked.connect(self._open_color_selection_dialog)
        buttons_layout.addWidget(update_btn)
        buttons_layout.addWidget(color_btn)
        time_controls_layout.addLayout(buttons_layout)
        
        middle_layout.addLayout(time_controls_layout)
        controls_layout.addLayout(middle_layout)
        
        controls_group.setLayout(controls_layout)
        controls_group.setMaximumHeight(180)  # Limiter la hauteur des contrôles
        layout.addWidget(controls_group)
        
        # Groupe pour le filtrage des données
        filter_group = QGroupBox("Filtrage des données")
        filter_layout = QVBoxLayout()
        filter_layout.setSpacing(5)
        
        # Sélection des colonnes de température
        temp_cols_layout = QVBoxLayout()
        temp_cols_layout.addWidget(QLabel("Colonnes de température:"))
        
        # Boutons de filtrage rapide
        filter_buttons_layout = QHBoxLayout()
        filter_tc_btn = QPushButton("TC_*")
        filter_tc_btn.setFixedWidth(60)
        filter_tc_btn.clicked.connect(lambda: self._filter_columns("TC_"))
        filter_sf_btn = QPushButton("SF_*")
        filter_sf_btn.setFixedWidth(60)
        filter_sf_btn.clicked.connect(lambda: self._filter_columns("SF_"))
        filter_buttons_layout.addWidget(filter_tc_btn)
        filter_buttons_layout.addWidget(filter_sf_btn)
        temp_cols_layout.addLayout(filter_buttons_layout)
        
        self.temp_cols_list = QListWidget()
        self.temp_cols_list.setSelectionMode(QAbstractItemView.MultiSelection)
        self.temp_cols_list.setMinimumHeight(120)  # Hauteur minimale augmentée
        self.temp_cols_list.setMaximumHeight(180)  # Hauteur maximale augmentée
        temp_cols_layout.addWidget(self.temp_cols_list)
        filter_layout.addLayout(temp_cols_layout)
        
        # Min/Max température
        temp_range_layout = QHBoxLayout()
        self.min_temp = QDoubleSpinBox()
        self.max_temp = QDoubleSpinBox()
        self.min_temp.setRange(-50, 100)
        self.max_temp.setRange(-50, 100)
        self.min_temp.setValue(self.project_config['min_temp'])
        self.max_temp.setValue(self.project_config['max_temp'])
        self.min_temp.setDecimals(1)
        self.max_temp.setDecimals(1)
        
        temp_range_layout.addWidget(QLabel("Température min (°C):"))
        temp_range_layout.addWidget(self.min_temp)
        temp_range_layout.addSpacing(20)  # Espacement entre min et max
        temp_range_layout.addWidget(QLabel("Température max (°C):"))
        temp_range_layout.addWidget(self.max_temp)
        filter_layout.addLayout(temp_range_layout)
        
        # Bouton pour appliquer le filtrage
        filter_temp_btn = QPushButton("Filtrer les températures")
        filter_temp_btn.clicked.connect(self._filter_temperatures)
        filter_layout.addWidget(filter_temp_btn)
        
        # Créer un widget scrollable pour le contenu de filtrage
        filter_scroll_widget = QWidget()
        filter_scroll_layout = QVBoxLayout(filter_scroll_widget)
        filter_scroll_layout.setSpacing(8)
        
        # Ajouter le contenu de filtrage au scroll widget
        filter_scroll_layout.addLayout(filter_layout)
        
        # Créer le scroll area
        filter_scroll_area = QScrollArea()
        filter_scroll_area.setWidget(filter_scroll_widget)
        filter_scroll_area.setWidgetResizable(True)
        filter_scroll_area.setMaximumHeight(300)  # Hauteur maximale du scroll area
        filter_scroll_area.setMinimumHeight(250)  # Hauteur minimale du scroll area
        filter_scroll_area.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        filter_scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        
        # Définir le layout du filter_group avec le scroll area
        filter_group_layout = QVBoxLayout()
        filter_group_layout.addWidget(filter_scroll_area)
        filter_group.setLayout(filter_group_layout)
        filter_group.setMaximumHeight(320)  # Hauteur augmentée pour le groupe de filtrage
        layout.addWidget(filter_group)
        
        # Groupe pour la visualisation (partie principale)
        plot_group = QGroupBox("Graphique des données")
        plot_layout = QVBoxLayout()
        plot_layout.setContentsMargins(5, 5, 5, 5)
        
        # Widget pour le graphique - utilise tout l'espace disponible
        self.plot_widget = pg.PlotWidget()
        self.plot_widget.setBackground('w')
        self.plot_widget.showGrid(x=True, y=True)
        # Pas de hauteur minimale fixe - laisse le graphique s'étendre
        plot_layout.addWidget(self.plot_widget)
        
        plot_group.setLayout(plot_layout)
        layout.addWidget(plot_group, 1)  # Stretch factor de 1 pour occuper l'espace restant
        
        self.preprocessing_tab.setLayout(layout)
        
    def _create_model_tab(self):
        """Crée l'onglet de modélisation"""
        layout = QVBoxLayout()
        layout.setSpacing(10)  # Espacement entre les widgets
        
        # Création d'un widget de défilement
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll_widget = QWidget()
        scroll_layout = QVBoxLayout()
        scroll_layout.setSpacing(10)  # Espacement entre les groupes
        
        # Groupe pour les paramètres de modélisation
        model_group = QGroupBox("Paramètres de modélisation")
        model_layout = QVBoxLayout()
        model_layout.setSpacing(5)
        
        # Paramètres de modélisation
        params_layout = QGridLayout()
        self.n_estimators = QSpinBox()
        self.max_depth = QSpinBox()
        self.min_samples_split = QSpinBox()
        self.min_samples_leaf = QSpinBox()
        self.max_features = QSpinBox()
        self.n_estimators.setRange(1, 1000)
        self.max_depth.setRange(1, 100)
        self.min_samples_split.setRange(2, 100)
        self.min_samples_leaf.setRange(1, 100)
        self.max_features.setRange(1, 100)
        self.n_estimators.setValue(100)
        self.max_depth.setValue(10)
        self.min_samples_split.setValue(2)
        self.min_samples_leaf.setValue(1)
        self.max_features.setValue(10)
        params_layout.addWidget(QLabel("Nombre d'estimateurs:"), 0, 0)
        params_layout.addWidget(self.n_estimators, 0, 1)
        params_layout.addWidget(QLabel("Profondeur maximale:"), 1, 0)
        params_layout.addWidget(self.max_depth, 1, 1)
        params_layout.addWidget(QLabel("Échantillons minimums pour diviser:"), 2, 0)
        params_layout.addWidget(self.min_samples_split, 2, 1)
        params_layout.addWidget(QLabel("Feuilles minimums:"), 3, 0)
        params_layout.addWidget(self.min_samples_leaf, 3, 1)
        params_layout.addWidget(QLabel("Fonctionnalités maximums:"), 4, 0)
        params_layout.addWidget(self.max_features, 4, 1)
        model_layout.addLayout(params_layout)
        
        # Bouton pour entraîner le modèle
        train_btn = QPushButton("Entraîner le modèle")
        train_btn.clicked.connect(self._train_model)
        model_layout.addWidget(train_btn)
        
        model_group.setLayout(model_layout)
        scroll_layout.addWidget(model_group)
        
        # Groupe pour les résultats de modélisation
        results_group = QGroupBox("Résultats de modélisation")
        results_layout = QVBoxLayout()
        results_layout.setSpacing(5)
        
        # Table pour afficher les résultats
        self.model_results = QTableWidget()
        self.model_results.setMinimumHeight(200)  # Augmentation de la hauteur minimale
        self._configure_table_resizing(self.model_results)
        results_layout.addWidget(self.model_results)
        
        results_group.setLayout(results_layout)
        scroll_layout.addWidget(results_group)
        
        # Configuration finale du scroll
        scroll_layout.addStretch()
        scroll_widget.setLayout(scroll_layout)
        scroll.setWidget(scroll_widget)
        layout.addWidget(scroll)
        
        self.model_tab.setLayout(layout)
        
    def _create_calculations_tab(self):
        """Crée l'onglet de calculs"""
        layout = QVBoxLayout()
        layout.setSpacing(10)  # Espacement entre les widgets
        
        # Création d'un widget de défilement
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll_widget = QWidget()
        scroll_layout = QVBoxLayout()
        scroll_layout.setSpacing(10)  # Espacement entre les groupes
        
        # Groupe pour les paramètres de calcul
        params_group = QGroupBox("Paramètres de calcul")
        params_layout = QVBoxLayout()
        params_layout.setSpacing(5)
        
        # Paramètres de calcul
        self.window_size = QSpinBox()
        self.window_size.setRange(1, 1000)
        self.window_size.setValue(600)
        params_layout.addWidget(QLabel("Taille de la fenêtre (en secondes):"))
        params_layout.addWidget(self.window_size)
        
        # Bouton pour calculer
        calculate_btn = QPushButton("Calculer")
        calculate_btn.clicked.connect(self._calculate_tslope_baseline_delta_t)
        params_layout.addWidget(calculate_btn)
        
        params_group.setLayout(params_layout)
        scroll_layout.addWidget(params_group)
        
        # Groupe pour les résultats de calcul
        results_group = QGroupBox("Résultats de calcul")
        results_layout = QVBoxLayout()
        results_layout.setSpacing(5)
        
        # Table pour afficher les résultats
        self.calculations_results = QTableWidget()
        self.calculations_results.setMinimumHeight(200)  # Augmentation de la hauteur minimale
        self._configure_table_resizing(self.calculations_results)
        results_layout.addWidget(self.calculations_results)
        
        results_group.setLayout(results_layout)
        scroll_layout.addWidget(results_group)
        
        # Configuration finale du scroll
        scroll_layout.addStretch()
        scroll_widget.setLayout(scroll_layout)
        scroll.setWidget(scroll_widget)
        layout.addWidget(scroll)
        
        self.calculations_tab.setLayout(layout)
        
    def _create_k_tab(self):
        """Crée l'onglet de calculs de K"""
        layout = QVBoxLayout()
        layout.setSpacing(10)  # Espacement entre les widgets
        
        # Création d'un widget de défilement
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll_widget = QWidget()
        scroll_layout = QVBoxLayout()
        scroll_layout.setSpacing(10)  # Espacement entre les groupes
        
        # Groupe pour les paramètres de calcul de K
        params_group = QGroupBox("Paramètres de calcul de K")
        params_layout = QVBoxLayout()
        params_layout.setSpacing(5)
        
        # Paramètres de calcul de K
        self.k_window_size = QSpinBox()
        self.k_window_size.setRange(1, 1000)
        self.k_window_size.setValue(600)
        params_layout.addWidget(QLabel("Taille de la fenêtre (en secondes):"))
        params_layout.addWidget(self.k_window_size)
        
        # Bouton pour calculer K
        calculate_k_btn = QPushButton("Calculer K")
        calculate_k_btn.clicked.connect(self._calculate_k)
        params_layout.addWidget(calculate_k_btn)
        
        params_group.setLayout(params_layout)
        scroll_layout.addWidget(params_group)
        
        # Groupe pour les résultats de calcul de K
        results_group = QGroupBox("Résultats de calcul de K")
        results_layout = QVBoxLayout()
        results_layout.setSpacing(5)
        
        # Table pour afficher les résultats de K
        self.k_results = QTableWidget()
        self.k_results.setMinimumHeight(200)  # Augmentation de la hauteur minimale
        self._configure_table_resizing(self.k_results)
        results_layout.addWidget(self.k_results)
        
        results_group.setLayout(results_layout)
        scroll_layout.addWidget(results_group)
        
        # Configuration finale du scroll
        scroll_layout.addStretch()
        scroll_widget.setLayout(scroll_layout)
        scroll.setWidget(scroll_widget)
        layout.addWidget(scroll)
        
        self.k_tab.setLayout(layout)
        
    def _create_sap_flow_tab(self):
        """Crée l'onglet de calcul de densité de flux"""
        layout = QVBoxLayout()
        layout.setSpacing(10)  # Espacement entre les widgets
        
        # Création d'un widget de défilement
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll_widget = QWidget()
        scroll_layout = QVBoxLayout()
        scroll_layout.setSpacing(10)  # Espacement entre les groupes
        
        # Groupe pour les paramètres de calcul de densité de flux
        params_group = QGroupBox("Paramètres de calcul de densité de flux")
        params_layout = QVBoxLayout()
        params_layout.setSpacing(5)
        
        # Paramètres de calcul de densité de flux
        self.sap_flow_constant = QDoubleSpinBox()
        self.sap_flow_constant.setRange(0, 100)
        self.sap_flow_constant.setValue(12.95)
        self.sap_flow_constant.setDecimals(2)
        params_layout.addWidget(QLabel("Constante de densité de flux:"))
        params_layout.addWidget(self.sap_flow_constant)
        
        # Bouton pour calculer la densité de flux
        calculate_sap_flow_btn = QPushButton("Calculer la densité de flux")
        calculate_sap_flow_btn.clicked.connect(self._calculate_sap_flow)
        params_layout.addWidget(calculate_sap_flow_btn)
        
        params_group.setLayout(params_layout)
        scroll_layout.addWidget(params_group)
        
        # Groupe pour les résultats de calcul de densité de flux
        results_group = QGroupBox("Résultats de calcul de densité de flux")
        results_layout = QVBoxLayout()
        results_layout.setSpacing(5)
        
        # Table pour afficher les résultats de densité de flux
        self.sap_flow_results = QTableWidget()
        self.sap_flow_results.setMinimumHeight(200)  # Augmentation de la hauteur minimale
        self._configure_table_resizing(self.sap_flow_results)
        results_layout.addWidget(self.sap_flow_results)
        
        results_group.setLayout(results_layout)
        scroll_layout.addWidget(results_group)
        
        # Configuration finale du scroll
        scroll_layout.addStretch()
        scroll_widget.setLayout(scroll_layout)
        scroll.setWidget(scroll_widget)
        layout.addWidget(scroll)
        
        self.sap_flow_tab.setLayout(layout)
        
    def _create_results_viz_tab(self):
        """Crée l'onglet de visualisation des résultats"""
        layout = QVBoxLayout()
        layout.setSpacing(10)  # Espacement entre les widgets
        
        # Création d'un widget de défilement
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll_widget = QWidget()
        scroll_layout = QVBoxLayout()
        scroll_layout.setSpacing(10)  # Espacement entre les groupes
        
        # Groupe pour les contrôles de visualisation
        controls_group = QGroupBox("Contrôles de visualisation")
        controls_layout = QVBoxLayout()
        controls_layout.setSpacing(5)  # Espacement réduit
        
        # Sélecteur de source de données
        source_layout = QHBoxLayout()
        source_layout.addWidget(QLabel("Source de données:"))
        self.results_source_combo = QComboBox()
        self.results_source_combo.addItem("Données principales")
        self.results_source_combo.currentIndexChanged.connect(self._results_source_changed)
        source_layout.addWidget(self.results_source_combo)
        source_layout.addStretch()  # Pousser vers la gauche
        controls_layout.addLayout(source_layout)
        
        # Sélection des colonnes et contrôles de période sur la même ligne
        middle_layout = QHBoxLayout()
        
        # Sélection des colonnes à afficher (partie gauche)
        select_layout = QVBoxLayout()
        select_layout.addWidget(QLabel("Colonnes à afficher:"))
        self.results_cols_list = QListWidget()
        self.results_cols_list.setSelectionMode(QAbstractItemView.MultiSelection)
        self.results_cols_list.setMaximumHeight(80)  # Hauteur réduite
        select_layout.addWidget(self.results_cols_list)
        middle_layout.addLayout(select_layout)
        
        # Contrôles de la période (partie droite)
        time_controls_layout = QVBoxLayout()
        time_controls_layout.addWidget(QLabel("Période d'affichage:"))
        
        time_layout = QGridLayout()
        self.results_date_start = QDateTimeEdit()
        self.results_date_end = QDateTimeEdit()
        self.results_date_start.setCalendarPopup(True)
        self.results_date_end.setCalendarPopup(True)
        self.results_date_start.setDisplayFormat("dd/MM/yyyy HH:mm")
        self.results_date_end.setDisplayFormat("dd/MM/yyyy HH:mm")
        
        time_layout.addWidget(QLabel("Début:"), 0, 0)
        time_layout.addWidget(self.results_date_start, 0, 1)
        time_layout.addWidget(QLabel("Fin:"), 1, 0)
        time_layout.addWidget(self.results_date_end, 1, 1)
        time_controls_layout.addLayout(time_layout)
        
        # Boutons d'action
        buttons_layout = QHBoxLayout()
        update_btn = QPushButton("Mettre à jour le graphique")
        update_btn.clicked.connect(self._update_results_plot)
        color_btn = QPushButton("Choisir les couleurs")
        color_btn.clicked.connect(self._open_results_color_selection_dialog)
        buttons_layout.addWidget(update_btn)
        buttons_layout.addWidget(color_btn)
        time_controls_layout.addLayout(buttons_layout)
        
        middle_layout.addLayout(time_controls_layout)
        controls_layout.addLayout(middle_layout)
        
        controls_group.setLayout(controls_layout)
        scroll_layout.addWidget(controls_group)
        
        # Groupe pour la visualisation (partie principale)
        plot_group = QGroupBox("Graphique des résultats")
        plot_layout = QVBoxLayout()
        plot_layout.setContentsMargins(5, 5, 5, 5)
        
        # Widget pour le graphique - utilise tout l'espace disponible
        self.results_plot_widget = pg.PlotWidget()
        self.results_plot_widget.setBackground('w')
        self.results_plot_widget.showGrid(x=True, y=True)
        # Pas de hauteur minimale fixe - laisse le graphique s'étendre
        plot_layout.addWidget(self.results_plot_widget)
        
        plot_group.setLayout(plot_layout)
        scroll_layout.addWidget(plot_group, 1)  # Stretch factor de 1 pour occuper l'espace restant
        
        # Configuration finale du scroll
        scroll_layout.addStretch()
        scroll_widget.setLayout(scroll_layout)
        scroll.setWidget(scroll_widget)
        layout.addWidget(scroll)
        
        self.results_viz_tab.setLayout(layout)
        
    def _create_stats_tab(self):
        """Crée l'onglet de statistiques"""
        layout = QVBoxLayout()
        layout.setSpacing(10)  # Espacement entre les widgets
        
        # Création d'un widget de défilement
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll_widget = QWidget()
        scroll_layout = QVBoxLayout()
        scroll_layout.setSpacing(10)  # Espacement entre les groupes
        
        # Groupe pour les statistiques descriptives
        stats_group = QGroupBox("Statistiques descriptives")
        stats_layout = QVBoxLayout()
        stats_layout.setSpacing(5)
        
        # Table pour afficher les statistiques descriptives
        self.stats_results = QTableWidget()
        self.stats_results.setMinimumHeight(200)  # Augmentation de la hauteur minimale
        self._configure_table_resizing(self.stats_results)
        stats_layout.addWidget(self.stats_results)
        
        stats_group.setLayout(stats_layout)
        scroll_layout.addWidget(stats_group)
        
        # Groupe pour les tests statistiques
        tests_group = QGroupBox("Tests statistiques")
        tests_layout = QVBoxLayout()
        tests_layout.setSpacing(5)
        
        # Table pour afficher les résultats des tests statistiques
        self.tests_results = QTableWidget()
        self.tests_results.setMinimumHeight(200)  # Augmentation de la hauteur minimale
        self._configure_table_resizing(self.tests_results)
        tests_layout.addWidget(self.tests_results)
        
        tests_group.setLayout(tests_layout)
        scroll_layout.addWidget(tests_group)
        
        # Configuration finale du scroll
        scroll_layout.addStretch()
        scroll_widget.setLayout(scroll_layout)
        scroll.setWidget(scroll_widget)
        layout.addWidget(scroll)
        
        self.stats_tab.setLayout(layout)
        
    def _create_advanced_outputs_tab(self):
        """Crée l'onglet de sorties avancées"""
        layout = QVBoxLayout()
        layout.setSpacing(10)  # Espacement entre les widgets
        
        # Création d'un widget de défilement
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll_widget = QWidget()
        scroll_layout = QVBoxLayout()
        scroll_layout.setSpacing(10)  # Espacement entre les groupes
        
        # Groupe pour les options d'export
        export_group = QGroupBox("Options d'export")
        export_layout = QVBoxLayout()
        export_layout.setSpacing(5)
        
        # Sélecteur de format d'export
        export_format_layout = QHBoxLayout()
        export_format_layout.addWidget(QLabel("Format d'export:"))
        self.export_format_combo = QComboBox()
        self.export_format_combo.addItems(["Excel", "CSV", "JSON", "Parquet"])
        export_format_layout.addWidget(self.export_format_combo)
        export_layout.addLayout(export_format_layout)
        
        # Bouton d'export
        export_btn = QPushButton("Exporter")
        export_btn.clicked.connect(self._export_data)
        export_layout.addWidget(export_btn)
        
        export_group.setLayout(export_layout)
        scroll_layout.addWidget(export_group)
        
        # Groupe pour les options de rapport
        report_group = QGroupBox("Options de rapport")
        report_layout = QVBoxLayout()
        report_layout.setSpacing(5)
        
        # Sélecteur de type de rapport
        report_type_layout = QHBoxLayout()
        report_type_layout.addWidget(QLabel("Type de rapport:"))
        self.report_type_combo = QComboBox()
        self.report_type_combo.addItems(["Rapport complet", "Rapport simplifié", "Rapport statistique", "Rapport personnalisé"])
        report_type_layout.addWidget(self.report_type_combo)
        report_layout.addLayout(report_type_layout)
        
        # Bouton de génération de rapport
        generate_report_btn = QPushButton("Générer le rapport")
        generate_report_btn.clicked.connect(self._generate_report)
        report_layout.addWidget(generate_report_btn)
        
        report_group.setLayout(report_layout)
        scroll_layout.addWidget(report_group)
        
        # Groupe pour les options avancées
        advanced_group = QGroupBox("Options avancées")
        advanced_layout = QVBoxLayout()
        advanced_layout.setSpacing(5)
        
        # Case à cocher pour inclure les métadonnées
        self.include_metadata_checkbox = QCheckBox("Inclure les métadonnées")
        advanced_layout.addWidget(self.include_metadata_checkbox)
        
        # Case à cocher pour compresser les fichiers
        self.compress_files_checkbox = QCheckBox("Compresser les fichiers")
        advanced_layout.addWidget(self.compress_files_checkbox)
        
        advanced_group.setLayout(advanced_layout)
        scroll_layout.addWidget(advanced_group)
        
        # Configuration finale du scroll
        scroll_layout.addStretch()
        scroll_widget.setLayout(scroll_layout)
        scroll.setWidget(scroll_widget)
        layout.addWidget(scroll)
        
        self.advanced_outputs_tab.setLayout(layout)
        
    def _load_settings(self):
        """Charge les paramètres depuis le fichier de configuration"""
        if os.path.exists(self.config_file_path):
            with open(self.config_file_path, 'r') as f:
                self.project_config = json.load(f)
                
        # Appliquer les paramètres chargés
        self.min_temp.setValue(self.project_config['min_temp'])
        self.max_temp.setValue(self.project_config['max_temp'])
        
        # Charger les colonnes de température
        self.temp_cols_list.clear()
        self.temp_cols_list.addItems(self.project_config['temp_columns'])
        
        # Charger les couleurs personnalisées
        self.column_colors = self.project_config.get('column_colors', {})
        
        # Charger le dernier chemin d'importation
        self.last_import_path = self.project_config.get('last_import_path', "")
        self.data_path.setText(self.last_import_path)
        
        # Initialiser les dates par défaut pour l'onglet "Sorties avancées"
        self.date_start.setDateTime(datetime.now() - timedelta(days=7))
        self.date_end.setDateTime(datetime.now())
        
        # Charger les modèles
        self.models = self.project_config.get('models', {})
        
        # Charger les résultats
        self.results = self.project_config.get('results', {})
        
        # Charger les paramètres de modélisation
        self.n_estimators.setValue(self.project_config.get('n_estimators', 100))
        self.max_depth.setValue(self.project_config.get('max_depth', 10))
        self.min_samples_split.setValue(self.project_config.get('min_samples_split', 2))
        self.min_samples_leaf.setValue(self.project_config.get('min_samples_leaf', 1))
        self.max_features.setValue(self.project_config.get('max_features', 10))
        
        # Charger les paramètres de calcul
import sys
import os
import json # Ajout de l'import json
from PyQt5.QtWidgets import (QApplication, QMainWindow, QWidget, QVBoxLayout, 
                           QHBoxLayout, QPushButton, QLabel, QFileDialog, QMessageBox, 
                           QTableWidget, QTableWidgetItem, QComboBox, QTabWidget,
                           QLineEdit, QSpinBox, QDoubleSpinBox, QHeaderView, 
                           QGroupBox, QListWidget, QListWidgetItem, QAbstractItemView, QScrollArea,
                           QDateTimeEdit, QGridLayout, QColorDialog, QDialog, QDialogButtonBox,
                           QCheckBox, QPlainTextEdit, QProgressBar)
from PyQt5.QtCore import Qt, QStandardPaths, QThread, pyqtSignal
from PyQt5.QtGui import QColor, QPalette # Added QColor, QPalette
import pyqtgraph as pg
import pandas as pd
import numpy as np
from datetime import datetime, timedelta
from typing import List, Dict, Optional, Tuple, Union
from . import calculations
from . import t600
from . import tm_methods
from . import tslope_worker
from . import calculation_workers
from . import tm_workers
from sklearn.ensemble import RandomForestRegressor
from sklearn.preprocessing import StandardScaler  # Ajout de l'import pour la normalisation
from sklearn.model_selection import cross_val_score  # Ajout de l'import pour la validation croisée
from sklearn.feature_selection import SelectFromModel  # Ajout de l'import pour la sélection de features
from sklearn.model_selection import GridSearchCV  # Ajout de l'import pour l'optimisation des hyperparamètres
import scipy.signal as signal  # Pour l'analyse de signal et détection de tendance
from scipy import stats
import statsmodels.api as sm
from statsmodels.tsa.arima.model import ARIMA  # Pour modèle ARIMA de détection d'anomalies
from statsmodels.tsa.stattools import adfuller  # Pour tester la stationnarité
import warnings
warnings.filterwarnings("ignore", category=FutureWarning)  # Ignorer les avertissements de future suppression

# Limite d'affichage pour l'aperçu des tableaux (évite de charger des milliers de colonnes dans l'UI)
MAX_PREVIEW_COLS = 200

class DataLoadWorker(QThread):
    """Worker thread pour charger les données en arrière-plan"""
    
    # Signaux pour communiquer avec l'interface principale
    data_loaded = pyqtSignal(dict)  # Signal émis quand les données sont chargées
    error_occurred = pyqtSignal(str)  # Signal émis en cas d'erreur
    progress_updated = pyqtSignal(str)  # Signal pour mettre à jour le statut
    
    def __init__(self, file_path, sheet_name, header_row, skip_before, skip_after, date_format):
        super().__init__()
        self.file_path = file_path
        self.sheet_name = sheet_name
        self.header_row = header_row
        self.skip_before = skip_before
        self.skip_after = skip_after
        self.date_format = date_format
        
    def run(self):
        """Exécute le chargement des données dans le thread"""
        try:
            self.progress_updated.emit("Lecture du fichier Excel...")
            
            # Lecture du fichier Excel avec les options d'importation
            if self.sheet_name:
                df = pd.read_excel(
                    self.file_path,
                    sheet_name=self.sheet_name,
                    header=self.header_row,
                    skiprows=self.skip_before,
                    skipfooter=self.skip_after
                )
            else:
                df = pd.read_excel(
                    self.file_path,
                    header=self.header_row,
                    skiprows=self.skip_before,
                    skipfooter=self.skip_after
                )
            
            # Vérifier qu'il y a des données
            if df.empty:
                self.error_occurred.emit("Le fichier ne contient pas de données.")
                return
                
            self.progress_updated.emit("Traitement des colonnes de timestamp...")
            
            # Vérifier la présence d'une colonne timestamp
            timestamp_col_renamed = None
            if 'TIMESTAMP' not in df.columns:
                # Essayer de détecter une colonne de date/heure
                date_cols = [col for col in df.columns if df[col].dtype == 'datetime64[ns]' 
                           or (isinstance(df[col].iloc[0], str) and '-' in df[col].iloc[0] and ':' in df[col].iloc[0])]
                
                if date_cols:
                    # Prendre la première colonne de date détectée
                    timestamp_col_renamed = date_cols[0]
                    df.rename(columns={timestamp_col_renamed: 'TIMESTAMP'}, inplace=True)
            
            # Convertir la colonne TIMESTAMP si elle existe mais n'est pas au bon format
            timestamp_conversion_error = None
            if 'TIMESTAMP' in df.columns and df['TIMESTAMP'].dtype != 'datetime64[ns]':
                try:
                    df['TIMESTAMP'] = pd.to_datetime(df['TIMESTAMP'], format=self.date_format)
                except Exception as e:
                    timestamp_conversion_error = str(e)
            
            self.progress_updated.emit("Finalisation du chargement...")
            
            # Émettre le signal de succès avec les données et les informations supplémentaires
            result_data = {
                'dataframe': df,
                'timestamp_col_renamed': timestamp_col_renamed,
                'timestamp_conversion_error': timestamp_conversion_error
            }
            
            self.data_loaded.emit(result_data)
            
        except Exception as e:
            self.error_occurred.emit(f"Erreur lors du chargement des données: {str(e)}")

class SapFlowApp(QMainWindow):
    def _filter_columns(self, prefix):
        """Filtre les colonnes selon le préfixe spécifié"""
        if self.data is None:
            QMessageBox.warning(self, "Attention", "Veuillez d'abord charger des données.")
            return
            
        # Sélectionner uniquement parmi les colonnes numériques (sauf TIMESTAMP)
        numeric_cols = self.data.select_dtypes(include=[np.number]).columns
        matching_cols = [col for col in numeric_cols if col.startswith(prefix) and col != 'TIMESTAMP']
        
        # Sélectionner/désélectionner les colonnes
        for i in range(self.temp_cols_list.count()):
            item = self.temp_cols_list.item(i)
            if item.text() in matching_cols:
                item.setSelected(True)
            else:
                item.setSelected(False)

    def __init__(self):
        super().__init__()
        self.setWindowTitle("Python SapFlow")
        self.setGeometry(100, 100, 1000, 900)  # Augmentation de la hauteur de la fenêtre
        
        # Variables d'état
        self.data: Optional[pd.DataFrame] = None
        self.project_config: Dict[str, Any] = {
            'min_temp': -10,
            'max_temp': 60,
            'temp_columns': []
        }
        self.last_import_path = "" # Store the last import path
        self.config_file_path = "sapflow_config.json" # Chemin du fichier de configuration
        self.column_colors: Dict[str, QColor] = {} # Store custom column colors for visualization
        self._load_settings() # Charger les paramètres au démarrage
        self.models: Dict[str, RandomForestRegressor] = {} # Changed from self.model = None
        
        # État pour l'aperçu (sélections via la prévisualisation)
        self.preview_df_head: Optional[pd.DataFrame] = None
        self.preview_header_row_index: Optional[int] = None
        self.preview_first_data_row_index: Optional[int] = None
        
        # Stockage des résultats de calculs
        self.results = {
            'tslope': None,
            'baseline': None,
            'delta_t': None,
            't600': None,
            'tm': None,
            'stm': None,
            'tmi': None,
            'k': None,
            'sap_flow_1': None,  # Stockage pour le flux de sève panel 1
            'sap_flow_2': None   # Stockage pour le flux de sève panel 2
        }
        
        # Variables pour le chargement en arrière-plan
        self.data_load_worker = None
        
        # Création de l'interface
        self._create_main_widget()
        self._create_project_tab()
        self._create_preprocessing_tab()
        self._create_model_tab()
        self._create_calculations_tab()  # Contient Tslope, Baseline, Delta-T, T600
        self._create_k_tab()  # Contient Tm, sTm, Tmi, k
        self._create_sap_flow_tab()
        self._create_results_viz_tab()
        self._create_stats_tab()
        self._create_advanced_outputs_tab()
        
        # Style global
        self.setStyleSheet("""
            QMainWindow {
                background-color: #f0f0f0;
            }
            QGroupBox {
                margin-top: 5px;
                padding-top: 10px;
            }
            QTableWidget {
                gridline-color: #d0d0d0;
            }
            QHeaderView::section {
                background-color: #e0e0e0;
                padding: 4px;
                border: 1px solid #d0d0d0;
            }
        """)
        
    def _create_main_widget(self):
        """Crée le widget principal avec les onglets"""
        main_widget = QWidget()
        self.setCentralWidget(main_widget)
        
        layout = QVBoxLayout()
        
        # Création des onglets
        self.tabs = QTabWidget()
        self.project_tab = QWidget()
        self.preprocessing_tab = QWidget()
        self.model_tab = QWidget()
        self.calculations_tab = QWidget()
        self.k_tab = QWidget()
        self.sap_flow_tab = QWidget()
        self.results_viz_tab = QWidget()  # Nouvel onglet de visualisation des résultats
        self.stats_tab = QWidget()  # Nouvel onglet statistique
        self.advanced_outputs_tab = QWidget()  # Onglet sorties avancées
        
        self.tabs.addTab(self.project_tab, "Importation")
        self.tabs.addTab(self.preprocessing_tab, "Visualisation")
        self.tabs.addTab(self.model_tab, "Nettoyage et Gapfilling")
        self.tabs.addTab(self.calculations_tab, "T600")
        self.tabs.addTab(self.k_tab, "Tm&K")
        self.tabs.addTab(self.sap_flow_tab, "Densité de flux")
        self.tabs.addTab(self.results_viz_tab, "Visualisation des résultats")
        self.tabs.addTab(self.stats_tab, "Statistiques")
        self.tabs.addTab(self.advanced_outputs_tab, "Sorties avancées")
        
        # Onglet Agrégations (chargement paresseux de la classe pour éviter les imports globaux multiples)
        from .aggregations_tab import AggregationsTab
        self.aggregations_tab = AggregationsTab(self)
        self.tabs.addTab(self.aggregations_tab, "Agrégations")
        
        layout.addWidget(self.tabs)
        main_widget.setLayout(layout)
        
    def _create_project_tab(self):
        """Crée l'onglet de configuration du projet"""
        layout = QVBoxLayout()
        layout.setSpacing(10)  # Espacement entre les widgets
        
        # Création d'un widget de défilement
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll_widget = QWidget()
        scroll_layout = QVBoxLayout()
        scroll_layout.setSpacing(10)  # Espacement entre les groupes
        
        # Groupe pour l'importation des données
        import_group = QGroupBox("Importation des données")
        import_layout = QVBoxLayout()
        import_layout.setSpacing(5)  # Espacement entre les éléments
        
        # Chemin des données
        data_layout = QHBoxLayout()
        self.data_path = QLineEdit()
        browse_data = QPushButton("Parcourir")
        browse_data.setFixedWidth(80)  # Largeur fixe pour le bouton
        browse_data.clicked.connect(self._browse_data_file)
        data_layout.addWidget(QLabel("Fichier Excel:"))
        data_layout.addWidget(self.data_path)
        data_layout.addWidget(browse_data)
        import_layout.addLayout(data_layout)
        
        # Sélection de la feuille Excel
        sheet_layout = QHBoxLayout()
        self.sheet_combo = QComboBox()
        self.sheet_combo.currentIndexChanged.connect(self._sheet_changed)  # Reconnexion du signal
        refresh_sheets = QPushButton("Actualiser")
        refresh_sheets.setFixedWidth(80)
        refresh_sheets.clicked.connect(self._refresh_sheets)
        load_data_btn = QPushButton("Charger les données")
        load_data_btn.setFixedWidth(150)  # Augmentation de la largeur
        load_data_btn.setStyleSheet("""
            QPushButton {
                padding: 8px 16px;
                font-size: 12px;
            }
        """)
        load_data_btn.clicked.connect(self._load_data)
        sheet_layout.addWidget(QLabel("Feuille:"))
        sheet_layout.addWidget(self.sheet_combo)
        sheet_layout.addWidget(refresh_sheets)
        sheet_layout.addWidget(load_data_btn)
        import_layout.addLayout(sheet_layout)
        
        # Barre de progression pour le chargement des données
        self.loading_progress = QProgressBar()
        self.loading_progress.setVisible(False)  # Cachée par défaut
        self.loading_progress.setStyleSheet("""
            QProgressBar {
                border: 1px solid #ccc;
                border-radius: 3px;
                text-align: center;
                background-color: #f8f8f8;
                height: 20px;
            }
            QProgressBar::chunk {
                background-color: #4CAF50;
                border-radius: 2px;
            }
        """)
        import_layout.addWidget(self.loading_progress)
        
        # Options d'importation des en-têtes
        header_group = QGroupBox("Options d'importation")
        header_layout = QVBoxLayout()
        
        # Lignes à sauter avant les en-têtes
        skip_before_layout = QHBoxLayout()
        self.skip_before = QSpinBox()
        self.skip_before.setMinimum(0)
        self.skip_before.setMaximum(100)
        self.skip_before.setValue(0)  # Valeur par défaut
        skip_before_layout.addWidget(QLabel("Lignes à sauter avant les en-têtes:"))
        skip_before_layout.addWidget(self.skip_before)
        header_layout.addLayout(skip_before_layout)
        
        # Ligne des en-têtes
        header_row_layout = QHBoxLayout()
        self.header_row = QSpinBox()
        self.header_row.setMinimum(0)
        self.header_row.setMaximum(100)
        self.header_row.setValue(0)  # Valeur par défaut
        header_row_layout.addWidget(QLabel("Ligne des en-têtes (0 = première ligne):"))
        header_row_layout.addWidget(self.header_row)
        header_layout.addLayout(header_row_layout)
        
        # Lignes à sauter après les en-têtes
        skip_after_layout = QHBoxLayout()
        self.skip_after = QSpinBox()
        self.skip_after.setMinimum(0)
        self.skip_after.setMaximum(100)
        skip_after_layout.addWidget(QLabel("Lignes à sauter après les en-têtes:"))
        skip_after_layout.addWidget(self.skip_after)
        header_layout.addLayout(skip_after_layout)
        
        header_group.setLayout(header_layout)
        import_layout.addWidget(header_group)
        # Masquer les options manuelles: la sélection se fait via la prévisualisation
        header_group.setVisible(False)
        
        # Format de la date
        date_layout = QHBoxLayout()
        self.date_format = QLineEdit("%Y-%m-%d %H:%M:%S")
        date_layout.addWidget(QLabel("Format de date:"))
        date_layout.addWidget(self.date_format)
        import_layout.addLayout(date_layout)
        
        import_group.setLayout(import_layout)
        scroll_layout.addWidget(import_group)
        
        
        # Aperçu des données (désormais en haut) – masquer ce groupe pour ne pas dupliquer
        preview_group = QGroupBox("Aperçu des données (déplacé en haut)")
        preview_group.setVisible(False)
        scroll_layout.addWidget(preview_group)
        
        # Configuration finale du scroll
        scroll_layout.addStretch()
        scroll_widget.setLayout(scroll_layout)
        scroll.setWidget(scroll_widget)
        layout.addWidget(scroll)
        
        self.project_tab.setLayout(layout)

    def _get_plot_color(self, column_name, index):
        """Retourne une couleur pour une colonne donnée"""
        # Palette de couleurs étendue et plus distinctes
        default_colors = [
            '#1f77b4',  # Bleu
            '#ff7f0e',  # Orange
            '#2ca02c',  # Vert
            '#d62728',  # Rouge
            '#9467bd',  # Violet
            '#8c564b',  # Marron
            '#e377c2',  # Rose
            '#7f7f7f',  # Gris
            '#bcbd22',  # Olive
            '#17becf',  # Cyan
            '#aec7e8',  # Bleu clair
            '#ffbb78',  # Orange clair
            '#98df8a',  # Vert clair
            '#ff9896',  # Rouge clair
            '#c5b0d5'   # Violet clair
        ]
        
        if column_name in self.column_colors:
            # Utiliser la couleur personnalisée - retourner QColor pour compatibilité
            return self.column_colors[column_name]
        else:
            # Utiliser une couleur par défaut de la palette étendue
            return default_colors[index % len(default_colors)]

    def _update_plot_new(self):
        """Nouvelle version améliorée de la mise à jour du graphique"""
        # Déterminer le dataframe à utiliser
        current_source = self.data_source_combo.currentText()
        try:
            start_date = self.date_start.dateTime().toPyDateTime()
            end_date = self.date_end.dateTime().toPyDateTime()
            self._log(f"Visualisation: source='{current_source}', période={start_date} → {end_date}")
        except Exception:
            pass
        
        if current_source == "Données principales":
            plot_df = self.data
        else:
            # Obtenir la clé dans self.results
            result_keys = {
                "Tslope": "tslope",
                "Baseline": "baseline",
                "Delta-T": "delta_t",
                "T600": "t600",
                "Tm": "tm",
                "sTm": "stm",
                "Tmi": "tmi",
                "k": "k",
                "Sap flow (Scénario 1)": "sap_flow_1",
                "Sap flow (Scénario 2)": "sap_flow_2"
            }
            
            result_key = result_keys.get(current_source)
            if result_key and result_key in self.results and self.results[result_key] is not None:
                plot_df = self.results[result_key]
            else:
                # Si le résultat n'existe pas, revenir aux données principales
                plot_df = self.data
                
        if plot_df is None:
            return
            
        self.plot_widget.clear()
        
        # Récupération de la période sélectionnée
        start_date = self.date_start.dateTime().toPyDateTime()
        end_date = self.date_end.dateTime().toPyDateTime()
        
        # Filtrage des données sur la période
        mask = (plot_df['TIMESTAMP'] >= start_date) & (plot_df['TIMESTAMP'] <= end_date)
        plot_data = plot_df[mask].copy()
        
        # Vérifier si des données sont disponibles après filtrage
        if plot_data.empty:
            return
            
        selected_cols = [item.text() for item in self.plot_cols_list.selectedItems()]
        
        if not selected_cols:
            return
            
        # Convertir les timestamps en secondes depuis l'époque pour pyqtgraph
        timestamps = [t.timestamp() for t in plot_data['TIMESTAMP']]
        
        # Vérifier si les données contiennent des valeurs aberrantes détectées
        has_outlier_column = 'outlier_detected' in plot_data.columns
        
        plotted_something = False
        
        # Tracer chaque colonne avec une couleur distincte
        for i, col in enumerate(selected_cols):
            if col not in plot_data.columns or col == 'TIMESTAMP':
                continue
                
            # Obtenir la couleur pour cette colonne
            plot_color = self._get_plot_color(col, i)

            try:
                # Conversion en float pour éviter les problèmes de type
                y_values = pd.to_numeric(plot_data[col], errors='coerce')
                
                # Si les données sont toutes NaN, passer à la colonne suivante
                if y_values.isnull().all():
                    continue
                
                # Vérifier s'il y a des valeurs aberrantes pour cette colonne
                outlier_mask = None
                if has_outlier_column and col in plot_data.columns:
                    outlier_mask = plot_data['outlier_detected'] & ~pd.isna(plot_data[col])
                    
                # Définir le style en fonction du type de colonne
                if col.endswith('_gaps'):
                    legend_label = f"{col.replace('_gaps', '')} (comblé)"
                    self.plot_widget.plot(
                        timestamps,
                        y_values.values,
                        pen=None,
                        symbol='o',
                        symbolSize=6,
                        symbolBrush=plot_color,
                        symbolPen=plot_color,
                        name=legend_label
                    )
                elif col.endswith('_filled'):
                    legend_label = f"{col.replace('_filled', '')} (complet)"
                    self.plot_widget.plot(
                        timestamps,
                        y_values.values,
                        pen=pg.mkPen(color=plot_color, width=1, style=Qt.DashLine),
                        name=legend_label
                    )
                else:
                    # Tracer la courbe principale normalement
                    self.plot_widget.plot(
                        timestamps,
                        y_values.values,
                        pen=pg.mkPen(color=plot_color, width=2),
                        name=col
                    )
                    
                    # Tracer les valeurs aberrantes si présentes
                    if outlier_mask is not None and outlier_mask.any():
                        outlier_timestamps = [timestamps[j] for j in range(len(timestamps)) if j < len(outlier_mask) and outlier_mask.iloc[j]]
                        outlier_values = [y_values.iloc[j] for j in range(len(y_values)) if j < len(outlier_mask) and outlier_mask.iloc[j]]
                        
                        if outlier_values:
                            self.plot_widget.plot(
                                outlier_timestamps,
                                outlier_values,
                                pen=None,
                                symbol='x',
                                symbolSize=12,
                                symbolBrush='r',
                                symbolPen=pg.mkPen('r', width=2),
                                name=f"{col} (aberrant)"
                            )
                            
                plotted_something = True
                
            except Exception as e:
                import traceback
                print(f"Erreur lors du tracé de la colonne {col}:")
                print(traceback.format_exc())
        
        # Ajouter la légende si des courbes ont été tracées
        if plotted_something:
            self.plot_widget.addLegend()
        
        # Configuration des axes
        self.plot_widget.setLabel('left', 'Température (°C)')
        self.plot_widget.setLabel('bottom', 'Temps')
        
        # Remplacer l'axe X standard par un axe de date
        date_axis = pg.DateAxisItem(orientation='bottom')
        self.plot_widget.setAxisItems({'bottom': date_axis})
        
        # Mise à jour automatique des limites du graphique
        self.plot_widget.autoRange()

    def _create_preprocessing_tab(self):
        """Crée l'onglet de prétraitement"""
        layout = QVBoxLayout()
        layout.setContentsMargins(5, 5, 5, 5)  # Réduire les marges
        
        # Groupe pour les contrôles (partie supérieure compacte)
        controls_group = QGroupBox("Contrôles de visualisation")
        controls_layout = QVBoxLayout()
        controls_layout.setSpacing(5)  # Espacement réduit
        
        # Sélecteur de source de données
        source_layout = QHBoxLayout()
        source_layout.addWidget(QLabel("Source de données:"))
        self.data_source_combo = QComboBox()
        self.data_source_combo.addItem("Données principales")
        self.data_source_combo.currentIndexChanged.connect(self._data_source_changed)
        source_layout.addWidget(self.data_source_combo)
        source_layout.addStretch()  # Pousser vers la gauche
        controls_layout.addLayout(source_layout)
        
        # Sélection des colonnes et contrôles de période sur la même ligne
        middle_layout = QHBoxLayout()
        
        # Sélection des colonnes à afficher (partie gauche)
        select_layout = QVBoxLayout()
        select_layout.addWidget(QLabel("Colonnes à afficher:"))
        self.plot_cols_list = QListWidget()
        self.plot_cols_list.setSelectionMode(QAbstractItemView.MultiSelection)
        self.plot_cols_list.setMaximumHeight(80)  # Hauteur réduite
        select_layout.addWidget(self.plot_cols_list)
        middle_layout.addLayout(select_layout)
        
        # Contrôles de la période (partie droite)
        time_controls_layout = QVBoxLayout()
        time_controls_layout.addWidget(QLabel("Période d'affichage:"))
        
        time_layout = QGridLayout()
        self.date_start = QDateTimeEdit()
        self.date_end = QDateTimeEdit()
        self.date_start.setCalendarPopup(True)
        self.date_end.setCalendarPopup(True)
        self.date_start.setDisplayFormat("dd/MM/yyyy HH:mm")
        self.date_end.setDisplayFormat("dd/MM/yyyy HH:mm")
        
        time_layout.addWidget(QLabel("Début:"), 0, 0)
        time_layout.addWidget(self.date_start, 0, 1)
        time_layout.addWidget(QLabel("Fin:"), 1, 0)
        time_layout.addWidget(self.date_end, 1, 1)
        time_controls_layout.addLayout(time_layout)
        
        # Boutons d'action
        buttons_layout = QHBoxLayout()
        update_btn = QPushButton("Mettre à jour le graphique")
        update_btn.clicked.connect(self._update_plot_new)
        color_btn = QPushButton("Choisir les couleurs")
        color_btn.clicked.connect(self._open_color_selection_dialog)
        buttons_layout.addWidget(update_btn)
        buttons_layout.addWidget(color_btn)
        time_controls_layout.addLayout(buttons_layout)
        
        middle_layout.addLayout(time_controls_layout)
        controls_layout.addLayout(middle_layout)
        
        controls_group.setLayout(controls_layout)
        controls_group.setMaximumHeight(180)  # Limiter la hauteur des contrôles
        layout.addWidget(controls_group)
        
        # Groupe pour le filtrage des données
        filter_group = QGroupBox("Filtrage des données")
        filter_layout = QVBoxLayout()
        filter_layout.setSpacing(5)
        
        # Sélection des colonnes de température
        temp_cols_layout = QVBoxLayout()
        temp_cols_layout.addWidget(QLabel("Colonnes de température:"))
        
        # Boutons de filtrage rapide
        filter_buttons_layout = QHBoxLayout()
        filter_tc_btn = QPushButton("TC_*")
        filter_tc_btn.setFixedWidth(60)
        filter_tc_btn.clicked.connect(lambda: self._filter_columns("TC_"))
        filter_sf_btn = QPushButton("SF_*")
        filter_sf_btn.setFixedWidth(60)
        filter_sf_btn.clicked.connect(lambda: self._filter_columns("SF_"))
        filter_buttons_layout.addWidget(filter_tc_btn)
        filter_buttons_layout.addWidget(filter_sf_btn)
        temp_cols_layout.addLayout(filter_buttons_layout)
        
        self.temp_cols_list = QListWidget()
        self.temp_cols_list.setSelectionMode(QAbstractItemView.MultiSelection)
        self.temp_cols_list.setMinimumHeight(120)  # Hauteur minimale augmentée
        self.temp_cols_list.setMaximumHeight(180)  # Hauteur maximale augmentée
        temp_cols_layout.addWidget(self.temp_cols_list)
        filter_layout.addLayout(temp_cols_layout)
        
        # Min/Max température
        temp_range_layout = QHBoxLayout()
        self.min_temp = QDoubleSpinBox()
        self.max_temp = QDoubleSpinBox()
        self.min_temp.setRange(-50, 100)
        self.max_temp.setRange(-50, 100)
        self.min_temp.setValue(self.project_config['min_temp'])
        self.max_temp.setValue(self.project_config['max_temp'])
        self.min_temp.setDecimals(1)
        self.max_temp.setDecimals(1)
        
        temp_range_layout.addWidget(QLabel("Température min (°C):"))
        temp_range_layout.addWidget(self.min_temp)
        temp_range_layout.addSpacing(20)  # Espacement entre min et max
        temp_range_layout.addWidget(QLabel("Température max (°C):"))
        temp_range_layout.addWidget(self.max_temp)
        filter_layout.addLayout(temp_range_layout)
        
        # Bouton pour appliquer le filtrage
        filter_temp_btn = QPushButton("Filtrer les températures")
        filter_temp_btn.clicked.connect(self._filter_temperatures)
        filter_layout.addWidget(filter_temp_btn)
        
        # Créer un widget scrollable pour le contenu de filtrage
        filter_scroll_widget = QWidget()
        filter_scroll_layout = QVBoxLayout(filter_scroll_widget)
        filter_scroll_layout.setSpacing(8)
        
        # Ajouter le contenu de filtrage au scroll widget
        filter_scroll_layout.addLayout(filter_layout)
        
        # Créer le scroll area
        filter_scroll_area = QScrollArea()
        filter_scroll_area.setWidget(filter_scroll_widget)
        filter_scroll_area.setWidgetResizable(True)
        filter_scroll_area.setMaximumHeight(300)  # Hauteur maximale du scroll area
        filter_scroll_area.setMinimumHeight(250)  # Hauteur minimale du scroll area
        filter_scroll_area.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        filter_scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        
        # Définir le layout du filter_group avec le scroll area
        filter_group_layout = QVBoxLayout()
        filter_group_layout.addWidget(filter_scroll_area)
        filter_group.setLayout(filter_group_layout)
        filter_group.setMaximumHeight(320)  # Hauteur augmentée pour le groupe de filtrage
        layout.addWidget(filter_group)
        
        # Groupe pour la visualisation (partie principale)
        plot_group = QGroupBox("Graphique des données")
        plot_layout = QVBoxLayout()
        plot_layout.setContentsMargins(5, 5, 5, 5)
        
        # Widget pour le graphique - utilise tout l'espace disponible
        self.plot_widget = pg.PlotWidget()
        self.plot_widget.setBackground('w')
        self.plot_widget.showGrid(x=True, y=True)
        # Pas de hauteur minimale fixe - laisse le graphique s'étendre
        plot_layout.addWidget(self.plot_widget)
        
        plot_group.setLayout(plot_layout)
        layout.addWidget(plot_group, 1)  # Stretch factor de 1 pour occuper l'espace restant
        
        self.preprocessing_tab.setLayout(layout)
        
import sys
import os
import json # Ajout de l'import json
from PyQt5.QtWidgets import (QApplication, QMainWindow, QWidget, QVBoxLayout, 
                           QHBoxLayout, QPushButton, QLabel, QFileDialog, QMessageBox, 
                           QTableWidget, QTableWidgetItem, QComboBox, QTabWidget,
                           QLineEdit, QSpinBox, QDoubleSpinBox, QHeaderView, 
                           QGroupBox, QListWidget, QListWidgetItem, QAbstractItemView, QScrollArea,
                           QDateTimeEdit, QGridLayout, QColorDialog, QDialog, QDialogButtonBox,
                           QCheckBox, QPlainTextEdit, QProgressBar)
from PyQt5.QtCore import Qt, QStandardPaths, QThread, pyqtSignal
from PyQt5.QtGui import QColor, QPalette # Added QColor, QPalette
import pyqtgraph as pg
import pandas as pd
import numpy as np
from datetime import datetime, timedelta
from typing import List, Dict, Optional, Tuple, Union
from . import calculations
from . import t600
from . import tm_methods
from . import tslope_worker
from . import calculation_workers
from . import tm_workers
from .timestamp_utils import check_timestamp_pattern as ts_check_pattern_df, add_missing_dates_and_interpolate as ts_fix_with_pattern, align_timestamps_to_hour_pattern as ts_align_to_hour
from sklearn.ensemble import RandomForestRegressor
from sklearn.preprocessing import StandardScaler  # Ajout de l'import pour la normalisation
from sklearn.model_selection import cross_val_score  # Ajout de l'import pour la validation croisée
from sklearn.feature_selection import SelectFromModel  # Ajout de l'import pour la sélection de features
from sklearn.model_selection import GridSearchCV  # Ajout de l'import pour l'optimisation des hyperparamètres
import scipy.signal as signal  # Pour l'analyse de signal et détection de tendance
from scipy import stats
import statsmodels.api as sm
from statsmodels.tsa.arima.model import ARIMA  # Pour modèle ARIMA de détection d'anomalies
from statsmodels.tsa.stattools import adfuller  # Pour tester la stationnarité
import re
import warnings
warnings.filterwarnings("ignore", category=FutureWarning)  # Ignorer les avertissements de future suppression

# Journalisation module
import logging
logger = logging.getLogger("sapflow")
if not logger.handlers:
    logger.setLevel(logging.INFO)
    fh = logging.FileHandler("sapflow_debug.log", encoding='utf-8')
    fmt = logging.Formatter('%(asctime)s [%(levelname)s] %(message)s')
    fh.setFormatter(fmt)
    logger.addHandler(fh)

# Limite d'affichage pour l'aperçu des tableaux (évite de charger des milliers de colonnes dans l'UI)
MAX_PREVIEW_COLS = 200
# Limite d'affichage des résultats calculés dans les tables (pour éviter les freezes UI)
MAX_CALC_TABLE_ROWS = 1500
# Limite de lignes pour l'aperçu du fichier importé
MAX_IMPORT_PREVIEW_ROWS = 2000

class DataLoadWorker(QThread):
    """Worker thread pour charger les données en arrière-plan"""
    
    # Signaux pour communiquer avec l'interface principale
    data_loaded = pyqtSignal(dict)  # Signal émis quand les données sont chargées
    error_occurred = pyqtSignal(str)  # Signal émis en cas d'erreur
    progress_updated = pyqtSignal(str)  # Signal pour mettre à jour le statut
    
    def __init__(self, file_path, sheet_name, header_row, skip_before, skip_after, date_format, usecols_regex=None, usecols_enabled=False, pattern_check_enabled=True, auto_fix_enabled=True, pattern_text="30,30,60,180,300,30,30,60,180,300,600", drop_abnormal=False, half_hour_only=True):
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
        """Exécute le chargement des données dans le thread"""
        try:
            self.progress_updated.emit("Lecture du fichier Excel...")
            logger.info(f"Chargement: file='{self.file_path}', sheet='{self.sheet_name}', header_row={self.header_row}, skip_before={self.skip_before}, skip_after={self.skip_after}")
            
            # Calcul des lignes à ignorer pour gérer les lignes sous l'en-tête
            header_abs = (self.header_row or 0) + (self.skip_before or 0)
            skip_before_list = list(range(0, header_abs))
            skip_below_list = list(range(header_abs + 1, header_abs + 1 + (self.skip_after or 0)))
            skiprows_list = skip_before_list + skip_below_list

            # Lecture du fichier Excel avec header normalisé à 0 après suppression
            try:
                # Construire usecols si demandé
                usecols = None
                if self.usecols_enabled and self.usecols_regex:
                    pattern = re.compile(self.usecols_regex)
                    usecols = lambda c: bool(pattern.search(str(c)))
                    logger.info(f"Import avec usecols regex: {self.usecols_regex}")
                if self.sheet_name:
                    df = pd.read_excel(
                        self.file_path,
                        sheet_name=self.sheet_name,
                        header=0,
                        skiprows=skiprows_list,
                        engine='openpyxl',
                        usecols=usecols
                    )
                else:
                    df = pd.read_excel(
                        self.file_path,
                        header=0,
                        skiprows=skiprows_list,
                        engine='openpyxl',
                        usecols=usecols
                    )
            except MemoryError:
                logger.exception("Mémoire insuffisante pendant la lecture du fichier Excel")
                self.error_occurred.emit("Mémoire insuffisante pendant la lecture du fichier. Réduisez les colonnes ou scindez le fichier.")
                return
            
            # Vérifier qu'il y a des données
            if df.empty:
                self.error_occurred.emit("Le fichier ne contient pas de données.")
                logger.warning("Chargement: DataFrame vide")
                return
                
            self.progress_updated.emit("Traitement des colonnes de timestamp...")
            
            # Nettoyage optionnel des timestamps anormaux (suppression)
            if self.drop_abnormal:
                try:
                    ts = pd.to_datetime(df['TIMESTAMP'], errors='coerce') if 'TIMESTAMP' in df.columns else None
                    if ts is not None:
                        if self.half_hour_only:
                            mask = ts.dt.second.eq(0) & ts.dt.minute.isin([0, 30])
                        else:
                            mask = ts.notna()  # Placeholder for other règles
                        removed = (~mask).sum()
                        if removed > 0:
                            df = df.loc[mask].reset_index(drop=True)
                            logger.info(f"Nettoyage: {removed} lignes supprimées (timestamps hors grille)")
                except Exception as e:
                    logger.warning(f"Nettoyage timestamps échoué: {e}")
            
            # Vérifier la présence d'une colonne timestamp
            timestamp_col_renamed = None
            if 'TIMESTAMP' not in df.columns:
                # Essayer de détecter une colonne de date/heure
                try:
                    date_cols = [col for col in df.columns if df[col].dtype == 'datetime64[ns]' 
                               or (isinstance(df[col].iloc[0], str) and '-' in df[col].iloc[0] and ':' in df[col].iloc[0])]
                except Exception:
                    date_cols = []
                
                if date_cols:
                    # Prendre la première colonne de date détectée
                    timestamp_col_renamed = date_cols[0]
                    df.rename(columns={timestamp_col_renamed: 'TIMESTAMP'}, inplace=True)
            
            # Convertir la colonne TIMESTAMP si elle existe mais n'est pas au bon format
            timestamp_conversion_error = None
            if 'TIMESTAMP' in df.columns and df['TIMESTAMP'].dtype != 'datetime64[ns]':
                try:
                    df['TIMESTAMP'] = pd.to_datetime(df['TIMESTAMP'], format=self.date_format)
                except Exception as e:
                    timestamp_conversion_error = str(e)
                    logger.warning(f"Conversion TIMESTAMP échouée: {timestamp_conversion_error}")
            
            # Vérification/correction du pattern (en arrière-plan pour ne pas bloquer l'UI)
            pattern_summary = None
            try:
                if 'TIMESTAMP' in df.columns and self.pattern_check_enabled:
                    check_res = ts_check_pattern_df(df, 'TIMESTAMP')
                    if not check_res.get('is_valid', False) and self.auto_fix_enabled:
                        # Parse pattern text
                        try:
                            pattern_list = [int(x.strip()) for x in self.pattern_text.split(',') if x.strip()]
                        except Exception:
                            pattern_list = [30,30,60,180,300,30,30,60,180,300,600]
                        before = len(df)
                        # Remplacer tous les timestamps par la forme correcte ancrée à la première heure
                        df_fixed = ts_align_to_hour(df, 'TIMESTAMP', pattern_list)
                        after = len(df_fixed)
                        df = df_fixed
                        pattern_summary = {
                            'was_valid': False,
                            'auto_fixed': True,
                            'replaced_all': True,
                            'message': check_res.get('message', ''),
                            'errors_preview': (check_res.get('errors') or [])[:5]
                        }
                    else:
                        pattern_summary = {
                            'was_valid': check_res.get('is_valid', False),
                            'auto_fixed': False,
                            'message': check_res.get('message', '')
                        }
            except Exception as e:
                logger.warning(f"Vérification pattern échouée: {e}")
            
            self.progress_updated.emit("Finalisation du chargement...")
            logger.info(f"Chargement terminé: shape={df.shape}")
            
            # Émettre le signal de succès avec les données et les informations supplémentaires
            result_data = {
                'dataframe': df,
                'timestamp_col_renamed': timestamp_col_renamed,
                'timestamp_conversion_error': timestamp_conversion_error,
                'pattern_summary': pattern_summary
            }
            
            self.data_loaded.emit(result_data)
            
        except Exception as e:
            logger.exception("Erreur inattendue dans DataLoadWorker")
            self.error_occurred.emit(f"Erreur lors du chargement des données: {str(e)}")

class SapFlowApp(QMainWindow):
    def _filter_columns(self, prefix):
        """Filtre les colonnes selon le préfixe spécifié"""
        if self.data is None:
            QMessageBox.warning(self, "Attention", "Veuillez d'abord charger des données.")
            return
            
        # Sélectionner uniquement parmi les colonnes numériques (sauf TIMESTAMP)
        numeric_cols = self.data.select_dtypes(include=[np.number]).columns
        matching_cols = [col for col in numeric_cols if col.startswith(prefix) and col != 'TIMESTAMP']
        
        # Sélectionner/désélectionner les colonnes
        for i in range(self.temp_cols_list.count()):
            item = self.temp_cols_list.item(i)
            if item.text() in matching_cols:
                item.setSelected(True)
            else:
                item.setSelected(False)

    def __init__(self):
        super().__init__()
        self.setWindowTitle("Python SapFlow")
        self.setGeometry(100, 100, 1400, 1000)  # Fenêtre plus large et plus haute par défaut
        
        # Variables d'état
        self.data: Optional[pd.DataFrame] = None
        self.project_config: Dict[str, Any] = {
            'min_temp': -10,
            'max_temp': 60,
            'temp_columns': []
        }
        self.last_import_path = "" # Store the last import path
        self.config_file_path = "sapflow_config.json" # Chemin du fichier de configuration
        self.column_colors: Dict[str, QColor] = {} # Store custom column colors for visualization
        self._load_settings() # Charger les paramètres au démarrage
        self.models: Dict[str, RandomForestRegressor] = {} # Changed from self.model = None
        
        # État pour l'aperçu des 5 premières lignes (sélection d'en-tête)
        self.preview_df_head: Optional[pd.DataFrame] = None
        self.preview_header_row_index: Optional[int] = None
        
        # Stockage des résultats de calculs
        self.results = {
            'tslope': None,
            'baseline': None,
            'delta_t': None,
            't600': None,
            'tm': None,
            'stm': None,
            'tmi': None,
            'k': None,
            'sap_flow_1': None,  # Stockage pour le flux de sève panel 1
            'sap_flow_2': None   # Stockage pour le flux de sève panel 2
        }
        
        # Variables pour le chargement en arrière-plan
        self.data_load_worker = None
        
        # Création de l'interface
        self._create_main_widget()
        self._create_project_tab()
        self._create_preprocessing_tab()
        self._create_model_tab()
        self._create_calculations_tab()  # Contient Tslope, Baseline, Delta-T, T600
        self._create_k_tab()  # Contient Tm, sTm, Tmi, k
        self._create_sap_flow_tab()
        self._create_results_viz_tab()
        self._create_stats_tab()
        
        # Style global
        self.setStyleSheet("""
            QMainWindow {
                background-color: #f0f0f0;
            }
            QGroupBox {
                margin-top: 5px;
                padding-top: 10px;
            }
            QTableWidget {
                gridline-color: #d0d0d0;
            }
            QHeaderView::section {
                background-color: #e0e0e0;
                padding: 4px;
                border: 1px solid #d0d0d0;
            }
        """)
        
    def _create_main_widget(self):
        """Crée le widget principal avec les onglets"""
        main_widget = QWidget()
        self.setCentralWidget(main_widget)
        
        layout = QVBoxLayout()
        
        # Création des onglets
        self.tabs = QTabWidget()
        self.project_tab = QWidget()
        self.preprocessing_tab = QWidget()
        self.model_tab = QWidget()
        self.calculations_tab = QWidget()
        self.k_tab = QWidget()
        self.sap_flow_tab = QWidget()
        self.results_viz_tab = QWidget()  # Nouvel onglet de visualisation des résultats
        self.stats_tab = QWidget()  # Nouvel onglet statistique
        
        self.tabs.addTab(self.project_tab, "Importation")
        self.tabs.addTab(self.preprocessing_tab, "Visualisation")
        self.tabs.addTab(self.model_tab, "Nettoyage et Gapfilling")
        self.tabs.addTab(self.calculations_tab, "T600")
        self.tabs.addTab(self.k_tab, "Tm&K")
        self.tabs.addTab(self.sap_flow_tab, "Densité de flux")
        self.tabs.addTab(self.results_viz_tab, "Visualisation des résultats")
        
        # Onglet Agrégations (charge le widget dédié)
        from .aggregations_tab import AggregationsTab
        self.aggregations_tab = AggregationsTab(self)
        self.tabs.addTab(self.aggregations_tab, "Agrégations")
        
        layout.addWidget(self.tabs)

        # Journal en bas de l'interface
        self.log_group = QGroupBox("Journal (temps réel)")
        log_layout = QVBoxLayout()
        controls = QHBoxLayout()
        self.log_clear_btn = QPushButton("Effacer")
        self.log_copy_btn = QPushButton("Copier")
        self.log_clear_btn.setFixedWidth(80)
        self.log_copy_btn.setFixedWidth(80)
        self.log_clear_btn.clicked.connect(self._clear_log)
        self.log_copy_btn.clicked.connect(self._copy_log)
        controls.addStretch()
        controls.addWidget(self.log_copy_btn)
        controls.addWidget(self.log_clear_btn)
        
        self.log_text = QPlainTextEdit()
        self.log_text.setReadOnly(True)
        self.log_text.setMaximumBlockCount(2000)
        self.log_text.setMaximumHeight(160)
        self.log_text.setStyleSheet("font-family: Consolas, 'Courier New', monospace; font-size: 11px;")
        
        log_layout.addWidget(self.log_text)
        log_layout.addLayout(controls)
        self.log_group.setLayout(log_layout)
        layout.addWidget(self.log_group)
        
        main_widget.setLayout(layout)
        
    def _create_project_tab(self):
        """Crée l'onglet de configuration du projet"""
        layout = QVBoxLayout()
        layout.setSpacing(10)  # Espacement entre les widgets
        
        # Création d'un widget de défilement
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll_widget = QWidget()
        scroll_layout = QVBoxLayout()
        scroll_layout.setSpacing(10)  # Espacement entre les groupes
        
        # Groupe pour l'importation des données
        import_group = QGroupBox("Importation des données")
        import_layout = QVBoxLayout()
        import_layout.setSpacing(5)  # Espacement entre les éléments
        
        # Chemin des données
        data_layout = QHBoxLayout()
        self.data_path = QLineEdit()
        browse_data = QPushButton("Parcourir")
        browse_data.setFixedWidth(80)  # Largeur fixe pour le bouton
        browse_data.clicked.connect(self._browse_data_file)
        data_layout.addWidget(QLabel("Fichier Excel:"))
        data_layout.addWidget(self.data_path)
        data_layout.addWidget(browse_data)
        import_layout.addLayout(data_layout)
        
        # Sélection de la feuille Excel
        sheet_layout = QHBoxLayout()
        self.sheet_combo = QComboBox()
        self.sheet_combo.currentIndexChanged.connect(self._sheet_changed)  # Reconnexion du signal
        refresh_sheets = QPushButton("Actualiser")
        refresh_sheets.setFixedWidth(80)
        refresh_sheets.clicked.connect(self._refresh_sheets)
        load_data_btn = QPushButton("Charger les données")
        load_data_btn.setFixedWidth(150)  # Augmentation de la largeur
        load_data_btn.setStyleSheet("""
            QPushButton {
                padding: 8px 16px;
                font-size: 12px;
            }
        """)
        load_data_btn.clicked.connect(self._load_data)
        sheet_layout.addWidget(QLabel("Feuille:"))
        sheet_layout.addWidget(self.sheet_combo)
        sheet_layout.addWidget(refresh_sheets)
        sheet_layout.addWidget(load_data_btn)
        import_layout.addLayout(sheet_layout)
        
        # Barre de progression pour le chargement des données
        self.loading_progress = QProgressBar()
        self.loading_progress.setVisible(False)  # Cachée par défaut
        self.loading_progress.setStyleSheet("""
            QProgressBar {
                border: 1px solid #ccc;
                border-radius: 3px;
                text-align: center;
                background-color: #f8f8f8;
                height: 20px;
            }
            QProgressBar::chunk {
                background-color: #4CAF50;
                border-radius: 2px;
            }
        """)
        import_layout.addWidget(self.loading_progress)
        
        # Prévisualisation et sélection de l'en-tête (en haut)
        header_group = QGroupBox("Prévisualisation et sélection de l'en-tête")
        header_layout = QVBoxLayout()

        # Contrôles
        header_controls_layout = QHBoxLayout()
        self.preview_button_top = QPushButton("Prévisualiser 15 lignes")
        self.preview_button_top.setFixedWidth(160)
        self.preview_button_top.clicked.connect(self._preview_first_rows)
        header_controls_layout.addWidget(self.preview_button_top)
        reset_btn_top = QPushButton("Réinitialiser la sélection")
        reset_btn_top.setFixedWidth(180)
        reset_btn_top.clicked.connect(self._reset_preview_selection)
        header_controls_layout.addWidget(reset_btn_top)
        header_controls_layout.addStretch()
        header_layout.addLayout(header_controls_layout)

        # Widgets internes (non visibles) pour piloter l'import
        self.skip_before = QSpinBox()
        self.header_row = QSpinBox()
        self.skip_after = QSpinBox()
        self.header_row.setValue(0)

        # Légende et table d'aperçu
        legend_top = QLabel("1) Cliquez la ligne d'en-tête (vert), 2) puis la première ligne de données.\nRouge = lignes avant l'en-tête ignorées, Jaune = lignes entre en-tête et première ligne ignorées.")
        legend_top.setStyleSheet("color: #555;")
        header_layout.addWidget(legend_top)

        if not hasattr(self, 'data_preview'):
            self.data_preview = QTableWidget()
            self.data_preview.setSelectionBehavior(QAbstractItemView.SelectRows)
            self.data_preview.setSelectionMode(QAbstractItemView.SingleSelection)
            self.data_preview.itemSelectionChanged.connect(self._on_preview_row_selected)
            self.data_preview.setMinimumHeight(600)
        header_layout.addWidget(self.data_preview)

        if not hasattr(self, 'data_info'):
            self.data_info = QLabel()
            self.data_info.setWordWrap(True)
        header_layout.addWidget(self.data_info)

        # Option: correction automatique du pattern de timestamps
        self.auto_fix_timestamps_checkbox = QCheckBox("Corriger automatiquement les timestamps selon le pattern")
        self.auto_fix_timestamps_checkbox.setChecked(True)
        header_layout.addWidget(self.auto_fix_timestamps_checkbox)
        
        # Champ pattern des timestamps
        pattern_layout = QHBoxLayout()
        pattern_layout.addWidget(QLabel("Pattern (s):"))
        self.pattern_input = QLineEdit("30,30,60,180,300,30,30,60,180,300,600")
        pattern_layout.addWidget(self.pattern_input)
        header_layout.addLayout(pattern_layout)

        header_group.setLayout(header_layout)
        import_layout.addWidget(header_group)
        
        # Format de la date
        date_layout = QHBoxLayout()
        self.date_format = QLineEdit("%Y-%m-%d %H:%M:%S")
        date_layout.addWidget(QLabel("Format de date:"))
        date_layout.addWidget(self.date_format)
        import_layout.addLayout(date_layout)
        
        import_group.setLayout(import_layout)
        scroll_layout.addWidget(import_group)
        
        
        # Aperçu des données (déplacé en haut)
        preview_group = QGroupBox("Aperçu des données (déplacé en haut)")
        preview_group.setVisible(False)
        scroll_layout.addWidget(preview_group)
        
        # Configuration finale du scroll
        scroll_layout.addStretch()
        scroll_widget.setLayout(scroll_layout)
        scroll.setWidget(scroll_widget)
        layout.addWidget(scroll)
        
        self.project_tab.setLayout(layout)

    def _preview_first_rows(self):
        """Charge les 5 premières lignes de la feuille sélectionnée sans interpréter l'en-tête.
        Permet une sélection visuelle de la ligne d'en-tête."""
        file_path = self.data_path.text().strip()
        if not file_path or not os.path.exists(file_path):
            QMessageBox.warning(self, "Fichier manquant", "Veuillez choisir un fichier Excel valide.")
            return

        sheet_name = None
        if self.sheet_combo.count() > 0:
            sheet_name = self.sheet_combo.currentText()

        try:
            if sheet_name:
                df_head = pd.read_excel(file_path, sheet_name=sheet_name, header=None, nrows=15)
            else:
                df_head = pd.read_excel(file_path, header=None, nrows=15)
        except Exception as e:
            QMessageBox.critical(self, "Erreur de prévisualisation", f"Impossible de lire le fichier: {str(e)}")
            return

        self.preview_df_head = df_head
        self.preview_header_row_index = None
        self.preview_first_data_row_index = None

        # Renseigner la table (limite de colonnes pour éviter la surcharge mémoire)
        display_df = df_head.iloc[:, :MAX_PREVIEW_COLS]
        self.data_preview.clear()
        self.data_preview.setRowCount(len(display_df))
        self.data_preview.setColumnCount(display_df.shape[1])
        # Définir les en-têtes de colonnes comme indices (0..N-1) provisoires
        self.data_preview.setHorizontalHeaderLabels([str(i) for i in range(display_df.shape[1])])
        self.data_preview.setVerticalHeaderLabels([str(i) for i in range(len(display_df))])

        for r in range(len(display_df)):
            for c in range(display_df.shape[1]):
                val = display_df.iat[r, c]
                item = QTableWidgetItem("" if pd.isna(val) else str(val))
                self.data_preview.setItem(r, c, item)

        # Ajuster tailles - Mode redimensionnable comme Excel
        self._configure_table_resizing(self.data_preview)
        self.data_preview.verticalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)

        # Informer si l'aperçu est tronqué
        try:
            total_cols = df_head.shape[1]
            if total_cols > MAX_PREVIEW_COLS and hasattr(self, 'data_info'):
                hidden = total_cols - MAX_PREVIEW_COLS
                self.data_info.setText((self.data_info.text() + f"\nAperçu tronqué: {hidden} colonnes non affichées.").strip())
        except Exception:
            pass

        # Réinitialiser couleurs
        self._apply_preview_coloring()

    def _on_preview_row_selected(self):
        """Sélection via aperçu: 1er clic = ligne d'en-tête, 2e clic = première ligne de données."""
        if self.preview_df_head is None:
            return
        selected_ranges = self.data_preview.selectedRanges()
        if not selected_ranges:
            return
        row = selected_ranges[0].topRow()

        if self.preview_header_row_index is None:
            self.preview_header_row_index = row
            self.preview_first_data_row_index = None
        else:
            if row <= self.preview_header_row_index:
                self.preview_header_row_index = row
                self.preview_first_data_row_index = None
            else:
                self.preview_first_data_row_index = row

        try:
            if hasattr(self, 'skip_before'):
                self.skip_before.blockSignals(True)
                self.skip_before.setValue(max(0, self.preview_header_row_index or 0))
            if hasattr(self, 'header_row'):
                self.header_row.blockSignals(True)
                self.header_row.setValue(0)
            if hasattr(self, 'skip_after'):
                self.skip_after.blockSignals(True)
                if self.preview_header_row_index is not None and self.preview_first_data_row_index is not None:
                    gap = max(0, self.preview_first_data_row_index - self.preview_header_row_index - 1)
                else:
                    gap = 0
                self.skip_after.setValue(gap)
        finally:
            if hasattr(self, 'skip_before'):
                self.skip_before.blockSignals(False)
            if hasattr(self, 'header_row'):
                self.header_row.blockSignals(False)
            if hasattr(self, 'skip_after'):
                self.skip_after.blockSignals(False)

        self._apply_preview_coloring()

    def _get_timestamp_pattern(self):
        """Retourne le pattern d'écarts en secondes saisi par l'utilisateur, ou le défaut."""
        default = [30, 30, 60, 180, 300, 30, 30, 60, 180, 300, 600]
        try:
            if hasattr(self, 'pattern_input'):
                txt = self.pattern_input.text().strip()
                if txt:
                    parts = [int(p.strip()) for p in txt.split(',')]
                    if all(x > 0 for x in parts):
                        return parts
        except Exception:
            pass
        return default

    def _apply_preview_coloring(self):
        """Coloration: rouge=avant en-tête, vert=en-tête, jaune=entre en-tête et 1re ligne de données, blanc=à importer."""
        if self.preview_df_head is None:
            return
        # Couleurs
        green = QColor(200, 255, 200)
        red = QColor(255, 220, 220)
        yellow = QColor(255, 245, 204)
        white = QColor(255, 255, 255)

        header_row = getattr(self, 'preview_header_row_index', None)
        first_data_row = getattr(self, 'preview_first_data_row_index', None)
        rows = self.data_preview.rowCount()
        cols = self.data_preview.columnCount()

        for r in range(rows):
            for c in range(cols):
                item = self.data_preview.item(r, c)
                if item is None:
                    continue
                if header_row is None:
                    item.setBackground(white)
                    continue
                if r < header_row:
                    item.setBackground(red)
                elif r == header_row:
                    item.setBackground(green)
                else:
                    if first_data_row is not None and r < first_data_row:
                        item.setBackground(yellow)
                    else:
                        item.setBackground(white)

    def _reset_preview_selection(self):
        """Réinitialise la sélection d'en-tête et de première ligne de données."""
        self.preview_header_row_index = None
        self.preview_first_data_row_index = None
        self._apply_preview_coloring()

    def _get_plot_color(self, column_name, index):
        """Retourne une couleur pour une colonne donnée"""
        # Palette de couleurs étendue et plus distinctes
        default_colors = [
            '#1f77b4',  # Bleu
            '#ff7f0e',  # Orange
            '#2ca02c',  # Vert
            '#d62728',  # Rouge
            '#9467bd',  # Violet
            '#8c564b',  # Marron
            '#e377c2',  # Rose
            '#7f7f7f',  # Gris
            '#bcbd22',  # Olive
            '#17becf',  # Cyan
            '#aec7e8',  # Bleu clair
            '#ffbb78',  # Orange clair
            '#98df8a',  # Vert clair
            '#ff9896',  # Rouge clair
            '#c5b0d5'   # Violet clair
        ]
        
        if column_name in self.column_colors:
            # Utiliser la couleur personnalisée - retourner QColor pour compatibilité
            return self.column_colors[column_name]
        else:
            # Utiliser une couleur par défaut de la palette étendue
            return default_colors[index % len(default_colors)]

    def _update_plot_new(self):
        """Nouvelle version améliorée de la mise à jour du graphique"""
        # Déterminer le dataframe à utiliser
        current_source = self.data_source_combo.currentText()
        
        if current_source == "Données principales":
            plot_df = self.data
        else:
            # Obtenir la clé dans self.results
            result_keys = {
                "Tslope": "tslope",
                "Baseline": "baseline",
                "Delta-T": "delta_t",
                "T600": "t600",
                "Tm": "tm",
                "sTm": "stm",
                "Tmi": "tmi",
                "k": "k",
                "Sap flow (Scénario 1)": "sap_flow_1",
                "Sap flow (Scénario 2)": "sap_flow_2"
            }
            
            result_key = result_keys.get(current_source)
            if result_key and result_key in self.results and self.results[result_key] is not None:
                plot_df = self.results[result_key]
            else:
                # Si le résultat n'existe pas, revenir aux données principales
                plot_df = self.data
                
        if plot_df is None:
            return
            
        self.plot_widget.clear()
        
        # Récupération de la période sélectionnée
        start_date = self.date_start.dateTime().toPyDateTime()
        end_date = self.date_end.dateTime().toPyDateTime()
        
        # Filtrage des données sur la période
        mask = (plot_df['TIMESTAMP'] >= start_date) & (plot_df['TIMESTAMP'] <= end_date)
        plot_data = plot_df[mask].copy()
        
        # Vérifier si des données sont disponibles après filtrage
        if plot_data.empty:
            return
            
        selected_cols = [item.text() for item in self.plot_cols_list.selectedItems()]
        
        if not selected_cols:
            return
            
        # Convertir les timestamps en secondes depuis l'époque pour pyqtgraph
        timestamps = [t.timestamp() for t in plot_data['TIMESTAMP']]
        
        # Vérifier si les données contiennent des valeurs aberrantes détectées
        has_outlier_column = 'outlier_detected' in plot_data.columns
        
        plotted_something = False
        
        # Tracer chaque colonne avec une couleur distincte
        for i, col in enumerate(selected_cols):
            if col not in plot_data.columns or col == 'TIMESTAMP':
                continue
                
            # Obtenir la couleur pour cette colonne
            plot_color = self._get_plot_color(col, i)

            try:
                # Conversion en float pour éviter les problèmes de type
                y_values = pd.to_numeric(plot_data[col], errors='coerce')
                
                # Si les données sont toutes NaN, passer à la colonne suivante
                if y_values.isnull().all():
                    continue
                
                # Vérifier s'il y a des valeurs aberrantes pour cette colonne
                outlier_mask = None
                if has_outlier_column and col in plot_data.columns:
                    outlier_mask = plot_data['outlier_detected'] & ~pd.isna(plot_data[col])
                    
                # Définir le style en fonction du type de colonne
                if col.endswith('_gaps'):
                    legend_label = f"{col.replace('_gaps', '')} (comblé)"
                    self.plot_widget.plot(
                        timestamps,
                        y_values.values,
                        pen=None,
                        symbol='o',
                        symbolSize=6,
                        symbolBrush=plot_color,
                        symbolPen=plot_color,
                        name=legend_label
                    )
                elif col.endswith('_filled'):
                    legend_label = f"{col.replace('_filled', '')} (complet)"
                    self.plot_widget.plot(
                        timestamps,
                        y_values.values,
                        pen=pg.mkPen(color=plot_color, width=1, style=Qt.DashLine),
                        name=legend_label
                    )
                else:
                    # Tracer la courbe principale normalement
                    self.plot_widget.plot(
                        timestamps,
                        y_values.values,
                        pen=pg.mkPen(color=plot_color, width=2),
                        name=col
                    )
                    
                    # Tracer les valeurs aberrantes si présentes
                    if outlier_mask is not None and outlier_mask.any():
                        outlier_timestamps = [timestamps[j] for j in range(len(timestamps)) if j < len(outlier_mask) and outlier_mask.iloc[j]]
                        outlier_values = [y_values.iloc[j] for j in range(len(y_values)) if j < len(outlier_mask) and outlier_mask.iloc[j]]
                        
                        if outlier_values:
                            self.plot_widget.plot(
                                outlier_timestamps,
                                outlier_values,
                                pen=None,
                                symbol='x',
                                symbolSize=12,
                                symbolBrush='r',
                                symbolPen=pg.mkPen('r', width=2),
                                name=f"{col} (aberrant)"
                            )
                            
                plotted_something = True
                
            except Exception as e:
                import traceback
                print(f"Erreur lors du tracé de la colonne {col}:")
                print(traceback.format_exc())
        
        # Ajouter la légende si des courbes ont été tracées
        if plotted_something:
            self.plot_widget.addLegend()
        
        # Configuration des axes
        self.plot_widget.setLabel('left', 'Température (°C)')
        self.plot_widget.setLabel('bottom', 'Temps')
        
        # Remplacer l'axe X standard par un axe de date
        date_axis = pg.DateAxisItem(orientation='bottom')
        self.plot_widget.setAxisItems({'bottom': date_axis})
        
        # Mise à jour automatique des limites du graphique
        self.plot_widget.autoRange()

    def _create_preprocessing_tab(self):
        """Crée l'onglet de prétraitement"""
        layout = QVBoxLayout()
        layout.setContentsMargins(5, 5, 5, 5)  # Réduire les marges
        
        # Groupe pour les contrôles (partie supérieure compacte)
        controls_group = QGroupBox("Contrôles de visualisation")
        controls_layout = QVBoxLayout()
        controls_layout.setSpacing(5)  # Espacement réduit
        
        # Sélecteur de source de données
        source_layout = QHBoxLayout()
        source_layout.addWidget(QLabel("Source de données:"))
        self.data_source_combo = QComboBox()
        self.data_source_combo.addItem("Données principales")
        self.data_source_combo.currentIndexChanged.connect(self._data_source_changed)
        source_layout.addWidget(self.data_source_combo)
        source_layout.addStretch()  # Pousser vers la gauche
        controls_layout.addLayout(source_layout)
        
        # Sélection des colonnes et contrôles de période sur la même ligne
        middle_layout = QHBoxLayout()
        
        # Sélection des colonnes à afficher (partie gauche)
        select_layout = QVBoxLayout()
        select_layout.addWidget(QLabel("Colonnes à afficher:"))
        self.plot_cols_list = QListWidget()
        self.plot_cols_list.setSelectionMode(QAbstractItemView.MultiSelection)
        self.plot_cols_list.setMaximumHeight(80)  # Hauteur réduite
        select_layout.addWidget(self.plot_cols_list)
        middle_layout.addLayout(select_layout)
        
        # Contrôles de la période (partie droite)
        time_controls_layout = QVBoxLayout()
        time_controls_layout.addWidget(QLabel("Période d'affichage:"))
        
        time_layout = QGridLayout()
        self.date_start = QDateTimeEdit()
        self.date_end = QDateTimeEdit()
        self.date_start.setCalendarPopup(True)
        self.date_end.setCalendarPopup(True)
        self.date_start.setDisplayFormat("dd/MM/yyyy HH:mm")
        self.date_end.setDisplayFormat("dd/MM/yyyy HH:mm")
        
        time_layout.addWidget(QLabel("Début:"), 0, 0)
        time_layout.addWidget(self.date_start, 0, 1)
        time_layout.addWidget(QLabel("Fin:"), 1, 0)
        time_layout.addWidget(self.date_end, 1, 1)
        time_controls_layout.addLayout(time_layout)
        
        # Boutons d'action
        buttons_layout = QHBoxLayout()
        update_btn = QPushButton("Mettre à jour le graphique")
        update_btn.clicked.connect(self._update_plot_new)
        color_btn = QPushButton("Choisir les couleurs")
        color_btn.clicked.connect(self._open_color_selection_dialog)
        buttons_layout.addWidget(update_btn)
        buttons_layout.addWidget(color_btn)
        time_controls_layout.addLayout(buttons_layout)
        
        middle_layout.addLayout(time_controls_layout)
        controls_layout.addLayout(middle_layout)
        
        controls_group.setLayout(controls_layout)
        controls_group.setMaximumHeight(180)  # Limiter la hauteur des contrôles
        layout.addWidget(controls_group)
        
        # Groupe pour le filtrage des données
        filter_group = QGroupBox("Filtrage des données")
        filter_layout = QVBoxLayout()
        filter_layout.setSpacing(5)
        
        # Sélection des colonnes de température
        temp_cols_layout = QVBoxLayout()
        temp_cols_layout.addWidget(QLabel("Colonnes de température:"))
        
        # Boutons de filtrage rapide
        filter_buttons_layout = QHBoxLayout()
        filter_tc_btn = QPushButton("TC_*")
        filter_tc_btn.setFixedWidth(60)
        filter_tc_btn.clicked.connect(lambda: self._filter_columns("TC_"))
        filter_sf_btn = QPushButton("SF_*")
        filter_sf_btn.setFixedWidth(60)
        filter_sf_btn.clicked.connect(lambda: self._filter_columns("SF_"))
        filter_buttons_layout.addWidget(filter_tc_btn)
        filter_buttons_layout.addWidget(filter_sf_btn)
        temp_cols_layout.addLayout(filter_buttons_layout)
        
        self.temp_cols_list = QListWidget()
        self.temp_cols_list.setSelectionMode(QAbstractItemView.MultiSelection)
        self.temp_cols_list.setMinimumHeight(120)  # Hauteur minimale augmentée
        self.temp_cols_list.setMaximumHeight(180)  # Hauteur maximale augmentée
        temp_cols_layout.addWidget(self.temp_cols_list)
        filter_layout.addLayout(temp_cols_layout)
        
        # Min/Max température
        temp_range_layout = QHBoxLayout()
        self.min_temp = QDoubleSpinBox()
        self.max_temp = QDoubleSpinBox()
        self.min_temp.setRange(-50, 100)
        self.max_temp.setRange(-50, 100)
        self.min_temp.setValue(self.project_config['min_temp'])
        self.max_temp.setValue(self.project_config['max_temp'])
        self.min_temp.setDecimals(1)
        self.max_temp.setDecimals(1)
        
        temp_range_layout.addWidget(QLabel("Température min (°C):"))
        temp_range_layout.addWidget(self.min_temp)
        temp_range_layout.addSpacing(20)  # Espacement entre min et max
        temp_range_layout.addWidget(QLabel("Température max (°C):"))
        temp_range_layout.addWidget(self.max_temp)
        filter_layout.addLayout(temp_range_layout)
        
        # Bouton pour appliquer le filtrage
        filter_temp_btn = QPushButton("Filtrer les températures")
        filter_temp_btn.clicked.connect(self._filter_temperatures)
        filter_layout.addWidget(filter_temp_btn)
        
        # Créer un widget scrollable pour le contenu de filtrage
        filter_scroll_widget = QWidget()
        filter_scroll_layout = QVBoxLayout(filter_scroll_widget)
        filter_scroll_layout.setSpacing(8)
        
        # Ajouter le contenu de filtrage au scroll widget
        filter_scroll_layout.addLayout(filter_layout)
        
        # Créer le scroll area
        filter_scroll_area = QScrollArea()
        filter_scroll_area.setWidget(filter_scroll_widget)
        filter_scroll_area.setWidgetResizable(True)
        filter_scroll_area.setMaximumHeight(300)  # Hauteur maximale du scroll area
        filter_scroll_area.setMinimumHeight(250)  # Hauteur minimale du scroll area
        filter_scroll_area.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        filter_scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        
        # Définir le layout du filter_group avec le scroll area
        filter_group_layout = QVBoxLayout()
        filter_group_layout.addWidget(filter_scroll_area)
        filter_group.setLayout(filter_group_layout)
        filter_group.setMaximumHeight(320)  # Hauteur augmentée pour le groupe de filtrage
        layout.addWidget(filter_group)
        
        # Groupe pour la visualisation (partie principale)
        plot_group = QGroupBox("Graphique des données")
        plot_layout = QVBoxLayout()
        plot_layout.setContentsMargins(5, 5, 5, 5)
        
        # Widget pour le graphique - utilise tout l'espace disponible
        self.plot_widget = pg.PlotWidget()
        self.plot_widget.setBackground('w')
        self.plot_widget.showGrid(x=True, y=True)
        # Pas de hauteur minimale fixe - laisse le graphique s'étendre
        plot_layout.addWidget(self.plot_widget)
        
        plot_group.setLayout(plot_layout)
        layout.addWidget(plot_group, 1)  # Stretch factor de 1 pour occuper l'espace restant
        
        self.preprocessing_tab.setLayout(layout)
        
    def _create_model_tab(self):
        """Crée l'onglet de modélisation"""
        layout = QVBoxLayout()
        
        # Création d'un widget de défilement
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll_widget = QWidget()
        scroll_layout = QVBoxLayout()
        
        # Groupe pour la sélection de la source des données
        data_source_group = QGroupBox("Source des données")
        data_source_layout = QHBoxLayout()
        
        # Sélecteur de source de données
        self.model_data_source_combo = QComboBox()
        self.model_data_source_combo.addItem("Données brutes")
        self.model_data_source_combo.addItem("Données T600 calculées")
        self.model_data_source_combo.currentIndexChanged.connect(self._model_data_source_changed)
        data_source_layout.addWidget(QLabel("Utiliser:"))
        data_source_layout.addWidget(self.model_data_source_combo)
        
        data_source_group.setLayout(data_source_layout)
        scroll_layout.addWidget(data_source_group)
        
        # Groupe pour la sélection des colonnes
        columns_group = QGroupBox("Sélection des colonnes")
        columns_layout = QVBoxLayout()
        
        # Sélection de la colonne cible
        target_layout = QHBoxLayout()
        self.target_cols_list = QListWidget() # Changed from QComboBox
        self.target_cols_list.setSelectionMode(QAbstractItemView.MultiSelection) # Allow multiple selections
        self.target_cols_list.setMaximumHeight(150) # Set a reasonable height
        target_layout.addWidget(QLabel("Colonne(s) à nettoyer/compléter:")) # Updated label
        target_layout.addWidget(self.target_cols_list)
        columns_layout.addLayout(target_layout)
        
        # Sélection des colonnes d'entrée
        features_layout = QVBoxLayout()
        features_layout.addWidget(QLabel("Colonnes d'entrée:"))
        self.features_list = QListWidget()
        self.features_list.setSelectionMode(QAbstractItemView.MultiSelection)
        self.features_list.setMaximumHeight(150)
        features_layout.addWidget(self.features_list)
        columns_layout.addLayout(features_layout)
        
        columns_group.setLayout(columns_layout)
        scroll_layout.addWidget(columns_group)
        
        # Groupe pour les paramètres du modèle
        params_group = QGroupBox("Paramètres du modèle")
        params_group.setObjectName("model_params_group")  # Définir un nom d'objet pour findChild
        params_layout = QVBoxLayout()
        
        # Sélection du type de modèle
        model_selection_layout = QHBoxLayout()
        model_selection_layout.addWidget(QLabel("Type de modèle:"))
        self.model_type = QComboBox()
        self.model_type.addItems(["Random Forest", "ARIMA"])
        self.model_type.setCurrentIndex(0)
        self.model_type.currentIndexChanged.connect(self._update_model_params_visibility)
        model_selection_layout.addWidget(self.model_type)
        params_layout.addLayout(model_selection_layout)
        
        # Paramètres Random Forest
        self.rf_layout = QGridLayout()  # Stocké comme attribut de classe
        
        # Nombre d'arbres
        self.n_estimators = QSpinBox()
        self.n_estimators.setRange(10, 1000)
        self.n_estimators.setValue(100)
        self.n_estimators.setSingleStep(10)
        self.rf_layout.addWidget(QLabel("Nombre d'arbres:"), 0, 0)
        self.rf_layout.addWidget(self.n_estimators, 0, 1)
        
        # Profondeur maximale
        self.max_depth = QSpinBox()
        self.max_depth.setRange(1, 100)
        self.max_depth.setValue(10)
        self.rf_layout.addWidget(QLabel("Profondeur maximale:"), 1, 0)
        self.rf_layout.addWidget(self.max_depth, 1, 1)
        
        # Nombre minimum d'échantillons pour diviser
        self.min_samples_split = QSpinBox()
        self.min_samples_split.setRange(2, 20)
        self.min_samples_split.setValue(2)
        self.rf_layout.addWidget(QLabel("Échantillons minimum pour division:"), 2, 0)
        self.rf_layout.addWidget(self.min_samples_split, 2, 1)
        
        # Seuil d'erreur relative pour le nettoyage (en pourcentage)
        self.error_threshold = QDoubleSpinBox()
        self.error_threshold.setRange(5.0, 100.0)
        self.error_threshold.setValue(20.0)
        self.error_threshold.setSingleStep(5.0)
        self.error_threshold.setSuffix("%")
        self.rf_layout.addWidget(QLabel("Seuil d'erreur pour nettoyage:"), 3, 0)
        self.rf_layout.addWidget(self.error_threshold, 3, 1)
        
        # Option pour activer la sélection automatique des features
        self.use_feature_selection = QComboBox()
        self.use_feature_selection.addItems(["Non", "Oui"])
        self.use_feature_selection.setCurrentIndex(0)
        self.rf_layout.addWidget(QLabel("Sélection automatique des features:"), 4, 0)
        self.rf_layout.addWidget(self.use_feature_selection, 4, 1)
        
        # Option pour activer l'optimisation des hyperparamètres
        self.use_hyperopt = QComboBox()
        self.use_hyperopt.addItems(["Non", "Oui"])
        self.use_hyperopt.setCurrentIndex(0)  # Par défaut désactivé car lent
        self.rf_layout.addWidget(QLabel("Optimisation des hyperparamètres:"), 6, 0)
        self.rf_layout.addWidget(self.use_hyperopt, 6, 1)
        
        # Seuil pour la sélection des features (pourcentage d'importance)
        self.feature_importance_threshold = QDoubleSpinBox()
        self.feature_importance_threshold.setRange(0.01, 0.5)
        self.feature_importance_threshold.setValue(0.05)
        self.feature_importance_threshold.setSingleStep(0.01)
        self.feature_importance_threshold.setDecimals(2)
        self.rf_layout.addWidget(QLabel("Seuil d'importance (0.01-0.5):"), 5, 0)
        self.rf_layout.addWidget(self.feature_importance_threshold, 5, 1)
        
        params_layout.addLayout(self.rf_layout)
        
        # Paramètres ARIMA
        self.arima_layout = QGridLayout()
        
        # Paramètres p, d, q (Auto-Regressive, Integrated, Moving Average)
        self.p_value = QSpinBox()
        self.p_value.setRange(0, 5)
        self.p_value.setValue(1)
        self.p_value.setToolTip("Ordre auto-régressif (AR) - nombre de décalages")
        self.arima_layout.addWidget(QLabel("p (auto-régression):"), 0, 0)
        self.arima_layout.addWidget(self.p_value, 0, 1)
        
        self.d_value = QSpinBox()
        self.d_value.setRange(0, 2)
        self.d_value.setValue(1)
        self.d_value.setToolTip("Ordre d'intégration - nombre de différenciations")
        self.arima_layout.addWidget(QLabel("d (intégration):"), 1, 0)
        self.arima_layout.addWidget(self.d_value, 1, 1)
        
        self.q_value = QSpinBox()
        self.q_value.setRange(0, 5)
        self.q_value.setValue(1)
        self.q_value.setToolTip("Ordre de moyenne mobile (MA)")
        self.arima_layout.addWidget(QLabel("q (moyenne mobile):"), 2, 0)
        self.arima_layout.addWidget(self.q_value, 2, 1)
        
        # Taille de fenêtre pour l'analyse
        self.arima_window = QSpinBox()
        self.arima_window.setRange(24, 168)  # Entre 1 jour et 1 semaine (avec des mesures aux 1h)
        self.arima_window.setValue(48)  # 2 jours par défaut
        self.arima_window.setSingleStep(6)
        self.arima_layout.addWidget(QLabel("Taille de fenêtre:"), 3, 0)
        self.arima_layout.addWidget(self.arima_window, 3, 1)
        
        # Seuil de détection (nombre d'écarts-types)
        self.arima_threshold = QDoubleSpinBox()
        self.arima_threshold.setRange(1.5, 5.0)
        self.arima_threshold.setValue(2.5)
        self.arima_threshold.setSingleStep(0.1)
        self.arima_threshold.setDecimals(1)
        self.arima_layout.addWidget(QLabel("Seuil de détection (écarts-types):"), 4, 0)
        self.arima_layout.addWidget(self.arima_threshold, 4, 1)
        
        # Option d'optimisation automatique des paramètres p, d, q
        self.auto_arima = QComboBox()
        self.auto_arima.addItems(["Non", "Oui"])
        self.auto_arima.setCurrentIndex(0)
        self.arima_layout.addWidget(QLabel("Optimisation auto des paramètres:"), 5, 0)
        self.arima_layout.addWidget(self.auto_arima, 5, 1)
        
        params_layout.addLayout(self.arima_layout)
        
        # Initialiser la visibilité des paramètres
        self._update_model_params_visibility()
        params_group.setLayout(params_layout)
        scroll_layout.addWidget(params_group)
        
        # Groupe pour l'entraînement et l'application
        training_group = QGroupBox("Entraînement et application")
        training_layout = QVBoxLayout()
        
        # Sélection de la période d'entraînement
        train_period_layout = QHBoxLayout()
        self.train_start = QDateTimeEdit()
        self.train_end = QDateTimeEdit()
        self.train_start.setCalendarPopup(True)
        self.train_end.setCalendarPopup(True)
        train_period_layout.addWidget(QLabel("Période d'entraînement - Début:"))
        train_period_layout.addWidget(self.train_start)
        train_period_layout.addWidget(QLabel("Fin:"))
        train_period_layout.addWidget(self.train_end)
        training_layout.addLayout(train_period_layout)
        
        # Boutons d'action
        button_layout = QVBoxLayout()
        
        # Bouton d'entraînement
        train_btn = QPushButton("Entraîner le modèle")
        train_btn.clicked.connect(self._train_model)
        button_layout.addWidget(train_btn)
        
        # Boutons d'application (dans un layout horizontal)
        apply_buttons_layout = QHBoxLayout()
        
        detect_btn = QPushButton("Détecter les valeurs aberrantes")
        detect_btn.clicked.connect(self._detect_outliers)
        apply_buttons_layout.addWidget(detect_btn)
        
        remove_btn = QPushButton("Supprimer les valeurs aberrantes")
        remove_btn.clicked.connect(self._remove_outliers)
        apply_buttons_layout.addWidget(remove_btn)
        
        fill_btn = QPushButton("Compléter les valeurs manquantes")
        fill_btn.clicked.connect(self._fill_missing)
        apply_buttons_layout.addWidget(fill_btn)
        
        button_layout.addLayout(apply_buttons_layout)
        training_layout.addLayout(button_layout)
        
        # Informations sur le modèle
        self.model_info = QLabel()
        training_layout.addWidget(self.model_info)
        
        training_group.setLayout(training_layout)
        scroll_layout.addWidget(training_group)
        
        # Configuration finale du scroll
        scroll_layout.addStretch()
        scroll_widget.setLayout(scroll_layout)
        scroll.setWidget(scroll_widget)
        layout.addWidget(scroll)
        
        self.model_tab.setLayout(layout)
        
        # Initialisation du modèle
        # self.model = None # Removed, using self.models instead
        
    def _create_calculations_tab(self):
        """Crée l'onglet de calculs pour le traitement des données de flux de sève"""
        layout = QVBoxLayout()
        
        # Création des sous-onglets
        calc_tabs = QTabWidget()
        
        # Création de chaque sous-onglet
        self.tslope_tab = self._create_tslope_tab()
        self.baseline_tab = self._create_baseline_tab()
        self.delta_tab = self._create_delta_tab()
        self.t600_tab = self._create_t600_tab()
        
        # Ajout des sous-onglets
        calc_tabs.addTab(self.tslope_tab, "Tslope")
        calc_tabs.addTab(self.baseline_tab, "Baseline")
        calc_tabs.addTab(self.delta_tab, "Delta-T")
        calc_tabs.addTab(self.t600_tab, "T600")
        
        layout.addWidget(calc_tabs)
        self.calculations_tab.setLayout(layout)
        
    def _create_k_tab(self):
        """Crée l'onglet pour le calcul de k et ses sous-onglets (Tm, sTm, Tmi, k)"""
        layout = QVBoxLayout()
        
        # Création des sous-onglets
        k_tabs = QTabWidget()
        
        # Création de chaque sous-onglet
        self.tm_tab = self._create_tm_tab()
        self.stm_tab = self._create_stm_tab()
        self.tmi_tab = self._create_tmi_tab()
        self.k_calc_tab = self._create_k_calc_tab()  # Nouveau nom pour éviter la confusion
        
        # Ajout des sous-onglets
        k_tabs.addTab(self.tm_tab, "Tm")
        k_tabs.addTab(self.stm_tab, "sTm")
        k_tabs.addTab(self.tmi_tab, "Tmi")
        k_tabs.addTab(self.k_calc_tab, "k")
        
        layout.addWidget(k_tabs)
        self.k_tab.setLayout(layout)
        
    def _create_k_calc_tab(self):
        """Crée le sous-onglet pour le calcul de k"""
        tab = QWidget()
        layout = QVBoxLayout()
        
        # Information sur le calcul
        info_label = QLabel("Le calcul de k sera effectué automatiquement à partir des données Tmi et T600.")
        info_label.setWordWrap(True)
        layout.addWidget(info_label)
        
        # Affichage du nombre de processus utilisés (automatique)
        self.k_processes_display = QLabel("Processus utilisés : Calcul automatique")
        self.k_processes_display.setStyleSheet("font-weight: bold; color: #2E8B57;")
        layout.addWidget(self.k_processes_display)
        
        # Bouton de calcul
        self.k_btn = QPushButton("Calculer k")
        self.k_btn.clicked.connect(self._calculate_k)
        
        # Indicateurs de progression
        self.k_progress_bar = QProgressBar()
        self.k_progress_bar.setVisible(False)
        self.k_status_label = QLabel()
        self.k_status_label.setVisible(False)
        
        layout.addWidget(self.k_btn)
        layout.addWidget(self.k_progress_bar)
        layout.addWidget(self.k_status_label)

        # Import/Export
        k_io = QHBoxLayout()
        k_import = QPushButton("Importer…")
        k_export = QPushButton("Exporter…")
        k_import.clicked.connect(lambda: self._import_result('k', self.k_table))
        k_export.clicked.connect(lambda: self._export_result('k'))
        k_io.addWidget(k_import)
        k_io.addWidget(k_export)
        k_io.addStretch()
        layout.addLayout(k_io)
        
        # Visualisation k supprimée selon demande (aucun graphique dans cet onglet)
        
        # Tableau des résultats
        self.k_table = QTableWidget()
        self.k_table.setMinimumHeight(400)
        self._configure_table_resizing(self.k_table)
        layout.addWidget(self.k_table)
        
        tab.setLayout(layout)
        return tab
        
    def _create_tslope_tab(self):
        """Crée le sous-onglet pour le calcul de Tslope"""
        tab = QWidget()
        layout = QVBoxLayout()
        
        # Information sur le calcul
        info_label = QLabel("Le calcul de Tslope sera effectué automatiquement sur TOUTES les colonnes de capteurs présentes (SF_* ET TC_*) dans le fichier.")
        info_label.setWordWrap(True)
        layout.addWidget(info_label)
        
        # Groupe pour les options de calcul parallèle
        parallel_group = QGroupBox("Calcul parallèle")
        parallel_layout = QVBoxLayout()
        
        # Affichage du nombre de processus qui sera utilisé
        try:
            system_info = calculations.get_system_info()
            optimal_processes = system_info['optimal_processes']
        except:
            optimal_processes = 4
        
        self.n_processes_display = QLabel(f"Processus utilisés : {optimal_processes}")
        self.n_processes_display.setStyleSheet("color: #1976D2; font-weight: bold; font-size: 14px;")
        parallel_layout.addWidget(self.n_processes_display)
        
        parallel_group.setLayout(parallel_layout)
        layout.addWidget(parallel_group)
        
        # Bouton de calcul
        self.tslope_btn = QPushButton("Calculer Tslope")
        self.tslope_btn.clicked.connect(self._calculate_tslope)
        layout.addWidget(self.tslope_btn)
        
        # Barre de progression pour le calcul Tslope
        self.tslope_progress_bar = QProgressBar()
        self.tslope_progress_bar.setVisible(False)
        layout.addWidget(self.tslope_progress_bar)
        
        # Label de statut pour le calcul Tslope
        self.tslope_status_label = QLabel("")
        self.tslope_status_label.setVisible(False)
        layout.addWidget(self.tslope_status_label)

        # Import/Export
        tslope_io = QHBoxLayout()
        tslope_import = QPushButton("Importer…")
        tslope_export = QPushButton("Exporter…")
        tslope_import.clicked.connect(lambda: self._import_result('tslope', self.tslope_table))
        tslope_export.clicked.connect(lambda: self._export_result('tslope'))
        tslope_io.addWidget(tslope_import)
        tslope_io.addWidget(tslope_export)
        tslope_io.addStretch()
        layout.addLayout(tslope_io)
        
        # Tableau des résultats
        self.tslope_table = QTableWidget()
        self.tslope_table.setMinimumHeight(400)
        self._configure_table_resizing(self.tslope_table)
        layout.addWidget(self.tslope_table)
        
        tab.setLayout(layout)
        return tab
        
    def _create_baseline_tab(self):
        """Crée le sous-onglet pour le calcul de Baseline"""
        tab = QWidget()
        layout = QVBoxLayout()
        
        # Information sur le calcul
        info_label = QLabel("Le calcul de Baseline sera effectué automatiquement sur toutes les colonnes SF_* du fichier.")
        info_label.setWordWrap(True)
        layout.addWidget(info_label)
        
        # Contrôles de parallélisme pour Baseline
        # Affichage du nombre de processus utilisé
        self.baseline_processes_display = QLabel("Processus utilisés : Calcul automatique")
        self.baseline_processes_display.setStyleSheet("color: #666; font-size: 12px; padding: 5px;")
        layout.addWidget(self.baseline_processes_display)
        
        # Bouton de calcul
        self.baseline_btn = QPushButton("Calculer Baseline")
        self.baseline_btn.clicked.connect(self._calculate_baseline)
        layout.addWidget(self.baseline_btn)
        
        # Barre de progression pour le calcul Baseline
        self.baseline_progress_bar = QProgressBar()
        self.baseline_progress_bar.setVisible(False)
        layout.addWidget(self.baseline_progress_bar)
        
        # Label de statut pour le calcul Baseline
        self.baseline_status_label = QLabel("")
        self.baseline_status_label.setVisible(False)
        layout.addWidget(self.baseline_status_label)

        # Import/Export
        baseline_io = QHBoxLayout()
        baseline_import = QPushButton("Importer…")
        baseline_export = QPushButton("Exporter…")
        baseline_import.clicked.connect(lambda: self._import_result('baseline', self.baseline_table))
        baseline_export.clicked.connect(lambda: self._export_result('baseline'))
        baseline_io.addWidget(baseline_import)
        baseline_io.addWidget(baseline_export)
        baseline_io.addStretch()
        layout.addLayout(baseline_io)
        
        # Tableau des résultats
        self.baseline_table = QTableWidget()
        self.baseline_table.setMinimumHeight(400)
        self._configure_table_resizing(self.baseline_table)
        layout.addWidget(self.baseline_table)
        
        tab.setLayout(layout)
        return tab
        
    def _create_delta_tab(self):
        """Crée le sous-onglet pour le calcul de Delta-T"""
        tab = QWidget()
        layout = QVBoxLayout()
        
        # Information sur le calcul
        info_label = QLabel("Le calcul de Delta-T sera effectué automatiquement sur toutes les colonnes SF_* du fichier.")
        info_label.setWordWrap(True)
        layout.addWidget(info_label)
        
        # Affichage du nombre de processus utilisé
        self.delta_processes_display = QLabel("Processus utilisés : Calcul automatique")
        self.delta_processes_display.setStyleSheet("color: #666; font-size: 12px; padding: 5px;")
        layout.addWidget(self.delta_processes_display)
        
        # Bouton de calcul
        self.delta_btn = QPushButton("Calculer Delta-T")
        self.delta_btn.clicked.connect(self._calculate_delta)
        layout.addWidget(self.delta_btn)
        
        # Barre de progression pour le calcul Delta T
        self.delta_progress_bar = QProgressBar()
        self.delta_progress_bar.setVisible(False)
        layout.addWidget(self.delta_progress_bar)
        
        # Label de statut pour le calcul Delta T
        self.delta_status_label = QLabel("")
        self.delta_status_label.setVisible(False)
        layout.addWidget(self.delta_status_label)

        # Import/Export
        delta_io = QHBoxLayout()
        delta_import = QPushButton("Importer…")
        delta_export = QPushButton("Exporter…")
        delta_import.clicked.connect(lambda: self._import_result('delta_t', self.delta_table))
        delta_export.clicked.connect(lambda: self._export_result('delta_t'))
        delta_io.addWidget(delta_import)
        delta_io.addWidget(delta_export)
        delta_io.addStretch()
        layout.addLayout(delta_io)
        
        # Tableau des résultats
        self.delta_table = QTableWidget()
        self.delta_table.setMinimumHeight(400)
        self._configure_table_resizing(self.delta_table)
        layout.addWidget(self.delta_table)
        
        tab.setLayout(layout)
        return tab
        
    def _create_t600_tab(self):
        """Crée le sous-onglet pour le calcul de T600"""
        tab = QWidget()
        layout = QVBoxLayout()
        
        # Information sur le calcul
        info_label = QLabel("Le calcul de T600 sera effectué automatiquement sur toutes les colonnes SF_* du fichier.")
        info_label.setWordWrap(True)
        layout.addWidget(info_label)
        
        # Note sur le parallélisme pour T600
        note_label = QLabel("Note: Le calcul T600 est déjà optimisé et très rapide. Le parallélisme n'est pas nécessaire.")
        note_label.setStyleSheet("color: #666; font-style: italic; font-size: 11px;")
        note_label.setWordWrap(True)
        layout.addWidget(note_label)
        
        # Bouton de calcul
        self.t600_btn = QPushButton("Calculer T600")
        self.t600_btn.clicked.connect(self._calculate_t600)
        layout.addWidget(self.t600_btn)
        
        # Barre de progression pour le calcul T600
        self.t600_progress_bar = QProgressBar()
        self.t600_progress_bar.setVisible(False)
        layout.addWidget(self.t600_progress_bar)
        
        # Label de statut pour le calcul T600
        self.t600_status_label = QLabel("")
        self.t600_status_label.setVisible(False)
        layout.addWidget(self.t600_status_label)

        # Import/Export
        t600_io = QHBoxLayout()
        t600_import = QPushButton("Importer…")
        t600_export = QPushButton("Exporter…")
        t600_import.clicked.connect(lambda: self._import_result('t600', self.t600_table))
        t600_export.clicked.connect(lambda: self._export_result('t600'))
        t600_io.addWidget(t600_import)
        t600_io.addWidget(t600_export)
        t600_io.addStretch()
        layout.addLayout(t600_io)
        
        # Tableau des résultats
        self.t600_table = QTableWidget()
        self.t600_table.setMinimumHeight(400)
        self._configure_table_resizing(self.t600_table)
        layout.addWidget(self.t600_table)
        
        tab.setLayout(layout)
        return tab

    def _create_tm_tab(self):
        """Crée le sous-onglet pour le calcul de Tm"""
        tab = QWidget()
        layout = QVBoxLayout()
        
        # Information sur le calcul
        info_label = QLabel("Sélectionnez la méthode de calcul de Tm et ses paramètres.")
        info_label.setWordWrap(True)
        layout.addWidget(info_label)
        
        # Affichage du nombre de processus utilisés (automatique)
        self.tm_processes_display = QLabel("Processus utilisés : Calcul automatique")
        self.tm_processes_display.setStyleSheet("font-weight: bold; color: #2E8B57;")
        layout.addWidget(self.tm_processes_display)
        
        # Groupe pour la sélection de la méthode
        method_group = QGroupBox("Méthode de calcul")
        method_layout = QVBoxLayout()
        
        self.tm_method_combo = QComboBox()
        self.tm_method_combo.addItems([
            "Par défaut (20h-8h)",
            "Fenêtre glissante",
            "Pré-aube",
            "Double régression"
        ])
        method_layout.addWidget(self.tm_method_combo)
        
        # Paramètres spécifiques aux méthodes
        self.tm_params_widget = QWidget()
        self.tm_params_layout = QGridLayout()
        self.tm_params_widget.setLayout(self.tm_params_layout)
        
        # Paramètres pour la fenêtre glissante
        self.window_hours_spin = QSpinBox()
        self.window_hours_spin.setRange(1, 48)
        self.window_hours_spin.setValue(12)
        self.window_hours_spin.setVisible(False)
        self.window_hours_label = QLabel("Taille de la fenêtre (heures):")
        self.window_hours_label.setVisible(False)
        self.tm_params_layout.addWidget(self.window_hours_label, 0, 0)
        self.tm_params_layout.addWidget(self.window_hours_spin, 0, 1)
        
        # Paramètres pour pré-aube
        self.start_hour_spin = QSpinBox()
        self.start_hour_spin.setRange(0, 23)
        self.start_hour_spin.setValue(3)
        self.start_hour_spin.setVisible(False)
        self.start_hour_label = QLabel("Heure de début:")
        self.start_hour_label.setVisible(False)
        self.tm_params_layout.addWidget(self.start_hour_label, 1, 0)
        self.tm_params_layout.addWidget(self.start_hour_spin, 1, 1)
        
        self.end_hour_spin = QSpinBox()
        self.end_hour_spin.setRange(0, 23)
        self.end_hour_spin.setValue(5)
        self.end_hour_spin.setVisible(False)
        self.end_hour_label = QLabel("Heure de fin:")
        self.end_hour_label.setVisible(False)
        self.tm_params_layout.addWidget(self.end_hour_label, 2, 0)
        self.tm_params_layout.addWidget(self.end_hour_spin, 2, 1)
        
        # Paramètres pour double régression
        self.vpd_threshold_spin = QDoubleSpinBox()
        self.vpd_threshold_spin.setRange(0.01, 1.0)
        self.vpd_threshold_spin.setValue(0.1)
        self.vpd_threshold_spin.setSingleStep(0.01)
        self.vpd_threshold_spin.setVisible(False)
        self.vpd_threshold_label = QLabel("Seuil VPD (kPa):")
        self.vpd_threshold_label.setVisible(False)
        self.tm_params_layout.addWidget(self.vpd_threshold_label, 3, 0)
        self.tm_params_layout.addWidget(self.vpd_threshold_spin, 3, 1)
        
        self.min_points_spin = QSpinBox()
        self.min_points_spin.setRange(3, 60)
        self.min_points_spin.setValue(7)
        self.min_points_spin.setVisible(False)
        self.min_points_label = QLabel("Fenêtre de lissage (jours):")
        self.min_points_label.setVisible(False)
        self.tm_params_layout.addWidget(self.min_points_label, 4, 0)
        self.tm_params_layout.addWidget(self.min_points_spin, 4, 1)
        
        # Paramètre pour le nombre de points maximaux
        self.nb_max_points_combo = QComboBox()
        self.nb_max_points_combo.addItems(["1 point maximal", "3 points maximaux"])
        self.nb_max_points_combo.setVisible(False)
        self.nb_max_points_label = QLabel("Nombre de points maximaux:")
        self.nb_max_points_label.setVisible(False)
        self.tm_params_layout.addWidget(self.nb_max_points_label, 5, 0)
        self.tm_params_layout.addWidget(self.nb_max_points_combo, 5, 1)
        
        # Type de lissage pour Double régression
        self.tm_smooth_label = QLabel("Type de lissage:")
        self.tm_smooth_label.setVisible(False)
        self.tm_smooth_combo = QComboBox()
        self.tm_smooth_combo.addItems(["Moyenne", "Médiane"])  # mean/median
        self.tm_smooth_combo.setVisible(False)
        self.tm_params_layout.addWidget(self.tm_smooth_label, 6, 0)
        self.tm_params_layout.addWidget(self.tm_smooth_combo, 6, 1)
        
        # Aide contextuelle pour Double régression
        self.tm_double_reg_info = QLabel(
            "Double régression: 1) lissage des maxima nocturnes par fenêtre (jours),\n"
            "2) on garde l'enveloppe supérieure locale, 3) second lissage pour Tm.")
        self.tm_double_reg_info.setStyleSheet("color:#555; font-size:11px; font-style:italic;")
        self.tm_double_reg_info.setWordWrap(True)
        self.tm_double_reg_info.setVisible(False)
        self.tm_params_layout.addWidget(self.tm_double_reg_info, 7, 0, 1, 2)
        
        method_layout.addWidget(self.tm_params_widget)
        method_group.setLayout(method_layout)
        
        # Connexion du signal de changement de méthode
        self.tm_method_combo.currentIndexChanged.connect(self._update_tm_params_visibility)
        
        # Initialisation des paramètres visibles pour la méthode par défaut
        self._update_tm_params_visibility()
        
        # Bouton de calcul
        self.tm_btn = QPushButton("Calculer Tm")
        self.tm_btn.clicked.connect(self._calculate_tm)
        
        # Indicateurs de progression
        self.tm_progress_bar = QProgressBar()
        self.tm_progress_bar.setVisible(False)
        self.tm_status_label = QLabel()
        self.tm_status_label.setVisible(False)

        # Import/Export
        tm_io = QHBoxLayout()
        tm_import = QPushButton("Importer…")
        tm_export = QPushButton("Exporter…")
        tm_import.clicked.connect(lambda: self._import_result('tm', self.tm_table))
        tm_export.clicked.connect(lambda: self._export_result('tm'))
        tm_io.addWidget(tm_import)
        tm_io.addWidget(tm_export)
        tm_io.addStretch()
        
        # Visualisation Tm supprimée selon demande (aucun graphique dans cet onglet)
        
        # Tableau des résultats
        self.tm_table = QTableWidget()
        self.tm_table.setMinimumHeight(200)
        self._configure_table_resizing(self.tm_table)
        
        # Ajout des widgets au layout
        layout.addWidget(method_group)
        layout.addWidget(self.tm_btn)
        layout.addWidget(self.tm_progress_bar)
        layout.addWidget(self.tm_status_label)
        layout.addLayout(tm_io)
        layout.addWidget(self.tm_table)
        
        tab.setLayout(layout)
        return tab
        
    def _update_tm_params_visibility(self):
        """Met à jour la visibilité des paramètres en fonction de la méthode sélectionnée"""
        method = self.tm_method_combo.currentText()
        
        # Cacher tous les paramètres
        self.window_hours_label.setVisible(False)
        self.window_hours_spin.setVisible(False)
        self.start_hour_label.setVisible(False)
        self.start_hour_spin.setVisible(False)
        self.end_hour_label.setVisible(False)
        self.end_hour_spin.setVisible(False)
        self.vpd_threshold_label.setVisible(False)
        self.vpd_threshold_spin.setVisible(False)
        self.min_points_label.setVisible(False)
        self.min_points_spin.setVisible(False)
        self.nb_max_points_label.setVisible(False)
        self.nb_max_points_combo.setVisible(False)
        
        # Afficher les paramètres pertinents
        if method == "Fenêtre glissante":
            self.window_hours_label.setVisible(True)
            self.window_hours_spin.setVisible(True)
        elif method == "Pré-aube":
            self.start_hour_label.setVisible(True)
            self.start_hour_spin.setVisible(True)
            self.end_hour_label.setVisible(True)
            self.end_hour_spin.setVisible(True)
        elif method == "Double régression":
            # Afficher seulement la fenêtre de lissage (jours) et les options liées
            self.min_points_label.setText("Fenêtre de lissage (jours):")
            self.min_points_spin.setRange(3, 60)
            self.min_points_spin.setToolTip("Taille de la fenêtre (en jours) pour la double régression")
            self.min_points_label.setVisible(True)
            self.min_points_spin.setVisible(True)
            self.tm_smooth_label.setVisible(True)
            self.tm_smooth_combo.setVisible(True)
            self.tm_double_reg_info.setVisible(True)
            # Masquer VPD (non utilisé ici)
            self.vpd_threshold_label.setVisible(False)
            self.vpd_threshold_spin.setVisible(False)
        elif method == "Par défaut (20h-8h)":
            self.nb_max_points_label.setVisible(True)
            self.nb_max_points_combo.setVisible(True)
            
    def _calculate_tm(self):
        """Calcule Tm selon la méthode sélectionnée avec logique de chaîne"""
        if self.data is None:
            QMessageBox.warning(self, "Attention", "Veuillez d'abord charger des données.")
            return
            
        # Vérifier si un calcul est déjà en cours
        if hasattr(self, 'tm_worker') and self.tm_worker.isRunning():
            QMessageBox.warning(self, "Attention", "Un calcul Tm est déjà en cours. Veuillez patienter.")
            return
        
        try:
            # Vérifier les dépendances
            dependencies_ok, error_message = self._check_dependencies('tm')
            
            if not dependencies_ok:
                # Des dépendances manquent, calculer automatiquement
                self._log("Dépendances manquantes pour Tm, calcul automatique...")
                
                # Vérifier si un calcul est déjà en cours
                if (hasattr(self, 'tslope_worker') and self.tslope_worker.isRunning()) or \
                   (hasattr(self, 'baseline_worker') and self.baseline_worker.isRunning()) or \
                   (hasattr(self, 'delta_worker') and self.delta_worker.isRunning()) or \
                   (hasattr(self, 't600_worker') and self.t600_worker.isRunning()):
                    QMessageBox.warning(self, "Attention", "Un calcul est déjà en cours. Veuillez patienter.")
                    return
                
                # Détecter les types de capteurs présents
                sf_cols = [col for col in self.data.columns if col.startswith('SF_')]
                tc_cols = [col for col in self.data.columns if col.startswith('TC_')]
                
                if not sf_cols and not tc_cols:
                    QMessageBox.warning(self, "Attention", "Aucune colonne SF_ ou TC_ n'a été trouvée dans les données.")
                    return
                
                # Configuration automatique optimale
                data_size = len(self.data)
                optimal_processes = calculations.get_optimal_process_count(data_size)
                
                # Déterminer automatiquement s'il faut utiliser le calcul parallèle
                if data_size < 5000:
                    use_parallel = False
                    n_processes = 1
                    calculation_mode = "séquentiel"
                elif data_size < 20000:
                    use_parallel = True
                    n_processes = optimal_processes
                    calculation_mode = "parallèle optimisé"
                else:
                    use_parallel = True
                    n_processes = optimal_processes
                    calculation_mode = "parallèle maximal"
                
                # Mettre à jour l'affichage du nombre de processus
                self.tm_processes_display.setText(f"Processus utilisés : {n_processes}")
                
                # Log de la configuration automatique
                self._log(f"Configuration automatique Tslope : {data_size:,} lignes → {calculation_mode} ({n_processes} processus)")
                
                # Désactiver le bouton et afficher la progression
                self.tm_btn.setEnabled(False)
                self.tm_btn.setText("Calcul en cours...")
                self.tm_progress_bar.setVisible(True)
                self.tm_progress_bar.setValue(0)
                self.tm_status_label.setVisible(True)
                self.tm_status_label.setText("Préparation du calcul...")
                
                # Créer et configurer le worker thread
                self.tslope_worker = tslope_worker.TslopeCalculationWorker(
                    self.data, sf_cols, tc_cols, use_parallel, n_processes, calculation_mode
                )
                
                # Connecter les signaux
                self.tslope_worker.calculation_completed.connect(self._on_tslope_calculation_completed_for_tm)
                self.tslope_worker.error_occurred.connect(self._on_tslope_calculation_error)
                self.tslope_worker.progress_updated.connect(self._on_tslope_progress_updated)
                self.tslope_worker.progress_value.connect(self._on_tslope_progress_value)
                
                # Démarrer le calcul en arrière-plan
                self.tslope_worker.start()
                return
            
            # Maintenant on a forcément T600 disponible
            t600_data = self.results['t600']
            
            # Configuration automatique du parallélisme
            data_size = len(self.data)
            optimal_processes = calculations.get_optimal_process_count(data_size)
            
            # Déterminer automatiquement s'il faut utiliser le calcul parallèle
            if data_size < 5000:
                use_parallel = False
                n_processes = 1
            else:
                use_parallel = True
                n_processes = optimal_processes
            
            # Mettre à jour l'affichage du nombre de processus
            self.tm_processes_display.setText(f"Processus utilisés : {n_processes}")
            
            # Log de la configuration automatique
            self._log(f"Configuration automatique Tm : {data_size:,} lignes → {'parallèle' if use_parallel else 'séquentiel'} ({n_processes} processus)")
            
            # Désactiver le bouton et afficher la progression
            self.tm_btn.setEnabled(False)
            self.tm_btn.setText("Calcul en cours...")
            self.tm_progress_bar.setVisible(True)
            self.tm_progress_bar.setValue(0)
            self.tm_status_label.setVisible(True)
            self.tm_status_label.setText("Préparation du calcul Tm...")
            
            # Préparer les paramètres selon la méthode
            method = self.tm_method_combo.currentText()
            params = {}
            
            if method == "Par défaut (20h-8h)":
                params['nb_max_points'] = 1 if self.nb_max_points_combo.currentText() == "1 point maximal" else 3
            elif method == "Fenêtre glissante":
                params['window_size'] = self.window_hours_spin.value()
            elif method == "Pré-aube":
                params['start_hour'] = self.start_hour_spin.value()
                params['end_hour'] = self.end_hour_spin.value()
            elif method == "Double régression":
                params['vpd_threshold'] = self.vpd_threshold_spin.value()
                params['min_points'] = self.min_points_spin.value()
                params['smooth'] = 'median' if (hasattr(self, 'tm_smooth_combo') and self.tm_smooth_combo.currentText().startswith('Méd')) else 'mean'
            
            # Créer et configurer le worker thread
            self.tm_worker = tm_workers.TmCalculationWorker(
                t600_data, method, params, use_parallel, n_processes
            )
            
            # Connecter les signaux
            self.tm_worker.calculation_completed.connect(self._on_tm_calculation_completed)
            self.tm_worker.error_occurred.connect(self._on_tm_calculation_error)
            self.tm_worker.progress_updated.connect(self._on_tm_progress_updated)
            self.tm_worker.progress_value.connect(self._on_tm_progress_value)
            
            # Démarrer le calcul en arrière-plan
            self.tm_worker.start()
            
        except Exception as e:
            self._log(f"Erreur Tm: {str(e)}")
            QMessageBox.critical(self, "Erreur", f"Erreur lors du démarrage du calcul Tm : {str(e)}")
    
    def _on_tm_calculation_completed(self, result, message):
        """Appelé quand le calcul Tm est terminé avec succès"""
        try:
            # Mise à jour des résultats
            self._update_calculation_table(result, self.tm_table)
            self.results['tm'] = result
            
            # Mettre à jour le sélecteur de sources de données
            self._update_data_source_selector()
            
            # Mettre à jour la liste des résultats disponibles
            self._update_available_results()
            
            # Réactiver l'interface
            self.tm_btn.setEnabled(True)
            self.tm_btn.setText("Calculer Tm")
            self.tm_progress_bar.setVisible(False)
            self.tm_status_label.setVisible(False)
            
            # Log du succès sans popup
            self._log(f"Tm: terminé ({len(result)} lignes)")
            
        except Exception as e:
            self._log(f"Erreur lors de la finalisation du calcul Tm: {str(e)}")
            QMessageBox.critical(self, "Erreur", f"Erreur lors de la finalisation du calcul Tm: {str(e)}")
    
    def _on_tm_calculation_error(self, error_message):
        """Appelé quand une erreur survient pendant le calcul Tm"""
        self._log(f"Erreur Tm: {error_message}")
        
        # Réactiver l'interface
        self.tm_btn.setEnabled(True)
        self.tm_btn.setText("Calculer Tm")
        self.tm_progress_bar.setVisible(False)
        self.tm_status_label.setVisible(False)
        
        QMessageBox.critical(self, "Erreur", f"Erreur lors du calcul de Tm: {error_message}")
    
    def _on_tm_progress_updated(self, message):
        """Met à jour le message de statut du calcul Tm"""
        self.tm_status_label.setText(message)
    
    def _on_tm_progress_value(self, value):
        """Met à jour la barre de progression du calcul Tm"""
        self.tm_progress_bar.setValue(value)
    
    def _on_tslope_calculation_completed_for_tm(self, result, message):
        """Appelé quand le calcul Tslope est terminé avec succès et qu'on doit continuer avec la chaîne pour Tm"""
        try:
            # Mise à jour des résultats Tslope
            self._update_calculation_table(result, self.tslope_table)
            self.results['tslope'] = result
            
            # Mettre à jour le sélecteur de sources de données
            self._update_data_source_selector()
            
            # Mettre à jour la liste des résultats disponibles
            self._update_available_results()
            
            # Calculer les statistiques pour l'affichage
            tslope_cols = [col for col in result.columns if col.startswith('Tslope_')]
            data_size = len(self.data)
            method_str = "parallèle" if hasattr(self, 'tslope_worker') and self.tslope_worker.use_parallel else "séquentiel"
            
            # Réactiver l'interface Tslope
            self.tslope_btn.setEnabled(True)
            self.tslope_btn.setText("Calculer Tslope")
            self.tslope_progress_bar.setVisible(False)
            self.tslope_status_label.setVisible(False)
            
            # Log du succès
            self._log(f"Tslope: terminé ({method_str}), colonnes={len(tslope_cols)}, lignes={data_size:,} - Lancement automatique de la chaîne pour Tm")
            
            # Maintenant lancer automatiquement la chaîne complète pour Tm
            self._calculate_full_chain_for_tm()
            
        except Exception as e:
            self._log(f"Erreur lors de la finalisation du calcul Tslope pour Tm: {str(e)}")
            QMessageBox.critical(self, "Erreur", f"Erreur lors de la finalisation du calcul Tslope pour Tm: {str(e)}")
    
    def _calculate_full_chain_for_tm(self):
        """Lance la chaîne complète de calculs pour Tm"""
        try:
            # Configuration automatique des paramètres de parallélisme
            pattern = self._get_timestamp_pattern()
            data_size = len(self.data)
            optimal_processes = calculations.get_optimal_process_count(data_size)
            
            # Configuration automatique pour tous les calculs
            use_parallel_tslope = True  # Tslope utilise toujours le parallélisme automatique
            n_processes_tslope = optimal_processes
            
            # Configuration automatique pour baseline
            if data_size < 5000:
                use_parallel_baseline = False
                n_processes_baseline = 1
            else:
                use_parallel_baseline = True
                n_processes_baseline = optimal_processes
            
            # Configuration automatique pour delta
            if data_size < 5000:
                use_parallel_delta = False
                n_processes_delta = 1
            else:
                use_parallel_delta = True
                n_processes_delta = optimal_processes
            
            # Configuration automatique pour t600
            if data_size < 5000:
                use_parallel_t600 = False
                n_processes_t600 = 1
            else:
                use_parallel_t600 = True
                n_processes_t600 = optimal_processes
            
            # Configuration automatique pour tm
            if data_size < 5000:
                use_parallel_tm = False
                n_processes_tm = 1
            else:
                use_parallel_tm = True
                n_processes_tm = optimal_processes
            
            # Créer et configurer le worker thread pour la chaîne complète
            self.tm_worker = tm_workers.FullTmCalculationWorker(
                self.data, pattern, use_parallel_tslope, n_processes_tslope,
                use_parallel_baseline, n_processes_baseline, use_parallel_delta, n_processes_delta,
                use_parallel_t600, n_processes_t600, use_parallel_tm, n_processes_tm
            )
            
            # Connecter les signaux
            self.tm_worker.calculation_completed.connect(self._on_tm_full_calculation_completed)
            self.tm_worker.error_occurred.connect(self._on_tm_calculation_error)
            self.tm_worker.progress_updated.connect(self._on_tm_progress_updated)
            self.tm_worker.progress_value.connect(self._on_tm_progress_value)
            
            # Démarrer le calcul en arrière-plan
            self.tm_worker.start()
            
        except Exception as e:
            self._log(f"Erreur lors du lancement de la chaîne complète pour Tm: {str(e)}")
            QMessageBox.critical(self, "Erreur", f"Erreur lors du lancement de la chaîne complète pour Tm: {str(e)}")
    
    def _on_tm_full_calculation_completed(self, results, message):
        """Appelé quand la chaîne complète de calculs pour Tm est terminée avec succès"""
        try:
            # Mise à jour de tous les résultats
            if 'tslope' in results:
                self._update_calculation_table(results['tslope'], self.tslope_table)
                self.results['tslope'] = results['tslope']
            if 'baseline' in results:
                self._update_calculation_table(results['baseline'], self.baseline_table)
                self.results['baseline'] = results['baseline']
            if 'delta_t' in results:
                self._update_calculation_table(results['delta_t'], self.delta_table)
                self.results['delta_t'] = results['delta_t']
            if 't600' in results:
                self._update_calculation_table(results['t600'], self.t600_table)
                self.results['t600'] = results['t600']
            if 'tm' in results:
                self._update_calculation_table(results['tm'], self.tm_table)
                self.results['tm'] = results['tm']
            
            # Mettre à jour le sélecteur de sources de données
            self._update_data_source_selector()
            
            # Mettre à jour la liste des résultats disponibles
            self._update_available_results()
            
            # Réactiver l'interface
            self.tm_btn.setEnabled(True)
            self.tm_btn.setText("Calculer Tm")
            self.tm_progress_bar.setVisible(False)
            self.tm_status_label.setVisible(False)
            
            # Log du succès sans popup
            self._log("Tm calculé avec succès (chaîne complète)")
            
        except Exception as e:
            self._log(f"Erreur lors de la finalisation de la chaîne de calculs Tm: {str(e)}")
            QMessageBox.critical(self, "Erreur", f"Erreur lors de la finalisation de la chaîne de calculs Tm: {str(e)}")
        
    def _create_stm_tab(self):
        """Crée le sous-onglet pour le calcul de sTm"""
        tab = QWidget()
        layout = QVBoxLayout()
        
        # Information sur le calcul
        info_label = QLabel("Le calcul de sTm ((Tm aujourd'hui - Tm hier) / 24) sera effectué automatiquement et les valeurs seront remplies entre 8h et 20h.")
        info_label.setWordWrap(True)
        layout.addWidget(info_label)
        
        # Affichage du nombre de processus utilisés (automatique)
        self.stm_processes_display = QLabel("Processus utilisés : Calcul automatique")
        self.stm_processes_display.setStyleSheet("font-weight: bold; color: #2E8B57;")
        layout.addWidget(self.stm_processes_display)
        
        # Bouton de calcul
        self.stm_btn = QPushButton("Calculer sTm")
        self.stm_btn.clicked.connect(self._calculate_stm)
        
        # Indicateurs de progression
        self.stm_progress_bar = QProgressBar()
        self.stm_progress_bar.setVisible(False)
        self.stm_status_label = QLabel()
        self.stm_status_label.setVisible(False)
        
        layout.addWidget(self.stm_btn)
        layout.addWidget(self.stm_progress_bar)
        layout.addWidget(self.stm_status_label)

        # Import/Export
        stm_io = QHBoxLayout()
        stm_import = QPushButton("Importer…")
        stm_export = QPushButton("Exporter…")
        stm_import.clicked.connect(lambda: self._import_result('stm', self.stm_table))
        stm_export.clicked.connect(lambda: self._export_result('stm'))
        stm_io.addWidget(stm_import)
        stm_io.addWidget(stm_export)
        stm_io.addStretch()
        layout.addLayout(stm_io)
        
        # Tableau des résultats
        self.stm_table = QTableWidget()
        self.stm_table.setMinimumHeight(400)
        self._configure_table_resizing(self.stm_table)
        layout.addWidget(self.stm_table)
        
        tab.setLayout(layout)
        return tab
        
    def _create_tmi_tab(self):
        """Crée le sous-onglet pour le calcul de Tmi"""
        tab = QWidget()
        layout = QVBoxLayout()
        
        # Information sur le calcul
        info_label = QLabel("Le calcul de Tmi (Tm interpolé) utilise :\n"
                          "- Entre 20h et 8h : la valeur Tm\n"
                          "- Entre 8h30 et 19h30 : Tmi précédent (8h) + valeur sTm")
        info_label.setWordWrap(True)
        layout.addWidget(info_label)
        
        # Affichage du nombre de processus utilisés (automatique)
        self.tmi_processes_display = QLabel("Processus utilisés : Calcul automatique")
        self.tmi_processes_display.setStyleSheet("font-weight: bold; color: #2E8B57;")
        layout.addWidget(self.tmi_processes_display)
        
        # Bouton pour calculer Tmi
        self.tmi_btn = QPushButton("Calculer Tmi")
        self.tmi_btn.clicked.connect(self._calculate_tmi)
        
        # Indicateurs de progression
        self.tmi_progress_bar = QProgressBar()
        self.tmi_progress_bar.setVisible(False)
        self.tmi_status_label = QLabel()
        self.tmi_status_label.setVisible(False)
        
        layout.addWidget(self.tmi_btn)
        layout.addWidget(self.tmi_progress_bar)
        layout.addWidget(self.tmi_status_label)

        # Import/Export
        tmi_io = QHBoxLayout()
        tmi_import = QPushButton("Importer…")
        tmi_export = QPushButton("Exporter…")
        tmi_import.clicked.connect(lambda: self._import_result('tmi', self.tmi_table))
        tmi_export.clicked.connect(lambda: self._export_result('tmi'))
        tmi_io.addWidget(tmi_import)
        tmi_io.addWidget(tmi_export)
        tmi_io.addStretch()
        layout.addLayout(tmi_io)
        
        # Tableau des résultats
        self.tmi_table = QTableWidget()
        self.tmi_table.setMinimumHeight(400)
        self._configure_table_resizing(self.tmi_table)
        layout.addWidget(self.tmi_table)
        
        tab.setLayout(layout)
        return tab
        
    def _create_sap_flow_tab(self):
        """Crée l'onglet pour le calcul du flux de sève avec deux panneaux"""
        # Widget principal et layout global
        main_widget = QWidget()
        main_layout = QVBoxLayout(main_widget)
        
        # Création d'un widget de défilement (scroll area)
        scroll_area = QScrollArea()
        scroll_area.setWidgetResizable(True)
        
        # Widget conteneur pour le contenu défilable
        scroll_content = QWidget()
        scroll_layout = QVBoxLayout(scroll_content)
        
        # Layout horizontal pour contenir les deux panneaux
        panels_layout = QHBoxLayout()
        
        # Création du premier panneau (à gauche)
        left_panel = QVBoxLayout()
        left_panel_widget = QWidget()
        
        # Groupe pour les paramètres de la formule (panneau gauche)
        left_formula_group = QGroupBox("Paramètres de la formule (Scénario 1)")
        left_formula_layout = QVBoxLayout()
        
        # Information sur la formule
        left_formula_label = QLabel("Le calcul du flux de sève est effectué selon la formule : Js = α * K^β")
        left_formula_label.setWordWrap(True)
        left_formula_layout.addWidget(left_formula_label)
        
        # Layout pour les paramètres
        left_params_layout = QHBoxLayout()
        
        # Alpha (panneau gauche)
        left_alpha_layout = QHBoxLayout()
        self.alpha_value = QDoubleSpinBox()
        self.alpha_value.setRange(0.01, 100.0)
        self.alpha_value.setValue(12.95)
        self.alpha_value.setDecimals(2)
        self.alpha_value.setSingleStep(0.01)
        left_alpha_layout.addWidget(QLabel("α (alpha):"))
        left_alpha_layout.addWidget(self.alpha_value)
        left_params_layout.addLayout(left_alpha_layout)
        
        # Beta (panneau gauche)
        left_beta_layout = QHBoxLayout()
        self.beta_value = QDoubleSpinBox()
        self.beta_value.setRange(0.01, 10.0)
        self.beta_value.setValue(1.0)
        self.beta_value.setDecimals(2)
        self.beta_value.setSingleStep(0.01)
        left_beta_layout.addWidget(QLabel("β (beta):"))
        left_beta_layout.addWidget(self.beta_value)
        left_params_layout.addLayout(left_beta_layout)
        
        left_formula_layout.addLayout(left_params_layout)
        left_formula_group.setLayout(left_formula_layout)
        left_panel.addWidget(left_formula_group)
        
        # Layout pour les boutons (panneau gauche)
        left_button_layout = QHBoxLayout()
        
        # Bouton de calcul (panneau gauche)
        left_calculate_button = QPushButton("Calculer le flux de sève")
        left_calculate_button.clicked.connect(lambda: self._calculate_sap_flow(panel=1))
        left_button_layout.addWidget(left_calculate_button)
        
        # Bouton d'exportation (panneau gauche)
        left_export_button = QPushButton("Exporter les résultats")
        left_export_button.clicked.connect(lambda: self._export_sap_flow(panel=1))
        left_button_layout.addWidget(left_export_button)
        
        left_panel.addLayout(left_button_layout)
        
        # Groupe pour la visualisation (panneau gauche)
        left_plot_group = QGroupBox("Visualisation du flux de sève (Scénario 1)")
        left_plot_layout = QVBoxLayout()
        
        # Sélection des colonnes à afficher (panneau gauche)
        left_select_layout = QHBoxLayout()
        self.sap_flow_plot_cols_list = QListWidget()
        self.sap_flow_plot_cols_list.setSelectionMode(QAbstractItemView.MultiSelection)
        self.sap_flow_plot_cols_list.setMaximumHeight(100)
        left_select_layout.addWidget(QLabel("Colonnes à afficher:"))
        left_select_layout.addWidget(self.sap_flow_plot_cols_list)
        left_plot_layout.addLayout(left_select_layout)
        
        # Contrôles de la période (panneau gauche)
        left_time_layout = QHBoxLayout()
        self.sap_flow_date_start = QDateTimeEdit()
        self.sap_flow_date_start.setCalendarPopup(True)
        self.sap_flow_date_end = QDateTimeEdit()
        self.sap_flow_date_end.setCalendarPopup(True)
        self.sap_flow_date_start.setDisplayFormat("dd/MM/yyyy HH:mm")
        self.sap_flow_date_end.setDisplayFormat("dd/MM/yyyy HH:mm")
        left_time_layout.addWidget(QLabel("Début:"))
        left_time_layout.addWidget(self.sap_flow_date_start)
        left_time_layout.addWidget(QLabel("Fin:"))
        left_time_layout.addWidget(self.sap_flow_date_end)
        left_plot_layout.addLayout(left_time_layout)
        
        # Bouton pour mettre à jour le graphique (panneau gauche)
        left_update_btn = QPushButton("Mettre à jour le graphique")
        left_update_btn.clicked.connect(lambda: self._update_sap_flow_plot(panel=1))
        left_plot_layout.addWidget(left_update_btn)
        
        # Widget pour le graphique (panneau gauche)
        self.sap_flow_plot_widget = pg.PlotWidget()
        self.sap_flow_plot_widget.setBackground('w')
        self.sap_flow_plot_widget.setMinimumHeight(250)
        self.sap_flow_plot_widget.showGrid(x=True, y=True)
        left_plot_layout.addWidget(self.sap_flow_plot_widget)
        
        # Box plot (panneau gauche)
        left_boxplot_title = QLabel("Box Plot")
        left_boxplot_title.setAlignment(Qt.AlignCenter)
        left_plot_layout.addWidget(left_boxplot_title)
        
        self.sap_flow_boxplot_widget = pg.PlotWidget()
        self.sap_flow_boxplot_widget.setBackground('w')
        self.sap_flow_boxplot_widget.setMinimumHeight(280)
        self.sap_flow_boxplot_widget.setMaximumHeight(360)
        self.sap_flow_boxplot_widget.showGrid(y=True)
        left_plot_layout.addWidget(self.sap_flow_boxplot_widget)
        
        # Contrôles box plot (gauche)
        left_box_controls = QHBoxLayout()
        self.sap_flow_grid_checkbox = QCheckBox("Afficher la grille")
        self.sap_flow_grid_checkbox.setChecked(True)
        self.sap_flow_grid_checkbox.stateChanged.connect(lambda _: self._update_sap_flow_plot(panel=1))
        left_legend = QLabel("Légende: Boîte=Q1–Q3  |  Ligne = médiane  |  Moustaches = 1.5×IQR")
        left_legend.setStyleSheet("color:#666; font-size:11px;")
        left_box_controls.addWidget(self.sap_flow_grid_checkbox)
        left_box_controls.addStretch()
        left_box_controls.addWidget(left_legend)
        left_plot_layout.addLayout(left_box_controls)
        
        # Statistiques (panneau gauche)
        left_stats_title = QLabel("Statistiques")
        left_stats_title.setAlignment(Qt.AlignCenter)
        left_plot_layout.addWidget(left_stats_title)
        
        self.sap_flow_stats_table = QTableWidget()
        self.sap_flow_stats_table.setMinimumHeight(250)
        self.sap_flow_stats_table.setMaximumHeight(300)
        self._configure_table_resizing(self.sap_flow_stats_table)
        left_plot_layout.addWidget(self.sap_flow_stats_table)
        
        left_plot_group.setLayout(left_plot_layout)
        left_panel.addWidget(left_plot_group)
        
        # Tableau des résultats (panneau gauche)
        left_table_group = QGroupBox("Résultats (Scénario 1)")
        left_table_layout = QVBoxLayout()
        self.sap_flow_table = QTableWidget()
        self.sap_flow_table.setMinimumHeight(200)
        self._configure_table_resizing(self.sap_flow_table)
        left_table_layout.addWidget(self.sap_flow_table)
        left_table_group.setLayout(left_table_layout)
        left_panel.addWidget(left_table_group)
        
        left_panel_widget.setLayout(left_panel)
        
        # Création du deuxième panneau (à droite)
        right_panel = QVBoxLayout()
        right_panel_widget = QWidget()
        
        # Groupe pour les paramètres de la formule (panneau droit)
        right_formula_group = QGroupBox("Paramètres de la formule (Scénario 2)")
        right_formula_layout = QVBoxLayout()
        
        # Information sur la formule
        right_formula_label = QLabel("Le calcul du flux de sève est effectué selon la formule : Js = α * K^β")
        right_formula_label.setWordWrap(True)
        right_formula_layout.addWidget(right_formula_label)
        
        # Layout pour les paramètres
        right_params_layout = QHBoxLayout()
        
        # Alpha (panneau droit)
        right_alpha_layout = QHBoxLayout()
        self.alpha_value_2 = QDoubleSpinBox()
        self.alpha_value_2.setRange(0.01, 100.0)
        self.alpha_value_2.setValue(12.95)
        self.alpha_value_2.setDecimals(2)
        self.alpha_value_2.setSingleStep(0.01)
        right_alpha_layout.addWidget(QLabel("α (alpha):"))
        right_alpha_layout.addWidget(self.alpha_value_2)
        right_params_layout.addLayout(right_alpha_layout)
        
        # Beta (panneau droit)
        right_beta_layout = QHBoxLayout()
        self.beta_value_2 = QDoubleSpinBox()
        self.beta_value_2.setRange(0.01, 10.0)
        self.beta_value_2.setValue(1.0)
        self.beta_value_2.setDecimals(2)
        self.beta_value_2.setSingleStep(0.01)
        right_beta_layout.addWidget(QLabel("β (beta):"))
        right_beta_layout.addWidget(self.beta_value_2)
        right_params_layout.addLayout(right_beta_layout)
        
        right_formula_layout.addLayout(right_params_layout)
        right_formula_group.setLayout(right_formula_layout)
        right_panel.addWidget(right_formula_group)
        
        # Layout pour les boutons (panneau droit)
        right_button_layout = QHBoxLayout()
        
        # Bouton de calcul (panneau droit)
        right_calculate_button = QPushButton("Calculer le flux de sève")
        right_calculate_button.clicked.connect(lambda: self._calculate_sap_flow(panel=2))
        right_button_layout.addWidget(right_calculate_button)
        
        # Bouton d'exportation (panneau droit)
        right_export_button = QPushButton("Exporter les résultats")
        right_export_button.clicked.connect(lambda: self._export_sap_flow(panel=2))
        right_button_layout.addWidget(right_export_button)
        
        right_panel.addLayout(right_button_layout)
        
        # Groupe pour la visualisation (panneau droit)
        right_plot_group = QGroupBox("Visualisation du flux de sève (Scénario 2)")
        right_plot_layout = QVBoxLayout()
        
        # Sélection des colonnes à afficher (panneau droit)
        right_select_layout = QHBoxLayout()
        self.sap_flow_plot_cols_list_2 = QListWidget()
        self.sap_flow_plot_cols_list_2.setSelectionMode(QAbstractItemView.MultiSelection)
        self.sap_flow_plot_cols_list_2.setMaximumHeight(100)
        right_select_layout.addWidget(QLabel("Colonnes à afficher:"))
        right_select_layout.addWidget(self.sap_flow_plot_cols_list_2)
        right_plot_layout.addLayout(right_select_layout)
        
        # Contrôles de la période (panneau droit)
        right_time_layout = QHBoxLayout()
        self.sap_flow_date_start_2 = QDateTimeEdit()
        self.sap_flow_date_start_2.setCalendarPopup(True)
        self.sap_flow_date_end_2 = QDateTimeEdit()
        self.sap_flow_date_end_2.setCalendarPopup(True)
        self.sap_flow_date_start_2.setDisplayFormat("dd/MM/yyyy HH:mm")
        self.sap_flow_date_end_2.setDisplayFormat("dd/MM/yyyy HH:mm")
        right_time_layout.addWidget(QLabel("Début:"))
        right_time_layout.addWidget(self.sap_flow_date_start_2)
        right_time_layout.addWidget(QLabel("Fin:"))
        right_time_layout.addWidget(self.sap_flow_date_end_2)
        right_plot_layout.addLayout(right_time_layout)
        
        # Bouton pour mettre à jour le graphique (panneau droit)
        right_update_btn = QPushButton("Mettre à jour le graphique")
        right_update_btn.clicked.connect(lambda: self._update_sap_flow_plot(panel=2))
        right_plot_layout.addWidget(right_update_btn)
        
        # Widget pour le graphique (panneau droit)
        self.sap_flow_plot_widget_2 = pg.PlotWidget()
        self.sap_flow_plot_widget_2.setBackground('w')
        self.sap_flow_plot_widget_2.setMinimumHeight(250)
        self.sap_flow_plot_widget_2.showGrid(x=True, y=True)
        right_plot_layout.addWidget(self.sap_flow_plot_widget_2)
        
        # Box plot (panneau droit)
        right_boxplot_title = QLabel("Box Plot")
        right_boxplot_title.setAlignment(Qt.AlignCenter)
        right_plot_layout.addWidget(right_boxplot_title)
        
        self.sap_flow_boxplot_widget_2 = pg.PlotWidget()
        self.sap_flow_boxplot_widget_2.setBackground('w')
        self.sap_flow_boxplot_widget_2.setMinimumHeight(280)
        self.sap_flow_boxplot_widget_2.setMaximumHeight(360)
        self.sap_flow_boxplot_widget_2.showGrid(y=True)
        right_plot_layout.addWidget(self.sap_flow_boxplot_widget_2)
        
        # Contrôles box plot (droit)
        right_box_controls = QHBoxLayout()
        self.sap_flow_grid_checkbox_2 = QCheckBox("Afficher la grille")
        self.sap_flow_grid_checkbox_2.setChecked(True)
        self.sap_flow_grid_checkbox_2.stateChanged.connect(lambda _: self._update_sap_flow_plot(panel=2))
        right_legend = QLabel("Légende: Boîte=Q1–Q3  |  Ligne = médiane  |  Moustaches = 1.5×IQR")
        right_legend.setStyleSheet("color:#666; font-size:11px;")
        right_box_controls.addWidget(self.sap_flow_grid_checkbox_2)
        right_box_controls.addStretch()
        right_box_controls.addWidget(right_legend)
        right_plot_layout.addLayout(right_box_controls)
        
        # Statistiques (panneau droit)
        right_stats_title = QLabel("Statistiques")
        right_stats_title.setAlignment(Qt.AlignCenter)
        right_plot_layout.addWidget(right_stats_title)
        
        self.sap_flow_stats_table_2 = QTableWidget()
        self.sap_flow_stats_table_2.setMinimumHeight(250)
        self.sap_flow_stats_table_2.setMaximumHeight(300)
        self._configure_table_resizing(self.sap_flow_stats_table_2)
        right_plot_layout.addWidget(self.sap_flow_stats_table_2)
        
        right_plot_group.setLayout(right_plot_layout)
        right_panel.addWidget(right_plot_group)
        
        # Tableau des résultats (panneau droit)
        right_table_group = QGroupBox("Résultats (Scénario 2)")
        right_table_layout = QVBoxLayout()
        self.sap_flow_table_2 = QTableWidget()
        self.sap_flow_table_2.setMinimumHeight(200)
        self._configure_table_resizing(self.sap_flow_table_2)
        right_table_layout.addWidget(self.sap_flow_table_2)
        right_table_group.setLayout(right_table_layout)
        right_panel.addWidget(right_table_group)
        
        right_panel_widget.setLayout(right_panel)
        
        # Ajout des deux panneaux au layout horizontal principal
        panels_layout.addWidget(left_panel_widget)
        panels_layout.addWidget(right_panel_widget)
        
        # Ajout du layout des panneaux au layout du contenu défilable
        scroll_layout.addLayout(panels_layout)
        
        # Configuration de la zone de défilement
        scroll_content.setLayout(scroll_layout)
        scroll_area.setWidget(scroll_content)
        
        # Ajout de la zone de défilement au layout principal
        main_layout.addWidget(scroll_area)
        
        # Application du layout principal
        self.sap_flow_tab.setLayout(main_layout)
        
        # Stockage des résultats pour les deux panneaux
        if 'sap_flow_1' not in self.results:
            self.results['sap_flow_1'] = None
        if 'sap_flow_2' not in self.results:
            self.results['sap_flow_2'] = None

    def _update_sap_flow_plot(self, panel=1):
        """Met à jour le graphique du flux de sève pour le panneau spécifié"""
        # Déterminer quels widgets et données utiliser en fonction du panneau
        if panel == 1:
            plot_widget = self.sap_flow_plot_widget
            plot_cols_list = self.sap_flow_plot_cols_list
            date_start = self.sap_flow_date_start
            date_end = self.sap_flow_date_end
            result_key = 'sap_flow_1'
            boxplot_widget = self.sap_flow_boxplot_widget
            stats_table = self.sap_flow_stats_table
        else:  # panel == 2
            plot_widget = self.sap_flow_plot_widget_2
            plot_cols_list = self.sap_flow_plot_cols_list_2
            date_start = self.sap_flow_date_start_2
            date_end = self.sap_flow_date_end_2
            result_key = 'sap_flow_2'
            boxplot_widget = self.sap_flow_boxplot_widget_2
            stats_table = self.sap_flow_stats_table_2
        
        if self.results[result_key] is None:
            QMessageBox.warning(self, "Attention", f"Aucune donnée de flux de sève à afficher pour le scénario {panel}")
            return
            
        try:
            # Effacer les graphiques précédents
            plot_widget.clear()
            boxplot_widget.clear()
            
            # Grille selon panneau
            if panel == 1 and hasattr(self, 'sap_flow_grid_checkbox'):
                boxplot_widget.showGrid(y=self.sap_flow_grid_checkbox.isChecked())
            elif panel == 2 and hasattr(self, 'sap_flow_grid_checkbox_2'):
                boxplot_widget.showGrid(y=self.sap_flow_grid_checkbox_2.isChecked())
            
            # Récupérer les colonnes sélectionnées
            selected_cols = [item.text() for item in plot_cols_list.selectedItems()]
            if not selected_cols:
                return
                
            # Récupérer la période sélectionnée
            start_date = date_start.dateTime().toPyDateTime()
            end_date = date_end.dateTime().toPyDateTime()
            
            # Filtrer les données selon la période
            mask = (self.results[result_key]['TIMESTAMP'] >= start_date) & \
                  (self.results[result_key]['TIMESTAMP'] <= end_date)
            filtered_data = self.results[result_key][mask]
            
            # Créer une palette de couleurs
            colors = ['b', 'r', 'g', 'c', 'm', 'y', 'k']
            
            # Tracer chaque colonne sélectionnée dans le graphique principal
            for i, col in enumerate(selected_cols):
                if col in filtered_data.columns and col != 'TIMESTAMP':
                    # Convertir les timestamps en nombres pour le tracé
                    x = [ts.timestamp() for ts in filtered_data['TIMESTAMP']]
                    y = filtered_data[col].values
                    
                    # Tracer la courbe
                    color = colors[i % len(colors)]
                    plot_widget.plot(x, y, pen=color, name=col)
            
            # Configurer l'axe X pour afficher les dates
            axis = pg.DateAxisItem(orientation='bottom')
            plot_widget.setAxisItems({'bottom': axis})
            
            # Ajouter une légende
            plot_widget.addLegend()
            
            # Ajouter des étiquettes aux axes
            plot_widget.setLabel('left', 'Flux de sève')
            plot_widget.setLabel('bottom', "Date et heure")
            
            # Mise à jour du box plot
            self._update_boxplot(filtered_data, selected_cols, boxplot_widget, colors)
            
            # Mise à jour du tableau de statistiques
            self._update_stats_table(filtered_data, selected_cols, stats_table)
            
        except Exception as e:
            QMessageBox.critical(self, "Erreur", f"Erreur lors de la mise à jour du graphique : {str(e)}")
            import traceback
            print(traceback.format_exc())
    
    def _update_stats_table(self, data, columns, table):
        """Met à jour le tableau de statistiques avec les données filtrées"""
        # Vérifier que nous avons des données
        if data.empty or not columns:
            table.clear()
            table.setRowCount(0)
            table.setColumnCount(0)
            return
            
        # Statistiques à calculer
        stats_names = ["Moyenne", "Médiane", "Écart-type", "Min", "Max", "Q1 (25%)", "Q3 (75%)", "Valeurs valides", "% valides"]
        
        # Configurer le tableau
        table.clear()
        table.setRowCount(len(stats_names))
        table.setColumnCount(len(columns))
        
        # Définir les en-têtes
        table.setVerticalHeaderLabels(stats_names)
        table.setHorizontalHeaderLabels(columns)
        
        # Calculer et afficher les statistiques pour chaque colonne
        for col_idx, col in enumerate(columns):
            if col in data.columns and col != 'TIMESTAMP':
                # Extraire les données non-NA pour cette colonne
                col_data = data[col].dropna()
                total_count = len(data[col])
                valid_count = len(col_data)
                valid_percent = (valid_count / total_count * 100) if total_count > 0 else 0
                
                if valid_count > 0:
                    # Calculer les statistiques
                    mean = col_data.mean()
                    median = col_data.median()
                    std = col_data.std()
                    min_val = col_data.min()
                    max_val = col_data.max()
                    q1 = col_data.quantile(0.25)
                    q3 = col_data.quantile(0.75)
                    
                    # Définir les valeurs dans le tableau
                    stats_values = [
                        f"{mean:.4f}",
                        f"{median:.4f}",
                        f"{std:.4f}",
                        f"{min_val:.4f}",
                        f"{max_val:.4f}",
                        f"{q1:.4f}",
                        f"{q3:.4f}",
                        f"{valid_count}/{total_count}",
                        f"{valid_percent:.1f}%"
                    ]
                else:
                    stats_values = ["N/A"] * 7 + [f"0/{total_count}", "0.0%"]
                
                # Remplir la colonne du tableau
                for row_idx, value in enumerate(stats_values):
                    item = QTableWidgetItem(value)
                    table.setItem(row_idx, col_idx, item)
        
        # Ajuster les tailles des colonnes
        header = table.horizontalHeader()
        for i in range(len(columns)):
            header.setSectionResizeMode(i, QHeaderView.Stretch)
        
        # Ajuster les tailles des lignes
        header = table.verticalHeader()
        for i in range(len(stats_names)):
            header.setSectionResizeMode(i, QHeaderView.ResizeToContents)

    def _update_boxplot(self, data, columns, plot_widget, colors):
        """Met à jour le boxplot avec un design plus soigné et lisible"""
        plot_widget.clear()
        
        if data.empty or not columns:
            return
        
        # Paramètres de style
        box_width = 0.7
        spacing = 0.5
        jitter_frac = 0.12  # amplitude du jitter horizontal pour les points
        
        positions = []
        for i, col in enumerate(columns):
            if col not in data.columns or col == 'TIMESTAMP':
                continue
            values = pd.to_numeric(data[col], errors='coerce').dropna().values
            if len(values) == 0:
                continue
            
            pos = i * (box_width + spacing)
            positions.append((pos, col))
            
            # Statistiques
            q1, median, q3 = np.percentile(values, [25, 50, 75])
            iqr = q3 - q1
            whisker_low = max(values.min(), q1 - 1.5 * iqr)
            whisker_high = min(values.max(), q3 + 1.5 * iqr)
            mean_val = float(np.mean(values))
            
            # Couleur cohérente avec le reste de l'UI
            base_color = self._get_plot_color(col, i)
            if isinstance(base_color, QColor):
                r, g, b, _ = base_color.getRgb()
            else:
                # base_color est une chaîne hex
                r = int(base_color[1:3], 16); g = int(base_color[3:5], 16); b = int(base_color[5:7], 16)
            color_rgb = (r, g, b)
            
            box_pen = pg.mkPen(color=color_rgb, width=2)
            whisker_pen = pg.mkPen(color=color_rgb, width=1.5, style=Qt.DashLine)
            median_pen = pg.mkPen(color=(40, 40, 40), width=2.8)
            
            # Boîte (Q1-Q3) avec coins visuellement adoucis (simulé par un léger contour)
            box_x = [pos - box_width/2, pos + box_width/2, pos + box_width/2, pos - box_width/2, pos - box_width/2]
            box_y = [q1, q1, q3, q3, q1]
            box_item = pg.PlotCurveItem()
            brush = pg.mkBrush(r, g, b, 90)  # remplissage discret
            box_item.setData(box_x, box_y, pen=box_pen, brush=brush, fillLevel=None)
            plot_widget.addItem(box_item)
            
            # Médiane
            plot_widget.plot([pos - box_width/2, pos + box_width/2], [median, median], pen=median_pen)
            
            # Moustaches
            plot_widget.plot([pos, pos], [q1, whisker_low], pen=whisker_pen)
            plot_widget.plot([pos, pos], [q3, whisker_high], pen=whisker_pen)
            cap = box_width/3
            plot_widget.plot([pos - cap, pos + cap], [whisker_low, whisker_low], pen=box_pen)
            plot_widget.plot([pos - cap, pos + cap], [whisker_high, whisker_high], pen=box_pen)
            
            # (Pas de points individuels ni de marqueur de moyenne pour un rendu épuré)
        
        # Axe X et style
        plot_widget.setLabel('left', 'Flux de sève', **{'color': '#2c3e50', 'font-size': '11pt'})
        plot_widget.setLabel('bottom', 'Capteurs', **{'color': '#2c3e50', 'font-size': '10pt'})
        plot_widget.showGrid(x=False, y=True, alpha=0.15)
        
        if positions:
            x_vals = [p for p, _ in positions]
            labels = [c.replace('sap_flow_', '') for _, c in positions]
            ticks = [(x, lbl) for x, lbl in zip(x_vals, labels)]
            x_axis = plot_widget.getAxis('bottom')
            x_axis.setTicks([ticks])
            x_axis.setPen(pg.mkPen(color='#555', width=1))
            y_axis = plot_widget.getAxis('left')
            y_axis.setPen(pg.mkPen(color='#555', width=1))
            plot_widget.setXRange(min(x_vals) - box_width, max(x_vals) + box_width)
        
        plot_widget.enableAutoRange(axis='y')

    def _calculate_sap_flow(self, panel=1):
        """Calcule le flux de sève pour le panneau spécifié"""
        try:
            if self.data is None:
                QMessageBox.warning(self, "Attention", "Veuillez d'abord charger des données.")
                return
                
            if self.results['k'] is None:
                QMessageBox.warning(
                    self, 
                    "Attention", 
                    "Le calcul de k n'a pas encore été effectué.\n"
                    "Veuillez d'abord calculer k dans l'onglet correspondant."
                )
                return
                
            # Déterminer les widgets et résultats à utiliser en fonction du panneau
            if panel == 1:
                alpha_value = self.alpha_value
                beta_value = self.beta_value
                plot_cols_list = self.sap_flow_plot_cols_list
                date_start = self.sap_flow_date_start
                date_end = self.sap_flow_date_end
                sap_flow_table = self.sap_flow_table
                result_key = 'sap_flow_1'
                boxplot_widget = self.sap_flow_boxplot_widget
                stats_table = self.sap_flow_stats_table
            else:  # panel == 2
                alpha_value = self.alpha_value_2
                beta_value = self.beta_value_2
                plot_cols_list = self.sap_flow_plot_cols_list_2
                date_start = self.sap_flow_date_start_2
                date_end = self.sap_flow_date_end_2
                sap_flow_table = self.sap_flow_table_2
                result_key = 'sap_flow_2'
                boxplot_widget = self.sap_flow_boxplot_widget_2
                stats_table = self.sap_flow_stats_table_2
                
            # Récupérer les paramètres alpha et beta
            alpha = alpha_value.value()
            beta = beta_value.value()
                
            # Récupérer les données k avec le timestamp
            k_data = self.results['k'].copy()
            
            # Utiliser la fonction calculate_sapflow de calculations.py pour être cohérent
            result = calculations.calculate_sapflow(k_data, alpha=alpha, beta=beta)
            
            # Stocker les résultats dans le panneau correspondant
            self.results[result_key] = result
            
            # Mise à jour du tableau avec le timestamp
            self._update_calculation_table(result, sap_flow_table)
            
            # Mise à jour de la liste des colonnes pour le graphique
            plot_cols_list.clear()
            plot_cols = [col for col in result.columns if col.startswith('sap_flow_')]
            plot_cols_list.addItems(plot_cols)
            
            # Ne pas sélectionner automatiquement les colonnes (supprimer les lignes suivantes)
            # for i in range(plot_cols_list.count()):
            #     item = plot_cols_list.item(i)
            #     if item.text().startswith('sap_flow_'):
            #         item.setSelected(True)
            
            # Mise à jour des dates pour le graphique
            if 'TIMESTAMP' in result.columns:
                min_date = result['TIMESTAMP'].min()
                max_date = result['TIMESTAMP'].max()
                date_start.setDateTime(min_date)
                date_end.setDateTime(max_date)
            
            # Mise à jour du graphique, du box plot et du tableau de statistiques
            # Ne pas mettre à jour automatiquement pour éviter l'erreur quand aucune colonne n'est sélectionnée
            # self._update_sap_flow_plot(panel=panel)
            
            # Afficher un résumé des résultats
            sap_flow_cols = [col for col in result.columns if col.startswith('sap_flow_')]
            message = f"Calcul du flux de sève effectué pour {len(sap_flow_cols)} colonnes.\n"
            message += f"Paramètres utilisés: α = {alpha}, β = {beta}\n\n"
            
            # Ajouter des informations sur les valeurs manquantes
            for sap_flow_col in sap_flow_cols:
                nan_count = result[sap_flow_col].isna().sum()
                total_count = len(result[sap_flow_col])
                message += f"{sap_flow_col}: {total_count - nan_count}/{total_count} valeurs calculées\n"
            
            QMessageBox.information(
                self, 
                f"Résultats (Scénario {panel})", 
                message
            )
            
        except Exception as e:
            QMessageBox.critical(self, "Erreur", f"Erreur lors du calcul du flux de sève : {str(e)}")
            import traceback
            print(traceback.format_exc())

    def _refresh_model_columns(self):
        """Met à jour les listes de colonnes pour le modèle en fonction de la source sélectionnée."""
        current_source = self.model_data_source_combo.currentText()
        df_to_use = None
        if current_source == "Données brutes":
            df_to_use = self.data
        elif 't600' in self.results and self.results['t600'] is not None:
            df_to_use = self.results['t600']
        # else: data source might not be loaded yet, or T600 not calculated
        # _refresh_model_columns_with_data will handle df_to_use being None

        self._refresh_model_columns_with_data(df_to_use)
        
        # La logique ci-dessous est maintenant gérée dans _refresh_model_columns_with_data
        # et était la source de l'erreur car elle appliquait setItemData à QListWidget.
        # Il faut s'assurer que _refresh_model_columns_with_data fait tout le nécessaire.

        # if self.data is None:
        #     return
            
        # # Mise à jour de la colonne cible
        # self.target_cols_list.clear() # Changed from self.target_combo.clear()
        
        # # Identifier les différents types de colonnes
        # temp_cols = [col for col in self.data.columns if col.startswith('TC_') or col.startswith('SF_')]
        # t600_cols = [col for col in self.data.columns if col.startswith('T600_')]
        
        # # Ajouter les colonnes de température en premier
        # if temp_cols:
        #     # Correction : Appliquer aux QListWidgetItems, pas au QListWidget
        #     sep_item = QListWidgetItem("--- Colonnes de température ---")
        #     sep_item.setFlags(sep_item.flags() & ~Qt.ItemIsSelectable)
        #     sep_item.setForeground(Qt.gray)
        #     self.target_cols_list.addItem(sep_item)
        #     # self.target_cols_list.setItemData(0, None, Qt.UserRole)  # Erreur ici
        #     # self.target_cols_list.setItemData(0, Qt.gray, Qt.ForegroundRole)  # Erreur ici
        #     for col in temp_cols:
        #         self.target_cols_list.addItem(QListWidgetItem(col))
        
        # # Ajouter les colonnes T600 si disponibles
        # if t600_cols:
        #     sep_item_t600 = QListWidgetItem("--- Colonnes T600 calculées ---")
        #     sep_item_t600.setFlags(sep_item_t600.flags() & ~Qt.ItemIsSelectable)
        #     sep_item_t600.setForeground(Qt.blue)
        #     self.target_cols_list.addItem(sep_item_t600)
        #     # separator_index = self.target_cols_list.count() -1 # index of the added separator
        #     # item_t600_sep = self.target_cols_list.item(separator_index)
        #     # if item_t600_sep: # Check if item exists
        #         # item_t600_sep.setFlags(item_t600_sep.flags() & ~Qt.ItemIsSelectable)
        #         # item_t600_sep.setForeground(Qt.blue)
            
        #     for col in t600_cols:
        #         self.target_cols_list.addItem(QListWidgetItem(col))
        
        # # Si des éléments sont disponibles, sélectionner le premier non-séparateur
        # # This logic needs to be adapted for QListWidget (e.g. setCurrentItem)
        # # if self.target_cols_list.count() > 0:
        # #     for i in range(self.target_cols_list.count()):
        # #         item = self.target_cols_list.item(i)
        # #         if item and (item.flags() & Qt.ItemIsSelectable):
        # #             self.target_cols_list.setCurrentItem(item)
        # #             break
        
        # # Mise à jour des colonnes d'entrée
        # self.features_list.clear()
        
        # # Ajouter toutes les colonnes disponibles
        # all_cols = list(self.data.columns)
        
        # # Ajouter un élément de séparation pour les colonnes T600
        # if t600_cols:
        #     t600_separator_text = "--- Colonnes T600 calculées (pour Features) ---"
        #     all_cols_with_separators = []
            
        #     # Ajouter d'abord les colonnes non-T600
        #     non_t600_cols = [col for col in all_cols if not col.startswith('T600_')]
        #     all_cols_with_separators.extend(non_t600_cols)
            
        #     # Ajouter le séparateur puis les colonnes T600
        #     all_cols_with_separators.append(t600_separator_text)
        #     all_cols_with_separators.extend(t600_cols)
            
        #     # Ajouter les éléments à la liste
        #     for text in all_cols_with_separators:
        #         item = QListWidgetItem(text)
        #         if text == t600_separator_text:
        #             item.setFlags(item.flags() & ~Qt.ItemIsSelectable)
        #             item.setForeground(Qt.blue)  # Coloration en bleu
        #         self.features_list.addItem(item)
        # else:
        #     # S'il n'y a pas de colonnes T600, ajouter simplement toutes les colonnes
        #     for col in all_cols:
        #         self.features_list.addItem(QListWidgetItem(col))
        
        # # Mise à jour des dates
        # if 'TIMESTAMP' in self.data.columns:
        #     min_date = self.data['TIMESTAMP'].min()
        #     max_date = self.data['TIMESTAMP'].max()
        #     if hasattr(self, 'train_start') and hasattr(self, 'train_end'):
        #         self.train_start.setDateTime(min_date)
        #         self.train_end.setDateTime(max_date)

    def _refresh_plot_columns(self, df=None):
        """Met à jour la liste des colonnes disponibles pour le graphique"""
        # Si aucun dataframe n'est spécifié, utiliser self.data par défaut
        if df is None:
            df = self.data
            
        if df is None:
            return
            
        # Effacer la liste actuelle
        self.plot_cols_list.clear()
        
        # Identifier différents types de colonnes
        t600_cols = [col for col in df.columns if col.startswith('T600_')]
        sf_cols = [col for col in df.columns if col.startswith('SF_')]
        tc_cols = [col for col in df.columns if col.startswith('TC_')]
        
        # Toutes les colonnes numériques
        numeric_cols = df.select_dtypes(include=[np.number]).columns.tolist()
        
        # Si des colonnes T600 sont disponibles, organiser l'affichage
        if t600_cols:
            # Séparer les colonnes T600 des autres
            other_numeric_cols = [col for col in numeric_cols if not col.startswith('T600_')]
            
            # Ajouter d'abord les colonnes standards
            if other_numeric_cols:
                self.plot_cols_list.addItem("--- Colonnes standards ---")
                item = self.plot_cols_list.item(self.plot_cols_list.count() - 1)
                item.setFlags(item.flags() & ~Qt.ItemIsSelectable)
                item.setForeground(Qt.gray)
                
                self.plot_cols_list.addItems(other_numeric_cols)
            
            # Ajouter ensuite les colonnes T600
            self.plot_cols_list.addItem("--- Colonnes T600 calculées ---")
            item = self.plot_cols_list.item(self.plot_cols_list.count() - 1)
            item.setFlags(item.flags() & ~Qt.ItemIsSelectable)
            item.setForeground(Qt.blue)
            
            self.plot_cols_list.addItems(t600_cols)
            
            # Sélectionner automatiquement des colonnes utiles si disponibles
            if sf_cols:
                for i in range(self.plot_cols_list.count()):
                    item = self.plot_cols_list.item(i)
                    # Sélectionner la première colonne SF et la colonne T600 correspondante (si elle existe)
                    if item.text() == sf_cols[0] or item.text() == f'T600_{sf_cols[0][3:]}':
                        item.setSelected(True)
        else:
            # S'il n'y a pas de colonnes T600, ajouter simplement toutes les colonnes numériques
            self.plot_cols_list.addItems(numeric_cols)
            
            # Sélectionner automatiquement les colonnes SF et TC comme exemple
            for i in range(self.plot_cols_list.count()):
                item = self.plot_cols_list.item(i)
                if sf_cols and item.text() == sf_cols[0]:
                    item.setSelected(True)
                elif tc_cols and item.text() == tc_cols[0]:
                    item.setSelected(True)
        
    def _refresh_calculation_columns(self):
        """Met à jour la liste des colonnes disponibles pour les calculs"""
        if self.data is None:
            return
            
        # Mise à jour des colonnes disponibles pour les calculs
        sf_cols = [col for col in self.data.columns if col.startswith('SF_')]
        
        # Vérifier qu'il y a des colonnes SF_
        if not sf_cols:
            QMessageBox.warning(
                self,
                "Attention",
                "Aucune colonne SF_* n'a été trouvée dans les données. "
                "Les calculs ne pourront pas être effectués."
            )
            
    def _train_model(self):
        """Entraîne le modèle Random Forest pour chaque colonne cible sélectionnée."""
        if self.data is None:
            QMessageBox.warning(self, "Erreur", "Aucune donnée chargée")
            return

        selected_target_items = self.target_cols_list.selectedItems()
        if not selected_target_items:
            QMessageBox.warning(self, "Erreur", "Veuillez sélectionner au moins une colonne cible.")
            return
            
        target_cols = [item.text() for item in selected_target_items if item.flags() & Qt.ItemIsSelectable]
        if not target_cols:
            QMessageBox.warning(self, "Erreur", "Veuillez sélectionner des colonnes cibles valides (pas des séparateurs).")
            return
            
        # Déterminer quelle source de données utiliser
        current_source = self.model_data_source_combo.currentText()
        if current_source == "Données brutes":
            df_to_use = self.data
        else:
            if 't600' in self.results and self.results['t600'] is not None:
                df_to_use = self.results['t600']
            else:
                QMessageBox.warning(
                    self,
                    "Erreur",
                    "Les données T600 ne sont pas disponibles. Veuillez d'abord calculer T600 dans l'onglet Calculs."
                )
                return
                
        # Récupération des paramètres
        feature_cols = [item.text() for item in self.features_list.selectedItems()]
        
        if not target_cols or not feature_cols:
            QMessageBox.warning(self, "Erreur", "Veuillez sélectionner au moins une colonne cible et des colonnes d'entrée")
            return
            
        # Initialiser le dictionnaire des modèles si nécessaire
        if not hasattr(self, 'models'):
            self.models = {}
            
        # Initialiser/réinitialiser le dictionnaire pour stocker les statistiques des colonnes
        if not hasattr(self, 'column_stats'):
            self.column_stats = {}
            
        models_trained = 0
        
        # Entraîner un modèle pour chaque colonne cible sélectionnée
        for target_col in target_cols:
            # Vérifier que les colonnes existent dans le dataframe
            missing_cols = [col for col in [target_col] + feature_cols if col not in df_to_use.columns]
            if missing_cols:
                QMessageBox.warning(
                    self,
                    "Erreur", 
                    f"Les colonnes suivantes ne sont pas disponibles dans les données sélectionnées: {', '.join(missing_cols)}"
                )
                continue
                
            # Filtrage sur la période d'entraînement
            start_date = self.train_start.dateTime().toPyDateTime()
            end_date = self.train_end.dateTime().toPyDateTime()
            mask = (df_to_use['TIMESTAMP'] >= start_date) & (df_to_use['TIMESTAMP'] <= end_date)
            train_data = df_to_use[mask]
            
            if len(train_data) == 0:
                QMessageBox.warning(
                    self,
                    "Erreur",
                    f"Aucune donnée dans la période sélectionnée pour {target_col}."
                )
                continue
            
            # Calculer les statistiques pour la colonne cible (sur les données d'entraînement)
            col_data = train_data[target_col].dropna()
            if len(col_data) < 10:  # Besoin d'un minimum de données pour des statistiques fiables
                QMessageBox.warning(
                    self,
                    "Erreur",
                    f"Pas assez de données valides pour {target_col} dans la période d'entraînement."
                )
                continue
                
            # Calculer les statistiques et les stocker
            q1 = col_data.quantile(0.25)
            q3 = col_data.quantile(0.75)
            iqr = q3 - q1
            mean = col_data.mean()
            std = col_data.std()
            
            # Stocker les statistiques pour utilisation ultérieure dans la détection d'outliers
            self.column_stats[target_col] = {
                'q1': q1,
                'q3': q3,
                'iqr': iqr,
                'mean': mean,
                'std': std,
                'min': col_data.min(),
                'max': col_data.max()
            }
            
            # Identifier les valeurs aberrantes avant l'entraînement pour un meilleur modèle
            # Approche IQR (Inter-Quartile Range)
            lower_bound = q1 - 1.5 * iqr
            upper_bound = q3 + 1.5 * iqr
            
            # Créer un masque pour exclure les valeurs aberrantes de l'entraînement
            outlier_mask = (train_data[target_col] < lower_bound) | (train_data[target_col] > upper_bound)
            clean_train_data = train_data[~outlier_mask].copy()
            
            # Message informatif sur le nombre de valeurs aberrantes exclues
            outlier_count = outlier_mask.sum()
            if outlier_count > 0:
                print(f"Info: {outlier_count} valeurs aberrantes exclues de l'entraînement pour {target_col}")
            
            if len(clean_train_data) < 10:  # Vérifier qu'il reste assez de données
                QMessageBox.warning(
                    self,
                    "Erreur",
                    f"Pas assez de données propres pour {target_col} après filtrage des valeurs aberrantes."
                )
                continue
                
            # Préparation des données d'entraînement nettoyées
            X = clean_train_data[feature_cols]
            y = clean_train_data[target_col]
            
            # Gestion des valeurs manquantes dans les features
            X = X.fillna(X.mean())
            
            # Normalisation des données
            # Initialiser le dictionnaire des scalers si nécessaire
            if not hasattr(self, 'scalers'):
                self.scalers = {}
                
            # Création du scaler et normalisation des données
            scaler = StandardScaler()
            X_scaled = scaler.fit_transform(X)
            
            # Sauvegarder le scaler pour utilisation ultérieure
            self.scalers[target_col] = scaler
            
            # Sélection automatique des features importantes si activée
            selected_features = feature_cols
            if self.use_feature_selection.currentText() == "Oui":
                # Initialiser le dictionnaire des sélecteurs de features si nécessaire
                if not hasattr(self, 'feature_selectors'):
                    self.feature_selectors = {}
                
                # Créer un modèle temporaire pour la sélection
                temp_model = RandomForestRegressor(
                    n_estimators=50,  # Modèle plus petit pour la sélection
                    random_state=42
                )
                temp_model.fit(X_scaled, y)
                
                # Créer le sélecteur de features
                threshold = self.feature_importance_threshold.value()  # Seuil d'importance
                selector = SelectFromModel(temp_model, threshold=threshold)
                selector.fit(X_scaled, y)
                
                # Obtenir les features sélectionnées
                feature_mask = selector.get_support()
                selected_features = [feature for i, feature in enumerate(feature_cols) if feature_mask[i]]
                
                # Vérifier qu'il reste suffisamment de features
                if len(selected_features) < 2:
                    # Si moins de 2 features sélectionnées, garder les 2 plus importantes
                    importances = temp_model.feature_importances_
                    indices = np.argsort(importances)[::-1][:2]  # Top 2 indices
                    selected_features = [feature_cols[i] for i in indices]
                
                # Sauvegarder le sélecteur et les features sélectionnées
                self.feature_selectors[target_col] = selector
                self.column_stats[target_col]['selected_features'] = selected_features
                
                # Informer l'utilisateur
                print(f"Sélection de features pour {target_col}: {len(selected_features)}/{len(feature_cols)} features conservées")
                print(f"  Features sélectionnées: {selected_features}")
                
                # Mettre à jour X_scaled avec seulement les features sélectionnées
                X = X[selected_features]
                X_scaled = scaler.fit_transform(X)
                
                # Mettre à jour le scaler
                self.scalers[target_col] = scaler
            
            # Création et entraînement du modèle selon le type choisi
            model_type = self.model_type.currentText()
            
            if model_type == "ARIMA":
                # Pour ARIMA, on ne stocke que les paramètres et les données
                self.column_stats[target_col]['model_type'] = "ARIMA"
                self.column_stats[target_col]['p'] = self.p_value.value()
                self.column_stats[target_col]['d'] = self.d_value.value()
                self.column_stats[target_col]['q'] = self.q_value.value()
                self.column_stats[target_col]['window'] = self.arima_window.value()
                self.column_stats[target_col]['threshold'] = self.arima_threshold.value()
                self.column_stats[target_col]['auto_arima'] = self.auto_arima.currentText() == "Oui"
                self.column_stats[target_col]['features'] = feature_cols
                
                # On vérifie que les données sont chronologiques et à intervalle régulier
                timestamps = pd.to_datetime(clean_train_data['TIMESTAMP']).values
                time_diffs = np.diff(timestamps)
                # Convertir les différences temporelles en secondes pour les calculs
                # numpy.timedelta64 n'a pas d'attribut total_seconds(), on utilise donc une conversion directe
                time_diffs_seconds = time_diffs.astype('timedelta64[s]').astype(np.float64)
                mean_diff = np.mean(time_diffs_seconds)
                std_diff = np.std(time_diffs_seconds)
                
                if std_diff > mean_diff * 0.1:  # Si l'écart-type est > 10% de la moyenne
                    QMessageBox.warning(
                        self,
                        "Attention",
                        f"Les données pour {target_col} ne semblent pas avoir un intervalle régulier.\n"
                        "Le modèle ARIMA peut ne pas fonctionner correctement."
                    )
                
                # Test de stationnarité pour voir si d=1 est suffisant
                try:
                    # Prendre les données au format série temporelle
                    ts = pd.Series(clean_train_data[target_col].values, index=pd.to_datetime(clean_train_data['TIMESTAMP']))
                    # Test de stationnarité
                    result = adfuller(ts.dropna())
                    pvalue = result[1]
                    
                    if pvalue > 0.05:
                        msg = (f"Les données pour {target_col} ne sont probablement pas stationnaires (p-value={pvalue:.4f}).\n"
                               f"Vous pourriez avoir besoin d'augmenter d (différenciation) à au moins 1.")
                        print(msg)
                        if self.d_value.value() < 1:
                            self.d_value.setValue(1)
                            print(f"Valeur de d automatiquement ajustée à 1 pour {target_col}")
                    else:
                        print(f"Les données pour {target_col} semblent stationnaires (p-value={pvalue:.4f}).")
                        if self.d_value.value() > 0:
                            print(f"Vous pourriez essayer d=0 pour ce cas.")
                except Exception as e:
                    print(f"Erreur lors du test de stationnarité: {str(e)}")
                
                # Stocker des modèles factices pour maintenir la cohérence
                self.models[target_col] = {"type": "ARIMA"}
                
                print(f"Configuration ARIMA pour {target_col} : p={self.p_value.value()}, d={self.d_value.value()}, q={self.q_value.value()}")
                models_trained += 1
                continue
                
            elif model_type == "Random Forest":
                # Vérifie si on utilise l'optimisation des hyperparamètres
                if self.use_hyperopt.currentText() == "Oui":
                    # Informer l'utilisateur que cela peut prendre du temps
                    msg = f"Optimisation des hyperparamètres pour {target_col}... Cela peut prendre quelques minutes."
                    print(msg)
                    QMessageBox.information(self, "Optimisation en cours", msg)
                    
                    # Définir la grille de paramètres à tester
                    param_grid = {
                        'n_estimators': [50, 100, 200],
                        'max_depth': [5, 10, 15, None],
                        'min_samples_split': [2, 5, 10]
                    }
                    
                    # Créer un modèle de base
                    base_model = RandomForestRegressor(random_state=42)
                    
                    # Créer et exécuter la recherche par grille
                    grid_search = GridSearchCV(
                        base_model, 
                        param_grid, 
                        cv=3,  # Validation croisée en 3 parties
                        n_jobs=-1,  # Utiliser tous les cœurs disponibles
                        scoring='neg_mean_squared_error',
                        verbose=1
                    )
                    
                    try:
                        grid_search.fit(X_scaled, y)
                        
                        # Récupérer les meilleurs paramètres
                        best_params = grid_search.best_params_
                        print(f"Meilleurs paramètres pour {target_col}: {best_params}")
                        
                        # Créer le modèle avec les meilleurs paramètres
                        self.models[target_col] = RandomForestRegressor(
                            n_estimators=best_params.get('n_estimators', 100),
                            max_depth=best_params.get('max_depth', None),
                            min_samples_split=best_params.get('min_samples_split', 2),
                            random_state=42
                        )
                        
                        # Stocker les meilleurs paramètres
                        self.column_stats[target_col]['best_params'] = best_params
                        
                    except Exception as e:
                        QMessageBox.warning(
                            self,
                            "Erreur d'optimisation",
                            f"Erreur lors de l'optimisation des hyperparamètres: {str(e)}\n"
                            f"Utilisation des paramètres par défaut."
                        )
                        # Fallback sur les paramètres standards
                        self.models[target_col] = RandomForestRegressor(
                            n_estimators=self.n_estimators.value(),
                            max_depth=self.max_depth.value(),
                            min_samples_split=self.min_samples_split.value(),
                            random_state=42
                        )
                        
                else:
                    # Utiliser les paramètres définis dans l'interface
                    self.models[target_col] = RandomForestRegressor(
                        n_estimators=self.n_estimators.value(),
                        max_depth=self.max_depth.value(),
                        min_samples_split=self.min_samples_split.value(),
                        random_state=42
                    )
                    
                self.column_stats[target_col]['model_type'] = "RandomForest"
            
            elif model_type == "Isolation Forest":
                # Pour IsolationForest, on l'utilise directement pour la détection d'anomalies
                self.models[target_col] = IsolationForest(
                    n_estimators=self.n_estimators_iso.value(),
                    contamination=self.contamination.value(),
                    random_state=42
                )
                self.column_stats[target_col]['model_type'] = "IsolationForest"
                
            elif model_type == "Local Outlier Factor":
                # Pour Local Outlier Factor, optimisé pour détecter les anomalies locales
                self.models[target_col] = LocalOutlierFactor(
                    n_neighbors=self.n_neighbors.value(),
                    contamination=self.lof_contamination.value(),
                    novelty=True  # Pour pouvoir l'utiliser en prédiction
                )
                # Ajuster le modèle aux données
                self.models[target_col].fit(X_scaled)
                self.column_stats[target_col]['model_type'] = "LOF"
                
                # Ne pas utiliser la validation croisée pour LOF car il n'a pas de méthode score
                # Sautons cette étape et continuons avec le reste du traitement
                print(f"Modèle LOF entraîné pour {target_col} (pas de validation croisée disponible)")
                models_trained += 1
                
                # Stocker les features utilisées
                self.column_stats[target_col]['features'] = feature_cols
                
                # On continue au prochain modèle (pour éviter d'essayer d'utiliser cross_val_score qui va échouer)
                continue
                
                # Calculer les statistiques cycliques pour chaque colonne
                try:
                    # Extraire les données temporelles
                    data_series = train_data[target_col].dropna()
                    timestamps = train_data['TIMESTAMP'].loc[data_series.index]
                    
                    # Vérifier s'il y a assez de données
                    if len(data_series) < 2 * self.window_size.value():
                        print(f"Pas assez de données pour l'analyse de tendance sur {target_col}")
                        continue
                    
                    # Détection des cycles (en supposant des cycles journaliers)
                    method = self.trend_method.currentText()
                    
                    if method == "Décomposition saisonnière":
                        # Identifier la période (en supposant des données à intervalle régulier)
                        # Nombre de points par jour (ex: 48 pour des données toutes les 30 min)
                        time_diffs = []
                        for i in range(1, min(100, len(timestamps))):
                            time_diffs.append((timestamps.iloc[i] - timestamps.iloc[i-1]).total_seconds())
                        
                        if len(time_diffs) == 0:
                            print(f"Pas assez de données pour calculer l'intervalle temporel sur {target_col}")
                            continue
                            
                        avg_diff = sum(time_diffs) / len(time_diffs)
                        points_per_day = int(round(24 * 3600 / avg_diff))
                        
                        # Stocker le modèle et les statistiques pour utilisation en détection
                        self.column_stats[target_col]['points_per_day'] = points_per_day
                        
                        # Trouver les motifs cycliques
                        if len(data_series) >= 2 * points_per_day:
                            # Calculer la moyenne, l'écart-type par position dans le cycle
                            cycle_stats = []
                            for pos in range(points_per_day):
                                values = data_series.iloc[pos::points_per_day].values
                                if len(values) > 0:
                                    cycle_stats.append({
                                        'position': pos,
                                        'mean': np.mean(values),
                                        'std': np.std(values),
                                        'min': np.min(values),
                                        'max': np.max(values)
                                    })
                            
                            self.column_stats[target_col]['cycle_stats'] = cycle_stats
                    
                    elif method == "Transformée de Fourier":
                        # Utiliser la FFT pour identifier les fréquences dominantes
                        n = len(data_series)
                        if n > 0:
                            fft_values = np.fft.fft(data_series.values)
                            freqs = np.fft.fftfreq(n)
                            
                            # Trouver les fréquences dominantes (hors DC)
                            magnitudes = np.abs(fft_values)
                            main_freq_idx = np.argsort(magnitudes[1:n//2])[-3:] + 1  # Top 3 fréquences
                            
                            # Stocker les fréquences et leur puissance pour la détection
                            main_freqs = [{
                                'freq': freqs[idx],
                                'period': 1/freqs[idx] if freqs[idx] != 0 else 0,
                                'magnitude': magnitudes[idx]
                            } for idx in main_freq_idx]
                            
                            self.column_stats[target_col]['main_frequencies'] = main_freqs
                    
                    elif method == "Motif cyclique":
                        # Détection de forme de base du cycle
                        # Estimer la durée du cycle (supposé être environ 24h)
                        time_diffs = []
                        for i in range(1, min(100, len(timestamps))):
                            time_diffs.append((timestamps.iloc[i] - timestamps.iloc[i-1]).total_seconds())
                        
                        if len(time_diffs) > 0:
                            avg_diff = sum(time_diffs) / len(time_diffs)
                            points_per_day = int(round(24 * 3600 / avg_diff))
                            
                            # Extrait plusieurs cycles et les aligne
                            n_cycles = len(data_series) // points_per_day
                            if n_cycles >= 2:
                                # Construire le modèle de cycle "normal"
                                cycle_template = np.zeros(points_per_day)
                                count = np.zeros(points_per_day)
                                
                                for c in range(n_cycles-1):  # Utiliser tous les cycles sauf le dernier
                                    start_idx = c * points_per_day
                                    end_idx = start_idx + points_per_day
                                    if end_idx <= len(data_series):
                                        cycle_data = data_series.iloc[start_idx:end_idx].values
                                        valid_mask = ~np.isnan(cycle_data)
                                        cycle_template[valid_mask] += cycle_data[valid_mask]
                                        count[valid_mask] += 1
                                
                                # Calcul de la moyenne pour chaque position dans le cycle
                                cycle_template = np.where(count > 0, cycle_template / count, np.nan)
                                
                                # Calculer également l'écart-type pour chaque position
                                cycle_std = np.zeros(points_per_day)
                                for c in range(n_cycles-1):
                                    start_idx = c * points_per_day
                                    end_idx = start_idx + points_per_day
                                    if end_idx <= len(data_series):
                                        cycle_data = data_series.iloc[start_idx:end_idx].values
                                        for i in range(points_per_day):
                                            if not np.isnan(cycle_data[i]) and not np.isnan(cycle_template[i]):
                                                cycle_std[i] += (cycle_data[i] - cycle_template[i])**2
                                
                                cycle_std = np.sqrt(np.where(count > 1, cycle_std / (count - 1), 0))
                                
                                # Stocker le modèle de cycle
                                self.column_stats[target_col]['cycle_template'] = cycle_template
                                self.column_stats[target_col]['cycle_std'] = cycle_std
                                self.column_stats[target_col]['points_per_day'] = points_per_day
                
                except Exception as e:
                    print(f"Erreur lors de l'analyse de tendance pour {target_col}: {str(e)}")
                    # Continuer avec les autres colonnes
            
            try:
                # Validation croisée pour évaluer la robustesse du modèle
                cv_scores = cross_val_score(self.models[target_col], X_scaled, y, cv=5)
                cv_score_mean = cv_scores.mean()
                cv_score_std = cv_scores.std()
                
                # Entraînement du modèle final sur toutes les données
                self.models[target_col].fit(X_scaled, y)
                score = self.models[target_col].score(X_scaled, y)
                models_trained += 1
                
                # Stocker également les features utilisées pour ce modèle et les scores de validation
                self.column_stats[target_col]['features'] = feature_cols
                self.column_stats[target_col]['cv_score_mean'] = cv_score_mean
                self.column_stats[target_col]['cv_score_std'] = cv_score_std
                
                # Afficher les résultats de validation
                print(f"Validation croisée pour {target_col}: {cv_score_mean:.3f} ± {cv_score_std:.3f}")
                
                # Calculer et afficher l'importance des features
                if model_type == "Random Forest":
                    # Entraîner le modèle final
                    self.models[target_col].fit(X_scaled, y)
                    
                    # Extraire l'importance des features
                    importances = self.models[target_col].feature_importances_
                    indices = np.argsort(importances)[::-1]
                    
                    # Créer un dictionnaire des importances
                    feature_importance = {}
                    for i, idx in enumerate(indices):
                        if i < len(selected_features):
                            feature_name = selected_features[idx]
                            importance = importances[idx]
                            feature_importance[feature_name] = importance
                            print(f"  {i+1}. {feature_name}: {importance:.4f}")
                    
                    # Stocker les importances dans les statistiques
                    self.column_stats[target_col]['feature_importance'] = feature_importance
                
            except Exception as e:
                QMessageBox.critical(self, "Erreur", f"Erreur lors de l'entraînement du modèle pour {target_col}: {str(e)}")
        
        if models_trained > 0:
            self.model_info.setText(f"{models_trained} modèle(s) entraîné(s) avec succès")
            QMessageBox.information(self, "Succès", f"{models_trained} modèle(s) entraîné(s) avec succès!")
        
    def _update_plot(self):
        """Met à jour le graphique avec les colonnes sélectionnées"""
        # Déterminer le dataframe à utiliser
        current_source = self.data_source_combo.currentText()
        
        if current_source == "Données principales":
            plot_df = self.data
        else:
            # Obtenir la clé dans self.results
            result_keys = {
                "Tslope": "tslope",
                "Baseline": "baseline",
                "Delta-T": "delta_t",
                "T600": "t600",
                "Tm": "tm",
                "sTm": "stm",
                "Tmi": "tmi",
                "k": "k",
                "Sap flow (Scénario 1)": "sap_flow_1",
                "Sap flow (Scénario 2)": "sap_flow_2"
            }
            
            result_key = result_keys.get(current_source)
            if result_key and result_key in self.results and self.results[result_key] is not None:
                plot_df = self.results[result_key]
            else:
                # Si le résultat n'existe pas, revenir aux données principales
                plot_df = self.data
                
        if plot_df is None:
            return
            
        self.plot_widget.clear()
        
        # Récupération de la période sélectionnée
        start_date = self.date_start.dateTime().toPyDateTime()
        end_date = self.date_end.dateTime().toPyDateTime()
        
        # Filtrage des données sur la période
        mask = (plot_df['TIMESTAMP'] >= start_date) & (plot_df['TIMESTAMP'] <= end_date)
        plot_data = plot_df[mask].copy()  # Copie pour éviter les problèmes de vue
        
        # Vérifier si des données sont disponibles après filtrage
        if plot_data.empty:
            return
            
        # Tracer chaque colonne sélectionnée
        colors = ['b', 'r', 'g', 'c', 'm', 'y', 'k']  # Couleurs pour les différentes courbes
        selected_cols = [item.text() for item in self.plot_cols_list.selectedItems()]
        
        if not selected_cols:
            return
            
        # Convertir les timestamps en secondes depuis l'époque pour pyqtgraph
        timestamps = [t.timestamp() for t in plot_data['TIMESTAMP']]
        
        # Vérifier si les données contiennent des valeurs aberrantes détectées
        has_outlier_column = 'outlier_detected' in plot_data.columns
        
        # Créer la légende une fois toutes les courbes ajoutées
        # legend_items = [] # Removed this line
        plotted_something = False # Flag to check if we actually plotted anything
        
        # Identifier les groupes de colonnes liées (original, filled, gaps)
        column_groups = {}
        for col in selected_cols:
            base_name = col.replace('_filled', '').replace('_gaps', '')
            if base_name not in column_groups:
                column_groups[base_name] = []
            column_groups[base_name].append(col)
        
        # Tracer les colonnes par groupe
        for i, (base_name, cols) in enumerate(column_groups.items()):
            default_color_qcolor = QColor(colors[i % len(colors)])
            
            for col in cols:
                # Get custom color if available, otherwise use default
                plot_color = self.column_colors.get(col, default_color_qcolor)

                try:
                    # Conversion en float pour éviter les problèmes de type
                    y_values = pd.to_numeric(plot_data[col], errors='coerce')
                    
                    # Si les données sont toutes NaN, passer à la colonne suivante
                    if y_values.isnull().all():
                        continue
                    
                    legend_label_for_this_curve = ""
                    
                    # Vérifier s'il y a des valeurs aberrantes pour cette colonne
                    outlier_mask = None
                    if has_outlier_column and col in plot_data.columns:
                        # Créer un masque pour les valeurs aberrantes dans cette colonne
                        outlier_mask = plot_data['outlier_detected'] & ~pd.isna(plot_data[col])
                        
                    # Définir le style en fonction du type de colonne
                    if col.endswith('_gaps'):
                        legend_label_for_this_curve = f"{base_name} (comblé)"
                        self.plot_widget.plot(
                            timestamps,
                            y_values.values,
                            pen=None,  # Pas de ligne
                            symbol='o',  # Points
                            symbolSize=6,
                            symbolBrush=plot_color, # Use plot_color
                            symbolPen=plot_color,   # Use plot_color
                            name=legend_label_for_this_curve # Set name for auto-legend
                        )
                    elif col.endswith('_filled'):
                        legend_label_for_this_curve = f"{base_name} (complet)"
                        self.plot_widget.plot(
                            timestamps,
                            y_values.values,
                            pen=pg.mkPen(color=plot_color, width=1, style=Qt.DashLine), # Use plot_color
                            name=legend_label_for_this_curve # Set name for auto-legend
                        )
                    else:
                        # Tracer la courbe principale normalement
                        legend_label_for_this_curve = base_name
                        self.plot_widget.plot(
                            timestamps,
                            y_values.values,
                            pen=pg.mkPen(color=plot_color, width=2), # Use plot_color
                            name=legend_label_for_this_curve # Set name for auto-legend
                        )
                        
                        # Tracer les valeurs aberrantes si présentes (superposées avec une couleur différente)
                        if outlier_mask is not None and outlier_mask.any():
                            # Filtrer les timestamps et les valeurs pour les outliers
                            outlier_timestamps = [timestamps[i] for i in range(len(timestamps)) if i < len(outlier_mask) and outlier_mask.iloc[i]]
                            outlier_values = [y_values.iloc[i] for i in range(len(y_values)) if i < len(outlier_mask) and outlier_mask.iloc[i]]
                            
                            if outlier_values:
                                # Utiliser une couleur rouge vif pour les outliers
                                outlier_color = QColor(255, 0, 0)  # Rouge vif
                                
                                # Tracer les outliers avec un symbole distinct et une couleur vive
                                self.plot_widget.plot(
                                    outlier_timestamps,
                                    outlier_values,
                                    pen=None,  # Pas de ligne
                                    symbol='x',  # Symbole X
                                    symbolSize=12,
                                    symbolBrush=outlier_color,
                                    symbolPen=pg.mkPen(outlier_color, width=2),
                                    name=f"{base_name} (aberrant)"
                                )
                                
                    plotted_something = True
                    
                except Exception as e:
                    import traceback
                    print(f"Erreur lors du tracé de la colonne {col}:")
                    print(traceback.format_exc())
        
        # Ajouter la légende une fois toutes les courbes tracées
        # if legend_items: # Removed this logic block
        #     legend = self.plot_widget.addLegend()
        #     for curve, name in legend_items:
        #         legend.addItem(curve, name)
        if plotted_something:
            self.plot_widget.addLegend()
        
        # Configuration des axes
        self.plot_widget.setLabel('left', 'Température (°C)')
        self.plot_widget.setLabel('bottom', 'Temps')
        
        # Remplacer l'axe X standard par un axe de date
        date_axis = pg.DateAxisItem(orientation='bottom')
        self.plot_widget.setAxisItems({'bottom': date_axis})
        
        # Mise à jour automatique des limites du graphique
        self.plot_widget.autoRange()
        
    def _refresh_calculation_columns(self):
        """Met à jour la liste des colonnes disponibles pour les calculs"""
        if self.data is None:
            return
            
        # Mise à jour des colonnes disponibles pour les calculs
        sf_cols = [col for col in self.data.columns if col.startswith('SF_')]
        
        # Vérifier qu'il y a des colonnes SF_
        if not sf_cols:
            QMessageBox.warning(
                self,
                "Attention",
                "Aucune colonne SF_* n'a été trouvée dans les données. "
                "Les calculs ne pourront pas être effectués."
            )
            
    def _train_model(self):
        """Entraîne le modèle Random Forest pour chaque colonne cible sélectionnée."""
        if self.data is None:
            QMessageBox.warning(self, "Erreur", "Aucune donnée chargée")
            return

        selected_target_items = self.target_cols_list.selectedItems()
        if not selected_target_items:
            QMessageBox.warning(self, "Erreur", "Veuillez sélectionner au moins une colonne cible.")
            return
            
        target_cols = [item.text() for item in selected_target_items if item.flags() & Qt.ItemIsSelectable]
        if not target_cols:
            QMessageBox.warning(self, "Erreur", "Veuillez sélectionner des colonnes cibles valides (pas des séparateurs).")
            return
            
        # Déterminer quelle source de données utiliser
        current_source = self.model_data_source_combo.currentText()
        if current_source == "Données brutes":
            df_to_use = self.data
        else:
            if 't600' in self.results and self.results['t600'] is not None:
                df_to_use = self.results['t600']
            else:
                QMessageBox.warning(
                    self,
                    "Erreur",
                    "Les données T600 ne sont pas disponibles. Veuillez d'abord calculer T600 dans l'onglet Calculs."
                )
                return
                
        # Récupération des paramètres
        feature_cols = [item.text() for item in self.features_list.selectedItems()]
        
        if not target_cols or not feature_cols:
            QMessageBox.warning(self, "Erreur", "Veuillez sélectionner au moins une colonne cible et des colonnes d'entrée")
            return
            
        # Initialiser le dictionnaire des modèles si nécessaire
        if not hasattr(self, 'models'):
            self.models = {}
            
        # Initialiser/réinitialiser le dictionnaire pour stocker les statistiques des colonnes
        if not hasattr(self, 'column_stats'):
            self.column_stats = {}
            
        models_trained = 0
        
        # Entraîner un modèle pour chaque colonne cible sélectionnée
        for target_col in target_cols:
            # Vérifier que les colonnes existent dans le dataframe
            missing_cols = [col for col in [target_col] + feature_cols if col not in df_to_use.columns]
            if missing_cols:
                QMessageBox.warning(
                    self,
                    "Erreur", 
                    f"Les colonnes suivantes ne sont pas disponibles dans les données sélectionnées: {', '.join(missing_cols)}"
                )
                continue
                
            # Filtrage sur la période d'entraînement
            start_date = self.train_start.dateTime().toPyDateTime()
            end_date = self.train_end.dateTime().toPyDateTime()
            mask = (df_to_use['TIMESTAMP'] >= start_date) & (df_to_use['TIMESTAMP'] <= end_date)
            train_data = df_to_use[mask]
            
            if len(train_data) == 0:
                QMessageBox.warning(
                    self,
                    "Erreur",
                    f"Aucune donnée dans la période sélectionnée pour {target_col}."
                )
                continue
            
            # Calculer les statistiques pour la colonne cible (sur les données d'entraînement)
            col_data = train_data[target_col].dropna()
            if len(col_data) < 10:  # Besoin d'un minimum de données pour des statistiques fiables
                QMessageBox.warning(
                    self,
                    "Erreur",
                    f"Pas assez de données valides pour {target_col} dans la période d'entraînement."
                )
                continue
                
            # Calculer les statistiques et les stocker
            q1 = col_data.quantile(0.25)
            q3 = col_data.quantile(0.75)
            iqr = q3 - q1
            mean = col_data.mean()
            std = col_data.std()
            
            # Stocker les statistiques pour utilisation ultérieure dans la détection d'outliers
            self.column_stats[target_col] = {
                'q1': q1,
                'q3': q3,
                'iqr': iqr,
                'mean': mean,
                'std': std,
                'min': col_data.min(),
                'max': col_data.max()
            }
            
            # Identifier les valeurs aberrantes avant l'entraînement pour un meilleur modèle
            # Approche IQR (Inter-Quartile Range)
            lower_bound = q1 - 1.5 * iqr
            upper_bound = q3 + 1.5 * iqr
            
            # Créer un masque pour exclure les valeurs aberrantes de l'entraînement
            outlier_mask = (train_data[target_col] < lower_bound) | (train_data[target_col] > upper_bound)
            clean_train_data = train_data[~outlier_mask].copy()
            
            # Message informatif sur le nombre de valeurs aberrantes exclues
            outlier_count = outlier_mask.sum()
            if outlier_count > 0:
                print(f"Info: {outlier_count} valeurs aberrantes exclues de l'entraînement pour {target_col}")
            
            if len(clean_train_data) < 10:  # Vérifier qu'il reste assez de données
                QMessageBox.warning(
                    self,
                    "Erreur",
                    f"Pas assez de données propres pour {target_col} après filtrage des valeurs aberrantes."
                )
                continue
                
            # Préparation des données d'entraînement nettoyées
            X = clean_train_data[feature_cols]
            y = clean_train_data[target_col]
            
            # Gestion des valeurs manquantes dans les features
            X = X.fillna(X.mean())
            
            # Normalisation des données
            # Initialiser le dictionnaire des scalers si nécessaire
            if not hasattr(self, 'scalers'):
                self.scalers = {}
                
            # Création du scaler et normalisation des données
            scaler = StandardScaler()
            X_scaled = scaler.fit_transform(X)
            
            # Sauvegarder le scaler pour utilisation ultérieure
            self.scalers[target_col] = scaler
            
            # Sélection automatique des features importantes si activée
            selected_features = feature_cols
            if self.use_feature_selection.currentText() == "Oui":
                # Initialiser le dictionnaire des sélecteurs de features si nécessaire
                if not hasattr(self, 'feature_selectors'):
                    self.feature_selectors = {}
                
                # Créer un modèle temporaire pour la sélection
                temp_model = RandomForestRegressor(
                    n_estimators=50,  # Modèle plus petit pour la sélection
                    random_state=42
                )
                temp_model.fit(X_scaled, y)
                
                # Créer le sélecteur de features
                threshold = self.feature_importance_threshold.value()  # Seuil d'importance
                selector = SelectFromModel(temp_model, threshold=threshold)
                selector.fit(X_scaled, y)
                
                # Obtenir les features sélectionnées
                feature_mask = selector.get_support()
                selected_features = [feature for i, feature in enumerate(feature_cols) if feature_mask[i]]
                
                # Vérifier qu'il reste suffisamment de features
                if len(selected_features) < 2:
                    # Si moins de 2 features sélectionnées, garder les 2 plus importantes
                    importances = temp_model.feature_importances_
                    indices = np.argsort(importances)[::-1][:2]  # Top 2 indices
                    selected_features = [feature_cols[i] for i in indices]
                
                # Sauvegarder le sélecteur et les features sélectionnées
                self.feature_selectors[target_col] = selector
                self.column_stats[target_col]['selected_features'] = selected_features
                
                # Informer l'utilisateur
                print(f"Sélection de features pour {target_col}: {len(selected_features)}/{len(feature_cols)} features conservées")
                print(f"  Features sélectionnées: {selected_features}")
                
                # Mettre à jour X_scaled avec seulement les features sélectionnées
                X = X[selected_features]
                X_scaled = scaler.fit_transform(X)
                
                # Mettre à jour le scaler
                self.scalers[target_col] = scaler
            
            # Création et entraînement du modèle selon le type choisi
            model_type = self.model_type.currentText()
            
            if model_type == "ARIMA":
                # Pour ARIMA, on ne stocke que les paramètres et les données
                self.column_stats[target_col]['model_type'] = "ARIMA"
                self.column_stats[target_col]['p'] = self.p_value.value()
                self.column_stats[target_col]['d'] = self.d_value.value()
                self.column_stats[target_col]['q'] = self.q_value.value()
                self.column_stats[target_col]['window'] = self.arima_window.value()
                self.column_stats[target_col]['threshold'] = self.arima_threshold.value()
                self.column_stats[target_col]['auto_arima'] = self.auto_arima.currentText() == "Oui"
                self.column_stats[target_col]['features'] = feature_cols
                
                # On vérifie que les données sont chronologiques et à intervalle régulier
                timestamps = pd.to_datetime(clean_train_data['TIMESTAMP']).values
                time_diffs = np.diff(timestamps)
                # Convertir les différences temporelles en secondes pour les calculs
                # numpy.timedelta64 n'a pas d'attribut total_seconds(), on utilise donc une conversion directe
                time_diffs_seconds = time_diffs.astype('timedelta64[s]').astype(np.float64)
                mean_diff = np.mean(time_diffs_seconds)
                std_diff = np.std(time_diffs_seconds)
                
                if std_diff > mean_diff * 0.1:  # Si l'écart-type est > 10% de la moyenne
                    QMessageBox.warning(
                        self,
                        "Attention",
                        f"Les données pour {target_col} ne semblent pas avoir un intervalle régulier.\n"
                        "Le modèle ARIMA peut ne pas fonctionner correctement."
                    )
                
                # Test de stationnarité pour voir si d=1 est suffisant
                try:
                    # Prendre les données au format série temporelle
                    ts = pd.Series(clean_train_data[target_col].values, index=pd.to_datetime(clean_train_data['TIMESTAMP']))
                    # Test de stationnarité
                    result = adfuller(ts.dropna())
                    pvalue = result[1]
                    
                    if pvalue > 0.05:
                        msg = (f"Les données pour {target_col} ne sont probablement pas stationnaires (p-value={pvalue:.4f}).\n"
                               f"Vous pourriez avoir besoin d'augmenter d (différenciation) à au moins 1.")
                        print(msg)
                        if self.d_value.value() < 1:
                            self.d_value.setValue(1)
                            print(f"Valeur de d automatiquement ajustée à 1 pour {target_col}")
                    else:
                        print(f"Les données pour {target_col} semblent stationnaires (p-value={pvalue:.4f}).")
                        if self.d_value.value() > 0:
                            print(f"Vous pourriez essayer d=0 pour ce cas.")
                except Exception as e:
                    print(f"Erreur lors du test de stationnarité: {str(e)}")
                
                # Stocker des modèles factices pour maintenir la cohérence
                self.models[target_col] = {"type": "ARIMA"}
                
                print(f"Configuration ARIMA pour {target_col} : p={self.p_value.value()}, d={self.d_value.value()}, q={self.q_value.value()}")
                models_trained += 1
                continue
                
            elif model_type == "Random Forest":
                # Vérifie si on utilise l'optimisation des hyperparamètres
                if self.use_hyperopt.currentText() == "Oui":
                    # Informer l'utilisateur que cela peut prendre du temps
                    msg = f"Optimisation des hyperparamètres pour {target_col}... Cela peut prendre quelques minutes."
                    print(msg)
                    QMessageBox.information(self, "Optimisation en cours", msg)
                    
                    # Définir la grille de paramètres à tester
                    param_grid = {
                        'n_estimators': [50, 100, 200],
                        'max_depth': [5, 10, 15, None],
                        'min_samples_split': [2, 5, 10]
                    }
                    
                    # Créer un modèle de base
                    base_model = RandomForestRegressor(random_state=42)
                    
                    # Créer et exécuter la recherche par grille
                    grid_search = GridSearchCV(
                        base_model, 
                        param_grid, 
                        cv=3,  # Validation croisée en 3 parties
                        n_jobs=-1,  # Utiliser tous les cœurs disponibles
                        scoring='neg_mean_squared_error',
                        verbose=1
                    )
                    
                    try:
                        grid_search.fit(X_scaled, y)
                        
                        # Récupérer les meilleurs paramètres
                        best_params = grid_search.best_params_
                        print(f"Meilleurs paramètres pour {target_col}: {best_params}")
                        
                        # Créer le modèle avec les meilleurs paramètres
                        self.models[target_col] = RandomForestRegressor(
                            n_estimators=best_params.get('n_estimators', 100),
                            max_depth=best_params.get('max_depth', None),
                            min_samples_split=best_params.get('min_samples_split', 2),
                            random_state=42
                        )
                        
                        # Stocker les meilleurs paramètres
                        self.column_stats[target_col]['best_params'] = best_params
                        
                    except Exception as e:
                        QMessageBox.warning(
                            self,
                            "Erreur d'optimisation",
                            f"Erreur lors de l'optimisation des hyperparamètres: {str(e)}\n"
                            f"Utilisation des paramètres par défaut."
                        )
                        # Fallback sur les paramètres standards
                        self.models[target_col] = RandomForestRegressor(
                            n_estimators=self.n_estimators.value(),
                            max_depth=self.max_depth.value(),
                            min_samples_split=self.min_samples_split.value(),
                            random_state=42
                        )
                        
                else:
                    # Utiliser les paramètres définis dans l'interface
                    self.models[target_col] = RandomForestRegressor(
                        n_estimators=self.n_estimators.value(),
                        max_depth=self.max_depth.value(),
                        min_samples_split=self.min_samples_split.value(),
                        random_state=42
                    )
                    
                self.column_stats[target_col]['model_type'] = "RandomForest"
            
            elif model_type == "Isolation Forest":
                # Pour IsolationForest, on l'utilise directement pour la détection d'anomalies
                self.models[target_col] = IsolationForest(
                    n_estimators=self.n_estimators_iso.value(),
                    contamination=self.contamination.value(),
                    random_state=42
                )
                self.column_stats[target_col]['model_type'] = "IsolationForest"
                
            elif model_type == "Local Outlier Factor":
                # Pour Local Outlier Factor, optimisé pour détecter les anomalies locales
                self.models[target_col] = LocalOutlierFactor(
                    n_neighbors=self.n_neighbors.value(),
                    contamination=self.lof_contamination.value(),
                    novelty=True  # Pour pouvoir l'utiliser en prédiction
                )
                # Ajuster le modèle aux données
                self.models[target_col].fit(X_scaled)
                self.column_stats[target_col]['model_type'] = "LOF"
                
                # Ne pas utiliser la validation croisée pour LOF car il n'a pas de méthode score
                # Sautons cette étape et continuons avec le reste du traitement
                print(f"Modèle LOF entraîné pour {target_col} (pas de validation croisée disponible)")
                models_trained += 1
                
                # Stocker les features utilisées
                self.column_stats[target_col]['features'] = feature_cols
                
                # On continue au prochain modèle (pour éviter d'essayer d'utiliser cross_val_score qui va échouer)
                continue
                
                # Calculer les statistiques cycliques pour chaque colonne
                try:
                    # Extraire les données temporelles
                    data_series = train_data[target_col].dropna()
                    timestamps = train_data['TIMESTAMP'].loc[data_series.index]
                    
                    # Vérifier s'il y a assez de données
                    if len(data_series) < 2 * self.window_size.value():
                        print(f"Pas assez de données pour l'analyse de tendance sur {target_col}")
                        continue
                    
                    # Détection des cycles (en supposant des cycles journaliers)
                    method = self.trend_method.currentText()
                    
                    if method == "Décomposition saisonnière":
                        # Identifier la période (en supposant des données à intervalle régulier)
                        # Nombre de points par jour (ex: 48 pour des données toutes les 30 min)
                        time_diffs = []
                        for i in range(1, min(100, len(timestamps))):
                            time_diffs.append((timestamps.iloc[i] - timestamps.iloc[i-1]).total_seconds())
                        
                        if len(time_diffs) == 0:
                            print(f"Pas assez de données pour calculer l'intervalle temporel sur {target_col}")
                            continue
                            
                        avg_diff = sum(time_diffs) / len(time_diffs)
                        points_per_day = int(round(24 * 3600 / avg_diff))
                        
                        # Stocker le modèle et les statistiques pour utilisation en détection
                        self.column_stats[target_col]['points_per_day'] = points_per_day
                        
                        # Trouver les motifs cycliques
                        if len(data_series) >= 2 * points_per_day:
                            # Calculer la moyenne, l'écart-type par position dans le cycle
                            cycle_stats = []
                            for pos in range(points_per_day):
                                values = data_series.iloc[pos::points_per_day].values
                                if len(values) > 0:
                                    cycle_stats.append({
                                        'position': pos,
                                        'mean': np.mean(values),
                                        'std': np.std(values),
                                        'min': np.min(values),
                                        'max': np.max(values)
                                    })
                            
                            self.column_stats[target_col]['cycle_stats'] = cycle_stats
                    
                    elif method == "Transformée de Fourier":
                        # Utiliser la FFT pour identifier les fréquences dominantes
                        n = len(data_series)
                        if n > 0:
                            fft_values = np.fft.fft(data_series.values)
                            freqs = np.fft.fftfreq(n)
                            
                            # Trouver les fréquences dominantes (hors DC)
                            magnitudes = np.abs(fft_values)
                            main_freq_idx = np.argsort(magnitudes[1:n//2])[-3:] + 1  # Top 3 fréquences
                            
                            # Stocker les fréquences et leur puissance pour la détection
                            main_freqs = [{
                                'freq': freqs[idx],
                                'period': 1/freqs[idx] if freqs[idx] != 0 else 0,
                                'magnitude': magnitudes[idx]
                            } for idx in main_freq_idx]
                            
                            self.column_stats[target_col]['main_frequencies'] = main_freqs
                    
                    elif method == "Motif cyclique":
                        # Détection de forme de base du cycle
                        # Estimer la durée du cycle (supposé être environ 24h)
                        time_diffs = []
                        for i in range(1, min(100, len(timestamps))):
                            time_diffs.append((timestamps.iloc[i] - timestamps.iloc[i-1]).total_seconds())
                        
                        if len(time_diffs) > 0:
                            avg_diff = sum(time_diffs) / len(time_diffs)
                            points_per_day = int(round(24 * 3600 / avg_diff))
                            
                            # Extrait plusieurs cycles et les aligne
                            n_cycles = len(data_series) // points_per_day
                            if n_cycles >= 2:
                                # Construire le modèle de cycle "normal"
                                cycle_template = np.zeros(points_per_day)
                                count = np.zeros(points_per_day)
                                
                                for c in range(n_cycles-1):  # Utiliser tous les cycles sauf le dernier
                                    start_idx = c * points_per_day
                                    end_idx = start_idx + points_per_day
                                    if end_idx <= len(data_series):
                                        cycle_data = data_series.iloc[start_idx:end_idx].values
                                        valid_mask = ~np.isnan(cycle_data)
                                        cycle_template[valid_mask] += cycle_data[valid_mask]
                                        count[valid_mask] += 1
                                
                                # Calcul de la moyenne pour chaque position dans le cycle
                                cycle_template = np.where(count > 0, cycle_template / count, np.nan)
                                
                                # Calculer également l'écart-type pour chaque position
                                cycle_std = np.zeros(points_per_day)
                                for c in range(n_cycles-1):
                                    start_idx = c * points_per_day
                                    end_idx = start_idx + points_per_day
                                    if end_idx <= len(data_series):
                                        cycle_data = data_series.iloc[start_idx:end_idx].values
                                        for i in range(points_per_day):
                                            if not np.isnan(cycle_data[i]) and not np.isnan(cycle_template[i]):
                                                cycle_std[i] += (cycle_data[i] - cycle_template[i])**2
                                
                                cycle_std = np.sqrt(np.where(count > 1, cycle_std / (count - 1), 0))
                                
                                # Stocker le modèle de cycle
                                self.column_stats[target_col]['cycle_template'] = cycle_template
                                self.column_stats[target_col]['cycle_std'] = cycle_std
                                self.column_stats[target_col]['points_per_day'] = points_per_day
                
                except Exception as e:
                    print(f"Erreur lors de l'analyse de tendance pour {target_col}: {str(e)}")
                    # Continuer avec les autres colonnes
            
            try:
                # Validation croisée pour évaluer la robustesse du modèle
                cv_scores = cross_val_score(self.models[target_col], X_scaled, y, cv=5)
                cv_score_mean = cv_scores.mean()
                cv_score_std = cv_scores.std()
                
                # Entraînement du modèle final sur toutes les données
                self.models[target_col].fit(X_scaled, y)
                score = self.models[target_col].score(X_scaled, y)
                models_trained += 1
                
                # Stocker également les features utilisées pour ce modèle et les scores de validation
                self.column_stats[target_col]['features'] = feature_cols
                self.column_stats[target_col]['cv_score_mean'] = cv_score_mean
                self.column_stats[target_col]['cv_score_std'] = cv_score_std
                
                # Afficher les résultats de validation
                print(f"Validation croisée pour {target_col}: {cv_score_mean:.3f} ± {cv_score_std:.3f}")
                
                # Calculer et afficher l'importance des features
                if model_type == "Random Forest":
                    # Entraîner le modèle final
                    self.models[target_col].fit(X_scaled, y)
                    
                    # Extraire l'importance des features
                    importances = self.models[target_col].feature_importances_
                    indices = np.argsort(importances)[::-1]
                    
                    # Créer un dictionnaire des importances
                    feature_importance = {}
                    for i, idx in enumerate(indices):
                        if i < len(selected_features):
                            feature_name = selected_features[idx]
                            importance = importances[idx]
                            feature_importance[feature_name] = importance
                            print(f"  {i+1}. {feature_name}: {importance:.4f}")
                    
                    # Stocker les importances dans les statistiques
                    self.column_stats[target_col]['feature_importance'] = feature_importance
                
            except Exception as e:
                QMessageBox.critical(self, "Erreur", f"Erreur lors de l'entraînement du modèle pour {target_col}: {str(e)}")
        
        if models_trained > 0:
            self.model_info.setText(f"{models_trained} modèle(s) entraîné(s) avec succès")
            QMessageBox.information(self, "Succès", f"{models_trained} modèle(s) entraîné(s) avec succès!")

    def _apply_model(self):
        """Applique le modèle pour le gap filling des valeurs manquantes uniquement pour chaque colonne cible sélectionnée."""
        if not self.models:
            QMessageBox.warning(self, "Erreur", "Aucun modèle entraîné. Veuillez d'abord entraîner les modèles.")
            return

        selected_target_items = self.target_cols_list.selectedItems()
        if not selected_target_items:
            QMessageBox.warning(self, "Erreur", "Veuillez sélectionner au moins une colonne cible à compléter.")
            return
            
        # target_cols_to_fill est déjà défini correctement ci-dessous
        # target_col = self.target_cols_list.currentText() # ERREUR et redondant. Supprimer.
        target_cols_to_fill = [item.text() for item in selected_target_items if item.flags() & Qt.ItemIsSelectable]
        if not target_cols_to_fill:
            QMessageBox.warning(self, "Erreur", "Veuillez sélectionner des colonnes cibles valides (pas des séparateurs).")
            
        # Préparation des données
        X = self.data[feature_cols]
        X = X.fillna(X.mean())
        
        # Prédiction uniquement pour les valeurs manquantes
        mask_nan = self.data[target_col].isna()
        predictions = self.data[target_col].copy()
        
        # Appliquer le modèle uniquement sur les lignes avec des valeurs manquantes
        if mask_nan.any():
            predictions[mask_nan] = self.models[target_col].predict(X[mask_nan])
            
            # Création d'une nouvelle colonne avec les prédictions complètes
            new_col = f"{target_col}_filled"
            self.data[new_col] = predictions
            
            # Création d'une colonne supplémentaire ne contenant que les valeurs gap-fillées
            gaps_only_col = f"{target_col}_gaps"
            self.data[gaps_only_col] = np.nan  # Initialiser avec NaN
            self.data.loc[mask_nan, gaps_only_col] = predictions[mask_nan]  # Remplir uniquement les gaps
            
            # Compter le nombre de valeurs complétées
            nb_filled = mask_nan.sum()
            
            # Mise à jour de l'affichage des données
            self._update_data_preview()
            
            # Mise à jour de la liste des colonnes dans l'onglet visualisation
            self._refresh_plot_columns()
            
            # Sélectionner automatiquement les colonnes pertinentes
            for i in range(self.plot_cols_list.count()):
                item = self.plot_cols_list.item(i)
                if item.text() in [target_col, new_col, gaps_only_col]:
                    item.setSelected(True)
            
            # Mise à jour du graphique
            self._update_plot()
            
            # Basculer vers l'onglet de visualisation
            for i in range(self.tabs.count()):
                if self.tabs.tabText(i) == "Visualisation":
                    self.tabs.setCurrentIndex(i)
                    break
            
            QMessageBox.information(
                self, 
                "Succès", 
                f"Gap filling effectué :\n"
                f"- {nb_filled} valeurs manquantes complétées\n"
                f"- Colonne complète créée : {new_col}\n"
                f"- Colonne des gaps uniquement : {gaps_only_col}\n"
                f"- Les colonnes sont affichées dans le graphique pour comparaison."
            )
        else:
            QMessageBox.information(
                self, 
                "Information", 
                f"Aucune valeur manquante trouvée dans la colonne {target_col}."
            )
        
    def _sheet_changed(self):
        """Gestion du changement de feuille Excel"""
        # Ne pas recharger les données ici car déjà fait dans _refresh_sheets
        self._refresh_plot_columns()
        self._refresh_model_columns()
        
    def _browse_data_file(self):
        """Ouvre un dialogue pour sélectionner le fichier de données"""
        initial_dir = self.last_import_path
        if not initial_dir:
            initial_dir = QStandardPaths.writableLocation(QStandardPaths.DocumentsLocation)
            
        filename, _ = QFileDialog.getOpenFileName(
            self, "Sélectionner le fichier Excel",
            initial_dir,  # Use initial_dir here
            "Excel Files (*.xlsx *.xls)"
        )
        if filename:
            self.data_path.setText(filename)
            self.last_import_path = os.path.dirname(filename) # Save the directory
            self._save_settings() # Sauvegarder les paramètres
            self._refresh_sheets()
            
    def _refresh_sheets(self):
        """Actualise la liste des feuilles Excel"""
        if not self.data_path.text():
            return
        
        try:
            # Lecture des noms des feuilles
            excel_file = pd.ExcelFile(self.data_path.text(), engine='openpyxl')
            sheet_names = excel_file.sheet_names
            
            # Mise à jour de la combobox
            current_sheet = self.sheet_combo.currentText()
            self.sheet_combo.clear()
            self.sheet_combo.addItems(sheet_names)
            
            # Restaurer la sélection précédente si possible
            if current_sheet in sheet_names:
                self.sheet_combo.setCurrentText(current_sheet)
            
        except Exception as e:
            QMessageBox.critical(self, "Erreur", f"Erreur lors de la lecture du fichier Excel: {str(e)}")
            
    def _preview_import_file(self):
        """Lit un extrait du fichier importé et l'affiche dans le tableau d'aperçu en bas."""
        file_path = self.data_path.text().strip()
        if not file_path or not os.path.exists(file_path):
            QMessageBox.warning(self, "Fichier manquant", "Veuillez choisir un fichier Excel valide.")
            return
        sheet_name = self.sheet_combo.currentText() if self.sheet_combo.count() > 0 else None

        # Calcul des skiprows comme dans le worker
        header_abs = (self.header_row.value() if hasattr(self, 'header_row') else 0) + (self.skip_before.value() if hasattr(self, 'skip_before') else 0)
        skip_before_list = list(range(0, header_abs))
        skip_below_list = list(range(header_abs + 1, header_abs + 1 + (self.skip_after.value() if hasattr(self, 'skip_after') else 0)))
        skiprows_list = skip_before_list + skip_below_list

        try:
            usecols = None
            if self.import_usecols_checkbox.isChecked() and self.import_usecols_input.text().strip():
                import re
                pattern = re.compile(self.import_usecols_input.text().strip())
                usecols = lambda c: bool(pattern.search(str(c)))

            df = pd.read_excel(
                file_path,
                sheet_name=sheet_name if sheet_name else 0,
                header=0,
                skiprows=skiprows_list,
                engine='openpyxl',
                nrows=MAX_IMPORT_PREVIEW_ROWS,
                usecols=usecols
            )

            # Afficher supression timestamps anormaux en info (prévisualisation uniquement)
            abnormal_count = 0
            if 'TIMESTAMP' in df.columns:
                df['TIMESTAMP'] = pd.to_datetime(df['TIMESTAMP'], errors='coerce')
                mask_normal = df['TIMESTAMP'].dt.second.eq(0) & df['TIMESTAMP'].dt.minute.isin([0, 30])
                abnormal_count = (~mask_normal).sum()
            
            display_df = df.iloc[:, :MAX_PREVIEW_COLS]
            # Remplir le tableau
            self.import_file_preview.clear()
            self.import_file_preview.setRowCount(min(len(display_df), MAX_IMPORT_PREVIEW_ROWS))
            self.import_file_preview.setColumnCount(len(display_df.columns))
            self.import_file_preview.setHorizontalHeaderLabels(display_df.columns.astype(str))

            for i in range(min(len(display_df), MAX_IMPORT_PREVIEW_ROWS)):
                for j, col in enumerate(display_df.columns):
                    val = display_df.iloc[i, j]
                    txt = "" if pd.isna(val) else (val.strftime(self.date_format.text()) if isinstance(val, (pd.Timestamp,)) else str(val))
                    self.import_file_preview.setItem(i, j, QTableWidgetItem(txt))

            self.import_file_info.setText(f"Aperçu: {len(df)} lignes lues (limité à {MAX_IMPORT_PREVIEW_ROWS}). Timestamps anormaux détectés: {abnormal_count}.")
        except Exception as e:
            QMessageBox.critical(self, "Erreur d'aperçu", f"Impossible d'apercevoir le fichier: {str(e)}")
    def _load_data(self):
        """Lance le chargement des données dans un thread séparé"""
        file_path = self.data_path.text()
        sheet_name = self.sheet_combo.currentText()
        
        if not file_path or not os.path.exists(file_path):
            QMessageBox.warning(self, "Erreur", "Veuillez sélectionner un fichier Excel valide.")
            return
            
        # Créer et configurer le worker thread
        self.data_load_worker = DataLoadWorker(
            file_path=file_path,
                    sheet_name=sheet_name,
            header_row=self.header_row.value(),
            skip_before=self.skip_before.value(),
            skip_after=self.skip_after.value(),
            date_format=self.date_format.text(),
            usecols_regex=self.import_usecols_input.text() if hasattr(self, 'import_usecols_input') else None,
            usecols_enabled=self.import_usecols_checkbox.isChecked() if hasattr(self, 'import_usecols_checkbox') else False,
            pattern_check_enabled=True,
            auto_fix_enabled=(self.auto_fix_timestamps_checkbox.isChecked() if hasattr(self, 'auto_fix_timestamps_checkbox') else True),
            pattern_text=(self.pattern_input.text() if hasattr(self, 'pattern_input') else "30,30,60,180,300,30,30,60,180,300,600"),
            drop_abnormal=(self.drop_abnormal_ts_checkbox.isChecked() if hasattr(self, 'drop_abnormal_ts_checkbox') else False),
            half_hour_only=True
        )
        
        # Connecter les signaux
        self.data_load_worker.data_loaded.connect(self._on_data_loaded)
        self.data_load_worker.error_occurred.connect(self._on_data_load_error)
        self.data_load_worker.progress_updated.connect(self._on_progress_updated)
        self.data_load_worker.finished.connect(self._on_data_load_finished)
        
        # Afficher la barre de progression
        if hasattr(self, 'loading_progress'):
            self.loading_progress.setVisible(True)
            self.loading_progress.setRange(0, 0)  # Mode indéterminé
            self.loading_progress.setValue(0)
        
        # Démarrer le worker thread
        self.data_load_worker.start()
    
    def _on_progress_updated(self, message):
        """Met à jour le message de progression"""
        # Popup supprimé - seuls les logs sont conservés
        logger.info(message)
        self._log(message)
    
    def _on_data_loaded(self, result_data):
        """Traite les données chargées avec succès"""
        try:
            df = result_data['dataframe']
            timestamp_col_renamed = result_data['timestamp_col_renamed']
            timestamp_conversion_error = result_data['timestamp_conversion_error']
            pattern_summary = result_data.get('pattern_summary')
            
            # Stockage des données
            self.data = df
            
            # Infos pattern
            try:
                if pattern_summary:
                    if pattern_summary.get('auto_fixed'):
                        inserted = pattern_summary.get('inserted_rows', 0)
                        self._log(f"Pattern TIMESTAMP corrigé automatiquement: {inserted} lignes ajoutées.")
                    else:
                        msg = pattern_summary.get('message') or ("Pattern OK" if pattern_summary.get('was_valid') else "Pattern non vérifié")
                        self._log(msg)
                else:
                    self._log("Vérification du pattern non effectuée ou sans info.")
            except Exception:
                pass
            self.data = df
            
            # Afficher les messages d'information si nécessaire
            if timestamp_col_renamed:
                    QMessageBox.information(
                        self, 
                        "Information", 
                    f"La colonne '{timestamp_col_renamed}' a été renommée en 'TIMESTAMP'."
                    )
            
            if timestamp_conversion_error:
                    QMessageBox.warning(
                        self, 
                        "Attention", 
                    f"La conversion de la colonne TIMESTAMP a échoué: {timestamp_conversion_error}\n"
                    "Assurez-vous que le format spécifié est correct."
                )
            
            if 'TIMESTAMP' not in df.columns:
                    QMessageBox.warning(
                        self, 
                        "Attention", 
                    "Aucune colonne 'TIMESTAMP' n'a été détectée. "
                    "Les calculs temporels ne seront pas possibles."
                    )
            
            # Mise à jour des contrôles
            self._update_data_info(f"Données chargées: {len(df)} lignes, {len(df.columns)} colonnes")
            self._update_data_preview()
            self._refresh_temp_columns()
            self._refresh_plot_columns()
            self._refresh_calculation_columns()
            self._refresh_model_columns()
            
            # Mettre à jour la configuration automatique du calcul parallèle
            self._update_parallel_config()
            
            # Réinitialiser les résultats
            self._reset_results()
            
            self._log(f"Données chargées: {len(df)} lignes, {len(df.columns)} colonnes")
            
            # Mettre à jour l'onglet statistique
            if hasattr(self, 'stats_cols_list'):
                self._refresh_stats_columns(self.data)
            
            # Activer les onglets
            self.tabs.setTabEnabled(1, True)  # Prétraitement
            self.tabs.setTabEnabled(2, True)  # Modélisation
            self.tabs.setTabEnabled(3, True)  # Calculs
            self.tabs.setTabEnabled(4, True)  # K
            self.tabs.setTabEnabled(5, True)  # Flux de sève
            self.tabs.setTabEnabled(6, True)  # Statistiques
            
        except Exception as e:
            logger.exception("Erreur dans _on_data_loaded")
            QMessageBox.critical(self, "Erreur", f"Erreur lors du traitement des données: {str(e)}")
            import traceback
            print(traceback.format_exc())
    
    def _on_data_load_error(self, error_message):
        """Traite les erreurs de chargement"""
        # Masquer la barre de progression en cas d'erreur
        if hasattr(self, 'loading_progress'):
            self.loading_progress.setVisible(False)
        
        logger.error(error_message)
        QMessageBox.critical(self, "Erreur", error_message)
        self._log(f"Erreur de chargement: {error_message}")
    
    def _on_data_load_finished(self):
        """Nettoie après la fin du chargement"""
        # Masquer la barre de progression
        if hasattr(self, 'loading_progress'):
            self.loading_progress.setVisible(False)
        
        # Nettoyage du worker
        if self.data_load_worker:
            self.data_load_worker.deleteLater()
            self.data_load_worker = None
        
        self._log("Chargement terminé.")
    
    def _cancel_data_load(self):
        """Annule le chargement des données"""
        # Fonction conservée mais popup supprimé
        if self.data_load_worker and self.data_load_worker.isRunning():
            self.data_load_worker.terminate()
            self.data_load_worker.wait()
        
    def _reset_results(self):
        """Réinitialise les résultats des calculs"""
        self.results = {
            'tslope': None,
            'baseline': None,
            'delta_t': None,
            't600': None,
            'tm': None,
            'stm': None,
            'tmi': None,
            'k': None,
            'sapflow': None,     # Résultats du flux de sève principal
            'sap_flow_1': None,  # Résultats du premier panneau
            'sap_flow_2': None   # Résultats du deuxième panneau
        }
        
        # Réinitialise le sélecteur de sources de données
        self.data_source_combo.clear()
        self.data_source_combo.addItem("Données principales")
        
    def _clean_data(self):
        """Nettoie les données"""
        if self.data is None:
            return
            
        # Implémenter le nettoyage des données ici
        pass
        
    def _plot_data(self):
        """Met à jour le graphique avec les nouvelles sélections"""
        self._update_plot()
        
    def _update_plot(self):
        """Met à jour le graphique avec les colonnes sélectionnées"""
        # Déterminer le dataframe à utiliser
        current_source = self.data_source_combo.currentText()
        
        if current_source == "Données principales":
            plot_df = self.data
        else:
            # Obtenir la clé dans self.results
            result_keys = {
                "Tslope": "tslope",
                "Baseline": "baseline",
                "Delta-T": "delta_t",
                "T600": "t600",
                "Tm": "tm",
                "sTm": "stm",
                "Tmi": "tmi",
                "k": "k",
                "Sap flow (Scénario 1)": "sap_flow_1",
                "Sap flow (Scénario 2)": "sap_flow_2"
            }
            
            result_key = result_keys.get(current_source)
            if result_key and result_key in self.results and self.results[result_key] is not None:
                plot_df = self.results[result_key]
            else:
                # Si le résultat n'existe pas, revenir aux données principales
                plot_df = self.data
                
        if plot_df is None:
            return
            
        self.plot_widget.clear()
        
        # Récupération de la période sélectionnée
        start_date = self.date_start.dateTime().toPyDateTime()
        end_date = self.date_end.dateTime().toPyDateTime()
        
        # Filtrage des données sur la période
        mask = (plot_df['TIMESTAMP'] >= start_date) & (plot_df['TIMESTAMP'] <= end_date)
        plot_data = plot_df[mask].copy()  # Copie pour éviter les problèmes de vue
        
        # Vérifier si des données sont disponibles après filtrage
        if plot_data.empty:
            return
            
        # Tracer chaque colonne sélectionnée
        colors = ['b', 'r', 'g', 'c', 'm', 'y', 'k']  # Couleurs pour les différentes courbes
        selected_cols = [item.text() for item in self.plot_cols_list.selectedItems()]
        
        if not selected_cols:
            return
            
        # Convertir les timestamps en secondes depuis l'époque pour pyqtgraph
        timestamps = [t.timestamp() for t in plot_data['TIMESTAMP']]
        
        # Vérifier si les données contiennent des valeurs aberrantes détectées
        has_outlier_column = 'outlier_detected' in plot_data.columns
        
        # Créer la légende une fois toutes les courbes ajoutées
        # legend_items = [] # Removed this line
        plotted_something = False # Flag to check if we actually plotted anything
        
        # Identifier les groupes de colonnes liées (original, filled, gaps)
        column_groups = {}
        for col in selected_cols:
            base_name = col.replace('_filled', '').replace('_gaps', '')
            if base_name not in column_groups:
                column_groups[base_name] = []
            column_groups[base_name].append(col)
        
        # Tracer les colonnes par groupe
        for i, (base_name, cols) in enumerate(column_groups.items()):
            default_color_qcolor = QColor(colors[i % len(colors)])
            
            for col in cols:
                # Get custom color if available, otherwise use default
                plot_color = self.column_colors.get(col, default_color_qcolor)

                try:
                    # Conversion en float pour éviter les problèmes de type
                    y_values = pd.to_numeric(plot_data[col], errors='coerce')
                    
                    # Si les données sont toutes NaN, passer à la colonne suivante
                    if y_values.isnull().all():
                        continue
                    
                    legend_label_for_this_curve = ""
                    
                    # Vérifier s'il y a des valeurs aberrantes pour cette colonne
                    outlier_mask = None
                    if has_outlier_column and col in plot_data.columns:
                        # Créer un masque pour les valeurs aberrantes dans cette colonne
                        outlier_mask = plot_data['outlier_detected'] & ~pd.isna(plot_data[col])
                        
                    # Définir le style en fonction du type de colonne
                    if col.endswith('_gaps'):
                        legend_label_for_this_curve = f"{base_name} (comblé)"
                        self.plot_widget.plot(
                            timestamps,
                            y_values.values,
                            pen=None,  # Pas de ligne
                            symbol='o',  # Points
                            symbolSize=6,
                            symbolBrush=plot_color, # Use plot_color
                            symbolPen=plot_color,   # Use plot_color
                            name=legend_label_for_this_curve # Set name for auto-legend
                        )
                    elif col.endswith('_filled'):
                        legend_label_for_this_curve = f"{base_name} (complet)"
                        self.plot_widget.plot(
                            timestamps,
                            y_values.values,
                            pen=pg.mkPen(color=plot_color, width=1, style=Qt.DashLine), # Use plot_color
                            name=legend_label_for_this_curve # Set name for auto-legend
                        )
                    else:
                        # Tracer la courbe principale normalement
                        legend_label_for_this_curve = base_name
                        self.plot_widget.plot(
                            timestamps,
                            y_values.values,
                            pen=pg.mkPen(color=plot_color, width=2), # Use plot_color
                            name=legend_label_for_this_curve # Set name for auto-legend
                        )
                        
                        # Tracer les valeurs aberrantes si présentes (superposées avec une couleur différente)
                        if outlier_mask is not None and outlier_mask.any():
                            # Filtrer les timestamps et les valeurs pour les outliers
                            outlier_timestamps = [timestamps[i] for i in range(len(timestamps)) if i < len(outlier_mask) and outlier_mask.iloc[i]]
                            outlier_values = [y_values.iloc[i] for i in range(len(y_values)) if i < len(outlier_mask) and outlier_mask.iloc[i]]
                            
                            if outlier_values:
                                # Utiliser une couleur rouge vif pour les outliers
                                outlier_color = QColor(255, 0, 0)  # Rouge vif
                                
                                # Tracer les outliers avec un symbole distinct et une couleur vive
                                self.plot_widget.plot(
                                    outlier_timestamps,
                                    outlier_values,
                                    pen=None,  # Pas de ligne
                                    symbol='x',  # Symbole X
                                    symbolSize=12,
                                    symbolBrush=outlier_color,
                                    symbolPen=pg.mkPen(outlier_color, width=2),
                                    name=f"{base_name} (aberrant)"
                                )
                                
                    plotted_something = True
                    
                except Exception as e:
                    import traceback
                    print(f"Erreur lors du tracé de la colonne {col}:")
                    print(traceback.format_exc())
        
        # Ajouter la légende une fois toutes les courbes tracées
        # if legend_items: # Removed this logic block
        #     legend = self.plot_widget.addLegend()
        #     for curve, name in legend_items:
        #         legend.addItem(curve, name)
        if plotted_something:
            self.plot_widget.addLegend()
        
        # Configuration des axes
        self.plot_widget.setLabel('left', 'Température (°C)')
        self.plot_widget.setLabel('bottom', 'Temps')
        
        # Remplacer l'axe X standard par un axe de date
        date_axis = pg.DateAxisItem(orientation='bottom')
        self.plot_widget.setAxisItems({'bottom': date_axis})
        
        # Mise à jour automatique des limites du graphique
        self.plot_widget.autoRange()
        
    def _refresh_calculation_columns(self):
        """Met à jour la liste des colonnes disponibles pour les calculs"""
        if self.data is None:
            return
            
        # Mise à jour des colonnes disponibles pour les calculs
        sf_cols = [col for col in self.data.columns if col.startswith('SF_')]
        
        # Vérifier qu'il y a des colonnes SF_
        if not sf_cols:
            QMessageBox.warning(
                self,
                "Attention",
                "Aucune colonne SF_* n'a été trouvée dans les données. "
                "Les calculs ne pourront pas être effectués."
            )
            
    def _filter_temperatures(self):
        """Filtre les températures selon les seuils définis"""
        if self.data is None:
            return
            
        # Récupération des colonnes sélectionnées
        selected_cols = [item.text() for item in self.temp_cols_list.selectedItems()]
        if not selected_cols:
            # Si aucune colonne n'est sélectionnée, utiliser toutes les colonnes numériques
            numeric_cols = self.data.select_dtypes(include=[np.number]).columns
            selected_cols = [col for col in numeric_cols if col != 'TIMESTAMP']
            # Sélectionner automatiquement toutes les colonnes dans la liste
            for i in range(self.temp_cols_list.count()):
                item = self.temp_cols_list.item(i)
                if item.text() in selected_cols:
                    item.setSelected(True)

        if not selected_cols:
            QMessageBox.warning(self, "Attention", "Aucune colonne de température disponible")
            return
            
        min_temp = self.min_temp.value()
        max_temp = self.max_temp.value()
        
        # Sauvegarde des colonnes de température dans la configuration
        self.project_config['temp_columns'] = selected_cols
        self.project_config['min_temp'] = min_temp
        self.project_config['max_temp'] = max_temp
        
        # Mettre à jour la liste des colonnes dans l'onglet visualisation
        self._update_plot_columns_list()
        
        # Comptage des valeurs aberrantes avant filtrage
        total_outliers = 0
        outliers_by_col = {}
        for col in selected_cols:
            mask = (self.data[col] < min_temp) | (self.data[col] > max_temp)
            outliers = mask.sum()
            total_outliers += outliers
            outliers_by_col[col] = outliers
        
        if total_outliers == 0:
            QMessageBox.information(
                self,
                "Information",
                "Aucune valeur hors limites trouvée dans les colonnes sélectionnées."
            )
            return

        # Demande de confirmation avec détail par colonne
        confirmation_msg = f"Cette opération va remplacer {total_outliers} valeurs hors limites par NaN :\n\n"
        for col, count in outliers_by_col.items():
            if count > 0:
                confirmation_msg += f"- {col}: {count} valeurs\n"
        confirmation_msg += "\nVoulez-vous continuer ?"
        
        reply = QMessageBox.question(
            self,
            "Confirmation",
            confirmation_msg,
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No
        )
        
        if reply == QMessageBox.Yes:
            # Application du filtrage
            for col in selected_cols:
                mask = (self.data[col] < min_temp) | (self.data[col] > max_temp)
                if mask.any():
                    self.data.loc[mask, col] = np.nan
            
            # Mise à jour de l'interface
            self._update_data_preview()
            self._update_data_info()
            
            # Message de confirmation avec détail par colonne
            success_msg = "Filtrage terminé :\n\n"
            for col, count in outliers_by_col.items():
                if count > 0:
                    success_msg += f"- {col}: {count} valeurs remplacées par NaN\n"
            
            QMessageBox.information(
                self,
                "Succès",
                success_msg
            )
            
    def _detect_outliers(self):
        """Détecte les valeurs aberrantes en utilisant les modèles entraînés et des approches statistiques."""
        if not self.models:
            QMessageBox.warning(self, "Erreur", "Veuillez d'abord entraîner les modèles.")
            return

        # Vérifier que les statistiques des colonnes sont disponibles
        if not hasattr(self, 'column_stats') or not self.column_stats:
            QMessageBox.warning(self, "Erreur", "Les statistiques des colonnes ne sont pas disponibles. Veuillez ré-entraîner les modèles.")
            return

        selected_target_items = self.target_cols_list.selectedItems()
        if not selected_target_items:
            QMessageBox.warning(self, "Erreur", "Veuillez sélectionner au moins une colonne cible pour la détection.")
            return
            
        target_cols = [item.text() for item in selected_target_items if item.flags() & Qt.ItemIsSelectable]
        if not target_cols:
            QMessageBox.warning(self, "Erreur", "Veuillez sélectionner des colonnes cibles valides.")
            return
            
        # Déterminer quelle source de données utiliser
        current_source = self.model_data_source_combo.currentText()
        if current_source == "Données brutes":
            df_to_use = self.data
        else:
            if 't600' in self.results and self.results['t600'] is not None:
                df_to_use = self.results['t600']
            else:
                QMessageBox.warning(
                    self,
                    "Erreur",
                    "Les données T600 ne sont pas disponibles. Veuillez d'abord calculer T600 dans l'onglet Calculs."
                )
                return
        
        # Récupérer le seuil d'erreur relative
        rel_error_threshold = self.error_threshold.value()
                
        outliers_detected = 0
        total_count = 0
        
        # Créer une colonne pour les outliers s'il n'y en a pas, ou la réinitialiser
        if 'outlier_detected' in df_to_use.columns:
            df_to_use.drop('outlier_detected', axis=1, inplace=True)
        df_to_use['outlier_detected'] = False
            
        # Traiter chaque colonne cible sélectionnée
        for target_col in target_cols:
            # Vérifier que la colonne existe dans le dataframe
            if target_col not in df_to_use.columns:
                QMessageBox.warning(
                    self,
                    "Erreur", 
                    f"La colonne {target_col} n'est pas disponible dans les données."
                )
                continue
                
            # Vérifier que le modèle a été entraîné pour cette colonne
            if target_col not in self.models or target_col not in self.column_stats:
                QMessageBox.warning(
                    self,
                    "Erreur",
                    f"Le modèle ou les statistiques pour {target_col} ne sont pas disponibles. Veuillez d'abord entraîner un modèle."
                )
                continue
            
            # Récupérer les features utilisées pour ce modèle
            if 'selected_features' in self.column_stats[target_col]:
                # Utiliser les features sélectionnées
                feature_cols = self.column_stats[target_col]['selected_features']
                print(f"Utilisation des features sélectionnées pour {target_col}: {feature_cols}")
            else:
                # Utiliser toutes les features d'origine
                feature_cols = self.column_stats[target_col]['features']
            
            # Vérifier que toutes les features sont disponibles
            missing_cols = [col for col in feature_cols if col not in df_to_use.columns]
            if missing_cols:
                QMessageBox.warning(
                    self,
                    "Erreur", 
                    f"Les features suivantes ne sont pas disponibles pour {target_col}: {', '.join(missing_cols)}"
                )
                continue
            
            # Approche 1: Détection par seuils statistiques (IQR ou Z-score)
            # Récupérer les statistiques
            stats = self.column_stats[target_col]
            q1, q3, iqr = stats['q1'], stats['q3'], stats['iqr']
            mean, std = stats['mean'], stats['std']
            
            # Définir les seuils
            iqr_lower = q1 - 3.0 * iqr  # Plus permissif que lors de l'entraînement
            iqr_upper = q3 + 3.0 * iqr
            zscore_lower = mean - 3.0 * std
            zscore_upper = mean + 3.0 * std
            
            # Créer les masques pour chaque approche
            mask_iqr = (df_to_use[target_col] < iqr_lower) | (df_to_use[target_col] > iqr_upper)
            mask_zscore = (df_to_use[target_col] < zscore_lower) | (df_to_use[target_col] > zscore_upper)
            
            # Approche 2: Détection par erreur de prédiction du modèle
            # Préparation des données pour la prédiction
            X = df_to_use[feature_cols].fillna(df_to_use[feature_cols].mean())
            
            # Vérifier que le scaler existe
            if not hasattr(self, 'scalers') or target_col not in self.scalers:
                QMessageBox.warning(
                    self,
                    "Erreur",
                    f"Le scaler pour {target_col} n'est pas disponible. Veuillez ré-entraîner le modèle."
                )
                continue
                
            # Normalisation des données avec le même scaler que celui utilisé pour l'entraînement
            X_scaled = self.scalers[target_col].transform(X)
            
            # Obtenir le type de modèle
            model_type = self.column_stats[target_col].get('model_type', "RandomForest")
            
            if model_type == "ARIMA":
                # Pour ARIMA, on analyse la série temporelle pour détecter les anomalies
                try:
                    # Récupérer les paramètres
                    p = self.column_stats[target_col].get('p', 1)
                    d = self.column_stats[target_col].get('d', 1)
                    q = self.column_stats[target_col].get('q', 1)
                    window_size = self.column_stats[target_col].get('window', 48)
                    threshold = self.column_stats[target_col].get('threshold', 2.5)
                    auto_arima = self.column_stats[target_col].get('auto_arima', False)
                    
                    # Préparer les données chronologiques
                    ts_data = df_to_use[[target_col, 'TIMESTAMP']].dropna()
                    ts_data = ts_data.sort_values('TIMESTAMP')
                    
                    # Variables pour stocker les résultats
                    actual = df_to_use[target_col].values
                    mask_valid = ~pd.isna(actual)
                    mask_rel_error = np.zeros_like(actual, dtype=bool)
                    mask_abs_error = np.zeros_like(actual, dtype=bool)
                    error_percent = np.zeros_like(actual) * np.nan
                    error_abs = np.zeros_like(actual) * np.nan
                    
                    # Si les données sont insuffisantes, passer
                    if len(ts_data) < max(30, 3 * (p + d + q)):
                        print(f"Données insuffisantes pour ARIMA sur {target_col}")
                        continue
                    
                    # Approche par fenêtre glissante
                    anomalies_detected = 0
                    
                    # Diviser les données en fenêtres pour analyser localement
                    for start_idx in range(0, len(ts_data), window_size // 2):
                        end_idx = min(start_idx + window_size, len(ts_data))
                        
                        if end_idx - start_idx < max(20, 3 * (p + d + q)):
                            # Fenêtre trop petite pour un modèle significatif
                            continue
                        
                        window_data = ts_data.iloc[start_idx:end_idx].copy()
                        
                        # Vérifier s'il y a suffisamment de données pour l'ajustement
                        if window_data[target_col].dropna().shape[0] < 5:
                            continue
                            
                        # Si auto_arima est activé, essayer d'optimiser les paramètres
                        if auto_arima:
                            # Implémentation plus simple et plus stable
                            # Se concentrer sur des modèles ARIMA plus simples qui convergent mieux
                            best_aic = float('inf')
                            best_params = (p, d, q)
                            
                            # Réduire l'espace de recherche pour améliorer la stabilité
                            model_params = [
                                (1, 0, 1),  # Le plus simple, très stable
                                (1, 1, 1),  # Avec différenciation
                                (2, 0, 1),  # Plus de composants AR
                                (1, 0, 2),  # Plus de composants MA
                            ]
                            
                            for test_p, test_d, test_q in model_params:
                                try:
                                    # Augmenter le nombre d'itérations max et set_start_params
                                    test_model = ARIMA(window_data[target_col].values, 
                                                      order=(test_p, test_d, test_q))
                                    test_result = test_model.fit(maxiter=50, method='css')
                                    
                                    # Utiliser BIC au lieu de AIC (pénalise davantage les modèles complexes)
                                    if test_result.bic < best_aic:
                                        best_aic = test_result.bic
                                        best_params = (test_p, test_d, test_q)
                                except:
                                    # Ignorer les erreurs de convergence
                                    continue
                            
                            p, d, q = best_params
                            print(f"Paramètres ARIMA optimisés pour fenêtre dans {target_col}: p={p}, d={d}, q={q}")
                        
                        try:
                            # Ajustement du modèle ARIMA
                            model = ARIMA(window_data[target_col].values, order=(p, d, q))
                            result = model.fit()
                            
                            # Utiliser les résidus pour détecter les anomalies
                            residuals = result.resid[d:]  # Ignorer les points perdus par différenciation
                            mean_residual = np.mean(residuals)
                            std_residual = np.std(residuals)
                            
                            if std_residual > 0:
                                # Calculer les z-scores des résidus
                                zscore_residuals = np.abs(residuals - mean_residual) / std_residual
                                
                                # Identifier les anomalies
                                anomaly_indices = np.where(zscore_residuals > threshold)[0]
                                
                                if len(anomaly_indices) > 0:
                                    # Ajuster les indices pour tenir compte de la différenciation et du décalage de fenêtre
                                    adjusted_indices = anomaly_indices + d + start_idx
                                    
                                    # Marquer les anomalies
                                    for idx in adjusted_indices:
                                        if idx < len(window_data):
                                            orig_idx = window_data.index[idx - start_idx]
                                            if orig_idx < len(mask_rel_error):
                                                mask_rel_error[orig_idx] = True
                                                mask_abs_error[orig_idx] = True
                                                anomalies_detected += 1
                            
                            # Utiliser le modèle pour la prédiction
                            pred = result.predict(start=0, end=len(window_data)-1)
                            
                            # Calculer l'erreur absolue
                            abs_error = np.abs(pred - window_data[target_col].values)
                            
                            # Marquer les points avec erreur élevée comme anomalies
                            high_error_mask = abs_error > (std * threshold)
                            
                            for i, is_error in enumerate(high_error_mask):
                                if is_error:
                                    orig_idx = window_data.index[i]
                                    if orig_idx < len(mask_abs_error):
                                        mask_rel_error[orig_idx] = True
                                        mask_abs_error[orig_idx] = True
                                        anomalies_detected += 1
                                        
                        except Exception as e:
                            print(f"Erreur lors de l'ajustement ARIMA pour {target_col} dans la fenêtre {start_idx}-{end_idx}: {str(e)}")
                    
                    print(f"ARIMA: {anomalies_detected} anomalies détectées pour {target_col}")
                    
                except Exception as e:
                    print(f"Erreur globale avec ARIMA pour {target_col}: {str(e)}")
                    import traceback
                    traceback.print_exc()
                    
                    # En cas d'erreur, initialiser les masques vides
                    actual = df_to_use[target_col].values
                    mask_valid = ~pd.isna(actual)
                    mask_rel_error = np.zeros_like(actual, dtype=bool)
                    mask_abs_error = np.zeros_like(actual, dtype=bool)
                    error_percent = np.zeros_like(actual) * np.nan
                    error_abs = np.zeros_like(actual) * np.nan
            
            elif model_type == "IsolationForest":
                # Pour Isolation Forest, la prédiction est directement un score d'anomalie
                # -1 pour les anomalies, 1 pour les valeurs normales
                anomaly_scores = self.models[target_col].decision_function(X_scaled)
                anomaly_predictions = self.models[target_col].predict(X_scaled)
                
                # Conversion des prédictions (-1 = anomalie, 1 = normal) en masque booléen
                mask_anomalies = anomaly_predictions == -1
                
                # Utiliser directement le score d'anomalie pour les masques
                # Plus le score est négatif, plus c'est une anomalie forte
                mask_rel_error = mask_anomalies
                mask_abs_error = mask_anomalies
                
                # Pour compatibilité avec le reste du code
                actual = df_to_use[target_col].values
                mask_valid = ~pd.isna(actual)
                error_percent = np.zeros_like(actual) * np.nan
                error_abs = np.zeros_like(actual) * np.nan
                
                # Afficher des informations sur la détection
                print(f"IsolationForest: {mask_anomalies.sum()} anomalies détectées pour {target_col}")
                
            elif model_type == "LOF":
                # Pour Local Outlier Factor, utiliser les scores d'anomalie
                # Plus le score est négatif, plus c'est une anomalie
                try:
                    anomaly_scores = self.models[target_col].decision_function(X_scaled)
                    # Convertir les scores en outliers selon le seuil
                    # Scores proches de -1 sont des anomalies, proches de 1 sont normaux
                    threshold = -self.lof_contamination.value()  # Adaptation du seuil
                    mask_anomalies = anomaly_scores < threshold
                    
                    # Utiliser ces masques pour la détection
                    mask_rel_error = mask_anomalies
                    mask_abs_error = mask_anomalies
                    
                    # Pour compatibilité avec le reste du code
                    actual = df_to_use[target_col].values
                    mask_valid = ~pd.isna(actual)
                    error_percent = np.zeros_like(actual) * np.nan
                    error_abs = np.zeros_like(actual) * np.nan
                    
                    # Afficher des informations sur la détection
                    print(f"LOF: {mask_anomalies.sum()} anomalies détectées pour {target_col}")
                    
                except Exception as e:
                    print(f"Erreur lors de la détection LOF: {str(e)}")
                    # Créer des masques vides en cas d'erreur
                    actual = df_to_use[target_col].values
                    mask_valid = ~pd.isna(actual)
                    mask_rel_error = np.zeros_like(actual, dtype=bool)
                    mask_abs_error = np.zeros_like(actual, dtype=bool)
                    error_percent = np.zeros_like(actual) * np.nan
                    error_abs = np.zeros_like(actual) * np.nan
                
            elif model_type == "TrendAnalysis":
                # Pour l'analyse de tendance, utiliser les statistiques cycliques
                # pour détecter les anomalies
                try:
                    # Obtenir les paramètres et les données
                    trend_method = self.column_stats[target_col].get('trend_method', "Décomposition saisonnière")
                    window_size = self.column_stats[target_col].get('window_size', 24)
                    threshold = self.column_stats[target_col].get('threshold', 3.0)
                    
                    # Extraire les séries temporelles
                    data_series = df_to_use[target_col].dropna()
                    timestamps = df_to_use['TIMESTAMP'].loc[data_series.index]
                    
                    # Initialiser les masques
                    actual = df_to_use[target_col].values
                    mask_valid = ~pd.isna(actual)
                    mask_rel_error = np.zeros_like(actual, dtype=bool)
                    mask_abs_error = np.zeros_like(actual, dtype=bool)
                    error_percent = np.zeros_like(actual) * np.nan
                    error_abs = np.zeros_like(actual) * np.nan
                    
                    if trend_method == "Décomposition saisonnière" or trend_method == "Motif cyclique":
                        # Utiliser le modèle cyclique pour la détection
                        if 'points_per_day' in self.column_stats[target_col]:
                            points_per_day = self.column_stats[target_col]['points_per_day']
                            
                            # Détection basée sur le cycle
                            if trend_method == "Décomposition saisonnière" and 'cycle_stats' in self.column_stats[target_col]:
                                cycle_stats = self.column_stats[target_col]['cycle_stats']
                                
                                # Pour chaque point, vérifier s'il est dans les limites du cycle
                                for i, value in enumerate(data_series):
                                    if pd.isna(value):
                                        continue
                                        
                                    # Déterminer la position dans le cycle
                                    pos = i % points_per_day
                                    if pos < len(cycle_stats):
                                        stats = cycle_stats[pos]
                                        mean = stats['mean']
                                        std = stats['std']
                                        
                                        # Vérifier si la valeur est aberrante
                                        if std > 0:
                                            z_score = abs(value - mean) / std
                                            if z_score > threshold:
                                                # Marquer comme anomalie
                                                idx = data_series.index[i]
                                                if idx < len(mask_rel_error):
                                                    mask_rel_error[idx] = True
                                                    mask_abs_error[idx] = True
                                                    
                            elif trend_method == "Motif cyclique" and 'cycle_template' in self.column_stats[target_col]:
                                cycle_template = self.column_stats[target_col]['cycle_template']
                                cycle_std = self.column_stats[target_col]['cycle_std']
                                
                                # Pour chaque point, comparer au modèle de cycle
                                for i, value in enumerate(data_series):
                                    if pd.isna(value):
                                        continue
                                        
                                    # Déterminer la position dans le cycle
                                    pos = i % points_per_day
                                    if pos < len(cycle_template) and not np.isnan(cycle_template[pos]):
                                        expected = cycle_template[pos]
                                        std_val = cycle_std[pos] if cycle_std[pos] > 0 else std
                                        
                                        # Vérifier si la valeur est aberrante
                                        if abs(value - expected) > threshold * std_val:
                                            # Marquer comme anomalie
                                            idx = data_series.index[i]
                                            if idx < len(mask_rel_error):
                                                mask_rel_error[idx] = True
                                                mask_abs_error[idx] = True
                    
                    elif trend_method == "Détection de forme":
                        # Cette méthode est plus sensible aux anomalies de forme et amplitude
                        if 'points_per_day' in self.column_stats[target_col]:
                            points_per_day = self.column_stats[target_col]['points_per_day']
                            
                            # Récupérer la sensibilité pour ajuster la détection
                            sensitivity_factor = self.sensitivity.value()
                            # Plus le facteur est bas, plus la méthode est sensible
                            
                            # Analyser les cycles par segments pour détecter les anomalies de forme
                            if len(data_series) >= 2 * points_per_day:
                                
                                # Diviser les données en cycles
                                num_full_cycles = len(data_series) // points_per_day
                                cycles = []
                                
                                for c in range(num_full_cycles):
                                    start = c * points_per_day
                                    end = start + points_per_day
                                    if end <= len(data_series):
                                        cycle_data = data_series.iloc[start:end].values
                                        cycles.append(cycle_data)
                                
                                # Calculer les caractéristiques de chaque cycle
                                cycle_features = []
                                
                                for cycle in cycles:
                                    if not np.isnan(cycle).all():
                                        # Caractéristiques du cycle
                                        valid_data = cycle[~np.isnan(cycle)]
                                        features = {
                                            'min': np.nanmin(cycle),
                                            'max': np.nanmax(cycle),
                                            'mean': np.nanmean(cycle),
                                            'std': np.nanstd(cycle),
                                            'range': np.nanmax(cycle) - np.nanmin(cycle),
                                            'area': np.nansum(cycle),  # Aire sous la courbe
                                            # Calculer la "forme" du cycle avec ses dérivées
                                            'deriv_mean': np.nanmean(np.diff(cycle)),
                                            'deriv_std': np.nanstd(np.diff(cycle)) if len(valid_data) > 1 else 0,
                                        }
                                        cycle_features.append(features)
                                
                                # Calculer les statistiques des caractéristiques
                                if cycle_features:
                                    feature_stats = {}
                                    for key in cycle_features[0].keys():
                                        values = [f[key] for f in cycle_features if not np.isnan(f[key])]
                                        if values:
                                            feature_stats[key] = {
                                                'mean': np.mean(values),
                                                'std': np.std(values) if len(values) > 1 else 1.0
                                            }
                                    
                                    # Détecter les cycles anormaux basés sur plusieurs critères
                                    for c, features in enumerate(cycle_features):
                                        # Score d'anomalie combinant plusieurs caractéristiques
                                        anomaly_score = 0
                                        
                                        for key in features.keys():
                                            if key in feature_stats:
                                                mean = feature_stats[key]['mean']
                                                std = feature_stats[key]['std']
                                                if std > 0:
                                                    # Z-score pour cette caractéristique
                                                    z_score = abs(features[key] - mean) / std
                                                    anomaly_score += z_score
                                        
                                        # Normaliser le score
                                        anomaly_score /= len(features)
                                        
                                        # Comparaison avec cycles voisins (plus sensible aux changements locaux)
                                        if c > 0 and c < len(cycle_features) - 1:
                                            prev_cycle = cycle_features[c-1]
                                            next_cycle = cycle_features[c+1]
                                            
                                            # Score de changement local (différence avec les cycles adjacents)
                                            local_change_score = 0
                                            count = 0
                                            
                                            for key in features.keys():
                                                if key in prev_cycle and key in next_cycle:
                                                    # Différence relative avec moyenne des cycles adjacents
                                                    adj_mean = (prev_cycle[key] + next_cycle[key]) / 2
                                                    if abs(adj_mean) > 1e-6:  # Éviter division par zéro
                                                        rel_diff = abs(features[key] - adj_mean) / abs(adj_mean)
                                                        local_change_score += rel_diff
                                                        count += 1
                                            
                                            if count > 0:
                                                local_change_score /= count
                                                # Donner plus de poids à ce score pour détecter des anomalies subtiles
                                                anomaly_score = max(anomaly_score, local_change_score * 2)
                                        
                                        # Si le score dépasse le seuil ajusté par la sensibilité,
                                        # marquer tout le cycle comme anormal
                                        if anomaly_score > threshold / sensitivity_factor:
                                            # Marquer tous les points du cycle
                                            cycle_start = c * points_per_day
                                            cycle_end = min(cycle_start + points_per_day, len(data_series))
                                            
                                            for i in range(cycle_start, cycle_end):
                                                idx = data_series.index[i]
                                                if idx < len(mask_rel_error):
                                                    mask_rel_error[idx] = True
                                                    mask_abs_error[idx] = True
                                            
                                            print(f"Cycle anormal détecté: {c}, score: {anomaly_score:.2f}")
                                        
                                # Détection spécifique des anomalies de forme (particulièrement pour les cycles compressés/étirés)
                                # Cette approche est spécialement adaptée pour détecter les anomalies comme celle encadrée en rouge
                                
                                # Identifier la forme typique en normalisant les cycles
                                if len(cycles) >= 3:  # Besoin d'au moins 3 cycles pour comparer
                                    # Normaliser chaque cycle (mettre à l'échelle entre 0 et 1)
                                    norm_cycles = []
                                    for cycle in cycles:
                                        if not np.isnan(cycle).all():
                                            min_val = np.nanmin(cycle)
                                            max_val = np.nanmax(cycle)
                                            if max_val > min_val:  # Éviter division par zéro
                                                norm_cycle = (cycle - min_val) / (max_val - min_val)
                                                norm_cycles.append(norm_cycle)
                                            else:
                                                norm_cycles.append(np.zeros_like(cycle))
                                    
                                    if norm_cycles:
                                        # Calculer la forme moyenne (modèle)
                                        template = np.zeros(points_per_day)
                                        count = np.zeros(points_per_day)
                                        
                                        for cycle in norm_cycles:
                                            valid_mask = ~np.isnan(cycle)
                                            template[valid_mask] += cycle[valid_mask]
                                            count[valid_mask] += 1
                                        
                                        # Forme moyenne
                                        template = np.where(count > 0, template / count, np.nan)
                                        
                                        # Calculer l'écart avec la forme pour chaque cycle
                                        for c, norm_cycle in enumerate(norm_cycles):
                                            # Écart quadratique moyen
                                            mse = np.nanmean((norm_cycle - template)**2)
                                            
                                            # Si l'écart dépasse le seuil, marquer comme anomalie
                                            if mse > 0.15 / sensitivity_factor:  # Seuil adaptatif
                                                # Marquer tout le cycle
                                                cycle_start = c * points_per_day
                                                cycle_end = min(cycle_start + points_per_day, len(data_series))
                                                
                                                for i in range(cycle_start, cycle_end):
                                                    idx = data_series.index[i]
                                                    if idx < len(mask_rel_error):
                                                        mask_rel_error[idx] = True
                                                        mask_abs_error[idx] = True
                                                
                                                print(f"Cycle avec forme anormale détecté: {c}, MSE: {mse:.4f}")
                                
                                # Approche complémentaire: détecter les points fortement divergents dans leur contexte local
                                # Utile pour identifier les cycles qui commencent ou se terminent anormalement
                                window_size = min(5, points_per_day // 10) if points_per_day > 10 else 2
                                
                                for i in range(window_size, len(data_series) - window_size):
                                    if pd.isna(data_series.iloc[i]):
                                        continue
                                        
                                    # Calculer les statistiques de la fenêtre locale
                                    window_vals = data_series.iloc[i-window_size:i+window_size+1].dropna()
                                    if len(window_vals) >= 3:
                                        window_mean = window_vals.mean()
                                        window_std = window_vals.std()
                                        
                                        if window_std > 0:
                                            # Calculer le z-score local
                                            local_z_score = abs(data_series.iloc[i] - window_mean) / window_std
                                            
                                            # Détecter les anomalies locales avec sensibilité ajustée
                                            if local_z_score > 2.5 / sensitivity_factor:
                                                idx = data_series.index[i]
                                                if idx < len(mask_rel_error):
                                                    mask_rel_error[idx] = True
                                                    mask_abs_error[idx] = True
                    
                    elif trend_method == "Dérivée":
                        # Détection basée sur les variations brusques (dérivée)
                        # Calculer la dérivée de la série temporelle
                        if len(data_series) > 1:
                            diffs = data_series.diff().fillna(0)
                            
                            # Calculer la moyenne et l'écart-type des différences
                            mean_diff = diffs.mean()
                            std_diff = diffs.std() if diffs.std() > 0 else 1.0
                            
                            # Détecter les variations anormales
                            for i, diff in enumerate(diffs):
                                if abs(diff - mean_diff) > threshold * std_diff:
                                    # Marquer comme anomalie
                                    idx = data_series.index[i]
                                    if idx < len(mask_rel_error):
                                        mask_rel_error[idx] = True
                                        mask_abs_error[idx] = True
                    
                    # Afficher les informations de détection
                    anomaly_count = mask_rel_error.sum()
                    print(f"Analyse de tendance ({trend_method}): {anomaly_count} anomalies détectées pour {target_col}")
                
                except Exception as e:
                    print(f"Erreur lors de l'analyse de tendance pour la détection: {str(e)}")
                    # En cas d'erreur, utiliser des masques vides
                    actual = df_to_use[target_col].values
                    mask_valid = ~pd.isna(actual)
                    mask_rel_error = np.zeros_like(actual, dtype=bool)
                    mask_abs_error = np.zeros_like(actual, dtype=bool)
                    error_percent = np.zeros_like(actual) * np.nan
                    error_abs = np.zeros_like(actual) * np.nan
                
            else:  # RandomForest
                # Utilisation du modèle pour prédire les valeurs
                predicted = self.models[target_col].predict(X_scaled)
                
                # Calcul de l'erreur relative (en pourcentage) et absolue
                actual = df_to_use[target_col].values
                mask_valid = ~pd.isna(actual)  # Masque pour les valeurs non-NA
                
                # Erreur relative (avec protection contre division par zéro)
                error_percent = np.zeros_like(actual) * np.nan
                error_percent[mask_valid] = np.abs(predicted[mask_valid] - actual[mask_valid]) / (np.abs(actual[mask_valid]) + 1e-8) * 100
                
                # Erreur absolue
                error_abs = np.abs(predicted - actual)
                
                # Seuil d'erreur absolue basé sur l'écart-type
                abs_error_threshold = std * 2.0  # 2 fois l'écart-type
                
                # Masques pour les erreurs
                mask_rel_error = error_percent > rel_error_threshold
                mask_abs_error = error_abs > abs_error_threshold
            
            # Combiner les différentes approches (Union logique)
            # Une valeur est aberrante si elle est détectée par au moins une méthode
            combined_mask = mask_iqr | mask_zscore | (mask_rel_error & mask_valid) | (mask_abs_error & mask_valid)
            
            # Mise à jour de la colonne des outliers
            df_to_use.loc[combined_mask, 'outlier_detected'] = True
            
            # Comptage des outliers détectés
            current_outliers = combined_mask.sum()
            current_total = np.sum(~np.isnan(df_to_use[target_col]))
            
            outliers_detected += current_outliers
            total_count += current_total
            
            # Afficher des statistiques par colonne
            if current_outliers > 0:
                msg = (f"Colonne {target_col}: {current_outliers}/{current_total} valeurs aberrantes détectées "
                      f"({current_outliers/current_total*100:.2f}%)")
                print(msg)
                
                # Détail par méthode de détection
                n_iqr = mask_iqr.sum()
                n_zscore = mask_zscore.sum()
                n_rel_err = (mask_rel_error & mask_valid).sum()
                n_abs_err = (mask_abs_error & mask_valid).sum()
                
                print(f"  - Par IQR: {n_iqr}")
                print(f"  - Par Z-score: {n_zscore}")
                print(f"  - Par erreur relative: {n_rel_err}")
                print(f"  - Par erreur absolue: {n_abs_err}")
            
        # Mise à jour des données
        if current_source == "Données brutes":
            self.data = df_to_use
        else:
            self.results['t600'] = df_to_use
            
        # Mise à jour du graphique pour visualiser la première colonne
        if target_cols:
            self.data_source_combo.setCurrentText("Données principales")
            self.plot_cols_list.clear()
            self.plot_cols_list.addItems(target_cols)
            
            # Sélectionner automatiquement les colonnes pour visualisation
            for i in range(self.plot_cols_list.count()):
                item = self.plot_cols_list.item(i)
                if item.text() in target_cols:
                    item.setSelected(True)
                    
            # Mettre à jour le graphique
            self._update_plot()
        
        # Calcul du pourcentage d'outliers si possible
        if total_count > 0:
            outlier_percent = outliers_detected / total_count * 100
            info_text = (f"Analyse terminée. {outliers_detected}/{total_count} valeurs "
                       f"({outlier_percent:.2f}%) ont été identifiées comme aberrantes.\n"
                       f"Utilisez la visualisation pour vérifier les résultats avant suppression.")
        else:
            info_text = "Analyse terminée. Aucune valeur valide trouvée pour l'analyse."
            
        self.model_info.setText(info_text)
        
        # Basculer vers l'onglet de visualisation pour montrer les anomalies
        for i in range(self.tabs.count()):
            if self.tabs.tabText(i) == "Visualisation":
                self.tabs.setCurrentIndex(i)
                break
        
        # Affichage d'un message de confirmation
        QMessageBox.information(self, "Détection terminée", info_text)
    
    def _remove_outliers(self):
        """Supprime les valeurs aberrantes détectées"""
        if not self.models:
            QMessageBox.warning(self, "Erreur", "Veuillez d'abord entraîner un modèle")
            return
            
        # Vérifier si la détection d'outliers a été faite
        if 'outlier_detected' not in self.data.columns:
            QMessageBox.warning(
                self, 
                "Erreur", 
                "Veuillez d'abord détecter les valeurs aberrantes avec le bouton 'Détecter les valeurs aberrantes'"
            )
            return
            
        # Déterminer quelle source de données utiliser
        current_source = self.model_data_source_combo.currentText()
        if current_source == "Données brutes":
            df_to_use = self.data
        else:
            if 't600' in self.results and self.results['t600'] is not None:
                df_to_use = self.results['t600']
            else:
                QMessageBox.warning(
                    self,
                    "Erreur",
                    "Les données T600 ne sont pas disponibles. Veuillez d'abord calculer T600 dans l'onglet Calculs."
                )
                return
                
        # Récupération des colonnes cibles
        selected_target_items = self.target_cols_list.selectedItems()
        if not selected_target_items:
            QMessageBox.warning(self, "Erreur", "Veuillez sélectionner au moins une colonne cible.")
            return
            
        target_cols = [item.text() for item in selected_target_items if item.flags() & Qt.ItemIsSelectable]
        if not target_cols:
            QMessageBox.warning(self, "Erreur", "Veuillez sélectionner des colonnes cibles valides.")
            return
            
        # Masque pour les valeurs aberrantes
        mask_outliers = df_to_use['outlier_detected'] == True
        outlier_count = mask_outliers.sum()
        
        if outlier_count == 0:
            QMessageBox.information(self, "Information", "Aucune valeur aberrante détectée.")
            return
            
        # Mise en NA des valeurs aberrantes pour chaque colonne cible
        cols_cleaned = 0
        outliers_removed = 0
        
        for target_col in target_cols:
            # Vérifier que la colonne existe
            if target_col not in df_to_use.columns:
                QMessageBox.warning(self, "Erreur", f"La colonne {target_col} n'existe pas dans les données")
                continue
                
            # Compter les outliers dans cette colonne
            col_outliers = mask_outliers & ~df_to_use[target_col].isna()
            col_outlier_count = col_outliers.sum()
            
            if col_outlier_count == 0:
                continue
                
            # Remplacer les valeurs aberrantes par NA
            df_to_use.loc[col_outliers, target_col] = np.nan
            outliers_removed += col_outlier_count
            cols_cleaned += 1
            
        # Suppression de la colonne outlier_detected
        df_to_use.drop('outlier_detected', axis=1, inplace=True)
        
        # Mise à jour des données
        if current_source == "Données brutes":
            self.data = df_to_use
        else:
            self.results['t600'] = df_to_use
            
        # Mise à jour de l'interface
        self._update_data_preview()
        self._refresh_plot_columns()
        
        
        # Mise à jour de l'information sur le modèle
        info_text = f"Nettoyage terminé. {outliers_removed} valeurs aberrantes ont été remplacées par NA dans {cols_cleaned} colonne(s)."
        self.model_info.setText(info_text)
        
        # Affichage d'un message de confirmation
        QMessageBox.information(self, "Nettoyage terminé", info_text)
    
    def _find_missing_segments(self, mask):
        """Trouve les segments continus de valeurs manquantes"""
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
        
    def _calculate_tslope(self):
        """Calcule le Tslope pour toutes les colonnes SF_ avec option de calcul parallèle en utilisant un thread"""
        if self.data is None:
            QMessageBox.warning(self, "Attention", "Veuillez d'abord charger des données.")
            return
            
        # Vérifier si un calcul est déjà en cours
        if hasattr(self, 'tslope_worker') and self.tslope_worker.isRunning():
            QMessageBox.warning(self, "Attention", "Un calcul Tslope est déjà en cours. Veuillez patienter.")
            return
            
        # Détecter les types de capteurs présents
        sf_cols = [col for col in self.data.columns if col.startswith('SF_')]
        tc_cols = [col for col in self.data.columns if col.startswith('TC_')]
        data_size = len(self.data)
        
        if not sf_cols and not tc_cols:
            QMessageBox.warning(self, "Attention", "Aucune colonne SF_ ou TC_ n'a été trouvée dans les données.")
            return
            
        try:
            # Configuration automatique optimale
            optimal_processes = calculations.get_optimal_process_count(data_size)
            
            # Déterminer automatiquement s'il faut utiliser le calcul parallèle
            if data_size < 5000:
                # Petites données : calcul séquentiel
                use_parallel = False
                n_processes = 1
                calculation_mode = "séquentiel"
            elif data_size < 20000:
                # Données moyennes : calcul parallèle optimisé
                use_parallel = True
                n_processes = optimal_processes
                calculation_mode = "parallèle optimisé"
            else:
                # Grandes données : calcul parallèle maximal
                use_parallel = True
                n_processes = optimal_processes
                calculation_mode = "parallèle maximal"
            
            # Mettre à jour l'affichage du nombre de processus
            self.n_processes_display.setText(f"Processus utilisés : {n_processes}")
            
            # Log de la configuration automatique
            self._log(f"Configuration automatique Tslope : {data_size:,} lignes → {calculation_mode} ({n_processes} processus)")
            
            # Désactiver le bouton et afficher la progression
            self.tslope_btn.setEnabled(False)
            self.tslope_btn.setText("Calcul en cours...")
            self.tslope_progress_bar.setVisible(True)
            self.tslope_progress_bar.setValue(0)
            self.tslope_status_label.setVisible(True)
            self.tslope_status_label.setText("Préparation du calcul...")
            
            # Créer et configurer le worker thread
            self.tslope_worker = tslope_worker.TslopeCalculationWorker(
                self.data, sf_cols, tc_cols, use_parallel, n_processes, calculation_mode
            )
            
            # Connecter les signaux
            self.tslope_worker.calculation_completed.connect(self._on_tslope_calculation_completed)
            self.tslope_worker.error_occurred.connect(self._on_tslope_calculation_error)
            self.tslope_worker.progress_updated.connect(self._on_tslope_progress_updated)
            self.tslope_worker.progress_value.connect(self._on_tslope_progress_value)
            
            # Démarrer le calcul en arrière-plan
            self.tslope_worker.start()
            
        except Exception as e:
            self._log(f"Tslope: erreur {str(e)}")
            QMessageBox.critical(self, "Erreur", f"Erreur lors du démarrage du calcul Tslope: {str(e)}")
            import traceback
            print(traceback.format_exc())
    
    def _on_tslope_calculation_completed(self, result, message):
        """Appelé quand le calcul Tslope est terminé avec succès"""
        try:
            # Mise à jour des résultats
            self._update_calculation_table(result, self.tslope_table)
            self.results['tslope'] = result
            
            # Mettre à jour le sélecteur de sources de données
            self._update_data_source_selector()
            
            # Mettre à jour la liste des résultats disponibles
            self._update_available_results()
            
            # Calculer les statistiques pour l'affichage
            tslope_cols = [col for col in result.columns if col.startswith('Tslope_')]
            data_size = len(self.data)
            method_str = "parallèle" if hasattr(self, 'tslope_worker') and self.tslope_worker.use_parallel else "séquentiel"
            
            # Réactiver l'interface
            self.tslope_btn.setEnabled(True)
            self.tslope_btn.setText("Calculer Tslope")
            self.tslope_progress_bar.setVisible(False)
            self.tslope_status_label.setVisible(False)
            
            # Log du succès sans popup
            self._log(f"Tslope: terminé ({method_str}), colonnes={len(tslope_cols)}, lignes={data_size:,}")
            
        except Exception as e:
            self._log(f"Erreur lors de la finalisation du calcul Tslope: {str(e)}")
            QMessageBox.critical(self, "Erreur", f"Erreur lors de la finalisation du calcul Tslope: {str(e)}")
    
    def _on_tslope_calculation_completed_for_baseline(self, result, message):
        """Appelé quand le calcul Tslope est terminé avec succès et qu'on doit continuer avec Baseline"""
        try:
            # Mise à jour des résultats Tslope
            self._update_calculation_table(result, self.tslope_table)
            self.results['tslope'] = result
            
            # Mettre à jour le sélecteur de sources de données
            self._update_data_source_selector()
            
            # Mettre à jour la liste des résultats disponibles
            self._update_available_results()
            
            # Calculer les statistiques pour l'affichage
            tslope_cols = [col for col in result.columns if col.startswith('Tslope_')]
            data_size = len(self.data)
            method_str = "parallèle" if hasattr(self, 'tslope_worker') and self.tslope_worker.use_parallel else "séquentiel"
            
            # Réactiver l'interface Tslope
            self.tslope_btn.setEnabled(True)
            self.tslope_btn.setText("Calculer Tslope")
            self.tslope_progress_bar.setVisible(False)
            self.tslope_status_label.setVisible(False)
            
            # Log du succès
            self._log(f"Tslope: terminé ({method_str}), colonnes={len(tslope_cols)}, lignes={data_size:,} - Lancement automatique de Baseline")
            
            # Maintenant lancer automatiquement le calcul Baseline
            self._calculate_baseline_after_tslope()
            
        except Exception as e:
            self._log(f"Erreur lors de la finalisation du calcul Tslope pour Baseline: {str(e)}")
            QMessageBox.critical(self, "Erreur", f"Erreur lors de la finalisation du calcul Tslope pour Baseline: {str(e)}")
    
    def _on_tslope_calculation_completed_for_delta(self, result, message):
        """Appelé quand le calcul Tslope est terminé avec succès et qu'on doit continuer avec Baseline puis Delta T"""
        try:
            # Mise à jour des résultats Tslope
            self._update_calculation_table(result, self.tslope_table)
            self.results['tslope'] = result
            
            # Mettre à jour le sélecteur de sources de données
            self._update_data_source_selector()
            
            # Mettre à jour la liste des résultats disponibles
            self._update_available_results()
            
            # Calculer les statistiques pour l'affichage
            tslope_cols = [col for col in result.columns if col.startswith('Tslope_')]
            data_size = len(self.data)
            method_str = "parallèle" if hasattr(self, 'tslope_worker') and self.tslope_worker.use_parallel else "séquentiel"
            
            # Réactiver l'interface Tslope
            self.tslope_btn.setEnabled(True)
            self.tslope_btn.setText("Calculer Tslope")
            self.tslope_progress_bar.setVisible(False)
            self.tslope_status_label.setVisible(False)
            
            # Log du succès
            self._log(f"Tslope: terminé ({method_str}), colonnes={len(tslope_cols)}, lignes={data_size:,} - Lancement automatique de Baseline puis Delta T")
            
            # Maintenant lancer automatiquement le calcul Baseline puis Delta T
            self._calculate_baseline_after_tslope_for_delta()
            
        except Exception as e:
            self._log(f"Erreur lors de la finalisation du calcul Tslope pour Delta T: {str(e)}")
            QMessageBox.critical(self, "Erreur", f"Erreur lors de la finalisation du calcul Tslope pour Delta T: {str(e)}")
    
    def _calculate_baseline_after_tslope(self):
        """Lance le calcul Baseline après que Tslope soit terminé"""
        try:
            # Maintenant on a forcément le tslope disponible
            tslope_data = self.results['tslope']
            
            # Pattern complet pour la baseline avec remise à zéro à 300s et 600s
            pattern = self._get_timestamp_pattern()
            
            # Configuration automatique du parallélisme
            data_size = len(self.data)
            optimal_processes = calculations.get_optimal_process_count(data_size)
            
            # Déterminer automatiquement s'il faut utiliser le calcul parallèle
            if data_size < 5000:
                use_parallel = False
                n_processes = 1
            else:
                use_parallel = True
                n_processes = optimal_processes
            
            # Mettre à jour l'affichage du nombre de processus
            self.baseline_processes_display.setText(f"Processus utilisés : {n_processes}")
            
            # Log de la configuration automatique
            self._log(f"Configuration automatique Baseline : {data_size:,} lignes → {'parallèle' if use_parallel else 'séquentiel'} ({n_processes} processus)")
            
            # Désactiver le bouton et afficher la progression
            self.baseline_btn.setEnabled(False)
            self.baseline_btn.setText("Calcul en cours...")
            self.baseline_progress_bar.setVisible(True)
            self.baseline_progress_bar.setValue(0)
            self.baseline_status_label.setVisible(True)
            self.baseline_status_label.setText("Préparation du calcul Baseline...")
            
            # Créer et configurer le worker thread
            self.baseline_worker = calculation_workers.BaselineCalculationWorker(
                self.data, tslope_data, pattern, use_parallel, n_processes
            )
            
            # Connecter les signaux
            self.baseline_worker.calculation_completed.connect(self._on_baseline_calculation_completed)
            self.baseline_worker.error_occurred.connect(self._on_baseline_calculation_error)
            self.baseline_worker.progress_updated.connect(self._on_baseline_progress_updated)
            self.baseline_worker.progress_value.connect(self._on_baseline_progress_value)
            
            # Démarrer le calcul en arrière-plan
            self.baseline_worker.start()
            
        except Exception as e:
            self._log(f"Erreur lors du lancement automatique de Baseline: {str(e)}")
            QMessageBox.critical(self, "Erreur", f"Erreur lors du lancement automatique de Baseline: {str(e)}")
    
    def _calculate_baseline_after_tslope_for_delta(self):
        """Lance le calcul Baseline après que Tslope soit terminé, puis Delta T"""
        try:
            # Maintenant on a forcément le tslope disponible
            tslope_data = self.results['tslope']
            
            # Pattern complet pour la baseline avec remise à zéro à 300s et 600s
            pattern = self._get_timestamp_pattern()
            
            # Configuration automatique du parallélisme
            data_size = len(self.data)
            optimal_processes = calculations.get_optimal_process_count(data_size)
            
            # Déterminer automatiquement s'il faut utiliser le calcul parallèle
            if data_size < 5000:
                use_parallel = False
                n_processes = 1
            else:
                use_parallel = True
                n_processes = optimal_processes
            
            # Mettre à jour l'affichage du nombre de processus
            self.baseline_processes_display.setText(f"Processus utilisés : {n_processes}")
            
            # Log de la configuration automatique
            self._log(f"Configuration automatique Baseline : {data_size:,} lignes → {'parallèle' if use_parallel else 'séquentiel'} ({n_processes} processus)")
            
            # Désactiver le bouton et afficher la progression
            self.baseline_btn.setEnabled(False)
            self.baseline_btn.setText("Calcul en cours...")
            self.baseline_progress_bar.setVisible(True)
            self.baseline_progress_bar.setValue(0)
            self.baseline_status_label.setVisible(True)
            self.baseline_status_label.setText("Préparation du calcul Baseline...")
            
            # Créer et configurer le worker thread
            self.baseline_worker = calculation_workers.BaselineCalculationWorker(
                self.data, tslope_data, pattern, use_parallel, n_processes
            )
            
            # Connecter les signaux
            self.baseline_worker.calculation_completed.connect(self._on_baseline_calculation_completed_for_delta)
            self.baseline_worker.error_occurred.connect(self._on_baseline_calculation_error)
            self.baseline_worker.progress_updated.connect(self._on_baseline_progress_updated)
            self.baseline_worker.progress_value.connect(self._on_baseline_progress_value)
            
            # Démarrer le calcul en arrière-plan
            self.baseline_worker.start()
            
        except Exception as e:
            self._log(f"Erreur lors du lancement automatique de Baseline pour Delta T: {str(e)}")
            QMessageBox.critical(self, "Erreur", f"Erreur lors du lancement automatique de Baseline pour Delta T: {str(e)}")
    
    def _on_tslope_calculation_error(self, error_message):
        """Appelé quand une erreur survient pendant le calcul Tslope"""
        self._log(f"Tslope: erreur {error_message}")
        
        # Réactiver l'interface
        self.tslope_btn.setEnabled(True)
        self.tslope_btn.setText("Calculer Tslope")
        self.tslope_progress_bar.setVisible(False)
        self.tslope_status_label.setVisible(False)
        
        QMessageBox.critical(self, "Erreur", f"Erreur lors du calcul du Tslope: {error_message}")
    
    def _on_tslope_progress_updated(self, status_message):
        """Met à jour le message de statut du calcul Tslope"""
        self.tslope_status_label.setText(status_message)
    
    def _on_tslope_progress_value(self, value):
        """Met à jour la valeur de la barre de progression du calcul Tslope"""
        self.tslope_progress_bar.setValue(value)
    
    def _detect_optimal_processes(self):
        """Détecte et applique automatiquement le nombre optimal de processus"""
        try:
            # Obtenir les informations système
            system_info = calculations.get_system_info()
            
            # Prendre en compte la taille des données si disponible
            data_size = len(self.data) if self.data is not None else None
            optimal_processes = calculations.get_optimal_process_count(data_size)
            
            # Analyser les capteurs présents
            capteurs_info = ""
            if self.data is not None:
                sf_cols = [col for col in self.data.columns if col.startswith('SF_')]
                tc_cols = [col for col in self.data.columns if col.startswith('TC_')]
                
                if sf_cols and tc_cols:
                    capteurs_info = f"📊 Capteurs : {len(sf_cols)} SF + {len(tc_cols)} TC = {len(sf_cols) + len(tc_cols)} total\n"
                elif sf_cols:
                    capteurs_info = f"📊 Capteurs : {len(sf_cols)} SF uniquement\n"
                elif tc_cols:
                    capteurs_info = f"📊 Capteurs : {len(tc_cols)} TC uniquement\n"
                else:
                    capteurs_info = "📊 Capteurs : Aucun SF/TC détecté\n"
                    
                capteurs_info += f"📏 Dataset : {data_size:,} lignes\n"
            else:
                capteurs_info = "📊 Dataset : Non chargé\n"
            
            # Mettre à jour l'interface
            self.n_processes_spin.setValue(optimal_processes)
            
            # Afficher les informations détaillées
            message = (
                f"🔍 Détection automatique terminée\n\n"
                f"🖥️ Processeur : {system_info['cpu_cores']} cœurs ({system_info['cpu_logical']} logiques)\n"
                f"💾 Mémoire : {system_info['memory_total_gb']:.1f} GB total, "
                f"{system_info['memory_available_gb']:.1f} GB libre ({100-system_info['memory_percent']:.0f}%)\n"
                f"{capteurs_info}"
                f"⚡ Nombre optimal : {optimal_processes} processus\n\n"
                f"💡 Le calcul traitera automatiquement TOUS les capteurs présents\n"
                f"   (SF et TC) avec cette configuration optimale."
            )
            
            QMessageBox.information(self, "Détection automatique", message)
            
        except Exception as e:
            QMessageBox.warning(
                self, 
                "Erreur de détection", 
                f"Impossible de détecter automatiquement le nombre optimal de processus.\n"
                f"Erreur : {str(e)}\n\n"
                f"Valeur par défaut maintenue : {self.n_processes_spin.value()}"
            )
    
    def _update_parallel_config(self):
        """Met à jour automatiquement la configuration du calcul parallèle"""
        if self.data is None:
            return
            
        try:
            data_size = len(self.data)
            optimal_processes = calculations.get_optimal_process_count(data_size)
            
            # Déterminer le mode de calcul
            if data_size < 5000:
                calculation_mode = "séquentiel"
                n_processes = 1
            elif data_size < 20000:
                calculation_mode = "parallèle optimisé"
                n_processes = optimal_processes
            else:
                calculation_mode = "parallèle maximal"
                n_processes = optimal_processes
            
            # Mettre à jour l'affichage
            if hasattr(self, 'n_processes_display'):
                self.baseline_processes_display.setText(f"Processus utilisés : {n_processes}")
            
            # Log de la configuration
            self._log(f"Configuration parallèle mise à jour : {data_size:,} lignes → {calculation_mode} ({n_processes} processus)")
            
        except Exception as e:
            self._log(f"Erreur lors de la mise à jour de la configuration parallèle : {str(e)}")
            
    def _calculate_baseline(self):
        """Calcule la Baseline pour toutes les colonnes SF_ en utilisant un thread"""
        if self.data is None:
            QMessageBox.warning(self, "Attention", "Veuillez d'abord charger des données.")
            return
            
        # Vérifier si un calcul est déjà en cours
        if hasattr(self, 'baseline_worker') and self.baseline_worker.isRunning():
            QMessageBox.warning(self, "Attention", "Un calcul Baseline est déjà en cours. Veuillez patienter.")
            return
            
        # Vérifier la présence de colonnes SF_
        sf_cols = [col for col in self.data.columns if col.startswith('SF_')]
        if not sf_cols:
            QMessageBox.warning(self, "Attention", "Aucune colonne SF_ n'a été trouvée dans les données.")
            return
            
        try:
            # Vérifier les dépendances
            dependencies_ok, error_message = self._check_dependencies('baseline')
            
            if not dependencies_ok:
                # Tslope manquant, calculer automatiquement
                self._log("Tslope manquant, calcul automatique...")
                
                # Vérifier si un calcul Tslope est déjà en cours
                if hasattr(self, 'tslope_worker') and self.tslope_worker.isRunning():
                    QMessageBox.warning(self, "Attention", "Un calcul Tslope est déjà en cours. Veuillez patienter.")
                    return
                
                # Détecter les types de capteurs présents
                sf_cols = [col for col in self.data.columns if col.startswith('SF_')]
                tc_cols = [col for col in self.data.columns if col.startswith('TC_')]
                
                if not sf_cols and not tc_cols:
                    QMessageBox.warning(self, "Attention", "Aucune colonne SF_ ou TC_ n'a été trouvée dans les données.")
                    return
                
                # Configuration automatique optimale
                data_size = len(self.data)
                optimal_processes = calculations.get_optimal_process_count(data_size)
                
                # Déterminer automatiquement s'il faut utiliser le calcul parallèle
                if data_size < 5000:
                    use_parallel = False
                    n_processes = 1
                    calculation_mode = "séquentiel"
                elif data_size < 20000:
                    use_parallel = True
                    n_processes = optimal_processes
                    calculation_mode = "parallèle optimisé"
                else:
                    use_parallel = True
                    n_processes = optimal_processes
                    calculation_mode = "parallèle maximal"
                
                # Mettre à jour l'affichage du nombre de processus
                self.baseline_processes_display.setText(f"Processus utilisés : {n_processes}")
                
                # Log de la configuration automatique
                self._log(f"Configuration automatique Tslope : {data_size:,} lignes → {calculation_mode} ({n_processes} processus)")
                
                # Désactiver le bouton et afficher la progression
                self.tslope_btn.setEnabled(False)
                self.tslope_btn.setText("Calcul en cours...")
                self.tslope_progress_bar.setVisible(True)
                self.tslope_progress_bar.setValue(0)
                self.tslope_status_label.setVisible(True)
                self.tslope_status_label.setText("Préparation du calcul...")
                
                # Créer et configurer le worker thread
                self.tslope_worker = tslope_worker.TslopeCalculationWorker(
                    self.data, sf_cols, tc_cols, use_parallel, n_processes, calculation_mode
                )
                
                # Connecter les signaux
                self.tslope_worker.calculation_completed.connect(self._on_tslope_calculation_completed_for_baseline)
                self.tslope_worker.error_occurred.connect(self._on_tslope_calculation_error)
                self.tslope_worker.progress_updated.connect(self._on_tslope_progress_updated)
                self.tslope_worker.progress_value.connect(self._on_tslope_progress_value)
                
                # Démarrer le calcul en arrière-plan
                self.tslope_worker.start()
                return
            
            # Maintenant on a forcément le tslope disponible
                tslope_data = self.results['tslope']
            
            # Pattern complet pour la baseline avec remise à zéro à 300s et 600s
            pattern = self._get_timestamp_pattern()
            
            # Configuration automatique du parallélisme
            data_size = len(self.data)
            optimal_processes = calculations.get_optimal_process_count(data_size)
            
            # Déterminer automatiquement s'il faut utiliser le calcul parallèle
            if data_size < 5000:
                use_parallel = False
                n_processes = 1
                calculation_mode = "séquentiel"
            elif data_size < 20000:
                use_parallel = True
                n_processes = optimal_processes
                calculation_mode = "parallèle optimisé"
            else:
                use_parallel = True
                n_processes = optimal_processes
                calculation_mode = "parallèle maximal"
            
            # Mettre à jour l'affichage du nombre de processus
            self.baseline_processes_display.setText(f"Processus utilisés : {n_processes}")
            
            # Log de la configuration automatique
            self._log(f"Configuration automatique Baseline : {data_size:,} lignes → {calculation_mode} ({n_processes} processus)")
            
            # Désactiver le bouton et afficher la progression
            self.baseline_btn.setEnabled(False)
            self.baseline_btn.setText("Calcul en cours...")
            self.baseline_progress_bar.setVisible(True)
            self.baseline_progress_bar.setValue(0)
            self.baseline_status_label.setVisible(True)
            self.baseline_status_label.setText("Préparation du calcul...")
            
            # Créer et configurer le worker thread
            self.baseline_worker = calculation_workers.BaselineCalculationWorker(
                self.data, tslope_data, pattern, use_parallel, n_processes
            )
            
            # Connecter les signaux
            self.baseline_worker.calculation_completed.connect(self._on_baseline_calculation_completed)
            self.baseline_worker.error_occurred.connect(self._on_baseline_calculation_error)
            self.baseline_worker.progress_updated.connect(self._on_baseline_progress_updated)
            self.baseline_worker.progress_value.connect(self._on_baseline_progress_value)
            
            # Démarrer le calcul en arrière-plan
            self.baseline_worker.start()
            
        except Exception as e:
            self._log(f"Baseline: erreur {str(e)}")
            QMessageBox.critical(self, "Erreur", f"Erreur lors du démarrage du calcul Baseline: {str(e)}")
    
    def _on_baseline_calculation_completed(self, result, message):
        """Appelé quand le calcul Baseline est terminé avec succès"""
        try:
            # Mise à jour des résultats
            self._update_calculation_table(result, self.baseline_table)
            self.results['baseline'] = result
            
            # Mettre à jour le sélecteur de sources de données
            self._update_data_source_selector()
            
            # Mettre à jour la liste des résultats disponibles
            self._update_available_results()
            
            # Réactiver l'interface
            self.baseline_btn.setEnabled(True)
            self.baseline_btn.setText("Calculer Baseline")
            self.baseline_progress_bar.setVisible(False)
            self.baseline_status_label.setVisible(False)
            
            # Log du succès sans popup
            sf_cols = [col for col in self.data.columns if col.startswith('SF_')]
            self._log(f"Baseline: terminé pour {len(sf_cols)} colonnes")
            
        except Exception as e:
            self._log(f"Erreur lors de la finalisation du calcul Baseline: {str(e)}")
            QMessageBox.critical(self, "Erreur", f"Erreur lors de la finalisation du calcul Baseline: {str(e)}")
    
    def _on_baseline_calculation_completed_for_delta(self, result, message):
        """Appelé quand le calcul Baseline est terminé avec succès et qu'on doit continuer avec Delta T"""
        try:
            # Mise à jour des résultats Baseline
            self._update_calculation_table(result, self.baseline_table)
            self.results['baseline'] = result
            
            # Mettre à jour le sélecteur de sources de données
            self._update_data_source_selector()
            
            # Mettre à jour la liste des résultats disponibles
            self._update_available_results()
            
            # Réactiver l'interface Baseline
            self.baseline_btn.setEnabled(True)
            self.baseline_btn.setText("Calculer Baseline")
            self.baseline_progress_bar.setVisible(False)
            self.baseline_status_label.setVisible(False)
            
            # Log du succès
            sf_cols = [col for col in self.data.columns if col.startswith('SF_')]
            self._log(f"Baseline: terminé pour {len(sf_cols)} colonnes - Lancement automatique de Delta T")
            
            # Maintenant lancer automatiquement le calcul Delta T
            self._calculate_delta_after_baseline()
            
        except Exception as e:
            self._log(f"Erreur lors de la finalisation du calcul Baseline pour Delta T: {str(e)}")
            QMessageBox.critical(self, "Erreur", f"Erreur lors de la finalisation du calcul Baseline pour Delta T: {str(e)}")
    
    def _calculate_delta_after_baseline(self):
        """Lance le calcul Delta T après que Baseline soit terminé"""
        try:
            # Maintenant on a forcément le tslope et la baseline disponibles
            tslope_data = self.results['tslope']
            baseline_data = self.results['baseline']
            
            # Configuration automatique du parallélisme pour Delta T
            data_size = len(self.data)
            optimal_processes = calculations.get_optimal_process_count(data_size)
            
            # Déterminer automatiquement s'il faut utiliser le calcul parallèle
            if data_size < 5000:
                use_parallel = False
                n_processes = 1
                calculation_mode = "séquentiel"
            elif data_size < 20000:
                use_parallel = True
                n_processes = optimal_processes
                calculation_mode = "parallèle optimisé"
            else:
                use_parallel = True
                n_processes = optimal_processes
                calculation_mode = "parallèle maximal"
            
            # Mettre à jour l'affichage du nombre de processus
            self.delta_processes_display.setText(f"Processus utilisés : {n_processes}")
            
            # Log de la configuration automatique
            self._log(f"Configuration automatique Delta T : {data_size:,} lignes → {calculation_mode} ({n_processes} processus)")
            
            # Désactiver le bouton et afficher la progression
            self.delta_btn.setEnabled(False)
            self.delta_btn.setText("Calcul en cours...")
            self.delta_progress_bar.setVisible(True)
            self.delta_progress_bar.setValue(0)
            self.delta_status_label.setVisible(True)
            self.delta_status_label.setText("Préparation du calcul...")
            
            # Créer et configurer le worker thread
            self.delta_worker = calculation_workers.DeltaTCalculationWorker(
                self.data, baseline_data, use_parallel, n_processes
            )
            
            # Connecter les signaux
            self.delta_worker.calculation_completed.connect(self._on_delta_calculation_completed)
            self.delta_worker.error_occurred.connect(self._on_delta_calculation_error)
            self.delta_worker.progress_updated.connect(self._on_delta_progress_updated)
            self.delta_worker.progress_value.connect(self._on_delta_progress_value)
            
            # Démarrer le calcul en arrière-plan
            self.delta_worker.start()
            
        except Exception as e:
            self._log(f"Erreur lors du lancement automatique de Delta T: {str(e)}")
            QMessageBox.critical(self, "Erreur", f"Erreur lors du lancement automatique de Delta T: {str(e)}")
    
    def _on_baseline_calculation_error(self, error_message):
        """Appelé quand une erreur survient pendant le calcul Baseline"""
        self._log(f"Baseline: erreur {error_message}")
        
        # Réactiver l'interface
        self.baseline_btn.setEnabled(True)
        self.baseline_btn.setText("Calculer Baseline")
        self.baseline_progress_bar.setVisible(False)
        self.baseline_status_label.setVisible(False)
        
        QMessageBox.critical(self, "Erreur", f"Erreur lors du calcul de la Baseline: {error_message}")
    
    def _on_baseline_progress_updated(self, status_message):
        """Met à jour le message de statut du calcul Baseline"""
        self.baseline_status_label.setText(status_message)
    
    def _on_baseline_progress_value(self, value):
        """Met à jour la valeur de la barre de progression du calcul Baseline"""
        self.baseline_progress_bar.setValue(value)
            
    def _calculate_delta(self):
        """Calcule le Delta T pour toutes les colonnes SF_ en utilisant un thread"""
        if self.data is None:
            QMessageBox.warning(self, "Attention", "Veuillez d'abord charger des données.")
            return
            
        # Vérifier si un calcul est déjà en cours
        if hasattr(self, 'delta_worker') and self.delta_worker.isRunning():
            QMessageBox.warning(self, "Attention", "Un calcul Delta T est déjà en cours. Veuillez patienter.")
            return
            
        # Vérifier la présence de colonnes SF_
        sf_cols = [col for col in self.data.columns if col.startswith('SF_')]
        if not sf_cols:
            QMessageBox.warning(self, "Attention", "Aucune colonne SF_ n'a été trouvée dans les données.")
            return
            
        try:
            # Vérifier les dépendances
            dependencies_ok, error_message = self._check_dependencies('delta_t')
            
            if not dependencies_ok:
                # Des dépendances manquent, calculer automatiquement
                self._log("Dépendances manquantes pour Delta T, calcul automatique...")
                
                # Vérifier si un calcul est déjà en cours
                if (hasattr(self, 'tslope_worker') and self.tslope_worker.isRunning()) or \
                   (hasattr(self, 'baseline_worker') and self.baseline_worker.isRunning()):
                    QMessageBox.warning(self, "Attention", "Un calcul est déjà en cours. Veuillez patienter.")
                    return
                
                # Détecter les types de capteurs présents
                sf_cols = [col for col in self.data.columns if col.startswith('SF_')]
                tc_cols = [col for col in self.data.columns if col.startswith('TC_')]
                
                if not sf_cols and not tc_cols:
                    QMessageBox.warning(self, "Attention", "Aucune colonne SF_ ou TC_ n'a été trouvée dans les données.")
                    return
                
                # Configuration automatique optimale
                data_size = len(self.data)
                optimal_processes = calculations.get_optimal_process_count(data_size)
                
                # Déterminer automatiquement s'il faut utiliser le calcul parallèle
                if data_size < 5000:
                    use_parallel = False
                    n_processes = 1
                    calculation_mode = "séquentiel"
                elif data_size < 20000:
                    use_parallel = True
                    n_processes = optimal_processes
                    calculation_mode = "parallèle optimisé"
                else:
                    use_parallel = True
                    n_processes = optimal_processes
                    calculation_mode = "parallèle maximal"
                
                # Mettre à jour l'affichage du nombre de processus
                self.baseline_processes_display.setText(f"Processus utilisés : {n_processes}")
                
                # Log de la configuration automatique
                self._log(f"Configuration automatique Tslope : {data_size:,} lignes → {calculation_mode} ({n_processes} processus)")
                
                # Désactiver le bouton et afficher la progression
                self.tslope_btn.setEnabled(False)
                self.tslope_btn.setText("Calcul en cours...")
                self.tslope_progress_bar.setVisible(True)
                self.tslope_progress_bar.setValue(0)
                self.tslope_status_label.setVisible(True)
                self.tslope_status_label.setText("Préparation du calcul...")
                
                # Créer et configurer le worker thread
                self.tslope_worker = tslope_worker.TslopeCalculationWorker(
                    self.data, sf_cols, tc_cols, use_parallel, n_processes, calculation_mode
                )
                
                # Connecter les signaux
                self.tslope_worker.calculation_completed.connect(self._on_tslope_calculation_completed_for_delta)
                self.tslope_worker.error_occurred.connect(self._on_tslope_calculation_error)
                self.tslope_worker.progress_updated.connect(self._on_tslope_progress_updated)
                self.tslope_worker.progress_value.connect(self._on_tslope_progress_value)
                
                # Démarrer le calcul en arrière-plan
                self.tslope_worker.start()
                return
            
            # Maintenant on a forcément le tslope et la baseline disponibles
            tslope_data = self.results['tslope']
            baseline_data = self.results['baseline']
            
            # Configuration automatique du parallélisme pour Delta T
            data_size = len(self.data)
            optimal_processes = calculations.get_optimal_process_count(data_size)
            
            # Déterminer automatiquement s'il faut utiliser le calcul parallèle
            if data_size < 5000:
                use_parallel = False
                n_processes = 1
                calculation_mode = "séquentiel"
            elif data_size < 20000:
                use_parallel = True
                n_processes = optimal_processes
                calculation_mode = "parallèle optimisé"
            else:
                use_parallel = True
                n_processes = optimal_processes
                calculation_mode = "parallèle maximal"
            
            # Mettre à jour l'affichage du nombre de processus
            self.delta_processes_display.setText(f"Processus utilisés : {n_processes}")
            
            # Log de la configuration automatique
            self._log(f"Configuration automatique Delta T : {data_size:,} lignes → {calculation_mode} ({n_processes} processus)")
            
            # Désactiver le bouton et afficher la progression
            self.delta_btn.setEnabled(False)
            self.delta_btn.setText("Calcul en cours...")
            self.delta_progress_bar.setVisible(True)
            self.delta_progress_bar.setValue(0)
            self.delta_status_label.setVisible(True)
            self.delta_status_label.setText("Préparation du calcul...")
            
            # Créer et configurer le worker thread
            self.delta_worker = calculation_workers.DeltaTCalculationWorker(
                self.data, baseline_data, use_parallel, n_processes
            )
            
            # Connecter les signaux
            self.delta_worker.calculation_completed.connect(self._on_delta_calculation_completed)
            self.delta_worker.error_occurred.connect(self._on_delta_calculation_error)
            self.delta_worker.progress_updated.connect(self._on_delta_progress_updated)
            self.delta_worker.progress_value.connect(self._on_delta_progress_value)
            
            # Démarrer le calcul en arrière-plan
            self.delta_worker.start()
            
        except Exception as e:
            self._log(f"Delta-T: erreur {str(e)}")
            QMessageBox.critical(self, "Erreur", f"Erreur lors du démarrage du calcul Delta T: {str(e)}")
    
    def _on_delta_calculation_completed(self, result, message):
        """Appelé quand le calcul Delta T est terminé avec succès"""
        try:
            # Mise à jour des résultats
            self._update_calculation_table(result, self.delta_table)
            self.results['delta_t'] = result
            
            # Mettre à jour le sélecteur de sources de données
            self._update_data_source_selector()
            
            # Mettre à jour la liste des résultats disponibles
            self._update_available_results()
            
            # Réactiver l'interface
            self.delta_btn.setEnabled(True)
            self.delta_btn.setText("Calculer Delta-T")
            self.delta_progress_bar.setVisible(False)
            self.delta_status_label.setVisible(False)
            
            # Log du succès sans popup
            sf_cols = [col for col in self.data.columns if col.startswith('SF_')]
            self._log(f"Delta-T: terminé pour {len(sf_cols)} colonnes")
            
        except Exception as e:
            self._log(f"Erreur lors de la finalisation du calcul Delta T: {str(e)}")
            QMessageBox.critical(self, "Erreur", f"Erreur lors de la finalisation du calcul Delta T: {str(e)}")
    
    def _on_delta_calculation_error(self, error_message):
        """Appelé quand une erreur survient pendant le calcul Delta T"""
        self._log(f"Delta-T: erreur {error_message}")
        
        # Réactiver l'interface
        self.delta_btn.setEnabled(True)
        self.delta_btn.setText("Calculer Delta-T")
        self.delta_progress_bar.setVisible(False)
        self.delta_status_label.setVisible(False)
        
        QMessageBox.critical(self, "Erreur", f"Erreur lors du calcul du Delta T: {error_message}")
    
    def _on_delta_progress_updated(self, status_message):
        """Met à jour le message de statut du calcul Delta T"""
        self.delta_status_label.setText(status_message)
    
    def _on_delta_progress_value(self, value):
        """Met à jour la valeur de la barre de progression du calcul Delta T"""
        self.delta_progress_bar.setValue(value)
            
    def _calculate_t600(self) -> None:
        """
        Calculer T600 à partir des données disponibles en utilisant un thread.
        - Si Delta‑T est importé (self.results['delta_t']), l'utiliser directement (pas besoin des données brutes).
        - Sinon, tenter de recalculer Tslope, Baseline, Delta‑T à partir de self.data.
        """
        self._log("Début du calcul T600…")

        # Vérifier si un calcul est déjà en cours
        if hasattr(self, 't600_worker') and self.t600_worker.isRunning():
            QMessageBox.warning(self, "Attention", "Un calcul T600 est déjà en cours. Veuillez patienter.")
            return

        # Si ni données brutes ni Delta‑T importé → impossible de continuer
        if self.results.get('delta_t') is None and self.data is None:
            QMessageBox.warning(
                self,
                "Attention",
                "Aucune donnée disponible. Importez Delta‑T ou chargez les données brutes pour continuer."
            )
            return

        try:
            # Vérifier les dépendances
            dependencies_ok, error_message = self._check_dependencies('t600')
            
            if dependencies_ok:
                # Toutes les dépendances sont disponibles, calculer T600 directement
                delta_t_data = self.results['delta_t']
                
                # Désactiver le bouton et afficher la progression
                self.t600_btn.setEnabled(False)
                self.t600_btn.setText("Calcul en cours...")
                self.t600_progress_bar.setVisible(True)
                self.t600_progress_bar.setValue(0)
                self.t600_status_label.setVisible(True)
                self.t600_status_label.setText("Préparation du calcul T600...")
                
                # Créer et configurer le worker thread pour T600 simple
                self.t600_worker = calculation_workers.T600CalculationWorker(delta_t_data)
                
                # Connecter les signaux
                self.t600_worker.calculation_completed.connect(self._on_t600_calculation_completed)
                self.t600_worker.error_occurred.connect(self._on_t600_calculation_error)
                self.t600_worker.progress_updated.connect(self._on_t600_progress_updated)
                self.t600_worker.progress_value.connect(self._on_t600_progress_value)
                
                # Démarrer le calcul en arrière-plan
                self.t600_worker.start()
                
            else:
                # Des dépendances manquent, calculer la chaîne complète
                self._log("Dépendances manquantes détectées, calcul de la chaîne complète...")
                
                # Vérifier la présence de colonnes SF_
                sf_cols = [col for col in self.data.columns if col.startswith('SF_')]
                if not sf_cols:
                    QMessageBox.warning(self, "Attention", "Aucune colonne SF_ n'a été trouvée dans les données.")
                    return

                # Désactiver le bouton et afficher la progression
                self.t600_btn.setEnabled(False)
                self.t600_btn.setText("Calcul en cours...")
                self.t600_progress_bar.setVisible(True)
                self.t600_progress_bar.setValue(0)
                self.t600_status_label.setVisible(True)
                self.t600_status_label.setText("Préparation de la chaîne de calculs...")
                
                # Configuration automatique des paramètres de parallélisme
                pattern = self._get_timestamp_pattern()
                data_size = len(self.data)
                optimal_processes = calculations.get_optimal_process_count(data_size)
                
                # Configuration automatique pour tous les calculs
                use_parallel_tslope = True  # Tslope utilise toujours le parallélisme automatique
                n_processes_tslope = optimal_processes
                
                # Configuration automatique pour baseline
                if data_size < 5000:
                    use_parallel_baseline = False
                    n_processes_baseline = 1
                else:
                    use_parallel_baseline = True
                    n_processes_baseline = optimal_processes
                
                # Configuration automatique pour delta
                if data_size < 5000:
                    use_parallel_delta = False
                    n_processes_delta = 1
                else:
                    use_parallel_delta = True
                    n_processes_delta = optimal_processes
                
                # Créer et configurer le worker thread pour la chaîne complète
                self.t600_worker = calculation_workers.FullCalculationWorker(
                    self.data, pattern, use_parallel_tslope, n_processes_tslope,
                    use_parallel_baseline, n_processes_baseline, use_parallel_delta, n_processes_delta
                )
                
                # Connecter les signaux
                self.t600_worker.calculation_completed.connect(self._on_t600_full_calculation_completed)
                self.t600_worker.error_occurred.connect(self._on_t600_calculation_error)
                self.t600_worker.progress_updated.connect(self._on_t600_progress_updated)
                self.t600_worker.progress_value.connect(self._on_t600_progress_value)
                
                # Démarrer le calcul en arrière-plan
                self.t600_worker.start()

        except Exception as e:
            self._log(f"Erreur T600: {str(e)}")
            QMessageBox.critical(self, "Erreur", f"Erreur lors du démarrage du calcul T600 : {str(e)}")
    
    def _on_t600_calculation_completed(self, result, message):
        """Appelé quand le calcul T600 simple est terminé avec succès"""
        try:
            # Mise à jour des résultats
            self._update_calculation_table(result, self.t600_table)
            self.results['t600'] = result
            
            # Mettre à jour le sélecteur de sources de données
            self._update_data_source_selector()
            
            # Mettre à jour la liste des résultats disponibles
            self._update_available_results()

            # Réactiver l'interface
            self.t600_btn.setEnabled(True)
            self.t600_btn.setText("Calculer T600")
            self.t600_progress_bar.setVisible(False)
            self.t600_status_label.setVisible(False)
            
            # Log du succès sans popup
            self._log(f"T600: terminé ({len(result)} lignes)")
            
        except Exception as e:
            self._log(f"Erreur lors de la finalisation du calcul T600: {str(e)}")
            QMessageBox.critical(self, "Erreur", f"Erreur lors de la finalisation du calcul T600: {str(e)}")
    
    def _on_t600_full_calculation_completed(self, results, message):
        """Appelé quand la chaîne complète de calculs est terminée avec succès"""
        try:
            # Mise à jour de tous les résultats
            if 'tslope' in results:
                self._update_calculation_table(results['tslope'], self.tslope_table)
                self.results['tslope'] = results['tslope']
            if 'baseline' in results:
                self._update_calculation_table(results['baseline'], self.baseline_table)
                self.results['baseline'] = results['baseline']
            if 'delta_t' in results:
                self._update_calculation_table(results['delta_t'], self.delta_table)
                self.results['delta_t'] = results['delta_t']
            if 't600' in results:
                self._update_calculation_table(results['t600'], self.t600_table)
                self.results['t600'] = results['t600']
            
            # Mettre à jour le sélecteur de sources de données
            self._update_data_source_selector()
            
            # Mettre à jour la liste des résultats disponibles
            self._update_available_results()
            
            # Réactiver l'interface
            self.t600_btn.setEnabled(True)
            self.t600_btn.setText("Calculer T600")
            self.t600_progress_bar.setVisible(False)
            self.t600_status_label.setVisible(False)
            
            # Log du succès sans popup
            self._log("T600 calculé avec succès (chaîne complète)")
            
        except Exception as e:
            self._log(f"Erreur lors de la finalisation de la chaîne de calculs T600: {str(e)}")
            QMessageBox.critical(self, "Erreur", f"Erreur lors de la finalisation de la chaîne de calculs T600: {str(e)}")
    
    
    def _on_t600_calculation_error(self, error_message):
        """Appelé quand une erreur survient pendant le calcul T600"""
        self._log(f"Erreur T600: {error_message}")
        
        # Réactiver l'interface
        self.t600_btn.setEnabled(True)
        self.t600_btn.setText("Calculer T600")
        self.t600_progress_bar.setVisible(False)
        self.t600_status_label.setVisible(False)
        
        QMessageBox.critical(self, "Erreur", f"Erreur lors du calcul de T600 : {error_message}")
    
    def _on_t600_progress_updated(self, status_message):
        """Met à jour le message de statut du calcul T600"""
        self.t600_status_label.setText(status_message)
    
    def _on_t600_progress_value(self, value):
        """Met à jour la valeur de la barre de progression du calcul T600"""
        self.t600_progress_bar.setValue(value)
    
    def _check_dependencies(self, target_calculation):
        """
        Vérifie si les dépendances nécessaires sont disponibles pour un calcul donné.
        
        Args:
            target_calculation (str): Le calcul cible ('baseline', 'delta_t', 't600')
            
        Returns:
            tuple: (bool, str) - (True si toutes les dépendances sont disponibles, message d'erreur sinon)
        """
        try:
            if target_calculation == 'baseline':
                # Pour baseline, on a besoin de tslope
                if self.results.get('tslope') is None:
                    return False, "Tslope manquant. Veuillez d'abord calculer le Tslope."
                return True, ""
                
            elif target_calculation == 'delta_t':
                # Pour delta_t, on a besoin de tslope et baseline
                if self.results.get('tslope') is None:
                    return False, "Tslope manquant. Veuillez d'abord calculer le Tslope."
                if self.results.get('baseline') is None:
                    return False, "Baseline manquante. Veuillez d'abord calculer la Baseline."
                return True, ""
                
            elif target_calculation == 't600':
                # Pour t600, on a besoin de tslope, baseline et delta_t
                if self.results.get('tslope') is None:
                    return False, "Tslope manquant. Veuillez d'abord calculer le Tslope."
                if self.results.get('baseline') is None:
                    return False, "Baseline manquante. Veuillez d'abord calculer la Baseline."
                if self.results.get('delta_t') is None:
                    return False, "Delta T manquant. Veuillez d'abord calculer le Delta T."
                return True, ""
                
            return False, "Calcul cible non reconnu."
            
        except Exception as e:
            return False, f"Erreur lors de la vérification des dépendances: {str(e)}"
    

    def _calculate_tm(self):
        """Calcule Tm (maximum T600 entre 20h et 8h) pour chaque nuit"""
        if self.data is None:
            QMessageBox.warning(self, "Attention", "Veuillez d'abord charger des données.")
            return
            
        # Vérifier la présence de colonnes SF_
        sf_cols = [col for col in self.data.columns if col.startswith('SF_')]
        if not sf_cols:
            QMessageBox.warning(self, "Attention", "Aucune colonne SF_ n'a été trouvée dans les données.")
            return
            
        try:
            # Étape 1: Calculer Tslope si nécessaire
            if self.results['tslope'] is None:
                tslope_data = calculations.calculate_tslope(self.data)
                self.results['tslope'] = tslope_data
                self._update_calculation_table(tslope_data, self.tslope_table)
                print("Tslope calculé automatiquement pour Tm")
            else:
                tslope_data = self.results['tslope']
                
            # Étape 2: Calculer Baseline si nécessaire
            if self.results['baseline'] is None:
                pattern = [30, 30, 60, 180, 300, 30, 30, 60, 180, 300, 600]
                # Configuration automatique pour baseline
                data_size = len(self.data)
                optimal_processes = calculations.get_optimal_process_count(data_size)
                if data_size < 5000:
                    baseline_data = calculations.calculate_baseline(self.data, tslope_data, pattern)
                else:
                    baseline_data = calculations.calculate_baseline_parallel(self.data, tslope_data, pattern, optimal_processes)
                self.results['baseline'] = baseline_data
                self._update_calculation_table(baseline_data, self.baseline_table)
                print("Baseline calculée automatiquement pour Tm")
            else:
                baseline_data = self.results['baseline']
                
            # Étape 3: Calculer Delta T si nécessaire
            if self.results['delta_t'] is None:
                # Configuration automatique pour delta_t
                data_size = len(self.data)
                optimal_processes = calculations.get_optimal_process_count(data_size)
                if data_size < 5000:
                    delta_t_data = calculations.calculate_delta_t(self.data, baseline_data)
                else:
                    delta_t_data = calculations.calculate_delta_t_parallel(self.data, baseline_data, optimal_processes)
                self.results['delta_t'] = delta_t_data
                self._update_calculation_table(delta_t_data, self.delta_table)
                print("Delta T calculé automatiquement pour Tm")
            else:
                delta_t_data = self.results['delta_t']
                
            # Étape 4: Calculer T600 si nécessaire
            if self.results['t600'] is None:
                t600_data = calculations.create_t600_dataframe(delta_t_data)
                self.results['t600'] = t600_data
                self._update_calculation_table(t600_data, self.t600_table)
                print("T600 calculé automatiquement pour Tm")
            else:
                t600_data = self.results['t600']
                
            # Calcul de Tm (configuration automatique)
            data_size = len(t600_data)
            optimal_processes = calculations.get_optimal_process_count(data_size)
            use_parallel = data_size >= 5000
            n_processes = optimal_processes if use_parallel else 1
            
            # Mettre à jour l'affichage du nombre de processus
            self.tm_processes_display.setText(f"Processus utilisés : {n_processes}")
            
            result = calculations.calculate_tm(t600_data)
            
            # Mise à jour de l'interface
            self._update_calculation_table(result, self.tm_table)
            self.results['tm'] = result
            
            # Mettre à jour le sélecteur de sources de données
            self._update_data_source_selector()
            
            # Mettre à jour la liste des résultats disponibles
            self._update_available_results()
            
            QMessageBox.information(self, "Succès", f"Calcul de Tm effectué avec succès pour {len(sf_cols)} colonnes SF_!")
        except Exception as e:
            QMessageBox.critical(self, "Erreur", f"Erreur lors du calcul de Tm: {str(e)}")

    def _calculate_stm(self):
        """Calcule sTm (lissage de Tm) pour toutes les colonnes SF_"""
        if self.data is None:
            QMessageBox.warning(self, "Attention", "Veuillez d'abord charger des données.")
            return
            
        # Vérifier la présence de colonnes SF_
        sf_cols = [col for col in self.data.columns if col.startswith('SF_')]
        if not sf_cols:
            QMessageBox.warning(self, "Attention", "Aucune colonne SF_ n'a été trouvée dans les données.")
            return
            
        try:
            # Étape 1: Calculer Tslope si nécessaire
            if self.results['tslope'] is None:
                tslope_data = calculations.calculate_tslope(self.data)
                self.results['tslope'] = tslope_data
                self._update_calculation_table(tslope_data, self.tslope_table)
                print("Tslope calculé automatiquement pour sTm")
            else:
                tslope_data = self.results['tslope']
                
            # Étape 2: Calculer Baseline si nécessaire
            if self.results['baseline'] is None:
                pattern = [30, 30, 60, 180, 300, 30, 30, 60, 180, 300, 600]
                # Configuration automatique pour baseline
                data_size = len(self.data)
                optimal_processes = calculations.get_optimal_process_count(data_size)
                if data_size < 5000:
                    baseline_data = calculations.calculate_baseline(self.data, tslope_data, pattern)
                else:
                    baseline_data = calculations.calculate_baseline_parallel(self.data, tslope_data, pattern, optimal_processes)
                self.results['baseline'] = baseline_data
                self._update_calculation_table(baseline_data, self.baseline_table)
                print("Baseline calculée automatiquement pour sTm")
            else:
                baseline_data = self.results['baseline']
                
            # Étape 3: Calculer Delta T si nécessaire
            if self.results['delta_t'] is None:
                # Configuration automatique pour delta_t
                data_size = len(self.data)
                optimal_processes = calculations.get_optimal_process_count(data_size)
                if data_size < 5000:
                    delta_t_data = calculations.calculate_delta_t(self.data, baseline_data)
                else:
                    delta_t_data = calculations.calculate_delta_t_parallel(self.data, baseline_data, optimal_processes)
                self.results['delta_t'] = delta_t_data
                self._update_calculation_table(delta_t_data, self.delta_table)
                print("Delta T calculé automatiquement pour sTm")
            else:
                delta_t_data = self.results['delta_t']
                
            # Étape 4: Calculer T600 si nécessaire
            if self.results['t600'] is None:
                t600_data = calculations.create_t600_dataframe(delta_t_data)
                self.results['t600'] = t600_data
                self._update_calculation_table(t600_data, self.t600_table)
                print("T600 calculé automatiquement pour sTm")
            else:
                t600_data = self.results['t600']
                
            # Étape 5: Calculer Tm si nécessaire
            if self.results['tm'] is None:
                # Configuration automatique pour Tm
                data_size = len(t600_data)
                optimal_processes = calculations.get_optimal_process_count(data_size)
                use_parallel = data_size >= 5000
                n_processes = optimal_processes if use_parallel else 1
                
                if use_parallel:
                    tm_data = calculations.calculate_tm_parallel(t600_data, n_processes)
                else:
                    tm_data = calculations.calculate_tm(t600_data)
                self.results['tm'] = tm_data
                self._update_calculation_table(tm_data, self.tm_table)
                print("Tm calculé automatiquement pour sTm")
            else:
                tm_data = self.results['tm']
                
            # Calcul de sTm (configuration automatique)
            data_size = len(tm_data)
            optimal_processes = calculations.get_optimal_process_count(data_size)
            use_parallel = data_size >= 5000
            n_processes = optimal_processes if use_parallel else 1
            
            # Mettre à jour l'affichage du nombre de processus
            self.stm_processes_display.setText(f"Processus utilisés : {n_processes}")
            
            result = calculations.calculate_stm(tm_data)
            
            # Mise à jour de l'interface
            self._update_calculation_table(result, self.stm_table)
            self.results['stm'] = result
            
            # Mettre à jour le sélecteur de sources de données
            self._update_data_source_selector()
            
            # Mettre à jour la liste des résultats disponibles
            self._update_available_results()
            
            QMessageBox.information(self, "Succès", f"Calcul de sTm effectué avec succès pour {len(sf_cols)} colonnes SF_!")
        except Exception as e:
            QMessageBox.critical(self, "Erreur", f"Erreur lors du calcul de sTm: {str(e)}")

    def _calculate_tmi(self):
        """Calcule TMI (température maximum interpolée) pour toutes les colonnes SF_"""
        if self.data is None:
            QMessageBox.warning(self, "Attention", "Veuillez d'abord charger des données.")
            return
            
        # Vérifier la présence de colonnes SF_
        sf_cols = [col for col in self.data.columns if col.startswith('SF_')]
        if not sf_cols:
            QMessageBox.warning(self, "Attention", "Aucune colonne SF_ n'a été trouvée dans les données.")
            return
            
        try:
            # Étape 1: Calculer Tslope si nécessaire
            if self.results['tslope'] is None:
                tslope_data = calculations.calculate_tslope(self.data)
                self.results['tslope'] = tslope_data
                self._update_calculation_table(tslope_data, self.tslope_table)
                print("Tslope calculé automatiquement pour Tmi")
            else:
                tslope_data = self.results['tslope']
                
            # Étape 2: Calculer Baseline si nécessaire
            if self.results['baseline'] is None:
                pattern = [30, 30, 60, 180, 300, 30, 30, 60, 180, 300, 600]
                # Configuration automatique pour baseline
                data_size = len(self.data)
                optimal_processes = calculations.get_optimal_process_count(data_size)
                if data_size < 5000:
                    baseline_data = calculations.calculate_baseline(self.data, tslope_data, pattern)
                else:
                    baseline_data = calculations.calculate_baseline_parallel(self.data, tslope_data, pattern, optimal_processes)
                self.results['baseline'] = baseline_data
                self._update_calculation_table(baseline_data, self.baseline_table)
                print("Baseline calculée automatiquement pour Tmi")
            else:
                baseline_data = self.results['baseline']
                
            # Étape 3: Calculer Delta T si nécessaire
            if self.results['delta_t'] is None:
                # Configuration automatique pour delta_t
                data_size = len(self.data)
                optimal_processes = calculations.get_optimal_process_count(data_size)
                if data_size < 5000:
                    delta_t_data = calculations.calculate_delta_t(self.data, baseline_data)
                else:
                    delta_t_data = calculations.calculate_delta_t_parallel(self.data, baseline_data, optimal_processes)
                self.results['delta_t'] = delta_t_data
                self._update_calculation_table(delta_t_data, self.delta_table)
                print("Delta T calculé automatiquement pour Tmi")
            else:
                delta_t_data = self.results['delta_t']
                
            # Étape 4: Calculer T600 si nécessaire
            if self.results['t600'] is None:
                t600_data = calculations.create_t600_dataframe(delta_t_data)
                self.results['t600'] = t600_data
                self._update_calculation_table(t600_data, self.t600_table)
                print("T600 calculé automatiquement pour Tmi")
            else:
                t600_data = self.results['t600']
                
            # Étape 5: Calculer Tm si nécessaire
            if self.results['tm'] is None:
                # Configuration automatique pour Tm
                data_size = len(t600_data)
                optimal_processes = calculations.get_optimal_process_count(data_size)
                use_parallel = data_size >= 5000
                n_processes = optimal_processes if use_parallel else 1
                
                if use_parallel:
                    tm_data = calculations.calculate_tm_parallel(t600_data, n_processes)
                else:
                    tm_data = calculations.calculate_tm(t600_data)
                self.results['tm'] = tm_data
                self._update_calculation_table(tm_data, self.tm_table)
                print("Tm calculé automatiquement pour Tmi")
            else:
                tm_data = self.results['tm']
                
            # Étape 6: Calculer sTm si nécessaire
            if self.results['stm'] is None:
                # Configuration automatique pour sTm
                data_size = len(tm_data)
                optimal_processes = calculations.get_optimal_process_count(data_size)
                use_parallel = data_size >= 5000
                n_processes = optimal_processes if use_parallel else 1
                
                if use_parallel:
                    stm_data = calculations.calculate_stm_parallel(tm_data, n_processes)
                else:
                    stm_data = calculations.calculate_stm(tm_data)
                self.results['stm'] = stm_data
                self._update_calculation_table(stm_data, self.stm_table)
                print("sTm calculé automatiquement pour Tmi")
            else:
                stm_data = self.results['stm']
            
            # Calcul du Tmi (configuration automatique)
            data_size = len(tm_data)
            optimal_processes = calculations.get_optimal_process_count(data_size)
            use_parallel = data_size >= 5000
            n_processes = optimal_processes if use_parallel else 1
            
            # Mettre à jour l'affichage du nombre de processus
            self.tmi_processes_display.setText(f"Processus utilisés : {n_processes}")
            
            result = calculations.calculate_tmi(tm_data, stm_data)
                
            self._update_calculation_table(result, self.tmi_table)
            self.results['tmi'] = result
            
            # Mettre à jour le sélecteur de sources de données
            self._update_data_source_selector()
            
            # Mettre à jour la liste des résultats disponibles
            self._update_available_results()
            
            QMessageBox.information(self, "Succès", f"Calcul du Tmi effectué avec succès pour {len(sf_cols)} colonnes SF_!")
        except Exception as e:
            QMessageBox.critical(self, "Erreur", f"Erreur lors du calcul du Tmi: {str(e)}")
            
    def _calculate_k(self):
        """Calcule K. Accepte les entrées importées (T600 et Tmi) et ne force pas le chargement brut.
        Chaîne de dépendances minimale: T600 + Tmi. Si Tmi absent mais T600 présent, je calcule TM→sTM→Tmi.
        Si T600 absent mais Delta‑T présent, je dérive T600. À défaut, recours aux données brutes.
        """
        try:
            # 1) Assurer T600
            t600_data = self._get_result_df('t600')
            if t600_data is not None:
                pass
            elif self.results.get('delta_t') is not None:
                t600_data = t600.create_t600_dataframe(self.results['delta_t'])
                self.results['t600'] = t600_data
                self._update_calculation_table(t600_data, self.t600_table)
                self._log("T600 dérivé à partir de Delta‑T importé")
            elif self.results.get('delta_t') is not None:
                t600_data = t600.create_t600_dataframe(self.results['delta_t'])
                self.results['t600'] = t600_data
                self._update_calculation_table(t600_data, self.t600_table)
                self._log("T600 dérivé à partir de Delta‑T importé")
            elif self.data is not None:
                # Rejouer la chaîne data → tslope → baseline → delta_t → t600
                if self.results.get('tslope') is None:
                    self.results['tslope'] = calculations.calculate_tslope(self.data)
                    self._update_calculation_table(self.results['tslope'], self.tslope_table)
                if self.results.get('baseline') is None:
                    pattern = [30, 30, 60, 180, 300, 30, 30, 60, 180, 300, 600]
                    self.results['baseline'] = calculations.calculate_baseline(self.data, self.results['tslope'], pattern)
                    self._update_calculation_table(self.results['baseline'], self.baseline_table)
                if self.results.get('delta_t') is None:
                    self.results['delta_t'] = calculations.calculate_delta_t(self.data, self.results['baseline'])
                    self._update_calculation_table(self.results['delta_t'], self.delta_table)
                t600_data = t600.create_t600_dataframe(self.results['delta_t'])
                self.results['t600'] = t600_data
                self._update_calculation_table(t600_data, self.t600_table)
            else:
                QMessageBox.warning(self, "Attention", "Aucune donnée T600 disponible. Importez Delta‑T/T600 ou chargez les données brutes.")
                return

            # 2) Assurer Tmi
            tmi_data = self._get_result_df('tmi')
            if tmi_data is not None:
                pass
            else:
                # Produire Tmi à partir de Tm et sTm, eux-mêmes depuis T600 si nécessaire
                if self.results.get('tm') is None:
                    self.results['tm'] = calculations.calculate_tm(t600_data)
                    self._update_calculation_table(self.results['tm'], self.tm_table)
                if self.results.get('stm') is None:
                    self.results['stm'] = calculations.calculate_stm(self.results['tm'])
                    self._update_calculation_table(self.results['stm'], self.stm_table)
                tmi_data = calculations.calculate_tmi(self.results['tm'], self.results['stm'])
                self.results['tmi'] = tmi_data
                self._update_calculation_table(tmi_data, self.tmi_table)

            # 3) Calculer K
            if tmi_data.empty or t600_data.empty:
                QMessageBox.warning(self, "Attention", "Les données Tmi ou T600 sont vides.")
                return
            result = calculations.calculate_k(tmi_data, t600_data)
            k_cols = [c for c in result.columns if c.startswith('k_')]
            if not k_cols:
                QMessageBox.warning(self, "Attention", "Aucune colonne k_ n'a été calculée. Vérifiez la correspondance Tmi/T600.")
                return
            self._update_calculation_table(result, self.k_table)
            self.results['k'] = result
            self._update_data_source_selector()
            self._update_available_results()
            QMessageBox.information(self, "Succès", f"Calcul de K effectué avec succès pour {len(k_cols)} colonnes!")
        except Exception as e:
            QMessageBox.critical(self, "Erreur", f"Erreur lors du calcul de K: {str(e)}")
            import traceback
            print(traceback.format_exc())
            QMessageBox.information(self, "Succès", f"Calcul de K effectué avec succès pour {len(k_cols)} colonnes!")
        except Exception as e:
            QMessageBox.critical(self, "Erreur", f"Erreur lors du calcul de K: {str(e)}")
            import traceback
            print(traceback.format_exc())

    def _calculate_sapflow(self):
        """Calcule le flux de sève pour toutes les colonnes SF_"""
        if self.data is None:
            QMessageBox.warning(self, "Attention", "Veuillez d'abord charger des données.")
            return
            
        # Vérifier la présence de colonnes SF_
        sf_cols = [col for col in self.data.columns if col.startswith('SF_')]
        if not sf_cols:
            QMessageBox.warning(self, "Attention", "Aucune colonne SF_ n'a été trouvée dans les données.")
            return
            
        try:
            # Vérifier que K est calculé
            if self.results['k'] is None:
                QMessageBox.warning(self, "Attention", "Veuillez d'abord calculer K.")
                return
                
            k_data = self.results['k']
            
            # Vérifier que k_data contient des colonnes k_
            k_cols = [col for col in k_data.columns if col.startswith('k_')]
            if not k_cols:
                QMessageBox.warning(self, "Attention", "Aucune colonne k_ trouvée dans les données de k.")
                return
            
            # Récupérer les valeurs alpha et beta depuis les champs
            try:
                alpha = float(self.alpha_input.text()) if hasattr(self, 'alpha_input') else 12.95
                beta = float(self.beta_input.text()) if hasattr(self, 'beta_input') else 1.0
            except ValueError:
                QMessageBox.warning(self, "Attention", "Les valeurs alpha et beta doivent être des nombres valides.")
                return
            
            # Calcul du flux de sève
            sapflow_data = calculations.calculate_sapflow(k_data, alpha=alpha, beta=beta)
            
            # Vérification que le calcul a bien produit des résultats
            sap_flow_cols = [col for col in sapflow_data.columns if col.startswith('sap_flow_')]
            if not sap_flow_cols:
                QMessageBox.warning(self, "Attention", "Aucune colonne de flux de sève n'a été calculée.")
                return
            
            self._update_calculation_table(sapflow_data, self.sap_flow_table)
            self.results['sapflow'] = sapflow_data
            
            # Mettre à jour le sélecteur de sources de données
            self._update_data_source_selector()
            
            # Créer une chaîne avec les valeurs des paramètres utilisés
            params_used = f"alpha={alpha}, beta={beta}"
            
            QMessageBox.information(
                self, 
                "Succès", 
                f"Calcul du flux de sève effectué avec succès pour {len(sap_flow_cols)} colonnes!\n\n"
                f"Paramètres utilisés: {params_used}"
            )
            
            # Update the plot if it's showing sap flow data
            if hasattr(self, '_update_sap_flow_plot'):
                self._update_sap_flow_plot()
                
        except Exception as e:
            QMessageBox.critical(self, "Erreur", f"Erreur lors du calcul du flux de sève: {str(e)}")
            import traceback
            print(traceback.format_exc())

    def _save_calculate_sapflow(self):
        """Sauvegarde les résultats du flux de sève calculé dans un fichier CSV"""
        if self.results['sapflow'] is None:
            QMessageBox.warning(self, "Attention", "Aucun résultat de flux de sève à exporter.")
            return
            
        try:
            # Ouvrir la boîte de dialogue pour choisir le fichier
            file_dialog = QFileDialog()
            file_dialog.setDefaultSuffix('csv')
            file_path, selected_filter = file_dialog.getSaveFileName(
                self,
                "Exporter les résultats",
                "",
                "CSV (*.csv)"
            )
            
            if not file_path:  # L'utilisateur a annulé
                return
                
            # Exporter les données
            self.results['sapflow'].to_csv(file_path, index=False)
            
            QMessageBox.information(
                self,
                "Succès",
                f"Les résultats ont été exportés avec succès dans {file_path}"
            )
            
        except Exception as e:
            QMessageBox.critical(self, "Erreur", f"Erreur lors de l'exportation des résultats: {str(e)}")
            
    def _log(self, message: str):
        """Ajoute une ligne au journal avec horodatage et défilement automatique"""
        try:
            ts = datetime.now().strftime('%H:%M:%S')
            line = f"[{ts}] {message}"
            self.log_text.appendPlainText(line)
            self.log_text.verticalScrollBar().setValue(self.log_text.verticalScrollBar().maximum())
            logger.info(message)
        except Exception:
            try:
                logger.info(message)
            except Exception:
                pass

    def _clear_log(self):
        if hasattr(self, 'log_text'):
            self.log_text.clear()

    def _copy_log(self):
        if hasattr(self, 'log_text'):
            self.log_text.selectAll()
            self.log_text.copy()
            self.log_text.moveCursor(self.log_text.textCursor().End)

    def _extract_df_from_table(self, table: QTableWidget):
        """Essaie de reconstruire un DataFrame à partir d'un QTableWidget (en-têtes requis)."""
        try:
            import pandas as pd
            rows = table.rowCount()
            cols = table.columnCount()
            if rows == 0 or cols == 0:
                return None
            headers = [table.horizontalHeaderItem(j).text() if table.horizontalHeaderItem(j) else f'col_{j}' for j in range(cols)]
            data = []
            for i in range(rows):
                row = []
                for j in range(cols):
                    item = table.item(i, j)
                    row.append(item.text() if item else '')
                data.append(row)
            df = pd.DataFrame(data, columns=headers)
            # Convert TIMESTAMP
            if 'TIMESTAMP' in df.columns:
                df['TIMESTAMP'] = pd.to_datetime(df['TIMESTAMP'], errors='coerce')
            # Convert numeric columns
            for c in df.columns:
                if c != 'TIMESTAMP':
                    df[c] = pd.to_numeric(df[c], errors='coerce')
            return df
        except Exception:
            return None

    def _get_result_df(self, key: str):
        """Retourne le DataFrame du résultat si disponible, sinon tente de le reconstruire depuis la table associée."""
        df = self.results.get(key)
        if df is not None:
            return df
        # Fallback à partir des tables
        key_to_table = {
            'tslope': getattr(self, 'tslope_table', None),
            'baseline': getattr(self, 'baseline_table', None),
            'delta_t': getattr(self, 'delta_table', None),
            't600': getattr(self, 't600_table', None),
            'tm': getattr(self, 'tm_table', None),
            'stm': getattr(self, 'stm_table', None),
            'tmi': getattr(self, 'tmi_table', None),
            'k': getattr(self, 'k_table', None),
        }
        table = key_to_table.get(key)
        if table is not None:
            df2 = self._extract_df_from_table(table)
            return df2
        return None

    def _export_result(self, key: str):
        """Exporte un résultat (CSV ou Excel) à partir de self.results[key]"""
        df = self.results.get(key)
        if df is None or (hasattr(df, 'empty') and df.empty):
            QMessageBox.warning(self, "Export", f"Aucune donnée à exporter pour '{key}'.")
            return
        try:
            file_dialog = QFileDialog()
            file_dialog.setDefaultSuffix('csv')
            file_path, selected_filter = file_dialog.getSaveFileName(
                self,
                "Exporter le résultat",
                "",
                "CSV (*.csv);;Excel (*.xlsx)"
            )
            if not file_path:
                return
            if file_path.lower().endswith('.xlsx') or 'Excel' in selected_filter:
                df.to_excel(file_path, index=False)
            else:
                df.to_csv(file_path, index=False)
            self._log(f"Export '{key}' -> {file_path}")
            QMessageBox.information(self, "Export", "Export terminé avec succès.")
        except Exception as e:
            QMessageBox.critical(self, "Erreur d'export", str(e))

    def _import_result(self, key: str, table: QTableWidget = None):
        """Importe un résultat (CSV/Excel) et l’enregistre dans self.results[key]."""
        try:
            file_path, _ = QFileDialog.getOpenFileName(
                self, "Importer des résultats",
                "", "Fichiers de données (*.csv *.xlsx *.xls)"
            )
            if not file_path:
                return
            if file_path.lower().endswith(('.xlsx', '.xls')):
                df = pd.read_excel(file_path)
            else:
                df = pd.read_csv(file_path)
            # Normaliser TIMESTAMP si présent
            if 'TIMESTAMP' in df.columns:
                df['TIMESTAMP'] = pd.to_datetime(df['TIMESTAMP'], errors='coerce')
            self.results[key] = df
            if table is not None:
                self._update_calculation_table(df, table)
            self._update_data_source_selector()
            self._log(f"Import '{key}' depuis {file_path}")
            QMessageBox.information(self, "Import", "Import terminé avec succès.")
        except Exception as e:
            QMessageBox.critical(self, "Erreur d'import", str(e))

    def _update_data_info(self, message=None):
        """Met à jour les informations sur les données"""
        info_text = (message + "\n\n") if message else ""
        
        if self.data is None:
            self.data_info.setText(info_text or "Aucune donnée chargée")
            return
        
        # Informations de base
        info_text += f"Nombre total de lignes : {len(self.data)}\n"
        info_text += f"Nombre de colonnes : {len(self.data.columns)}\n"
        
        # Informations sur la période si TIMESTAMP disponible
        if 'TIMESTAMP' in self.data.columns:
            try:
                start_date = pd.to_datetime(self.data['TIMESTAMP'].min())
                end_date = pd.to_datetime(self.data['TIMESTAMP'].max())
                info_text += "\nPériode couverte :\n"
                if pd.isna(start_date) or pd.isna(end_date):
                    info_text += "Timestamps non disponibles\n"
                else:
                    info_text += f"Du : {start_date.strftime('%d/%m/%Y %H:%M')}\n"
                    info_text += f"Au : {end_date.strftime('%d/%m/%Y %H:%M')}\n"
                    # Mettre à jour les sélecteurs si présents
                    try:
                        if hasattr(self, 'date_start') and hasattr(self, 'date_end'):
                            self.date_start.setDateTime(start_date)
                            self.date_end.setDateTime(end_date)
                        if hasattr(self, 'train_start') and hasattr(self, 'train_end'):
                            self.train_start.setDateTime(start_date)
                            self.train_end.setDateTime(end_date)
                    except Exception:
                        pass
            except Exception:
                pass
        
        # Informations sur les colonnes SF_
        sf_cols = [col for col in self.data.columns if col.startswith('SF_')]
        if sf_cols:
            info_text += f"\nColonnes de flux de sève : {len(sf_cols)}\n"
            info_text += "Noms : " + ", ".join(sf_cols)
        
        self.data_info.setText(info_text)
        
    def _update_data_preview(self):
        """Met à jour l'aperçu des données"""
        if self.data is None:
            return
            
        # Configuration de la table (afficher au plus MAX_PREVIEW_COLS colonnes)
        display_columns = list(self.data.columns[:MAX_PREVIEW_COLS])
        self.data_preview.setRowCount(min(20, len(self.data)))
        self.data_preview.setColumnCount(len(display_columns))
        self.data_preview.setHorizontalHeaderLabels(display_columns)
        
        # Remplissage des données
        for i in range(min(20, len(self.data))):
            for j, col in enumerate(display_columns):
                value = self.data.iloc[i, self.data.columns.get_loc(col)]
                if pd.isna(value):
                    text = ""
                elif isinstance(value, (pd.Timestamp, datetime)):
                    text = value.strftime(self.date_format.text())
                elif isinstance(value, float):
                    text = f"{value:.2f}"
                else:
                    text = str(value)
                item = QTableWidgetItem(text)
                self.data_preview.setItem(i, j, item)
        
        # Ajustement des colonnes
        header = self.data_preview.horizontalHeader()
        for i in range(len(display_columns)):
            header.setSectionResizeMode(i, QHeaderView.Interactive)
            # Définir une largeur maximale pour chaque colonne
            self.data_preview.setColumnWidth(i, 100)
        
        # Activer le défilement horizontal
        self.data_preview.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
        
        # Informer si l'aperçu est tronqué
        try:
            total_cols = len(self.data.columns)
            if total_cols > MAX_PREVIEW_COLS and hasattr(self, 'data_info'):
                hidden = total_cols - MAX_PREVIEW_COLS
                self.data_info.setText((self.data_info.text() + f"\nAperçu tronqué: {hidden} colonnes non affichées.").strip())
        except Exception:
            pass
       
        # Activer le défilement horizontal
        self.data_preview.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
        
        # Informer si l'aperçu est tronqué
        try:
            total_cols = len(self.data.columns)
            if total_cols > MAX_PREVIEW_COLS and hasattr(self, 'data_info'):
                hidden = total_cols - MAX_PREVIEW_COLS
                self.data_info.setText((self.data_info.text() + f"\nAperçu tronqué: {hidden} colonnes non affichées.").strip())
        except Exception:
            pass
        
    def _update_calculation_table(self, data: pd.DataFrame, table: QTableWidget):
        """Met à jour la table avec les résultats des calculs (affichage tronqué si trop volumineux)."""
        if data is None or data.empty:
            return
        
        # Réorganiser les colonnes selon le type de données
        columns = list(data.columns)
        
        # Pour les résultats de k
        if any(col.startswith('k_') for col in columns):
            # Réorganiser les colonnes pour mettre k_ en premier
            timestamp_col = ['TIMESTAMP']
            k_cols = [col for col in columns if col.startswith('k_')]
            other_cols = [col for col in columns if col != 'TIMESTAMP' and not col.startswith('k_')]
            ordered_columns = timestamp_col + k_cols + other_cols
            base_data = data[ordered_columns]
        
        # Pour les résultats de flux de sève
        elif any(col.startswith('sap_flow_') for col in columns):
            # Réorganiser les colonnes pour mettre sap_flow_ en premier
            timestamp_col = ['TIMESTAMP']
            sap_flow_cols = [col for col in columns if col.startswith('sap_flow_')]
            other_cols = [col for col in columns if col != 'TIMESTAMP' and not col.startswith('sap_flow_')]
            ordered_columns = timestamp_col + sap_flow_cols + other_cols
            base_data = data[ordered_columns]
        
        # Autres types de données
        else:
            base_data = data
        
        # Tronquer le nombre de lignes affichées pour éviter les freezes UI
        total_rows = len(base_data)
        if total_rows > MAX_CALC_TABLE_ROWS:
            display_data = base_data.iloc[:MAX_CALC_TABLE_ROWS].copy()
            try:
                self._log(f"Affichage des résultats tronqué: {MAX_CALC_TABLE_ROWS}/{total_rows} lignes affichées.")
            except Exception:
                pass
        else:
            display_data = base_data
            
        # Configuration de la table
        table.setRowCount(len(display_data))
        table.setColumnCount(len(display_data.columns))
        table.setHorizontalHeaderLabels(display_data.columns)
        
        # Remplissage des données
        for i in range(len(display_data)):
            for j in range(len(display_data.columns)):
                value = display_data.iloc[i, j]
                # Formatage des valeurs numériques à 6 décimales
                if isinstance(value, (int, float)) and not pd.isna(value):
                    if display_data.columns[j] != 'TIMESTAMP':  # Ne pas formater la colonne TIMESTAMP
                        value = f"{value:.6f}"
                item = QTableWidgetItem(str(value))
                table.setItem(i, j, item)
                
        # Ajustement de la taille des colonnes (éviter le coût sur très grands tableaux)
        if len(display_data) <= 300:
            table.resizeColumnsToContents()
        
    def _refresh_temp_columns(self):
        """Met à jour la liste des colonnes de température disponibles"""
        if self.data is None:
            return
            
        # Effacer la liste actuelle
        self.temp_cols_list.clear()
        
        # Ajouter toutes les colonnes numériques sauf TIMESTAMP
        numeric_cols = self.data.select_dtypes(include=[np.number]).columns
        temp_cols = [col for col in numeric_cols if col != 'TIMESTAMP']
        self.temp_cols_list.addItems(temp_cols)
        
        # Restaurer la sélection précédente si elle existe
        if 'temp_columns' in self.project_config and self.project_config['temp_columns']:
            for i in range(self.temp_cols_list.count()):
                item = self.temp_cols_list.item(i)
                if item.text() in self.project_config['temp_columns']:
                    item.setSelected(True)
                    
    def _data_source_changed(self):
        """Gère le changement de source de données pour l'affichage"""
        current_source = self.data_source_combo.currentText()
        
        if current_source == "Données principales":
            # Utiliser les données principales
            self._refresh_plot_columns(self.data)
        else:
            # Utiliser les données calculées
            result_keys = {
                "Tslope": "tslope",
                "Baseline": "baseline",
                "Delta-T": "delta_t",
                "T600": "t600",
                "Tm": "tm",
                "sTm": "stm",
                "Tmi": "tmi",
                "k": "k",
                "Sap flow": "sapflow"
            }
            
            result_key = result_keys.get(current_source)
            if result_key and result_key in self.results and self.results[result_key] is not None:
                self._refresh_plot_columns(self.results[result_key])
            else:
                # Si le résultat n'existe pas ou n'est pas calculé, revenir aux données principales
                self._refresh_plot_columns(self.data)
                # Remplacer le popup par une mise à jour du message dans l'interface
                self._update_data_info(message=f"Les données {current_source} ne sont pas disponibles. Utilisation des données principales à la place.")
    
    def _model_data_source_changed(self):
        """Gère le changement de source de données pour le modèle"""
        current_source = self.model_data_source_combo.currentText()
        
        if current_source == "Données brutes":
            # Utiliser les données brutes
            self._refresh_model_columns_with_data(self.data)
        else:
            # Utiliser les données T600 calculées
            if 't600' in self.results and self.results['t600'] is not None:
                self._refresh_model_columns_with_data(self.results['t600'])
            else:
                # Si les données T600 ne sont pas disponibles, revenir aux données brutes
                self.model_data_source_combo.setCurrentIndex(0)
                # Remplacer le popup par une mise à jour du message dans l'interface
                self._update_data_info(message="Les données T600 ne sont pas disponibles. Veuillez d'abord calculer T600 dans l'onglet Calculs.")
    
    def _refresh_model_columns_with_data(self, df):
        """Met à jour les listes de colonnes pour le modèle avec le dataframe spécifié"""
        if df is None:
            self.target_cols_list.clear() # Clear the new list widget
            self.features_list.clear()
            return
            
        # Mise à jour de la colonne cible (maintenant une liste)
        self.target_cols_list.clear()
        
        # Identifier les différents types de colonnes
        sf_cols = [col for col in df.columns if col.startswith('SF_')]
        tc_cols = [col for col in df.columns if col.startswith('TC_')]
        t600_cols = [col for col in df.columns if col.startswith('T600_')]
        other_numeric_cols = [
            col for col in df.select_dtypes(include=[np.number]).columns 
            if not (col.startswith('SF_') or col.startswith('TC_') or col.startswith('T600_') or col == 'TIMESTAMP')
        ]

        # Groupe de colonnes de température (SF_ et TC_)
        temp_cols = sf_cols + tc_cols
        
        if temp_cols:
            sep_item_temp = QListWidgetItem("--- Colonnes de température (SF_*, TC_*) ---")
            sep_item_temp.setFlags(sep_item_temp.flags() & ~Qt.ItemIsSelectable) # Make separator non-selectable
            sep_item_temp.setForeground(Qt.gray)
            self.target_cols_list.addItem(sep_item_temp)
            for col in temp_cols:
                item = QListWidgetItem(col)
                self.target_cols_list.addItem(item)
        
        if t600_cols:
            sep_item_t600 = QListWidgetItem("--- Colonnes T600 calculées ---")
            sep_item_t600.setFlags(sep_item_t600.flags() & ~Qt.ItemIsSelectable) # Make separator non-selectable
            sep_item_t600.setForeground(Qt.blue)
            self.target_cols_list.addItem(sep_item_t600)
            for col in t600_cols:
                item = QListWidgetItem(col)
                self.target_cols_list.addItem(item)

        if other_numeric_cols:
            sep_item_other = QListWidgetItem("--- Autres colonnes numériques ---")
            sep_item_other.setFlags(sep_item_other.flags() & ~Qt.ItemIsSelectable) # Make separator non-selectable
            sep_item_other.setForeground(Qt.darkGray)
            self.target_cols_list.addItem(sep_item_other)
            for col in other_numeric_cols:
                item = QListWidgetItem(col)
                self.target_cols_list.addItem(item)
        
        # Commenting out setCurrentIndex as it's not directly applicable to QListWidget 
        # and the previous logic for setItemData was incorrect.
        # if self.target_cols_list.count() > 0:
        #     for i in range(self.target_cols_list.count()):
        #         list_item = self.target_cols_list.item(i)
        #         # Check if the item is selectable (not a separator)
        #         if list_item and list_item.flags() & Qt.ItemIsSelectable:
        #             self.target_cols_list.setCurrentItem(list_item)
        #             break

        # Mise à jour des colonnes d'entrée (features_list)
        self.features_list.clear()
        numeric_cols_for_features = df.select_dtypes(include=[np.number]).columns.tolist()
        feature_items_to_add = [col for col in numeric_cols_for_features if col != 'TIMESTAMP']

        if feature_items_to_add: # Check if there are numeric columns to add as features
            sep_features_numeric = QListWidgetItem("--- Variables numériques (pour Features) ---")
            sep_features_numeric.setFlags(sep_features_numeric.flags() & ~Qt.ItemIsSelectable) # Make separator non-selectable
            sep_features_numeric.setForeground(Qt.darkGreen)
            self.features_list.addItem(sep_features_numeric)
            for col in feature_items_to_add:
                 self.features_list.addItem(QListWidgetItem(col))
        
        # Mise à jour des dates
        if 'TIMESTAMP' in df.columns:
            min_date = df['TIMESTAMP'].min()
            max_date = df['TIMESTAMP'].max()
            if hasattr(self, 'train_start') and hasattr(self, 'train_end'):
                 self.train_start.setDateTime(min_date)
                 self.train_end.setDateTime(max_date)
            if hasattr(self, 'date_start') and hasattr(self, 'date_end'): 
                 self.date_start.setDateTime(min_date)
                 self.date_end.setDateTime(max_date)

    def _update_model_params_visibility(self, index=None):
        """Met à jour la visibilité des paramètres en fonction du modèle sélectionné"""
        # Vérifier que les layouts existent
        if not hasattr(self, 'rf_layout') or not hasattr(self, 'arima_layout'):
            print("Erreur: Les layouts des paramètres n'ont pas encore été créés")
            return
            
        # Cacher tous les layouts d'abord
        for layout in [self.rf_layout, self.arima_layout]:
            for i in range(layout.count()):
                widget = layout.itemAt(i).widget()
                if widget:
                    widget.setVisible(False)
        
        # Afficher les paramètres du modèle sélectionné
        model_type = self.model_type.currentText()
        
        if model_type == "Random Forest":
            for i in range(self.rf_layout.count()):
                widget = self.rf_layout.itemAt(i).widget()
                if widget:
                    widget.setVisible(True)
        elif model_type == "ARIMA":
            for i in range(self.arima_layout.count()):
                widget = self.arima_layout.itemAt(i).widget()
                if widget:
                    widget.setVisible(True)
    
    def _update_data_source_selector(self):
        """Met à jour le sélecteur de sources de données avec les résultats disponibles"""
        # Sauvegarde des index actuels
        current_index = self.data_source_combo.currentIndex()
        current_model_index = self.model_data_source_combo.currentIndex()
        current_stats_index = self.stats_data_source_combo.currentIndex() if hasattr(self, 'stats_data_source_combo') else 0
        
        # Réinitialiser les combos
        self.data_source_combo.clear()
        self.data_source_combo.addItem("Données principales")
        
        self.model_data_source_combo.clear()
        self.model_data_source_combo.addItem("Données brutes")
        
        if hasattr(self, 'stats_data_source_combo'):
            self.stats_data_source_combo.clear()
            self.stats_data_source_combo.addItem("Données principales")
        
        
        # Ajouter les résultats disponibles
        result_labels = self._get_result_labels()
        
        for key, label in result_labels.items():
            if key in self.results and self.results[key] is not None:
                self.data_source_combo.addItem(label)
                
                # Pour le modèle, n'ajouter que t600
                if key == 't600':
                    self.model_data_source_combo.addItem("Données T600")
                
                # Pour les statistiques, ajouter tous les résultats
                if hasattr(self, 'stats_data_source_combo'):
                    # S'assurer que les données de flux de sève sont incluses
                    self.stats_data_source_combo.addItem(label)
        
        # Restaurer les index si possible
        if current_index < self.data_source_combo.count():
            self.data_source_combo.setCurrentIndex(current_index)
        else:
            self.data_source_combo.setCurrentIndex(0)
            
        if current_model_index < self.model_data_source_combo.count():
            self.model_data_source_combo.setCurrentIndex(current_model_index)
        else:
            self.model_data_source_combo.setCurrentIndex(0)
            
        if hasattr(self, 'stats_data_source_combo'):
            if current_stats_index < self.stats_data_source_combo.count():
                self.stats_data_source_combo.setCurrentIndex(current_stats_index)
            else:
                self.stats_data_source_combo.setCurrentIndex(0)

    def _calculate_all_steps(self):
        """Effectue tous les calculs d'affilée jusqu'à la détermination du flux de sève"""
        if self.data is None:
            QMessageBox.warning(self, "Attention", "Veuillez d'abord charger des données.")
            return
            
        # Vérifier la présence de colonnes SF_
        sf_cols = [col for col in self.data.columns if col.startswith('SF_')]
        if not sf_cols:
            QMessageBox.warning(self, "Attention", "Aucune colonne SF_ n'a été trouvée dans les données.")
            return
            
        try:
            # Étape 1: Calculer tslope
            tslope_data = calculations.calculate_tslope(self.data)
            self._update_calculation_table(tslope_data, self.tslope_table)
            self.results['tslope'] = tslope_data
            
            # Étape 2: Calculer baseline
            pattern = [30, 30, 60, 180, 300, 30, 30, 60, 180, 300, 600]
            baseline_data = calculations.calculate_baseline(self.data, tslope_data, pattern)
            self._update_calculation_table(baseline_data, self.baseline_table)
            self.results['baseline'] = baseline_data
            
            # Étape 3: Calculer delta_t
            delta_t_data = calculations.calculate_delta_t(self.data, baseline_data)
            self._update_calculation_table(delta_t_data, self.delta_table)
            self.results['delta_t'] = delta_t_data
            
# Étape 4: Calculer T600
            t600_data = calculations.create_t600_dataframe(delta_t_data)
            self._update_calculation_table(t600_data, self.t600_table)
            self.results['t600'] = t600_data
            
            # Étape 5: Calculer Tm (configuration automatique)
            data_size = len(t600_data)
            optimal_processes = calculations.get_optimal_process_count(data_size)
            use_parallel = data_size >= 5000
            n_processes = optimal_processes if use_parallel else 1
            
            if use_parallel:
                tm_data = calculations.calculate_tm_parallel(t600_data, n_processes)
            else:
                tm_data = calculations.calculate_tm(t600_data)
            self._update_calculation_table(tm_data, self.tm_table)
            self.results['tm'] = tm_data
            
            # Étape 6: Calculer sTm (configuration automatique)
            data_size = len(tm_data)
            optimal_processes = calculations.get_optimal_process_count(data_size)
            use_parallel = data_size >= 5000
            n_processes = optimal_processes if use_parallel else 1
            
            if use_parallel:
                stm_data = calculations.calculate_stm_parallel(tm_data, n_processes)
            else:
                stm_data = calculations.calculate_stm(tm_data)
            self._update_calculation_table(stm_data, self.stm_table)
            self.results['stm'] = stm_data
            
            # Étape 7: Calculer Tmi (configuration automatique)
            data_size = len(tm_data)
            optimal_processes = calculations.get_optimal_process_count(data_size)
            use_parallel = data_size >= 5000
            n_processes = optimal_processes if use_parallel else 1
            
            if use_parallel:
                tmi_data = calculations.calculate_tmi_parallel(tm_data, stm_data, n_processes)
            else:
                tmi_data = calculations.calculate_tmi(tm_data, stm_data)
            self._update_calculation_table(tmi_data, self.tmi_table)
            self.results['tmi'] = tmi_data
            
            # Étape 8: Calculer K (configuration automatique)
            data_size = len(tmi_data)
            optimal_processes = calculations.get_optimal_process_count(data_size)
            use_parallel = data_size >= 5000
            n_processes = optimal_processes if use_parallel else 1
            
            if use_parallel:
                k_data = calculations.calculate_k_parallel(tmi_data, t600_data, n_processes)
            else:
                k_data = calculations.calculate_k(tmi_data, t600_data)
            self._update_calculation_table(k_data, self.k_table)
            self.results['k'] = k_data
            
            # Étape 9: Calculer le débit de sève
            alpha = self.alpha_value.value()
            beta = self.beta_value.value()
            sapflow_data = calculations.calculate_sapflow(k_data, alpha=alpha, beta=beta)
            self._update_calculation_table(sapflow_data, self.sap_flow_table)
            self.results['sapflow'] = sapflow_data
            
            # Mettre à jour le sélecteur de sources de données
            self._update_data_source_selector()
            
            QMessageBox.information(self, "Succès", "Tous les calculs ont été effectués avec succès!")
        except Exception as e:
            QMessageBox.critical(self, "Erreur", f"Erreur lors des calculs: {str(e)}")

    def _export_sap_flow(self, panel=1):
        """Exporte les données de flux de sève au format CSV pour le panneau spécifié"""
        # Déterminer la source de données à utiliser
        result_key = 'sap_flow_1' if panel == 1 else 'sap_flow_2'
        
        if self.results[result_key] is None:
            QMessageBox.warning(
                self, 
                "Attention",
                f"Aucun résultat de flux de sève à exporter pour le scénario {panel}.\n"
                "Veuillez d'abord calculer le flux de sève."
            )
            return
            
        try:
            # Ouvrir la boîte de dialogue pour choisir le fichier
            file_dialog = QFileDialog()
            file_dialog.setDefaultSuffix('csv')
            file_path, selected_filter = file_dialog.getSaveFileName(
                self,
                f"Exporter les résultats (Scénario {panel})",
                "",
                "CSV (*.csv)"
            )
            
            if not file_path:  # L'utilisateur a annulé
                return
                
            # Exporter les données
            self.results[result_key].to_csv(file_path, index=False)
            
            QMessageBox.information(
                self,
                "Succès",
                f"Les données du scénario {panel} ont été exportées avec succès vers :\n{file_path}"
            )
            
        except Exception as e:
            QMessageBox.critical(
                self,
                "Erreur",
                f"Une erreur est survenue lors de l'exportation : {str(e)}"
            )

    def _create_results_viz_tab(self):
        """Crée l'onglet de visualisation des résultats calculés"""
        layout = QVBoxLayout()
        layout.setSpacing(10)
        
        # Groupe de sélection des résultats à visualiser
        selection_group = QGroupBox("Sélection des résultats")
        selection_layout = QVBoxLayout()
        
        # Sélecteur de types de résultats (sélection multiple)
        result_types_layout = QVBoxLayout()
        result_types_layout.addWidget(QLabel("Types de résultats (sélection multiple):"))
        self.result_types_list = QListWidget()
        self.result_types_list.setSelectionMode(QAbstractItemView.MultiSelection)
        self.result_types_list.setMaximumHeight(120)
        self.result_types_list.itemSelectionChanged.connect(self._results_viz_source_changed)
        result_types_layout.addWidget(self.result_types_list)
        selection_layout.addLayout(result_types_layout)
        
        # Sélection des colonnes à visualiser
        cols_layout = QHBoxLayout()
        
        # Liste des colonnes disponibles
        cols_left_layout = QVBoxLayout()
        cols_left_layout.addWidget(QLabel("Colonnes disponibles:"))
        self.results_viz_cols_list = QListWidget()
        self.results_viz_cols_list.setSelectionMode(QAbstractItemView.MultiSelection)
        self.results_viz_cols_list.setMaximumHeight(120)
        cols_left_layout.addWidget(self.results_viz_cols_list)
        cols_layout.addLayout(cols_left_layout)
        
        # Configuration des axes (nouvelle section)
        axes_layout = QVBoxLayout()
        axes_layout.addWidget(QLabel("Configuration des axes:"))
        
        # Option pour activer le double axe
        self.dual_axis_checkbox = QCheckBox("Utiliser deux axes Y (gauche/droite)")
        self.dual_axis_checkbox.stateChanged.connect(self._on_dual_axis_changed)
        axes_layout.addWidget(self.dual_axis_checkbox)
        
        # Sélection des colonnes pour l'axe droit (initialement caché)
        self.right_axis_label = QLabel("Colonnes pour l'axe droit:")
        self.right_axis_label.setVisible(False)
        axes_layout.addWidget(self.right_axis_label)
        
        self.results_viz_right_axis_list = QListWidget()
        self.results_viz_right_axis_list.setSelectionMode(QAbstractItemView.MultiSelection)
        self.results_viz_right_axis_list.setMaximumHeight(80)
        self.results_viz_right_axis_list.setVisible(False)
        axes_layout.addWidget(self.results_viz_right_axis_list)
        
        # Labels pour les axes
        axis_labels_layout = QGridLayout()
        axis_labels_layout.addWidget(QLabel("Label axe gauche:"), 0, 0)
        self.left_axis_label_edit = QLineEdit("Valeur")
        axis_labels_layout.addWidget(self.left_axis_label_edit, 0, 1)
        
        self.right_axis_label_text = QLabel("Label axe droit:")
        self.right_axis_label_text.setVisible(False)
        axis_labels_layout.addWidget(self.right_axis_label_text, 1, 0)
        
        self.right_axis_label_edit = QLineEdit("Valeur")
        self.right_axis_label_edit.setVisible(False)
        axis_labels_layout.addWidget(self.right_axis_label_edit, 1, 1)
        
        axes_layout.addLayout(axis_labels_layout)
        cols_layout.addLayout(axes_layout)
        
        # Contrôles de période
        period_layout = QVBoxLayout()
        period_layout.addWidget(QLabel("Période d'affichage:"))
        
        period_controls = QGridLayout()
        self.results_viz_date_start = QDateTimeEdit()
        self.results_viz_date_end = QDateTimeEdit()
        self.results_viz_date_start.setCalendarPopup(True)
        self.results_viz_date_end.setCalendarPopup(True)
        self.results_viz_date_start.setDisplayFormat("dd/MM/yyyy HH:mm")
        self.results_viz_date_end.setDisplayFormat("dd/MM/yyyy HH:mm")
        
        period_controls.addWidget(QLabel("Début:"), 0, 0)
        period_controls.addWidget(self.results_viz_date_start, 0, 1)
        period_controls.addWidget(QLabel("Fin:"), 1, 0)
        period_controls.addWidget(self.results_viz_date_end, 1, 1)
        period_layout.addLayout(period_controls)
        
        # Boutons d'action
        buttons_layout = QHBoxLayout()
        update_results_btn = QPushButton("Mettre à jour le graphique")
        update_results_btn.clicked.connect(self._update_results_viz_plot)
        export_results_btn = QPushButton("Exporter les données")
        export_results_btn.clicked.connect(self._export_results_viz)
        buttons_layout.addWidget(update_results_btn)
        buttons_layout.addWidget(export_results_btn)
        period_layout.addLayout(buttons_layout)
        
        cols_layout.addLayout(period_layout)
        selection_layout.addLayout(cols_layout)
        
        selection_group.setLayout(selection_layout)
        layout.addWidget(selection_group)
        
        # Groupe de visualisation
        viz_group = QGroupBox("Graphique des résultats")
        viz_layout = QVBoxLayout()
        
        # Options de visualisation
        viz_options_layout = QHBoxLayout()
        viz_options_layout.addWidget(QLabel("Type de graphique:"))
        self.results_viz_type_combo = QComboBox()
        self.results_viz_type_combo.addItems(["Courbes temporelles", "Boîtes à moustaches", "Histogrammes"])
        self.results_viz_type_combo.currentIndexChanged.connect(self._update_results_viz_plot)
        viz_options_layout.addWidget(self.results_viz_type_combo)
        viz_options_layout.addStretch()
        viz_layout.addLayout(viz_options_layout)
        
        # Widget de graphique
        self.results_viz_plot = pg.PlotWidget()
        self.results_viz_plot.setBackground('w')
        self.results_viz_plot.showGrid(x=True, y=True)
        self.results_viz_plot.setMinimumHeight(400)
        viz_layout.addWidget(self.results_viz_plot)
        
        viz_group.setLayout(viz_layout)
        layout.addWidget(viz_group, 1)  # Stretch factor pour occuper l'espace restant
        
        # Groupe de statistiques rapides
        stats_group = QGroupBox("Statistiques rapides")
        stats_layout = QVBoxLayout()
        
        # Tableau de statistiques
        self.results_viz_stats_table = QTableWidget()
        self.results_viz_stats_table.setMaximumHeight(150)
        self.results_viz_stats_table.setColumnCount(7)
        self._configure_table_resizing(self.results_viz_stats_table)
        self.results_viz_stats_table.setHorizontalHeaderLabels([
            "Colonne", "Moyenne", "Médiane", "Écart-type", "Min", "Max", "Valeurs manquantes"
        ])
        header = self.results_viz_stats_table.horizontalHeader()
        for i in range(7):
            header.setSectionResizeMode(i, QHeaderView.Stretch)
        
        stats_layout.addWidget(self.results_viz_stats_table)
        stats_group.setLayout(stats_layout)
        layout.addWidget(stats_group)
        
        self.results_viz_tab.setLayout(layout)
        
        # Initialiser la liste des résultats disponibles
        self._update_available_results()

    def _on_dual_axis_changed(self):
        """Appelé quand l'option double axe est modifiée"""
        is_dual = self.dual_axis_checkbox.isChecked()
        
        # Afficher/masquer les contrôles de l'axe droit
        self.right_axis_label.setVisible(is_dual)
        self.results_viz_right_axis_list.setVisible(is_dual)
        self.right_axis_label_text.setVisible(is_dual)
        self.right_axis_label_edit.setVisible(is_dual)
        
        if is_dual:
            # Copier les colonnes disponibles dans la liste de l'axe droit
            self.results_viz_right_axis_list.clear()
            for i in range(self.results_viz_cols_list.count()):
                item = self.results_viz_cols_list.item(i)
                self.results_viz_right_axis_list.addItem(item.text())
        else:
            # Vider la liste de l'axe droit
            self.results_viz_right_axis_list.clear()

    def _update_available_results(self):
        """Met à jour la liste des types de résultats disponibles"""
        # Sauvegarder les sélections actuelles
        current_selections = [item.text() for item in self.result_types_list.selectedItems()]
        
        # Mapping des types de résultats vers les clés dans self.results
        all_result_types = {
            "Tslope": "tslope",
            "Baseline": "baseline", 
            "Delta-T": "delta_t",
            "T600": "t600",
            "Tm": "tm",
            "sTm": "stm", 
            "Tmi": "tmi",
            "k": "k",
            "Sap flow": "sapflow",
            "Sap flow (Scénario 1)": "sap_flow_1",
            "Sap flow (Scénario 2)": "sap_flow_2"
        }
        
        # Filtrer pour ne garder que les résultats qui existent
        available_results = []
        for display_name, result_key in all_result_types.items():
            if result_key in self.results and self.results[result_key] is not None:
                available_results.append(display_name)
        
        # Mettre à jour la liste
        self.result_types_list.clear()
        if available_results:
            for result_name in available_results:
                item = QListWidgetItem(result_name)
                self.result_types_list.addItem(item)
                
                # Restaurer la sélection si elle était précédemment sélectionnée
                if result_name in current_selections:
                    item.setSelected(True)
            
            # Si aucune sélection précédente, sélectionner le premier élément
            if not current_selections and available_results:
                self.result_types_list.item(0).setSelected(True)
                
            # Mettre à jour l'affichage
            self._results_viz_source_changed()
        else:
            # Aucun résultat disponible
            self.results_viz_cols_list.clear()

    def _create_stats_tab(self):
        """Crée l'onglet de statistiques"""
        layout = QVBoxLayout()
        
        # Sélection de la source de données
        source_layout = QHBoxLayout()
        source_layout.addWidget(QLabel("Source de données:"))
        self.stats_data_source_combo = QComboBox()
        self.stats_data_source_combo.addItem("Données principales")
        self.stats_data_source_combo.currentIndexChanged.connect(self._stats_data_source_changed)
        source_layout.addWidget(self.stats_data_source_combo)
        layout.addLayout(source_layout)
        
        # Groupe de sélection des colonnes
        select_group = QGroupBox("Sélection des colonnes")
        select_layout = QVBoxLayout()
        
        # Liste des colonnes disponibles
        self.stats_cols_list = QListWidget()
        self.stats_cols_list.setSelectionMode(QAbstractItemView.MultiSelection)
        self.stats_cols_list.setMinimumHeight(150)
        select_layout.addWidget(QLabel("Sélectionnez les colonnes à analyser:"))
        select_layout.addWidget(self.stats_cols_list)
        
        # Groupe pour la combinaison de capteurs
        combine_layout = QHBoxLayout()
        combine_layout.addWidget(QLabel("Combiner les capteurs avec le préfixe:"))
        self.combine_prefix = QLineEdit()
        self.combine_prefix.setPlaceholderText("Ex: SF_ ou T600_")
        combine_layout.addWidget(self.combine_prefix)
        combine_btn = QPushButton("Combiner")
        combine_btn.clicked.connect(self._combine_sensors_stats)
        combine_layout.addWidget(combine_btn)
        select_layout.addLayout(combine_layout)
        
        select_group.setLayout(select_layout)
        
        # Groupe des actions
        actions_group = QGroupBox("Actions")
        actions_layout = QHBoxLayout()
        
        # Boutons
        calculate_btn = QPushButton("Calculer les statistiques")
        calculate_btn.clicked.connect(self._calculate_stats)
        export_btn = QPushButton("Exporter les statistiques")
        export_btn.clicked.connect(self._export_stats)
        
        actions_layout.addWidget(calculate_btn)
        actions_layout.addWidget(export_btn)
        actions_group.setLayout(actions_layout)
        
        # Groupe des statistiques descriptives
        desc_group = QGroupBox("Statistiques descriptives")
        desc_layout = QVBoxLayout()
        
        # Tableau des statistiques
        self.stats_table = QTableWidget()
        self.stats_table.setMinimumHeight(200)
        self.stats_table.setColumnCount(9)
        self._configure_table_resizing(self.stats_table)
        self.stats_table.setHorizontalHeaderLabels([
            "Colonne", "Moyenne", "Médiane", "Écart-type", 
            "Min", "Max", "Q1", "Q3", "Valeurs manquantes"
        ])
        header = self.stats_table.horizontalHeader()
        for i in range(9):
            header.setSectionResizeMode(i, QHeaderView.Stretch)
        
        desc_layout.addWidget(self.stats_table)
        
        # Tableau des moyennes combinées
        combined_means_label = QLabel("Moyennes combinées des capteurs sélectionnés")
        desc_layout.addWidget(combined_means_label)
        
        self.combined_means_table = QTableWidget()
        self.combined_means_table.setMinimumHeight(150)
        self.combined_means_table.setColumnCount(3)
        self._configure_table_resizing(self.combined_means_table)
        self.combined_means_table.setHorizontalHeaderLabels([
            "Groupe", "Moyenne", "Nombre de capteurs"
        ])
        header_combined = self.combined_means_table.horizontalHeader()
        for i in range(3):
            header_combined.setSectionResizeMode(i, QHeaderView.Stretch)
        
        desc_layout.addWidget(self.combined_means_table)
        desc_group.setLayout(desc_layout)
        
        # Groupe des graphiques
        plots_group = QGroupBox("Visualisations")
        plots_layout = QVBoxLayout()
        
        # Sélecteur de type de graphique
        plot_type_layout = QHBoxLayout()
        plot_type_layout.addWidget(QLabel("Type de graphique:"))
        self.plot_type_combo = QComboBox()
        self.plot_type_combo.addItems(["Boîte à moustaches", "Histogramme", "Densité"])
        self.plot_type_combo.currentIndexChanged.connect(self._update_stats_plot)
        plot_type_layout.addWidget(self.plot_type_combo)
        plots_layout.addLayout(plot_type_layout)
        
        # Widget de graphique
        self.stats_plot = pg.PlotWidget()
        self.stats_plot.setBackground('w')
        self.stats_plot.setMinimumHeight(300)
        self.stats_plot.showGrid(x=True, y=True)
        plots_layout.addWidget(self.stats_plot)
        
        plots_group.setLayout(plots_layout)
        
        # Ajout des groupes à l'onglet
        layout.addWidget(select_group)
        layout.addWidget(actions_group)
        layout.addWidget(desc_group)
        layout.addWidget(plots_group)
        
        self.stats_tab.setLayout(layout)
        
    def _combine_sensors_stats(self):
        """Combine les statistiques de plusieurs capteurs ayant le même préfixe"""
        # Déterminer la source de données
        source = self.stats_data_source_combo.currentText()
        
        if source == "Données principales":
            df = self.data
        else:
            # Trouver la source dans les résultats
            df = None
            for key, label in self._get_result_labels().items():
                if label == source and key in self.results and self.results[key] is not None:
                    df = self.results[key]
                    break
        
        if df is None:
            QMessageBox.warning(self, "Attention", "Aucune donnée disponible")
            return
            
        # Récupérer le préfixe
        prefix = self.combine_prefix.text().strip()
        if not prefix:
            QMessageBox.warning(self, "Attention", "Veuillez spécifier un préfixe")
            return
            
        # Trouver toutes les colonnes avec ce préfixe
        cols = [col for col in df.columns if col.startswith(prefix)]
        if not cols:
            QMessageBox.warning(self, "Attention", f"Aucune colonne trouvée avec le préfixe '{prefix}'")
            return
            
        try:
            # Calculer les statistiques combinées
            combined_data = pd.DataFrame()
            for col in cols:
                combined_data = pd.concat([combined_data, df[col]], axis=0)
            
            # Calculer les statistiques
            valid_count = len(combined_data.dropna())
            total_count = len(combined_data)
            
            if valid_count > 0:
                stats = {
                    'moyenne': combined_data.mean(),
                    'mediane': combined_data.median(),
                    'ecart_type': combined_data.std(),
                    'min': combined_data.min(),
                    'max': combined_data.max(),
                    'q1': combined_data.quantile(0.25),
                    'q3': combined_data.quantile(0.75),
                    'na': f"{combined_data.isna().sum()}/{total_count} ({combined_data.isna().sum()/total_count*100:.1f}%)"
                }
                
                # Ajouter une ligne au tableau
                current_row = self.stats_table.rowCount()
                self.stats_table.setRowCount(current_row + 1)
                
                # Remplir la ligne avec les statistiques combinées
                self.stats_table.setItem(current_row, 0, QTableWidgetItem(f"Combiné ({prefix}*)"))
                self.stats_table.setItem(current_row, 1, QTableWidgetItem(f"{stats['moyenne']:.4f}"))
                self.stats_table.setItem(current_row, 2, QTableWidgetItem(f"{stats['mediane']:.4f}"))
                self.stats_table.setItem(current_row, 3, QTableWidgetItem(f"{stats['ecart_type']:.4f}"))
                self.stats_table.setItem(current_row, 4, QTableWidgetItem(f"{stats['min']:.4f}"))
                self.stats_table.setItem(current_row, 5, QTableWidgetItem(f"{stats['max']:.4f}"))
                self.stats_table.setItem(current_row, 6, QTableWidgetItem(f"{stats['q1']:.4f}"))
                self.stats_table.setItem(current_row, 7, QTableWidgetItem(f"{stats['q3']:.4f}"))
                self.stats_table.setItem(current_row, 8, QTableWidgetItem(stats['na']))
                
                # Mettre en évidence la ligne combinée
                for col in range(self.stats_table.columnCount()):
                    item = self.stats_table.item(current_row, col)
                    item.setBackground(pg.mkColor('#e6f3ff'))  # Bleu clair
                
                QMessageBox.information(
                    self,
                    "Succès",
                    f"Statistiques combinées calculées pour {len(cols)} colonnes avec le préfixe '{prefix}'"
                )
            else:
                QMessageBox.warning(self, "Attention", "Aucune donnée valide trouvée pour la combinaison")
                
        except Exception as e:
            QMessageBox.critical(self, "Erreur", f"Erreur lors de la combinaison des statistiques : {str(e)}")
    
    def _stats_data_source_changed(self):
        """Gère le changement de source de données dans l'onglet statistiques"""
        source = self.stats_data_source_combo.currentText()
        
        if source == "Données principales" and self.data is not None:
            self._refresh_stats_columns(self.data)
        else:
            # Rechercher la source dans les résultats
            for key, label in self._get_result_labels().items():
                if label == source and key in self.results and self.results[key] is not None:
                    self._refresh_stats_columns(self.results[key])
                    break
    
    def _refresh_stats_columns(self, df):
        """Met à jour la liste des colonnes disponibles pour les statistiques"""
        if df is None:
            return
            
        # Effacer la liste actuelle
        self.stats_cols_list.clear()
        
        # Récupérer les colonnes numériques uniquement
        numeric_cols = df.select_dtypes(include=[np.number]).columns.tolist()
        
        # Ajouter les colonnes à la liste
        if numeric_cols:
            self.stats_cols_list.addItems(numeric_cols)
        
    def _calculate_stats(self):
        """Calcule les statistiques descriptives pour les colonnes sélectionnées"""
        # Déterminer la source de données
        source = self.stats_data_source_combo.currentText()
        
        if source == "Données principales":
            df = self.data
        else:
            # Trouver la source dans les résultats
            df = None
            for key, label in self._get_result_labels().items():
                if label == source and key in self.results and self.results[key] is not None:
                    df = self.results[key]
                    break
        
        if df is None:
            QMessageBox.warning(self, "Attention", "Aucune donnée disponible")
            return
            
        selected_cols = [item.text() for item in self.stats_cols_list.selectedItems()]
        if not selected_cols:
            QMessageBox.warning(self, "Attention", "Veuillez sélectionner au moins une colonne")
            return
            
        # Calcul des statistiques
        self.stats_table.setRowCount(len(selected_cols))
        
        # Dictionnaire pour stocker les moyennes par préfixe
        prefix_means = {}
        
        for i, col in enumerate(selected_cols):
            data = df[col].copy()
            valid_count = len(data.dropna())
            total_count = len(data)
            
            if valid_count > 0:
                stats = {
                    'moyenne': data.mean(),
                    'mediane': data.median(),
                    'ecart_type': data.std(),
                    'min': data.min(),
                    'max': data.max(),
                    'q1': data.quantile(0.25),
                    'q3': data.quantile(0.75),
                    'na': f"{data.isna().sum()}/{total_count} ({data.isna().sum()/total_count*100:.1f}%)"
                }
                
                # Remplissage du tableau
                self.stats_table.setItem(i, 0, QTableWidgetItem(col))
                self.stats_table.setItem(i, 1, QTableWidgetItem(f"{stats['moyenne']:.4f}"))
                self.stats_table.setItem(i, 2, QTableWidgetItem(f"{stats['mediane']:.4f}"))
                self.stats_table.setItem(i, 3, QTableWidgetItem(f"{stats['ecart_type']:.4f}"))
                self.stats_table.setItem(i, 4, QTableWidgetItem(f"{stats['min']:.4f}"))
                self.stats_table.setItem(i, 5, QTableWidgetItem(f"{stats['max']:.4f}"))
                self.stats_table.setItem(i, 6, QTableWidgetItem(f"{stats['q1']:.4f}"))
                self.stats_table.setItem(i, 7, QTableWidgetItem(f"{stats['q3']:.4f}"))
                self.stats_table.setItem(i, 8, QTableWidgetItem(stats['na']))
                
                # Extraire le préfixe (ex: SF_1 -> SF_)
                prefix = None
                for potential_prefix in ['SF_', 'T600_', 'Tm_', 'K_']:
                    if col.startswith(potential_prefix):
                        prefix = potential_prefix
                        break
                
                if prefix:
                    if prefix not in prefix_means:
                        prefix_means[prefix] = {'values': [], 'count': 0}
                    prefix_means[prefix]['values'].append(stats['moyenne'])
                    prefix_means[prefix]['count'] += 1
            else:
                # Aucune valeur valide
                self.stats_table.setItem(i, 0, QTableWidgetItem(col))
                for j in range(1, 8):
                    self.stats_table.setItem(i, j, QTableWidgetItem("N/A"))
                self.stats_table.setItem(i, 8, QTableWidgetItem(f"{total_count}/{total_count} (100%)"))
        
        # Mise à jour du tableau des moyennes combinées
        self._update_combined_means_table(prefix_means)
        
        # Mise à jour du graphique
        self._update_stats_plot()
    
    def _update_combined_means_table(self, prefix_means):
        """Met à jour le tableau des moyennes combinées
        
        Args:
            prefix_means (dict): Dictionnaire contenant les moyennes par préfixe
        """
        # Vider le tableau
        self.combined_means_table.setRowCount(0)
        
        if not prefix_means:
            return
            
        # Ajouter une ligne pour chaque préfixe
        row = 0
        for prefix, data in prefix_means.items():
            if data['count'] > 0:
                # Calculer la moyenne des moyennes
                combined_mean = sum(data['values']) / len(data['values'])
                
                # Ajouter une ligne
                self.combined_means_table.insertRow(row)
                self.combined_means_table.setItem(row, 0, QTableWidgetItem(f"{prefix}*"))
                self.combined_means_table.setItem(row, 1, QTableWidgetItem(f"{combined_mean:.4f}"))
                self.combined_means_table.setItem(row, 2, QTableWidgetItem(str(data['count'])))
                
                # Mettre en évidence la ligne
                for col in range(self.combined_means_table.columnCount()):
                    item = self.combined_means_table.item(row, col)
                    item.setBackground(pg.mkColor('#e6f3ff'))  # Bleu clair
                
                row += 1
        
        # Ajouter une ligne pour la moyenne globale si plusieurs préfixes
        if len(prefix_means) > 1:
            all_values = []
            total_count = 0
            
            for data in prefix_means.values():
                all_values.extend(data['values'])
                total_count += data['count']
            
            if all_values:
                global_mean = sum(all_values) / len(all_values)
                
                self.combined_means_table.insertRow(row)
                self.combined_means_table.setItem(row, 0, QTableWidgetItem("TOUS"))
                self.combined_means_table.setItem(row, 1, QTableWidgetItem(f"{global_mean:.4f}"))
                self.combined_means_table.setItem(row, 2, QTableWidgetItem(str(total_count)))
                
                # Mettre en évidence la ligne en gras
                for col in range(self.combined_means_table.columnCount()):
                    item = self.combined_means_table.item(row, col)
                    item.setBackground(pg.mkColor('#d1e7ff'))  # Bleu plus foncé
                    font = item.font()
                    font.setBold(True)
                    item.setFont(font)
    
    def _update_stats_plot(self):
        """Met à jour le graphique statistique"""
        self.stats_plot.clear()
        
        # Déterminer la source de données
        source = self.stats_data_source_combo.currentText()
        
        if source == "Données principales":
            df = self.data
        else:
            # Trouver la source dans les résultats
            df = None
            for key, label in self._get_result_labels().items():
                if label == source and key in self.results and self.results[key] is not None:
                    df = self.results[key]
                    break
        
        if df is None:
            return
            
        selected_cols = [item.text() for item in self.stats_cols_list.selectedItems()]
        if not selected_cols:
            return
            
        plot_type = self.plot_type_combo.currentText()
        
        if plot_type == "Boîte à moustaches":
            # Paramètres de style améliorés
            box_width = 0.6
            spacing = 0.3
            
            # Palette de couleurs modernes
            modern_colors = [
                '#3498db',  # Bleu moderne
                '#e74c3c',  # Rouge moderne
                '#2ecc71',  # Vert moderne
                '#f39c12',  # Orange moderne
                '#9b59b6',  # Violet moderne
                '#1abc9c',  # Turquoise moderne
                '#34495e',  # Gris foncé moderne
                '#e67e22',  # Orange foncé
                '#95a5a6',  # Gris clair
                '#c0392b'   # Rouge foncé
            ]
            
            # Créer le box plot pour chaque colonne
            positions = []
            for i, col in enumerate(selected_cols):
                if col in df.columns:
                    # Position du box plot sur l'axe X
                    pos = i * (box_width + spacing)
                    positions.append((pos, col))
                    
                    # Récupérer les statistiques pour cette colonne
                    values = df[col].dropna().values
                    if len(values) == 0:
                        continue
                        
                    # Calculer les statistiques avec IQR pour les outliers
                    q1 = np.percentile(values, 25)
                    median = np.percentile(values, 50)
                    q3 = np.percentile(values, 75)
                    iqr = q3 - q1
                    
                    # Whiskers basés sur 1.5 * IQR (méthode standard)
                    whisker_low = max(values.min(), q1 - 1.5 * iqr)
                    whisker_high = min(values.max(), q3 + 1.5 * iqr)
                    
                    # Identifier les outliers
                    outliers = values[(values < whisker_low) | (values > whisker_high)]
                    
                    # Obtenir la couleur moderne
                    color_hex = modern_colors[i % len(modern_colors)]
                    
                    # Convertir la couleur hex en RGB pour pyqtgraph
                    color_rgb = tuple(int(color_hex[j:j+2], 16) for j in (1, 3, 5))
                    
                    # Styles de ligne et remplissage
                    box_pen = pg.mkPen(color=color_rgb, width=2)
                    median_pen = pg.mkPen(color=(255, 255, 255), width=3)  # Médiane en blanc
                    whisker_pen = pg.mkPen(color=color_rgb, width=1.5, style=pg.QtCore.Qt.DashLine)
                    
                    # Créer la boîte remplie (Q1-Q3)
                    box_item = pg.PlotCurveItem()
                    box_x = [pos - box_width/2, pos + box_width/2, pos + box_width/2, pos - box_width/2, pos - box_width/2]
                    box_y = [q1, q1, q3, q3, q1]
                    
                    # Remplissage avec transparence
                    brush = pg.mkBrush(color=(*color_rgb, 100))  # Transparence de 100/255
                    box_item.setData(box_x, box_y, pen=box_pen, brush=brush, fillLevel=None)
                    self.stats_plot.addItem(box_item)
                    
                    # Dessiner la ligne médiane (plus épaisse et en blanc)
                    self.stats_plot.plot(
                        [pos - box_width/2, pos + box_width/2],
                        [median, median],
                        pen=median_pen
                    )
                    
                    # Dessiner les moustaches (whiskers) avec style pointillé
                    # Ligne verticale du bas (Q1 au whisker bas)
                    self.stats_plot.plot(
                        [pos, pos],
                        [q1, whisker_low],
                        pen=whisker_pen
                    )
                    
                    # Ligne verticale du haut (Q3 au whisker haut)
                    self.stats_plot.plot(
                        [pos, pos],
                        [q3, whisker_high],
                        pen=whisker_pen
                    )
                    
                    # Lignes horizontales pour les whiskers (plus courtes)
                    whisker_cap_width = box_width/4
                    self.stats_plot.plot(
                        [pos - whisker_cap_width, pos + whisker_cap_width],
                        [whisker_low, whisker_low],
                        pen=box_pen
                    )
                    self.stats_plot.plot(
                        [pos - whisker_cap_width, pos + whisker_cap_width],
                        [whisker_high, whisker_high],
                        pen=box_pen
                    )
                    
                    # Afficher les outliers comme des points
                    if len(outliers) > 0:
                        outlier_x = [pos] * len(outliers)
                        scatter = pg.ScatterPlotItem(
                            x=outlier_x,
                            y=outliers,
                            size=8,
                            pen=pg.mkPen(color=color_rgb, width=1),
                            brush=pg.mkBrush(color=(*color_rgb, 150)),
                            symbol='o'
                        )
                        self.stats_plot.addItem(scatter)
                    
                    # Ajouter un petit point pour la moyenne
                    mean_val = np.mean(values)
                    mean_scatter = pg.ScatterPlotItem(
                        x=[pos],
                        y=[mean_val],
                        size=6,
                        pen=pg.mkPen(color=(0, 0, 0), width=1),
                        brush=pg.mkBrush(color=(255, 255, 255)),
                        symbol='d'  # Diamant pour la moyenne
                    )
                    self.stats_plot.addItem(mean_scatter)
            
            # Configurer les axes avec un style amélioré
            self.stats_plot.setLabel('left', 'Valeur', **{'color': '#2c3e50', 'font-size': '12pt'})
            self.stats_plot.setLabel('bottom', 'Variables', **{'color': '#2c3e50', 'font-size': '12pt'})
            
            # Configurer l'axe X avec des étiquettes pour chaque box plot
            if positions:
                x_vals = [pos for pos, _ in positions]
                x_labels = [col for _, col in positions]
                ticks = [(pos, label) for pos, label in zip(x_vals, x_labels)]
                
                x_axis = self.stats_plot.getAxis('bottom')
                x_axis.setTicks([ticks])
                
                # Style de l'axe
                x_axis.setPen(pg.mkPen(color='#34495e', width=1))
                y_axis = self.stats_plot.getAxis('left')
                y_axis.setPen(pg.mkPen(color='#34495e', width=1))
                
                # Définir les limites de l'axe X pour bien centrer les box plots
                if x_vals:
                    min_x = min(x_vals) - box_width
                    max_x = max(x_vals) + box_width
                    self.stats_plot.setXRange(min_x, max_x)
            
            # Améliorer la grille
            self.stats_plot.showGrid(x=False, y=True, alpha=0.3)
            
            # Ajouter une légende explicative (si pas trop de colonnes)
            if len(positions) <= 5:
                legend_text = "◊ Moyenne  ● Outliers  ▬ Médiane"
                legend_item = pg.TextItem(legend_text, color='#7f8c8d', anchor=(1, 0))
                self.stats_plot.addItem(legend_item)
                
                # Positionner la légende en haut à droite
                if positions:
                    max_y = max([np.percentile(df[col].dropna().values, 95) for _, col in positions if col in df.columns])
                    legend_item.setPos(max(x_vals), max_y)
            
        elif plot_type == "Histogramme":
            self.stats_plot.addLegend()
            for i, col in enumerate(selected_cols):
                data = df[col].dropna()
                if len(data) == 0:
                    continue
                    
                # Obtenir une couleur pour cette série
                colors = ['b', 'r', 'g', 'c', 'm', 'y', 'k']
                color = colors[i % len(colors)]
                
                y, x = np.histogram(data, bins=30)
                x = (x[:-1] + x[1:]) / 2
                self.stats_plot.plot(x, y, stepMode=True, fillLevel=0, 
                                    brush=(i*50,50,200,150), pen=color, name=col)
                
        elif plot_type == "Densité":
            try:
                from scipy import stats as scipy_stats
                
                self.stats_plot.addLegend()
                for i, col in enumerate(selected_cols):
                    data = df[col].dropna()
                    if len(data) == 0:
                        continue
                        
                    # Obtenir une couleur pour cette série
                    colors = ['b', 'r', 'g', 'c', 'm', 'y', 'k']
                    color = colors[i % len(colors)]
                    
                    # Estimation de la densité par noyau
                    kernel = scipy_stats.gaussian_kde(data)
                    x = np.linspace(data.min(), data.max(), 100)
                    self.stats_plot.plot(x, kernel(x), pen=color, name=col)
            except ImportError:
                QMessageBox.warning(self, "Attention", "Le module scipy est nécessaire pour afficher les densités")
                
        # Ajustement automatique de l'axe Y
        self.stats_plot.enableAutoRange(axis='y')
    
    def _get_result_labels(self):
        """Retourne un dictionnaire associant les clés de résultats à leurs labels"""
        return {
            'tslope': "Tslope",
            'baseline': "Baseline",
            'delta_t': "Delta-T",
            't600': "T600",
            'tm': "Tm",
            'stm': "sTm", 
            'tmi': "Tmi",
            'k': "k",
            'sapflow': "Sap flow",
            'sap_flow_1': "Sap flow (Scénario 1)",
            'sap_flow_2': "Sap flow (Scénario 2)"
        }
        
    def _export_stats(self):
        """Exporte les statistiques au format CSV"""
        if self.stats_table.rowCount() == 0:
            QMessageBox.warning(self, "Attention", "Aucune statistique à exporter")
            return
            
        try:
            file_path, _ = QFileDialog.getSaveFileName(
                self,
                "Exporter les statistiques",
                "",
                "CSV (*.csv)"
            )
            
            if not file_path:
                return
                
            # Création du DataFrame
            data = []
            headers = [self.stats_table.horizontalHeaderItem(i).text() 
                      for i in range(self.stats_table.columnCount())]
            
            for row in range(self.stats_table.rowCount()):
                row_data = []
                for col in range(self.stats_table.columnCount()):
                    item = self.stats_table.item(row, col)
                    row_data.append(item.text() if item else "")
                data.append(row_data)
            
            # Export
            pd.DataFrame(data, columns=headers).to_csv(file_path, index=False)
            
            QMessageBox.information(
                self,
                "Succès",
                f"Les statistiques ont été exportées vers:\n{file_path}"
            )
            
        except Exception as e:
            QMessageBox.critical(
                self,
                "Erreur",
                f"Une erreur est survenue lors de l'exportation : {str(e)}"
            )

    def _load_settings(self):
        """Charge les paramètres depuis le fichier JSON."""
        try:
            if os.path.exists(self.config_file_path):
                with open(self.config_file_path, 'r') as f:
                    settings_data = json.load(f)
                    self.last_import_path = settings_data.get('last_import_path', "")
                    
                    # Load column colors
                    colors_hex = settings_data.get('column_colors', {})
                    self.column_colors = {name: QColor(hex_val) for name, hex_val in colors_hex.items()}

            else:
                self.last_import_path = "" # Default if file doesn't exist
        except (json.JSONDecodeError, IOError) as e:
            print(f"Erreur lors du chargement des paramètres: {e}")
            self.last_import_path = "" # Default on error

    def _save_settings(self):
        """Sauvegarde les paramètres dans le fichier JSON."""
        # Convert QColor objects to hex strings for JSON serialization
        colors_hex = {name: color.name() for name, color in self.column_colors.items()}
        settings_data = {
            'last_import_path': self.last_import_path,
            'column_colors': colors_hex 
        }
        try:
            with open(self.config_file_path, 'w') as f:
                json.dump(settings_data, f, indent=4)
        except IOError as e:
            print(f"Erreur lors de la sauvegarde des paramètres: {e}")
            # Optionnel: Informer l'utilisateur si la sauvegarde échoue
            # QMessageBox.warning(self, "Erreur de sauvegarde", f"Impossible d'enregistrer les paramètres: {e}")

    def _open_color_selection_dialog(self):
        """Ouvre la boîte de dialogue pour sélectionner les couleurs des colonnes."""
        selected_items = self.plot_cols_list.selectedItems()
        if not selected_items:
            QMessageBox.information(self, "Information", "Veuillez d'abord sélectionner des colonnes à afficher.")
            return

        column_names = [item.text() for item in selected_items]
        
        # Utiliser une copie pour que les modifications dans le dialogue ne soient pas directes
        # avant confirmation (si le dialogue est annulé)
        current_colors_copy = self.column_colors.copy()

        dialog = ColumnColorDialog(column_names, current_colors_copy, self)
        if dialog.exec_() == QDialog.Accepted:
            self.column_colors.update(dialog.get_selected_colors())
            self._update_plot() # Refresh plot with new colors

    def _fill_missing(self):
        """Complète les valeurs manquantes pour chaque colonne cible sélectionnée,
        en utilisant une approche de modélisation locale par segment ou le modèle global entraîné."""
        if not self.models:
            QMessageBox.warning(self, "Erreur", "Veuillez d'abord entraîner les modèles.")
            return

        selected_target_items = self.target_cols_list.selectedItems()
        if not selected_target_items:
            QMessageBox.warning(self, "Erreur", "Veuillez sélectionner au moins une colonne cible à compléter.")
            return
            
        target_cols = [item.text() for item in selected_target_items if item.flags() & Qt.ItemIsSelectable]
        if not target_cols:
            QMessageBox.warning(self, "Erreur", "Veuillez sélectionner des colonnes cibles valides.")
            return
            
        # Déterminer quelle source de données utiliser
        current_source = self.model_data_source_combo.currentText()
        if current_source == "Données brutes":
            df_to_use = self.data
        else:
            if 't600' in self.results and self.results['t600'] is not None:
                df_to_use = self.results['t600']
            else:
                QMessageBox.warning(
                    self,
                    "Erreur",
                    "Les données T600 ne sont pas disponibles. Veuillez d'abord calculer T600 dans l'onglet Calculs."
                )
                return
                
        # Récupération des paramètres
        feature_cols = [item.text() for item in self.features_list.selectedItems()]
        
        if not feature_cols:
            QMessageBox.warning(self, "Erreur", "Veuillez sélectionner des colonnes d'entrée")
            return
            
        total_filled = 0
        segments_filled = 0
        columns_filled = 0
        total_segments = 0
        
        # Traiter chaque colonne cible sélectionnée
        for target_col in target_cols:
            # Vérifier que les colonnes existent dans le dataframe
            missing_cols = [col for col in [target_col] + feature_cols if col not in df_to_use.columns]
            if missing_cols:
                QMessageBox.warning(
                    self,
                    "Erreur", 
                    f"Les colonnes suivantes ne sont pas disponibles pour {target_col}: {', '.join(missing_cols)}"
                )
                continue
                
            # Vérifier que le modèle a été entraîné pour cette colonne
            if target_col not in self.models:
                QMessageBox.warning(
                    self,
                    "Erreur",
                    f"Aucun modèle entraîné pour la colonne {target_col}. Veuillez d'abord entraîner un modèle."
                )
                continue
                
            # S'assurer que toutes les colonnes sont numériques
            for col in [target_col] + feature_cols:
                df_to_use[col] = pd.to_numeric(df_to_use[col], errors='coerce')
            
            # Recherche des lignes avec des valeurs manquantes dans la colonne cible
            missing_mask = df_to_use[target_col].isna()
            missing_count = missing_mask.sum()
            
            if missing_count == 0:
                QMessageBox.information(
                    self, 
                    "Information", 
                    f"La colonne {target_col} ne contient pas de valeurs manquantes."
                )
                continue
                
            # Créer une nouvelle colonne pour les prédictions
            new_col = f"{target_col}_filled"
            df_to_use[new_col] = df_to_use[target_col].copy()
            
            # Taille de la fenêtre pour le contexte local (en nombre de points)
            window_size = 48  # 24 points avant et 24 points après (ajustable selon les besoins)
            
            # Pour chaque segment de valeurs manquantes
            missing_segments = self._find_missing_segments(missing_mask)
            col_filled = 0
            col_segments_filled = 0
            total_segments += len(missing_segments)
            
            for start, end in missing_segments:
                # Définir la fenêtre d'entraînement local
                window_start = max(0, start - window_size)
                window_end = min(len(df_to_use), end + window_size)
                
                # Extraire le segment de données
                window_data = df_to_use.iloc[window_start:window_end].copy()
                
                # Sélectionner les données d'entraînement locales (non manquantes)
                train_mask = ~window_data[target_col].isna()
                if train_mask.sum() < 10:  # S'il n'y a pas assez de données d'entraînement
                    # Utiliser le modèle global dans ce cas
                    X_missing = df_to_use.iloc[start:end][feature_cols].fillna(df_to_use[feature_cols].mean())
                    predictions = self.models[target_col].predict(X_missing)
                    df_to_use.iloc[start:end, df_to_use.columns.get_loc(new_col)] = predictions
                    df_to_use.iloc[start:end, df_to_use.columns.get_loc(target_col)] = predictions
                    col_filled += end - start
                    col_segments_filled += 1
                    continue
                    
                # Préparer les données d'entraînement locales
                X_train = window_data[feature_cols][train_mask]
                y_train = window_data[target_col][train_mask]
                
                # Entraîner un modèle local
                local_model = RandomForestRegressor(
                    n_estimators=self.n_estimators.value(),
                    max_depth=self.max_depth.value(),
                    min_samples_split=self.min_samples_split.value(),
                    random_state=42
                )
                
                try:
                    local_model.fit(X_train, y_train)
                    
                    # Préparer les données pour la prédiction
                    predict_data = df_to_use.iloc[start:end].copy()
                    X_pred = predict_data[feature_cols].fillna(X_train.mean())
                    
                    # Faire les prédictions
                    predictions = local_model.predict(X_pred)
                    
                    # Mettre à jour les valeurs
                    df_to_use.iloc[start:end, df_to_use.columns.get_loc(new_col)] = predictions
                    df_to_use.iloc[start:end, df_to_use.columns.get_loc(target_col)] = predictions
                    
                    col_filled += end - start
                    col_segments_filled += 1
                except Exception as e:
                    # En cas d'erreur, utiliser le modèle global
                    X_missing = df_to_use.iloc[start:end][feature_cols].fillna(df_to_use[feature_cols].mean())
                    predictions = self.models[target_col].predict(X_missing)
                    df_to_use.iloc[start:end, df_to_use.columns.get_loc(new_col)] = predictions
                    df_to_use.iloc[start:end, df_to_use.columns.get_loc(target_col)] = predictions
                    col_filled += end - start
                    col_segments_filled += 1
            
            # Mise à jour des compteurs généraux
            total_filled += col_filled
            segments_filled += col_segments_filled
            if col_filled > 0:
                columns_filled += 1
        
        # Mise à jour des données
        if current_source == "Données brutes":
            self.data = df_to_use
        else:
            self.results['t600'] = df_to_use
        
        # Mise à jour de l'interface
        self._update_data_preview()
        self._refresh_plot_columns()
        
        # Mise à jour de l'information sur le modèle
        info_text = (f"Complétion terminée par méthode locale par segment.\n"
                    f"{total_filled} valeurs manquantes ont été complétées "
                    f"dans {segments_filled} segment(s) sur {total_segments} détectés pour {columns_filled} colonne(s).")
        self.model_info.setText(info_text)
        
        # Affichage d'un message de confirmation
        QMessageBox.information(self, "Complétion terminée", info_text)
    
    def _find_missing_segments(self, mask):
        """Trouve les segments continus de valeurs manquantes"""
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

    def _results_viz_source_changed(self):
        """Appelé quand la sélection de types de résultats change"""
        selected_types = [item.text() for item in self.result_types_list.selectedItems()]
        
        # Mapping des types de résultats vers les clés dans self.results
        result_keys = {
            "Tslope": "tslope",
            "Baseline": "baseline",
            "Delta-T": "delta_t",
            "T600": "t600",
            "Tm": "tm",
            "sTm": "stm",
            "Tmi": "tmi",
            "k": "k",
            "Sap flow": "sapflow",
            "Sap flow (Scénario 1)": "sap_flow_1",
            "Sap flow (Scénario 2)": "sap_flow_2"
        }
        
        # Collecter toutes les colonnes des types sélectionnés
        all_columns = []
        min_timestamp = None
        max_timestamp = None
        
        for result_type in selected_types:
            result_key = result_keys.get(result_type)
            if result_key and result_key in self.results and self.results[result_key] is not None:
                df = self.results[result_key]
                
                # Ajouter les colonnes numériques (exclure TIMESTAMP)
                numeric_cols = df.select_dtypes(include=[np.number]).columns
                cols_to_add = [f"{result_type}: {col}" for col in numeric_cols if col != 'TIMESTAMP']
                all_columns.extend(cols_to_add)
                
                # Mettre à jour les dates min/max
                if 'TIMESTAMP' in df.columns:
                    df_min = df['TIMESTAMP'].min()
                    df_max = df['TIMESTAMP'].max()
                    
                    if min_timestamp is None or df_min < min_timestamp:
                        min_timestamp = df_min
                    if max_timestamp is None or df_max > max_timestamp:
                        max_timestamp = df_max
        
        # Mettre à jour la liste des colonnes
        self.results_viz_cols_list.clear()
        for col in all_columns:
            item = QListWidgetItem(col)
            self.results_viz_cols_list.addItem(item)
        
        # Mettre à jour la liste de l'axe droit si le double axe est activé
        if self.dual_axis_checkbox.isChecked():
            self.results_viz_right_axis_list.clear()
            for col in all_columns:
                item = QListWidgetItem(col)
                self.results_viz_right_axis_list.addItem(item)
        
        # Mettre à jour les dates par défaut
        if min_timestamp is not None and max_timestamp is not None:
            self.results_viz_date_start.setDateTime(min_timestamp)
            self.results_viz_date_end.setDateTime(max_timestamp)

    def _refresh_results_viz_columns(self, df):
        """Met à jour la liste des colonnes disponibles pour la visualisation des résultats"""
        self.results_viz_cols_list.clear()
        
        if df is not None:
            # Exclure TIMESTAMP et les colonnes non numériques
            numeric_cols = df.select_dtypes(include=[np.number]).columns
            cols_to_show = [col for col in numeric_cols if col != 'TIMESTAMP']
            
            for col in cols_to_show:
                item = QListWidgetItem(col)
                self.results_viz_cols_list.addItem(item)

    def _update_results_viz_plot(self):
        """Met à jour le graphique de visualisation des résultats"""
        selected_types = [item.text() for item in self.result_types_list.selectedItems()]
        viz_type = self.results_viz_type_combo.currentText()
        
        # Mapping des types de résultats vers les clés dans self.results
        result_keys = {
            "Tslope": "tslope",
            "Baseline": "baseline",
            "Delta-T": "delta_t",
            "T600": "t600",
            "Tm": "tm",
            "sTm": "stm",
            "Tmi": "tmi",
            "k": "k",
            "Sap flow": "sapflow",
            "Sap flow (Scénario 1)": "sap_flow_1",
            "Sap flow (Scénario 2)": "sap_flow_2"
        }
        
        # Récupérer les colonnes sélectionnées
        selected_cols = [item.text() for item in self.results_viz_cols_list.selectedItems()]
        if not selected_cols:
            self.results_viz_plot.clear()
            return
        
        # Préparer les données pour le graphique
        plot_data_dict = {}  # {result_type: filtered_dataframe}
        
        # Filtrer par période
        start_date = self.results_viz_date_start.dateTime().toPyDateTime()
        end_date = self.results_viz_date_end.dateTime().toPyDateTime()
        
        for result_type in selected_types:
            result_key = result_keys.get(result_type)
            if result_key and result_key in self.results and self.results[result_key] is not None:
                df = self.results[result_key]
                
                if 'TIMESTAMP' in df.columns:
                    mask = (df['TIMESTAMP'] >= start_date) & (df['TIMESTAMP'] <= end_date)
                    filtered_df = df[mask].copy()
                else:
                    filtered_df = df.copy()
                    
                if not filtered_df.empty:
                    plot_data_dict[result_type] = filtered_df
        
        if not plot_data_dict:
            self.results_viz_plot.clear()
            return
            
        self.results_viz_plot.clear()
        
        if viz_type == "Courbes temporelles":
            # Vérifier si le double axe est activé
            if self.dual_axis_checkbox.isChecked():
                self._plot_results_time_series_dual_axis(plot_data_dict, selected_cols)
            else:
                self._plot_results_time_series_multi(plot_data_dict, selected_cols)
        elif viz_type == "Boîtes à moustaches":
            self._plot_results_boxplot_multi(plot_data_dict, selected_cols)
        elif viz_type == "Histogrammes":
            self._plot_results_histogram_multi(plot_data_dict, selected_cols)
            
        # Mettre à jour les statistiques
        self._update_results_viz_stats_multi(plot_data_dict, selected_cols)

    def _plot_results_time_series(self, df, columns):
        """Trace les séries temporelles des résultats"""
        if 'TIMESTAMP' not in df.columns:
            return
            
        timestamps = [t.timestamp() for t in df['TIMESTAMP']]
        
        for i, col in enumerate(columns):
            if col not in df.columns:
                continue
                
            y_values = pd.to_numeric(df[col], errors='coerce')
            if y_values.isnull().all():
                continue
                
            color = self._get_plot_color(col, i)
            self.results_viz_plot.plot(
                timestamps,
                y_values.values,
                pen=pg.mkPen(color=color, width=2),
                name=col
            )
        
        # Configuration des axes
        self.results_viz_plot.setLabel('left', 'Valeur')
        self.results_viz_plot.setLabel('bottom', 'Temps')
        
        # Axe de date
        date_axis = pg.DateAxisItem(orientation='bottom')
        self.results_viz_plot.setAxisItems({'bottom': date_axis})
        
        # Légende
        self.results_viz_plot.addLegend()
        
        # Zoom automatique sur la période des données
        if timestamps:
            min_time = min(timestamps)
            max_time = max(timestamps)
            time_range = max_time - min_time
            
            # Ajouter une marge de 2% de chaque côté
            margin = time_range * 0.02 if time_range > 0 else 3600  # 1 heure par défaut
            
            # Appliquer le zoom avec un délai pour laisser le graphique se construire
            def apply_zoom():
                try:
                    self.results_viz_plot.setXRange(min_time - margin, max_time + margin, padding=0)
                except Exception as e:
                    print(f"Erreur zoom automatique: {e}")
            
            from PyQt5.QtCore import QTimer
            QTimer.singleShot(300, apply_zoom)

    def _plot_results_boxplot(self, df, columns):
        """Trace les boîtes à moustaches des résultats"""
        # Implémentation simplifiée - utilise des barres d'erreur pour simuler les boîtes
        x_positions = []
        y_means = []
        y_errors = []
        labels = []
        
        for i, col in enumerate(columns):
            if col not in df.columns:
                continue
                
            values = pd.to_numeric(df[col], errors='coerce').dropna()
            if len(values) == 0:
                continue
                
            x_positions.append(i)
            y_means.append(values.mean())
            y_errors.append(values.std())
            labels.append(col)
        
        if x_positions:
            # Tracer les moyennes avec barres d'erreur
            error_bars = pg.ErrorBarItem(
                x=np.array(x_positions),
                y=np.array(y_means),
                height=np.array(y_errors),
                beam=0.5
            )
            self.results_viz_plot.addItem(error_bars)
            
            # Tracer les points moyens
            scatter = pg.ScatterPlotItem(
                x=x_positions,
                y=y_means,
                size=10,
                brush='r'
            )
            self.results_viz_plot.addItem(scatter)
            
            # Configuration des axes
            self.results_viz_plot.setLabel('left', 'Valeur')
            self.results_viz_plot.setLabel('bottom', 'Colonnes')

    def _plot_results_histogram(self, df, columns):
        """Trace les histogrammes des résultats"""
        if not columns:
            return
            
        # Prendre la première colonne sélectionnée pour l'histogramme
        col = columns[0]
        if col not in df.columns:
            return
            
        values = pd.to_numeric(df[col], errors='coerce').dropna()
        if len(values) == 0:
            return
            
        # Calculer l'histogramme
        hist, bin_edges = np.histogram(values, bins=30)
        
        # Tracer l'histogramme
        self.results_viz_plot.plot(
            bin_edges[:-1],
            hist,
            stepMode=True,
            fillLevel=0,
            brush=(0, 0, 255, 150),
            name=col
        )
        
        self.results_viz_plot.setLabel('left', 'Fréquence')
        self.results_viz_plot.setLabel('bottom', f'Valeurs ({col})')

    def _update_results_viz_stats(self, df, columns):
        """Met à jour le tableau de statistiques rapides"""
        self.results_viz_stats_table.setRowCount(len(columns))
        
        for i, col in enumerate(columns):
            if col not in df.columns:
                continue
                
            values = pd.to_numeric(df[col], errors='coerce')
            
            # Calculer les statistiques
            mean_val = values.mean()
            median_val = values.median()
            std_val = values.std()
            min_val = values.min()
            max_val = values.max()
            na_count = values.isnull().sum()
            total_count = len(values)
            
            # Remplir le tableau
            self.results_viz_stats_table.setItem(i, 0, QTableWidgetItem(col))
            self.results_viz_stats_table.setItem(i, 1, QTableWidgetItem(f"{mean_val:.4f}" if not pd.isna(mean_val) else "N/A"))
            self.results_viz_stats_table.setItem(i, 2, QTableWidgetItem(f"{median_val:.4f}" if not pd.isna(median_val) else "N/A"))
            self.results_viz_stats_table.setItem(i, 3, QTableWidgetItem(f"{std_val:.4f}" if not pd.isna(std_val) else "N/A"))
            self.results_viz_stats_table.setItem(i, 4, QTableWidgetItem(f"{min_val:.4f}" if not pd.isna(min_val) else "N/A"))
            self.results_viz_stats_table.setItem(i, 5, QTableWidgetItem(f"{max_val:.4f}" if not pd.isna(max_val) else "N/A"))
            self.results_viz_stats_table.setItem(i, 6, QTableWidgetItem(f"{na_count}/{total_count} ({na_count/total_count*100:.1f}%)"))

    def _plot_results_time_series_multi(self, plot_data_dict, selected_cols):
        """Trace les séries temporelles de plusieurs types de résultats"""
        colors = ['#1f77b4', '#ff7f0e', '#2ca02c', '#d62728', '#9467bd', 
                  '#8c564b', '#e377c2', '#7f7f7f', '#bcbd22', '#17becf']
        
        color_index = 0
        
        for col_name in selected_cols:
            # Extraire le type de résultat et le nom de colonne
            if ': ' in col_name:
                result_type, actual_col = col_name.split(': ', 1)
                
                if result_type in plot_data_dict:
                    df = plot_data_dict[result_type]
                    
                    if 'TIMESTAMP' in df.columns and actual_col in df.columns:
                        timestamps = [t.timestamp() for t in df['TIMESTAMP']]
                        y_values = pd.to_numeric(df[actual_col], errors='coerce')
                        
                        if not y_values.isnull().all():
                            color = colors[color_index % len(colors)]
                            self.results_viz_plot.plot(
                                timestamps,
                                y_values.values,
                                pen=pg.mkPen(color=color, width=2),
                                name=col_name
                            )
                            color_index += 1
        
        # Configuration des axes
        self.results_viz_plot.setLabel('left', 'Valeur')
        self.results_viz_plot.setLabel('bottom', 'Temps')
        
        # Axe de date
        date_axis = pg.DateAxisItem(orientation='bottom')
        self.results_viz_plot.setAxisItems({'bottom': date_axis})
        
        # Légende
        self.results_viz_plot.addLegend()
        
        # Zoom automatique sur la période des données
        all_timestamps = []
        
        # Collecter tous les timestamps des données affichées
        for col_name in selected_cols:
            if ': ' in col_name:
                result_type, actual_col = col_name.split(': ', 1)
                if result_type in plot_data_dict:
                    df = plot_data_dict[result_type]
                    if 'TIMESTAMP' in df.columns and actual_col in df.columns:
                        y_values = pd.to_numeric(df[actual_col], errors='coerce')
                        if not y_values.isnull().all():
                            timestamps = [t.timestamp() for t in df['TIMESTAMP']]
                            all_timestamps.extend(timestamps)
        
        # Ajuster le zoom sur la période des données avec une petite marge
        if all_timestamps:
            min_time = min(all_timestamps)
            max_time = max(all_timestamps)
            time_range = max_time - min_time
            
            # Ajouter une marge de 2% de chaque côté
            margin = time_range * 0.02 if time_range > 0 else 3600  # 1 heure par défaut
            
            # Appliquer le zoom avec un délai pour laisser le graphique se construire
            def apply_zoom():
                try:
                    self.results_viz_plot.setXRange(min_time - margin, max_time + margin, padding=0)
                except Exception as e:
                    print(f"Erreur zoom automatique: {e}")
            
            from PyQt5.QtCore import QTimer
            QTimer.singleShot(300, apply_zoom)

    def _plot_results_time_series_dual_axis(self, plot_data_dict, selected_cols):
        """Trace les séries temporelles avec deux axes Y (gauche et droit) - Version simplifiée"""
        # Récupérer les colonnes sélectionnées pour chaque axe
        left_axis_cols = [item.text() for item in self.results_viz_cols_list.selectedItems()]
        right_axis_cols = [item.text() for item in self.results_viz_right_axis_list.selectedItems()]
        
        if not left_axis_cols and not right_axis_cols:
            return
        
        # Couleurs pour les axes
        left_colors = ['#3498db', '#2ecc71', '#f39c12', '#9b59b6', '#1abc9c']  # Bleus/verts
        right_colors = ['#e74c3c', '#e67e22', '#c0392b', '#d35400', '#8e44ad']  # Rouges/oranges
        
        # Configuration des axes
        left_label = self.left_axis_label_edit.text() or "Valeur (Gauche)"
        right_label = self.right_axis_label_edit.text() or "Valeur (Droite)"
        
        # Configurer l'axe de date
        date_axis = pg.DateAxisItem(orientation='bottom')
        self.results_viz_plot.setAxisItems({'bottom': date_axis})
        
        # Collecter toutes les données pour calculer les échelles
        left_data = []
        right_data = []
        
        # Tracer les courbes de l'axe gauche
        left_color_index = 0
        for col_name in left_axis_cols:
            if ': ' in col_name:
                result_type, actual_col = col_name.split(': ', 1)
                
                if result_type in plot_data_dict:
                    df = plot_data_dict[result_type]
                    
                    if 'TIMESTAMP' in df.columns and actual_col in df.columns:
                        timestamps = [t.timestamp() for t in df['TIMESTAMP']]
                        y_values = pd.to_numeric(df[actual_col], errors='coerce')
                        
                        if not y_values.isnull().all():
                            color = left_colors[left_color_index % len(left_colors)]
                            self.results_viz_plot.plot(
                                timestamps,
                                y_values.values,
                                pen=pg.mkPen(color=color, width=3),  # Plus épais pour l'axe gauche
                                name=f"{col_name}"
                            )
                            left_data.extend(y_values.dropna().values)
                            left_color_index += 1
        
        # Tracer les courbes de l'axe droit (normalisées)
        if right_axis_cols:
            # Collecter les données de l'axe droit
            right_plot_data = []
            right_color_index = 0
            
            for col_name in right_axis_cols:
                if ': ' in col_name:
                    result_type, actual_col = col_name.split(': ', 1)
                    
                    if result_type in plot_data_dict:
                        df = plot_data_dict[result_type]
                        
                        if 'TIMESTAMP' in df.columns and actual_col in df.columns:
                            timestamps = [t.timestamp() for t in df['TIMESTAMP']]
                            y_values = pd.to_numeric(df[actual_col], errors='coerce')
                            
                            if not y_values.isnull().all():
                                color = right_colors[right_color_index % len(right_colors)]
                                right_plot_data.append({
                                    'timestamps': timestamps,
                                    'values': y_values.values,
                                    'color': color,
                                    'name': col_name,
                                    'original_values': y_values.dropna().values
                                })
                                right_data.extend(y_values.dropna().values)
                                right_color_index += 1
            
            # Calculer les échelles pour la normalisation
            if left_data and right_data:
                left_min, left_max = min(left_data), max(left_data)
                right_min, right_max = min(right_data), max(right_data)
                
                # Éviter la division par zéro
                if left_max > left_min and right_max > right_min:
                    # Tracer les données de l'axe droit normalisées
                    for data in right_plot_data:
                        # Normaliser vers l'échelle de gauche
                        normalized_values = left_min + (data['values'] - right_min) * (left_max - left_min) / (right_max - right_min)
                        
                        # Tracer avec un style pointillé
                        self.results_viz_plot.plot(
                            data['timestamps'],
                            normalized_values,
                            pen=pg.mkPen(color=data['color'], width=2, style=pg.QtCore.Qt.DashLine),
                            name=f"{data['name']} (→)"
                        )
                    
                    # Ajouter des informations sur les échelles
                    info_text = f"Échelles: {left_label}: {left_min:.2f} - {left_max:.2f} | {right_label}: {right_min:.2f} - {right_max:.2f}"
                    info_item = pg.TextItem(info_text, color='#34495e', anchor=(0.5, 1))
                    self.results_viz_plot.addItem(info_item)
                    
                    # Créer des labels d'échelle pour l'axe droit (simuler un axe Y droit)
                    right_scale_labels = []
                    num_labels = 5
                    
                    for i in range(num_labels):
                        # Calculer la position Y sur l'échelle de gauche (normalisée)
                        left_y_pos = left_min + (left_max - left_min) * i / (num_labels - 1)
                        # Calculer la valeur correspondante sur l'échelle de droite
                        right_value = right_min + (right_max - right_min) * i / (num_labels - 1)
                        
                        # Créer un label pour cette valeur
                        label_text = f"{right_value:.2f}"
                        label_item = pg.TextItem(label_text, color='#e74c3c', anchor=(0, 0.5))
                        self.results_viz_plot.addItem(label_item)
                        right_scale_labels.append((label_item, left_y_pos))
                    
                    # Ajouter le titre de l'axe droit
                    right_title = pg.TextItem(right_label, color='#e74c3c', anchor=(0, 0.5))
                    right_title.setRotation(90)  # Rotation verticale
                    self.results_viz_plot.addItem(right_title)
                    
                    # Positionner tous les éléments
                    def position_all_items():
                        try:
                            view_range = self.results_viz_plot.getViewBox().viewRange()
                            if view_range and len(view_range) >= 2:
                                # Position de l'info en haut
                                x_center = (view_range[0][0] + view_range[0][1]) / 2
                                y_top = view_range[1][1] - (view_range[1][1] - view_range[1][0]) * 0.02
                                info_item.setPos(x_center, y_top)
                                
                                # Position des labels d'échelle à droite
                                x_right = view_range[0][1] - (view_range[0][1] - view_range[0][0]) * 0.02
                                for label_item, y_pos in right_scale_labels:
                                    label_item.setPos(x_right, y_pos)
                                
                                # Position du titre de l'axe droit
                                x_title = view_range[0][1] - (view_range[0][1] - view_range[0][0]) * 0.08
                                y_center = (view_range[1][0] + view_range[1][1]) / 2
                                right_title.setPos(x_title, y_center)
                        except Exception as e:
                            print(f"Erreur positionnement éléments: {e}")
                    
                    # Utiliser un timer pour positionner après le rendu
                    from PyQt5.QtCore import QTimer
                    QTimer.singleShot(200, position_all_items)
        
        # Configuration des axes principaux
        self.results_viz_plot.setLabel('left', left_label, color='#3498db', size='12pt')
        self.results_viz_plot.setLabel('bottom', 'Temps', color='#2c3e50', size='12pt')
        
        # Légende
        self.results_viz_plot.addLegend()
        
        # Zoom automatique sur la période des données
        all_timestamps = []
        
        # Collecter tous les timestamps des données affichées
        for col_name in left_axis_cols:
            if ': ' in col_name:
                result_type, actual_col = col_name.split(': ', 1)
                if result_type in plot_data_dict:
                    df = plot_data_dict[result_type]
                    if 'TIMESTAMP' in df.columns and actual_col in df.columns:
                        y_values = pd.to_numeric(df[actual_col], errors='coerce')
                        if not y_values.isnull().all():
                            timestamps = [t.timestamp() for t in df['TIMESTAMP']]
                            all_timestamps.extend(timestamps)
        
        for col_name in right_axis_cols:
            if ': ' in col_name:
                result_type, actual_col = col_name.split(': ', 1)
                if result_type in plot_data_dict:
                    df = plot_data_dict[result_type]
                    if 'TIMESTAMP' in df.columns and actual_col in df.columns:
                        y_values = pd.to_numeric(df[actual_col], errors='coerce')
                        if not y_values.isnull().all():
                            timestamps = [t.timestamp() for t in df['TIMESTAMP']]
                            all_timestamps.extend(timestamps)
        
        # Ajuster le zoom sur la période des données avec une petite marge
        if all_timestamps:
            min_time = min(all_timestamps)
            max_time = max(all_timestamps)
            time_range = max_time - min_time
            
            # Ajouter une marge de 2% de chaque côté
            margin = time_range * 0.02 if time_range > 0 else 3600  # 1 heure par défaut
            
            # Appliquer le zoom avec un délai pour laisser le graphique se construire
            def apply_zoom():
                try:
                    self.results_viz_plot.setXRange(min_time - margin, max_time + margin, padding=0)
                except Exception as e:
                    print(f"Erreur zoom automatique: {e}")
            
            QTimer.singleShot(300, apply_zoom)

    def _plot_results_boxplot_multi(self, plot_data_dict, selected_cols):
        """Trace les boîtes à moustaches de plusieurs types de résultats"""
        x_positions = []
        y_means = []
        y_errors = []
        labels = []
        
        for i, col_name in enumerate(selected_cols):
            if ': ' in col_name:
                result_type, actual_col = col_name.split(': ', 1)
                
                if result_type in plot_data_dict:
                    df = plot_data_dict[result_type]
                    
                    if actual_col in df.columns:
                        values = pd.to_numeric(df[actual_col], errors='coerce').dropna()
                        if len(values) > 0:
                            x_positions.append(i)
                            y_means.append(values.mean())
                            y_errors.append(values.std())
                            labels.append(col_name)
        
        if x_positions:
            # Tracer les moyennes avec barres d'erreur
            error_bars = pg.ErrorBarItem(
                x=np.array(x_positions),
                y=np.array(y_means),
                height=np.array(y_errors),
                beam=0.5
            )
            self.results_viz_plot.addItem(error_bars)
            
            # Tracer les points moyens
            scatter = pg.ScatterPlotItem(
                x=x_positions,
                y=y_means,
                size=10,
                brush='r'
            )
            self.results_viz_plot.addItem(scatter)
            
            # Configuration des axes
            self.results_viz_plot.setLabel('left', 'Valeur')
            self.results_viz_plot.setLabel('bottom', 'Colonnes')

    def _plot_results_histogram_multi(self, plot_data_dict, selected_cols):
        """Trace les histogrammes de plusieurs types de résultats"""
        if not selected_cols:
            return
            
        # Prendre la première colonne sélectionnée pour l'histogramme
        col_name = selected_cols[0]
        if ': ' in col_name:
            result_type, actual_col = col_name.split(': ', 1)
            
            if result_type in plot_data_dict:
                df = plot_data_dict[result_type]
                
                if actual_col in df.columns:
                    values = pd.to_numeric(df[actual_col], errors='coerce').dropna()
                    if len(values) > 0:
                        # Calculer l'histogramme
                        hist, bin_edges = np.histogram(values, bins=30)
                        
                        # Tracer l'histogramme
                        self.results_viz_plot.plot(
                            bin_edges[:-1],
                            hist,
                            stepMode=True,
                            fillLevel=0,
                            brush=(0, 0, 255, 150),
                            name=col_name
                        )
                        
                        self.results_viz_plot.setLabel('left', 'Fréquence')
                        self.results_viz_plot.setLabel('bottom', f'Valeurs ({col_name})')

    def _update_results_viz_stats_multi(self, plot_data_dict, selected_cols):
        """Met à jour le tableau de statistiques rapides pour plusieurs types de résultats"""
        self.results_viz_stats_table.setRowCount(len(selected_cols))
        
        for i, col_name in enumerate(selected_cols):
            if ': ' in col_name:
                result_type, actual_col = col_name.split(': ', 1)
                
                if result_type in plot_data_dict:
                    df = plot_data_dict[result_type]
                    
                    if actual_col in df.columns:
                        values = pd.to_numeric(df[actual_col], errors='coerce')
                        
                        # Calculer les statistiques
                        mean_val = values.mean()
                        median_val = values.median()
                        std_val = values.std()
                        min_val = values.min()
                        max_val = values.max()
                        na_count = values.isnull().sum()
                        total_count = len(values)
                        
                        # Remplir le tableau
                        self.results_viz_stats_table.setItem(i, 0, QTableWidgetItem(col_name))
                        self.results_viz_stats_table.setItem(i, 1, QTableWidgetItem(f"{mean_val:.4f}" if not pd.isna(mean_val) else "N/A"))
                        self.results_viz_stats_table.setItem(i, 2, QTableWidgetItem(f"{median_val:.4f}" if not pd.isna(median_val) else "N/A"))
                        self.results_viz_stats_table.setItem(i, 3, QTableWidgetItem(f"{std_val:.4f}" if not pd.isna(std_val) else "N/A"))
                        self.results_viz_stats_table.setItem(i, 4, QTableWidgetItem(f"{min_val:.4f}" if not pd.isna(min_val) else "N/A"))
                        self.results_viz_stats_table.setItem(i, 5, QTableWidgetItem(f"{max_val:.4f}" if not pd.isna(max_val) else "N/A"))
                        self.results_viz_stats_table.setItem(i, 6, QTableWidgetItem(f"{na_count}/{total_count} ({na_count/total_count*100:.1f}%)"))

    def _export_results_viz(self):
        """Exporte les données visualisées dans l'onglet de résultats"""
        selected_types = [item.text() for item in self.result_types_list.selectedItems()]
        
        if not selected_types:
            QMessageBox.warning(self, "Attention", "Veuillez sélectionner au moins un type de résultat")
            return
        
        # Mapping des types de résultats vers les clés dans self.results
        result_keys = {
            "Tslope": "tslope",
            "Baseline": "baseline",
            "Delta-T": "delta_t",
            "T600": "t600",
            "Tm": "tm",
            "sTm": "stm",
            "Tmi": "tmi",
            "k": "k",
            "Sap flow": "sapflow",
            "Sap flow (Scénario 1)": "sap_flow_1",
            "Sap flow (Scénario 2)": "sap_flow_2"
        }
        
        # Récupérer les colonnes sélectionnées
        selected_cols = [item.text() for item in self.results_viz_cols_list.selectedItems()]
        if not selected_cols:
            QMessageBox.warning(self, "Attention", "Veuillez sélectionner au moins une colonne")
            return
        
        # Filtrer par période
        start_date = self.results_viz_date_start.dateTime().toPyDateTime()
        end_date = self.results_viz_date_end.dateTime().toPyDateTime()
        
        # Préparer les données d'exportation
        export_data_list = []
        
        for col_name in selected_cols:
            if ': ' in col_name:
                result_type, actual_col = col_name.split(': ', 1)
                result_key = result_keys.get(result_type)
                
                if result_key and result_key in self.results and self.results[result_key] is not None:
                    df = self.results[result_key]
                    
                    if 'TIMESTAMP' in df.columns and actual_col in df.columns:
                        # Filtrer par période
                        mask = (df['TIMESTAMP'] >= start_date) & (df['TIMESTAMP'] <= end_date)
                        filtered_df = df[mask][['TIMESTAMP', actual_col]].copy()
                        
                        # Renommer la colonne pour inclure le type de résultat
                        filtered_df = filtered_df.rename(columns={actual_col: col_name})
                        export_data_list.append(filtered_df)
        
        if not export_data_list:
            QMessageBox.warning(self, "Attention", "Aucune donnée à exporter")
            return
        
        # Fusionner toutes les données sur TIMESTAMP
        export_data = export_data_list[0]
        for df in export_data_list[1:]:
            export_data = pd.merge(export_data, df, on='TIMESTAMP', how='outer')
        
        # Trier par timestamp
        export_data = export_data.sort_values('TIMESTAMP')
        
        # Dialogue de sauvegarde
        types_str = "_".join([t.lower().replace(' ', '_') for t in selected_types])
        file_path, _ = QFileDialog.getSaveFileName(
            self,
            "Exporter les données de visualisation",
            f"resultats_viz_{types_str}.xlsx",
            "Fichiers Excel (*.xlsx);;Fichiers CSV (*.csv)"
        )
        
        if file_path:
            try:
                if file_path.endswith('.csv'):
                    export_data.to_csv(file_path, index=False)
                else:
                    export_data.to_excel(file_path, index=False)
                    
                QMessageBox.information(
                    self,
                    "Succès",
                    f"Données exportées avec succès vers {file_path}"
                )
            except Exception as e:
                QMessageBox.critical(
                    self,
                    "Erreur",
                    f"Erreur lors de l'exportation : {str(e)}"
                )

    def _create_advanced_outputs_tab(self):
        """Crée l'onglet de sorties avancées"""
        layout = QVBoxLayout()
        
        # Création d'un widget de défilement
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll_widget = QWidget()
        scroll_layout = QVBoxLayout()
        
        # Groupe pour l'export des données
        export_group = QGroupBox("Export des données")
        export_layout = QVBoxLayout()
        
        # Sélection des données à exporter
        data_selection_layout = QHBoxLayout()
        data_selection_layout.addWidget(QLabel("Données à exporter:"))
        self.export_data_combo = QComboBox()
        self.export_data_combo.addItems([
            "Données principales",
            "Tslope",
            "Baseline", 
            "Delta-T",
            "T600",
            "Tm",
            "sTm", 
            "Tmi",
            "k",
            "Sap flow (Scénario 1)",
            "Sap flow (Scénario 2)",
            "Toutes les données calculées"
        ])
        data_selection_layout.addWidget(self.export_data_combo)
        export_layout.addLayout(data_selection_layout)
        
        # Choix du format d'export
        format_layout = QHBoxLayout()
        format_layout.addWidget(QLabel("Format d'export:"))
        self.export_format_combo = QComboBox()
        self.export_format_combo.addItems([
            "Excel (.xlsx)",
            "CSV (.csv)", 
            "JSON (.json)",
            "Parquet (.parquet)"
        ])
        format_layout.addWidget(self.export_format_combo)
        export_layout.addLayout(format_layout)
        
        # Options d'export
        options_layout = QGridLayout()
        
        # Période d'export
        self.export_start_date = QDateTimeEdit()
        self.export_end_date = QDateTimeEdit()
        self.export_start_date.setCalendarPopup(True)
        self.export_end_date.setCalendarPopup(True)
        self.export_start_date.setDisplayFormat("dd/MM/yyyy HH:mm")
        self.export_end_date.setDisplayFormat("dd/MM/yyyy HH:mm")
        
        # Initialiser avec des dates par défaut
        from datetime import datetime, timedelta
        now = datetime.now()
        self.export_start_date.setDateTime(now - timedelta(days=30))
        self.export_end_date.setDateTime(now)
        
        options_layout.addWidget(QLabel("Période - Début:"), 0, 0)
        options_layout.addWidget(self.export_start_date, 0, 1)
        options_layout.addWidget(QLabel("Fin:"), 0, 2)
        options_layout.addWidget(self.export_end_date, 0, 3)
        
        # Options supplémentaires
        self.include_metadata_checkbox = QCheckBox("Inclure les métadonnées")
        self.include_metadata_checkbox.setChecked(True)
        options_layout.addWidget(self.include_metadata_checkbox, 1, 0, 1, 2)
        
        self.compress_output_checkbox = QCheckBox("Compresser le fichier")
        options_layout.addWidget(self.compress_output_checkbox, 1, 2, 1, 2)
        
        export_layout.addLayout(options_layout)
        
        # Boutons d'export
        export_buttons_layout = QHBoxLayout()
        self.export_btn = QPushButton("Exporter les données")
        self.export_btn.clicked.connect(self._export_data_advanced)
        self.export_btn.setStyleSheet("""
            QPushButton {
                background-color: #2196F3;
                color: white;
                border: none;
                padding: 8px 16px;
                font-size: 12px;
                border-radius: 4px;
            }
            QPushButton:hover {
                background-color: #1976D2;
            }
        """)
        export_buttons_layout.addWidget(self.export_btn)
        
        self.export_all_btn = QPushButton("Exporter tout vers Excel")
        self.export_all_btn.clicked.connect(self._export_all_to_excel_advanced)
        self.export_all_btn.setStyleSheet("""
            QPushButton {
                background-color: #4CAF50;
                color: white;
                border: none;
                padding: 8px 16px;
                font-size: 12px;
                border-radius: 4px;
            }
            QPushButton:hover {
                background-color: #45a049;
            }
        """)
        export_buttons_layout.addWidget(self.export_all_btn)
        
        export_layout.addLayout(export_buttons_layout)
        export_group.setLayout(export_layout)
        scroll_layout.addWidget(export_group)
        
        # Groupe pour les rapports
        report_group = QGroupBox("Génération de rapports")
        report_layout = QVBoxLayout()
        
        # Type de rapport
        report_type_layout = QHBoxLayout()
        report_type_layout.addWidget(QLabel("Type de rapport:"))
        self.report_type_combo = QComboBox()
        self.report_type_combo.addItems([
            "Rapport de synthèse",
            "Rapport de qualité des données",
            "Rapport de comparaison temporelle",
            "Rapport statistique détaillé"
        ])
        report_type_layout.addWidget(self.report_type_combo)
        report_layout.addLayout(report_type_layout)
        
        # Options de rapport
        report_options_layout = QGridLayout()
        
        self.include_plots_checkbox = QCheckBox("Inclure les graphiques")
        self.include_plots_checkbox.setChecked(True)
        report_options_layout.addWidget(self.include_plots_checkbox, 0, 0)
        
        self.include_stats_checkbox = QCheckBox("Inclure les statistiques")
        self.include_stats_checkbox.setChecked(True)
        report_options_layout.addWidget(self.include_stats_checkbox, 0, 1)
        
        self.include_outliers_checkbox = QCheckBox("Inclure l'analyse des aberrations")
        report_options_layout.addWidget(self.include_outliers_checkbox, 1, 0)
        
        self.include_gaps_checkbox = QCheckBox("Inclure l'analyse des lacunes")
        report_options_layout.addWidget(self.include_gaps_checkbox, 1, 1)
        
        report_layout.addLayout(report_options_layout)
        
        # Bouton de génération de rapport
        self.generate_report_btn = QPushButton("Générer le rapport")
        self.generate_report_btn.clicked.connect(self._generate_report_advanced)
        self.generate_report_btn.setStyleSheet("""
            QPushButton {
                background-color: #FF9800;
                color: white;
                border: none;
                padding: 8px 16px;
                font-size: 12px;
                border-radius: 4px;
            }
            QPushButton:hover {
                background-color: #F57C00;
            }
        """)
        report_layout.addWidget(self.generate_report_btn)
        
        report_group.setLayout(report_layout)
        scroll_layout.addWidget(report_group)
        
        # Groupe pour l'analyse comparative
        comparison_group = QGroupBox("Analyse comparative")
        comparison_layout = QVBoxLayout()
        
        # Sélection des données à comparer
        compare_layout = QGridLayout()
        
        compare_layout.addWidget(QLabel("Première série:"), 0, 0)
        self.compare_data1_combo = QComboBox()
        self.compare_data1_combo.addItems([
            "Données principales", "Tslope", "Baseline", "Delta-T", 
            "T600", "Tm", "sTm", "Tmi", "k", "Sap flow (Scénario 1)", "Sap flow (Scénario 2)"
        ])
        compare_layout.addWidget(self.compare_data1_combo, 0, 1)
        
        compare_layout.addWidget(QLabel("Deuxième série:"), 1, 0)
        self.compare_data2_combo = QComboBox()
        self.compare_data2_combo.addItems([
            "Données principales", "Tslope", "Baseline", "Delta-T",
            "T600", "Tm", "sTm", "Tmi", "k", "Sap flow (Scénario 1)", "Sap flow (Scénario 2)"
        ])
        compare_layout.addWidget(self.compare_data2_combo, 1, 1)
        
        comparison_layout.addLayout(compare_layout)
        
        # Type d'analyse comparative
        analysis_type_layout = QHBoxLayout()
        analysis_type_layout.addWidget(QLabel("Type d'analyse:"))
        self.analysis_type_combo = QComboBox()
        self.analysis_type_combo.addItems([
            "Corrélation",
            "Différence temporelle",
            "Analyse de régression",
            "Test statistique"
        ])
        analysis_type_layout.addWidget(self.analysis_type_combo)
        comparison_layout.addLayout(analysis_type_layout)
        
        # Bouton d'analyse comparative
        self.compare_btn = QPushButton("Effectuer l'analyse comparative")
        self.compare_btn.clicked.connect(self._perform_comparative_analysis)
        self.compare_btn.setStyleSheet("""
            QPushButton {
                background-color: #9C27B0;
                color: white;
                border: none;
                padding: 8px 16px;
                font-size: 12px;
                border-radius: 4px;
            }
            QPushButton:hover {
                background-color: #7B1FA2;
            }
        """)
        comparison_layout.addWidget(self.compare_btn)
        
        comparison_group.setLayout(comparison_layout)
        scroll_layout.addWidget(comparison_group)
        
        # Zone de résultats textuels
        results_group = QGroupBox("Résultats d'analyse")
        results_layout = QVBoxLayout()
        
        self.analysis_results_text = QLabel()
        self.analysis_results_text.setWordWrap(True)
        self.analysis_results_text.setMinimumHeight(200)
        self.analysis_results_text.setStyleSheet("""
            QLabel {
                background-color: #f9f9f9;
                border: 1px solid #ddd;
                padding: 10px;
                font-family: monospace;
            }
        """)
        results_layout.addWidget(self.analysis_results_text)
        
        results_group.setLayout(results_layout)
        scroll_layout.addWidget(results_group)
        
        # Configuration finale du scroll
        scroll_layout.addStretch()
        scroll_widget.setLayout(scroll_layout)
        scroll.setWidget(scroll_widget)
        layout.addWidget(scroll)
        
        self.advanced_outputs_tab.setLayout(layout)

    def _export_data_advanced(self):
        """Exporte les données sélectionnées avec options avancées"""
        try:
            # Obtenir les données à exporter
            data_type = self.export_data_combo.currentText()
            export_format = self.export_format_combo.currentText()
            
            # Mapping des types de données
            data_mapping = {
                "Données principales": self.data,
                "Tslope": self.results.get('tslope'),
                "Baseline": self.results.get('baseline'),
                "Delta-T": self.results.get('delta_t'),
                "T600": self.results.get('t600'),
                "Tm": self.results.get('tm'),
                "sTm": self.results.get('stm'),
                "Tmi": self.results.get('tmi'),
                "k": self.results.get('k'),
                "Sap flow (Scénario 1)": self.results.get('sap_flow_1'),
                "Sap flow (Scénario 2)": self.results.get('sap_flow_2')
            }
            
            if data_type == "Toutes les données calculées":
                export_data = {}
                for key, value in self.results.items():
                    if value is not None:
                        export_data[key] = value
                if self.data is not None:
                    export_data['donnees_principales'] = self.data
            else:
                export_data = data_mapping.get(data_type)
                
            if export_data is None:
                QMessageBox.warning(self, "Attention", f"Les données '{data_type}' ne sont pas disponibles.")
                return
            
            # Dialogue de sauvegarde
            if "Excel" in export_format:
                file_extension = "*.xlsx"
                file_filter = "Fichiers Excel (*.xlsx)"
            elif "CSV" in export_format:
                file_extension = "*.csv"
                file_filter = "Fichiers CSV (*.csv)"
            elif "JSON" in export_format:
                file_extension = "*.json"
                file_filter = "Fichiers JSON (*.json)"
            else:  # Parquet
                file_extension = "*.parquet"
                file_filter = "Fichiers Parquet (*.parquet)"
            
            file_path, _ = QFileDialog.getSaveFileName(
                self, 
                "Exporter les données", 
                f"sapflow_export.{file_extension.split('*')[1][1:]}", 
                file_filter
            )
            
            if not file_path:
                return
            
            # Filtrer par période si nécessaire
            start_date = self.export_start_date.dateTime().toPyDateTime()
            end_date = self.export_end_date.dateTime().toPyDateTime()
            
            # Export selon le format
            if isinstance(export_data, dict):
                # Export multiple (toutes les données)
                if "Excel" in export_format:
                    with pd.ExcelWriter(file_path, engine='openpyxl') as writer:
                        for sheet_name, df in export_data.items():
                            if df is not None and 'TIMESTAMP' in df.columns:
                                # Filtrer par période
                                mask = (df['TIMESTAMP'] >= start_date) & (df['TIMESTAMP'] <= end_date)
                                filtered_df = df[mask].copy()
                                filtered_df.to_excel(writer, sheet_name=sheet_name, index=False)
                else:
                    QMessageBox.warning(self, "Attention", "L'export multiple n'est supporté que pour Excel.")
                    return
            else:
                # Export simple
                if 'TIMESTAMP' in export_data.columns:
                    mask = (export_data['TIMESTAMP'] >= start_date) & (export_data['TIMESTAMP'] <= end_date)
                    filtered_data = export_data[mask].copy()
                else:
                    filtered_data = export_data.copy()
                
                if "Excel" in export_format:
                    filtered_data.to_excel(file_path, index=False)
                elif "CSV" in export_format:
                    filtered_data.to_csv(file_path, index=False)
                elif "JSON" in export_format:
                    filtered_data.to_json(file_path, orient='records', indent=2)
                else:  # Parquet
                    filtered_data.to_parquet(file_path, index=False)
            
            QMessageBox.information(self, "Succès", f"Données exportées vers: {file_path}")
            
        except Exception as e:
            QMessageBox.critical(self, "Erreur", f"Erreur lors de l'export: {str(e)}")

    def _export_all_to_excel_advanced(self):
        """Exporte toutes les données disponibles vers un fichier Excel multi-feuilles"""
        try:
            file_path, _ = QFileDialog.getSaveFileName(
                self, 
                "Exporter toutes les données", 
                "sapflow_complet.xlsx", 
                "Fichiers Excel (*.xlsx)"
            )
            
            if not file_path:
                return
            
            with pd.ExcelWriter(file_path, engine='openpyxl') as writer:
                # Exporter les données principales
                if self.data is not None:
                    self.data.to_excel(writer, sheet_name='Donnees_principales', index=False)
                
                # Exporter tous les résultats disponibles
                sheet_names = {
                    'tslope': 'Tslope',
                    'baseline': 'Baseline', 
                    'delta_t': 'Delta_T',
                    't600': 'T600',
                    'tm': 'Tm',
                    'stm': 'sTm',
                    'tmi': 'Tmi',
                    'k': 'k',
                    'sap_flow_1': 'SapFlow_Scenario1',
                    'sap_flow_2': 'SapFlow_Scenario2'
                }
                
                for key, sheet_name in sheet_names.items():
                    if self.results.get(key) is not None:
                        self.results[key].to_excel(writer, sheet_name=sheet_name, index=False)
                
                # Ajouter une feuille de métadonnées si demandé
                if self.include_metadata_checkbox.isChecked():
                    metadata = {
                        'Date_export': [datetime.now().strftime('%Y-%m-%d %H:%M:%S')],
                        'Fichier_source': [self.data_path.text()],
                        'Nombre_lignes_principales': [len(self.data) if self.data is not None else 0],
                        'Colonnes_principales': [', '.join(self.data.columns.tolist()) if self.data is not None else ''],
                        'Resultats_disponibles': [', '.join([k for k, v in self.results.items() if v is not None])]
                    }
                    metadata_df = pd.DataFrame(metadata)
                    metadata_df.to_excel(writer, sheet_name='Metadonnees', index=False)
            
            QMessageBox.information(self, "Succès", f"Toutes les données exportées vers: {file_path}")
            
        except Exception as e:
            QMessageBox.critical(self, "Erreur", f"Erreur lors de l'export complet: {str(e)}")

    def _generate_report_advanced(self):
        """Génère un rapport selon le type sélectionné"""
        try:
            report_type = self.report_type_combo.currentText()
            
            if self.data is None:
                QMessageBox.warning(self, "Attention", "Aucune donnée disponible pour générer un rapport.")
                return
            
            file_path, _ = QFileDialog.getSaveFileName(
                self, 
                "Sauvegarder le rapport", 
                f"rapport_{report_type.lower().replace(' ', '_')}.html", 
                "Fichiers HTML (*.html)"
            )
            
            if not file_path:
                return
            
            # Générer le contenu HTML du rapport
            html_content = self._create_html_report_advanced(report_type)
            
            with open(file_path, 'w', encoding='utf-8') as f:
                f.write(html_content)
            
            QMessageBox.information(self, "Succès", f"Rapport généré: {file_path}")
            
        except Exception as e:
            QMessageBox.critical(self, "Erreur", f"Erreur lors de la génération du rapport: {str(e)}")

    def _create_html_report_advanced(self, report_type):
        """Crée le contenu HTML du rapport"""
        html = f"""
        <!DOCTYPE html>
        <html>
        <head>
            <title>{report_type} - SapFlow</title>
            <style>
                body {{ font-family: Arial, sans-serif; margin: 20px; }}
                h1, h2 {{ color: #2c3e50; }}
                table {{ border-collapse: collapse; width: 100%; }}
                th, td {{ border: 1px solid #ddd; padding: 8px; text-align: left; }}
                th {{ background-color: #f2f2f2; }}
                .stats {{ background-color: #f9f9f9; padding: 10px; margin: 10px 0; }}
            </style>
        </head>
        <body>
            <h1>{report_type}</h1>
            <p>Généré le: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}</p>
        """
        
        if report_type == "Rapport de synthèse":
            html += self._create_summary_report_advanced()
        elif report_type == "Rapport de qualité des données":
            html += self._create_quality_report_advanced()
        elif report_type == "Rapport de comparaison temporelle":
            html += self._create_temporal_comparison_report_advanced()
        elif report_type == "Rapport statistique détaillé":
            html += self._create_detailed_stats_report_advanced()
        
        html += """
        </body>
        </html>
        """
        
        return html

    def _create_summary_report_advanced(self):
        """Crée un rapport de synthèse"""
        html = "<h2>Synthèse des données</h2>"
        
        if self.data is not None:
            html += f"""
            <div class="stats">
                <h3>Données principales</h3>
                <p>Nombre de lignes: {len(self.data)}</p>
                <p>Nombre de colonnes: {len(self.data.columns)}</p>
                <p>Période: {self.data['TIMESTAMP'].min()} à {self.data['TIMESTAMP'].max()}</p>
            </div>
            """
        
        # Ajouter les résultats disponibles
        available_results = [k for k, v in self.results.items() if v is not None]
        if available_results:
            html += f"""
            <div class="stats">
                <h3>Calculs effectués</h3>
                <ul>
                {''.join([f'<li>{result.replace("_", " ").title()}</li>' for result in available_results])}
                </ul>
            </div>
            """
        
        return html

    def _create_quality_report_advanced(self):
        """Crée un rapport de qualité des données"""
        html = "<h2>Qualité des données</h2>"
        
        if self.data is not None:
            # Statistiques de qualité
            missing_data = self.data.isnull().sum()
            html += """
            <h3>Données manquantes par colonne</h3>
            <table>
                <tr><th>Colonne</th><th>Valeurs manquantes</th><th>Pourcentage</th></tr>
            """
            
            for col in self.data.columns:
                if col != 'TIMESTAMP':
                    missing_count = missing_data[col]
                    missing_pct = (missing_count / len(self.data)) * 100
                    html += f"<tr><td>{col}</td><td>{missing_count}</td><td>{missing_pct:.2f}%</td></tr>"
            
            html += "</table>"
        
        return html

    def _create_temporal_comparison_report_advanced(self):
        """Crée un rapport de comparaison temporelle"""
        html = "<h2>Comparaison temporelle</h2>"
        html += "<p>Cette fonctionnalité sera implémentée prochainement.</p>"
        return html

    def _create_detailed_stats_report_advanced(self):
        """Crée un rapport statistique détaillé"""
        html = "<h2>Statistiques détaillées</h2>"
        
        if self.data is not None:
            numeric_cols = self.data.select_dtypes(include=[np.number]).columns
            stats = self.data[numeric_cols].describe()
            
            html += """
            <h3>Statistiques descriptives</h3>
            <table>
                <tr><th>Statistique</th>
            """
            
            for col in numeric_cols:
                html += f"<th>{col}</th>"
            html += "</tr>"
            
            for stat in stats.index:
                html += f"<tr><td>{stat}</td>"
                for col in numeric_cols:
                    html += f"<td>{stats.loc[stat, col]:.3f}</td>"
                html += "</tr>"
            
            html += "</table>"
        
        return html

    def _perform_comparative_analysis(self):
        """Effectue une analyse comparative entre deux séries de données"""
        try:
            # Obtenir les données à comparer
            data1_type = self.compare_data1_combo.currentText()
            data2_type = self.compare_data2_combo.currentText()
            analysis_type = self.analysis_type_combo.currentText()
            
            # Mapping des données
            data_mapping = {
                "Données principales": self.data,
                "Tslope": self.results.get('tslope'),
                "Baseline": self.results.get('baseline'),
                "Delta-T": self.results.get('delta_t'),
                "T600": self.results.get('t600'),
                "Tm": self.results.get('tm'),
                "sTm": self.results.get('stm'),
                "Tmi": self.results.get('tmi'),
                "k": self.results.get('k'),
                "Sap flow (Scénario 1)": self.results.get('sap_flow_1'),
                "Sap flow (Scénario 2)": self.results.get('sap_flow_2')
            }
            
            data1 = data_mapping.get(data1_type)
            data2 = data_mapping.get(data2_type)
            
            if data1 is None or data2 is None:
                QMessageBox.warning(self, "Attention", "Une ou plusieurs séries de données ne sont pas disponibles.")
                return
            
            # Effectuer l'analyse selon le type
            if analysis_type == "Corrélation":
                result_text = self._perform_correlation_analysis(data1, data2, data1_type, data2_type)
            elif analysis_type == "Différence temporelle":
                result_text = self._perform_temporal_difference_analysis(data1, data2, data1_type, data2_type)
            elif analysis_type == "Analyse de régression":
                result_text = self._perform_regression_analysis(data1, data2, data1_type, data2_type)
            else:  # Test statistique
                result_text = self._perform_statistical_test(data1, data2, data1_type, data2_type)
            
            # Afficher les résultats
            self.analysis_results_text.setText(result_text)
            
        except Exception as e:
            QMessageBox.critical(self, "Erreur", f"Erreur lors de l'analyse comparative: {str(e)}")

    def _perform_correlation_analysis(self, data1, data2, name1, name2):
        """Effectue une analyse de corrélation"""
        # Trouver les colonnes numériques communes (sauf TIMESTAMP)
        numeric_cols1 = data1.select_dtypes(include=[np.number]).columns
        numeric_cols2 = data2.select_dtypes(include=[np.number]).columns
        
        result_text = f"=== ANALYSE DE CORRÉLATION ===\n"
        result_text += f"Série 1: {name1}\n"
        result_text += f"Série 2: {name2}\n\n"
        
        if len(numeric_cols1) > 0 and len(numeric_cols2) > 0:
            # Calculer les corrélations entre toutes les paires de colonnes
            correlations = []
            for col1 in numeric_cols1[:5]:  # Limiter à 5 colonnes pour éviter trop de calculs
                for col2 in numeric_cols2[:5]:
                    # Aligner les données sur TIMESTAMP si possible
                    if 'TIMESTAMP' in data1.columns and 'TIMESTAMP' in data2.columns:
                        merged = pd.merge(data1[['TIMESTAMP', col1]], data2[['TIMESTAMP', col2]], on='TIMESTAMP', how='inner')
                        if not merged.empty:
                            corr = merged[col1].corr(merged[col2])
                            correlations.append((col1, col2, corr))
            
            if correlations:
                result_text += "Corrélations trouvées:\n"
                for col1, col2, corr in correlations:
                    if not pd.isna(corr):
                        result_text += f"  {col1} vs {col2}: {corr:.3f}\n"
            else:
                result_text += "Aucune corrélation calculable trouvée.\n"
        else:
            result_text += "Pas de colonnes numériques appropriées pour l'analyse.\n"
        
        return result_text

    def _perform_temporal_difference_analysis(self, data1, data2, name1, name2):
        """Effectue une analyse de différence temporelle"""
        result_text = f"=== ANALYSE DE DIFFÉRENCE TEMPORELLE ===\n"
        result_text += f"Série 1: {name1}\n"
        result_text += f"Série 2: {name2}\n\n"
        
        if 'TIMESTAMP' in data1.columns and 'TIMESTAMP' in data2.columns:
            # Comparer les périodes
            start1, end1 = data1['TIMESTAMP'].min(), data1['TIMESTAMP'].max()
            start2, end2 = data2['TIMESTAMP'].min(), data2['TIMESTAMP'].max()
            
            result_text += f"Période série 1: {start1} à {end1}\n"
            result_text += f"Période série 2: {start2} à {end2}\n"
            result_text += f"Durée série 1: {end1 - start1}\n"
            result_text += f"Durée série 2: {end2 - start2}\n\n"
            
            # Calculer le chevauchement
            overlap_start = max(start1, start2)
            overlap_end = min(end1, end2)
            
            if overlap_start < overlap_end:
                result_text += f"Période de chevauchement: {overlap_start} à {overlap_end}\n"
                result_text += f"Durée de chevauchement: {overlap_end - overlap_start}\n"
            else:
                result_text += "Aucun chevauchement temporel détecté.\n"
        else:
            result_text += "Impossible d'effectuer l'analyse temporelle - colonnes TIMESTAMP manquantes.\n"
        
        return result_text

    def _perform_regression_analysis(self, data1, data2, name1, name2):
        """Effectue une analyse de régression"""
        result_text = f"=== ANALYSE DE RÉGRESSION ===\n"
        result_text += f"Variable indépendante: {name1}\n"
        result_text += f"Variable dépendante: {name2}\n\n"
        result_text += "Cette fonctionnalité sera implémentée prochainement.\n"
        
        return result_text

    def _perform_statistical_test(self, data1, data2, name1, name2):
        """Effectue un test statistique"""
        result_text = f"=== TEST STATISTIQUE ===\n"
        result_text += f"Série 1: {name1}\n"
        result_text += f"Série 2: {name2}\n\n"
        result_text += "Cette fonctionnalité sera implémentée prochainement.\n"
        
        return result_text
    
    def _configure_table_resizing(self, table_widget):
        """Configure un tableau pour permettre le redimensionnement des colonnes comme Excel"""
        if table_widget:
            table_widget.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
            table_widget.horizontalHeader().setStretchLastSection(True)
            # Permettre le redimensionnement par double-clic sur les bordures
            table_widget.horizontalHeader().setSectionsMovable(False)
            table_widget.horizontalHeader().setSectionsClickable(True)

# Dialog class for selecting column colors
class ColumnColorDialog(QDialog):
    def __init__(self, column_names: List[str], current_colors: Dict[str, QColor], parent=None):
        super().__init__(parent)
        self.setWindowTitle("Choisir les couleurs des colonnes")
        self.column_names = column_names
        self.selected_colors = current_colors.copy() # Work on a copy
        
        self.layout = QVBoxLayout(self)
        self.grid_layout = QGridLayout()

        self.color_buttons: Dict[str, QPushButton] = {}
        self.color_swatches: Dict[str, QLabel] = {}

        default_pyqtgraph_colors = ['b', 'r', 'g', 'c', 'm', 'y', 'k'] # pyqtgraph default shorthand

        for i, name in enumerate(self.column_names):
            label = QLabel(name)
            self.grid_layout.addWidget(label, i, 0)

            swatch = QLabel()
            swatch.setMinimumSize(20, 20)
            swatch.setAutoFillBackground(True)
            self.color_swatches[name] = swatch
            self.grid_layout.addWidget(swatch, i, 1)
            
            # Get current color or assign a default from the cycle if not set
            current_color = self.selected_colors.get(name)
            if current_color is None:
                # Cycle through pyqtgraph default colors if not set
                current_color = QColor(default_pyqtgraph_colors[i % len(default_pyqtgraph_colors)])
                self.selected_colors[name] = current_color # Store default if newly assigned
            self._update_swatch(name, current_color)

            button = QPushButton("Changer...")
            button.clicked.connect(lambda checked, n=name: self._change_color(n))
            self.color_buttons[name] = button
            self.grid_layout.addWidget(button, i, 2)

        self.layout.addLayout(self.grid_layout)

        # OK and Cancel buttons
        self.buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel, Qt.Horizontal, self)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        self.layout.addWidget(self.buttons)

    def _update_swatch(self, column_name: str, color: QColor):
        palette = self.color_swatches[column_name].palette()
        palette.setColor(QPalette.Background, color)
        self.color_swatches[column_name].setPalette(palette)

    def _change_color(self, column_name: str):
        current_color = self.selected_colors.get(column_name, QColor("black")) # Default to black if somehow not set
        color = QColorDialog.getColor(current_color, self, f"Choisir la couleur pour {column_name}")
        if color.isValid():
            self.selected_colors[column_name] = color
            self._update_swatch(column_name, color)

    def get_selected_colors(self) -> Dict[str, QColor]:
        return self.selected_colors

# Make sure QDialogButtonBox and QPalette are imported
from PyQt5.QtWidgets import QDialog, QDialogButtonBox
from PyQt5.QtGui import QPalette


if __name__ == "__main__":
    app = QApplication(sys.argv)
    window = SapFlowApp()
    window.show()
    sys.exit(app.exec_())
