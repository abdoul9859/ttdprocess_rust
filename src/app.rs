use eframe::egui;
use polars::prelude::*;
use anyhow::Result;
use std::sync::mpsc::{self, Receiver, Sender};
use std::fs;
use std::thread;
use std::collections::HashMap;
use chrono::{Utc, TimeZone, Datelike};
use std::time::{Duration, Instant};
use rand::prelude::*;

use crate::types::*;
use crate::data_loader;
use crate::calculations;
use crate::timestamp_utils;
use crate::visualization::DataVisualizer;

#[derive(Debug, Clone, Copy, PartialEq)]
enum ExportFormat {
    Csv,
    Excel,
}

#[derive(Debug, Clone, Copy, PartialEq)]
enum AggChartType {
    Line,
    Bar,
    Points,
}

// Événements asynchrones remontés des threads de travail vers l'UI
enum AsyncEvent {
    PreviewLoaded(Vec<Vec<String>>),
    DataLoadedAt(String, DataFrame, Vec<String>),
    Error(String),
    Log(LogLevel, String),
    ProgressPct(f32, String),
    TslopeDone(DataFrame),
    BaselineDone(DataFrame),
    DeltaTDone(DataFrame),
    T600Done(DataFrame),
    TmDone(DataFrame),
    STmDone(DataFrame),
    TmiDone(DataFrame),
    KDone(DataFrame),
    SapFlowDone(DataFrame),
    AllCalculationsDone(crate::types::CalculationResults),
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
    agg_operation: AggregationOperation,
    #[allow(dead_code)]
    pattern_input: String,
    is_loading: bool,
    has_background_task: bool,
    progress_message: String,
    progress_percent: f32,
    task_start: Option<Instant>,
    last_task_duration: Option<Duration>,
    // Données environnementales VPD/PAR (pas de 30 minutes)
    env_vpd_par: Option<DataFrame>,
    env_file_path: String,
    // Nouveaux champs pour la prévisualisation
    preview_rows: Vec<Vec<String>>,
    preview_header_row: Option<usize>,
    preview_first_data_row: Option<usize>,
    show_preview: bool,
    import_stage: String,
    // Quel résultat afficher dans l'onglet Calculs
    selected_result_view: String,
    // Onglet de calcul actif
    current_calc_step: crate::types::CalcStep,
    // Source de données sélectionnée pour la visualisation
    selected_viz_source: Option<DataFrame>,
    // Nettoyage de données
    cleaning_columns: Vec<bool>,
    cleaning_search: String,
    cleaning_show_selected_only: bool,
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
    // Série à tracer dans la visualisation d'agrégation
    agg_plot_column: String,
    // Type de graphe pour l'agrégation
    agg_chart_type: AggChartType,
    // Communication asynchrone
    data_sender: Sender<AsyncEvent>,
    data_receiver: Receiver<AsyncEvent>,
    // Comparaison multi-scénarios
    include_current_in_compare: bool,
    scenario_series_cache: HashMap<String, DataFrame>,
    // Panneau de droite: sélection de colonnes par scénario
    scenario_selected_cols: HashMap<usize, Vec<String>>,
    compare_combined_df: Option<DataFrame>,
    compare_dirty: bool,
    // Export
    export_format: ExportFormat,
    export_selection: String,
}

impl TTDProcessApp {
    fn export_dataframe_to_csv(df: &DataFrame, path: &str) -> anyhow::Result<()> {
        use std::fs::File;
        let mut file = File::create(path)?;
        let mut dfc = df.clone();
        polars::prelude::CsvWriter::new(&mut file)
            .include_header(true)
            .finish(&mut dfc)?;
        Ok(())
    }

    fn export_dataframe_to_xlsx(df: &DataFrame, path: &str) -> anyhow::Result<()> {
        use rust_xlsxwriter::{Workbook, Format, FormatBorder, ExcelDateTime};
        let mut workbook = Workbook::new();
        // Formats (builder methods consume self; chain them)
        let date_fmt = Format::new()
            .set_num_format("yyyy-mm-dd hh:mm:ss")
            .set_border(FormatBorder::Thin);
        let header_fmt = Format::new()
            .set_bold()
            .set_border(FormatBorder::Thin);
        let num_fmt = Format::new()
            .set_num_format("0.############")
            .set_border(FormatBorder::Thin);

        {
            let worksheet = workbook.add_worksheet();
            let cols = df.get_column_names();
            // Headers
            for (c, name) in cols.iter().enumerate() {
                worksheet.write_string_with_format(0u32, c as u16, *name, &header_fmt)?;
            }
            let height = df.height();
            // Determine types per column once
            let mut is_datetime: Vec<bool> = Vec::with_capacity(cols.len());
            let mut is_f64: Vec<bool> = Vec::with_capacity(cols.len());
            let mut is_i64: Vec<bool> = Vec::with_capacity(cols.len());
            for col_name in &cols {
                if let Ok(s) = df.column(col_name) {
                    is_datetime.push(matches!(s.dtype(), DataType::Datetime(_, _)));
                    is_f64.push(matches!(s.dtype(), DataType::Float64));
                    is_i64.push(matches!(s.dtype(), DataType::Int64));
                } else {
                    is_datetime.push(false);
                    is_f64.push(false);
                    is_i64.push(false);
                }
            }
            for r in 0..height {
                for (c, col_name) in cols.iter().enumerate() {
                    if let Ok(series) = df.column(col_name) {
                        // Datetime (assume microseconds since epoch)
                        if is_datetime[c] {
                            if let Ok(ts_col) = series.datetime() {
                                if let Some(ts) = ts_col.get(r) { // i64 microseconds
                                    // Convert to ExcelDateTime through chrono (avoid deprecated API)
                                    let secs = ts / 1_000_000;
                                    let nanos = ((ts % 1_000_000) as u32) * 1000; // micros -> nanos
                                    let dt = chrono::DateTime::<chrono::Utc>::from_timestamp(secs, nanos)
                                        .unwrap_or_else(|| chrono::DateTime::<chrono::Utc>::from_timestamp(0, 0).unwrap());
                                    let s = dt.format("%Y-%m-%d %H:%M:%S%.3f").to_string();
                                    let edt = ExcelDateTime::parse_from_str(&s)?;
                                    worksheet.write_datetime_with_format((r + 1) as u32, c as u16, &edt, &date_fmt)?;
                                    continue;
                                }
                            }
                            // Fallback empty
                            worksheet.write_string((r + 1) as u32, c as u16, "")?;
                        } else if is_f64[c] {
                            if let Ok(col) = series.f64() {
                                if let Some(v) = col.get(r) {
                                    worksheet.write_number_with_format((r + 1) as u32, c as u16, v, &num_fmt)?;
                                } else {
                                    worksheet.write_string((r + 1) as u32, c as u16, "")?;
                                }
                            }
                        } else if is_i64[c] {
                            if let Ok(col) = series.i64() {
                                if let Some(v) = col.get(r) {
                                    worksheet.write_number_with_format((r + 1) as u32, c as u16, v as f64, &num_fmt)?;
                                } else {
                                    worksheet.write_string((r + 1) as u32, c as u16, "")?;
                                }
                            }
                        } else {
                            // Other types as string
                            let s = series.get(r).map(|v| v.to_string()).unwrap_or_else(|_| "".to_string());
                            worksheet.write_string((r + 1) as u32, c as u16, s)?;
                        }
                    }
                }
            }
        }
        workbook.save(path)?;
        Ok(())
    }

    fn available_export_items(&self) -> Vec<(String, &DataFrame)> {
        let mut items: Vec<(String, &DataFrame)> = Vec::new();
        if let Some(ref df) = self.data { items.push(("Données brutes".to_string(), df)); }
        if let Some(ref df) = self.cleaned_data { items.push(("Données nettoyées".to_string(), df)); }
        if let Some(ref df) = self.results.tslope { items.push(("Tslope".to_string(), df)); }
        if let Some(ref df) = self.results.baseline { items.push(("Baseline".to_string(), df)); }
        if let Some(ref df) = self.results.delta_t { items.push(("Delta-T".to_string(), df)); }
        if let Some(ref df) = self.results.t600 { items.push(("T600".to_string(), df)); }
        if let Some(ref df) = self.results.tm { items.push(("Tm".to_string(), df)); }
        if let Some(ref df) = self.results.stm { items.push(("sTm".to_string(), df)); }
        if let Some(ref df) = self.results.tmi { items.push(("Tmi".to_string(), df)); }
        if let Some(ref df) = self.results.k { items.push(("K".to_string(), df)); }
        if let Some(ref df) = self.results.sap_flow { items.push(("Flux".to_string(), df)); }
        if let Some(ref df) = self.agg_result { items.push(("Agrégation".to_string(), df)); }
        if let Some(ref df) = self.selected_viz_source { items.push(("Source Visualisation".to_string(), df)); }
        if let Some(ref df) = self.compare_combined_df { items.push(("Comparaison Scénarios".to_string(), df)); }
        items
    }

    fn export_selected(&mut self) {
        let items = self.available_export_items();
        let (label, df) = if let Some((l, d)) = items.iter().find(|(l, _)| l == &self.export_selection) {
            (l.clone(), *d)
        } else if let Some((l, d)) = items.first() {
            (l.clone(), *d)
        } else {
            self.add_log(LogLevel::Warning, "Aucune donnée à exporter".to_string());
            return;
        };
        let ext = match self.export_format { ExportFormat::Csv => "csv", ExportFormat::Excel => "xlsx" };
        let default_name = format!("{}_{}.{}", label.replace(' ', "_"), chrono::Local::now().format("%Y%m%d_%H%M%S"), ext);
        if let Some(path) = rfd::FileDialog::new().set_file_name(&default_name).add_filter("Fichiers", &[ext]).save_file() {
            let path_str = path.display().to_string();
            let res = match self.export_format {
                ExportFormat::Csv => Self::export_dataframe_to_csv(df, &path_str),
                ExportFormat::Excel => Self::export_dataframe_to_xlsx(df, &path_str),
            };
            match res {
                Ok(_) => self.add_log(LogLevel::Success, format!("Exporté: {}", path_str)),
                Err(e) => self.add_log(LogLevel::Error, format!("Erreur export: {}", e)),
            }
        }
    }
    pub fn new(cc: &eframe::CreationContext<'_>) -> Self {
        let config = ProjectConfig::default();
        let pattern_str = config.pattern.iter()
            .map(|x| x.to_string())
            .collect::<Vec<_>>()
            .join(", ");
        
        // Installer des polices étendues (Windows) pour mieux rendre emojis et exposants
        Self::install_system_fonts(&cc.egui_ctx);
        Self::apply_theme(&cc.egui_ctx);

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
            has_background_task: false,
            progress_message: String::new(),
            progress_percent: 0.0,
            task_start: None,
            last_task_duration: None,
            env_vpd_par: None,
            env_file_path: String::new(),
            preview_rows: Vec::new(),
            preview_header_row: None,
            preview_first_data_row: None,
            show_preview: false,
            import_stage: "Brut".to_string(),
            selected_result_view: String::new(),
            current_calc_step: crate::types::CalcStep::Tslope,
            selected_viz_source: None,
            cleaning_columns: Vec::new(),
            cleaning_search: String::new(),
            cleaning_show_selected_only: false,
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
            agg_plot_column: "TOTAL".to_string(),
            agg_chart_type: AggChartType::Line,
            data_sender,
            data_receiver,
            include_current_in_compare: true,
            scenario_series_cache: HashMap::new(),
            scenario_selected_cols: HashMap::new(),
            compare_combined_df: None,
            compare_dirty: false,
            // Export
            export_format: ExportFormat::Csv,
            export_selection: String::new(),
        };
        
        // Message de bienvenue
        app.add_log(LogLevel::Success, "🌳 Bienvenue dans TTDProcess Rust !".to_string());
        app.add_log(LogLevel::Info, "Cliquez sur '📁 Ouvrir' pour charger un fichier Excel".to_string());
        
        // Charger les scénarios sauvegardés
        app.load_scenarios_from_disk();
        // Export par défaut
        app.export_selection = "Données brutes".to_string();
        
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

    fn apply_theme(ctx: &egui::Context) {
        let mut style = (*ctx.style()).clone();
        style.visuals = egui::Visuals::dark();
        // Rounding
        style.visuals.window_rounding = egui::Rounding::same(8.0);
        style.visuals.menu_rounding = egui::Rounding::same(8.0);
        style.visuals.widgets.inactive.rounding = egui::Rounding::same(6.0);
        style.visuals.widgets.hovered.rounding = egui::Rounding::same(6.0);
        style.visuals.widgets.active.rounding = egui::Rounding::same(6.0);
        // Colors
        let bg_panel = egui::Color32::from_rgb(28, 30, 34);
        let bg_window = egui::Color32::from_rgb(34, 36, 42);
        let accent = egui::Color32::from_rgb(0, 184, 148);
        style.visuals.panel_fill = bg_panel;
        style.visuals.window_fill = bg_window;
        style.visuals.selection.bg_fill = accent;
        style.visuals.selection.stroke = egui::Stroke { width: 1.0, color: egui::Color32::WHITE };
        style.visuals.hyperlink_color = accent;
        // Make text readable on selected/active backgrounds
        style.visuals.widgets.active.fg_stroke.color = egui::Color32::WHITE;
        style.visuals.widgets.hovered.fg_stroke.color = egui::Color32::WHITE;
        // Spacing
        style.spacing.item_spacing = egui::vec2(8.0, 6.0);
        style.spacing.button_padding = egui::vec2(10.0, 6.0);
        style.spacing.window_margin = egui::Margin::symmetric(12.0, 12.0);
        style.spacing.menu_margin = egui::Margin::symmetric(8.0, 6.0);
        style.spacing.indent = 14.0;
        ctx.set_style(style);
    }

    /// Calcule des agrégations (somme, moyenne, etc.) des flux selon une période prédéfinie
    /// ou une fenêtre personnalisée en heures.
    fn compute_aggregation(
        sap_flow: &DataFrame,
        period: Option<crate::types::AggregationPeriod>,
        custom_hours: i64,
        operation: crate::types::AggregationOperation,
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
                // Polars datetime peut être en nanos (10^-9 s) ou micros (10^-6 s)
                // Vérifier l'ordre de grandeur: si > 10^9, c'est en nanos
                let delta_raw = b - a;
                let dh = if delta_raw > 1_000_000_000 {
                    // Nanos → heures
                    delta_raw as f64 / 1_000_000_000.0 / 3600.0
                } else {
                    // Micros → heures
                    delta_raw as f64 / 1_000_000.0 / 3600.0
                };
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

        // Accumuler statistiques par clé et par colonne
        #[derive(Clone, Copy, Debug)]
        struct AggStats {
            sum: f64,
            count: usize,
            min: f64,
            max: f64,
        }

        let mut groups: HashMap<String, HashMap<String, AggStats>> = HashMap::new();
        for (row_idx, key) in keys.iter().enumerate() {
            let entry = groups.entry(key.clone()).or_insert_with(HashMap::new);
            for col in &value_cols {
                if let Ok(series) = sap_flow.column(col) {
                    if let Ok(vals) = series.f64() {
                        if let Some(v) = vals.get(row_idx) {
                            if v.is_finite() {
                                let stats = entry.entry(col.clone()).or_insert(AggStats {
                                    sum: 0.0,
                                    count: 0,
                                    min: f64::INFINITY,
                                    max: f64::NEG_INFINITY,
                                });
                                stats.sum += v;
                                stats.count += 1;
                                if v < stats.min {
                                    stats.min = v;
                                }
                                if v > stats.max {
                                    stats.max = v;
                                }
                            }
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
                let value = groups
                    .get(k)
                    .and_then(|m| m.get(col))
                    .map(|stats| match operation {
                        crate::types::AggregationOperation::Mean => {
                            if stats.count > 0 {
                                stats.sum / stats.count as f64
                            } else {
                                0.0
                            }
                        }
                        crate::types::AggregationOperation::Sum => stats.sum,
                        crate::types::AggregationOperation::Min => {
                            if stats.count > 0 {
                                stats.min
                            } else {
                                0.0
                            }
                        }
                        crate::types::AggregationOperation::Max => {
                            if stats.count > 0 {
                                stats.max
                            } else {
                                0.0
                            }
                        }
                    })
                    .unwrap_or(0.0);
                accum.push(value);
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
    
    fn reset_from_step(&mut self, step: crate::types::CalcStep) {
        match step {
            crate::types::CalcStep::Tslope => {
                self.results = CalculationResults::default();
            }
            crate::types::CalcStep::Baseline => {
                self.results.baseline = None;
                self.results.delta_t = None;
                self.results.t600 = None;
                self.results.tm = None;
                self.results.stm = None;
                self.results.tmi = None;
                self.results.k = None;
                self.results.sap_flow = None;
            }
            crate::types::CalcStep::DeltaT => {
                self.results.delta_t = None;
                self.results.t600 = None;
                self.results.tm = None;
                self.results.stm = None;
                self.results.tmi = None;
                self.results.k = None;
                self.results.sap_flow = None;
            }
            crate::types::CalcStep::T600 => {
                self.results.t600 = None;
                self.results.tm = None;
                self.results.stm = None;
                self.results.tmi = None;
                self.results.k = None;
                self.results.sap_flow = None;
            }
            crate::types::CalcStep::Tm => {
                self.results.tm = None;
                self.results.stm = None;
                self.results.tmi = None;
                self.results.k = None;
                self.results.sap_flow = None;
            }
            crate::types::CalcStep::STm => {
                self.results.stm = None;
                self.results.tmi = None;
                self.results.k = None;
                self.results.sap_flow = None;
            }
            crate::types::CalcStep::Tmi => {
                self.results.tmi = None;
                self.results.k = None;
                self.results.sap_flow = None;
            }
            crate::types::CalcStep::K => {
                self.results.k = None;
                self.results.sap_flow = None;
            }
            crate::types::CalcStep::SapFlow => {
                self.results.sap_flow = None;
            }
        }
        self.add_log(LogLevel::Info, format!("Résultats réinitialisés à partir de {:?}", step));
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
            
            // Appliquer la méthode de nettoyage (implémentations classiques + IA légère)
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
                CleaningMethod::IsolationForest => {
                    // Implémentation légère type Isolation Forest (univariée)
                    let trees = 100usize;
                    for col_name in &cols_to_clean {
                        if let Ok(col) = cleaned.column(col_name) {
                            if let Ok(values) = col.f64() {
                                let vals: Vec<Option<f64>> = values.into_iter().collect();
                                let n = vals.len();
                                let present: Vec<f64> = vals.iter().filter_map(|v| *v).collect();
                                if present.len() < 8 { continue; }
                                let mut rng = StdRng::from_entropy();
                                let mut scores = vec![0.0f64; n];
                                for _ in 0..trees {
                                    // Tirer deux points pour définir un intervalle aléatoire
                                    let ia = rng.gen_range(0..present.len());
                                    let ib = rng.gen_range(0..present.len());
                                    let a = present[ia];
                                    let b = present[ib];
                                    let (lo, hi) = if a <= b { (a, b) } else { (b, a) };
                                    // Renforcer l'effet en réduisant parfois l'intervalle
                                    let shrink = rng.gen::<f64>() * 0.3; // jusqu'à 30% de rétrécissement
                                    let mid = (lo + hi) * 0.5;
                                    let half = (hi - lo) * 0.5 * (1.0 - shrink);
                                    let (lo2, hi2) = (mid - half, mid + half);
                                    for (i, v) in vals.iter().enumerate() {
                                        if let Some(x) = v {
                                            if *x < lo2 || *x > hi2 { scores[i] += 1.0; }
                                        }
                                    }
                                }
                                // Normaliser les scores et calculer seuil (p95)
                                for s in &mut scores { *s /= trees as f64; }
                                let mut present_scores: Vec<f64> = vals.iter().zip(scores.iter())
                                    .filter_map(|(v, s)| v.map(|_| *s))
                                    .collect();
                                present_scores.sort_by(|a, b| a.partial_cmp(b).unwrap());
                                let idx = ((present_scores.len() as f64 - 1.0) * 0.95).round() as usize;
                                let thr = present_scores[idx];
                                let new_col: Vec<Option<f64>> = vals.into_iter().zip(scores.into_iter())
                                    .map(|(v, s)| match v { Some(_) if s > thr => None, _ => v })
                                    .collect();
                                let s_new = Series::new(col_name, new_col);
                                let _ = cleaned.with_column(s_new);
                            }
                        }
                    }
                    self.add_log(LogLevel::Success, format!("Isolation Forest (léger) appliqué sur {} colonnes", cols_to_clean.len()));
                }
                CleaningMethod::LSTM => {
                    // Approche temporelle simple: rolling z-score (fenêtre 25) et suppression |z|>3
                    let win = 25usize;
                    for col_name in &cols_to_clean {
                        if let Ok(col) = cleaned.column(col_name) {
                            if let Ok(values) = col.f64() {
                                let vals: Vec<Option<f64>> = values.into_iter().collect();
                                let mut new_col: Vec<Option<f64>> = Vec::with_capacity(vals.len());
                                for i in 0..vals.len() {
                                    if let Some(x) = vals[i] {
                                        let start = i.saturating_sub(win);
                                        let window: Vec<f64> = vals[start..i].iter().filter_map(|v| *v).collect();
                                        if window.len() >= 5 {
                                            let mean = window.iter().copied().sum::<f64>() / window.len() as f64;
                                            let var = window.iter().map(|v| (v - mean).powi(2)).sum::<f64>() / window.len() as f64;
                                            let std = var.sqrt().max(1e-9);
                                            let z = (x - mean) / std;
                                            if z.abs() > 3.0 { new_col.push(None); } else { new_col.push(Some(x)); }
                                        } else {
                                            new_col.push(Some(x));
                                        }
                                    } else { new_col.push(None); }
                                }
                                let s_new = Series::new(col_name, new_col);
                                let _ = cleaned.with_column(s_new);
                            }
                        }
                    }
                    self.add_log(LogLevel::Success, format!("Rolling z-score (type LSTM) appliqué sur {} colonnes", cols_to_clean.len()));
                }
                CleaningMethod::AutoEncoder => {
                    // Reconstruction par moyenne mobile exponentielle (EMA) et seuil via MAD
                    let alpha = 0.2f64;
                    for col_name in &cols_to_clean {
                        if let Ok(col) = cleaned.column(col_name) {
                            if let Ok(values) = col.f64() {
                                let vals: Vec<Option<f64>> = values.into_iter().collect();
                                let mut ema = None::<f64>;
                                let mut residuals: Vec<f64> = Vec::with_capacity(vals.len());
                                for v in &vals {
                                    if let Some(x) = v {
                                        ema = Some(match ema { Some(e) => alpha * x + (1.0 - alpha) * e, None => *x });
                                        residuals.push((x - ema.unwrap()).abs());
                                    }
                                }
                                if residuals.is_empty() { continue; }
                                // MAD threshold
                                let mut res_sorted = residuals.clone();
                                res_sorted.sort_by(|a, b| a.partial_cmp(b).unwrap());
                                let med = res_sorted[res_sorted.len() / 2];
                                let mut devs: Vec<f64> = residuals.into_iter().map(|r| (r - med).abs()).collect();
                                devs.sort_by(|a, b| a.partial_cmp(b).unwrap());
                                let mad = devs[devs.len() / 2] * 1.4826; // approx sigma
                                let thr = med + 3.0 * mad.max(1e-9);
                                // Apply
                                ema = None;
                                let mut new_col: Vec<Option<f64>> = Vec::with_capacity(vals.len());
                                for v in vals {
                                    if let Some(x) = v {
                                        ema = Some(match ema { Some(e) => alpha * x + (1.0 - alpha) * e, None => x });
                                        let res = (x - ema.unwrap()).abs();
                                        if res > thr { new_col.push(None); } else { new_col.push(Some(x)); }
                                    } else { new_col.push(None); }
                                }
                                let s_new = Series::new(col_name, new_col);
                                let _ = cleaned.with_column(s_new);
                            }
                        }
                    }
                    self.add_log(LogLevel::Success, format!("AutoEncoder (EMA+MAD) appliqué sur {} colonnes", cols_to_clean.len()));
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
                _ => {
                    self.add_log(LogLevel::Warning, format!("Méthode {:?} pas encore implémentée", self.cleaning_method));
                    return;
                }
            }
            
            self.cleaned_data = Some(cleaned);
            self.add_log(LogLevel::Success, "Nettoyage terminé ! Voir les graphiques ci-dessous.".to_string());
        }
    }

    
    fn get_scenario_df(&mut self, idx: usize) -> Option<(String, DataFrame)> {
        if idx == usize::MAX {
            // Scénario courant: utiliser sap_flow si présent, sinon source viz sélectionnée
            if let Some(ref sap) = self.results.sap_flow { return Some(("Actuel".to_string(), sap.clone())); }
            if let Some(ref df) = self.selected_viz_source { return Some(("Actuel".to_string(), df.clone())); }
            return None;
        }
        if idx >= self.scenarios.len() { return None; }
        let sc = &self.scenarios[idx];
        if let Some(ref path) = sc.sap_flow_path {
            if let Some(df) = self.scenario_series_cache.get(path).cloned() {
                return Some((sc.name.clone(), df));
            }
            if let Ok(file) = fs::File::open(path) {
                if let Ok(mut df) = polars::prelude::CsvReader::new(file).finish() {
                    // TIMESTAMP en Datetime(us)
                    if let Ok(col) = df.column("TIMESTAMP") {
                        if col.dtype() == &DataType::Int64 {
                            if let Ok(ts_cast) = col.cast(&DataType::Datetime(TimeUnit::Microseconds, None)) { let _ = df.with_column(ts_cast); }
                        }
                    }
                    self.scenario_series_cache.insert(path.clone(), df.clone());
                    return Some((sc.name.clone(), df));
                }
            }
        }
        None
    }

    fn list_numeric_columns(df: &DataFrame) -> Vec<String> {
        df.get_columns()
            .iter()
            .filter(|c| c.name() != "TIMESTAMP" && c.dtype() == &DataType::Float64)
            .map(|c| c.name().to_string())
            .collect()
    }

    fn refresh_compare_df(&mut self) {
        // Rassembler toutes les colonnes sélectionnées par scénario
        let mut sources: Vec<(String, DataFrame, Vec<String>)> = Vec::new();

        // Scénario courant: n'inclure que si des colonnes ont été sélectionnées
        if self.include_current_in_compare {
            if let Some((_name, df)) = self.get_scenario_df(usize::MAX) {
                if let Some(cols) = self.scenario_selected_cols.get(&usize::MAX) {
                    if !cols.is_empty() {
                        sources.push(("Actuel".to_string(), df, cols.clone()));
                    }
                }
            }
        }

        // Scénarios sauvegardés
        let total_scenarios = self.scenarios.len();
        for idx in 0..total_scenarios {
            if let Some((name, df)) = self.get_scenario_df(idx) {
                if let Some(cols) = self.scenario_selected_cols.get(&idx) {
                    if !cols.is_empty() {
                        sources.push((name, df, cols.clone()));
                    }
                }
            }
        }

        if sources.is_empty() {
            self.compare_combined_df = None;
            return;
        }

        // Union des timestamps (accepte Datetime ou Int64)
        let mut all_ts: Vec<i64> = Vec::new();
        for (_name, df, _cols) in &sources {
            if let Ok(col) = df.column("TIMESTAMP") {
                match col.dtype() {
                    DataType::Datetime(_, _) => {
                        if let Ok(ts) = col.datetime() {
                            for v in ts.into_iter().flatten() { all_ts.push(v); }
                        }
                    }
                    DataType::Int64 => {
                        if let Ok(ts) = col.i64() {
                            for v in ts.into_iter().flatten() { all_ts.push(v); }
                        }
                    }
                    _ => { /* ignorer autres types */ }
                }
            }
        }
        all_ts.sort(); all_ts.dedup();
        if all_ts.is_empty() { self.compare_combined_df = None; return; }

        let ts_series = Series::new("TIMESTAMP", all_ts.clone())
            .cast(&DataType::Datetime(TimeUnit::Microseconds, None)).ok();
        if ts_series.is_none() { self.compare_combined_df = None; return; }
        let base = DataFrame::new(vec![ts_series.unwrap()]).ok();
        if base.is_none() { self.compare_combined_df = None; return; }
        let mut base_df = base.unwrap();

        // Ajouter colonnes sélectionnées de chaque source (outer join sur TIMESTAMP)
        for (sc_name, df, cols) in sources {
            // Construire un df réduit avec TIMESTAMP et chaque colonne
            for col in cols {
                if df.get_column_names().iter().any(|c| *c == col) {
                    let sub = df.select(["TIMESTAMP", &col]).ok();
                    if let Some(mut subdf) = sub {
                        let new_name = format!("{}::{}", sc_name, col);
                        let _ = subdf.rename(&col, &new_name);
                        // Assurer que TIMESTAMP est en Datetime(Microseconds) pour le join
                        if let Ok(tsc) = subdf.column("TIMESTAMP") {
                            if tsc.dtype() != &DataType::Datetime(TimeUnit::Microseconds, None) {
                                if let Ok(casted) = tsc.cast(&DataType::Datetime(TimeUnit::Microseconds, None)) {
                                    let _ = subdf.with_column(casted);
                                }
                            }
                        }
                        if let Ok(joined) = base_df.join(&subdf, ["TIMESTAMP"], ["TIMESTAMP"], polars::prelude::JoinArgs::new(JoinType::Left)) {
                            base_df = joined;
                        }
                    }
                }
            }
        }

        self.compare_combined_df = Some(base_df);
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
        
        // Exporter sap_flow pour visualisation multi-scénarios
        if let Some(ref sap) = self.results.sap_flow {
            let csv_path = format!("scenarios/{}_sap_flow.csv", scenario.id);
            if let Err(e) = crate::data_loader::export_to_csv(sap, &csv_path) {
                self.add_log(LogLevel::Error, format!("Erreur export sap_flow CSV: {}", e));
            } else {
                scenario.sap_flow_path = Some(csv_path);
            }
        }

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
            // Lignes à ignorer entre l'en-tête et la première ligne de données
            self.import_options.skip_between = first_data.saturating_sub(header + 1);
            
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
            self.import_options.skip_between,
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
            let table_max_h = if title == "Données brutes" { 600.0 } else { 400.0 };
            egui::ScrollArea::both().max_height(table_max_h).show(ui, |ui| {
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
                                    // 1) Colonne Datetime -> format humain
                                    if let Ok(tsc) = col.datetime() {
                                        if let Some(ts) = tsc.get(row_idx) {
                                            let secs = ts / 1_000_000;
                                            let nanos = ((ts % 1_000_000) as u32) * 1000;
                                            if let Some(dt) = chrono::DateTime::<chrono::Utc>::from_timestamp(secs, nanos) {
                                                ui.label(dt.format("%Y-%m-%d %H:%M:%S").to_string());
                                            } else { ui.label("-"); }
                                        } else { ui.label("-"); }
                                        return;
                                    }

                                    // 2) Int64 qui ressemble à epoch en microsecondes -> format humain
                                    if col.dtype() == &polars::prelude::DataType::Int64 {
                                        if let Ok(ch) = col.i64() {
                                            if let Some(v) = ch.get(row_idx) {
                                                if v.abs() >= 1_000_000_000_000 { // heuristique µs
                                                    let secs = v / 1_000_000;
                                                    let nanos = ((v % 1_000_000) as u32) * 1000;
                                                    if let Some(dt) = chrono::DateTime::<chrono::Utc>::from_timestamp(secs, nanos) {
                                                        ui.label(dt.format("%Y-%m-%d %H:%M:%S").to_string());
                                                    } else { ui.label(format!("{}", v)); }
                                                    return;
                                                }
                                            }
                                        }
                                    }

                                    // 3) Autres types -> rendu texte limité
                                    if let Ok(value) = col.get(row_idx) {
                                        let text = format!("{}", value);
                                        if text.len() > 50 { ui.label(format!("{}...", &text[..50])); } else { ui.label(text); }
                                    } else { ui.label("-"); }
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
                    self.has_background_task = false;
                    if let Some(start) = self.task_start.take() { self.last_task_duration = Some(start.elapsed()); }
                    self.progress_message.clear();
                    self.add_log(LogLevel::Success, "Prévisualisation chargée (thread)".to_string());
                }
                AsyncEvent::DataLoadedAt(stage, df, cols) => {
                    let stage_up = stage.to_lowercase();
                    self.available_columns = cols.clone();
                    self.selected_columns = vec![false; cols.len()];
                    match stage_up.as_str() {
                        "brut" => { self.data = Some(df.clone()); self.selected_result_view = String::new(); }
                        "tslope" => { self.results.tslope = Some(df.clone()); self.selected_result_view = "Tslope".to_string(); }
                        "baseline" => { self.results.baseline = Some(df.clone()); self.selected_result_view = "Baseline".to_string(); }
                        "delta t" | "delta_t" | "deltat" => { self.results.delta_t = Some(df.clone()); self.selected_result_view = "Delta-T".to_string(); }
                        "t600" => { self.results.t600 = Some(df.clone()); self.selected_result_view = "T600".to_string(); }
                        "tm" => { self.results.tm = Some(df.clone()); self.selected_result_view = "Tm".to_string(); }
                        "stm" | "sTm" => { self.results.stm = Some(df.clone()); self.selected_result_view = "sTm".to_string(); }
                        "tmi" => { self.results.tmi = Some(df.clone()); self.selected_result_view = "Tmi".to_string(); }
                        "k" => { self.results.k = Some(df.clone()); self.selected_result_view = "K".to_string(); }
                        "sapflow" | "sap_flow" | "sap flow" => { self.results.sap_flow = Some(df.clone()); self.selected_result_view = "SapFlow".to_string(); }
                        _ => { self.data = Some(df.clone()); }
                    }
                    self.selected_viz_source = Some(df.clone());
                    self.show_preview = false;
                    self.preview_rows.clear();
                    self.preview_header_row = None;
                    self.preview_first_data_row = None;
                    self.is_loading = false;
                    self.has_background_task = false;
                    if let Some(start) = self.task_start.take() { self.last_task_duration = Some(start.elapsed()); }
                    self.progress_message.clear();
                    self.progress_percent = 1.0;
                    self.add_log(LogLevel::Success, format!("Données '{}' chargées (thread)", stage));
                }
                AsyncEvent::Error(msg) => {
                    self.is_loading = false;
                    self.has_background_task = false;
                    if let Some(start) = self.task_start.take() { self.last_task_duration = Some(start.elapsed()); }
                    self.progress_message.clear();
                    self.progress_percent = 0.0;
                    self.add_log(LogLevel::Error, msg);
                }
                AsyncEvent::Log(level, msg) => {
                    self.add_log(level, msg);
                }
                AsyncEvent::ProgressPct(p, msg) => {
                    self.progress_percent = p.max(0.0).min(1.0);
                    self.progress_message = msg;
                }
                AsyncEvent::TslopeDone(df) => {
                    self.results.tslope = Some(df);
                    self.selected_result_view = "Tslope".to_string();
                    self.is_loading = false;
                    self.has_background_task = false;
                    if let Some(start) = self.task_start.take() { self.last_task_duration = Some(start.elapsed()); }
                    self.progress_message.clear();
                    self.add_log(LogLevel::Success, "Tslope calculé (thread)".to_string());
                }
                AsyncEvent::BaselineDone(df) => {
                    self.results.baseline = Some(df);
                    self.selected_result_view = "Baseline".to_string();
                    self.is_loading = false;
                    self.has_background_task = false;
                    if let Some(start) = self.task_start.take() { self.last_task_duration = Some(start.elapsed()); }
                    self.progress_message.clear();
                    self.add_log(LogLevel::Success, "Baseline calculée (thread)".to_string());
                }
                AsyncEvent::DeltaTDone(df) => {
                    self.results.delta_t = Some(df);
                    self.selected_result_view = "Delta-T".to_string();
                    self.is_loading = false;
                    self.has_background_task = false;
                    if let Some(start) = self.task_start.take() { self.last_task_duration = Some(start.elapsed()); }
                    self.progress_message.clear();
                    self.add_log(LogLevel::Success, "Delta-T calculé (thread)".to_string());
                }
                AsyncEvent::T600Done(df) => {
                    self.results.t600 = Some(df);
                    self.selected_result_view = "T600".to_string();
                    self.is_loading = false;
                    self.has_background_task = false;
                    if let Some(start) = self.task_start.take() { self.last_task_duration = Some(start.elapsed()); }
                    self.progress_message.clear();
                    self.add_log(LogLevel::Success, "T600 calculé (thread)".to_string());
                }
                AsyncEvent::TmDone(df) => {
                    self.results.tm = Some(df);
                    self.selected_result_view = "Tm".to_string();
                    self.is_loading = false;
                    self.has_background_task = false;
                    if let Some(start) = self.task_start.take() { self.last_task_duration = Some(start.elapsed()); }
                    self.progress_message.clear();
                    self.add_log(LogLevel::Success, "Tm calculé (thread)".to_string());
                }
                AsyncEvent::STmDone(df) => {
                    self.results.stm = Some(df);
                    self.selected_result_view = "sTm".to_string();
                    self.is_loading = false;
                    self.has_background_task = false;
                    if let Some(start) = self.task_start.take() { self.last_task_duration = Some(start.elapsed()); }
                    self.progress_message.clear();
                    self.add_log(LogLevel::Success, "sTm calculé (thread)".to_string());
                }
                AsyncEvent::TmiDone(df) => {
                    self.results.tmi = Some(df);
                    self.selected_result_view = "Tmi".to_string();
                    self.is_loading = false;
                    self.has_background_task = false;
                    if let Some(start) = self.task_start.take() { self.last_task_duration = Some(start.elapsed()); }
                    self.progress_message.clear();
                    self.add_log(LogLevel::Success, "Tmi calculé (thread)".to_string());
                }
                AsyncEvent::KDone(df) => {
                    self.results.k = Some(df);
                    self.selected_result_view = "K".to_string();
                    self.is_loading = false;
                    self.has_background_task = false;
                    if let Some(start) = self.task_start.take() { self.last_task_duration = Some(start.elapsed()); }
                    self.progress_message.clear();
                    self.add_log(LogLevel::Success, "K calculé (thread)".to_string());
                }
                AsyncEvent::SapFlowDone(df) => {
                    self.results.sap_flow = Some(df);
                    self.selected_result_view = "SapFlow".to_string();
                    self.is_loading = false;
                    self.has_background_task = false;
                    if let Some(start) = self.task_start.take() { self.last_task_duration = Some(start.elapsed()); }
                    self.progress_message.clear();
                    self.add_log(LogLevel::Success, "Flux de sève calculé (thread)".to_string());
                }
                AsyncEvent::AllCalculationsDone(results) => {
                    self.results = results;
                    self.is_loading = false;
                    self.has_background_task = false;
                    if let Some(start) = self.task_start.take() { self.last_task_duration = Some(start.elapsed()); }
                    self.progress_message.clear();
                    self.add_log(LogLevel::Success, "Tous les calculs terminés".to_string());
                }
            }
        }

        if self.has_background_task && self.task_start.is_some() {
            ctx.request_repaint();
        }

        egui::TopBottomPanel::top("top_panel").show(ctx, |ui| {
            egui::menu::bar(ui, |ui| {
                ui.heading("🌿 TTDProcess - Analyse de Flux de Sève");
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
                ui.separator();
                // Barre d'export intégrée au menu supérieur
                ui.horizontal(|ui| {
                    ui.label("Exporter:");
                    // Sélection dataset (labels possédés)
                    let labels: Vec<String> = {
                        let items = self.available_export_items();
                        items.into_iter().map(|(l, _)| l).collect()
                    };
                    if !labels.is_empty() && !labels.iter().any(|l| l == &self.export_selection) {
                        self.export_selection = labels[0].clone();
                    }
                    egui::ComboBox::from_id_source("export_dataset_top")
                        .selected_text(if self.export_selection.is_empty() { "(aucune donnée)".to_string() } else { self.export_selection.clone() })
                        .show_ui(ui, |ui| {
                            for lab in &labels {
                                ui.selectable_value(&mut self.export_selection, lab.clone(), lab);
                            }
                        });
                    // Format
                    egui::ComboBox::from_id_source("export_format_top")
                        .selected_text(match self.export_format { ExportFormat::Csv => "CSV", ExportFormat::Excel => "Excel" })
                        .show_ui(ui, |ui| {
                            ui.selectable_value(&mut self.export_format, ExportFormat::Csv, "CSV");
                            ui.selectable_value(&mut self.export_format, ExportFormat::Excel, "Excel");
                        });
                    // Bouton
                    let can_export = !labels.is_empty();
                    ui.add_enabled_ui(can_export, |ui| {
                        if ui.button("💾 Exporter").clicked() {
                            self.export_selected();
                        }
                    });
                });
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
            ui.selectable_value(&mut self.current_tab, AppTab::Documentation, "📖 Documentation");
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
                            ui.add_space(6.0);
                            ui.horizontal(|ui| {
                                ui.label("Importer en tant que:");
                                egui::ComboBox::from_id_source("import_stage_select")
                                    .selected_text(self.import_stage.clone())
                                    .show_ui(ui, |ui| {
                                        ui.selectable_value(&mut self.import_stage, "Brut".to_string(), "Brut");
                                        ui.selectable_value(&mut self.import_stage, "Tslope".to_string(), "Tslope");
                                        ui.selectable_value(&mut self.import_stage, "Baseline".to_string(), "Baseline");
                                        ui.selectable_value(&mut self.import_stage, "Delta T".to_string(), "Delta T");
                                        ui.selectable_value(&mut self.import_stage, "T600".to_string(), "T600");
                                        ui.selectable_value(&mut self.import_stage, "Tm".to_string(), "Tm");
                                        ui.selectable_value(&mut self.import_stage, "sTm".to_string(), "sTm");
                                        ui.selectable_value(&mut self.import_stage, "Tmi".to_string(), "Tmi");
                                        ui.selectable_value(&mut self.import_stage, "K".to_string(), "K");
                                        ui.selectable_value(&mut self.import_stage, "SapFlow".to_string(), "SapFlow");
                                    });
                            });
                            
                            ui.add_space(5.0);
                            ui.label("💡 Le pattern définit les intervalles de temps entre les mesures (en secondes)");
                        });
                        
                        ui.add_space(10.0);

                        if self.has_background_task {
                            ui.horizontal(|ui| {
                                ui.spinner();
                                let msg = if self.progress_message.is_empty() { "Calcul en cours...".to_string() } else { self.progress_message.clone() };
                                ui.label(msg);
                                let d = if let Some(start) = self.task_start { start.elapsed() } else { self.last_task_duration.unwrap_or_else(|| std::time::Duration::from_secs(0)) };
                                let h = d.as_secs() / 3600; let m = (d.as_secs() % 3600) / 60; let s = d.as_secs() % 60;
                                ui.label(format!("⏱ {:02}:{:02}:{:02}", h, m, s));
                            });
                            ui.add(egui::ProgressBar::new(self.progress_percent.clamp(0.0, 1.0)).show_percentage().text(self.progress_message.clone()));
                            ui.add_space(10.0);
                        } else if let Some(d) = self.last_task_duration {
                            let h = d.as_secs() / 3600; let m = (d.as_secs() % 3600) / 60; let s = d.as_secs() % 60;
                            ui.label(format!("⏱ Dernier calcul: {:02}:{:02}:{:02}", h, m, s));
                            ui.add_space(10.0);
                        }

                        ui.horizontal(|ui| {
                            if ui.button("♻ Réinitialiser l'étape").clicked() {
                                let step = self.current_calc_step.clone();
                                self.reset_from_step(step);
                            }
                            if ui.button("🗑 Réinitialiser tout").clicked() {
                                self.reset_all_results();
                            }
                        });
                        ui.add_space(6.0);
                        
                        ui.group(|ui| {
                            ui.heading("📁 Source");
                            ui.separator();
                            ui.horizontal(|ui| {
                                // Colonne gauche: chemin + sélection de feuille
                                ui.vertical(|ui| {
                                    if self.import_options.file_path.is_empty() {
                                        ui.colored_label(egui::Color32::from_rgb(255, 193, 7), "Aucun fichier sélectionné (utilisez '📁 Ouvrir' en haut)");
                                    } else {
                                        ui.label(&self.import_options.file_path);
                                        if !self.available_sheets.is_empty() {
                                            ui.add_space(4.0);
                                            ui.horizontal(|ui| {
                                                ui.label("Feuille:");
                                                let current = self.available_sheets.get(self.selected_sheet_idx).cloned().unwrap_or_default();
                                                egui::ComboBox::from_id_source("sheet_select")
                                                    .selected_text(current)
                                                    .show_ui(ui, |ui| {
                                                        for (i, s) in self.available_sheets.iter().enumerate() {
                                                            ui.selectable_value(&mut self.selected_sheet_idx, i, s);
                                                        }
                                                    });
                                                ui.label(format!("({} feuilles)", self.available_sheets.len()));
                                            });
                                        }
                                    }
                                });
                                // Colonne droite: actions, alignées en haut et à droite
                                ui.with_layout(egui::Layout::right_to_left(egui::Align::TOP), |ui| {
                                    if ui.button("🔄 Réinitialiser").clicked() {
                                        self.preview_header_row = None;
                                        self.preview_first_data_row = None;
                                        self.show_preview = false;
                                    }
                                    if ui.button("👁 Prévisualiser 15 lignes").clicked() {
                                        if self.import_options.file_path.is_empty() {
                                            self.add_log(LogLevel::Warning, "Sélectionnez d'abord un fichier".to_string());
                                        } else {
                                            // Indicateurs de chargement
                                            self.is_loading = true;
                                            self.has_background_task = true;
                                            self.task_start = Some(Instant::now());
                                            self.progress_message = "Chargement de l'aperçu...".to_string();
                                            let sender = self.data_sender.clone();
                                            let file_path = self.import_options.file_path.clone();
                                            let sheet = if !self.available_sheets.is_empty() {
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
                                });
                            });
                        });

                        ui.add_space(10.0);
                    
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
                            // Indicateurs de chargement
                            self.is_loading = true;
                            self.has_background_task = true;
                            self.task_start = Some(Instant::now());
                            self.progress_message = "Chargement des données...".to_string();
                            self.progress_percent = 0.0;
                            let sender = self.data_sender.clone();
                            let file_path = self.import_options.file_path.clone();
                            let header_row = self.import_options.header_row;
                            let skip_before = self.import_options.skip_before;
                            let skip_between = self.import_options.skip_between;
                            let skip_after = self.import_options.skip_after;
                            let sheet = if self.selected_sheet_idx < self.available_sheets.len() {
                                Some(self.available_sheets[self.selected_sheet_idx].clone())
                            } else { None };
                            let auto_correct = self.config.auto_correct;
                            let pattern = self.config.pattern.clone();
                            let stage = self.import_stage.clone();

                            thread::spawn(move || {
                                let log = |lvl: LogLevel, msg: String| {
                                    let _ = sender.send(AsyncEvent::Log(lvl, msg));
                                };

                                let mut df_res = data_loader::load_excel_file(
                                    &file_path,
                                    sheet.as_deref(),
                                    header_row,
                                    skip_before,
                                    skip_between,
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
                                        if auto_correct && stage.to_lowercase() == "brut" {
                                            let _ = sender.send(AsyncEvent::ProgressPct(0.05, "Validation du pattern...".to_string()));
                                            match crate::timestamp_utils::check_timestamp_pattern(&df, &pattern) {
                                                Ok(validation) => {
                                                    if !validation.is_valid {
                                                        log(LogLevel::Warning, format!("Pattern invalide: {} anomalies", validation.anomalies_count));
                                                        // Correction parallèle avec progression
                                                        let _ = sender.send(AsyncEvent::ProgressPct(0.10, "Correction: préparation...".to_string()));
                                                        use polars::prelude::*;
                                                        use rayon::prelude::*;
                                                        // Récupérer TIMESTAMP (i64 micros)
                                                        let ts_col = df.column("TIMESTAMP").map_err(|e| anyhow::anyhow!(e.to_string())).unwrap();
                                                        let ts_vals: Vec<i64> = match ts_col.dtype() {
                                                            DataType::Datetime(_, _) => ts_col.datetime().unwrap().into_iter().flatten().collect(),
                                                            DataType::Int64 => ts_col.i64().unwrap().into_iter().flatten().collect(),
                                                            _ => { let _ = sender.send(AsyncEvent::Error("Type TIMESTAMP non supporté".to_string())); return; }
                                                        };
                                                        if ts_vals.len() < 2 { let _ = sender.send(AsyncEvent::ProgressPct(1.0, "Correction inutile".to_string())); }
                                                        let first = *ts_vals.first().unwrap();
                                                        let last = *ts_vals.last().unwrap();
                                                        if last <= first { let _ = sender.send(AsyncEvent::ProgressPct(1.0, "Aucune extension temporelle".to_string())); }
                                                        // Estimation nombre de pas
                                                        let mut estimate: usize = 1;
                                                        let mut t = first;
                                                        let mut pos = 0usize;
                                                        while t < last && estimate < 2_000_000 {
                                                            let step = pattern[pos];
                                                            t = t.saturating_add(step.saturating_mul(1_000_000));
                                                            estimate += 1;
                                                            pos = (pos + 1) % pattern.len();
                                                        }
                                                        let _ = sender.send(AsyncEvent::ProgressPct(0.20, "Construction de la grille temporelle...".to_string()));
                                                        // Construire expected_timestamps avec mises à jour
                                                        let mut expected: Vec<i64> = Vec::with_capacity(estimate);
                                                        let mut cur = first; expected.push(cur);
                                                        pos = 0;
                                                        let mut count: usize = 1;
                                                        while cur < last && count < 2_000_000 {
                                                            let step = pattern[pos];
                                                            cur = cur.saturating_add(step.saturating_mul(1_000_000));
                                                            expected.push(cur);
                                                            count += 1;
                                                            pos = (pos + 1) % pattern.len();
                                                            if count % 10_000 == 0 {
                                                                let prog = 0.20 + 0.30 * (count as f32 / estimate.max(1) as f32);
                                                                let _ = sender.send(AsyncEvent::ProgressPct(prog.min(0.50), format!("Construction: {} / {}", count, estimate)));
                                                            }
                                                        }
                                                        let _ = sender.send(AsyncEvent::ProgressPct(0.55, "Interpolation des colonnes...".to_string()));
                                                        // Séries temporelles chunkées
                                                        let ts_series = Series::new("ts", ts_vals.clone()).cast(&DataType::Datetime(TimeUnit::Microseconds, None)).unwrap();
                                                        let ts_chunked = ts_series.datetime().unwrap();
                                                        // Colonnes numériques à interpoler (hors TIMESTAMP)
                                                        let col_names: Vec<String> = df.get_column_names().iter().filter(|&&name| name != "TIMESTAMP").map(|s| s.to_string()).collect();
                                                        let numeric: Vec<String> = col_names.iter().filter_map(|n| df.column(n).ok().filter(|c| c.dtype().is_numeric()).map(|_| n.clone())).collect();
                                                        let total = numeric.len().max(1);
                                                        // Interpolations en parallèle
                                                        let results: Vec<(String, Vec<Option<f64>>)> = numeric.par_iter().enumerate().map(|(i, name)| {
                                                            let col = df.column(name).unwrap();
                                                            let cf = if col.dtype() == &DataType::Float64 { col.clone() } else { col.cast(&DataType::Float64).unwrap() };
                                                            let vals = crate::timestamp_utils::interpolate_column(&ts_chunked, &cf.f64().unwrap().clone(), &expected).unwrap_or_else(|_| vec![None; expected.len()]);
                                                            // Progression
                                                            let _ = sender.send(AsyncEvent::ProgressPct(0.55 + 0.40 * ((i + 1) as f32 / total as f32), format!("Interpolation: {} / {}", i + 1, total)));
                                                            (name.clone(), vals)
                                                        }).collect();
                                                        // Construire le nouveau DF
                                                        let mut new_df = DataFrame::new(vec![Series::new("TIMESTAMP", expected.clone())]).unwrap();
                                                        for (name, vals) in results {
                                                            let _ = new_df.with_column(Series::new(&name, vals));
                                                        }
                                                        let added_rows = new_df.height().saturating_sub(df.height());
                                                        *df = new_df;
                                                        log(LogLevel::Success, format!("{} lignes ajoutées", added_rows));
                                                        let _ = sender.send(AsyncEvent::ProgressPct(1.0, "Correction terminée".to_string()));
                                                    } else {
                                                        log(LogLevel::Success, "Pattern valide".to_string());
                                                    }
                                                }
                                                Err(e) => log(LogLevel::Error, format!("Erreur vérification: {}", e)),
                                            }
                                        }

                                        // Normaliser TIMESTAMP en Datetime(µs) pour les niveaux intermédiaires
                                        if df.get_column_names().contains(&"TIMESTAMP") {
                                            if let Ok(col) = df.column("TIMESTAMP") {
                                                if matches!(col.dtype(), DataType::Int64) {
                                                    if let Ok(c) = col.cast(&DataType::Datetime(TimeUnit::Microseconds, None)) {
                                                        let _ = df.with_column(c);
                                                    }
                                                }
                                            }
                                        }
                                        let cols: Vec<String> = df.get_column_names().iter().map(|s| s.to_string()).collect();
                                        let _ = sender.send(AsyncEvent::DataLoadedAt(stage.clone(), df.clone(), cols));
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
                            ui.horizontal(|ui| {
                                // Dropdown Source
                                ui.menu_button("📦 Source", |ui| {
                                    if let Some(data) = self.data.clone() {
                                        if ui.button("📥 Données brutes").clicked() { self.select_data_source(&data); ui.close_menu(); }
                                    }
                                    if let Some(data) = self.results.tslope.clone() { if ui.button("🧮 Tslope").clicked() { self.select_data_source(&data); ui.close_menu(); } }
                                    if let Some(data) = self.results.baseline.clone() { if ui.button("📏 Baseline").clicked() { self.select_data_source(&data); ui.close_menu(); } }
                                    if let Some(data) = self.results.delta_t.clone() { if ui.button("🌡️ Delta-T").clicked() { self.select_data_source(&data); ui.close_menu(); } }
                                    if let Some(data) = self.results.t600.clone() { if ui.button("⏰ T600").clicked() { self.select_data_source(&data); ui.close_menu(); } }
                                    if let Some(data) = self.results.tm.clone() { if ui.button("🌙 Tm").clicked() { self.select_data_source(&data); ui.close_menu(); } }
                                    if let Some(data) = self.results.stm.clone() { if ui.button("📈 sTm").clicked() { self.select_data_source(&data); ui.close_menu(); } }
                                    if let Some(data) = self.results.tmi.clone() { if ui.button("🔄 Tmi").clicked() { self.select_data_source(&data); ui.close_menu(); } }
                                    if let Some(data) = self.results.k.clone() { if ui.button("📊 K").clicked() { self.select_data_source(&data); ui.close_menu(); } }
                                    if let Some(data) = self.results.sap_flow.clone() { if ui.button("🌊 Flux de Sève").clicked() { self.select_data_source(&data); ui.close_menu(); } }
                                    let cmp = self.compare_combined_df.clone();
                                    if let Some(dfc) = cmp { if ui.button("🔗 Comparaison Scénarios").clicked() { self.select_data_source(&dfc); ui.close_menu(); } }
                                });

                                ui.add_space(8.0);

                                // Dropdown Colonnes
                                ui.menu_button("🧩 Colonnes", |ui| {
                                    if self.available_columns.is_empty() {
                                        ui.label("Aucune source");
                                    } else {
                                        ui.horizontal(|ui| {
                                            if ui.button("✓ Tout").clicked() {
                                                for i in 0..self.selected_columns.len() { if i < self.available_columns.len() && self.available_columns[i] != "TIMESTAMP" { self.selected_columns[i] = true; } }
                                                self.visualizer.selected_columns.clear();
                                                for (i, selected) in self.selected_columns.iter().enumerate() { if *selected && i < self.available_columns.len() { self.visualizer.selected_columns.push(self.available_columns[i].clone()); } }
                                            }
                                            if ui.button("✗ Rien").clicked() {
                                                for s in self.selected_columns.iter_mut() { *s = false; }
                                                self.visualizer.selected_columns.clear();
                                            }
                                        });
                                        ui.separator();
                                        egui::ScrollArea::vertical().max_height(220.0).show(ui, |ui| {
                                            for (idx, col_name) in self.available_columns.iter().enumerate() {
                                                if col_name == "TIMESTAMP" || idx >= self.selected_columns.len() { continue; }
                                                let mut checked = self.selected_columns[idx];
                                                if ui.checkbox(&mut checked, col_name).changed() {
                                                    self.selected_columns[idx] = checked;
                                                    self.visualizer.selected_columns.clear();
                                                    for (i, selected) in self.selected_columns.iter().enumerate() {
                                                        if *selected && i < self.available_columns.len() { self.visualizer.selected_columns.push(self.available_columns[i].clone()); }
                                                    }
                                                }
                                            }
                                        });
                                    }
                                });

                                ui.add_space(8.0);
                                ui.label(format!("Sélection: {} série(s)", self.visualizer.selected_columns.len()));
                            });
                        });

                        ui.add_space(10.0);
                        
                        // Graphe principal
                        ui.group(|ui| {
                            ui.heading("📈 Graphique");
                            ui.separator();
                            egui::CollapsingHeader::new("ℹ Contrôles de la souris").default_open(true).show(ui, |ui| {
                                ui.horizontal(|ui| {
                                    ui.label("🖱️");
                                    ui.vertical(|ui| {
                                        ui.label("Clic gauche + glisser : Déplacer le graphique");
                                        ui.label("Molette : Zoom vertical");
                                        ui.label("Shift + Molette : Zoom horizontal");
                                        ui.label("Ctrl + Molette : Zoom sur les deux axes");
                                        ui.label("Double-clic : Réinitialiser le zoom");
                                        ui.separator();
                                        ui.label("Clic droit + glisser horizontal : Changer l'échelle X");
                                        ui.label("Clic droit + glisser vertical : Changer l'échelle Y");
                                    });
                                });
                            });

                            // Si comparaison active, utiliser le DF combiné
                            if self.compare_dirty { self.refresh_compare_df(); self.compare_dirty = false; }

                            // Synchroniser la sélection avec les coches des scénarios, même si l'en-tête est replié
                            if let Some(dfc) = self.compare_combined_df.as_ref() {
                                // Source = DF combiné
                                self.selected_viz_source = Some(dfc.clone());
                                let cols = dfc.get_column_names();
                                self.available_columns = cols.iter().map(|s| s.to_string()).collect();

                                // Construire liste choisie
                                let mut chosen: Vec<String> = Vec::new();
                                if self.include_current_in_compare {
                                    if let Some(entry) = self.scenario_selected_cols.get(&usize::MAX) {
                                        for c in entry { chosen.push(format!("Actuel::{}", c)); }
                                    }
                                }
                                for idx in 0..self.scenarios.len() {
                                    if let Some(entry) = self.scenario_selected_cols.get(&idx) {
                                        if !entry.is_empty() {
                                            let sc_name = self.scenarios[idx].name.clone();
                                            for c in entry { chosen.push(format!("{}::{}", sc_name, c)); }
                                        }
                                    }
                                }

                                // Appliquer
                                self.selected_columns = cols.iter().map(|name| chosen.iter().any(|s| s == name)).collect();
                                self.visualizer.selected_columns = cols
                                    .iter()
                                    .filter(|name| **name != "TIMESTAMP" && chosen.iter().any(|s| s == *name))
                                    .map(|s| s.to_string())
                                    .collect();
                            }

                            // Calculer la source à tracer après toute mise à jour
                            let data_for_plot = self.selected_viz_source.as_ref();

                            if let Some(data) = data_for_plot {
                                if self.visualizer.selected_columns.is_empty() {
                                    ui.colored_label(egui::Color32::from_rgb(255, 193, 7), "⚠ Aucune série sélectionnée. Cochez des colonnes ci-dessus ou utilisez la comparaison de scénarios ci-dessous.");
                                } else {
                                    self.visualizer.show_plot(ui, data, "Données");
                                }
                            } else {
                                ui.colored_label(egui::Color32::from_rgb(255, 193, 7), "⚠ Aucune source sélectionnée");
                            }
                        });

                        ui.add_space(10.0);

                        // Panneau comparaison de scénarios (en dessous)
                        egui::CollapsingHeader::new("🎬 Comparaison de Scénarios").default_open(false).show(ui, |ui| {
                            ui.horizontal(|ui| {
                                ui.vertical(|ui| {
                                    ui.set_min_width(300.0);
                                    egui::CollapsingHeader::new("🎬 Scénarios (Overlay)").default_open(false).show(ui, |ui| {
                                        ui.checkbox(&mut self.include_current_in_compare, "Inclure le scénario actuel").changed().then(|| { self.compare_dirty = true; });
                                        ui.add_space(6.0);
                                        ui.label("Sélectionnez scénarios et colonnes à superposer:");

                                        // Scénario actuel
                                        if let Some((_name, df)) = self.get_scenario_df(usize::MAX) {
                                            egui::CollapsingHeader::new("Actuel").default_open(false).show(ui, |ui| {
                                                let all_cols = Self::list_numeric_columns(&df);
                                                let entry = self.scenario_selected_cols.entry(usize::MAX).or_insert_with(Vec::new);
                                                ui.horizontal(|ui| {
                                                    if ui.button("Tout").clicked() { *entry = all_cols.clone(); self.compare_dirty = true; }
                                                    if ui.button("Rien").clicked() { entry.clear(); self.compare_dirty = true; }
                                                });
                                                for col in &all_cols {
                                                    let mut checked = entry.contains(col);
                                                    if ui.checkbox(&mut checked, col).changed() {
                                                        if checked { if !entry.contains(col) { entry.push(col.clone()); } } else { entry.retain(|c| c != col); }
                                                        self.compare_dirty = true;
                                                    }
                                                }
                                            });
                                        }

                                        // Scénarios sauvegardés
                                        for idx in 0..self.scenarios.len() {
                                            let scen_name = self.scenarios[idx].name.clone();
                                            egui::CollapsingHeader::new(scen_name).default_open(false).show(ui, |ui| {
                                                if let Some((_name, df)) = self.get_scenario_df(idx) {
                                                    let all_cols = Self::list_numeric_columns(&df);
                                                    let entry = self.scenario_selected_cols.entry(idx).or_insert_with(Vec::new);
                                                    ui.horizontal(|ui| {
                                                        if ui.button("Tout").clicked() { *entry = all_cols.clone(); self.compare_dirty = true; }
                                                        if ui.button("Rien").clicked() { entry.clear(); self.compare_dirty = true; }
                                                    });
                                                    for col in &all_cols {
                                                        let mut checked = entry.contains(col);
                                                        if ui.checkbox(&mut checked, col).changed() {
                                                            if checked { if !entry.contains(col) { entry.push(col.clone()); } } else { entry.retain(|c| c != col); }
                                                            self.compare_dirty = true;
                                                        }
                                                    }
                                                } else {
                                                    ui.colored_label(egui::Color32::from_rgb(255, 193, 7), "Aucune donnée associée à ce scénario (export sap_flow introuvable)");
                                                    ui.label("Astuce: rechargez les scénarios et re-sauvegardez le scénario pour générer le CSV.");
                                                }
                                            });
                                        }

                                        // Lorsque des colonnes sont sélectionnées, construire DF combiné et synchroniser la sélection de séries
                                        if self.compare_dirty { self.refresh_compare_df(); self.compare_dirty = false; }
                                        if let Some(ref dfc) = self.compare_combined_df {
                                            // Source = DF combiné
                                            self.selected_viz_source = Some(dfc.clone());
                                            let cols = dfc.get_column_names();
                                            self.available_columns = cols.iter().map(|s| s.to_string()).collect();

                                            // Construire la liste des noms complets sélectionnés (scénario::col)
                                            let mut chosen: Vec<String> = Vec::new();
                                            if self.include_current_in_compare {
                                                if let Some(entry) = self.scenario_selected_cols.get(&usize::MAX) {
                                                    for c in entry { chosen.push(format!("Actuel::{}", c)); }
                                                }
                                            }
                                            for idx in 0..self.scenarios.len() {
                                                if let Some(entry) = self.scenario_selected_cols.get(&idx) {
                                                    if !entry.is_empty() {
                                                        let sc_name = self.scenarios[idx].name.clone();
                                                        for c in entry { chosen.push(format!("{}::{}", sc_name, c)); }
                                                    }
                                                }
                                            }

                                            // Mettre à jour la sélection effective pour le graphe (ne rien sélectionner par défaut si aucun choix)
                                            self.selected_columns = cols.iter().map(|name| chosen.iter().any(|s| s == name)).collect();
                                            self.visualizer.selected_columns = cols
                                                .iter()
                                                .filter(|name| **name != "TIMESTAMP" && chosen.iter().any(|s| s == *name))
                                                .map(|s| s.to_string())
                                                .collect();
                                        } else {
                                            // Pas de DF: vider la sélection
                                            self.visualizer.selected_columns.clear();
                                        }
                                    });
                                });
                                
                                ui.separator();
                                
                                ui.vertical(|ui| {
                                    ui.set_min_width(300.0);
                                    ui.heading("🎨 Style & Couleurs");
                                    ui.separator();
                                    egui::ScrollArea::vertical().max_height(400.0).show(ui, |ui| {
                                        if self.selected_viz_source.is_some() {
                                            for (i, col) in self.visualizer.selected_columns.clone().iter().enumerate() {
                                                if col == "TIMESTAMP" { continue; }
                                                ui.horizontal(|ui| {
                                                    ui.label(egui::RichText::new(col).small());
                                                    // Couleur
                                                    let mut color = self.visualizer.colors.get(col).copied().unwrap_or_else(|| {
                                                        // fallback palette
                                                        let palette = vec![
                                                            egui::Color32::from_rgb(0, 188, 212),
                                                            egui::Color32::from_rgb(0, 229, 255),
                                                            egui::Color32::from_rgb(255, 152, 0),
                                                            egui::Color32::from_rgb(156, 39, 176),
                                                            egui::Color32::from_rgb(76, 175, 80),
                                                            egui::Color32::from_rgb(244, 67, 54),
                                                            egui::Color32::from_rgb(255, 235, 59),
                                                            egui::Color32::from_rgb(33, 150, 243),
                                                            egui::Color32::from_rgb(233, 30, 99),
                                                            egui::Color32::from_rgb(0, 150, 136),
                                                        ];
                                                        palette[i % palette.len()]
                                                    });
                                                    if egui::color_picker::color_edit_button_srgba(ui, &mut color, egui::color_picker::Alpha::Opaque).changed() {
                                                        self.visualizer.colors.insert(col.to_string(), color);
                                                    }

                                                    // Style
                                                    let mut style = self.visualizer.series_styles.get(col).copied().unwrap_or(crate::visualization::SeriesStyle::Line);
                                                    egui::ComboBox::from_id_source(format!("style_{}", col))
                                                        .selected_text(match style { crate::visualization::SeriesStyle::Line => "Ligne", crate::visualization::SeriesStyle::Bar => "Barres", crate::visualization::SeriesStyle::Points => "Pointillé (points)" })
                                                        .show_ui(ui, |ui| {
                                                            ui.selectable_value(&mut style, crate::visualization::SeriesStyle::Line, "Ligne");
                                                            ui.selectable_value(&mut style, crate::visualization::SeriesStyle::Bar, "Barres");
                                                            ui.selectable_value(&mut style, crate::visualization::SeriesStyle::Points, "Pointillé (points)");
                                                        });
                                                    self.visualizer.series_styles.insert(col.to_string(), style);
                                                });
                                            }
                                        } else {
                                            ui.colored_label(egui::Color32::from_rgb(255, 193, 7), "Aucune source pour configurer les styles");
                                        }
                                    });
                                });
                            });
                        });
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
                                if self.cleaning_columns.len() != self.available_columns.len() {
                                    self.cleaning_columns = vec![false; self.available_columns.len()];
                                }
                                ui.horizontal(|ui| {
                                    ui.label("Rechercher:");
                                    ui.text_edit_singleline(&mut self.cleaning_search);
                                    ui.checkbox(&mut self.cleaning_show_selected_only, "Afficher sélectionnées");
                                });
                                let search = self.cleaning_search.to_lowercase();
                                egui::ScrollArea::vertical().max_height(220.0).show(ui, |ui| {
                                    for (idx, col_name) in self.available_columns.iter().enumerate() {
                                        if col_name == "TIMESTAMP" { continue; }
                                        if idx >= self.cleaning_columns.len() { continue; }
                                        if !search.is_empty() && !col_name.to_lowercase().contains(&search) { continue; }
                                        if self.cleaning_show_selected_only && !self.cleaning_columns[idx] { continue; }
                                        ui.checkbox(&mut self.cleaning_columns[idx], col_name);
                                    }
                                });
                                ui.horizontal(|ui| {
                                    if ui.button("✓ Tout (affichées)").clicked() {
                                        for (idx, col_name) in self.available_columns.iter().enumerate() {
                                            if col_name == "TIMESTAMP" || idx >= self.cleaning_columns.len() { continue; }
                                            if self.cleaning_show_selected_only {
                                                if !self.cleaning_columns[idx] { continue; }
                                            }
                                            if !search.is_empty() && !col_name.to_lowercase().contains(&search) { continue; }
                                            self.cleaning_columns[idx] = true;
                                        }
                                    }
                                    if ui.button("✗ Aucune (affichées)").clicked() {
                                        for (idx, col_name) in self.available_columns.iter().enumerate() {
                                            if col_name == "TIMESTAMP" || idx >= self.cleaning_columns.len() { continue; }
                                            if self.cleaning_show_selected_only {
                                                if !self.cleaning_columns[idx] { continue; }
                                            }
                                            if !search.is_empty() && !col_name.to_lowercase().contains(&search) { continue; }
                                            self.cleaning_columns[idx] = false;
                                        }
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
                                                                ui.push_id(format!("clean_stats_table_{}", col_name), |ui| {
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
                                                            });
                                                            
                                                            ui.add_space(5.0);
                                                        }
                                                    }
                                                }
                                            }
                                        });
                                        
                                        ui.add_space(10.0);
                                        
                                        // Afficher un graphique interactif (mêmes interactions que Visualisation)
                                        for col_name in &cleaned_cols {
                                            let cleaned_clone = cleaned.clone();
                                            ui.group(|ui| {
                                                ui.heading(format!("📈 {}", col_name));
                                                ui.separator();

                                                if let Some(original) = &self.data {
                                                    use polars::prelude::*;
                                                    // Construire deux sous-DF alignés sur TIMESTAMP
                                                    if let Ok(mut orig_sub) = original.select(["TIMESTAMP", col_name]) {
                                                        let _ = orig_sub.rename(col_name, "Avant");
                                                        if let Ok(mut clean_sub) = cleaned_clone.select(["TIMESTAMP", col_name]) {
                                                            let _ = clean_sub.rename(col_name, "Après");
                                                            // Normaliser TIMESTAMP en Datetime(µs)
                                                            for dfm in [&mut orig_sub, &mut clean_sub] {
                                                                if let Ok(tsc) = dfm.column("TIMESTAMP") {
                                                                    if matches!(tsc.dtype(), DataType::Int64) {
                                                                        if let Ok(c) = tsc.cast(&DataType::Datetime(TimeUnit::Microseconds, None)) {
                                                                            let _ = dfm.with_column(c);
                                                                        }
                                                                    }
                                                                }
                                                            }
                                                            // Jointure (Left) sur TIMESTAMP pour aligner Avant/Après (compatible Polars 0.41)
                                                            if let Ok(mut joined) = orig_sub.join(&clean_sub, ["TIMESTAMP"], ["TIMESTAMP"], JoinArgs::new(JoinType::Left)) {
                                                                // S'assurer que 'Avant' et 'Après' sont en Float64
                                                                for cname in ["Avant", "Après"] {
                                                                    if let Ok(c) = joined.column(cname) {
                                                                        if c.dtype() != &DataType::Float64 {
                                                                            if let Ok(cc) = c.cast(&DataType::Float64) { let _ = joined.with_column(cc); }
                                                                        }
                                                                    }
                                                                }
                                                                // Utiliser un visualiseur local pour éviter les interférences d'état
                                                                let mut local_viz = crate::visualization::DataVisualizer::new();
                                                                local_viz.selected_columns = vec!["Avant".to_string(), "Après".to_string()];
                                                                local_viz.colors.insert("Avant".to_string(), egui::Color32::from_rgb(255, 100, 100));
                                                                local_viz.colors.insert("Après".to_string(), egui::Color32::from_rgb(100, 255, 100));
                                                                let _ = local_viz.show_plot(ui, &joined, &format!("Comparaison {}", col_name));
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

                        if self.has_background_task {
                            ui.horizontal(|ui| {
                                ui.spinner();
                                let msg = if self.progress_message.is_empty() {
                                    "Calcul en cours...".to_string()
                                } else {
                                    self.progress_message.clone()
                                };
                                ui.label(msg);
                            });
                            ui.add_space(10.0);
                        }

                        // Afficher la durée du dernier calcul
                        if let Some(dur) = self.last_task_duration {
                            let ms = dur.as_millis();
                            if ms >= 1000 {
                                ui.label(format!("⏱ Dernier calcul: {:.2}s", ms as f64 / 1000.0));
                            } else {
                                ui.label(format!("⏱ Dernier calcul: {} ms", ms));
                            }
                            ui.add_space(8.0);
                        }

                        // Contenu de l'onglet actif
                        match self.current_calc_step {
                            crate::types::CalcStep::Tslope => {
                                ui.heading("📐 Tslope - Pente Thermique");
                                ui.label("Calcule la pente de température entre les mesures (fenêtres de 30 min)");
                                ui.add_space(10.0);
                                
                                if ui.button("🔄 Calculer Tslope").clicked() && !self.has_background_task {
                                    if let Some(data) = self.data.clone() {
                                        self.is_loading = true;
                                        self.has_background_task = true;
                                        self.progress_message = "Calcul Tslope...".to_string();
                                        self.task_start = Some(Instant::now());
                                        self.last_task_duration = None;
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
                                    if ui.button("🔄 Calculer Baseline").clicked() && !self.has_background_task {
                                        if let (Some(data), Some(tslope)) = (self.data.clone(), self.results.tslope.clone()) {
                                            self.is_loading = true;
                                            self.has_background_task = true;
                                            self.progress_message = "Calcul Baseline...".to_string();
                                            self.task_start = Some(Instant::now());
                                            self.last_task_duration = None;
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
                                    if ui.button("🔄 Calculer Delta-T").clicked() && !self.has_background_task {
                                        if let (Some(data), Some(baseline)) = (self.data.clone(), self.results.baseline.clone()) {
                                            self.is_loading = true;
                                            self.has_background_task = true;
                                            self.progress_message = "Calcul Delta-T...".to_string();
                                            self.task_start = Some(Instant::now());
                                            self.last_task_duration = None;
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
                                    if ui.button("🔄 Calculer T600").clicked() && !self.has_background_task {
                                        if let Some(delta_t) = self.results.delta_t.clone() {
                                            self.is_loading = true;
                                            self.has_background_task = true;
                                            self.progress_message = "Calcul T600...".to_string();
                                            self.task_start = Some(Instant::now());
                                            self.last_task_duration = None;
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
                                            ui.add(egui::DragValue::new(par_threshold).speed(0.01).range(0.0..=5000.0));
                                        }
                                    }
                                });

                                if matches!(self.sap_flow_params.tm_method, crate::types::TmMethod::VpdPar { .. }) {
                                    ui.add_space(6.0);
                                    ui.horizontal(|ui| {
                                        if ui.button("📥 Importer VPD/PAR").clicked() {
                                            if let Some(path) = rfd::FileDialog::new().add_filter("Excel", &["xlsx", "xls"]).pick_file() {
                                                let p = path.display().to_string();
                                                match crate::data_loader::load_excel_file(&p, None, 0, 0, 0, 0) {
                                                    Ok(df) => {
                                                        self.env_vpd_par = Some(df);
                                                        self.env_file_path = p;
                                                        self.add_log(LogLevel::Success, "Fichier VPD/PAR importé".to_string());
                                                    }
                                                    Err(e) => self.add_log(LogLevel::Error, format!("Erreur import VPD/PAR: {}", e)),
                                                }
                                            }
                                        }
                                        if self.env_vpd_par.is_some() {
                                            ui.colored_label(egui::Color32::from_rgb(76, 175, 80), "VPD/PAR chargé");
                                        } else {
                                            ui.colored_label(egui::Color32::from_rgb(255, 193, 7), "Aucun VPD/PAR chargé");
                                        }
                                    });
                                }
                                
                                ui.add_space(10.0);
                                
                                let enabled = self.results.t600.is_some();
                                ui.add_enabled_ui(enabled, |ui| {
                                    if ui.button("🔄 Calculer Tm").clicked() && !self.has_background_task {
                                        if let Some(t600) = self.results.t600.clone() {
                                            let method = self.sap_flow_params.tm_method.clone();
                                            self.is_loading = true;
                                            self.has_background_task = true;
                                            self.progress_message = "Calcul Tm...".to_string();
                                            self.task_start = Some(Instant::now());
                                            self.last_task_duration = None;
                                            let sender = self.data_sender.clone();
                                            let env = self.env_vpd_par.clone();
                                            thread::spawn(move || {
                                                let res = match method {
                                                    crate::types::TmMethod::VpdPar { vpd_threshold, par_threshold } => {
                                                        if let Some(env_df) = env {
                                                            calculations::calculate_tm_vpd_par(&t600, &env_df, vpd_threshold, par_threshold)
                                                        } else {
                                                            Err(anyhow::anyhow!("VPD/PAR non chargé. Importez un fichier VPD/PAR."))
                                                        }
                                                    }
                                                    m => calculations::calculate_tm(&t600, m),
                                                };
                                                match res {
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
                                    if ui.button("🔄 Calculer sTm").clicked() && !self.has_background_task {
                                        if let (Some(tm), Some(t600)) = (self.results.tm.clone(), self.results.t600.clone()) {
                                            self.is_loading = true;
                                            self.has_background_task = true;
                                            self.progress_message = "Calcul sTm...".to_string();
                                            self.task_start = Some(Instant::now());
                                            self.last_task_duration = None;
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
                                    if ui.button("🔄 Calculer Tmi").clicked() && !self.has_background_task {
                                        if let (Some(tm), Some(stm), Some(t600)) = (self.results.tm.clone(), self.results.stm.clone(), self.results.t600.clone()) {
                                            self.is_loading = true;
                                            self.has_background_task = true;
                                            self.progress_message = "Calcul Tmi...".to_string();
                                            self.task_start = Some(Instant::now());
                                            self.last_task_duration = None;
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
                                
                                let enabled = self.results.tmi.is_some() && self.results.t600.is_some();
                                ui.add_enabled_ui(enabled, |ui| {
                                    if ui.button("🔄 Calculer K").clicked() && !self.has_background_task {
                                        if let (Some(tmi), Some(t600)) = (self.results.tmi.clone(), self.results.t600.clone()) {
                                            self.is_loading = true;
                                            self.has_background_task = true;
                                            self.progress_message = "Calcul K...".to_string();
                                            self.task_start = Some(Instant::now());
                                            self.last_task_duration = None;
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
                                    ui.colored_label(egui::Color32::from_rgb(255, 193, 7), "⚠ Calculez d'abord Tmi et T600");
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
                                    if ui.button("🔄 Calculer Flux de Sève").clicked() && !self.has_background_task {
                                        if let Some(k) = self.results.k.clone() {
                                            let alpha = self.sap_flow_params.alpha;
                                            let beta = self.sap_flow_params.beta;
                                            self.is_loading = true;
                                            self.has_background_task = true;
                                            self.progress_message = "Calcul Flux de Sève...".to_string();
                                            self.task_start = Some(Instant::now());
                                            self.last_task_duration = None;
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
                        
                        // Outils Calculs
                        ui.horizontal(|ui| {
                            if ui.button("♻ Réinitialiser l'étape").clicked() { let step = self.current_calc_step.clone(); self.reset_from_step(step); }
                            if ui.button("🗑 Réinitialiser tout").clicked() { self.reset_all_results(); }
                        });
                        ui.add_space(6.0);

                        // Bouton tout calculer
                        if ui.button("⚡ Tout Calculer (1→9)").clicked() && !self.has_background_task {
                            self.is_loading = true;
                            self.has_background_task = true;
                            self.progress_message = "Calculs en cours...".to_string();
                            self.task_start = Some(Instant::now());
                            self.last_task_duration = None;
                            let sender = self.data_sender.clone();
                            let data = self.data.clone();
                            let pattern = self.config.pattern.clone();
                            let tm_method = self.sap_flow_params.tm_method;
                            let alpha = self.sap_flow_params.alpha;
                            let beta = self.sap_flow_params.beta;
                            let env = self.env_vpd_par.clone();
                            thread::spawn(move || {
                                let mut results = CalculationResults::default();
                                if let Some(data) = data {
                                    // 1) Tslope
                                    if let Ok(df) = calculations::calculate_tslope(&data) {
                                        results.tslope = Some(df);
                                    }
                                    // 2) Baseline
                                    if let Some(ref tslope) = results.tslope {
                                        if let Ok(df) = calculations::calculate_baseline(&data, tslope, &pattern) {
                                            results.baseline = Some(df);
                                        }
                                    }
                                    // 3) Delta-T
                                    if let Some(ref baseline) = results.baseline {
                                        if let Ok(df) = calculations::calculate_delta_t(&data, baseline) {
                                            results.delta_t = Some(df);
                                        }
                                    }
                                    // 4) T600
                                    if let Some(ref delta_t) = results.delta_t {
                                        if let Ok(df) = calculations::create_t600_dataframe(delta_t, &pattern) {
                                            results.t600 = Some(df);
                                        }
                                    }
                                    // 5) Tm
                                    if let Some(ref t600) = results.t600 {
                                        let tm_res = match tm_method {
                                            crate::types::TmMethod::VpdPar { vpd_threshold, par_threshold } => {
                                                if let Some(ref env_df) = env {
                                                    calculations::calculate_tm_vpd_par(t600, env_df, vpd_threshold, par_threshold)
                                                } else {
                                                    let _ = sender.send(AsyncEvent::Log(LogLevel::Warning, "VPD/PAR non chargé: Tm(VPD/PAR) ignoré".to_string()));
                                                    Err(anyhow::anyhow!("VPD/PAR manquant"))
                                                }
                                            }
                                            m => calculations::calculate_tm(t600, m),
                                        };
                                        if let Ok(df) = tm_res { results.tm = Some(df); }
                                    }
                                    // 6) sTm
                                    if let (Some(ref tm), Some(ref t600)) = (results.tm.as_ref(), results.t600.as_ref()) {
                                        if let Ok(df) = calculations::calculate_stm(tm, t600) {
                                            results.stm = Some(df);
                                        }
                                    }
                                    // 7) Tmi
                                    if let (Some(ref tm), Some(ref stm), Some(ref t600)) = (results.tm.as_ref(), results.stm.as_ref(), results.t600.as_ref()) {
                                        if let Ok(df) = calculations::calculate_tmi(tm, stm, t600) {
                                            results.tmi = Some(df);
                                        }
                                    }
                                    // 8) K
                                    if let (Some(ref tmi), Some(ref t600)) = (results.tmi.as_ref(), results.t600.as_ref()) {
                                        if let Ok(df) = calculations::calculate_k(tmi, t600) {
                                            results.k = Some(df);
                                        }
                                    }
                                    // 9) SapFlow (Granier)
                                    if let Some(ref k) = results.k {
                                        if let Ok(df) = calculations::calculate_sapflow_granier(k, alpha, beta) {
                                            results.sap_flow = Some(df);
                                        }
                                    }
                                }
                                let _ = sender.send(AsyncEvent::AllCalculationsDone(results));
                            });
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
                                ui.label("Opération:");
                                egui::ComboBox::from_id_source("agg_operation_combo")
                                    .selected_text(match self.agg_operation {
                                        crate::types::AggregationOperation::Mean => "Moyenne",
                                        crate::types::AggregationOperation::Sum => "Somme",
                                        crate::types::AggregationOperation::Min => "Minimum",
                                        crate::types::AggregationOperation::Max => "Maximum",
                                    })
                                    .show_ui(ui, |ui| {
                                        ui.selectable_value(&mut self.agg_operation, crate::types::AggregationOperation::Mean, "Moyenne");
                                        ui.selectable_value(&mut self.agg_operation, crate::types::AggregationOperation::Sum, "Somme");
                                        ui.selectable_value(&mut self.agg_operation, crate::types::AggregationOperation::Min, "Minimum");
                                        ui.selectable_value(&mut self.agg_operation, crate::types::AggregationOperation::Max, "Maximum");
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
                                if ui.button("🔄 Calculer l'agrégation").clicked() {
                                    if let Some(ref sap) = self.results.sap_flow {
                                        let period = if self.agg_use_custom { None } else { Some(self.agg_period_ui.clone()) };
                                        self.agg_result = Self::compute_aggregation(
                                            sap,
                                            period,
                                            self.agg_custom_hours,
                                            self.agg_operation.clone(),
                                        ).ok();
                                        if self.agg_result.is_some() {
                                            self.add_log(LogLevel::Success, "Agrégation calculée".to_string());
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
                            let operation_label = match self.agg_operation {
                                crate::types::AggregationOperation::Mean => "Moyenne",
                                crate::types::AggregationOperation::Sum => "Somme",
                                crate::types::AggregationOperation::Min => "Minimum",
                                crate::types::AggregationOperation::Max => "Maximum",
                            };
                            ui.heading(format!("📋 Résultat ({} Ju en l·dm⁻²)", operation_label));
                            ui.separator();
                            if let Some(ref df) = self.agg_result {
                                self.show_dataframe_preview(ui, df, "Agrégations Ju cumulées (l·dm⁻²)");

                                ui.add_space(10.0);
                                ui.separator();
                                ui.horizontal(|ui| {
                                    ui.heading("📈 Visualisation du Ju cumulé (l·dm⁻²) par période");
                                    ui.add_space(10.0);
                                    // Sélecteur de colonne à tracer
                                    let mut items: Vec<String> = df
                                        .get_column_names()
                                        .into_iter()
                                        .filter(|name| *name != "PERIOD")
                                        .map(|s| s.to_string())
                                        .collect();
                                    items.sort();
                                    items.insert(0, "TOTAL".to_string());
                                    egui::ComboBox::from_id_source("agg_plot_series")
                                        .selected_text(self.agg_plot_column.clone())
                                        .show_ui(ui, |ui| {
                                            for it in &items {
                                                ui.selectable_value(&mut self.agg_plot_column, it.clone(), it);
                                            }
                                        });
                                    
                                    ui.add_space(10.0);
                                    ui.label("Type:");
                                    egui::ComboBox::from_id_source("agg_chart_type")
                                        .selected_text(match self.agg_chart_type {
                                            AggChartType::Line => "📈 Ligne",
                                            AggChartType::Bar => "📊 Barres",
                                            AggChartType::Points => "⚫ Points",
                                        })
                                        .show_ui(ui, |ui| {
                                            ui.selectable_value(&mut self.agg_chart_type, AggChartType::Line, "📈 Ligne");
                                            ui.selectable_value(&mut self.agg_chart_type, AggChartType::Bar, "📊 Barres");
                                            ui.selectable_value(&mut self.agg_chart_type, AggChartType::Points, "⚫ Points");
                                        });
                                });

                                // Construire la série à tracer (TOTAL ou une colonne choisie)
                                if let Ok(period_series) = df.column("PERIOD") {
                                    let mut series_vals: Vec<f64> = Vec::new();
                                    let mut labels: Vec<String> = Vec::new();

                                    // Préparer les colonnes numériques disponibles
                                    let col_names: Vec<&str> = df.get_column_names();
                                    let value_cols: Vec<usize> = col_names
                                        .iter()
                                        .enumerate()
                                        .filter(|(_, &name)| name != "PERIOD")
                                        .filter(|(i, _)| df.get_columns()[*i].dtype() == &polars::prelude::DataType::Float64)
                                        .map(|(i, _)| i)
                                        .collect();

                                    // Si une colonne spécifique est choisie, trouver son index
                                    let chosen_idx: Option<usize> = if self.agg_plot_column != "TOTAL" {
                                        col_names.iter().position(|&n| n == self.agg_plot_column)
                                    } else { None };

                                    for row in 0..df.height() {
                                        // Label de période
                                        let label = period_series.get(row).map(|v| v.to_string()).unwrap_or_else(|_| "NA".to_string());
                                        labels.push(label);

                                        let v = if let Some(ci) = chosen_idx {
                                            // Valeur d'une seule colonne
                                            if let Ok(vals) = df.get_columns()[ci].f64() {
                                                vals.get(row).unwrap_or(0.0)
                                            } else { 0.0 }
                                        } else {
                                            // TOTAL: somme de toutes les colonnes numériques
                                            let mut sum = 0.0f64;
                                            for &ci in &value_cols {
                                                if let Ok(vals) = df.get_columns()[ci].f64() {
                                                    if let Some(v) = vals.get(row) { sum += v; }
                                                }
                                            }
                                            sum
                                        };
                                        series_vals.push(v);
                                    }

                                    let max_total = series_vals
                                        .iter()
                                        .cloned()
                                        .fold(f64::NEG_INFINITY, f64::max);

                                    let max_total = if max_total.is_finite() && max_total > 0.0 {
                                        max_total
                                    } else {
                                        1.0
                                    };

                                    let (scale, suffix) = if max_total >= 1_000_000_000.0 {
                                        (1_000_000_000.0, "G")
                                    } else if max_total >= 1_000_000.0 {
                                        (1_000_000.0, "M")
                                    } else if max_total >= 1_000.0 {
                                        (1_000.0, "k")
                                    } else {
                                        (1.0, "")
                                    };

                                    // Points (index, total mis à l'échelle) et formateur d'axe X avec libellés de période
                                    let points: Vec<[f64; 2]> = series_vals
                                        .iter()
                                        .enumerate()
                                        .map(|(i, &v)| [i as f64, v / scale])
                                        .collect();

                                    let y_label = format!("Ju cumulé ({}l·dm⁻²)", if suffix.is_empty() { "" } else { suffix });

                                    egui_plot::Plot::new("agg_totals_plot")
                                        .height(220.0)
                                        .x_axis_label("Temps (période)")
                                        .y_axis_label(y_label)
                                        .auto_bounds([true, true].into())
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
                                        .y_axis_formatter(move |y, _| {
                                            format!("{:.2}", y.value)
                                        })
                                        .legend(egui_plot::Legend::default())
                                        .show(ui, |plot_ui| {
                                            let series_name = if self.agg_plot_column == "TOTAL" { "TOTAL".to_string() } else { self.agg_plot_column.clone() };
                                            let label = format!("{} ({}l·dm⁻²)", series_name, if suffix.is_empty() { "" } else { suffix });
                                            let color = egui::Color32::from_rgb(52, 120, 246);
                                            
                                            match self.agg_chart_type {
                                                AggChartType::Line => {
                                                    let line = egui_plot::Line::new(egui_plot::PlotPoints::from(points.clone()))
                                                        .name(label)
                                                        .color(color);
                                                    plot_ui.line(line);
                                                }
                                                AggChartType::Bar => {
                                                    let bars = egui_plot::BarChart::new(
                                                        points.iter().map(|[x, y]| egui_plot::Bar::new(*x, *y).width(0.8)).collect()
                                                    )
                                                    .name(label)
                                                    .color(color);
                                                    plot_ui.bar_chart(bars);
                                                }
                                                AggChartType::Points => {
                                                    let pts = egui_plot::Points::new(egui_plot::PlotPoints::from(points.clone()))
                                                        .name(label)
                                                        .color(color)
                                                        .radius(4.0);
                                                    plot_ui.points(pts);
                                                }
                                            }
                                        });
                                }
                            } else {
                                ui.colored_label(egui::Color32::from_rgb(100, 200, 255), "Aucun résultat. Configurez et cliquez sur 'Calculer le cumul'.");
                            }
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
                                                ui.push_id(format!("scenario_summary_{}", scenario.id), |ui| {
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
                                            });
                                            
                                            // Afficher les agrégations si disponibles
                                            if let Some(ref agg) = scenario.results_summary.aggregations {
                                                ui.add_space(5.0);
                                                ui.group(|ui| {
                                                    ui.label(egui::RichText::new("📊 Agrégations Statistiques").strong());
                                                    
                                                    ui.add_space(3.0);
                                                    ui.label(egui::RichText::new("Statistiques Globales").strong().color(egui::Color32::from_rgb(100, 200, 255)));
                                                    
                                                    use egui_extras::{TableBuilder, Column};
                                                    ui.push_id(format!("scenario_stats_global_{}", scenario.id), |ui| {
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
                                                    });
                                                    
                                                    ui.add_space(5.0);
                                                    ui.label(egui::RichText::new("Agrégations Temporelles").strong().color(egui::Color32::from_rgb(100, 200, 255)));
                                                    
                                                    ui.push_id(format!("scenario_aggs_{}", scenario.id), |ui| {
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
                    });
                }
                AppTab::Journal => {
                    ui.heading("📝 Journal Complet");
                    ui.separator();
                    egui::ScrollArea::vertical().auto_shrink([false; 2]).show(ui, |ui| {
                        for entry in &self.log_entries {
                            let color = match entry.level {
                                LogLevel::Info => egui::Color32::from_rgb(158, 158, 158),
                                LogLevel::Warning => egui::Color32::from_rgb(255, 193, 7),
                                LogLevel::Error => egui::Color32::from_rgb(244, 67, 54),
                                LogLevel::Success => egui::Color32::from_rgb(76, 175, 80),
                            };
                            ui.horizontal(|ui| {
                                ui.colored_label(color, format!("[{}]", entry.timestamp.format("%H:%M:%S")));
                                ui.label(&entry.message);
                            });
                            ui.add_space(2.0);
                        }
                        if self.log_entries.is_empty() {
                            ui.label("Aucun message pour le moment.");
                        }
                    });
                }
                AppTab::Documentation => {
                    ui.heading("📖 Documentation");
                    ui.separator();
                    egui::ScrollArea::vertical().show(ui, |ui| {
                        ui.group(|ui| {
                            ui.heading("🔰 Prise en main");
                            ui.label("1. Onglet Importation: ouvrez un fichier, prévisualisez et chargez les données.");
                            ui.label("2. Onglet Calculs: lancez les étapes (Tslope → Baseline → Delta‑T → Flux).");
                            ui.label("3. Onglet Visualisation: choisissez Source et Colonnes via les menus.");
                        });
                        ui.add_space(8.0);
                        ui.group(|ui| {
                            ui.heading("🎬 Comparaison de scénarios");
                            ui.label("Ouvrez ‘Comparaison de Scénarios’ puis cochez des colonnes par scénario. Les séries apparaissent sous ‘NomScénario::Colonne’.");
                        });
                        ui.add_space(8.0);
                        ui.group(|ui| {
                            ui.heading("📤 Exportation");
                            ui.label("Menu du haut ‘Exporter’: choisissez l’élément (source, résultats, comparaison) puis CSV/XLSX.");
                        });
                    });
                }
                _ => {}
            }
        });
    }
}
