from PyQt5.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QGroupBox, QLabel, QListWidget, QListWidgetItem,
    QAbstractItemView, QPushButton, QComboBox, QDateTimeEdit, QGridLayout, QLineEdit, QTableWidget,
    QTableWidgetItem, QMessageBox, QCheckBox
)
from PyQt5.QtCore import Qt
import pyqtgraph as pg
import pandas as pd
import numpy as np
from datetime import datetime, timedelta
from typing import List, Optional


class AggregationsTab(QWidget):
    """
    Onglet d'agrégations temporelles (journalier, hebdomadaire, mensuel)
    - Moyenne ou Somme par capteur sélectionné
    - Option pour ajouter une série combinée (moyenne/somme des capteurs sélectionnés)
    - Visualisation (pyqtgraph) + tableau des résultats

    Cette vue lit les données depuis parent_app.data (DataFrame avec TIMESTAMP)
    """

    def __init__(self, parent_app):
        super().__init__()
        self.parent_app = parent_app
        self._build_ui()

    def showEvent(self, event):
        # Quand l'onglet devient visible, ajuster la période automatiquement si possible
        try:
            self.set_period_from_data()
        except Exception:
            pass
        return super().showEvent(event)

    def _log(self, message: str):
        # Proxy vers le journal global de l'application si disponible
        try:
            if hasattr(self.parent_app, '_log'):
                self.parent_app._log(message)
        except Exception:
            pass

    def set_period_from_data(self, df: Optional[pd.DataFrame] = None):
        """Ajuste la période [début, fin] aux bornes min/max du TIMESTAMP du DataFrame."""
        if df is None:
            df = getattr(self.parent_app, 'data', None)
        if df is None or df.empty or 'TIMESTAMP' not in df.columns:
            return
        ts = pd.to_datetime(df['TIMESTAMP'], errors='coerce').dropna()
        if ts.empty:
            return
        start_dt = ts.min().to_pydatetime()
        end_dt = ts.max().to_pydatetime()
        self.date_start.setDateTime(start_dt)
        self.date_end.setDateTime(end_dt)

    def _build_ui(self):
        layout = QVBoxLayout()

        # Groupe de contrôles
        controls_group = QGroupBox("Contrôles d'agrégation")
        controls_layout = QVBoxLayout()

        # Ligne: filtre de colonnes + bouton actualiser
        filter_row = QHBoxLayout()
        filter_row.addWidget(QLabel("Filtre de colonnes (préfixe):"))
        self.prefix_input = QLineEdit("SF_")
        filter_row.addWidget(self.prefix_input)
        self.refresh_cols_btn = QPushButton("Actualiser colonnes")
        self.refresh_cols_btn.clicked.connect(self._refresh_columns)
        filter_row.addWidget(self.refresh_cols_btn)
        filter_row.addStretch()
        controls_layout.addLayout(filter_row)

        # Liste des colonnes (capteurs)
        controls_layout.addWidget(QLabel("Capteurs / Colonnes:"))
        self.cols_list = QListWidget()
        self.cols_list.setSelectionMode(QAbstractItemView.MultiSelection)
        self.cols_list.setMaximumHeight(100)
        controls_layout.addWidget(self.cols_list)

        # Ligne: opération + granularité + combine
        opts_row = QHBoxLayout()
        opts_row.addWidget(QLabel("Statistique:"))
        self.op_combo = QComboBox()
        self.op_combo.addItems(["Moyenne", "Somme"])
        opts_row.addWidget(self.op_combo)

        opts_row.addSpacing(20)
        opts_row.addWidget(QLabel("Granularité:"))
        self.freq_combo = QComboBox()
        self.freq_combo.addItems(["Journalier", "Hebdomadaire", "Mensuel"])
        opts_row.addWidget(self.freq_combo)

        opts_row.addSpacing(20)
        self.combine_checkbox = QCheckBox("Ajouter série combinée des capteurs sélectionnés")
        self.combine_checkbox.setChecked(True)
        opts_row.addWidget(self.combine_checkbox)
        opts_row.addStretch()
        controls_layout.addLayout(opts_row)

        # Ligne: période
        time_group = QGridLayout()
        self.date_start = QDateTimeEdit()
        self.date_end = QDateTimeEdit()
        self.date_start.setCalendarPopup(True)
        self.date_end.setCalendarPopup(True)
        self.date_start.setDisplayFormat("dd/MM/yyyy HH:mm")
        self.date_end.setDisplayFormat("dd/MM/yyyy HH:mm")
        # Défauts
        self.date_start.setDateTime(datetime.now() - timedelta(days=7))
        self.date_end.setDateTime(datetime.now())
        time_group.addWidget(QLabel("Début:"), 0, 0)
        time_group.addWidget(self.date_start, 0, 1)
        time_group.addWidget(QLabel("Fin:"), 1, 0)
        time_group.addWidget(self.date_end, 1, 1)
        controls_layout.addLayout(time_group)

        # Boutons d'action
        action_row = QHBoxLayout()
        self.compute_btn = QPushButton("Calculer et afficher")
        self.compute_btn.clicked.connect(self._compute_and_display)
        action_row.addWidget(self.compute_btn)
        action_row.addStretch()
        controls_layout.addLayout(action_row)

        controls_group.setLayout(controls_layout)
        layout.addWidget(controls_group)

        # Zone de visualisation
        plot_group = QGroupBox("Graphique des agrégations")
        plot_layout = QVBoxLayout()
        self.plot_widget = pg.PlotWidget()
        self.plot_widget.setBackground('w')
        self.plot_widget.showGrid(x=True, y=True)
        plot_layout.addWidget(self.plot_widget)
        plot_group.setLayout(plot_layout)
        layout.addWidget(plot_group)

        # Tableau des résultats
        table_group = QGroupBox("Table des résultats")
        table_layout = QVBoxLayout()
        self.result_table = QTableWidget()
        self.result_table.setMinimumHeight(200)
        table_layout.addWidget(self.result_table)
        table_group.setLayout(table_layout)
        layout.addWidget(table_group)

        self.setLayout(layout)
        # Remplir initialement la liste
        self._refresh_columns()
        # Et synchroniser la période avec les données chargées si disponibles
        try:
            self.set_period_from_data()
        except Exception:
            pass

    def _refresh_columns(self):
        df = getattr(self.parent_app, 'data', None)
        self.cols_list.clear()
        if df is None or df.empty:
            return
        try:
            prefix = self.prefix_input.text().strip()
            numeric_cols = df.select_dtypes(include=[np.number]).columns
            # Exclure TIMESTAMP par sécurité
            candidates = [c for c in numeric_cols if c != 'TIMESTAMP']
            if prefix:
                candidates = [c for c in candidates if c.startswith(prefix)]
            for col in candidates:
                self.cols_list.addItem(QListWidgetItem(col))
            # Ajuster la période automatiquement au min/max du fichier
            self.set_period_from_data(df)
            # Log
            self._log(f"Agrégations: {len(candidates)} colonnes disponibles (préfixe='{prefix}')")
        except Exception as e:
            QMessageBox.warning(self, "Erreur", f"Impossible d'actualiser les colonnes: {str(e)}")

    def _compute_and_display(self):
        df = getattr(self.parent_app, 'data', None)
        if df is None or df.empty:
            QMessageBox.warning(self, "Données manquantes", "Veuillez d'abord charger des données.")
            return
        try:
            # Collecte des paramètres
            selected_cols = [it.text() for it in self.cols_list.selectedItems()]
            if not selected_cols:
                QMessageBox.information(self, "Sélection requise", "Sélectionnez au moins une colonne.")
                return

            op = 'mean' if self.op_combo.currentText() == 'Moyenne' else 'sum'
            freq_map = {
                'Journalier': 'D',
                'Hebdomadaire': 'W',
                'Mensuel': 'M',
            }
            freq_label = self.freq_combo.currentText()
            freq = freq_map[freq_label]

            start_dt = self.date_start.dateTime().toPyDateTime()
            end_dt = self.date_end.dateTime().toPyDateTime()
            self._log(f"Agrégations: calcule {op} {freq_label} sur {len(selected_cols)} colonne(s) du {start_dt} au {end_dt}")

            # Préparer données
            work = df.copy()
            work['TIMESTAMP'] = pd.to_datetime(work['TIMESTAMP'])
            work = work[(work['TIMESTAMP'] >= start_dt) & (work['TIMESTAMP'] <= end_dt)]
            if work.empty:
                QMessageBox.information(self, "Aucune donnée", "Aucune donnée dans la période sélectionnée.")
                return

            work = work.set_index('TIMESTAMP')
            # Agrégation par période
            agg_df = pd.DataFrame()
            for col in selected_cols:
                if col not in work.columns:
                    continue
                series = pd.to_numeric(work[col], errors='coerce')
                grouped = series.resample(freq).agg(op)
                agg_df[col] = grouped

            # Option: ligne combinée
            if self.combine_checkbox.isChecked() and not agg_df.empty:
                if op == 'mean':
                    agg_df['Selection_moyenne'] = agg_df[selected_cols].mean(axis=1)
                else:
                    agg_df['Selection_somme'] = agg_df[selected_cols].sum(axis=1)

            agg_df = agg_df.reset_index().rename(columns={'TIMESTAMP': 'Period'})

            # Afficher
            self._update_plot(agg_df)
            self._update_table(agg_df)
            self._log(f"Agrégations: {len(agg_df)} ligne(s) agrégées prêtes à l'affichage")
        except Exception as e:
            QMessageBox.critical(self, "Erreur", f"Erreur lors du calcul/affichage: {str(e)}")
            self._log(f"Agrégations: erreur {str(e)}")

    def _update_plot(self, agg_df: pd.DataFrame):
        self.plot_widget.clear()
        if agg_df.empty:
            self._log("Agrégations: aucun point à tracer")
            return
        # Convert Period to timestamps
        x = pd.to_datetime(agg_df['Period'])
        x_secs = [ts.timestamp() for ts in x]

        # Date axis
        date_axis = pg.DateAxisItem(orientation='bottom')
        self.plot_widget.setAxisItems({'bottom': date_axis})

        # Tracer chaque colonne (sauf Period)
        plotted = False
        color_palette = [
            '#1f77b4', '#ff7f0e', '#2ca02c', '#d62728', '#9467bd', '#8c564b',
            '#e377c2', '#7f7f7f', '#bcbd22', '#17becf'
        ]
        col_names = [c for c in agg_df.columns if c != 'Period']
        for i, col in enumerate(col_names):
            y = pd.to_numeric(agg_df[col], errors='coerce')
            if y.isna().all():
                continue
            self.plot_widget.plot(
                x_secs,
                y.values,
                pen=pg.mkPen(color=color_palette[i % len(color_palette)], width=2),
                name=col
            )
            plotted = True

        if plotted:
            self.plot_widget.addLegend()
        self.plot_widget.setLabel('left', 'Valeur agrégée')
        self.plot_widget.setLabel('bottom', 'Période')
        self.plot_widget.autoRange()
        self._log(f"Agrégations: tracé de {len(col_names)} série(s) sur {len(x_secs)} points")

    def _update_table(self, agg_df: pd.DataFrame):
        # Ajouter la colonne "Sorties avancée" avec un message
        df = agg_df.copy()
        try:
            df["Sorties avancée"] = "en dévleoppement"
        except Exception:
            # En cas d'échec (ex: df vide), créer une structure minimale
            df = pd.DataFrame({"Sorties avancée": ["en dévleoppement"]})
        
        # Définir headers
        headers = list(df.columns)
        self.result_table.setColumnCount(len(headers))
        self.result_table.setHorizontalHeaderLabels(headers)
        self.result_table.setRowCount(len(df))
        for r in range(len(df)):
            for c, col in enumerate(headers):
                val = df.iloc[r, c]
                # Gestion NaN et formats
                if isinstance(val, (pd.Timestamp,)):
                    display = val.strftime("%d/%m/%Y %H:%M")
                elif pd.isna(val):
                    display = ""
                elif isinstance(val, float):
                    display = f"{val:.6g}"
                else:
                    display = str(val)
                item = QTableWidgetItem(display)
                self.result_table.setItem(r, c, item)
        self.result_table.resizeColumnsToContents()
        self._log(f"Agrégations: tableau mis à jour ({self.result_table.rowCount()} lignes, {self.result_table.columnCount()} colonnes)")

