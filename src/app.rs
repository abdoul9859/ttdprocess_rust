use eframe::egui;
use polars::prelude::*;
use anyhow::Result;
use std::sync::mpsc::{self, Receiver, Sender};
use std::fs;
use std::thread;
use std::collections::HashMap;
use chrono::{Utc, TimeZone, Datelike};

use crate::types::*;
use crate::data_loader;
use crate::calculations;
use crate::timestamp_utils;
use crate::visualization::DataVisualizer;

// Événements asynchrones remontés des threads de travail vers l'UI
enum AsyncEvent {
    PreviewLoaded(Vec<Vec<String>>),
    DataLoaded(DataFrame, Vec<String>),
    Error(String),
    Log(LogLevel, String),
    TslopeDone(DataFrame),
    BaselineDone(DataFrame),
    DeltaTDone(DataFrame),
    T600Done(DataFrame),
    TmDone(DataFrame),
    STmDone(DataFrame),
    TmiDone(DataFrame),
    KDone(DataFrame),
    SapFlowDone(DataFrame),
}

pub struct TTDProcessApp {
    data: Option<DataFrame>,
    results: CalculationResults,
    config: ProjectConfig,
    import_options: ImportOptions,
    sap_flow_params: SapFlowParams,
    current_tab: AppTab,
    log_entries: Vec<LogEntry>,
    visualizer: DataVisualizer,
    available_sheets: Vec<String>,
    selected_sheet_idx: usize,
    #[allow(dead_code)]
    preview_data: Vec<Vec<String>>,
    available_columns: Vec<String>,
    selected_columns: Vec<bool>,
    #[allow(dead_code)]
    agg_period: AggregationPeriod,
    #[allow(dead_code)]
    agg_operation: AggregationOperation,
    #[allow(dead_code)]
    pattern_input: String,
    is_loading: bool,
    progress_message: String,
    // Nouveaux champs pour la prévisualisation
    preview_rows: Vec<Vec<String>>,
    preview_header_row: Option<usize>,
    preview_first_data_row: Option<usize>,
    show_preview: bool,
    // Quel résultat afficher dans l'onglet Calculs
    selected_result_view: String,
    // Onglet de calcul actif
    current_calc_step: crate::types::CalcStep,
    // Source de données sélectionnée pour la visualisation
    selected_viz_source: Option<DataFrame>,
    // Nettoyage de données
    cleaning_columns: Vec<bool>,
    cleaning_method: CleaningMethod,
    cleaned_data: Option<DataFrame>,
    // Système de scénarios
    scenarios: Vec<Scenario>,
    selected_scenario_idx: Option<usize>,
    scenario_name_input: String,
    scenario_desc_input: String,
    show_scenario_params: bool,
    // Agrégations
    #[allow(dead_code)]
    current_aggregations: Option<SapFlowAggregations>,
    // UI Agrégation cumul
    agg_period_ui: crate::types::AggregationPeriod,
    agg_custom_hours: i64,
    agg_use_custom: bool,
    agg_result: Option<DataFrame>,
    // Séries à tracer dans la visualisation d'agrégation (vide par défaut => ne rien afficher)
    agg_plot_columns: Vec<String>,
    // Communication asynchrone
    data_sender: Sender<AsyncEvent>,
    data_receiver: Receiver<AsyncEvent>,
}

impl TTDProcessApp {
    pub fn new(cc: &eframe::CreationContext<'_>) -> Self {
        let config = ProjectConfig::default();
        let pattern_str = config.pattern.iter()
            .map(|x| x.to_string())
            .collect::<Vec<_>>()
            .join(",");
        
        // Installer des polices étendues (Windows) pour mieux rendre emojis et exposants
        Self::install_system_fonts(&cc.egui_ctx);

        // Canal pour chargements/traitements asynchrones
        let (data_sender, data_receiver) = mpsc::channel::<AsyncEvent>();
        
        let mut app = Self {
            data: None,
            results: CalculationResults::default(),
            config,
            import_options: ImportOptions::default(),
            sap_flow_params: SapFlowParams::default(),
            current_tab: AppTab::Import,
            log_entries: Vec::new(),
            visualizer: DataVisualizer::new(),
            available_sheets: Vec::new(),
            selected_sheet_idx: 0,
            preview_data: Vec::new(),
            available_columns: Vec::new(),
            selected_columns: Vec::new(),
            agg_period: AggregationPeriod::Daily,
            agg_operation: AggregationOperation::Mean,
            pattern_input: pattern_str,
            is_loading: false,
            progress_message: String::new(),
            preview_rows: Vec::new(),
            preview_header_row: None,
            preview_first_data_row: None,
            show_preview: false,
            selected_result_view: String::new(),
            current_calc_step: crate::types::CalcStep::Tslope,
            selected_viz_source: None,
            cleaning_columns: Vec::new(),
            cleaning_method: CleaningMethod::IQR,
            cleaned_data: None,
            scenarios: Vec::new(),
            selected_scenario_idx: None,
            scenario_name_input: String::new(),
            scenario_desc_input: String::new(),
            show_scenario_params: false,
            current_aggregations: None,
            agg_period_ui: crate::types::AggregationPeriod::Daily,
            agg_custom_hours: 24,
            agg_use_custom: false,
            agg_result: None,
            agg_plot_columns: Vec::new(),
            data_sender,
            data_receiver,
        };
        
        // Message de bienvenue
        app.add_log(LogLevel::Success, "🌳 Bienvenue dans TTDProcess Rust !".to_string());
        app.add_log(LogLevel::Info, "Cliquez sur '📁 Ouvrir' pour charger un fichier Excel".to_string());
        
        // Charger les scénarios sauvegardés
        app.load_scenarios_from_disk();
        
        app
    }

    fn install_system_fonts(ctx: &egui::Context) {
        let mut fonts = egui::FontDefinitions::default();

        // Essayer d'ajouter des polices Windows si disponibles
        let candidates = [
            ("Segoe UI Emoji", r"C:\\Windows\\Fonts\\seguiemj.ttf"),
            ("Segoe UI Symbol", r"C:\\Windows\\Fonts\\seguisym.ttf"),
            ("Segoe UI", r"C:\\Windows\\Fonts\\segoeui.ttf"),
        ];

        for (name, path) in candidates.iter() {
            if let Ok(bytes) = fs::read(path) {
                fonts.font_data.insert((*name).to_string(), egui::FontData::from_owned(bytes));
                // Ajouter comme fallback pour proportionnel et monospace
                fonts
                    .families
                    .entry(egui::FontFamily::Proportional)
                    .or_default()
                    .push((*name).to_string());
                fonts
                    .families
                    .entry(egui::FontFamily::Monospace)
                    .or_default()
                    .push((*name).to_string());
            }
        }

        ctx.set_fonts(fonts);
    }

    /// Calcule les cumuls de flux (intégration du débit horaire) par période prédéfinie
    /// ou par fenêtre personnalisée en heures.
    fn compute_cumulative(
        sap_flow: &DataFrame,
        period: Option<crate::types::AggregationPeriod>,
        custom_hours: i64,
    ) -> Result<DataFrame> {
        // Vérifications de base
        if !sap_flow.get_column_names().contains(&"TIMESTAMP") {
            anyhow::bail!("TIMESTAMP manquant dans sap_flow");
        }

        // Colonnes numériques à intégrer (toutes sauf TIMESTAMP)
        let value_cols: Vec<String> = sap_flow
            .get_column_names()
            .iter()
            .filter(|&c| *c != "TIMESTAMP")
            .filter(|&c| sap_flow.column(c).ok().and_then(|s| s.f64().ok()).is_some())
            .map(|s| s.to_string())
            .collect();
        if value_cols.is_empty() {
            anyhow::bail!("Aucune colonne numérique à agréger");
        }

        // Extraire timestamps et calculer delta_heure entre lignes successives
        let ts_col = sap_flow.column("TIMESTAMP")?;
        let ts = ts_col.datetime()?;
        let mut dth: Vec<f64> = vec![0.0; sap_flow.height()];
        for i in 0..sap_flow.height().saturating_sub(1) {
            if let (Some(a), Some(b)) = (ts.get(i), ts.get(i + 1)) {
                let dh = (b - a) as f64 / 1_000_000.0 / 3600.0; // micros -> heures
                dth[i] = if dh.is_finite() && dh > 0.0 { dh } else { 0.0 };
            }
        }
        // Dernière ligne: réutiliser le delta précédent si possible
        if sap_flow.height() > 1 {
            dth[sap_flow.height() - 1] = dth[sap_flow.height() - 2];
        }

        // Construire la clé de groupe pour chaque ligne
        let mut keys: Vec<String> = Vec::with_capacity(sap_flow.height());
        let base_ts = ts.get(0).unwrap_or(0);
        for i in 0..sap_flow.height() {
            let key = if let Some(t) = ts.get(i) {
                let secs = t / 1_000_000;
                let dt = Utc.timestamp_opt(secs, 0).unwrap();
                match period {
                    Some(crate::types::AggregationPeriod::Daily) => dt.format("%Y-%m-%d").to_string(),
                    Some(crate::types::AggregationPeriod::Weekly) => format!("{}-W{:02}", dt.iso_week().year(), dt.iso_week().week()),
                    Some(crate::types::AggregationPeriod::Monthly) => dt.format("%Y-%m").to_string(),
                    Some(crate::types::AggregationPeriod::Yearly) => dt.format("%Y").to_string(),
                    None => {
                        // Fenêtre personnalisée en heures: binner depuis le premier timestamp
                        let bin_secs = custom_hours.max(1) * 3600;
                        let bin_idx = ((t - base_ts) / 1_000_000) / bin_secs;
                        format!("Bin {} ({}h)", bin_idx, custom_hours)
                    }
                }
            } else {
                "NA".to_string()
            };
            keys.push(key);
        }

        // Accumuler: somme (valeur_horaire * delta_heure) par clé et par colonne
        let mut groups: HashMap<String, HashMap<String, f64>> = HashMap::new();
        for (row_idx, key) in keys.iter().enumerate() {
            let entry = groups.entry(key.clone()).or_insert_with(HashMap::new);
            let dt_h = dth[row_idx];
            if dt_h <= 0.0 { continue; }
            for col in &value_cols {
                if let Ok(series) = sap_flow.column(col) {
                    if let Ok(vals) = series.f64() {
                        if let Some(v) = vals.get(row_idx) {
                            *entry.entry(col.clone()).or_insert(0.0) += v * dt_h;
                        }
                    }
                }
            }
        }

        // Ordonner les clés
        let mut unique_keys: Vec<String> = groups.keys().cloned().collect();
        unique_keys.sort();

        // Construire le DataFrame résultat
        let period_series = Series::new("PERIOD", unique_keys.clone());
        let mut out_cols: Vec<Series> = vec![period_series];
        for col in &value_cols {
            let mut accum: Vec<f64> = Vec::with_capacity(unique_keys.len());
            for k in &unique_keys {
                let v = groups
                    .get(k)
                    .and_then(|m| m.get(col))
                    .cloned()
                    .unwrap_or(0.0);
                accum.push(v);
            }
            out_cols.push(Series::new(col, accum));
        }

        let df = DataFrame::new(out_cols)?;
        Ok(df)
    }

    fn add_log(&mut self, level: LogLevel, message: String) {
        self.log_entries.push(LogEntry::new(level, message));
    }
    
    fn reset_all_results(&mut self) {
        // Réinitialiser tous les résultats de calculs
        self.results = CalculationResults::default();
        
        // Réinitialiser les données de visualisation
        self.selected_viz_source = None;
        self.visualizer.selected_columns.clear();
        
        // Réinitialiser les données de nettoyage
        self.cleaned_data = None;
        self.cleaning_columns = Vec::new();
        
        // Réinitialiser la vue sélectionnée
        self.selected_result_view = String::new();
        
        // Réinitialiser l'étape de calcul
        self.current_calc_step = crate::types::CalcStep::Tslope;
        
        self.add_log(LogLevel::Info, "Tous les résultats ont été réinitialisés".to_string());
    }
    
    fn apply_cleaning(&mut self) {
        if let Some(data) = &self.data {
            // Cloner les données originales
            let mut cleaned = data.clone();
            
            // Récupérer les colonnes à nettoyer
            let cols_to_clean: Vec<String> = self.available_columns
                .iter()
                .enumerate()
                .filter(|(idx, col)| {
                    *idx < self.cleaning_columns.len() 
                    && self.cleaning_columns[*idx] 
                    && *col != "TIMESTAMP"
                })
                .map(|(_, col)| col.clone())
                .collect();
            
            if cols_to_clean.is_empty() {
                self.add_log(LogLevel::Warning, "Aucune colonne sélectionnée".to_string());
                return;
            }
            
            // Appliquer la méthode de nettoyage (implémentation simple pour démonstration)
            match self.cleaning_method {
                CleaningMethod::IQR => {
                    // Implémentation simple IQR pour démonstration
                    for col_name in &cols_to_clean {
                        if let Ok(col) = cleaned.column(col_name) {
                            if let Ok(values) = col.f64() {
                                // Calculer Q1, Q3, IQR
                                let mut sorted: Vec<f64> = values.into_iter().filter_map(|v| v).collect();
                                sorted.sort_by(|a, b| a.partial_cmp(b).unwrap());
                                
                                if sorted.len() > 4 {
                                    let q1_idx = sorted.len() / 4;
                                    let q3_idx = 3 * sorted.len() / 4;
                                    let q1 = sorted[q1_idx];
                                    let q3 = sorted[q3_idx];
                                    let iqr = q3 - q1;
                                    let lower = q1 - 1.5 * iqr;
                                    let upper = q3 + 1.5 * iqr;
                                    
                                    // Remplacer les outliers par None
                                    let cleaned_values: Vec<Option<f64>> = values
                                        .into_iter()
                                        .map(|v| {
                                            v.and_then(|val| {
                                                if val < lower || val > upper {
                                                    None
                                                } else {
                                                    Some(val)
                                                }
                                            })
                                        })
                                        .collect();
                                    
                                    let new_series = Series::new(col_name, cleaned_values);
                                    let _ = cleaned.replace(col_name, new_series);
                                }
                            }
                        }
                    }
                    self.add_log(LogLevel::Success, format!("IQR appliqué sur {} colonnes", cols_to_clean.len()));
                }
                CleaningMethod::LinearInterpolation => {
                    // Interpolation linéaire
                    for col_name in &cols_to_clean {
                        if let Ok(col) = cleaned.column(col_name) {
                            if let Ok(values) = col.f64() {
                                let mut filled_values: Vec<Option<f64>> = Vec::new();
                                let values_vec: Vec<Option<f64>> = values.into_iter().collect();
                                
                                for i in 0..values_vec.len() {
                                    if values_vec[i].is_some() {
                                        filled_values.push(values_vec[i]);
                                    } else {
                                        // Trouver la dernière valeur valide avant
                                        let prev = (0..i).rev().find_map(|j| values_vec[j]);
                                        // Trouver la prochaine valeur valide après
                                        let next = (i+1..values_vec.len()).find_map(|j| values_vec[j]);
                                        
                                        match (prev, next) {
                                            (Some(p), Some(n)) => {
                                                // Interpolation linéaire
                                                let prev_idx = (0..i).rev().find(|&j| values_vec[j].is_some()).unwrap();
                                                let next_idx = (i+1..values_vec.len()).find(|&j| values_vec[j].is_some()).unwrap();
                                                let ratio = (i - prev_idx) as f64 / (next_idx - prev_idx) as f64;
                                                let interpolated = p + ratio * (n - p);
                                                filled_values.push(Some(interpolated));
                                            }
                                            (Some(p), None) => filled_values.push(Some(p)), // Pas de valeur après, utiliser la dernière
                                            (None, Some(n)) => filled_values.push(Some(n)), // Pas de valeur avant, utiliser la suivante
                                            (None, None) => filled_values.push(None), // Aucune valeur disponible
                                        }
                                    }
                                }
                                
                                let new_series = Series::new(col_name, filled_values);
                                let _ = cleaned.replace(col_name, new_series);
                            }
                        }
                    }
                    self.add_log(LogLevel::Success, format!("Interpolation linéaire appliquée sur {} colonnes", cols_to_clean.len()));
                }
                CleaningMethod::ForwardFill => {
                    // Forward fill (propagation avant)
                    for col_name in &cols_to_clean {
                        if let Ok(col) = cleaned.column(col_name) {
                            if let Ok(values) = col.f64() {
                                let mut filled_values: Vec<Option<f64>> = Vec::new();
                                let mut last_valid: Option<f64> = None;
                                
                                for value in values.into_iter() {
                                    if value.is_some() {
                                        last_valid = value;
                                        filled_values.push(value);
                                    } else {
                                        filled_values.push(last_valid);
                                    }
                                }
                                
                                let new_series = Series::new(col_name, filled_values);
                                let _ = cleaned.replace(col_name, new_series);
                            }
                        }
                    }
                    self.add_log(LogLevel::Success, format!("Forward Fill appliqué sur {} colonnes", cols_to_clean.len()));
                }
                CleaningMethod::MovingAverage => {
                    // Moyenne mobile (fenêtre de 5 points)
                    let window_size = 5;
                    for col_name in &cols_to_clean {
                        if let Ok(col) = cleaned.column(col_name) {
                            if let Ok(values) = col.f64() {
                                let values_vec: Vec<Option<f64>> = values.into_iter().collect();
                                let mut smoothed_values: Vec<Option<f64>> = Vec::new();
                                
                                for i in 0..values_vec.len() {
                                    let start = if i >= window_size / 2 { i - window_size / 2 } else { 0 };
                                    let end = std::cmp::min(i + window_size / 2 + 1, values_vec.len());
                                    
                                    let window: Vec<f64> = values_vec[start..end]
                                        .iter()
                                        .filter_map(|&v| v)
                                        .collect();
                                    
                                    if !window.is_empty() {
                                        let avg = window.iter().sum::<f64>() / window.len() as f64;
                                        smoothed_values.push(Some(avg));
                                    } else {
                                        smoothed_values.push(None);
                                    }
                                }
                                
                                let new_series = Series::new(col_name, smoothed_values);
                                let _ = cleaned.replace(col_name, new_series);
                            }
                        }
                    }
                    self.add_log(LogLevel::Success, format!("Moyenne mobile (fenêtre=5) appliquée sur {} colonnes", cols_to_clean.len()));
                }
                _ => {
                    self.add_log(LogLevel::Warning, format!("Méthode {:?} pas encore implémentée", self.cleaning_method));
                    return;
                }
            }
            
            self.cleaned_data = Some(cleaned);
            self.add_log(LogLevel::Success, "Nettoyage terminé ! Voir les graphiques ci-dessous.".to_string());
        }
    }
    
    fn select_data_source(&mut self, data: &DataFrame) {
        // Stocker le DataFrame sélectionné pour la visualisation
        self.selected_viz_source = Some(data.clone());
        
        // Mettre à jour les colonnes disponibles
        self.available_columns = data.get_column_names()
            .iter()
            .map(|s| s.to_string())
            .collect();
        
        // Décocher toutes les colonnes par défaut (l'utilisateur choisira)
        self.selected_columns = vec![false; self.available_columns.len()];
        
        // Vider les colonnes sélectionnées du visualizer
        self.visualizer.selected_columns.clear();
    }
    
    // Fonctions pour gérer les scénarios
    fn load_scenarios_from_disk(&mut self) {
        match crate::scenarios::load_scenarios("scenarios") {
            Ok(scenarios) => {
                self.scenarios = scenarios;
                self.add_log(LogLevel::Success, format!("{} scénario(s) chargé(s)", self.scenarios.len()));
            }
            Err(e) => {
                self.add_log(LogLevel::Error, format!("Erreur chargement scénarios: {}", e));
            }
        }
    }
    
    fn save_current_scenario(&mut self) {
        if self.scenario_name_input.trim().is_empty() {
            self.add_log(LogLevel::Warning, "Le nom du scénario ne peut pas être vide".to_string());
            return;
        }
        
        let data_source = self.import_options.file_path.split(['/', '\\']).last()
            .unwrap_or("unknown")
            .to_string();
        
        let mut scenario = Scenario::new(
            self.scenario_name_input.clone(),
            self.scenario_desc_input.clone(),
            data_source,
        );
        
        // Sauvegarder les paramètres de nettoyage
        if self.cleaned_data.is_some() {
            scenario.cleaning_applied = true;
            scenario.cleaning_method = Some(format!("{:?}", self.cleaning_method));
            scenario.cleaned_columns = self.available_columns
                .iter()
                .enumerate()
                .filter(|(idx, _)| *idx < self.cleaning_columns.len() && self.cleaning_columns[*idx])
                .map(|(_, name)| name.clone())
                .collect();
        }
        
        // Sauvegarder les paramètres de calcul
        scenario.tm_method = self.sap_flow_params.tm_method;
        scenario.sap_flow_params = self.sap_flow_params.clone();
        
        // Créer le résumé des résultats
        scenario.results_summary = crate::scenarios::create_results_summary(&self.results);
        
        // Sauvegarder sur disque
        match crate::scenarios::save_scenario(&scenario, "scenarios") {
            Ok(_) => {
                self.scenarios.push(scenario);
                self.add_log(LogLevel::Success, format!("Scénario '{}' sauvegardé", self.scenario_name_input));
                self.scenario_name_input.clear();
                self.scenario_desc_input.clear();
            }
            Err(e) => {
                self.add_log(LogLevel::Error, format!("Erreur sauvegarde: {}", e));
            }
        }
    }
    
    fn delete_scenario(&mut self, idx: usize) {
        if idx < self.scenarios.len() {
            let scenario = &self.scenarios[idx];
            match crate::scenarios::delete_scenario(&scenario.id, "scenarios") {
                Ok(_) => {
                    let name = scenario.name.clone();
                    self.scenarios.remove(idx);
                    self.selected_scenario_idx = None;
                    self.add_log(LogLevel::Success, format!("Scénario '{}' supprimé", name));
                }
                Err(e) => {
                    self.add_log(LogLevel::Error, format!("Erreur suppression: {}", e));
                }
            }
        }
    }
    
    #[allow(dead_code)]
    fn calculate_aggregations(&mut self) {
        if let Some(ref sap_flow) = self.results.sap_flow {
            let col_names: Vec<String> = sap_flow.get_column_names()
                .iter()
                .filter(|&name| *name != "TIMESTAMP")
                .map(|s| s.to_string())
                .collect();
            
            if !col_names.is_empty() {
                let mut all_values: Vec<f64> = Vec::new();
                
                for col_name in &col_names {
                    if let Ok(col) = sap_flow.column(col_name) {
                        if let Ok(values) = col.f64() {
                            all_values.extend(values.into_iter().filter_map(|v| v));
                        }
                    }
                }
                
                if !all_values.is_empty() {
                    self.current_aggregations = crate::scenarios::calculate_aggregations_public(
                        sap_flow,
                        &col_names,
                        &all_values
                    );
                    self.add_log(LogLevel::Success, "Agrégations calculées avec succès".to_string());
                } else {
                    self.add_log(LogLevel::Warning, "Aucune valeur valide trouvée".to_string());
                }
            } else {
                self.add_log(LogLevel::Warning, "Aucune colonne de flux trouvée".to_string());
            }
        } else {
            self.add_log(LogLevel::Warning, "Calculez d'abord le flux de sève".to_string());
        }
    }
    
    #[allow(dead_code)]
    fn load_preview(&mut self) {
        if self.import_options.file_path.is_empty() {
            self.add_log(LogLevel::Warning, "Sélectionnez d'abord un fichier".to_string());
            return;
        }
        
        let sheet_name = if self.selected_sheet_idx < self.available_sheets.len() {
            Some(self.available_sheets[self.selected_sheet_idx].as_str())
        } else {
            None
        };
        
        match data_loader::preview_excel_file(&self.import_options.file_path, sheet_name, 15) {
            Ok(rows) => {
                self.preview_rows = rows;
                self.show_preview = true;
                self.preview_header_row = None;
                self.preview_first_data_row = None;
                self.add_log(LogLevel::Success, "Prévisualisation chargée (15 premières lignes)".to_string());
            }
            Err(e) => {
                self.add_log(LogLevel::Error, format!("Erreur prévisualisation: {}", e));
            }
        }
    }
    
    fn update_import_params(&mut self) {
        if let (Some(header), Some(first_data)) = (self.preview_header_row, self.preview_first_data_row) {
            self.import_options.skip_before = header;
            self.import_options.header_row = 0;
            
            // Calculer combien de lignes ignorer entre l'en-tête et les données
            if first_data > header + 1 {
                // Il y a des lignes à ignorer entre l'en-tête et les données
                // Ces lignes seront ignorées lors du chargement
            }
            
            self.add_log(
                LogLevel::Info,
                format!("En-tête: ligne {}, Données: ligne {}", header + 1, first_data + 1)
            );
        }
    }

    #[allow(dead_code)]
    fn load_file(&mut self) {
        if self.import_options.file_path.is_empty() {
            self.add_log(LogLevel::Warning, "Aucun fichier sélectionné. Cliquez sur 'Ouvrir' pour choisir un fichier.".to_string());
            return;
        }

        // Réinitialiser tous les résultats avant de charger un nouveau fichier
        self.reset_all_results();

        self.is_loading = true;
        self.progress_message = "Chargement du fichier...".to_string();

        let sheet_name = if self.selected_sheet_idx < self.available_sheets.len() {
            Some(self.available_sheets[self.selected_sheet_idx].as_str())
        } else {
            None
        };

        match data_loader::load_excel_file(
            &self.import_options.file_path,
            sheet_name,
            self.import_options.header_row,
            self.import_options.skip_before,
            self.import_options.skip_after,
        ) {
            Ok(mut df) => {
                if df.height() == 0 || df.width() == 0 {
                    self.add_log(LogLevel::Error, "Le fichier est vide ou mal formaté".to_string());
                    self.is_loading = false;
                    self.progress_message.clear();
                    return;
                }
                
                self.add_log(
                    LogLevel::Success,
                    format!("Fichier chargé: {} lignes, {} colonnes", df.height(), df.width()),
                );

                // Vérifier que la colonne TIMESTAMP est bien en datetime
                if let Ok(ts_col) = df.column("TIMESTAMP") {
                    if !matches!(ts_col.dtype(), DataType::Datetime(_, _)) {
                        self.add_log(
                            LogLevel::Warning,
                            format!("Colonne TIMESTAMP en type {:?}, conversion nécessaire", ts_col.dtype())
                        );
                    }
                }

                if self.config.auto_correct {
                    match timestamp_utils::check_timestamp_pattern(&df, &self.config.pattern) {
                        Ok(validation) => {
                            if !validation.is_valid {
                                self.add_log(
                                    LogLevel::Warning,
                                    format!("Pattern invalide: {} anomalies", validation.anomalies_count),
                                );

                                match timestamp_utils::add_missing_dates_and_interpolate(&df, &self.config.pattern) {
                                    Ok(corrected_df) => {
                                        let added_rows = corrected_df.height() - df.height();
                                        df = corrected_df;
                                        self.add_log(LogLevel::Success, format!("{} lignes ajoutées", added_rows));
                                    }
                                    Err(e) => {
                                        self.add_log(LogLevel::Error, format!("Erreur correction: {}", e));
                                    }
                                }
                            } else {
                                self.add_log(LogLevel::Success, "Pattern valide".to_string());
                            }
                        }
                        Err(e) => {
                            self.add_log(LogLevel::Error, format!("Erreur vérification: {}", e));
                        }
                    }
                }

                self.available_columns = df.get_column_names().iter().map(|s| s.to_string()).collect();
                self.selected_columns = vec![false; self.available_columns.len()];
                self.data = Some(df);
            }
            Err(e) => {
                self.add_log(LogLevel::Error, format!("Erreur: {}", e));
            }
        }

        self.is_loading = false;
        self.progress_message.clear();
    }

    fn calculate_tslope(&mut self) {
        let data_clone = self.data.clone();
        if let Some(data) = &data_clone {
            // Log des colonnes TC et SF disponibles
            let col_names: Vec<String> = data.get_column_names().iter().map(|s| s.to_string()).collect();
            let tc_sf_cols: Vec<String> = col_names.iter()
                .filter(|c| {
                    let upper = c.to_uppercase();
                    upper.starts_with("TC_") || upper.starts_with("SF_")
                })
                .cloned()
                .collect();
            
            if tc_sf_cols.is_empty() {
                self.add_log(LogLevel::Warning, format!("Aucune colonne TC_ ou SF_ trouvée. Colonnes: {:?}", col_names));
            } else {
                self.add_log(LogLevel::Info, format!("Colonnes TC/SF trouvées: {:?}", tc_sf_cols));
            }
            
            match calculations::calculate_tslope(data) {
                Ok(tslope_df) => {
                    self.results.tslope = Some(tslope_df);
                    self.selected_result_view = "Tslope".to_string();
                    self.add_log(LogLevel::Success, "Tslope calculé".to_string());
                }
                Err(e) => self.add_log(LogLevel::Error, format!("Erreur: {}", e)),
            }
        }
    }

    fn calculate_baseline(&mut self) {
        if let (Some(data), Some(tslope)) = (&self.data, &self.results.tslope) {
            match calculations::calculate_baseline(data, tslope, &self.config.pattern) {
                Ok(baseline_df) => {
                    self.results.baseline = Some(baseline_df);
                    self.selected_result_view = "Baseline".to_string();
                    self.add_log(LogLevel::Success, "Baseline calculée".to_string());
                }
                Err(e) => self.add_log(LogLevel::Error, format!("Erreur: {}", e)),
            }
        }
    }

    fn calculate_delta_t(&mut self) {
        if let (Some(data), Some(baseline)) = (&self.data, &self.results.baseline) {
            match calculations::calculate_delta_t(data, baseline) {
                Ok(delta_t_df) => {
                    self.results.delta_t = Some(delta_t_df);
                    self.selected_result_view = "Delta-T".to_string();
                    self.add_log(LogLevel::Success, "Delta-T calculé".to_string());
                }
                Err(e) => self.add_log(LogLevel::Error, format!("Erreur: {}", e)),
            }
        }
    }

    fn calculate_t600(&mut self) {
        if let Some(delta_t) = &self.results.delta_t {
            match calculations::create_t600_dataframe(delta_t, &self.config.pattern) {
                Ok(t600_df) => {
                    self.results.t600 = Some(t600_df);
                    self.selected_result_view = "T600".to_string();
                    self.add_log(LogLevel::Success, "T600 calculé".to_string());
                }
                Err(e) => self.add_log(LogLevel::Error, format!("Erreur: {}", e)),
            }
        }
    }

    fn calculate_tm(&mut self) {
        if let Some(t600) = &self.results.t600 {
            let method_name = match self.sap_flow_params.tm_method {
                crate::types::TmMethod::Default { .. } => "Default",
                crate::types::TmMethod::MovingWindow { .. } => "MovingWindow",
                crate::types::TmMethod::Predawn { .. } => "Predawn",
                crate::types::TmMethod::DoubleRegression { .. } => "DoubleRegression",
                crate::types::TmMethod::VpdPar { .. } => "VpdPar",
            };
            
            match calculations::calculate_tm(t600, self.sap_flow_params.tm_method) {
                Ok(tm_df) => {
                    self.results.tm = Some(tm_df);
                    self.selected_result_view = "Tm".to_string();
                    self.add_log(LogLevel::Success, format!("Tm calculé (méthode: {})", method_name));
                }
                Err(e) => self.add_log(LogLevel::Error, format!("Erreur Tm: {}", e)),
            }
        }
    }

    fn calculate_stm(&mut self) {
        if let (Some(tm), Some(t600)) = (&self.results.tm, &self.results.t600) {
            match calculations::calculate_stm(tm, t600) {
                Ok(stm_df) => {
                    self.results.stm = Some(stm_df);
                    self.selected_result_view = "sTm".to_string();
                    self.add_log(LogLevel::Success, "sTm calculé".to_string());
                }
                Err(e) => self.add_log(LogLevel::Error, format!("Erreur sTm: {}", e)),
            }
        }
    }

    fn calculate_tmi(&mut self) {
        if let (Some(tm), Some(stm), Some(t600)) = (&self.results.tm, &self.results.stm, &self.results.t600) {
            match calculations::calculate_tmi(tm, stm, t600) {
                Ok(tmi_df) => {
                    self.results.tmi = Some(tmi_df);
                    self.selected_result_view = "Tmi".to_string();
                    self.add_log(LogLevel::Success, "Tmi calculé".to_string());
                }
                Err(e) => self.add_log(LogLevel::Error, format!("Erreur Tmi: {}", e)),
            }
        }
    }

    fn calculate_k(&mut self) {
        if let (Some(tmi), Some(t600)) = (&self.results.tmi, &self.results.t600) {
            match calculations::calculate_k(tmi, t600) {
                Ok(k_df) => {
                    self.results.k = Some(k_df);
                    self.selected_result_view = "K".to_string();
                    self.add_log(LogLevel::Success, "K calculé".to_string());
                }
                Err(e) => self.add_log(LogLevel::Error, format!("Erreur K: {}", e)),
            }
        }
    }

    fn calculate_sap_flow(&mut self) {
        if let Some(k) = &self.results.k {
            match calculations::calculate_sapflow_granier(k, self.sap_flow_params.alpha, self.sap_flow_params.beta) {
                Ok(sap_flow_df) => {
                    self.results.sap_flow = Some(sap_flow_df);
                    self.selected_result_view = "SapFlow".to_string();
                    self.add_log(LogLevel::Success, format!("Flux de sève calculé (α={}, β={})", self.sap_flow_params.alpha, self.sap_flow_params.beta));
                }
                Err(e) => self.add_log(LogLevel::Error, format!("Erreur Sap Flow: {}", e)),
            }
        }
    }

    fn show_dataframe_preview(&self, ui: &mut egui::Ui, data: &DataFrame, title: &str) {
        use egui_extras::{TableBuilder, Column};
        
        let max_rows = 100; // Augmenté de 10 à 100 pour voir plus de données
        let num_rows = data.height().min(max_rows);
        let num_cols = data.width();
        
        if num_rows == 0 || num_cols == 0 {
            ui.label("Aucune donnée à afficher");
            return;
        }
        
        // Créer un contexte d'ID unique pour ce tableau
        ui.push_id(title, |ui| {
            egui::ScrollArea::both().max_height(400.0).show(ui, |ui| {
                TableBuilder::new(ui)
                .striped(true)
                .resizable(true)
                .cell_layout(egui::Layout::left_to_right(egui::Align::Center))
                .columns(Column::auto().resizable(true), num_cols)
                .vscroll(true)
                .header(20.0, |mut header| {
                    for col_name in data.get_column_names() {
                        header.col(|ui| {
                            ui.strong(col_name);
                        });
                    }
                })
                .body(|mut body| {
                    for row_idx in 0..num_rows {
                        body.row(18.0, |mut row| {
                            for col in data.get_columns() {
                                row.col(|ui| {
                                    if let Ok(value) = col.get(row_idx) {
                                        let text = format!("{}", value);
                                        // Limiter la longueur du texte
                                        if text.len() > 50 {
                                            ui.label(format!("{}...", &text[..50]));
                                        } else {
                                            ui.label(text);
                                        }
                                    } else {
                                        ui.label("-");
                                    }
                                });
                            }
                        });
                    }
                });
            });
            
            if data.height() > max_rows {
                ui.label(format!("... et {} lignes supplémentaires", data.height() - max_rows));
            }
        });
    }
}

impl eframe::App for TTDProcessApp {
    fn update(&mut self, ctx: &egui::Context, _frame: &mut eframe::Frame) {
        // Récupérer les événements asynchrones (sans bloquer)
        while let Ok(evt) = self.data_receiver.try_recv() {
            match evt {
                AsyncEvent::PreviewLoaded(rows) => {
                    self.preview_rows = rows;
                    self.show_preview = true;
                    self.preview_header_row = None;
                    self.preview_first_data_row = None;
                    self.is_loading = false;
                    self.progress_message.clear();
                    self.add_log(LogLevel::Success, "Prévisualisation chargée (thread)".to_string());
                }
                AsyncEvent::DataLoaded(df, cols) => {
                    self.available_columns = cols.clone();
                    self.selected_columns = vec![false; cols.len()];
                    self.data = Some(df);
                    self.is_loading = false;
                    self.progress_message.clear();
                    self.add_log(LogLevel::Success, "Données chargées (thread)".to_string());
                }
                AsyncEvent::Error(msg) => {
                    self.is_loading = false;
                    self.progress_message.clear();
                    self.add_log(LogLevel::Error, msg);
                }
                AsyncEvent::Log(level, msg) => {
                    self.add_log(level, msg);
                }
                AsyncEvent::TslopeDone(df) => {
                    self.results.tslope = Some(df);
                    self.selected_result_view = "Tslope".to_string();
                    self.is_loading = false;
                    self.progress_message.clear();
                    self.add_log(LogLevel::Success, "Tslope calculé (thread)".to_string());
                }
                AsyncEvent::BaselineDone(df) => {
                    self.results.baseline = Some(df);
                    self.selected_result_view = "Baseline".to_string();
                    self.is_loading = false;
                    self.progress_message.clear();
                    self.add_log(LogLevel::Success, "Baseline calculée (thread)".to_string());
                }
                AsyncEvent::DeltaTDone(df) => {
                    self.results.delta_t = Some(df);
                    self.selected_result_view = "Delta-T".to_string();
                    self.is_loading = false;
                    self.progress_message.clear();
                    self.add_log(LogLevel::Success, "Delta-T calculé (thread)".to_string());
                }
                AsyncEvent::T600Done(df) => {
                    self.results.t600 = Some(df);
                    self.selected_result_view = "T600".to_string();
                    self.is_loading = false;
                    self.progress_message.clear();
                    self.add_log(LogLevel::Success, "T600 calculé (thread)".to_string());
                }
                AsyncEvent::TmDone(df) => {
                    self.results.tm = Some(df);
                    self.selected_result_view = "Tm".to_string();
                    self.is_loading = false;
                    self.progress_message.clear();
                    self.add_log(LogLevel::Success, "Tm calculé (thread)".to_string());
                }
                AsyncEvent::STmDone(df) => {
                    self.results.stm = Some(df);
                    self.selected_result_view = "sTm".to_string();
                    self.is_loading = false;
                    self.progress_message.clear();
                    self.add_log(LogLevel::Success, "sTm calculé (thread)".to_string());
                }
                AsyncEvent::TmiDone(df) => {
                    self.results.tmi = Some(df);
                    self.selected_result_view = "Tmi".to_string();
                    self.is_loading = false;
                    self.progress_message.clear();
                    self.add_log(LogLevel::Success, "Tmi calculé (thread)".to_string());
                }
                AsyncEvent::KDone(df) => {
                    self.results.k = Some(df);
                    self.selected_result_view = "K".to_string();
                    self.is_loading = false;
                    self.progress_message.clear();
                    self.add_log(LogLevel::Success, "K calculé (thread)".to_string());
                }
                AsyncEvent::SapFlowDone(df) => {
                    self.results.sap_flow = Some(df);
                    self.selected_result_view = "SapFlow".to_string();
                    self.is_loading = false;
                    self.progress_message.clear();
                    self.add_log(LogLevel::Success, "Flux de sève calculé (thread)".to_string());
                }
            }
        }

        egui::TopBottomPanel::top("top_panel").show(ctx, |ui| {
            egui::menu::bar(ui, |ui| {
                ui.heading("🌳 TTDProcess - Analyse de Flux de Sève");
                ui.separator();
                
                if ui.button("📁 Ouvrir").clicked() {
                    if let Some(path) = rfd::FileDialog::new().add_filter("Excel", &["xlsx", "xls"]).pick_file() {
                        self.import_options.file_path = path.display().to_string();
                        if let Ok(sheets) = data_loader::get_sheet_names(&self.import_options.file_path) {
                            self.available_sheets = sheets;
                        }
                        // La prévisualisation détaillée se fait via le bouton dédié (asynchrone)
                    }
                }
                
                if ui.button("💾 Exporter").clicked() {
                    if let Some(data) = &self.data {
                        if let Some(path) = rfd::FileDialog::new().save_file() {
                            let path_str = path.display().to_string();
                            let _ = data_loader::export_to_csv(data, &path_str);
                        }
                    }
                }
            });
        });

        egui::SidePanel::left("tab_panel").default_width(200.0).show(ctx, |ui| {
            ui.heading("Navigation");
            ui.separator();
            ui.selectable_value(&mut self.current_tab, AppTab::Import, "📥 Importation");
            ui.selectable_value(&mut self.current_tab, AppTab::Cleaning, "🧹 Nettoyage");
            ui.selectable_value(&mut self.current_tab, AppTab::Calculations, "🧮 Calculs");
            ui.selectable_value(&mut self.current_tab, AppTab::Aggregations, "📊 Agrégation");
            ui.selectable_value(&mut self.current_tab, AppTab::Scenarios, "🎬 Scénarios");
            ui.separator();
            ui.selectable_value(&mut self.current_tab, AppTab::Visualization, "📈 Visualisation");
            ui.selectable_value(&mut self.current_tab, AppTab::Journal, "📝 Journal");
        });

        egui::TopBottomPanel::bottom("log_panel").default_height(120.0).show(ctx, |ui| {
            ui.heading("📝 Journal");
            egui::ScrollArea::vertical().show(ui, |ui| {
                for entry in self.log_entries.iter().rev().take(20) {
                    let color = match entry.level {
                        LogLevel::Info => egui::Color32::LIGHT_GRAY,
                        LogLevel::Warning => egui::Color32::from_rgb(255, 193, 7),
                        LogLevel::Error => egui::Color32::from_rgb(244, 67, 54),
                        LogLevel::Success => egui::Color32::from_rgb(76, 175, 80),
                    };
                    ui.horizontal(|ui| {
                        ui.colored_label(color, format!("[{}]", entry.timestamp.format("%H:%M:%S")));
                        ui.label(&entry.message);
                    });
                }
            });
        });

        egui::CentralPanel::default().show(ctx, |ui| {
            match self.current_tab {
                AppTab::Import => {
                    ui.heading("📥 Importation de Données");
                    ui.separator();
                    
                    egui::ScrollArea::vertical().show(ui, |ui| {
                        // Section Paramètres
                        ui.group(|ui| {
                            ui.heading("⚙ Paramètres");
                            ui.separator();
                            
                            ui.horizontal(|ui| {
                                ui.label("Pattern de timestamps:");
                                ui.label(format!("{:?}", self.config.pattern));
                            });
                            
                            ui.checkbox(&mut self.config.auto_correct, "Correction automatique des timestamps");
                            
                            ui.add_space(5.0);
                            ui.label("💡 Le pattern définit les intervalles de temps entre les mesures (en secondes)");
                        });
                        
                        ui.add_space(10.0);
                        
                        ui.group(|ui| {
                            ui.label("📁 Fichier sélectionné:");
                            if self.import_options.file_path.is_empty() {
                                ui.colored_label(egui::Color32::from_rgb(255, 193, 7), "Aucun fichier");
                            } else {
                                ui.label(&self.import_options.file_path);
                            }
                        });
                        
                        ui.add_space(10.0);
                    
                    // Bouton de prévisualisation (asynchrone)
                    ui.horizontal(|ui| {
                        if ui.button("👁 Prévisualiser 15 lignes").clicked() {
                            if self.import_options.file_path.is_empty() {
                                self.add_log(LogLevel::Warning, "Sélectionnez d'abord un fichier".to_string());
                            } else {
                                self.is_loading = true;
                                self.progress_message = "Prévisualisation en cours...".to_string();
                                let sender = self.data_sender.clone();
                                let file_path = self.import_options.file_path.clone();
                                let sheet = if self.selected_sheet_idx < self.available_sheets.len() {
                                    Some(self.available_sheets[self.selected_sheet_idx].clone())
                                } else { None };
                                thread::spawn(move || {
                                    let res = data_loader::preview_excel_file(&file_path, sheet.as_deref(), 15);
                                    match res {
                                        Ok(rows) => { let _ = sender.send(AsyncEvent::PreviewLoaded(rows)); }
                                        Err(e) => { let _ = sender.send(AsyncEvent::Error(format!("Erreur prévisualisation: {}", e))); }
                                    }
                                });
                            }
                        }
                        
                        if ui.button("🔄 Réinitialiser").clicked() {
                            self.preview_header_row = None;
                            self.preview_first_data_row = None;
                            self.show_preview = false;
                        }
                    });
                    
                    ui.add_space(10.0);
                    
                    // Afficher la prévisualisation si disponible
                    if self.show_preview && !self.preview_rows.is_empty() {
                        ui.group(|ui| {
                            ui.heading("Prévisualisation");
                            ui.label("1️⃣ Cliquez sur la ligne d'en-tête (sera surlignée en vert)");
                            ui.label("2️⃣ Cliquez sur la première ligne de données (sera surlignée en bleu)");
                            ui.label("🔴 Rouge = lignes ignorées avant l'en-tête");
                            ui.label("🟡 Jaune = lignes ignorées entre en-tête et données");
                            
                            ui.add_space(5.0);
                            
                            ui.push_id("preview_table_unique", |ui| {
                                egui::ScrollArea::vertical().max_height(400.0).show(ui, |ui| {
                                    use egui_extras::{TableBuilder, Column};
                                    
                                    let num_cols = self.preview_rows.first().map(|r| r.len()).unwrap_or(0);
                                    
                                    TableBuilder::new(ui)
                                    .striped(true)
                                    .cell_layout(egui::Layout::left_to_right(egui::Align::Center))
                                    .column(Column::auto()) // Numéro de ligne
                                    .columns(Column::auto(), num_cols)
                                    .header(20.0, |mut header| {
                                        header.col(|ui| {
                                            ui.strong("#");
                                        });
                                        for i in 0..num_cols {
                                            header.col(|ui| {
                                                ui.strong(format!("Col {}", i + 1));
                                            });
                                        }
                                    })
                                    .body(|mut body| {
                                        let preview_rows = &self.preview_rows;
                                        let header_row = self.preview_header_row;
                                        let first_data_row = self.preview_first_data_row;
                                        let mut clicked_row: Option<usize> = None;
                                        
                                        for (row_idx, row) in preview_rows.iter().enumerate() {
                                            let row_height = 18.0;
                                            body.row(row_height, |mut row_ui| {
                                                // Déterminer la couleur de fond
                                                let bg_color = if Some(row_idx) == header_row {
                                                    Some(egui::Color32::from_rgb(76, 175, 80)) // Vert
                                                } else if Some(row_idx) == first_data_row {
                                                    Some(egui::Color32::from_rgb(33, 150, 243)) // Bleu
                                                } else if let Some(header) = header_row {
                                                    if row_idx < header {
                                                        Some(egui::Color32::from_rgb(244, 67, 54)) // Rouge
                                                    } else if let Some(first_data) = first_data_row {
                                                        if row_idx > header && row_idx < first_data {
                                                            Some(egui::Color32::from_rgb(255, 193, 7)) // Jaune
                                                        } else {
                                                            None
                                                        }
                                                    } else {
                                                        None
                                                    }
                                                } else {
                                                    None
                                                };
                                                
                                                row_ui.col(|ui| {
                                                    let response = ui.selectable_label(false, format!("{}", row_idx + 1));
                                                    if response.clicked() {
                                                        clicked_row = Some(row_idx);
                                                    }
                                                    if let Some(color) = bg_color {
                                                        ui.painter().rect_filled(response.rect, 0.0, color.linear_multiply(0.3));
                                                    }
                                                });
                                                
                                                for cell in row {
                                                    row_ui.col(|ui| {
                                                        let response = ui.selectable_label(false, cell);
                                                        if response.clicked() {
                                                            clicked_row = Some(row_idx);
                                                        }
                                                        if let Some(color) = bg_color {
                                                            ui.painter().rect_filled(response.rect, 0.0, color.linear_multiply(0.3));
                                                        }
                                                    });
                                                }
                                            });
                                        }
                                        
                                        // Traiter le clic après la boucle
                                        if let Some(row_idx) = clicked_row {
                                            if self.preview_header_row.is_none() {
                                                self.preview_header_row = Some(row_idx);
                                                self.update_import_params();
                                            } else if self.preview_first_data_row.is_none() && Some(row_idx) != self.preview_header_row {
                                                self.preview_first_data_row = Some(row_idx);
                                                self.update_import_params();
                                            }
                                        }
                                    });
                                });
                            });
                        });
                    }
                    
                    ui.add_space(10.0);
                    
                    // Informations sur la sélection
                    if let Some(header) = self.preview_header_row {
                        ui.label(format!("✅ Ligne d'en-tête: {}", header + 1));
                    }
                    if let Some(first_data) = self.preview_first_data_row {
                        ui.label(format!("✅ Première ligne de données: {}", first_data + 1));
                    }
                    
                    ui.add_space(10.0);
                    
                    // Bouton de chargement (asynchrone)
                    if ui.button("🚀 Charger les données").clicked() {
                        if self.import_options.file_path.is_empty() {
                            self.add_log(LogLevel::Warning, "Aucun fichier sélectionné. Cliquez sur 'Ouvrir'".to_string());
                        } else {
                            self.reset_all_results();
                            self.is_loading = true;
                            self.progress_message = "Chargement du fichier...".to_string();

                            let sender = self.data_sender.clone();
                            let file_path = self.import_options.file_path.clone();
                            let header_row = self.import_options.header_row;
                            let skip_before = self.import_options.skip_before;
                            let skip_after = self.import_options.skip_after;
                            let sheet = if self.selected_sheet_idx < self.available_sheets.len() {
                                Some(self.available_sheets[self.selected_sheet_idx].clone())
                            } else { None };

                            let auto_correct = self.config.auto_correct;
                            let pattern = self.config.pattern.clone();

                            thread::spawn(move || {
                                let log = |lvl: LogLevel, msg: String| {
                                    let _ = sender.send(AsyncEvent::Log(lvl, msg));
                                };

                                let mut df_res = data_loader::load_excel_file(
                                    &file_path,
                                    sheet.as_deref(),
                                    header_row,
                                    skip_before,
                                    skip_after,
                                );

                                match df_res.as_mut() {
                                    Ok(df) => {
                                        if df.height() == 0 || df.width() == 0 {
                                            let _ = sender.send(AsyncEvent::Error("Le fichier est vide ou mal formaté".to_string()));
                                            return;
                                        }
                                        log(LogLevel::Success, format!("Fichier chargé: {} lignes, {} colonnes", df.height(), df.width()));

                                        // Vérifier/corriger le pattern si demandé
                                        if auto_correct {
                                            match crate::timestamp_utils::check_timestamp_pattern(&df, &pattern) {
                                                Ok(validation) => {
                                                    if !validation.is_valid {
                                                        log(LogLevel::Warning, format!("Pattern invalide: {} anomalies", validation.anomalies_count));
                                                        match crate::timestamp_utils::add_missing_dates_and_interpolate(&df, &pattern) {
                                                            Ok(corrected) => {
                                                                let added_rows = corrected.height() - df.height();
                                                                *df = corrected;
                                                                log(LogLevel::Success, format!("{} lignes ajoutées", added_rows));
                                                            }
                                                            Err(e) => log(LogLevel::Error, format!("Erreur correction: {}", e)),
                                                        }
                                                    } else {
                                                        log(LogLevel::Success, "Pattern valide".to_string());
                                                    }
                                                }
                                                Err(e) => log(LogLevel::Error, format!("Erreur vérification: {}", e)),
                                            }
                                        }

                                        let cols: Vec<String> = df.get_column_names().iter().map(|s| s.to_string()).collect();
                                        let _ = sender.send(AsyncEvent::DataLoaded(df.clone(), cols));
                                    }
                                    Err(e) => {
                                        let _ = sender.send(AsyncEvent::Error(format!("Erreur: {}", e)));
                                    }
                                }
                            });
                        }
                    }
                    
                    ui.add_space(15.0);
                    
                    // Afficher les données brutes importées
                    if let Some(ref data) = self.data {
                        ui.group(|ui| {
                            ui.heading("📊 Données Importées");
                            ui.separator();
                            ui.label(format!("📈 {} lignes × {} colonnes", data.height(), data.width()));
                            
                            ui.add_space(5.0);
                            
                            // Afficher un aperçu des données
                            self.show_dataframe_preview(ui, data, "Données brutes");
                        });
                    }
                    });
                }
                AppTab::Visualization => {
                    ui.heading("📊 Visualisation des Données");
                    ui.separator();
                    
                    // Vérifier qu'il y a des données
                    let has_data = self.data.is_some() || self.results.tslope.is_some() || 
                                   self.results.baseline.is_some() || self.results.delta_t.is_some() || 
                                   self.results.t600.is_some() || self.results.tm.is_some() ||
                                   self.results.stm.is_some() || self.results.tmi.is_some() ||
                                   self.results.k.is_some() || self.results.sap_flow.is_some();
                    
                    if !has_data {
                        ui.colored_label(
                            egui::Color32::from_rgb(255, 193, 7),
                            "⚠ Aucune donnée disponible. Chargez des données ou effectuez des calculs."
                        );
                        return;
                    }
                    
                    egui::ScrollArea::vertical().show(ui, |ui| {
                        // Section de sélection des données
                        ui.group(|ui| {
                            ui.heading("🎯 Sélection des Données");
                            ui.separator();
                            
                            ui.horizontal_wrapped(|ui| {
                                ui.label("Source:");
                                
                                if self.data.is_some() && ui.selectable_label(false, "📥 Données brutes").clicked() {
                                    if let Some(data) = self.data.clone() {
                                        self.select_data_source(&data);
                                    }
                                }
                                
                                if self.results.tslope.is_some() && ui.selectable_label(false, "1️⃣ Tslope").clicked() {
                                    if let Some(data) = self.results.tslope.clone() {
                                        self.select_data_source(&data);
                                    }
                                }
                                
                                if self.results.baseline.is_some() && ui.selectable_label(false, "2️⃣ Baseline").clicked() {
                                    if let Some(data) = self.results.baseline.clone() {
                                        self.select_data_source(&data);
                                    }
                                }
                                
                                if self.results.delta_t.is_some() && ui.selectable_label(false, "3️⃣ Delta-T").clicked() {
                                    if let Some(data) = self.results.delta_t.clone() {
                                        self.select_data_source(&data);
                                    }
                                }
                                
                                if self.results.t600.is_some() && ui.selectable_label(false, "4️⃣ T600").clicked() {
                                    if let Some(data) = self.results.t600.clone() {
                                        self.select_data_source(&data);
                                    }
                                }
                                
                                if self.results.tm.is_some() && ui.selectable_label(false, "5️⃣ Tm").clicked() {
                                    if let Some(data) = self.results.tm.clone() {
                                        self.select_data_source(&data);
                                    }
                                }
                                
                                if self.results.stm.is_some() && ui.selectable_label(false, "6️⃣ sTm").clicked() {
                                    if let Some(data) = self.results.stm.clone() {
                                        self.select_data_source(&data);
                                    }
                                }
                                
                                if self.results.tmi.is_some() && ui.selectable_label(false, "7️⃣ Tmi").clicked() {
                                    if let Some(data) = self.results.tmi.clone() {
                                        self.select_data_source(&data);
                                    }
                                }
                                
                                if self.results.k.is_some() && ui.selectable_label(false, "8️⃣ K").clicked() {
                                    if let Some(data) = self.results.k.clone() {
                                        self.select_data_source(&data);
                                    }
                                }
                                
                                if self.results.sap_flow.is_some() && ui.selectable_label(false, "9️⃣ Flux de Sève").clicked() {
                                    if let Some(data) = self.results.sap_flow.clone() {
                                        self.select_data_source(&data);
                                    }
                                }
                            });
                            
                            ui.add_space(5.0);
                            
                            // Sélection des colonnes
                            if !self.available_columns.is_empty() {
                                ui.label("📋 Colonnes disponibles:");
                                ui.horizontal_wrapped(|ui| {
                                    for (idx, col_name) in self.available_columns.iter().enumerate() {
                                        if col_name != "TIMESTAMP" && idx < self.selected_columns.len() {
                                            if ui.checkbox(&mut self.selected_columns[idx], col_name).changed() {
                                                // Mettre à jour les colonnes sélectionnées du visualizer
                                                self.visualizer.selected_columns.clear();
                                                for (i, selected) in self.selected_columns.iter().enumerate() {
                                                    if *selected && i < self.available_columns.len() {
                                                        self.visualizer.selected_columns.push(self.available_columns[i].clone());
                                                    }
                                                }
                                            }
                                        }
                                    }
                                });
                                
                                ui.horizontal(|ui| {
                                    if ui.button("✓ Tout sélectionner").clicked() {
                                        for selected in self.selected_columns.iter_mut() {
                                            *selected = true;
                                        }
                                        self.visualizer.selected_columns.clear();
                                        for col_name in &self.available_columns {
                                            if col_name != "TIMESTAMP" {
                                                self.visualizer.selected_columns.push(col_name.clone());
                                            }
                                        }
                                    }
                                    
                                    if ui.button("✗ Tout désélectionner").clicked() {
                                        for selected in self.selected_columns.iter_mut() {
                                            *selected = false;
                                        }
                                        self.visualizer.selected_columns.clear();
                                    }
                                });
                            }
                        });
                        
                        ui.add_space(10.0);
                        
                        // Affichage du graphique
                        if !self.visualizer.selected_columns.is_empty() {
                            ui.group(|ui| {
                                ui.heading("📈 Graphique");
                                ui.separator();
                                
                                // Aide pour les contrôles
                                ui.collapsing("ℹ Contrôles de la souris", |ui| {
                                    ui.horizontal(|ui| {
                                        ui.label("🖱️");
                                        ui.vertical(|ui| {
                                            ui.label("Clic gauche + glisser : Déplacer le graphique");
                                            ui.label("Molette : Zoom vertical");
                                            ui.label("Shift + Molette : Zoom horizontal");
                                            ui.label("Ctrl + Molette : Zoom sur les deux axes");
                                            ui.label("Double-clic : Réinitialiser le zoom");
                                        });
                                    });
                                    ui.separator();
                                    ui.colored_label(
                                        egui::Color32::from_rgb(255, 193, 7),
                                        "⚠ Note : Le zoom par sélection de zone n'est pas disponible avec le clic droit."
                                    );
                                    ui.label("💡 Utilisez la molette avec Shift/Ctrl pour zoomer précisément.");
                                });
                                
                                ui.add_space(5.0);
                                
                                // Utiliser la source de données sélectionnée par l'utilisateur
                                if let Some(ref data) = self.selected_viz_source {
                                    self.visualizer.show_plot(ui, data, "Données");
                                } else {
                                    ui.colored_label(
                                        egui::Color32::from_rgb(255, 193, 7),
                                        "⚠ Cliquez sur un bouton de source ci-dessus pour afficher les données"
                                    );
                                }
                            });
                        } else {
                            ui.colored_label(
                                egui::Color32::from_rgb(255, 193, 7),
                                "⚠ Sélectionnez au moins une colonne à visualiser"
                            );
                        }
                    });
                }
                AppTab::Cleaning => {
                    ui.heading("🧹 Nettoyage des Données");
                    ui.separator();
                    
                    if let Some(_data) = &self.data {
                        egui::ScrollArea::vertical().show(ui, |ui| {
                            // Section 1: Sélection des colonnes
                            ui.group(|ui| {
                                ui.heading("📋 Sélection des Colonnes");
                                ui.separator();
                                
                                // Initialiser cleaning_columns si nécessaire
                                if self.cleaning_columns.len() != self.available_columns.len() {
                                    self.cleaning_columns = vec![false; self.available_columns.len()];
                                }
                                
                                ui.horizontal_wrapped(|ui| {
                                    for (idx, col_name) in self.available_columns.iter().enumerate() {
                                        if col_name != "TIMESTAMP" && idx < self.cleaning_columns.len() {
                                            ui.checkbox(&mut self.cleaning_columns[idx], col_name);
                                        }
                                    }
                                });
                                
                                ui.add_space(5.0);
                                ui.horizontal(|ui| {
                                    if ui.button("✓ Tout sélectionner").clicked() {
                                        for (idx, col_name) in self.available_columns.iter().enumerate() {
                                            if col_name != "TIMESTAMP" {
                                                self.cleaning_columns[idx] = true;
                                            }
                                        }
                                    }
                                    if ui.button("✗ Tout désélectionner").clicked() {
                                        self.cleaning_columns = vec![false; self.available_columns.len()];
                                    }
                                });
                            });
                            
                            ui.add_space(10.0);
                            
                            // Section 2: Méthodes classiques
                            ui.group(|ui| {
                                ui.heading("🔧 Méthodes Classiques");
                                ui.separator();
                                
                                ui.label("Détection et suppression d'outliers:");
                                ui.horizontal(|ui| {
                                    if ui.selectable_label(matches!(self.cleaning_method, CleaningMethod::IQR), "📊 IQR (1.5)").clicked() {
                                        self.cleaning_method = CleaningMethod::IQR;
                                    }
                                    if ui.selectable_label(matches!(self.cleaning_method, CleaningMethod::ZScore), "📈 Z-score (3.0)").clicked() {
                                        self.cleaning_method = CleaningMethod::ZScore;
                                    }
                                    if ui.selectable_label(matches!(self.cleaning_method, CleaningMethod::MAD), "📉 MAD").clicked() {
                                        self.cleaning_method = CleaningMethod::MAD;
                                    }
                                });
                                
                                ui.add_space(5.0);
                                ui.label("Gap-filling (interpolation):");
                                ui.horizontal(|ui| {
                                    if ui.selectable_label(matches!(self.cleaning_method, CleaningMethod::LinearInterpolation), "📏 Linéaire").clicked() {
                                        self.cleaning_method = CleaningMethod::LinearInterpolation;
                                    }
                                    if ui.selectable_label(matches!(self.cleaning_method, CleaningMethod::SplineInterpolation), "🌊 Spline").clicked() {
                                        self.cleaning_method = CleaningMethod::SplineInterpolation;
                                    }
                                    if ui.selectable_label(matches!(self.cleaning_method, CleaningMethod::ForwardFill), "➡️ Forward Fill").clicked() {
                                        self.cleaning_method = CleaningMethod::ForwardFill;
                                    }
                                });
                                
                                ui.add_space(5.0);
                                ui.label("Lissage:");
                                ui.horizontal(|ui| {
                                    if ui.selectable_label(matches!(self.cleaning_method, CleaningMethod::MovingAverage), "📊 Moyenne Mobile").clicked() {
                                        self.cleaning_method = CleaningMethod::MovingAverage;
                                    }
                                    if ui.selectable_label(matches!(self.cleaning_method, CleaningMethod::SavitzkyGolay), "🎯 Savitzky-Golay").clicked() {
                                        self.cleaning_method = CleaningMethod::SavitzkyGolay;
                                    }
                                });
                            });
                            
                            ui.add_space(10.0);
                            
                            // Section 3: Méthodes IA
                            ui.group(|ui| {
                                ui.heading("🤖 Méthodes IA");
                                ui.separator();
                                
                                ui.horizontal(|ui| {
                                    if ui.selectable_label(matches!(self.cleaning_method, CleaningMethod::IsolationForest), "🌲 Isolation Forest").clicked() {
                                        self.cleaning_method = CleaningMethod::IsolationForest;
                                    }
                                    if ui.selectable_label(matches!(self.cleaning_method, CleaningMethod::LSTM), "🧠 LSTM").clicked() {
                                        self.cleaning_method = CleaningMethod::LSTM;
                                    }
                                    if ui.selectable_label(matches!(self.cleaning_method, CleaningMethod::AutoEncoder), "🔄 AutoEncoder").clicked() {
                                        self.cleaning_method = CleaningMethod::AutoEncoder;
                                    }
                                });
                                
                                ui.colored_label(
                                    egui::Color32::from_rgb(255, 193, 7),
                                    "⚠ Les méthodes IA nécessitent plus de temps de calcul"
                                );
                            });
                            
                            ui.add_space(10.0);
                            
                            // Section 4: Description de la méthode sélectionnée
                            ui.group(|ui| {
                                ui.heading("ℹ️ Description");
                                ui.separator();
                                
                                let description = match self.cleaning_method {
                                    CleaningMethod::IQR => "IQR (Interquartile Range): Détecte les outliers en utilisant Q1-1.5×IQR et Q3+1.5×IQR comme limites.",
                                    CleaningMethod::ZScore => "Z-Score: Identifie les valeurs dont le score z est supérieur à 3 (3 écarts-types).",
                                    CleaningMethod::MAD => "MAD (Median Absolute Deviation): Méthode robuste basée sur la médiane pour détecter les outliers.",
                                    CleaningMethod::LinearInterpolation => "Interpolation Linéaire: Remplit les valeurs manquantes par interpolation linéaire entre les points connus.",
                                    CleaningMethod::SplineInterpolation => "Interpolation Spline: Utilise des splines cubiques pour un remplissage plus lisse.",
                                    CleaningMethod::ForwardFill => "Forward Fill: Propage la dernière valeur valide vers l'avant.",
                                    CleaningMethod::MovingAverage => "Moyenne Mobile: Lisse les données en calculant la moyenne sur une fenêtre glissante.",
                                    CleaningMethod::SavitzkyGolay => "Savitzky-Golay: Filtre polynomial qui préserve mieux les pics et les tendances.",
                                    CleaningMethod::IsolationForest => "Isolation Forest: Algorithme d'apprentissage non supervisé pour détecter les anomalies.",
                                    CleaningMethod::LSTM => "LSTM: Réseau de neurones récurrent pour prédire et corriger les valeurs anormales.",
                                    CleaningMethod::AutoEncoder => "AutoEncoder: Réseau de neurones pour apprendre la distribution normale et détecter les anomalies.",
                                };
                                
                                ui.label(description);
                            });
                            
                            ui.add_space(10.0);
                            
                            // Section 5: Bouton d'application
                            ui.horizontal(|ui| {
                                let selected_count = self.cleaning_columns.iter().filter(|&&x| x).count();
                                let enabled = selected_count > 0;
                                
                                ui.add_enabled_ui(enabled, |ui| {
                                    if ui.button("🚀 Appliquer le nettoyage").clicked() {
                                        self.add_log(LogLevel::Info, format!("Nettoyage avec {:?} sur {} colonnes", self.cleaning_method, selected_count));
                                        self.apply_cleaning();
                                    }
                                });
                                
                                if !enabled {
                                    ui.colored_label(
                                        egui::Color32::from_rgb(255, 193, 7),
                                        "⚠ Sélectionnez au moins une colonne"
                                    );
                                }
                            });
                            
                            // Section 6: Visualisation Avant/Après
                            if self.cleaned_data.is_some() {
                                let cleaned = self.cleaned_data.clone().unwrap();
                                ui.add_space(10.0);
                                ui.group(|ui| {
                                    ui.heading("📊 Comparaison Avant/Après");
                                    ui.separator();
                                    
                                    // Informations générales
                                    ui.horizontal(|ui| {
                                        ui.label(format!("✅ Lignes: {}", cleaned.height()));
                                        ui.label(format!("✅ Colonnes: {}", cleaned.width()));
                                    });
                                    
                                    ui.add_space(5.0);
                                    
                                    // Récupérer les colonnes qui ont été nettoyées
                                    let cleaned_cols: Vec<String> = self.available_columns
                                        .iter()
                                        .enumerate()
                                        .filter(|(idx, col)| {
                                            *idx < self.cleaning_columns.len() 
                                            && self.cleaning_columns[*idx] 
                                            && *col != "TIMESTAMP"
                                        })
                                        .map(|(_, col)| col.clone())
                                        .collect();
                                    
                                    if !cleaned_cols.is_empty() {
                                        ui.label(format!("🔧 {} colonne(s) nettoyée(s)", cleaned_cols.len()));
                                        
                                        ui.add_space(10.0);
                                        
                                        // Section d'informations statistiques
                                        ui.group(|ui| {
                                            ui.heading("📈 Statistiques de Nettoyage");
                                            ui.separator();
                                            
                                            for col_name in &cleaned_cols {
                                                if let (Some(original), Some(cleaned_df)) = (&self.data, &self.cleaned_data) {
                                                    if let (Ok(orig_col), Ok(clean_col)) = (original.column(col_name), cleaned_df.column(col_name)) {
                                                        if let (Ok(orig_values), Ok(clean_values)) = (orig_col.f64(), clean_col.f64()) {
                                                            // Compter les valeurs
                                                            let orig_count: usize = orig_values.into_iter().filter(|v| v.is_some()).count();
                                                            let clean_count: usize = clean_values.into_iter().filter(|v| v.is_some()).count();
                                                            let (removed, added) = if clean_count >= orig_count {
                                                                (0, clean_count - orig_count)
                                                            } else {
                                                                (orig_count - clean_count, 0)
                                                            };
                                                            let removed_pct = if orig_count > 0 { (removed as f64 / orig_count as f64) * 100.0 } else { 0.0 };
                                                            let added_pct = if orig_count > 0 { (added as f64 / orig_count as f64) * 100.0 } else { 0.0 };
                                                            
                                                            // Calculer statistiques AVANT
                                                            let orig_vals: Vec<f64> = orig_values.into_iter().filter_map(|v| v).collect();
                                                            let (orig_mean, orig_std, orig_min, orig_max) = if !orig_vals.is_empty() {
                                                                let mean = orig_vals.iter().sum::<f64>() / orig_vals.len() as f64;
                                                                let variance = orig_vals.iter().map(|v| (v - mean).powi(2)).sum::<f64>() / orig_vals.len() as f64;
                                                                let std = variance.sqrt();
                                                                let min = orig_vals.iter().cloned().fold(f64::INFINITY, f64::min);
                                                                let max = orig_vals.iter().cloned().fold(f64::NEG_INFINITY, f64::max);
                                                                (mean, std, min, max)
                                                            } else {
                                                                (0.0, 0.0, 0.0, 0.0)
                                                            };
                                                            
                                                            // Calculer statistiques APRÈS
                                                            let clean_vals: Vec<f64> = clean_values.into_iter().filter_map(|v| v).collect();
                                                            let (clean_mean, clean_std, clean_min, clean_max) = if !clean_vals.is_empty() {
                                                                let mean = clean_vals.iter().sum::<f64>() / clean_vals.len() as f64;
                                                                let variance = clean_vals.iter().map(|v| (v - mean).powi(2)).sum::<f64>() / clean_vals.len() as f64;
                                                                let std = variance.sqrt();
                                                                let min = clean_vals.iter().cloned().fold(f64::INFINITY, f64::min);
                                                                let max = clean_vals.iter().cloned().fold(f64::NEG_INFINITY, f64::max);
                                                                (mean, std, min, max)
                                                            } else {
                                                                (0.0, 0.0, 0.0, 0.0)
                                                            };
                                                            
                                                            ui.group(|ui| {
                                                                ui.label(egui::RichText::new(col_name).strong());
                                                                ui.separator();
                                                                
                                                                // Informations sur les valeurs modifiées
                                                                if removed > 0 {
                                                                    ui.horizontal(|ui| {
                                                                        ui.label("🗑️ Valeurs supprimées:");
                                                                        ui.label(egui::RichText::new(format!("{} ({:.2}%)", removed, removed_pct))
                                                                            .color(egui::Color32::from_rgb(255, 150, 0)));
                                                                    });
                                                                } else if added > 0 {
                                                                    ui.horizontal(|ui| {
                                                                        ui.label("➕ Valeurs ajoutées (gap-filling):");
                                                                        ui.label(egui::RichText::new(format!("{} ({:.2}%)", added, added_pct))
                                                                            .color(egui::Color32::from_rgb(100, 200, 255)));
                                                                    });
                                                                } else {
                                                                    ui.horizontal(|ui| {
                                                                        ui.label("✅ Aucune modification:");
                                                                        ui.label(egui::RichText::new("Données inchangées")
                                                                            .color(egui::Color32::from_rgb(100, 255, 100)));
                                                                    });
                                                                }
                                                                
                                                                ui.add_space(5.0);
                                                                
                                                                // Tableau comparatif
                                                                use egui_extras::{TableBuilder, Column};
                                                                TableBuilder::new(ui)
                                                                    .column(Column::auto())
                                                                    .column(Column::remainder())
                                                                    .column(Column::remainder())
                                                                    .header(20.0, |mut header| {
                                                                        header.col(|ui| { ui.strong("Métrique"); });
                                                                        header.col(|ui| { ui.strong("Avant"); });
                                                                        header.col(|ui| { ui.strong("Après"); });
                                                                    })
                                                                    .body(|mut body| {
                                                                        body.row(18.0, |mut row| {
                                                                            row.col(|ui| { ui.label("N"); });
                                                                            row.col(|ui| { ui.label(format!("{}", orig_count)); });
                                                                            row.col(|ui| { ui.label(format!("{}", clean_count)); });
                                                                        });
                                                                        body.row(18.0, |mut row| {
                                                                            row.col(|ui| { ui.label("Moyenne"); });
                                                                            row.col(|ui| { ui.label(format!("{:.4}", orig_mean)); });
                                                                            row.col(|ui| { ui.label(format!("{:.4}", clean_mean)); });
                                                                        });
                                                                        body.row(18.0, |mut row| {
                                                                            row.col(|ui| { ui.label("Écart-type"); });
                                                                            row.col(|ui| { ui.label(format!("{:.4}", orig_std)); });
                                                                            row.col(|ui| { ui.label(format!("{:.4}", clean_std)); });
                                                                        });
                                                                        body.row(18.0, |mut row| {
                                                                            row.col(|ui| { ui.label("Min"); });
                                                                            row.col(|ui| { ui.label(format!("{:.4}", orig_min)); });
                                                                            row.col(|ui| { ui.label(format!("{:.4}", clean_min)); });
                                                                        });
                                                                        body.row(18.0, |mut row| {
                                                                            row.col(|ui| { ui.label("Max"); });
                                                                            row.col(|ui| { ui.label(format!("{:.4}", orig_max)); });
                                                                            row.col(|ui| { ui.label(format!("{:.4}", clean_max)); });
                                                                        });
                                                                    });
                                                            });
                                                            
                                                            ui.add_space(5.0);
                                                        }
                                                    }
                                                }
                                            }
                                        });
                                        
                                        ui.add_space(10.0);
                                        
                                        // Afficher un graphique pour chaque colonne nettoyée
                                        for col_name in &cleaned_cols {
                                            let cleaned_clone = cleaned.clone();
                                            ui.group(|ui| {
                                                ui.heading(format!("📈 {}", col_name));
                                                ui.separator();
                                                
                                                // Créer un graphique comparatif
                                                if let Some(original) = &self.data {
                                                    use egui_plot::{Line, Plot, PlotPoints};
                                                    
                                                    // Extraire les timestamps
                                                    if let Ok(ts_col) = original.column("TIMESTAMP") {
                                                        if let Ok(ts_values) = ts_col.datetime() {
                                                            let timestamps: Vec<f64> = ts_values
                                                                .into_iter()
                                                                .enumerate()
                                                                .filter_map(|(i, ts)| {
                                                                    ts.map(|_t| i as f64)
                                                                })
                                                                .collect();
                                                            
                                                            // Extraire les valeurs originales
                                                            if let Ok(orig_col) = original.column(col_name) {
                                                                if let Ok(orig_values) = orig_col.f64() {
                                                                    let orig_points: PlotPoints = timestamps
                                                                        .iter()
                                                                        .zip(orig_values.into_iter())
                                                                        .filter_map(|(x, y)| {
                                                                            y.map(|val| [*x, val])
                                                                        })
                                                                        .collect();
                                                                    
                                                                    // Extraire les valeurs nettoyées
                                                                    if let Ok(clean_col) = cleaned_clone.column(col_name) {
                                                                        if let Ok(clean_values) = clean_col.f64() {
                                                                            let clean_points: PlotPoints = timestamps
                                                                                .iter()
                                                                                .zip(clean_values.into_iter())
                                                                                .filter_map(|(x, y)| {
                                                                                    y.map(|val| [*x, val])
                                                                                })
                                                                                .collect();
                                                                            
                                                                            // Afficher le graphique
                                                                            Plot::new(format!("cleaning_plot_{}", col_name))
                                                                                .height(450.0)
                                                                                .legend(egui_plot::Legend::default())
                                                                                .show(ui, |plot_ui| {
                                                                                    plot_ui.line(
                                                                                        Line::new(orig_points)
                                                                                            .color(egui::Color32::from_rgb(255, 100, 100))
                                                                                            .name("Avant")
                                                                                            .width(1.5)
                                                                                    );
                                                                                    plot_ui.line(
                                                                                        Line::new(clean_points)
                                                                                            .color(egui::Color32::from_rgb(100, 255, 100))
                                                                                            .name("Après")
                                                                                            .width(1.5)
                                                                                    );
                                                                                });
                                                                        }
                                                                    }
                                                                }
                                                            }
                                                        }
                                                    }
                                                }
                                                
                                                ui.add_space(5.0);
                                                ui.horizontal(|ui| {
                                                    ui.colored_label(egui::Color32::from_rgb(255, 100, 100), "● Avant");
                                                    ui.colored_label(egui::Color32::from_rgb(100, 255, 100), "● Après");
                                                });
                                            });
                                            
                                            ui.add_space(5.0);
                                        }
                                        
                                        // Boutons d'action
                                        ui.add_space(10.0);
                                        ui.separator();
                                        ui.horizontal(|ui| {
                                            if ui.button("✅ Appliquer et remplacer les données").clicked() {
                                                if let Some(cleaned) = self.cleaned_data.take() {
                                                    self.data = Some(cleaned);
                                                    self.add_log(LogLevel::Success, "Données nettoyées appliquées ! Les données brutes ont été remplacées.".to_string());
                                                    // Réinitialiser les résultats de calculs car les données ont changé
                                                    self.results = CalculationResults::default();
                                                    self.selected_viz_source = None;
                                                    self.visualizer.selected_columns.clear();
                                                    self.selected_result_view = String::new();
                                                    self.current_calc_step = crate::types::CalcStep::Tslope;
                                                }
                                            }
                                            
                                            if ui.button("❌ Annuler le nettoyage").clicked() {
                                                self.cleaned_data = None;
                                                self.add_log(LogLevel::Info, "Nettoyage annulé, données originales conservées.".to_string());
                                            }
                                        });
                                        
                                        ui.add_space(5.0);
                                        ui.colored_label(
                                            egui::Color32::from_rgb(255, 193, 7),
                                            "⚠ Attention : Appliquer remplacera définitivement les données brutes"
                                        );
                                    }
                                });
                            }
                        });
                    } else {
                        ui.colored_label(
                            egui::Color32::from_rgb(255, 193, 7),
                            "⚠ Chargez d'abord des données dans l'onglet Importation"
                        );
                    }
                }
                AppTab::Calculations => {
                    ui.heading("🧮 Calculs de Flux de Sève");
                    ui.separator();
                    
                    if self.data.is_none() {
                        ui.colored_label(
                            egui::Color32::from_rgb(255, 193, 7),
                            "⚠ Chargez d'abord des données dans l'onglet Importation"
                        );
                        return;
                    }
                    
                    egui::ScrollArea::vertical().show(ui, |ui| {
                        // Barre d'onglets pour les étapes
                        ui.horizontal_wrapped(|ui| {
                            ui.selectable_value(&mut self.current_calc_step, crate::types::CalcStep::Tslope, "🧮 Tslope");
                            ui.selectable_value(&mut self.current_calc_step, crate::types::CalcStep::Baseline, "📏 Baseline");
                            ui.selectable_value(&mut self.current_calc_step, crate::types::CalcStep::DeltaT, "🌡️ Delta-T");
                            ui.selectable_value(&mut self.current_calc_step, crate::types::CalcStep::T600, "⏰ T600");
                            ui.selectable_value(&mut self.current_calc_step, crate::types::CalcStep::Tm, "🌙 Tm");
                            ui.selectable_value(&mut self.current_calc_step, crate::types::CalcStep::STm, "📈 sTm");
                            ui.selectable_value(&mut self.current_calc_step, crate::types::CalcStep::Tmi, "🔄 Tmi");
                            ui.selectable_value(&mut self.current_calc_step, crate::types::CalcStep::K, "📊 K");
                            ui.selectable_value(&mut self.current_calc_step, crate::types::CalcStep::SapFlow, "🌊 Flux");
                        });
                        
                        ui.separator();
                        ui.add_space(10.0);
                        
                        // Contenu de l'onglet actif
                        match self.current_calc_step {
                            crate::types::CalcStep::Tslope => {
                                ui.heading("📐 Tslope - Pente Thermique");
                                ui.label("Calcule la pente de température entre les mesures (fenêtres de 30 min)");
                                ui.add_space(10.0);
                                
                                if ui.button("🔄 Calculer Tslope").clicked() {
                                    if let Some(data) = self.data.clone() {
                                        self.is_loading = true;
                                        self.progress_message = "Calcul Tslope...".to_string();
                                        let sender = self.data_sender.clone();
                                        thread::spawn(move || {
                                            match calculations::calculate_tslope(&data) {
                                                Ok(df) => { let _ = sender.send(AsyncEvent::TslopeDone(df)); }
                                                Err(e) => { let _ = sender.send(AsyncEvent::Error(format!("Erreur Tslope: {}", e))); }
                                            }
                                        });
                                    }
                                }
                                
                                if let Some(ref df) = self.results.tslope {
                                    ui.add_space(5.0);
                                    ui.colored_label(egui::Color32::from_rgb(76, 175, 80), format!("✓ Calculé ({} lignes)", df.height()));
                                    ui.add_space(10.0);
                                    self.show_dataframe_preview(ui, df, "Tslope");
                                }
                            }
                            crate::types::CalcStep::Baseline => {
                                ui.heading("📏 Baseline - Ligne de Base");
                                ui.label("Calcule la ligne de base thermique à partir du Tslope");
                                ui.add_space(10.0);
                                
                                let enabled = self.results.tslope.is_some();
                                ui.add_enabled_ui(enabled, |ui| {
                                    if ui.button("🔄 Calculer Baseline").clicked() {
                                        if let (Some(data), Some(tslope)) = (self.data.clone(), self.results.tslope.clone()) {
                                            self.is_loading = true;
                                            self.progress_message = "Calcul Baseline...".to_string();
                                            let sender = self.data_sender.clone();
                                            let pattern = self.config.pattern.clone();
                                            thread::spawn(move || {
                                                match calculations::calculate_baseline(&data, &tslope, &pattern) {
                                                    Ok(df) => { let _ = sender.send(AsyncEvent::BaselineDone(df)); }
                                                    Err(e) => { let _ = sender.send(AsyncEvent::Error(format!("Erreur Baseline: {}", e))); }
                                                }
                                            });
                                        }
                                    }
                                });
                                
                                if !enabled {
                                    ui.colored_label(egui::Color32::from_rgb(255, 193, 7), "⚠ Calculez d'abord Tslope");
                                }
                                
                                if let Some(ref df) = self.results.baseline {
                                    ui.add_space(5.0);
                                    ui.colored_label(egui::Color32::from_rgb(76, 175, 80), format!("✓ Calculé ({} lignes)", df.height()));
                                    ui.add_space(10.0);
                                    self.show_dataframe_preview(ui, df, "Baseline");
                                }
                            }
                            crate::types::CalcStep::DeltaT => {
                                ui.heading("🌡️ Delta-T - Différence Thermique");
                                ui.label("Calcule la différence entre SF et Baseline");
                                ui.add_space(10.0);
                                
                                let enabled = self.results.baseline.is_some();
                                ui.add_enabled_ui(enabled, |ui| {
                                    if ui.button("🔄 Calculer Delta-T").clicked() {
                                        if let (Some(data), Some(baseline)) = (self.data.clone(), self.results.baseline.clone()) {
                                            self.is_loading = true;
                                            self.progress_message = "Calcul Delta-T...".to_string();
                                            let sender = self.data_sender.clone();
                                            thread::spawn(move || {
                                                match calculations::calculate_delta_t(&data, &baseline) {
                                                    Ok(df) => { let _ = sender.send(AsyncEvent::DeltaTDone(df)); }
                                                    Err(e) => { let _ = sender.send(AsyncEvent::Error(format!("Erreur Delta-T: {}", e))); }
                                                }
                                            });
                                        }
                                    }
                                });
                                
                                if !enabled {
                                    ui.colored_label(egui::Color32::from_rgb(255, 193, 7), "⚠ Calculez d'abord Baseline");
                                }
                                
                                if let Some(ref df) = self.results.delta_t {
                                    ui.add_space(5.0);
                                    ui.colored_label(egui::Color32::from_rgb(76, 175, 80), format!("✓ Calculé ({} lignes)", df.height()));
                                    ui.add_space(10.0);
                                    self.show_dataframe_preview(ui, df, "Delta-T");
                                }
                            }
                            crate::types::CalcStep::T600 => {
                                ui.heading("⏰ T600 - Extraction 30 Minutes");
                                ui.label("Filtre les mesures toutes les 30 minutes (0min et 30min)");
                                ui.add_space(10.0);
                                
                                let enabled = self.results.delta_t.is_some();
                                ui.add_enabled_ui(enabled, |ui| {
                                    if ui.button("🔄 Calculer T600").clicked() {
                                        if let Some(delta_t) = self.results.delta_t.clone() {
                                            self.is_loading = true;
                                            self.progress_message = "Calcul T600...".to_string();
                                            let sender = self.data_sender.clone();
                                            let pattern = self.config.pattern.clone();
                                            thread::spawn(move || {
                                                match calculations::create_t600_dataframe(&delta_t, &pattern) {
                                                    Ok(df) => { let _ = sender.send(AsyncEvent::T600Done(df)); }
                                                    Err(e) => { let _ = sender.send(AsyncEvent::Error(format!("Erreur T600: {}", e))); }
                                                }
                                            });
                                        }
                                    }
                                });
                                
                                if !enabled {
                                    ui.colored_label(egui::Color32::from_rgb(255, 193, 7), "⚠ Calculez d'abord Delta-T");
                                }
                                
                                if let Some(ref df) = self.results.t600 {
                                    ui.add_space(5.0);
                                    ui.colored_label(egui::Color32::from_rgb(76, 175, 80), format!("✓ Calculé ({} lignes)", df.height()));
                                    ui.add_space(10.0);
                                    self.show_dataframe_preview(ui, df, "T600");
                                }
                            }
                            crate::types::CalcStep::Tm => {
                                ui.heading("🌙 Tm - Température Maximale Nocturne");
                                ui.label("Calcule la température maximale entre 20h et 8h");
                                ui.add_space(10.0);
                                
                                // Sélecteur de méthode
                                ui.horizontal(|ui| {
                                    ui.label("Méthode:");
                                    egui::ComboBox::from_id_source("tm_method")
                                        .selected_text(match self.sap_flow_params.tm_method {
                                            crate::types::TmMethod::Default { .. } => "Default",
                                            crate::types::TmMethod::MovingWindow { .. } => "Fenêtre glissante",
                                            crate::types::TmMethod::Predawn { .. } => "Pré-aube",
                                            crate::types::TmMethod::DoubleRegression { .. } => "Double régression",
                                            crate::types::TmMethod::VpdPar { .. } => "VPD/PAR",
                                        })
                                        .show_ui(ui, |ui| {
                                            ui.selectable_value(&mut self.sap_flow_params.tm_method, 
                                                crate::types::TmMethod::Default { nb_max_points: 3 }, "Default");
                                            ui.selectable_value(&mut self.sap_flow_params.tm_method, 
                                                crate::types::TmMethod::MovingWindow { window_hours: 12 }, "Fenêtre glissante");
                                            ui.selectable_value(&mut self.sap_flow_params.tm_method, 
                                                crate::types::TmMethod::Predawn { start_hour: 4, end_hour: 8 }, "Pré-aube");
                                            ui.selectable_value(&mut self.sap_flow_params.tm_method, 
                                                crate::types::TmMethod::DoubleRegression { min_points: 5 }, "Double régression");
                                            ui.selectable_value(&mut self.sap_flow_params.tm_method, 
                                                crate::types::TmMethod::VpdPar { vpd_threshold: 0.1, par_threshold: 5.0 }, "VPD/PAR");
                                        });
                                });
                                
                                // Paramètres
                                ui.horizontal(|ui| {
                                    match &mut self.sap_flow_params.tm_method {
                                        crate::types::TmMethod::Default { nb_max_points } => {
                                            ui.label("N max:");
                                            ui.add(egui::DragValue::new(nb_max_points).speed(1).range(1..=10));
                                        }
                                        crate::types::TmMethod::MovingWindow { window_hours } => {
                                            ui.label("Fenêtre (h):");
                                            ui.add(egui::DragValue::new(window_hours).speed(1).range(1..=24));
                                        }
                                        crate::types::TmMethod::Predawn { start_hour, end_hour } => {
                                            ui.label("Début:");
                                            ui.add(egui::DragValue::new(start_hour).speed(1).range(0..=23));
                                            ui.label("Fin:");
                                            ui.add(egui::DragValue::new(end_hour).speed(1).range(0..=23));
                                        }
                                        crate::types::TmMethod::DoubleRegression { min_points } => {
                                            ui.label("Min points:");
                                            ui.add(egui::DragValue::new(min_points).speed(1).range(3..=20));
                                        }
                                        crate::types::TmMethod::VpdPar { vpd_threshold, par_threshold } => {
                                            ui.label("VPD:");
                                            ui.add(egui::DragValue::new(vpd_threshold).speed(0.01).range(0.0..=1.0));
                                            ui.label("PAR:");
                                            ui.add(egui::DragValue::new(par_threshold).speed(0.1).range(0.0..=100.0));
                                        }
                                    }
                                });
                                
                                ui.add_space(10.0);
                                
                                let enabled = self.results.t600.is_some();
                                ui.add_enabled_ui(enabled, |ui| {
                                    if ui.button("🔄 Calculer Tm").clicked() {
                                        if let Some(t600) = self.results.t600.clone() {
                                            let method = self.sap_flow_params.tm_method;
                                            self.is_loading = true;
                                            self.progress_message = "Calcul Tm...".to_string();
                                            let sender = self.data_sender.clone();
                                            thread::spawn(move || {
                                                match calculations::calculate_tm(&t600, method) {
                                                    Ok(df) => { let _ = sender.send(AsyncEvent::TmDone(df)); }
                                                    Err(e) => { let _ = sender.send(AsyncEvent::Error(format!("Erreur Tm: {}", e))); }
                                                }
                                            });
                                        }
                                    }
                                });
                                
                                if !enabled {
                                    ui.colored_label(egui::Color32::from_rgb(255, 193, 7), "⚠ Calculez d'abord T600");
                                }
                                
                                if let Some(ref df) = self.results.tm {
                                    ui.add_space(5.0);
                                    ui.colored_label(egui::Color32::from_rgb(76, 175, 80), format!("✓ Calculé ({} lignes)", df.height()));
                                    ui.add_space(10.0);
                                    self.show_dataframe_preview(ui, df, "Tm");
                                }
                            }
                            crate::types::CalcStep::STm => {
                                ui.heading("📈 sTm - Pente de Tm");
                                ui.label("Calcule la pente de Tm entre jours consécutifs");
                                ui.add_space(10.0);
                                
                                let enabled = self.results.tm.is_some() && self.results.t600.is_some();
                                ui.add_enabled_ui(enabled, |ui| {
                                    if ui.button("🔄 Calculer sTm").clicked() {
                                        if let (Some(tm), Some(t600)) = (self.results.tm.clone(), self.results.t600.clone()) {
                                            self.is_loading = true;
                                            self.progress_message = "Calcul sTm...".to_string();
                                            let sender = self.data_sender.clone();
                                            thread::spawn(move || {
                                                match calculations::calculate_stm(&tm, &t600) {
                                                    Ok(df) => { let _ = sender.send(AsyncEvent::STmDone(df)); }
                                                    Err(e) => { let _ = sender.send(AsyncEvent::Error(format!("Erreur sTm: {}", e))); }
                                                }
                                            });
                                        }
                                    }
                                });
                                
                                if !enabled {
                                    ui.colored_label(egui::Color32::from_rgb(255, 193, 7), "⚠ Calculez d'abord Tm et T600");
                                }
                                
                                if let Some(ref df) = self.results.stm {
                                    ui.add_space(5.0);
                                    ui.colored_label(egui::Color32::from_rgb(76, 175, 80), format!("✓ Calculé ({} lignes)", df.height()));
                                    ui.add_space(10.0);
                                    self.show_dataframe_preview(ui, df, "sTm");
                                }
                            }
                            crate::types::CalcStep::Tmi => {
                                ui.heading("🔄 Tmi - Tm Interpolé");
                                ui.label("Interpole Tm sur la journée (8h30-19h30)");
                                ui.add_space(10.0);
                                
                                let enabled = self.results.tm.is_some() && self.results.stm.is_some();
                                ui.add_enabled_ui(enabled, |ui| {
                                    if ui.button("🔄 Calculer Tmi").clicked() {
                                        if let (Some(tm), Some(stm), Some(t600)) = (self.results.tm.clone(), self.results.stm.clone(), self.results.t600.clone()) {
                                            self.is_loading = true;
                                            self.progress_message = "Calcul Tmi...".to_string();
                                            let sender = self.data_sender.clone();
                                            thread::spawn(move || {
                                                match calculations::calculate_tmi(&tm, &stm, &t600) {
                                                    Ok(df) => { let _ = sender.send(AsyncEvent::TmiDone(df)); }
                                                    Err(e) => { let _ = sender.send(AsyncEvent::Error(format!("Erreur Tmi: {}", e))); }
                                                }
                                            });
                                        }
                                    }
                                });
                                
                                if !enabled {
                                    ui.colored_label(egui::Color32::from_rgb(255, 193, 7), "⚠ Calculez d'abord Tm et sTm");
                                }
                                
                                if let Some(ref df) = self.results.tmi {
                                    ui.add_space(5.0);
                                    ui.colored_label(egui::Color32::from_rgb(76, 175, 80), format!("✓ Calculé ({} lignes)", df.height()));
                                    ui.add_space(10.0);
                                    self.show_dataframe_preview(ui, df, "Tmi");
                                }
                            }
                            crate::types::CalcStep::K => {
                                ui.heading("📊 K - Ratio Thermique");
                                ui.label("Calcule K = (Tmi - T600) / T600");
                                ui.add_space(10.0);
                                
                                let enabled = self.results.tmi.is_some();
                                ui.add_enabled_ui(enabled, |ui| {
                                    if ui.button("🔄 Calculer K").clicked() {
                                        if let (Some(tmi), Some(t600)) = (self.results.tmi.clone(), self.results.t600.clone()) {
                                            self.is_loading = true;
                                            self.progress_message = "Calcul K...".to_string();
                                            let sender = self.data_sender.clone();
                                            thread::spawn(move || {
                                                match calculations::calculate_k(&tmi, &t600) {
                                                    Ok(df) => { let _ = sender.send(AsyncEvent::KDone(df)); }
                                                    Err(e) => { let _ = sender.send(AsyncEvent::Error(format!("Erreur K: {}", e))); }
                                                }
                                            });
                                        }
                                    }
                                });
                                
                                if !enabled {
                                    ui.colored_label(egui::Color32::from_rgb(255, 193, 7), "⚠ Calculez d'abord Tmi");
                                }
                                
                                if let Some(ref df) = self.results.k {
                                    ui.add_space(5.0);
                                    ui.colored_label(egui::Color32::from_rgb(76, 175, 80), format!("✓ Calculé ({} lignes)", df.height()));
                                    ui.add_space(10.0);
                                    self.show_dataframe_preview(ui, df, "K");
                                }
                            }
                            crate::types::CalcStep::SapFlow => {
                                ui.heading("🌊 Flux de Sève - Formule de Granier");
                                ui.label("Calcule Js = α × K^β");
                                ui.add_space(10.0);
                                
                                ui.horizontal(|ui| {
                                    ui.label("α:");
                                    ui.add(egui::DragValue::new(&mut self.sap_flow_params.alpha).speed(0.1).range(0.0..=50.0));
                                    ui.label("β:");
                                    ui.add(egui::DragValue::new(&mut self.sap_flow_params.beta).speed(0.01).range(0.0..=5.0));
                                });
                                
                                ui.add_space(10.0);
                                
                                let enabled = self.results.k.is_some();
                                ui.add_enabled_ui(enabled, |ui| {
                                    if ui.button("🔄 Calculer Flux de Sève").clicked() {
                                        if let Some(k) = self.results.k.clone() {
                                            let alpha = self.sap_flow_params.alpha;
                                            let beta = self.sap_flow_params.beta;
                                            self.is_loading = true;
                                            self.progress_message = "Calcul Flux de Sève...".to_string();
                                            let sender = self.data_sender.clone();
                                            thread::spawn(move || {
                                                match calculations::calculate_sapflow_granier(&k, alpha, beta) {
                                                    Ok(df) => { let _ = sender.send(AsyncEvent::SapFlowDone(df)); }
                                                    Err(e) => { let _ = sender.send(AsyncEvent::Error(format!("Erreur Flux de Sève: {}", e))); }
                                                }
                                            });
                                        }
                                    }
                                });
                                
                                if !enabled {
                                    ui.colored_label(egui::Color32::from_rgb(255, 193, 7), "⚠ Calculez d'abord K");
                                }
                                
                                if let Some(ref df) = self.results.sap_flow {
                                    ui.add_space(5.0);
                                    ui.colored_label(egui::Color32::from_rgb(76, 175, 80), format!("✓ Calculé ({} lignes)", df.height()));
                                    ui.add_space(10.0);
                                    self.show_dataframe_preview(ui, df, "Ju (l·dm⁻²·h⁻¹)");
                                }
                            }
                        }
                        
                        ui.add_space(20.0);
                        ui.separator();
                        
                        // Bouton tout calculer
                        if ui.button("⚡ Tout Calculer (1→9)").clicked() {
                            self.calculate_tslope();
                            self.calculate_baseline();
                            self.calculate_delta_t();
                            self.calculate_t600();
                            self.calculate_tm();
                            self.calculate_stm();
                            self.calculate_tmi();
                            self.calculate_k();
                            self.calculate_sap_flow();
                        }
                    });
                }
                AppTab::Aggregations => {
                    ui.heading("📊 Agrégations - Cumul Ju (l·dm⁻²)");
                    ui.separator();
                    
                    egui::ScrollArea::vertical().show(ui, |ui| {
                        ui.group(|ui| {
                            ui.heading("⚙ Paramètres de cumul");
                            ui.separator();
                            
                            ui.horizontal(|ui| {
                                ui.label("Période prédéfinie:");
                                egui::ComboBox::from_id_source("agg_period_combo")
                                    .selected_text(match self.agg_period_ui {
                                        crate::types::AggregationPeriod::Daily => "Journalier",
                                        crate::types::AggregationPeriod::Weekly => "Hebdomadaire",
                                        crate::types::AggregationPeriod::Monthly => "Mensuel",
                                        crate::types::AggregationPeriod::Yearly => "Annuel",
                                    })
                                    .show_ui(ui, |ui| {
                                        ui.selectable_value(&mut self.agg_period_ui, crate::types::AggregationPeriod::Daily, "Journalier");
                                        ui.selectable_value(&mut self.agg_period_ui, crate::types::AggregationPeriod::Weekly, "Hebdomadaire");
                                        ui.selectable_value(&mut self.agg_period_ui, crate::types::AggregationPeriod::Monthly, "Mensuel");
                                        ui.selectable_value(&mut self.agg_period_ui, crate::types::AggregationPeriod::Yearly, "Annuel");
                                    });
                            });
                            
                            ui.horizontal(|ui| {
                                ui.checkbox(&mut self.agg_use_custom, "Fenêtre personnalisée (heures)");
                                ui.add_enabled_ui(self.agg_use_custom, |ui| {
                                    ui.add(egui::DragValue::new(&mut self.agg_custom_hours).speed(1).range(1..=24*365));
                                });
                            });
                            
                            ui.add_space(6.0);
                            let can_calc = self.results.sap_flow.is_some();
                            ui.add_enabled_ui(can_calc, |ui| {
                                if ui.button("🔄 Calculer le cumul").clicked() {
                                    if let Some(ref sap) = self.results.sap_flow {
                                        self.agg_result = Self::compute_cumulative(sap, if self.agg_use_custom { None } else { Some(self.agg_period_ui.clone()) }, self.agg_custom_hours).ok();
                                        if self.agg_result.is_some() {
                                            self.add_log(LogLevel::Success, "Agrégation cumulée calculée".to_string());
                                        } else {
                                            self.add_log(LogLevel::Error, "Échec du calcul d'agrégation".to_string());
                                        }
                                    }
                                }
                            });
                            if !can_calc {
                                ui.colored_label(egui::Color32::from_rgb(255, 193, 7), "⚠ Calculez d'abord le flux de sève dans l'onglet Calculs");
                            }
                        });
                        
                        ui.add_space(10.0);
                        ui.group(|ui| {
                            ui.heading("📋 Résultat (Ju cumul en l·dm⁻²)");
                            ui.separator();
                            if let Some(ref df) = self.agg_result {
                                self.show_dataframe_preview(ui, df, "Agrégations Ju cumulées (l·dm⁻²)");

                                ui.add_space(10.0);
                                ui.separator();
                                ui.horizontal(|ui| {
                                    ui.heading("📈 Visualisation du Ju cumulé (l·dm⁻²) par période");
                                });
                                // Liste de sélection multiple (TOTAL + colonnes) — vide = ne rien afficher
                                egui::CollapsingHeader::new("Sélection des séries à afficher")
                                    .default_open(true)
                                    .show(ui, |ui| {
                                        let mut items: Vec<String> = df
                                            .get_column_names()
                                            .into_iter()
                                            .filter(|name| *name != "PERIOD")
                                            .map(|s| s.to_string())
                                            .collect();
                                        items.sort();
                                        items.insert(0, "TOTAL".to_string());

                                        ui.horizontal(|ui| {
                                            if ui.button("Tout").clicked() {
                                                self.agg_plot_columns = items.clone();
                                            }
                                            if ui.button("Aucun").clicked() {
                                                self.agg_plot_columns.clear();
                                            }
                                        });
                                        ui.separator();
                                        for name in items {
                                            let mut checked = self.agg_plot_columns.contains(&name);
                                            if ui.checkbox(&mut checked, &name).changed() {
                                                if checked {
                                                    if !self.agg_plot_columns.contains(&name) {
                                                        self.agg_plot_columns.push(name.clone());
                                                    }
                                                } else {
                                                    self.agg_plot_columns.retain(|s| s != &name);
                                                }
                                            }
                                        }
                                    });

                                // Construire et tracer les séries sélectionnées; si aucune sélection, n'affiche rien
                                if let Ok(period_series) = df.column("PERIOD") {
                                    if self.agg_plot_columns.is_empty() {
                                        ui.colored_label(egui::Color32::from_rgb(100, 200, 255), "Sélectionnez au moins une série pour afficher le graphe.");
                                    } else {
                                        let labels: Vec<String> = (0..df.height())
                                            .map(|row| period_series.get(row).map(|v| v.to_string()).unwrap_or_else(|_| "NA".to_string()))
                                            .collect();

                                        // Préparer colonnes numériques
                                        let col_names: Vec<&str> = df.get_column_names();
                                        let value_cols: Vec<usize> = col_names
                                            .iter()
                                            .enumerate()
                                            .filter(|(_, &name)| name != "PERIOD")
                                            .filter(|(i, _)| df.get_columns()[*i].dtype() == &polars::prelude::DataType::Float64)
                                            .map(|(i, _)| i)
                                            .collect();

                                        // Calcule max pour l'échelle sur toutes les séries sélectionnées
                                        let mut global_max = 0.0_f64;
                                        let mut series_data: Vec<(String, Vec<f64>)> = Vec::new();

                                        for sel in &self.agg_plot_columns {
                                            let vals: Vec<f64> = if sel == "TOTAL" {
                                                (0..df.height()).map(|row| {
                                                    let mut sum = 0.0;
                                                    for &ci in &value_cols {
                                                        if let Ok(col) = df.get_columns()[ci].f64() {
                                                            if let Some(v) = col.get(row) { sum += v; }
                                                        }
                                                    }
                                                    sum
                                                }).collect()
                                            } else {
                                                if let Some(ci) = col_names.iter().position(|&n| n == sel) {
                                                    if let Ok(col) = df.get_columns()[ci].f64() {
                                                        (0..df.height()).map(|row| col.get(row).unwrap_or(0.0)).collect()
                                                    } else { vec![0.0; df.height()] }
                                                } else { vec![0.0; df.height()] }
                                            };
                                            if let Some(m) = vals.iter().cloned().fold(None, |acc: Option<f64>, v| Some(acc.map_or(v, |a| a.max(v)))) {
                                                if m > global_max { global_max = m; }
                                            }
                                            series_data.push((sel.clone(), vals));
                                        }

                                        let (scale, suffix) = if global_max >= 1_000_000_000.0 {
                                            (1_000_000_000.0, "G")
                                        } else if global_max >= 1_000_000.0 {
                                            (1_000_000.0, "M")
                                        } else if global_max >= 1_000.0 {
                                            (1_000.0, "k")
                                        } else {
                                            (1.0, "")
                                        };

                                        let y_label = format!("Ju cumulé ({}l·dm⁻²)", if suffix.is_empty() { "" } else { suffix });

                                        egui_plot::Plot::new("agg_totals_plot")
                                            .height(220.0)
                                            .x_axis_label("Temps (période)")
                                            .y_axis_label(y_label)
                                            .x_axis_formatter(move |x, _| {
                                                let idx = x.value.round() as isize;
                                                if idx >= 0 {
                                                    let idx = idx as usize;
                                                    if idx < labels.len() {
                                                        return labels[idx].clone();
                                                    }
                                                }
                                                String::new()
                                            })
                                            .y_axis_formatter(move |y, _| { format!("{:.2}", y.value) })
                                            .legend(egui_plot::Legend::default())
                                            .show(ui, |plot_ui| {
                                                // Palette simple de couleurs
                                                let palette = [
                                                    egui::Color32::from_rgb(52,120,246),
                                                    egui::Color32::from_rgb(76,175,80),
                                                    egui::Color32::from_rgb(255,193,7),
                                                    egui::Color32::from_rgb(244,67,54),
                                                    egui::Color32::from_rgb(156,39,176),
                                                ];
                                                for (i, (name, vals)) in series_data.iter().enumerate() {
                                                    let points: Vec<[f64; 2]> = vals.iter().enumerate().map(|(j,&v)| [j as f64, v/scale]).collect();
                                                    let line = egui_plot::Line::new(egui_plot::PlotPoints::from(points))
                                                        .name(format!("{} ({}l·dm⁻²)", name, if suffix.is_empty(){""} else {suffix}))
                                                        .color(palette[i % palette.len()]);
                                                    plot_ui.line(line);
                                                }
                                            });
                                    }
                                }
                            });
                        });
                    });
                }
                AppTab::Scenarios => {
                    ui.heading("🎬 Gestion des Scénarios");
                    ui.separator();
                    
                    egui::ScrollArea::vertical().show(ui, |ui| {
                        // Section 1: Créer un nouveau scénario
                        ui.group(|ui| {
                            ui.heading("➕ Nouveau Scénario");
                            ui.separator();
                            
                            ui.label("💡 Sauvegardez vos paramètres actuels (nettoyage + calculs) comme scénario");
                            ui.add_space(5.0);
                            
                            ui.horizontal(|ui| {
                                ui.label("Nom:");
                                ui.text_edit_singleline(&mut self.scenario_name_input);
                            });
                            
                            ui.horizontal(|ui| {
                                ui.label("Description:");
                                ui.text_edit_multiline(&mut self.scenario_desc_input);
                            });
                            
                            ui.add_space(5.0);
                            
                            // Afficher un aperçu de ce qui sera sauvegardé
                            ui.group(|ui| {
                                ui.label(egui::RichText::new("📋 Aperçu").strong());
                                ui.separator();
                                
                                ui.horizontal(|ui| {
                                    ui.label("📁 Source:");
                                    ui.label(self.import_options.file_path.split(['/', '\\']).last().unwrap_or("Aucun fichier"));
                                });
                                
                                if self.cleaned_data.is_some() {
                                    ui.horizontal(|ui| {
                                        ui.label("🧹 Nettoyage:");
                                        ui.colored_label(egui::Color32::from_rgb(76, 175, 80), format!("{:?}", self.cleaning_method));
                                    });
                                } else {
                                    ui.colored_label(egui::Color32::from_rgb(255, 193, 7), "⚠ Aucun nettoyage appliqué");
                                }
                                
                                ui.horizontal(|ui| {
                                    ui.label("🌙 Méthode Tm:");
                                    let tm_name = match self.sap_flow_params.tm_method {
                                        TmMethod::Default { .. } => "Default",
                                        TmMethod::MovingWindow { .. } => "MovingWindow",
                                        TmMethod::Predawn { .. } => "Predawn",
                                        TmMethod::DoubleRegression { .. } => "DoubleRegression",
                                        TmMethod::VpdPar { .. } => "VpdPar",
                                    };
                                    ui.label(tm_name);
                                });
                                
                                ui.horizontal(|ui| {
                                    ui.label("📊 Paramètres Granier:");
                                    ui.label(format!("α={}, β={}", self.sap_flow_params.alpha, self.sap_flow_params.beta));
                                });
                                
                                // Résumé des résultats
                                if self.results.sap_flow.is_some() {
                                    ui.colored_label(egui::Color32::from_rgb(76, 175, 80), "✓ Calculs terminés");
                                } else {
                                    ui.colored_label(egui::Color32::from_rgb(255, 193, 7), "⚠ Calculs incomplets");
                                }
                            });
                            
                            ui.add_space(5.0);
                            
                            let can_save = !self.scenario_name_input.trim().is_empty();
                            ui.add_enabled_ui(can_save, |ui| {
                                if ui.button("💾 Sauvegarder le scénario").clicked() {
                                    self.save_current_scenario();
                                }
                            });
                            
                            if !can_save {
                                ui.colored_label(egui::Color32::from_rgb(255, 193, 7), "⚠ Entrez un nom pour sauvegarder");
                            }
                        });
                        
                        ui.add_space(15.0);
                        
                        // Section 2: Liste des scénarios sauvegardés
                        ui.group(|ui| {
                            ui.horizontal(|ui| {
                                ui.heading("📚 Scénarios Sauvegardés");
                                ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                                    if ui.button("🔄 Recharger").clicked() {
                                        self.load_scenarios_from_disk();
                                    }
                                });
                            });
                            ui.separator();
                            
                            if self.scenarios.is_empty() {
                                ui.colored_label(
                                    egui::Color32::from_rgb(255, 193, 7),
                                    "Aucun scénario sauvegardé. Créez-en un ci-dessus !"
                                );
                            } else {
                                ui.label(format!("📊 {} scénario(s) disponible(s)", self.scenarios.len()));
                                ui.add_space(10.0);
                                
                                // Afficher chaque scénario comme une carte
                                let mut to_delete: Option<usize> = None;
                                
                                for (idx, scenario) in self.scenarios.iter().enumerate() {
                                    let is_selected = self.selected_scenario_idx == Some(idx);
                                    
                                    ui.group(|ui| {
                                        ui.horizontal(|ui| {
                                            // Titre et sélection
                                            let response = ui.selectable_label(
                                                is_selected,
                                                egui::RichText::new(&scenario.name).heading().strong()
                                            );
                                            
                                            if response.clicked() {
                                                self.selected_scenario_idx = if is_selected { None } else { Some(idx) };
                                                self.show_scenario_params = !is_selected;
                                            }
                                            
                                            ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                                                if ui.button("🗑️").clicked() {
                                                    to_delete = Some(idx);
                                                }
                                                
                                                if ui.button(if is_selected && self.show_scenario_params { "▼" } else { "▶" }).clicked() {
                                                    self.selected_scenario_idx = Some(idx);
                                                    self.show_scenario_params = !self.show_scenario_params;
                                                }
                                            });
                                        });
                                        
                                        ui.label(egui::RichText::new(&scenario.description).italics().weak());
                                        
                                        ui.add_space(3.0);
                                        
                                        // Informations de base
                                        ui.horizontal(|ui| {
                                            ui.label(format!("📅 {}", scenario.created_at.format("%Y-%m-%d %H:%M")));
                                            ui.separator();
                                            ui.label(format!("📁 {}", scenario.data_source));
                                        });
                                        
                                        // Afficher les détails si sélectionné
                                        if is_selected && self.show_scenario_params {
                                            ui.add_space(5.0);
                                            ui.separator();
                                            
                                            ui.group(|ui| {
                                                ui.label(egui::RichText::new("🔧 Paramètres").strong());
                                                
                                                // Nettoyage
                                                if scenario.cleaning_applied {
                                                    ui.horizontal(|ui| {
                                                        ui.label("🧹 Nettoyage:");
                                                        ui.label(scenario.cleaning_method.as_ref().unwrap_or(&"N/A".to_string()));
                                                    });
                                                    
                                                    if !scenario.cleaned_columns.is_empty() {
                                                        ui.label(format!("   Colonnes: {}", scenario.cleaned_columns.join(", ")));
                                                    }
                                                } else {
                                                    ui.label("🧹 Nettoyage: Aucun");
                                                }
                                                
                                                // Méthode Tm
                                                ui.horizontal(|ui| {
                                                    ui.label("🌙 Méthode Tm:");
                                                    let tm_name = match scenario.tm_method {
                                                        TmMethod::Default { nb_max_points } => format!("Default (n={})", nb_max_points),
                                                        TmMethod::MovingWindow { window_hours } => format!("MovingWindow ({}h)", window_hours),
                                                        TmMethod::Predawn { start_hour, end_hour } => format!("Predawn ({}h-{}h)", start_hour, end_hour),
                                                        TmMethod::DoubleRegression { .. } => "DoubleRegression".to_string(),
                                                        TmMethod::VpdPar { .. } => "VpdPar".to_string(),
                                                    };
                                                    ui.label(tm_name);
                                                });
                                                
                                                // Paramètres Granier
                                                ui.horizontal(|ui| {
                                                    ui.label("📊 Granier:");
                                                    ui.label(format!("α={}, β={}", scenario.sap_flow_params.alpha, scenario.sap_flow_params.beta));
                                                });
                                            });
                                            
                                            ui.add_space(5.0);
                                            
                                            // Résumé des résultats
                                            ui.group(|ui| {
                                                ui.label(egui::RichText::new("📈 Résultats").strong());
                                                
                                                let summary = &scenario.results_summary;
                                                
                                                use egui_extras::{TableBuilder, Column};
                                                TableBuilder::new(ui)
                                                    .column(Column::auto())
                                                    .column(Column::remainder())
                                                    .body(|mut body| {
                                                        body.row(18.0, |mut row| {
                                                            row.col(|ui| { ui.label("Lignes totales:"); });
                                                            row.col(|ui| { ui.label(format!("{}", summary.total_rows)); });
                                                        });
                                                        body.row(18.0, |mut row| {
                                                            row.col(|ui| { ui.label("Colonnes Tslope:"); });
                                                            row.col(|ui| { ui.label(format!("{}", summary.tslope_cols)); });
                                                        });
                                                        body.row(18.0, |mut row| {
                                                            row.col(|ui| { ui.label("Colonnes Flux:"); });
                                                            row.col(|ui| { ui.label(format!("{}", summary.sap_flow_cols)); });
                                                        });
                                                        if let Some(mean) = summary.mean_sap_flow {
                                                            body.row(18.0, |mut row| {
                                                                row.col(|ui| { ui.label("Flux moyen:"); });
                                                                row.col(|ui| { ui.label(format!("{:.4}", mean)); });
                                                            });
                                                        }
                                                        if !summary.date_range.0.is_empty() {
                                                            body.row(18.0, |mut row| {
                                                                row.col(|ui| { ui.label("Période:"); });
                                                                row.col(|ui| { ui.label(format!("{} → {}", summary.date_range.0, summary.date_range.1)); });
                                                            });
                                                        }
                                                    });
                                            });
                                            
                                            // Afficher les agrégations si disponibles
                                            if let Some(ref agg) = scenario.results_summary.aggregations {
                                                ui.add_space(5.0);
                                                ui.group(|ui| {
                                                    ui.label(egui::RichText::new("📊 Agrégations Statistiques").strong());
                                                    
                                                    ui.add_space(3.0);
                                                    ui.label(egui::RichText::new("Statistiques Globales").strong().color(egui::Color32::from_rgb(100, 200, 255)));
                                                    
                                                    use egui_extras::{TableBuilder, Column};
                                                    TableBuilder::new(ui)
                                                        .column(Column::auto())
                                                        .column(Column::remainder())
                                                        .body(|mut body| {
                                                            body.row(18.0, |mut row| {
                                                                row.col(|ui| { ui.label("Moyenne:"); });
                                                                row.col(|ui| { ui.label(format!("{:.4}", agg.global_mean)); });
                                                            });
                                                            body.row(18.0, |mut row| {
                                                                row.col(|ui| { ui.label("Médiane:"); });
                                                                row.col(|ui| { ui.label(format!("{:.4}", agg.global_median)); });
                                                            });
                                                            body.row(18.0, |mut row| {
                                                                row.col(|ui| { ui.label("Écart-type:"); });
                                                                row.col(|ui| { ui.label(format!("{:.4}", agg.global_std)); });
                                                            });
                                                            body.row(18.0, |mut row| {
                                                                row.col(|ui| { ui.label("Min / Max:"); });
                                                                row.col(|ui| { ui.label(format!("{:.4} / {:.4}", agg.global_min, agg.global_max)); });
                                                            });
                                                        });
                                                    
                                                    ui.add_space(5.0);
                                                    ui.label(egui::RichText::new("Agrégations Temporelles").strong().color(egui::Color32::from_rgb(100, 200, 255)));
                                                    
                                                    TableBuilder::new(ui)
                                                        .column(Column::auto())
                                                        .column(Column::remainder())
                                                        .column(Column::remainder())
                                                        .header(18.0, |mut header| {
                                                            header.col(|ui| { ui.strong("Période"); });
                                                            header.col(|ui| { ui.strong("Moyenne"); });
                                                            header.col(|ui| { ui.strong("Total"); });
                                                        })
                                                        .body(|mut body| {
                                                            body.row(18.0, |mut row| {
                                                                row.col(|ui| { ui.label(format!("Journalier ({} jours)", agg.num_days)); });
                                                                row.col(|ui| { ui.label(format!("{:.4}", agg.daily_mean)); });
                                                                row.col(|ui| { ui.label(format!("{:.4}", agg.daily_total)); });
                                                            });
                                                            body.row(18.0, |mut row| {
                                                                row.col(|ui| { ui.label(format!("Hebdomadaire ({} sem.)", agg.num_weeks)); });
                                                                row.col(|ui| { ui.label(format!("{:.4}", agg.weekly_mean)); });
                                                                row.col(|ui| { ui.label(format!("{:.4}", agg.weekly_total)); });
                                                            });
                                                            body.row(18.0, |mut row| {
                                                                row.col(|ui| { ui.label(format!("Mensuel ({} mois)", agg.num_months)); });
                                                                row.col(|ui| { ui.label(format!("{:.4}", agg.monthly_mean)); });
                                                                row.col(|ui| { ui.label(format!("{:.4}", agg.monthly_total)); });
                                                            });
                                                        });
                                                });
                                            }
                                        }
                                    });
                                    
                                    ui.add_space(5.0);
                                }
                                
                                // Supprimer le scénario si demandé
                                if let Some(idx) = to_delete {
                                    self.delete_scenario(idx);
                                }
                            }
                        });
                        
                        ui.add_space(15.0);
                        
                        // Section 3: Comparaison
                        ui.group(|ui| {
                            ui.heading("📊 Comparaison de Scénarios");
                            ui.separator();
                            
                            ui.label("💡 Sélectionnez plusieurs scénarios ci-dessus, puis allez dans l'onglet Visualisation pour comparer les résultats");
                            
                            ui.add_space(5.0);
                            
                            ui.colored_label(
                                egui::Color32::from_rgb(100, 200, 255),
                                "🚧 Fonctionnalité de comparaison à venir dans l'onglet Visualisation"
                            );
                        });
                    });
                }
                AppTab::Journal => {
                    ui.heading("📝 Journal Complet");
                }
                _ => {}
            }
        });
    }
}
